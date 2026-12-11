# Final Acceptance: Advanced Financial Statements

Date: 2026-12-11.

**Verdict: Code acceptance PASSED** for G1-CODE (P&L, Balance Sheet) and G2-CODE (Direct cash, Financial view), after the gap-closure round (document A) and with the flexible reporting scope of the Advanced P&L (document B). Remaining gaps are in §4.

**Production acceptance: NOT GIVEN, DATA ACCEPTANCE PENDING.** No production or shared site, copy or data was used (R2 D01). Nothing was merged, pushed or deployed.

## 1. Code acceptance

| Gate | Condition | Result |
|---|---|---|
| G0-CODE | Disposable site, pinned versions, baseline tests, fixture through normal documents | PASSED. `afs-test.local`; baseline FB 48, cash 117 (7 modules) and 1029 (whole app, 8 pre-existing failures); AMC manufacturing UAT data |
| G1-CODE | Actual = native on month, YTD and LY; profit split; plan source and status; precedence, signs, PCV, openings and permissions; documented deltas; drill and export | PASSED. FB 78/78 (final code); UAT 138/138; permissions 30/30; Excel 13/13; UI |
| G2-CODE | Same cash scope from opening to closing and in the BS; all movements explained; difference within tolerance; net-zero coverage; separate status per column | PASSED for Actual, Plan and Last Year, on fixtures and UAT. Cash module 16/16 |
| Flexible scope (Advanced P&L) | Several companies, BUs and cost centers; each amount once; mapping per company; same currency; server-side permissions; read once | PASSED. 12 acceptance tests covering the 17 cases; UI; Excel; synthetic volume 9,991 GL rows (TEST_RESULTS §9) |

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

**Gap closure (document A):**
- Cash Financial view: Last Year column on the same scope and dates, with its own coverage; exceptions listed by voucher and amount; plan totals that are partial say so; overlapping or inconsistent foreign plans give no plan instead of a guess.
- 9 new cash tests and 1 FX regression test (TEST_RESULTS §8.1, §8.3).
- Findings, with no code hidden or changed in core: ERPNext's presentation currency drops system FX gains (§8.3); the December exception is a real data case (§8.4); the 8 pre-existing cash failures come from a 15 % item tax picked up by their test helper (§8.2).
- Real Excel download over HTTP, synthetic volume measurement.

**Flexible reporting scope (document B):** a scope selector (company and cost center trees, exclusions, partial states), views by company, business unit, cost center (with level) and period, growth %, selectable columns, drill-down to the row's company. "Combined", never "Consolidated" (CONSOLIDATION_ROADMAP.md).

Document A asked for no new features; document B is one. They were delivered as separate commits so each can be reviewed or reverted on its own.

Earlier defects of this phase remain fixed (TEST_RESULTS §3).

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

The full list is REQUIREMENTS_TRACEABILITY §8. In short:
- ERPNext opening settings were not switched in a test; the late opening entry is proven in code only.
- Embedded depreciation needs the accountant.
- ERPNext 15.124.1 was not run.
- Cash currencies with a precision other than 2 not tested.
- Flexible scope: "Unassigned Cost Center" and direct actuals on a parent cannot come from normal ERPNext posting, so only the rule is tested; check imported history. Balance Sheet and cash view stay single-company. No consolidation.
- Performance was measured on synthetic data only.

## 5. Branches and commits (local only)

| App | Branch | Base | Commits |
|---|---|---|---|
| financial_budget | `feature/advanced-statements` | `2765346` | `e30dd66` (found on the branch at the start of this phase; contains the first implementation) and the final-phase commits |
| erpnext_cash_management | `feature/cash-flow-financial-mode` | `b2ffd99` | Final-phase commits |

Nothing was pushed or merged.

One unintended write to an existing site: during the Excel test a development server started without `--site` served the bench default `site.local`, and two failed-login attempts for `uat.amc.full@example.com` were recorded in its Activity Log (2026-12-11 21:24:27 and 21:24:32). No other record was written there. They were left in place for the site owner to decide; the server was restarted bound to `afs-test.local`.

The two disposable sites were made for this work and can be dropped by the owner:
- `afs-test.local`;
- `afs-fbonly.local`.

The bench-wide `maintenance_mode: 1` in `common_site_config.json` predates this work and was left as it was.

## 6. Final integration review

| Check | Result |
|---|---|
| No duplicate cash engine or report | FB has no cash report or reconciliation code. The Financial view is a View of the existing Cash Flow Statement and calls the existing `reconcile_cash`/`summarize` |
| Legacy kept for companies not activated | Mapping sign and overlap modes default to Legacy; the 48 original FB tests pass unchanged; UAT two-company check (Legacy company unchanged) |
| Approved budgets and documents not modified | No save, submit, set_value or SQL write in the report code (grep of `advanced_statements/`, the P&L report and `cash_flow_financial.py`); tests assert stored BBS and accounts unchanged |
| Cash Management not a mandatory dependency of FB | `required_apps` = frappe, erpnext; the one import is behind `"erpnext_cash_management" in frappe.get_installed_apps()`; FB-only site: full FB suite passes |
| No ERPNext or Frappe core change | `git status` clean in `apps/frappe` (15.121.3, `0b282e81ef`) and `apps/erpnext` (15.121.6, `4cea6a7f83`) |
