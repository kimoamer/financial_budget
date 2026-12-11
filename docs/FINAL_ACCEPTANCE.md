# Final Acceptance: Advanced Financial Statements

Date: 2026-12-11.

**Verdict: Code acceptance PASSED** for G1-CODE (P&L, Balance Sheet) and G2-CODE (Direct cash, Financial view), with the gaps listed in §4.

**Production acceptance: NOT GIVEN, DATA ACCEPTANCE PENDING.** No production or shared site, copy or data was used (R2 D01). Nothing was merged, pushed or deployed.

## 1. Code acceptance

| Gate | Condition | Result |
|---|---|---|
| G0-CODE | Disposable site, pinned versions, baseline tests, fixture through normal documents | PASSED. `afs-test.local`; baseline FB 48, cash 117 (7 modules) and 1029 (whole app, 8 pre-existing failures); AMC manufacturing UAT data |
| G1-CODE | Actual = native on month, YTD and LY; profit split; plan source and status; precedence, signs, PCV, openings and permissions; documented deltas; drill and export | PASSED. FB 65/65; UAT 130/130 (P&L and BS: 103 checks); permissions 30/30; UI |
| G2-CODE | Same cash scope from opening to closing and in the BS; all movements explained; difference within tolerance; net-zero coverage; separate status per column | PASSED for Actual and Plan, on fixtures and UAT. **No LY column** (§4) |

The full lists are in REQUIREMENTS_TRACEABILITY.md, and the hand-worked expectations in TEST_RESULTS.md §2.2.

Reconciliation results on the AMC UAT data:

| Check | Result |
|---|---|
| Advanced P&L Net (YTD Nov) = GL = ERPNext P&L | 30,150 = 30,150 = 30,150 |
| Advanced P&L Net (Nov) = GL | −2,000 = −2,000 |
| Advanced P&L, Line A = GL of Line A | −28,000 = −28,000 |
| BS total assets = GL = ERPNext BS, at 4 dates (2025-06-30, 2025-12-31 partial PCV, 2026-06-30, 2026-11-30) | Equal at every date; difference 0 |
| Unclosed prior profit + year profit = ERPNext's profit rows, without double counting PCV-closed profit | 60,000 + 30,150 (Nov 2026); 0 + 60,000 (Jun 2026); 0 + 0 (Dec 2025) |
| BS cash = Trial Balance cash = Cash view closing | 1,763,150 (all three) |
| Cash view: opening + sections + FX = closing; no difference row | 1,350,000 + 87,150 − 120,000 + 444,000 + 2,000 = 1,763,150 |
| Balancing plug | None; Unclassified 0 in all statements |

## 2. What changed in this final phase

All eight defects are in TEST_RESULTS §3. The most important fix concerned the cash view: an exchange revaluation was wrongly treated as a hidden receipt and payment, so a correct period was reported as Incomplete. A regression test now proves the fix.

The other seven were:
- report currency;
- the drill-down period;
- the General Ledger filter key;
- the company filter in the mapping grid;
- the fixture fiscal-year lookup;
- section rows showing 0.00;
- links between the two workspaces.

Arabic translations were also added for both apps.

## 3. Production acceptance: data gates (owner: accountant and site owner)

Each gate runs on an authorised, sanitised production copy:
1. **Versions.** Run on the production ERPNext and Frappe versions; rerun both suites.
2. **Mapping.** For each company, Advanced P&L Unclassified = 0 and "Matched" for every month of a closed year and of the current year.
3. **Signs.** Run Policy Impact per company and fiscal year:
   - set explicit Plan Sign Policies for the flagged accounts, including Temporary Revenue (D06);
   - review every listed submitted Budgeted Balance Sheet through the normal workflow;
   - then activate Deterministic.
4. **Overlap.** Review the overlap rows, decide whether child budgets are real allocations (D04 business decision), then activate Normalized.
5. **Balance Sheet.** At each month end:
   - the difference and the profit check are 0;
   - cash scope is Matched, or the scope difference is explained by named accounts.
6. **Cash.**
   - Set the section of every Treasury category.
   - Clear the reconciliation exceptions for the period.
   - Coverage must be Complete.
   - Compare with the accountant's statement.
   - Check the stale-scope warning.
7. **Depreciation and EBITDA.** The accountant confirms whether production depreciation is capitalised into inventory (D06).
8. **Performance.** Time the reports on a production-size GL.
9. **Permissions.** Run them with the real roles. Accounts Manager needs a cash role for the cash report (TEST_RESULTS §4.2).
10. **UI.** Do a real Excel download from the browser.

## 4. Known gaps accepted for v1 (not blockers for code acceptance)

These are taken from REQUIREMENTS_TRACEABILITY §6:
- No LY column in the cash Financial view. Run the prior period separately.
- Missing cash tests: foreign Cash Budget, revised 0, overlapping cash plans, scope change, Cash-in-Transit, other precision.
- ERPNext opening settings were not switched in a test.
- The late opening entry is proven in code only.
- Embedded depreciation needs the accountant.
- ERPNext 15.124.1 was not run.
- There was no browser Excel download.

## 5. Branches and commits (local only)

| App | Branch | Base | Commits |
|---|---|---|---|
| financial_budget | `feature/advanced-statements` | `2765346` | `e30dd66` (found on the branch at the start of this phase; contains the first implementation) and the final-phase commits |
| erpnext_cash_management | `feature/cash-flow-financial-mode` | `b2ffd99` | Final-phase commits |

Nothing was pushed or merged. No existing site was changed.

The two disposable sites were made for this work and can be dropped by the owner:
- `afs-test.local`;
- `afs-fbonly.local`.

The bench-wide `maintenance_mode: 1` in `common_site_config.json` predates this work and was left as it was.
