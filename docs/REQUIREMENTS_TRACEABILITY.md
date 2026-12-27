# Requirements Traceability and Final Gap Analysis

Sources:
- **PLAN**: FINANCIAL_REPORTS_IMPLEMENTATION_PLAN_AR, sections 7, 8, 11, 12 and 13.
- **R2**: IMPLEMENTATION_DECISIONS_R2, decisions D01–D07. Where R2 and PLAN disagree, R2 wins.
- **GAP**: BASELINE_AND_GAP_ANALYSIS, items G01–G16.
- **Legacy**: the 7 supplied Sekem Script Reports.

Evidence:
- **U** = unit or integration test, in `test_advanced_statements.py` or `test_flexible_scope.py` (FB), or `test_cash_flow_financial_view.py` (cash).
- **X** = real Excel download over HTTP, parsed with openpyxl (`uat_excel.py`, TEST_RESULTS §8.5).
- **UAT** = `uat_verify.py` on the AMC documents (TEST_RESULTS §2).
- **UI** = browser test.
- **P** = permission run (TEST_RESULTS §2.4).

Status:
- **Done**: built and proven by the evidence named.
- **Partial**: built, but part of the requirement is unproven or missing (the gap is named).
- **Not done**: not built.
- **Data**: can only be closed on real data with the accountant.

A passed test is not counted as completion unless it tests the requirement itself.

## 1. R2 decisions

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| D01 | Disposable test site; versions and SHAs recorded; no other site touched | Done | `afs-test.local` and `afs-fbonly.local`; TEST_RESULTS header |
| D01 | Manufacturing fixture through normal documents (see the list in D01) | Done, except as noted | UAT, TEST_RESULTS §2.1. **Not built:** a Cash-in-Transit account, an ambiguous or unsupported cash source, monthly-distributed budgets (equal months used), a separate nested group CC under Production (Line A and Packaging are children of Production, one level). A late opening is refused by ERPNext after a PCV (recorded) |
| D01 | G0/G1/G2-CODE separate from DATA gates | Done | FINAL_ACCEPTANCE.md |
| D01 | Fixed snapshot for Before/After | Done (code) / Data | Policy Impact computes legacy and new on the same read. Real-data snapshot pending |
| D02 | No duplicate cash report; existing Cash Flow Statement gets a View | Done | U `test_budget_control_view_is_the_default_and_unchanged`; FB has no cash report |
| D02 | Budget Control stays the default and unchanged | Done | U, plus the 117 baseline tests unchanged |
| D02 | Financial view: company level, company currency, real direction × base amount, O/I/F, opening and closing from GL, FX only if evidenced, unclassified and difference, coverage | Done | U (7), UAT cash Jul–Nov (12 checks) |
| D02 | Treasury needs an accountant-approved section; disabled categories with movement shown | Done | U `test_sections_follow_the_ledger...` |
| D02 | Explicit exceptions: net-zero mixed voucher, late opening, stale or duplicate source | Partial | Net-zero: U (both legs and one classified leg) and UAT, now named with voucher and amount. Stale scope: U `test_scope_change_leaves_stale_classifications_and_blocks_complete`. Late opening: code only (ERPNext refuses it after a PCV). Duplicate sources: from `reconcile_cash` (existing tests) |
| D02 | Optional comparable Last Year | Done | "Show Last Year": same cash scope, same dates one year earlier, its own coverage status and exception list; fiscal-year length difference noted. U `test_last_year_same_scope_and_dates_with_its_own_coverage`; UAT 6 checks (LY closing 1,390,000 = BS) |
| D02 | Block bank, category, dimension and finance-book filters; deny users with restricted scope | Done | U `test_company_level_only`; P (Cost-Center-limited user denied) |
| D02 | No rebuild or sync on read | Done | Financial view only calls `reconcile_cash` and `summarize` (read-only) |
| D02 | FB workspace links to the cash report only when the cash app is present; no hard dependency either way | Done | UI; FB-only site: link hidden, FB suite 65/65 |
| D02 | Closing cash vs BS on the same scope | Done | BS `cash scope` check, UAT "Matched" |
| D03 | One deterministic resolver: explicit > Balance Must Be > natural; never actual-dependent | Done | U `test_deterministic_sign_does_not_depend_on_actual` |
| D03 | Company-scoped activation with a review note; legacy company unchanged | Done | U `test_activation_*`; UAT two companies |
| D03 | After activation, every consumer uses the same resolver: existing P&L, Advanced P&L, BBS planned profit and FB planned cash flow | Done | U `test_activation_is_company_scoped_and_existing_report_follows_it`. `planned_profit_from_budget` takes the company mode. FB planned cash flow reads the BBS profit |
| D03 | Read-only sign preview with deltas and affected submitted BBS | Done | Policy Impact report; U `test_activation_never_changes_a_submitted_plan` |
| D03 | No change to `Account.balance_must_be`, GL, Budget or submitted BBS | Done | U asserts accounts and stored BBS are unchanged |
| D03 | Negative input budget reviewed, not inverted twice | Done | U `test_advanced_pl_negative_budget_needs_review` |
| D04 | `get_budget_segments()` contract kept; detailed reader keeps CC | Done | Old 48 tests unchanged; U `test_parent_child_budget_overlap` |
| D04 | Normalized: overlap decided before the scope filter; child filter gets "Parent Budget / Allocation Not Confirmed" | Done | U; UAT Line A |
| D04 | Overlap check does not leak parent amounts to restricted users | Done | P (Sales Dept user sees no Production or Admin plan) |
| D04 | Parent-only amount with split destinations becomes Unallocated Plan | Done | U `test_advanced_pl_parent_budget_with_split_destination_is_unallocated` |
| D04 | Siblings are not parent coverage | Done | U `test_sibling_budget_is_not_parent_coverage` |
| D05 | Cash plan only from submitted, Base, Approved or Frozen budgets; Closed listed | Done | U `test_plan_only_from_approved_base_budgets_inside_the_period`; UAT plan vs actual |
| D05 | Foreign budgets only with consistent base amounts | Done | U `test_foreign_currency_budget_counts_only_with_verified_base_amounts` (USD 1.5 × 80 = 120; a corrupted base amount gives No Plan with a note) |
| D05 | Original and Revised are alternatives; an explicit revised 0 is kept; overlapping plans are rejected | Done | U `test_explicit_revised_zero_is_kept_not_replaced_by_the_original`, `test_overlapping_cash_budgets_give_no_plan_whatever_the_order`, `test_missing_plan_is_not_a_zero_plan` |
| D05 | No prorating; a cut line is not comparable | Done | U |
| D06 | Production depreciation not deducted twice; EBITDA only when identifiable | Partial / Data | Template: DEP below EBITDA, mapped by explicit rules; margins are marked unverified while anything is unclassified. Depreciation capitalised into inventory is not detected automatically (no evidence in GL); needs the accountant |
| D06 | Temporary Revenue (41500000): no hard-coded account or sign | Done (code) / Data | No account IDs in code; it stays Unclassified until mapped |
| D06 | No consolidation in v1 | Done | Several companies can be **combined** (TEST_RESULTS §9), never consolidated; the needs are in CONSOLIDATION_ROADMAP.md |
| D07 | Separate branches per app, no master edits, no push or merge | Done | See FINAL_ACCEPTANCE §5 |

## 2. Baseline gap register

| GAP | Status | How closed |
|---|---|---|
| G01 detailed reader | Done | `budget_reader.get_budget_rows` (CC kept); U |
| G02 actual-dependent contra | Done | Deterministic resolver; legacy kept until activation |
| G03 submitted BBS profit | Done (code) / Data | Never rewritten; Policy Impact lists stored vs corrected. Real BBS review pending |
| G04 PCV in P&L and LY | Done | UAT: LY of a later-closed year = 240,000; P&L = GL with PCV excluded |
| G05 opening and Account Closing Balance | Partial | BS uses ERPNext's own leaf balances, so it inherits both settings. UAT across 2 PCVs matches native. **The two settings (`ignore_is_opening_check_for_reporting`, `ignore_account_closing_balance`) were not switched in a test** |
| G06 parent/child overlap | Done | D04 rows above |
| G07 GL by account and CC = native | Done | U and UAT, including month, YTD, LY and a CC filter |
| G08 legacy mapper records | Data | Legacy mappings not migrated (no records supplied); new mapping per company |
| G09 permissions server-side | Done | P (30 checks: screen, export, Prepared Report) and SQL review (§4) |
| G10 unmapped cash included; all cash GL vouchers enumerated | Done | Financial view lists every cash voucher not in a section |
| G11 real direction, not budget effect | Done | U; UAT refunds and returns keep their sign |
| G12 reconciliation API on the deployed commit | Done | Present at b2ffd99 and used |
| G13 legacy hard-coded rules | Done | Template semantics kept, no hard-coded companies or accounts |
| G14 legacy CF not the baseline | Done | Validated against GL and scope |
| G15 runtime baseline | Done (test) / Data | Disposable site baseline done; production baseline pending |
| G16 obsolete contra test | Done | Old test kept (it asserts Legacy, still the default); new tests assert Deterministic |

## 3. PLAN acceptance cases (§11)

| ID | Status | Evidence |
|---|---|---|
| A01 shared salary on several CCs | Done | UAT: one Salary account goes to COGS_MFG, OPEX_SELL and OPEX_ADMIN by CC |
| A02 precedence and hidden rule | Done | U `test_mapping_precedence`, `..._parent_cost_center_covers_children` |
| A03 conflict and duplicate | Done | U `test_equal_rank_different_lines_is_conflict`, `test_mapping_validation` |
| A04 parent only, parent and child, child filter | Done | U and UAT |
| A05 No Plan, 0, plan-only, LY-only | Done | U; UAT LY-only line (2025 rent under G&A) |
| A06 actual +, −, 0 | Done | U |
| A07 contra without actual, negative budget | Done | U |
| A08 sign change with a submitted BBS | Done | U; Policy Impact |
| A09 LY closed by a PCV | Done | UAT |
| A10 unclosed years and openings | Done | UAT BS at 4 dates; unclosed 60,000 kept apart from the year's 30,150 |
| A11 non-calendar FY, partial period, LY | Done | UAT July FY, partial PCV, month and YTD LY |
| A12 annual BBS, month without a plan | Partial | U (BBS plan path); in UAT AMC has no BBS, and BS shows "No Plan" |
| A13 restricted company or CC | Done | P |
| A14 cancel, amend, back-dated | Done | UAT (no report cache exists) |
| A15 classification incomplete but net matches | Done | U `test_advanced_pl_matches_erpnext_and_discloses_unclassified` |
| A16 existing reports after the sign fix | Done | 48 old tests unchanged; U shows the intended delta after activation |
| C01 receipts, payments, returns | Done | UAT |
| C02 transfer, transit, transfer with fee | Done | UAT; U `test_cash_in_transit_moves_cash_without_a_flow`, `test_internal_transfer_with_bank_charge_keeps_only_the_charge` |
| C03 non-cash and related-party settlement | Done | UAT contra settlement not in cash; existing related_party tests (28) |
| C04 Manual Actual in Matrix | Done (by construction) | Financial view never reads Matrix or Manual Forecast; no dedicated test |
| C05 missing budget, unmapped, ambiguous | Done | U `test_unexplained_cash_is_shown_for_review...` |
| C06 duplicate, inactive, preview, cancelled source | Partial | Cancelled: UAT. Others rely on `reconcile_cash` exceptions (existing tests); no new test |
| C07 two offsetting errors, wrong bank | Partial | Relies on voucher-level exceptions from `reconcile_cash`; no new test |
| C08 receipt and payment netting to zero | Done | U and UAT (Dec 5) |
| C09 cash scope changed after classification | Done | U `test_scope_change_leaves_stale_classifications_and_blocks_complete` |
| C10 FX, opening, late opening | Partial | FX: U and UAT (defect fixed). Opening: UAT. Late opening: code only |
| C11 Original/Revised 0, overlapping cash plans | Done | U (see D05) |
| C12 cash app absent | Done | FB-only site: FB 65/65; link hidden; BS cash check says the app is absent |
| C13 cash scope different, currency precision | Partial | Scope check: UAT "Matched". Other precision not tested |

## 4. Plan §13: permissions, SQL and API review

One `@frappe.whitelist` method was added: `scope.get_scope_tree`, which feeds the scope selector. It reads Company and Cost Center through `frappe.get_list` (user permissions applied) and returns names only, no amounts. The reports are reached only through `query_report` (role check on the report and its ref doctype). Every data read was reviewed for a guard placed before it:

| Read | Guard |
|---|---|
| Company | `frappe.has_permission("Company", "read", company, throw=True)`, for every company of a reporting scope (`scope.resolve`) |
| Reporting scope (P&L) | `scope.resolve`: each cost center must belong to its company and to the user's permitted cost centers; "whole company" for a user limited by cost center becomes the permitted cost centers only, never the entries without one; same currency and template, compatible fiscal years |
| GL actuals (FB) | ERPNext `get_match_cond`/`build_match_conditions` on GL Entry, plus `apply_additional_conditions` |
| Budgets (plan) | `restricted_cost_centers(user)` trims plan to permitted CCs; overlap checked company-wide without returning amounts |
| BS, Policy Impact | `restricted_scope()` denies any user restricted on any doctype linked from GL Entry, Budget or Budget Account other than Company (Account, CC, Project, Finance Book, dimensions, ...) |
| Cash Financial view | The cash app's existing `check_reconciliation_access(company, ...)`, then refusal of any user restricted on a doctype linked from the sources it reads (Account, CC, Bank Account, Liquidity Category, Project, Branch, ...); bank, category, dimension and finance-book filters refused |
| Detail rows and drill-down | Built from the same permitted rows; the drill-down opens the standard General Ledger, which applies its own permissions |
| Export / Prepared Report | Same `execute`; P proves both deny the same users |

`frappe.get_all` (which ignores permissions) is used only for configuration (mapping rules, account tree, fiscal years). Business amounts are never read that way.

## 5. Plan §7 presentation and the legacy reports

| Item | Status |
|---|---|
| P&L line order of the legacy "Till Date" report, plus Income Tax and Net Profit | Done |
| BS lines of "B.S 2", including Leasing/Tamweel, deferred tax and balance check | Done (Difference line) |
| Ratios from totals, not summed | Done (U, UAT gross margin %) |
| Variance = Actual − Plan; Var % only when plan ≠ 0; favourable separate | Done (UI) |
| Filters: company, FY, month or range, Monthly/YTD, CC with children, LY, Plan | Done (UI) |
| No HTML inside exported values; currency declared | Done (status pills are formatter-only; currency fixed in this phase) |
| Legacy "P&L Totals" view (historical totals comparison) | **Not done**: LY and Plan columns cover the comparison; the legacy total-only layout was not reproduced |
| Legacy CF reports | Context only (R2 GAP G14) |

## 6. Gap closure (final code acceptance, document A)

| Item | Status | Evidence |
|---|---|---|
| A1 Cash tests: foreign Cash Budget (base amounts), explicit Revised 0, overlapping Cash Budgets, scope change and stale classifications, Cash-in-Transit, transfer with bank charge, Missing vs Zero Plan | Done | 9 new U tests in `test_cash_flow_financial_view.py` (16 in the module); each was checked to fail when its behaviour is removed |
| A2 Last Year in the Financial view | Done | D02 row above |
| A3 FX gain, Advanced P&L vs native P&L with Presentation Currency | Done (finding) | ERPNext core behaviour, not changed: TEST_RESULTS §8.3. Regression U `test_system_exchange_gain_is_kept_with_a_presentation_currency` proves no GL movement is lost in the Advanced P&L |
| A4 December "Classification Without Cash Effect" | Done (finding) | Data: a deliberate offsetting voucher, only one leg classified; code correct and conservative; exception kept and now names the voucher and amount. TEST_RESULTS §8.4 |
| A5 Excel download | Done | X: 13/13 cases (numeric cells, periods, filters in the header, permissions, scope) |
| A6 Performance on a larger synthetic set | Done (synthetic) | 9,991 GL rows, 16 cost centers: TEST_RESULTS §8.6. Not representative of production |
| A7 Rerun on final code | Done | TEST_RESULTS §1 |
| A8 The 8 pre-existing cash failures | Done (documented, not changed) | Root cause proven: TEST_RESULTS §8.2 |
| A10 Integration review | Done | FINAL_ACCEPTANCE §6 |

## 7. Flexible organizational reporting scope (document B)

| Requirement | Status | Evidence |
|---|---|---|
| Reuse the detailed reader, mapper, sign policy, templates and budget reader; no new engine | Done | `income_statement.build` keeps them; new `scope.py` only resolves the selection |
| Standard Company and Cost Center trees; no Profit Center DocType; trees unchanged | Done | No schema change |
| Tree selector: one or several companies, BUs, detailed CCs, whole company plus parts, parent company with authorised subsidiaries, exclusions, Select All / Clear, summary, partial state | Done | UI (TEST_RESULTS §9.3). Subsidiaries: UI with AFS Holding and two subsidiaries (TEST_RESULTS §10.1) |
| Views: Combined, By Company, By Business Unit, By Cost Center with display level, By Period (monthly, quarterly, yearly) | Done | U `test_by_business_unit`, `test_by_cost_center_and_display_level`, `test_by_company_and_by_period`; UI |
| Every view: Actual, Plan, LY, Variance and %, Growth %, ratios, Period/YTD, drill-down, Excel; selectable columns | Done | U; X; UI (drill-down opens the row's company) |
| Group includes children; parent + child counted once | Done | U `test_parent_and_child_selected_together`; mutation check (TEST_RESULTS §9.2) |
| Direct postings on a parent shown explicitly | Done for budgets / rule only for actuals | ERPNext refuses actual postings on group cost centers; parent budgets appear in a "(direct)" column. U `test_by_cost_center_and_display_level`, `test_unassigned_and_direct_rules` |
| Whole company includes entries without a cost center as "Unassigned Cost Center"; a CC selection does not | Done (rule) | ERPNext refuses P&L entries without a cost center (except PCV, excluded), so no GL row was planted: U `test_unassigned_and_direct_rules` checks the rule |
| Shared expenses shown separately, never allocated | Done | U `test_by_business_unit` (Shared Services column) |
| Cost Center Allocation not applied twice | Done | U `test_cost_center_allocation_is_counted_once` |
| Ratios from totals | Done | U (gross margin per BU) |
| Each company's mapping before aggregation; joined by line code; template check; unclassified shown; no company dropped | Done | U `test_by_company_and_by_period` (different mapping), `test_incompatible_templates_are_refused` |
| Legacy/new sign policy per company; never activated automatically | Done | The report always uses the deterministic resolver for itself (as before) and says what decided the signs; the company's mode is shown with the reports it counts for, and a released plan keeps its own signs (0.11.0); nothing is written |
| Budget: account + CC + company + period, overlap policy, Unallocated / Missing / Partial / explicit zero; no invented allocation; plan incomplete when some companies have none | Done | U `test_parent_budget_and_partial_plans` |
| Combined, never "Consolidated"; consolidation needs reviewed | Done | Message on every combined run; CONSOLIDATION_ROADMAP.md |
| Same currency only; fiscal years checked | Done | U `test_currency_and_fiscal_year_blocks` |
| Permissions server-side (company, CC, mapping, GL, budget, drill-down, export, Prepared Report); no leak through parent totals, Unallocated Plan or messages | Done | U `test_restricted_user_scope`; X (denied and restricted cases). Prepared Report is off for this report; if switched on it runs the same `execute` as the user |
| Read once; not per cost center; query count measured | Done | TEST_RESULTS §9.4 |
| 17 acceptance cases with independent expectations | Done | TEST_RESULTS §9.1 |

## 8. Final acceptance gates (2026-12-12, TEST_RESULTS §10)

| Requirement | Evidence | Status |
|---|---|---|
| Parent company with subsidiaries: whole group, part of it, a company or a sub cost center excluded, no double count | `uat_group.verify` 16 group checks against independent GL sums; browser: whole group 119,000, South excluded 78,000, North Plant 2 excluded 84,000 (TEST_RESULTS §10.1) | Done |
| User with some companies and some cost centers: report, detail, export, Prepared Report | `uat_group.verify` 14 checks; `uat_excel.py` 2 new cases over HTTP (§10.2) | Done |
| ERPNext opening and closing settings: no double profit or balance | `test_opening_and_closing_settings.py`, 4 combinations, PCV, late opening (§10.3) | Done |
| ERPNext 15.124.1 in a separate environment | `/home/frappe/bench-v15124`, site `afs-v15124.local`: FB 80/80, CM 1045 with 0 failures (§10.4) | Done |
| The 8 CM fixture failures: deterministic, untaxed Item Group, separate commit, assertions unchanged | CM `e4d0966`; 127/127 in the three modules (§10.5) | Done |
| Code review of the 10 areas | FINAL_ACCEPTANCE §7 | Done. The review found no defect; the browser run found one (unticked report checkboxes ignored), fixed in FB `f983d41` |

## 9. Remaining gaps (all recorded; none hidden)

1. ~~Opening settings not switched in a test~~: done (TEST_RESULTS §10.3).
2. Late opening entry: now tested where ERPNext allows it (no PCV yet, §10.3); after a PCV, ERPNext v15 refuses it (UAT records the refusal).
3. Depreciation capitalised into inventory cannot be detected from the GL; EBITDA needs the accountant's confirmation (D06).
4. ~~ERPNext 15.124.1 not run~~: run on a separate bench (TEST_RESULTS §10.4).
5. Production data: mapping, sign and overlap impact, accountant review, real volume and timing.
6. Cash: currencies with a precision other than 2 not tested.
7. Flexible scope: "Unassigned Cost Center" and direct actuals on a parent cannot be produced by normal ERPNext posting; only the rule is tested. Real imported history should be checked.
8. Flexible scope: the Advanced Balance Sheet and the cash view stay single-company.
9. Consolidation (eliminations, translation, NCI) not built: CONSOLIDATION_ROADMAP.md.
