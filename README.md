# HSA Manager

A local web app for tracking HSA (Health Savings Account) receipts and knowing exactly how much you can withdraw tax-free right now.

## Why

HSA withdrawals are tax-free at any time for qualified medical expenses, with no annual deadline — as long as you haven't already reimbursed yourself for that expense. That means your real "tax-free withdrawal capacity" is just the sum of qualified expenses you've paid for but haven't reimbursed yet. This app tracks that number automatically.

## Features

- **Receipt tracking** — log purchases with date, merchant, line items, and an optional photo/scan of the receipt
- **AI-powered scanning** — upload a photo of a receipt and Claude extracts the line items automatically, classifying each one as an IRS-qualified medical expense (IRS Publication 502) or not
- **Per-item classification** — a single receipt can mix qualified and non-qualified items (e.g. a grocery run with bandages and OTC medication alongside regular groceries); only the qualified items count
- **Tax-free withdrawal capacity** — a live dashboard showing the total you can withdraw tax-free right now, total qualified spend, and amount already reimbursed
- **Reimbursement tracking** — mark receipts as reimbursed once you've withdrawn the funds, removing them from your available capacity

## Stack

- **Backend**: Flask + SQLite
- **AI**: Anthropic API (Claude) for receipt OCR and structured extraction
- **Frontend**: vanilla HTML/CSS/JS, no build step

## Setup

```bash
pip install -r requirements.txt
```

Copy your Anthropic API key into `.env`:

```
ANTHROPIC_API_KEY=sk-ant-...
```

Run it:

```bash
python app.py
```

Then open `http://127.0.0.1:5000`.

## Notes

- Single-user, local-only — no authentication, not intended to be exposed beyond localhost.
- `.env`, `hsa.db`, and `uploads/` are gitignored since they hold your API key and personal financial data.
