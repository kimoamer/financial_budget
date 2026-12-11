# Requirements Traceability and Final Gap Analysis

Sources:
- **PLAN**: FINANCIAL_REPORTS_IMPLEMENTATION_PLAN_AR, sections 7, 8, 11, 12 and 13.
- **R2**: IMPLEMENTATION_DECISIONS_R2, decisions D01–D07. Where R2 and PLAN disagree, R2 wins.
- **GAP**: BASELINE_AND_GAP_ANALYSIS, items G01–G16.
- **Legacy**: the 7 supplied Sekem Script Reports.

Evidence:
- **U** = unit or integration test, in `test_advanced_statements.py` (FB) or `test_cash_flow_financial_view.py` (cash).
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
| D02 | Explicit exceptions: net-zero mixed voucher, late opening, stale or duplicate source | Partial | Net-zero: U and UAT. Late opening: code only (ERPNext refuses it after a PCV). Stale scope and duplicate sources: they come from `reconcile_cash`; there is no new test |
| D02 | Optional comparable Last Year | **Not done** | No LY column in the Financial view. Workaround: run the same view for the prior period; each run has its own coverage status. Recorded as a v1 gap |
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
| D05 | Foreign budgets only with consistent base amounts | Partial | Code checks base currency, rate and amounts. **No test with a foreign Cash Budget** |
| D05 | Original and Revised are alternatives; an explicit revised 0 is kept; overlapping plans are rejected | Partial | Code reads `revised_amount` as stored (no fallback); overlaps are reported and not used. **No dedicated test** for revised 0 or overlap |
| D05 | No prorating; a cut line is not comparable | Done | U |
| D06 | Production depreciation not deducted twice; EBITDA only when identifiable | Partial / Data | Template: DEP below EBITDA, mapped by explicit rules; margins are marked unverified while anything is unclassified. Depreciation capitalised into inventory is not detected automatically (no evidence in GL); needs the accountant |
| D06 | Temporary Revenue (41500000): no hard-coded account or sign | Done (code) / Data | No account IDs in code; it stays Unclassified until mapped |
| D06 | No consolidation in v1 | Done | Company-level only |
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
| C02 transfer, transit, transfer with fee | Partial | Transfer and transfer with fee: UAT. **Cash-in-Transit not built** |
| C03 non-cash and related-party settlement | Done | UAT contra settlement not in cash; existing related_party tests (28) |
| C04 Manual Actual in Matrix | Done (by construction) | Financial view never reads Matrix or Manual Forecast; no dedicated test |
| C05 missing budget, unmapped, ambiguous | Done | U `test_unexplained_cash_is_shown_for_review...` |
| C06 duplicate, inactive, preview, cancelled source | Partial | Cancelled: UAT. Others rely on `reconcile_cash` exceptions (existing tests); no new test |
| C07 two offsetting errors, wrong bank | Partial | Relies on voucher-level exceptions from `reconcile_cash`; no new test |
| C08 receipt and payment netting to zero | Done | U and UAT (Dec 5) |
| C09 cash scope changed after classification | Partial | Code blocks "Complete" while a scope rebuild is pending; not tested |
| C10 FX, opening, late opening | Partial | FX: U and UAT (defect fixed). Opening: UAT. Late opening: code only |
| C11 Original/Revised 0, overlapping cash plans | Partial | Code; no test (see D05) |
| C12 cash app absent | Done | FB-only site: FB 65/65; link hidden; BS cash check says the app is absent |
| C13 cash scope different, currency precision | Partial | Scope check: UAT "Matched". Other precision not tested |

## 4. Plan §13: permissions, SQL and API review

No new `@frappe.whitelist` method was added in either app. The reports are reached only through `query_report` (role check on the report and its ref doctype). Every data read was reviewed for a guard placed before it:

| Read | Guard |
|---|---|
| Company | `frappe.has_permission("Company", "read", company, throw=True)` |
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

## 6. Remaining gaps (all recorded; none hidden)

1. Cash Financial view has no Last Year column (D02 optional, PLAN G2).
2. Cash tests missing for: foreign Cash Budget, revised 0, overlapping cash plans, cash scope change, Cash-in-Transit, other currency precision.
3. Opening settings `ignore_is_opening_check_for_reporting` and `ignore_account_closing_balance` not switched in a test.
4. Late opening entry: proven only in code (ERPNext v15 blocks it once a PCV exists).
5. Depreciation capitalised into inventory cannot be detected from the GL; EBITDA needs the accountant's confirmation (D06).
6. ERPNext 15.124.1 not run (static diff only).
7. Production data: mapping, sign and overlap impact, accountant review, volume and timing.
8. Browser Excel download not performed (CSV export tested through the API).
