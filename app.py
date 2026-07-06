import base64
import json
import os
import sqlite3
from datetime import datetime, timezone

import anthropic
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request, send_from_directory
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))
DB_PATH = os.path.join(BASE_DIR, "hsa.db")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "pdf", "webp", "heic"}
SCANNABLE_EXTENSIONS = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
CATEGORIES = ["medical", "dental", "vision", "prescription", "other"]

RECEIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "date": {"type": "string", "description": "Purchase date in YYYY-MM-DD format"},
        "merchant": {"type": "string", "description": "Merchant or provider name"},
        "items": {
            "type": "array",
            "description": "Every line item on the receipt, each classified independently",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string", "description": "Item name as printed on the receipt"},
                    "amount": {"type": "number", "description": "Line item price in dollars (e.g. 4.29)"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "qualified": {
                        "type": "boolean",
                        "description": (
                            "True only if this specific item is an IRS-qualified medical expense "
                            "(IRS Publication 502) -- e.g. bandages, OTC pain relievers, or a "
                            "prescription qualify; groceries, household goods, and general "
                            "merchandise do not."
                        ),
                    },
                },
                "required": ["description", "amount", "category", "qualified"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["date", "merchant", "items"],
    "additionalProperties": False,
}

os.makedirs(UPLOAD_DIR, exist_ok=True)

anthropic_client = anthropic.Anthropic()

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB uploads


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS receipts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            merchant TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            reimbursed INTEGER NOT NULL DEFAULT 0,
            reimbursed_date TEXT,
            notes TEXT,
            file_path TEXT,
            ocr_status TEXT NOT NULL DEFAULT 'none',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            receipt_id INTEGER NOT NULL,
            description TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            category TEXT NOT NULL DEFAULT 'other',
            qualified INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (receipt_id) REFERENCES receipts (id) ON DELETE CASCADE
        )
        """
    )

    # Migrate receipts created before line items existed: each old receipt becomes
    # a single line item, then the now-redundant per-receipt columns are dropped.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(receipts)").fetchall()}
    if "qualified" in columns:
        conn.execute(
            """
            INSERT INTO line_items (receipt_id, description, amount_cents, category, qualified)
            SELECT id, merchant, amount_cents, category, qualified FROM receipts
            """
        )
        conn.execute("ALTER TABLE receipts DROP COLUMN qualified")
        conn.execute("ALTER TABLE receipts DROP COLUMN category")

    conn.commit()
    conn.close()


def receipt_to_dict(row, items):
    return {
        "id": row["id"],
        "date": row["date"],
        "merchant": row["merchant"],
        "amount_cents": row["amount_cents"],
        "reimbursed": bool(row["reimbursed"]),
        "reimbursed_date": row["reimbursed_date"],
        "notes": row["notes"],
        "file_path": row["file_path"],
        "ocr_status": row["ocr_status"],
        "created_at": row["created_at"],
        "items": [item_to_dict(i) for i in items],
    }


def item_to_dict(row):
    return {
        "id": row["id"],
        "receipt_id": row["receipt_id"],
        "description": row["description"],
        "amount_cents": row["amount_cents"],
        "category": row["category"],
        "qualified": bool(row["qualified"]),
    }


def fetch_receipt_with_items(db, receipt_id):
    row = db.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if row is None:
        return None
    items = db.execute(
        "SELECT * FROM line_items WHERE receipt_id = ? ORDER BY id", (receipt_id,)
    ).fetchall()
    return receipt_to_dict(row, items)


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def parse_amount_to_cents(raw):
    value = float(raw)
    if value < 0:
        raise ValueError("amount must be non-negative")
    return round(value * 100)


def parse_bool(raw, default=True):
    if raw is None:
        return default
    return str(raw).lower() in ("1", "true", "yes", "on")


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/receipts")
def list_receipts():
    status = request.args.get("status", "all")  # all | available | reimbursed
    db = get_db()
    query = "SELECT * FROM receipts"
    if status == "available":
        query += " WHERE reimbursed = 0 AND id IN (SELECT receipt_id FROM line_items WHERE qualified = 1)"
    elif status == "reimbursed":
        query += " WHERE reimbursed = 1"
    query += " ORDER BY date DESC, id DESC"
    receipt_rows = db.execute(query).fetchall()

    if not receipt_rows:
        return jsonify([])

    receipt_ids = [r["id"] for r in receipt_rows]
    placeholders = ",".join("?" * len(receipt_ids))
    item_rows = db.execute(
        f"SELECT * FROM line_items WHERE receipt_id IN ({placeholders}) ORDER BY id",
        receipt_ids,
    ).fetchall()
    items_by_receipt = {}
    for item in item_rows:
        items_by_receipt.setdefault(item["receipt_id"], []).append(item)

    return jsonify(
        [receipt_to_dict(r, items_by_receipt.get(r["id"], [])) for r in receipt_rows]
    )


@app.post("/api/receipts")
def create_receipt():
    form = request.form
    required = ["date", "merchant"]
    missing = [f for f in required if not form.get(f)]
    if missing:
        return jsonify({"error": f"missing fields: {', '.join(missing)}"}), 400

    try:
        items = json.loads(form.get("items", "[]"))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid items data"}), 400
    if not isinstance(items, list) or len(items) == 0:
        return jsonify({"error": "at least one line item is required"}), 400

    parsed_items = []
    total_cents = 0
    for item in items:
        description = str(item.get("description", "")).strip()
        if not description:
            return jsonify({"error": "each line item needs a description"}), 400
        try:
            amount_cents = parse_amount_to_cents(item.get("amount"))
        except (TypeError, ValueError):
            return jsonify({"error": f"invalid amount for item '{description}'"}), 400
        category = item.get("category") if item.get("category") in CATEGORIES else "other"
        qualified = bool(item.get("qualified", True))
        parsed_items.append((description, amount_cents, category, qualified))
        total_cents += amount_cents

    notes = form.get("notes", "")

    file_path = None
    upload = request.files.get("file")
    if upload and upload.filename:
        if not allowed_file(upload.filename):
            return jsonify({"error": "unsupported file type"}), 400
        safe_name = secure_filename(upload.filename)
        stored_name = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}_{safe_name}"
        upload.save(os.path.join(UPLOAD_DIR, stored_name))
        file_path = stored_name

    db = get_db()
    cur = db.execute(
        """
        INSERT INTO receipts
            (date, merchant, amount_cents, reimbursed, notes, file_path, ocr_status, created_at)
        VALUES (?, ?, ?, 0, ?, ?, 'none', ?)
        """,
        (
            form["date"],
            form["merchant"],
            total_cents,
            notes,
            file_path,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    receipt_id = cur.lastrowid
    db.executemany(
        """
        INSERT INTO line_items (receipt_id, description, amount_cents, category, qualified)
        VALUES (?, ?, ?, ?, ?)
        """,
        [(receipt_id, desc, cents, cat, 1 if q else 0) for desc, cents, cat, q in parsed_items],
    )
    db.commit()

    return jsonify(fetch_receipt_with_items(db, receipt_id)), 201


@app.post("/api/receipts/scan")
def scan_receipt():
    upload = request.files.get("file")
    if not upload or not upload.filename:
        return jsonify({"error": "no file provided"}), 400

    ext = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
    media_type = SCANNABLE_EXTENSIONS.get(ext)
    if not media_type:
        return jsonify({"error": "scanning only supports png/jpg/webp images"}), 400

    if not os.environ.get("ANTHROPIC_API_KEY"):
        return jsonify({"error": "ANTHROPIC_API_KEY is not set on the server"}), 500

    image_data = base64.standard_b64encode(upload.read()).decode("utf-8")

    try:
        response = anthropic_client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=2048,
            output_config={"format": {"type": "json_schema", "schema": RECEIPT_SCHEMA}},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": media_type, "data": image_data},
                        },
                        {
                            "type": "text",
                            "text": (
                                "Extract every line item from this receipt. Classify each item "
                                "individually as an IRS-qualified medical expense or not -- a "
                                "single receipt (e.g. a grocery or pharmacy run) can mix qualified "
                                "items (bandages, OTC medication, prescriptions) with non-qualified "
                                "ones (food, household goods). Do not classify the receipt as a whole."
                            ),
                        },
                    ],
                }
            ],
        )
    except anthropic.APIError as exc:
        return jsonify({"error": f"scan failed: {exc}"}), 502
    except Exception as exc:
        return jsonify({"error": f"scan failed: {exc}"}), 502

    if response.stop_reason == "refusal":
        return jsonify({"error": "scan refused by model"}), 502

    text_block = next((b.text for b in response.content if b.type == "text"), None)
    if not text_block:
        return jsonify({"error": "scan returned no data"}), 502

    return jsonify(json.loads(text_block))


@app.patch("/api/receipts/<int:receipt_id>")
def update_receipt(receipt_id):
    db = get_db()
    row = db.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if row is None:
        return jsonify({"error": "not found"}), 404

    body = request.get_json(silent=True) or {}
    fields = {}

    if "reimbursed" in body:
        reimbursed = bool(body["reimbursed"])
        fields["reimbursed"] = 1 if reimbursed else 0
        fields["reimbursed_date"] = (
            datetime.now(timezone.utc).date().isoformat() if reimbursed else None
        )
    if "notes" in body:
        fields["notes"] = body["notes"]
    if "merchant" in body:
        fields["merchant"] = body["merchant"]
    if "date" in body:
        fields["date"] = body["date"]

    if not fields:
        return jsonify({"error": "no updatable fields provided"}), 400

    set_clause = ", ".join(f"{k} = ?" for k in fields)
    db.execute(
        f"UPDATE receipts SET {set_clause} WHERE id = ?",
        (*fields.values(), receipt_id),
    )
    db.commit()
    return jsonify(fetch_receipt_with_items(db, receipt_id))


@app.delete("/api/receipts/<int:receipt_id>")
def delete_receipt(receipt_id):
    db = get_db()
    row = db.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if row is None:
        return jsonify({"error": "not found"}), 404
    if row["file_path"]:
        try:
            os.remove(os.path.join(UPLOAD_DIR, row["file_path"]))
        except OSError:
            pass
    db.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))
    db.commit()
    return "", 204


@app.get("/api/summary")
def summary():
    db = get_db()
    row = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN li.qualified = 1 THEN li.amount_cents ELSE 0 END), 0) AS total_qualified_cents,
            COALESCE(SUM(CASE WHEN li.qualified = 1 AND r.reimbursed = 1 THEN li.amount_cents ELSE 0 END), 0) AS total_reimbursed_cents,
            COALESCE(SUM(CASE WHEN li.qualified = 1 AND r.reimbursed = 0 THEN li.amount_cents ELSE 0 END), 0) AS tax_free_capacity_cents,
            COALESCE(COUNT(DISTINCT CASE WHEN li.qualified = 1 AND r.reimbursed = 0 THEN r.id END), 0) AS available_count
        FROM receipts r
        LEFT JOIN line_items li ON li.receipt_id = r.id
        """
    ).fetchone()
    return jsonify(dict(row))


@app.get("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


init_db()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
