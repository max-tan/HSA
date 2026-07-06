const state = {
  status: "all",
  expanded: new Set(),
};

const rowsEl = document.getElementById("receiptRows");
const emptyStateEl = document.getElementById("emptyState");
const capacityEl = document.getElementById("capacity");
const totalQualifiedEl = document.getElementById("totalQualified");
const totalReimbursedEl = document.getElementById("totalReimbursed");
const form = document.getElementById("receiptForm");
const filterButtons = document.querySelectorAll(".filter-btn");
const itemRowsEl = document.getElementById("itemRows");
const addItemBtn = document.getElementById("addItemBtn");
const scanBtn = document.getElementById("scanBtn");
const scanStatusEl = document.getElementById("scanStatus");

const CATEGORY_OPTIONS = ["medical", "dental", "vision", "prescription", "other"];

function formatMoney(cents) {
  return (cents / 100).toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
  });
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str ?? "";
  return div.innerHTML;
}

// --- Line item rows in the add-receipt form ---

function addItemRow(item) {
  const row = document.createElement("div");
  row.className = "item-row";

  const categoryOptions = CATEGORY_OPTIONS.map(
    (c) => `<option value="${c}" ${item?.category === c ? "selected" : ""}>${c}</option>`
  ).join("");

  row.innerHTML = `
    <input type="text" class="item-description" placeholder="Item description" value="${escapeHtml(item?.description ?? "")}" required>
    <input type="number" class="item-amount" step="0.01" min="0" placeholder="0.00" value="${item?.amount ?? ""}" required>
    <select class="item-category">${categoryOptions}</select>
    <label class="checkbox item-qualified-label">
      <input type="checkbox" class="item-qualified" ${item?.qualified !== false ? "checked" : ""}>
      Qualified
    </label>
    <button type="button" class="remove-item-btn">Remove</button>
  `;

  row.querySelector(".remove-item-btn").addEventListener("click", () => {
    row.remove();
    if (!itemRowsEl.children.length) addItemRow();
  });

  itemRowsEl.appendChild(row);
}

function clearItemRows() {
  itemRowsEl.innerHTML = "";
}

function collectItemsFromForm() {
  const items = [];
  for (const row of itemRowsEl.querySelectorAll(".item-row")) {
    const description = row.querySelector(".item-description").value.trim();
    const amount = row.querySelector(".item-amount").value;
    if (!description || amount === "") continue;
    items.push({
      description,
      amount: parseFloat(amount),
      category: row.querySelector(".item-category").value,
      qualified: row.querySelector(".item-qualified").checked,
    });
  }
  return items;
}

addItemBtn.addEventListener("click", () => addItemRow());
clearItemRows();
addItemRow();

// --- Scan ---

scanBtn.addEventListener("click", async () => {
  const fileInput = form.querySelector('input[name="file"]');
  const file = fileInput.files[0];
  if (!file) {
    scanStatusEl.textContent = "Choose a receipt file first.";
    return;
  }

  scanStatusEl.textContent = "Scanning...";
  scanBtn.disabled = true;

  try {
    const formData = new FormData();
    formData.set("file", file);
    const res = await fetch("/api/receipts/scan", { method: "POST", body: formData });
    const data = await res.json();

    if (!res.ok) {
      scanStatusEl.textContent = data.error || "Scan failed.";
      return;
    }

    if (data.date) form.querySelector('input[name="date"]').value = data.date;
    if (data.merchant) form.querySelector('input[name="merchant"]').value = data.merchant;

    if (Array.isArray(data.items) && data.items.length) {
      clearItemRows();
      for (const item of data.items) addItemRow(item);
    }

    scanStatusEl.textContent = `Scanned ${data.items?.length ?? 0} item(s) — review before saving.`;
  } catch (err) {
    scanStatusEl.textContent = "Scan failed.";
  } finally {
    scanBtn.disabled = false;
  }
});

// --- Summary + receipts list ---

async function loadSummary() {
  const res = await fetch("/api/summary");
  const data = await res.json();
  capacityEl.textContent = formatMoney(data.tax_free_capacity_cents);
  totalQualifiedEl.textContent = formatMoney(data.total_qualified_cents);
  totalReimbursedEl.textContent = formatMoney(data.total_reimbursed_cents);
}

async function loadReceipts() {
  const res = await fetch(`/api/receipts?status=${state.status}`);
  const receipts = await res.json();
  renderReceipts(receipts);
}

function qualifiedCents(receipt) {
  return receipt.items
    .filter((i) => i.qualified)
    .reduce((sum, i) => sum + i.amount_cents, 0);
}

function renderReceipts(receipts) {
  rowsEl.innerHTML = "";
  emptyStateEl.hidden = receipts.length !== 0;

  for (const r of receipts) {
    const hasQualified = r.items.some((i) => i.qualified);
    const qCents = qualifiedCents(r);

    const statusBadge = !hasQualified
      ? '<span class="badge not-qualified">No qualified items</span>'
      : r.reimbursed
        ? '<span class="badge reimbursed">Reimbursed</span>'
        : '<span class="badge available">Available</span>';

    const fileCell = r.file_path
      ? `<a class="file-link" href="/uploads/${encodeURIComponent(r.file_path)}" target="_blank" rel="noopener">View</a>`
      : "—";

    const tr = document.createElement("tr");
    tr.className = "receipt-row";
    tr.innerHTML = `
      <td><button type="button" class="expand-btn">${state.expanded.has(r.id) ? "▾" : "▸"}</button></td>
      <td>${r.date}</td>
      <td>${escapeHtml(r.merchant)}</td>
      <td>${r.items.length}</td>
      <td>${formatMoney(r.amount_cents)}</td>
      <td>${formatMoney(qCents)}</td>
      <td>${statusBadge}</td>
      <td>${fileCell}</td>
      <td class="row-actions"></td>
    `;

    const actionsCell = tr.querySelector(".row-actions");

    if (hasQualified && !r.reimbursed) {
      const btn = document.createElement("button");
      btn.className = "reimburse-btn";
      btn.textContent = "Mark reimbursed";
      btn.addEventListener("click", () => markReimbursed(r.id, true));
      actionsCell.appendChild(btn);
    } else if (r.reimbursed) {
      const btn = document.createElement("button");
      btn.textContent = "Undo";
      btn.addEventListener("click", () => markReimbursed(r.id, false));
      actionsCell.appendChild(btn);
    }

    const delBtn = document.createElement("button");
    delBtn.className = "delete-btn";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => deleteReceipt(r.id));
    actionsCell.appendChild(delBtn);

    tr.querySelector(".expand-btn").addEventListener("click", () => {
      if (state.expanded.has(r.id)) state.expanded.delete(r.id);
      else state.expanded.add(r.id);
      renderReceipts(receipts);
    });

    rowsEl.appendChild(tr);

    if (state.expanded.has(r.id)) {
      const detailTr = document.createElement("tr");
      detailTr.className = "item-detail-row";
      const itemsHtml = r.items
        .map(
          (i) => `
            <tr>
              <td>${escapeHtml(i.description)}</td>
              <td>${escapeHtml(i.category)}</td>
              <td>${formatMoney(i.amount_cents)}</td>
              <td>${i.qualified ? '<span class="badge available">Qualified</span>' : '<span class="badge not-qualified">Not qualified</span>'}</td>
            </tr>
          `
        )
        .join("");
      detailTr.innerHTML = `
        <td></td>
        <td colspan="8">
          <table class="item-detail-table">
            <thead><tr><th>Item</th><th>Category</th><th>Amount</th><th>Qualified</th></tr></thead>
            <tbody>${itemsHtml}</tbody>
          </table>
        </td>
      `;
      rowsEl.appendChild(detailTr);
    }
  }
}

async function markReimbursed(id, reimbursed) {
  await fetch(`/api/receipts/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reimbursed }),
  });
  await refresh();
}

async function deleteReceipt(id) {
  if (!confirm("Delete this receipt?")) return;
  await fetch(`/api/receipts/${id}`, { method: "DELETE" });
  await refresh();
}

async function refresh() {
  await Promise.all([loadSummary(), loadReceipts()]);
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();

  const items = collectItemsFromForm();
  if (!items.length) {
    alert("Add at least one line item.");
    return;
  }

  const formData = new FormData(form);
  formData.set("items", JSON.stringify(items));

  const res = await fetch("/api/receipts", {
    method: "POST",
    body: formData,
  });

  if (res.ok) {
    form.reset();
    clearItemRows();
    addItemRow();
    scanStatusEl.textContent = "";
    await refresh();
  } else {
    const err = await res.json();
    alert(err.error || "Failed to add receipt");
  }
});

filterButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    filterButtons.forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.status = btn.dataset.status;
    loadReceipts();
  });
});

refresh();
