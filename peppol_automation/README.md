# Belgian Peppol Accounting Automation

Production-ready Odoo 19 addon for Belgian SMEs that adds:

- Peppol-driven vendor bill intake automation hooks
- Belgium-oriented vendor matching by VAT, company number, Peppol identifier, IBAN, and name fallback
- Strong duplicate detection with false-positive handling
- Threshold-based vendor bill approvals with level 1 / level 2 separation
- Operations exception dashboard for accounting teams
- Reconciliation helper fields for structured communication and bank matching readiness
- Optional Documents integration when `documents` is installed

## Notes

- The addon is installable on Community and Enterprise.
- If the Enterprise `documents` module is installed, linked document creation and folder selection are enabled automatically.
- The addon extends the core `account_peppol` reception flow without replacing Odoo's standard EDI import pipeline.

## INSTALL NOTES

- Required base apps: Accounting, Purchase, Belgian Localization, Peppol (`account_peppol`), and Mail. Documents integration is available automatically when the Enterprise `documents` app is present.
- Menus: `Accounting -> Vendors -> Belgian E-Invoicing Ops`, with dashboard, exceptions, pending approvals, and automated bills entries.
- Configuration: open `Accounting -> Configuration -> Settings`, then use the `Belgian E-Invoicing` block to set the default purchase journal, approval thresholds, vendor matching mode, duplicate policy, and optional Documents workspace/folder.
- Approval and posting guard: bills below threshold 1 auto-approve, bills from threshold 1 up to threshold 2 need level 1 approval, and bills at or above threshold 2 need level 1 plus level 2 approval. Posting is blocked until the required approvals are complete unless a Belgian E-Invoicing Manager uses the explicit override-and-post action.
