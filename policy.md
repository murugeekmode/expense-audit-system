# Corporate Expense Policy

This file defines the expense rules the audit system enforces. It has two parts:

1. **Structured Caps** — machine-readable per-category dollar limits, checked
   exactly and instantly in code. Edit the numbers; keep the `- Category: $Amount`
   format.
2. **Policy Notes** — free-form rules in plain English, interpreted by the
   reasoning model. Use this for anything that isn't a simple dollar cap.

Any policy violation flags the expense report for human review (it never
auto-rejects and never silently approves).

---

## Structured Caps

These are per-item maximums by category. An expense line item whose amount
exceeds the cap for its category is flagged. Format must stay as
`- <Category>: $<number>` (one per line).

- Meals: $75
- Hotel: $300
- Taxi: $100
- Parking: $50
- Airfare: $1000

---

## Policy Notes

Free-form rules below are read by the reasoning model and applied with judgment.
Write them in plain English. Examples:

- Alcohol is not reimbursable; flag any receipt whose line items include
  alcoholic beverages (wine, beer, cocktails, spirits).
- Meals claimed on weekends require a business justification note.
- Any single expense over $500 requires manager pre-approval; flag if the
  report does not mention such approval.
