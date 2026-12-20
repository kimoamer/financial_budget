# Test Results: Advanced Financial Statements (final phase)

Run date: 2026-12-11. Sites:
- `afs-test.local`: disposable; both apps installed.
- `afs-fbonly.local`: disposable; Financial Budget without Cash Management.

No other site was installed into, migrated or written to.

| Component | Revision |
|---|---|
| Frappe | 15.121.3 (`0b282e81ef`) |
| ERPNext | 15.121.6 (`4cea6a7f83`) on the main bench; **15.124.1** (`4e0dce9`) on a separate bench (§10.4) |
| financial_budget | base `2765346`, branch `feature/advanced-statements` |
| erpnext_cash_management | base `b2ffd99`, branch `feature/cash-flow-financial-mode` |

## 1. Regression suites

Final run on the final code of both branches (after all code, translation, workspace and test changes):

| Suite | Site | Original code (base SHA) | Final code |
|---|---|---|---|
| Financial Budget, full app | afs-test.local | 48 tests, OK | **80 tests, OK** (48 old + 18 advanced statements + 12 flexible scope + 2 opening and closing settings) |
| Financial Budget, full app | afs-fbonly.local (no Cash Management) | n/a | **80 tests, OK** |
| Cash Management, full app | afs-test.local | 1029 tests: 8 failures, 91 skipped | **1045 tests, OK**, 91 skipped (1029 old + 16 new); the 8 fixture failures fixed in CM `e4d0966` (§10.5) |
| Cash Management, `test_cash_flow_financial_view` | afs-test.local | n/a | **16, OK** |
| UAT (`uat_verify.run`) | afs-test.local | n/a | **138 / 138** |
| Permissions (`uat_verify.run_permissions`) | afs-test.local | n/a | **30 / 30** |
| Excel over HTTP (`uat_excel.py`) | afs-test.local | n/a | **16 / 16** |
| Parent company group and restricted group user (`uat_group.verify`) | afs-test.local | n/a | **30 / 30** |
| ERPNext 15.124.1: FB / CM / UAT / permissions / group | afs-v15124.local | n/a | **80 OK / 1045 with 0 failures / 138 / 30 / 30** (§10.4) |

Incident on the FB-only site, fixed: in the first final run, the new currency test created a "United States" company. ERPNext's regional setup for a new country adds custom fields; that DDL commits the open transaction, so the flexible-scope fixtures (4 test companies, 18 GL rows, 3 budgets, 3 mappings, 2 fixture fiscal years) were committed on the disposable `afs-fbonly.local`, and 2 tests errored there. They were removed with ERPNext's Transaction Deletion Record and the companies, fiscal years and budgets deleted; nothing of them remains. The 5 regional custom fields stay (ERPNext adds them for any US company). The test now uses country Egypt for its USD company, and the FX test creates the Customer party type when a site has none. Both sites then passed 78/78 with nothing left behind. `afs-test.local` was not affected.

How the runs were made:
- Original code was run from a `git archive` of the base SHA placed first on `PYTHONPATH`. The same site and data were used.
- The cash failure lists of both runs were sorted and compared with `diff`; they are identical.

**The 8 Cash Management failures are pre-existing.** They are in:
- `test_bank_statement_end_to_end` (4);
- `test_incoming_cheques_from_statement` (3);
- `test_bank_statement_real_scenarios` (1).

They fail the same way on the untouched base code (for example `22500.0 != 0.0`, bank statement closing). None touches a file changed here. They are recorded for the Cash Management owner and were not fixed (out of scope).

**75 earlier errors (environment, not code).** The first full cash run had 75 more errors:
- `Could not find Fiscal Year: 2026` (24);
- `Year start date ... overlapping with _Test Fiscal Year 2026` (51).

Cause: the cash tests need a calendar fiscal year named `2026`, and ERPNext's test records had created one named `_Test Fiscal Year 2026`. On the disposable site only, the year was recreated as `2026` with the same companies. The original and changed code then give identical results.

### Why "111" and "117"

There was never a change from 111 to 117 tests. "111 of 111" in an earlier status note was an addition error. The baseline logs show 117 tests in the 7 modules chosen as the Cash Management baseline, the same before and after the change:

| Module | Tests |
|---|---|
| cash_flow_statement | 2 |
| reconciliation | 14 |
| account_scope | 25 |
| canonical_actual | 3 |
| related_party | 28 |
| category_budget_effect | 39 |
| controls_v2 | 6 |
| **Total** | **117** |

The whole Cash Management app has 1029 tests (1045 with the 16 of the Financial view module).

## 2. End-to-end UAT with real documents (`financial_budget/tests/uat_manufacturing.py`, `uat_verify.py`)

### 2.1 Data

The UAT company is **AFS Manufacturing Co (AMC)**, in EGP, with a July–June fiscal year (a non-calendar year). All data is built by normal document submission, with no direct GL rows:

| Fiscal year | State | Documents |
|---|---|---|
| AMC 2024-2025 | **Closed** by a Period Closing Voucher (PCV) | Capital 1,000,000; Sales Invoice 200,000 and its Payment Entry; salaries 50,000 |
| AMC 2025-2026 | **Partly closed**: a PCV for Jul–Dec 2025, Jan–Jun 2026 open | Sales Invoice 300,000 and receipt; rent 60,000 (closed half). Sales Invoice 100,000 unpaid; salaries 40,000 (open half) |
| AMC 2026-2027 | **Open, current**: about 60 documents | See below |

AMC 2026-2027 contains:
- **Financing:** a bank loan of 500,000.
- **Machinery:** a Purchase Invoice of 120,000 and its payment. An Asset with 60-month straight-line depreciation, posted by ERPNext's `make_depreciation_entry` (5 × 2,000).
- **Supplier advance:** 20,000, allocated automatically to a stock Purchase Invoice for raw material 10,000 @ 10 and packing 5,000 @ 2; the supplier was then paid 90,000.
- **Salaries:** 75,000 on one Salary account spread over four cost centers (Line A, Packaging, Admin, Sales Dept).
- **Manufacture:** a Stock Entry from the BOM (FG = 2 RM + 1 PK) producing 4,000 FG, with 12,000 additional cost (Expenses Included In Valuation).
- **Local sales cycle:** a customer advance of 30,000. A Sales Invoice for 2,000 FG @ 60 with 10% discount accounting, with the advance allocated, then a receipt of 78,000. A return of 200 units, with a refund Payment Entry of 10,800.
- **Export sale:** a Sales Invoice for USD 2,000 at rate 48, collected at 50 into the USD bank. The realized gain of 4,000 was booked by ERPNext.
- **Transfers:**
  - an Internal Transfer Payment Entry (Bank → Cash 20,000);
  - a Bank Entry transferring 10,000 to cash with a bank charge of 50.
- **Purchase return:** a debit note for packing 500 @ 2, with the supplier refund received.
- **Non-cash settlement:** a utility Purchase Invoice of 15,000, settled by a Contra Entry against the customer's receivable.
- **Interest, loan repayment and tax:** interest 6,000; a loan repayment of 50,000; income tax 8,000.
- **Cheque:** a Payment Entry in mode Cheque for 85,000 (number CHQ-778812), cleared on 2026-11-25.
- **Cancel and amend:** a Sales Invoice of 5,000 was cancelled and amended to 6,000.
- **Foreign exchange:**
  - An Exchange Rate Revaluation of the USD bank at 51 (gain 2,000).
  - A USD receipt was posted wrong, then cancelled and re-entered: the first build left the invoice rate off the reference row and ERPNext booked a 98,000 gain.
- **Back-dated entry:** marketing 3,000 dated 2026-08-31, posted last.

After 30 Nov:
- an offsetting voucher on 2026-12-05 (receipt 5,000 and payment 5,000 on the same bank account);
- two entries that ERPNext refused, which the UAT records:
  - an opening entry dated after a PCV: *"A Period Closing Voucher is already submitted and an Opening Entry can no longer be created"*;
  - a back-dated entry into the closed half-year: *"Books have been closed till the period ending on 12-31-2025"*.

**Plans.**
- Budgets for AMC 2026-2027 (no monthly distribution, so equal months):

| Cost center | Account | Annual budget |
|---|---|---|
| Production (parent) | Salary | 480,000 |
| Line A (child) | Salary | 360,000 |
| Admin | Salary | 240,000 |
| Admin | Utility | 120,000 |
| Sales Dept | Local Sales | 1,200,000 |
| Sales Dept | Marketing | 60,000 |
| Sales Dept | Salary | 180,000 |

- An approved Cash Budget for Jul–Nov: collections 300,000; machinery −100,000.

**Mapping.**
- AMC uses 22 rules, with Deterministic signs and the Normalized overlap policy. A review note is recorded.
- The second company **AFS Legacy Trading** stays on Legacy/Legacy. It has a sale of 50,000 and a discount of 5,000, the discount mapped without an explicit sign.

### 2.2 Expected results (worked by hand from the documents, not from the code)

**P&L, AMC 2026-2027, YTD to November (Jul 1–Nov 30 2026)**

| Line | Working | Expected |
|---|---|---|
| Export Sales | 2,000 USD × 48 | 96,000 |
| Local Sales | 2,000 × 60 = 120,000 − return 200 × 60 = 12,000 + amended invoice 6,000 | 114,000 |
| Discounts | 12,000 − 1,200 on the return | 10,800 |
| Net Revenue | 96,000 + 114,000 − 10,800 | 199,200 |
| Raw & Packing (COGS) | (2,000 − 200 + 1,000) FG × 25 valuation | 70,000 |
| Manufacturing overheads | salaries Line A 30,000 + Packaging 10,000 − absorbed 12,000 | 28,000 |
| Gross Profit | | 101,200 |
| Selling & Marketing | salary 15,000 + marketing 3,000 (back-dated) | 18,000 |
| General & Administration | salary 20,000 + utility 15,000 + bank charge 50 | 35,050 |
| EBITDA | | 48,150 |
| Depreciation | 120,000 / 60 × 5 | 10,000 |
| Interest | | 6,000 |
| Currency difference | realized (50 − 48) × 2,000 = 4,000 + revaluation (51 − 50) × 2,000 = 2,000; a gain | −6,000 (shown as a negative cost) |
| Profit Before Tax | | 38,150 |
| Income Tax | | 8,000 |
| **Net Profit** | | **30,150** |
| Plan YTD (5/12) | Local Sales 500,000; Manufacturing overheads 200,000 (parent counted once); Selling 100,000; G&A 150,000 | Net plan 50,000 |
| Last Year (Jul–Nov 2025, later closed) | sales 300,000 − rent 60,000 | 240,000 |
| November only | Local Sales 6,000 − depreciation 2,000 + FX 2,000 − tax 8,000 | −2,000 (Last Year −60,000) |
| Cost center Line A | salaries 30,000 − absorbed 12,000 + depreciation 10,000 | Net −28,000 (see note) |

Note: the first hand figure for Line A was −40,000. The GL shows that ERPNext credits the absorbed overhead to the Stock Entry's cost center (Line A). The expectation was corrected from the GL; the code was not involved.

**Balance sheets**

| Date | Case | Expected |
|---|---|---|
| 2026-11-30 | Open year, plus an unclosed half of the prior year | Fixed assets 110,000; inventory 51,000 (RM 20,000 + PK 1,000 + FG 30,000); receivables 6,000; cash 1,763,150. Total assets **1,930,150**. Loan 450,000; capital 1,000,000; retained earnings 390,000; **unclosed prior profit 60,000**; **year profit 30,150**. Difference 0 |
| 2026-06-30 | End of a partly closed year | Cash 1,350,000; receivables 100,000; total 1,450,000. Retained earnings 390,000; year profit **60,000** (only the open Jan–Jun half); unclosed 0 |
| 2025-12-31 | Date of the partial PCV | Cash 1,390,000. Retained earnings 390,000 (150,000 + 240,000); year profit **0** (no double count) |
| 2025-06-30 | End of a fully closed year | Cash 1,150,000. Retained earnings 150,000; year profit 0 |

**Direct cash flow, Jul 1–Nov 30 2026**

| Line | Working | Expected |
|---|---|---|
| Operating | Collections 293,000 (30,000 + 78,000 + 100,000 + 85,000); refunds −10,800; suppliers −110,000; supplier refund +1,000; operating costs −78,050; tax −8,000 | 87,150 |
| Investing | Machinery | −120,000 |
| Financing | Loan +500,000 − 50,000; interest −6,000 | 444,000 |
| Effect of exchange rates | Revaluation, not a cash flow | 2,000 |
| Opening → closing | 1,000,000 + 200,000 − 50,000 + 300,000 − 60,000 − 40,000 = 1,350,000 → **1,763,150** | |

- Plan: collections 300,000 against actual 293,000; machinery −100,000 against −120,000.
- Dec 1–10: the offsetting voucher must make the statement **Incomplete**.

### 2.3 Results: 130 checks, 130 passed (`private/files/amc_uat_results.json`)

| Case | Checks | Result |
|---|---|---|
| P&L YTD: every line's actual, plan, variance and Last Year; gross margin % | 34 | PASS |
| P&L Net = GL (P&L accounts, PCV excluded) = ERPNext Profit and Loss | 2 | PASS |
| No unclassified amount, so no balancing plug | 1 | PASS |
| P&L November (month view) and its Last Year; Net = GL | 8 | PASS |
| P&L cost center Line A = GL of Line A. The child budget is not added (Parent Budget / Allocation Not Confirmed) | 5 | PASS |
| Overlap policy for scope Line A: Legacy counts the child; Normalized keeps it for review | 2 | PASS |
| Drill-down rows sum to their line; every row names its mapping rule | 4 | PASS |
| Balance sheets at the 4 dates, every expected line | 39 | PASS |
| Each date: total assets = GL = ERPNext Balance Sheet; unclosed + year profit = ERPNext's profit rows; difference 0 | 16 | PASS |
| Cash = Trial Balance closing; Trial Balance debit = credit | 2 | PASS |
| BS drill-down rows sum to their lines | 3 | PASS |
| Cash view Jul–Nov: sections, FX, opening and closing, plan and actual, no difference row, net change = GL on cash accounts | 12 | PASS |
| Cash view Dec 1–10: the net-zero voucher is reported; Incomplete | 1 | PASS |
| Two companies: policies kept per company; Legacy company = its own GL; AMC unchanged | 6 | PASS |
| Coverage: cancelled vouchers excluded; every posted account and cost center mapped; the net-zero voucher present | 3 | PASS |

### 2.4 Permissions: 30 checks, 30 passed (`private/files/amc_uat_permissions.json`)

The checks go through the real entry points:
- `frappe.desk.query_report.run` (screen);
- `export_query` (export);
- `generate_report_result` run as the owner (what a Prepared Report job runs).

| User | P&L | BS | Policy Impact | Cash Financial view |
|---|---|---|---|---|
| AMC, full company | ok | ok | ok | ok |
| Other company only | denied | denied | denied | denied |
| AMC, Cost Center = Sales Dept | ok, **Sales Dept only** | denied | denied | denied |
| No report role | denied | denied | denied | denied |

For the Sales-Dept-limited user:
- Net equals the GL of Sales Dept (−18,000).
- Detail rows show only Sales Dept.
- The plan shows only Sales Dept budgets (500,000); there is no Production or Admin plan.
- Filtering on Admin shows nothing.
- An exported P&L does not contain the company net (30,150).

Exports:
- The full user's BS export contains 1,930,150.
- The Sales Dept user and the other-company user are refused export.

Prepared Report:
- Allowed for the full user.
- **Error** (with the same permission message) for the Sales Dept user and the other-company user.

### 2.5 Real UI test (Chrome, `bench serve` of afs-test.local on port 8011)

Checked on screen:
- Filters, YTD and Month views, Last Year, Plan, variance and variance %, Favourable pill, ratios.
- The multi-select cost center filter (Line A, −28,000).
- Drill-down from a detail amount to the General Ledger, with the right period and cost center. It showed depreciation 2,000 = GL.
- The Balance Sheet summary cards.
- The cash Financial view: Coverage Complete, difference 0.
- Policy Impact.
- The Arabic UI.
- The mapping form.
- The Export menu is present. No file was downloaded; export itself is tested through the API, §2.4.

## 3. Defects found and fixed in this phase

| # | Defect (how found) | Fix | Test |
|---|---|---|---|
| 1 | The cash Financial view flagged an Exchange Rate Revaluation journal as a "net-zero receipt/payment", so coverage was wrongly Incomplete (UAT) | A hidden offsetting voucher now nets to zero in both account and company currency. A revaluation (zero only in its own currency) stays the FX effect, matching `get_gl_revaluation` | `test_exchange_revaluation_is_the_fx_effect_not_a_hidden_flow`: fails without the fix, passes with it |
| 2 | All four reports showed amounts in the system default currency (USD "$") for an EGP company (UI) | Currency columns use the company currency on every row; summary cards and messages too | UI, UAT |
| 3 | The P&L drill-down opened the General Ledger without the report period (UI) | Detail rows carry the period. The General Ledger filter key updated to v15 `categorize_by` | UI |
| 4 | The mapping rule grid offered accounts and cost centers of every company (UI) | Form script filters both by the mapping's company | UI |
| 5 | Test fixture took any fiscal year with the same dates (another company's), so 10 test errors appeared once UAT data existed (regression) | Fiscal years are looked up by name | FB suite 65/65 |
| 6 | Cash section header rows showed 0.00 amounts (UI) | Blank amounts on section rows | UI |
| 7 | Workspace links between the apps were missing (D02) | FB workspace card "Advanced Statements", including the cash report; cash workspace "Budgeting" card links to the Advanced P&L and BS. The cash app's fixed section list is kept | FB-only site: the cash link is hidden for users; both sites checked as a non-admin user |
| 8 | No Arabic translation for Financial Budget | New `translations/ar.csv` (228 strings); 42 strings appended to the cash app | Loaded and seen in the UI |
| 9 | Unticking "Show Plan" or "Check against ERPNext P&L" had no effect, because Frappe leaves an unchecked box out of the filters and the server defaulted it to 1 (UI, final gates) | An absent value means off (FB `f983d41`) | `test_combined_scope_matches_hand_figures_gl_and_single_reports`; UI (§10.1) |

Earlier in the implementation, before this phase:
- Prior unclosed profit is split from the current year.
- The year profit reads PCV entries, so profit moved to retained earnings is not counted twice.
- `restricted_scope` covers all link doctypes.
- A duplicate parent-only status row was removed.

## 4. Findings that are not defects in this code (for the owners)

1. **ERPNext Profit and Loss with Presentation Currency set (even to the company currency) omits system-generated exchange gain/loss journals.**
   - ERPNext stores 0 in `credit_in_account_currency` on the EGP leg of its own "Exchange Gain Or Loss" journal, so that filter drops the 4,000 gain.
   - Result: native P&L 26,150 instead of 30,150.
   - Without the filter, native = GL = Advanced P&L = 30,150. The Advanced P&L uses company-currency columns.
2. **The Cash Flow Statement report's ref doctype is Cash Budget.**
   - Accounts Manager is listed in the report's roles but has no report right on Cash Budget, so such a user is refused.
   - Users need a cash role (Cash Viewer etc.).
   - Cash Viewer has no export right, so it cannot export.
3. **`common_site_config.json` has `maintenance_mode: 1`** (file dated 2026-10-04, before this work). It applies to every site on the bench. It was not changed; the test site overrides it in its own config.
4. **ERPNext v15 refuses opening entries once any PCV exists, and refuses postings into closed periods.**
   - The "late opening entry" check of the cash view can therefore only trigger in companies without a PCV.
   - It is covered by the code path only, not by UAT.
5. **Stock Entry additional costs are credited to the Stock Entry's cost center.** When mapping manufacturing overheads by cost center, the accountant should expect absorbed overhead to reduce that cost center.
6. **The EGP Currency record on a fresh site has the symbol "£ or ج.م"** (ERPNext fixture data). Set the symbol on the real site if needed.

## 5. Performance (afs-test.local, 124 GL rows for AMC; best of 3 runs)

| Report | Seconds |
|---|---|
| ERPNext Profit and Loss (monthly, 5 months) | 0.026 |
| Advanced P&L, YTD with plan, LY and native check | 0.038 |
| Advanced P&L with detail rows | 0.036 |
| ERPNext Balance Sheet | 0.087 |
| Advanced Balance Sheet (with LY and native split) | 0.167 |
| Cash Flow Statement, Financial view | 0.008 |
| Cash Flow Statement, Budget Control view | 0.009 |

The reports use one aggregated query per source (GL by account and cost center; budgets once), with no per-account or per-month loops. **Performance at production volume is not measured** (§7). A larger synthetic run is in §8.6.

## 6. How to rerun

```bash
bench --site afs-test.local run-tests --app financial_budget
```

```bash
bench --site afs-test.local run-tests --app erpnext_cash_management
```

```bash
bench --site afs-test.local execute financial_budget.tests.uat_verify.run
```

```bash
bench --site afs-test.local execute financial_budget.tests.uat_verify.run_permissions
```

To build the UAT data on another disposable site:
1. Change `SITE` in `uat_manufacturing.py`.
2. Run `uat_manufacturing.build`, then `correct_usd_receipt`, then `plans`.

## 7. Not verified (needs another environment or real data)

- ~~ERPNext 15.124.1 at runtime~~: now run on a separate bench (§10.4).
- Real-data mapping coverage, sign and overlap impact on real budgets, and the accountant's review.
- Volume and timing on a production-size GL.
- The Budgeted Balance Sheet plan path in UAT: it is covered by unit tests; AMC has no Budgeted Balance Sheet, so its BS shows "No Plan".
- Cash: currencies with a precision other than 2. (Last Year, scope change, foreign Cash Budgets: now tested, §8.1.)
- Flexible scope: "Unassigned Cost Center" and direct actuals on a parent cannot be produced by normal posting (ERPNext refuses them); only the rules are tested. A parent company with subsidiaries is now exercised (§10.1, §10.2).

## 8. Gap closure: final code acceptance (document A)

### 8.1 New cash tests (`test_cash_flow_financial_view.py`, 9 new, 16 in the module)

| Test | Proves |
|---|---|
| `test_foreign_currency_budget_counts_only_with_verified_base_amounts` | A USD Cash Budget line of 1.5 at rate 80 counts as 120 (base amount). A line whose base amount does not equal amount × rate gives No Plan and a "No Compatible Plan" note, never a guessed amount |
| `test_explicit_revised_zero_is_kept_not_replaced_by_the_original` | Revised 0 stays 0; the original amount is not used instead |
| `test_missing_plan_is_not_a_zero_plan` | A category without a plan line shows Plan blank and "No Plan"; a 0 plan line shows 0. Totals with some unplanned categories read "Partial Plan: n of m categories planned" |
| `test_overlapping_cash_budgets_give_no_plan_whatever_the_order` | ERPNext's own controller refuses a second overlapping submitted budget; an overlap that exists anyway gives no plan for that category, with both budget names in the note |
| `test_scope_change_leaves_stale_classifications_and_blocks_complete` | After a Cash Account Scope change, classifications made before it are stale and coverage cannot be Complete |
| `test_cash_in_transit_moves_cash_without_a_flow` | Bank → transit account → bank is an internal transfer: no operating, investing or financing flow |
| `test_internal_transfer_with_bank_charge_keeps_only_the_charge` | A transfer with a 5 bank charge shows only the −5 charge as a flow |
| `test_offsetting_voucher_with_one_classified_leg_is_an_exception` | The December case (one leg classified, and the variant with both legs): "Classification Without Cash Effect", named with voucher and amount |
| `test_last_year_same_scope_and_dates_with_its_own_coverage` | LY column on the same scope and dates a year earlier: LY closing = GL; LY coverage Incomplete for an unclassified LY write-off while the current period stays Complete; no LY column unless asked for |

Each new test was run once against code with its behaviour removed, and failed.

### 8.2 The 8 pre-existing Cash Management failures: root cause

They are unchanged by this work: the same 8 fail on the untouched base `b2ffd99` and on the final code. The tests were **not changed**.

| Module | Test | Assertion |
|---|---|---|
| test_bank_statement_end_to_end | test_four_line_statement_posts_reconciles_and_closes | 22500.0 != 0.0 |
| test_bank_statement_end_to_end | test_journal_only_and_consolidated_is_one_entry_for_the_whole_day | 22500.0 != 0.0 |
| test_bank_statement_end_to_end | test_journal_only_mode_posts_every_line_as_a_bank_entry | 22500.0 != 0.0 |
| test_bank_statement_end_to_end | test_a_receipt_is_not_reused_for_a_different_invoice | 2250.0 != 0.0 |
| test_incoming_cheques_from_statement | test_default_mode_clears_with_one_payment_entry_against_the_invoice | 6000.0 != 0.0 |
| test_incoming_cheques_from_statement | test_credit_and_return_in_the_same_statement | 46000.0 != 40000.0 |
| test_incoming_cheques_from_statement | test_payment_entry_mode_bounces_with_its_own_entry_and_keeps_the_payment | 46000.0 != 40000.0 |
| test_bank_statement_real_scenarios | test_story_1_a_rupee_current_account_from_a_bad_file_to_a_closed_statement | 17700.0 != 0 |

**Cause (test environment, not code):**
- Every difference is exactly 15 % of the invoice amount.
- The test helper `_invoice` creates its item with `item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")`, the first leaf item group of the site.
- On this site that is **"_Test Item Group Tax Child Override"**, an ERPNext test record that carries the Item Tax Template "_Test Account Excise Duty @ 15 - _TC".
- The invoice therefore gets 15 % excise (150,000 + 22,500 = 172,500), and the bank receipt of 150,000 leaves 22,500 outstanding.

**Before / after evidence:** the 8 tests were run in one process twice, with nothing changed but the answer to that one lookup:

| Run | Item group used | Result |
|---|---|---|
| As written | _Test Item Group Tax Child Override | 8 run, 8 failures (the assertions above) |
| Lookup answered with a leaf item group without item taxes | _Test Item Group | 8 run, 0 failures |

Recommendation for the Cash Management owner: pick the item group by name, or one without Item Tax rows. **Done in the final gates** as a fixture-only commit with no assertion changed (§10.5).

### 8.3 FX gain: Advanced P&L vs ERPNext P&L with Presentation Currency

- ERPNext's own "Exchange Gain Or Loss" journal (`create_gain_loss_journal`) stores 0 in the `*_in_account_currency` columns of both rows.
- `erpnext/accounts/report/utils.py: convert_to_presentation_currency` uses those columns when every row of an account is already in the presentation currency. The gain is therefore dropped even when the presentation currency equals the company currency.
- Measured: in the regression fixture, native P&L 1,950 without and 1,550 with Presentation Currency = EGP; GL 1,950. In UAT: 30,150 against 26,150.
- The Advanced P&L reads company-currency columns and its native check removes the presentation currency, so no GL movement is lost. Regression test: `test_system_exchange_gain_is_kept_with_a_presentation_currency` (FX line −400, "Matched", detail net = GL).
- ERPNext core was not changed. Report to the ERPNext owner.

### 8.4 December "Classification Without Cash Effect" (UAT voucher ACC-JV-2026-00020, 2026-12-05)

- **Data:** one Bank Entry with +5,000 Local Sales and −5,000 Marketing on the same bank account. It is a deliberate UAT case.
- **Classification:** only the Marketing leg matches a Journal Entry Liquidity Mapping Rule ("AMC Operating Costs"). No rule covers the Local Sales leg.
- **Code:** the reconciliation nets GL per voucher and cash account to 0, so a classified −5,000 has no cash effect. A test proves the status is the same with both legs classified. The code is correct and conservative.
- **Result:** the exception stays visible and coverage stays Incomplete. The message now lists "Classification Without Cash Effect: Journal Entry ACC-JV-2026-00020 (5000.0)". Remedy: split the voucher into a receipt and a payment, or have the accountant review it.

### 8.5 Excel download (`uat_excel.py`): 13 of 13 cases passed

Real HTTP login per UAT user to the bench server of afs-test.local, the same endpoint as Export → Excel (`frappe.desk.query_report.export_query`), parsed with openpyxl.

| User | Report | Result |
|---|---|---|
| AMC full | Advanced P&L YTD, Month; Advanced BS | Numeric cells; Net Profit 30,150 / −2,000; BS total assets 1,930,150; filters in the file header |
| AMC treasury | Cash Flow Statement, Financial view with LY | Operating 87,150 (LY 240,000); closing 1,763,150 (LY 1,390,000) |
| AMC sales (one cost center) | Advanced P&L; By Business Unit | −18,000 only; the company total 30,150 appears nowhere in the file |
| Group finance (AMC + ASC) | Combined: AMC whole + ASC BU A, BU B; By Company | 30,150 + 1,932,300 = 1,962,450 |
| Group finance | ASC By Business Unit | BU A 763,500; BU B 1,168,800; BU C 3,016,700; Shared −7,582,400; total −2,633,400 (all = the generator's posting log) |
| Denied (403 PermissionError) | Sales user on BS; other-company user; no-role user; Cash Viewer on cash export; AMC-only user asking for ASC in a scope | No file |

### 8.6 Performance on a synthetic volume (afs-test.local, company "AFS Scale Co")

**Synthetic data, not representative of production.** 2,000 submitted Journal Entries (9,991 GL rows), 16 cost centers in 4 business units, 2 income and 5 expense accounts, 5 months; budgets on parents and children. Best of 3 runs, cache cleared each run; queries counted on `frappe.db.sql`.

| Report | Before flexible scope | After |
|---|---|---|
| ERPNext Profit and Loss (5 months) | 0.276 s, 147 queries | 0.272 s, 147 |
| Advanced P&L YTD (plan, LY, native check) | 0.333 s, 243 | 0.322 s, 246 |
| Advanced P&L Month | 0.194 s, 243 | 0.190 s, 246 |
| Advanced P&L YTD with detail rows | 0.332 s, 243 | 0.325 s, 246 |
| Advanced P&L YTD, cost center Business Unit A | 0.377 s, 556 | 0.399 s, 559 |
| ERPNext Balance Sheet | 0.888 s, 217 | 0.892 s, 217 |
| Advanced Balance Sheet (LY) | 1.261 s, 386 | 1.240 s, 386 |
| Cash Flow Statement, Financial view | 0.172 s, 161 | 0.178 s, 161 |
| Cash Flow Statement, Financial view with LY | 0.255 s, 175 | 0.244 s, 175 |
| Cash Flow Statement, Budget Control view | 0.141 s, 228 | 0.136 s, 228 |

The extra queries of the cost-center run come from ERPNext's own P&L, run as the native check. Report totals per business unit and for the company equal the generator's log of what it posted (`check_totals`).

## 9. Advanced P&L flexible organizational reporting scope (document B)

### 9.1 Acceptance cases (`test_flexible_scope.py`, 12 tests, all passed)

Data: three EGP companies with a July fiscal year, posted by submitted Journal Entries and rolled back afterwards. The figures in the module docstring are worked by hand; most tests also compare with a direct GL sum or with single-company runs.

| # | Case | Test | Expected = result |
|---|---|---|---|
| 1 | Several BUs with Sales, Production and Operations | `test_by_business_unit` | BU A 600, BU B 300 |
| 2 | One account across cost centers | `test_by_business_unit` | Sales 1,000 in BU A, 500 in BU B |
| 3 | P&L per BU | `test_by_business_unit`, `test_by_cost_center_and_display_level` | Columns per BU and per cost center; level 1 = BUs |
| 4 | Parent and child selected together | `test_parent_and_child_selected_together` | 600 either way; note "already included"; whole + part = 820 (not more) |
| 5 | Several companies | `test_combined_scope_matches_hand_figures_gl_and_single_reports`, `test_by_company_and_by_period` | Net 1,170 = GL = sum of the three single-company runs; By Company 820 / 390 / 180 |
| 6 | Whole company plus parts of another | same | FS Tex whole + FS Health Production only |
| 7 | Exclusions | same | Shared Services and Health Sales left out: Selling 0, Export Sales 0 |
| 8 | Shared expenses; rows without a cost center | `test_by_business_unit`, `test_unassigned_and_direct_rules` | Shared Services column −80, never spread; unassigned rule (ERPNext refuses such P&L rows on normal posting, so no GL row was planted) |
| 9 | Parent budget and Unallocated Plan | `test_parent_budget_and_partial_plans`, `test_by_cost_center_and_display_level` | 200 on the parent's "(direct)" column with the Unallocated disclosure; child-only selection: no plan, "Parent Budget / Allocation Not Confirmed" |
| 10 | Different mappings per company | `test_by_company_and_by_period` | FS Health Sales on Export Sales (300), others on Local Sales |
| 11 | A company without a plan | `test_parent_budget_and_partial_plans` | Plan coverage Incomplete, note names FS Health, Total Revenue "Partial Plan" |
| 12 | Different currencies and fiscal years | `test_currency_and_fiscal_year_blocks` | USD + EGP refused; calendar FY + July FY refused in YTD; Month allowed: 1,550, LY 800, note |
| 13 | Restricted user | `test_restricted_user_scope` | Whole company → own cost center only (1,000); parent budget hidden; other BU, other company and unassigned refused; selector lists only permitted names |
| 14 | Totals, ratios, variances, growth | several | Gross margin 60.4545 %; per-BU margins 70 % and 60 %; variance 800; growth 25 %; monthly plan 100 |
| 15 | Drill-down and export match the scope | `test_detail_rows_and_report_output_match_the_scope`; Excel §8.5 | Detail rows only in scope, carry their company, add up to Net Profit; export columns follow the view |
| 16 | Existing Advanced P&L functions | `test_advanced_statements.py` (18 tests; expectations unchanged, the helper only drops the new 5th return value) | All pass |
| 17 | BS, CF and standard reports unaffected | full suites §1; UAT 138/138; Excel 13/13 | Unchanged figures |

Also covered: incompatible templates refused (`test_incompatible_templates_are_refused`; a company without a mapping is shown in Unclassified, never dropped) and Cost Center Allocation counted once (`test_cost_center_allocation_is_counted_once`: 100 posted on the allocated cost center appears as 60 + 40, total = GL).

### 9.2 Double-count mutation check

`_put` was changed to add each amount once for the total **and** again when there is no breakdown (the bug a parent/child or combined total would show). 5 of the 12 tests failed; the code was restored.

### 9.3 Real UI test (Chrome, `bench --site afs-test.local serve --port 8011`, Administrator)

- The Reporting Scope dialog shows each company (with currency), its cost center tree and an "Unassigned Cost Center" node.
- Unchecking Business Unit C and Shared Services under a checked AFS Scale Co set the company and its root cost center to the partial state; the summary listed exactly what was kept. Adding AFS Manufacturing Co and Apply stored the scope filter and refreshed the report.
- By Company: columns "AFS Manufacturing Co: Actual / Plan / Variance / Variance % / Last Year / Growth % / Actual %", the same for AFS Scale Co, then the Total columns. Net Profit 30,150 + 1,932,300 = 1,962,450, equal to the independent log figures; "Actual vs ERPNext P&L: Matched".
- With account detail on, a detail row of the second company opens the General Ledger for that company and the report period. Detail rows contained only BU A and BU B cost centers.
- Not exercised in the UI in this round: a parent company with subsidiaries (no `parent_company` on the test site at the time; done later, §10.1) and a restricted user in the browser (covered by the unit test and the Excel run).

### 9.4 Read once, not per cost center (synthetic volume, §8.6 data)

| Run | Time | Queries |
|---|---|---|
| Advanced P&L YTD, Combined (one company) | 0.322 s | 246 |
| By Business Unit (4 columns) | 0.360 s | 246 |
| By Cost Center (as posted) | 0.344 s | 246 |
| By Period, monthly (5 columns) | 0.479 s | 246 |
| Combined: ASC BU A + BU B and AMC, by company | 0.553 s | 919 (two companies, each with ERPNext's own P&L as the native check) |
| For comparison: the report run once per BU (4 runs) | 1.245 s | 1,483 |

The breakdown views use the same queries as the single-column report: one GL read per company (by account and cost center, and by posting date for the Period view), one budget read per company.

## 10. Final acceptance gates (no new features)

Run date: 2026-12-12. Only the disposable sites were used: `afs-test.local`, `afs-fbonly.local`, and the new `afs-v15124.local` on a separate bench (§10.4).

### 10.1 Parent company with subsidiaries (`uat_group.py`, afs-test.local)

Built only from submitted Journal Entries (`uat_group.build`, committed on the test site):
- **AFS Holding** (group company, AHG), with its own salary of 5,000 on Main;
- **AFS North** (AFN) and **AFS South** (AFSO), children of AFS Holding. Each has Operations (group) > Plant 1, Plant 2, plus Admin.

Hand figures (FY AMC 2026-2027, YTD November):

| Company | Plant 1 | Plant 2 | Operations | Admin | Net | Last year |
|---|---|---|---|---|---|---|
| AFS North | 60,000 | 35,000 | 95,000 | −12,000 | 83,000 | 50,000 |
| AFS South | 30,000 | 20,000 | 50,000 | −9,000 | 41,000 | 20,000 |
| AFS Holding | | | | (Main) −5,000 | −5,000 | 0 |
| Group | | | | | **119,000** | 70,000 |

Each expected value is also recomputed from the GL with an independent SQL query (P&L accounts, credit − debit, closing vouchers excluded). `uat_group.verify` gave **30 of 30 passed**:

| Case | Expected | Result |
|---|---|---|
| Whole group: net, revenue, cost of sales, last year | 119,000; 270,000; 125,000; 70,000 | equal |
| By company: columns, and total = sum of columns | −5,000 / 83,000 / 41,000; 119,000 | equal |
| Whole group = sum of the three single-company runs | 119,000 | equal |
| South excluded | 78,000 | equal |
| North Plant 2 excluded (Plant 1 + Admin kept) | 84,000; the 35,000 figure absent | equal |
| North Operations and its child Plant 1 both selected | 95,000, counted once, with the "counted once" note | equal |
| By business unit: 5 columns, total = sum | −5,000, 95,000, −12,000, 50,000, −9,000; 119,000 | equal |

**Browser UI with the group** (Chrome, `bench --site afs-test.local serve --port 8011`, Administrator, Advanced P&L, AMC 2026-2027, month 5, YTD, Columns By Company). In the Reporting Scope dialog, ticking AFS Holding also ticked its two subsidiaries, and the selection summary read "Entire company" for all three.

| Choice in the dialog | Columns (Net Profit) | Total | ERPNext P&L check |
|---|---|---|---|
| AFS Holding ticked (whole group) | −5,000 / 83,000 / 41,000 | 119,000 | Matched |
| AFS South unticked | −5,000 / 83,000 | 78,000 | Matched |
| South ticked again, North's Plant 2 unticked (North shown as partial; summary "Main, Plant 1, Admin + Unassigned") | −5,000 / 48,000 / 41,000 | 84,000 | Matched |

The restricted user was not logged in through the browser. That user was checked over HTTP with a real login (Excel, §10.2: 51,000; whole group refused).

**Defect found in this browser run and fixed (FB `f983d41`).**
- Frappe leaves an unchecked Check filter out of the request. The server read `show_plan` and `check_native` with a default of 1, and the Advanced P&L group columns did the same for `show_plan`, `show_last_year` and `show_ratios`. So unticking "Show Plan" in the browser still computed and showed the plan, and unticking "Check against ERPNext P&L" still ran the check. Amounts were not affected: "Include Default FB Entries" already read an absent value as off.
- Fix: an absent value means off. Tests that assert the ERPNext check now pass `check_native=1`, as the browser does by default. A new test in `test_flexible_scope` builds the report with both flags absent.
- After the fix, the same browser screen showed no group Plan columns and "Plan Coverage: Not requested".
- Rerun: FB 80/80 on afs-test.local and afs-fbonly.local; UAT 138/138; permissions 30/30; `uat_group.verify` 30/30; Excel over HTTP 16/16.

### 10.2 Restricted user inside the group

`uat.group.partial@example.com` (Accounts User) has User Permissions on Company AFS North and AFS South, and on Cost Center Plant 1 - AFN and Admin - AFSO. Allowed part = 60,000 − 9,000 = **51,000**.

| Path | Case | Result |
|---|---|---|
| Report | Whole group (AFS Holding not allowed) | denied |
| Report | AFS Holding alone | denied |
| Report | North + South whole | runs; net 51,000; last year 50,000 (Plant 1 - AFN only) |
| Report | Any company total, Plant 2 or group figure in the result (83,000, 41,000, 35,000, 20,000, 119,000, 270,000, 125,000) | none |
| Detail rows | Present, each with its cost center, all inside the allowed set; they sum to 51,000 | yes |
| Report | North Plant 2 asked for explicitly | denied |
| Report | By business unit | total still 51,000 |
| Prepared Report | What the background job runs (`generate_report_result` as the owner): North + South | 51,000 |
| Prepared Report | Whole group | denied |
| Excel over HTTP | North + South by company | columns 60,000 / −9,000, total 51,000; no forbidden figure in the file |
| Excel over HTTP | Whole group | 403 PermissionError |

`uat_excel.py` now has 16 cases, all passed. The new ones are the group as Administrator (−5,000 / 83,000 / 41,000, total 119,000; revenue 270,000) and the two restricted-user cases above. The leak check now covers every restricted user.

### 10.3 ERPNext opening and closing settings (`test_opening_and_closing_settings.py`)

Accounts Settings `ignore_account_closing_balance` and `ignore_is_opening_check_for_reporting` were switched through all 4 combinations inside one test transaction, then rolled back (verified: both back to 0 on the site). Two fresh companies:
- **FB Open Co** (no closing voucher). Opening entry of 1,000 on 2026-07-01, sales of 300, a **late opening entry** of 200 on 2026-08-05 (ERPNext allows it while no PCV exists), rent of 50.
- **FB Close Co.** FY 2025-2026 is closed by a Period Closing Voucher (2,000 to Retained Earnings), using ERPNext's legacy PCV controller so it posts in the same transaction. Sales of 500 follow in 2026-08.

The same hand figures held in every combination:

| Figure | Hand | Result |
|---|---|---|
| FB Open Co cash / capital / year profit, 31 Jul | 1,300 / 1,000 / 300 | equal |
| FB Open Co cash / capital / year profit / unclosed, 31 Aug (after the late opening) | 1,450 / 1,200 / 250 / 0 | equal |
| FB Open Co P&L YTD Aug | 250, "Matched" with ERPNext | equal |
| FB Close Co, 31 Aug 2026: cash / capital / retained / year profit / unclosed | 12,500 / 10,000 / 2,000 / 500 / 0 | equal |
| FB Close Co, 30 Jun 2026: retained / year profit / unclosed (closed profit not shown twice) | 2,000 / 0 / 0 | equal |
| FB Close Co P&L: YTD / last year (closing voucher excluded) | 500 / 2,000 | equal |
| Balance difference and profit check, every case | 0 | 0 |

A probe checked that the closing-balance read path is really used. With one Account Closing Balance row altered by 1 inside a rolled-back transaction, the Advanced BS showed 12,501 with flag 0 and 12,500 with flag 1. So the test covers both paths, and both agree with the GL on real data.

### 10.4 ERPNext 15.124.1 (separate bench, existing sites untouched)

- **Bench:** `/home/frappe/bench-v15124`, with its own Redis (13124, 11124) and ports (socketio 9124, web 8124).
- **Versions:** Frappe 15.124.0 (the v15 tag current with ERPNext 15.124.1), ERPNext **v15.124.1** (`4e0dce9`), and both apps at their branch heads.
- **Site:** `afs-v15124.local`. `bench init` stopped at its final supervisor reload (no supervisor here); the apps were then added by `git clone` and `pip install -e`.
- **Dependency pins:** ERPNext's `holidays` pulled `python-dateutil` 4.0, which conflicts with Frappe's pin. Both were pinned to the main bench's versions (`holidays` 0.89, `python-dateutil` 2.9.0.post0); `pip check` was clean.
- **Site preparation, as on afs-test.local:** `bench migrate`, ERPNext `before_tests`, and the same ERPNext test records. The calendar fiscal years were limited to the ERPNext test companies; `before_tests` had created them with no company, so they covered the fixture companies' July–June years. The calendar 2026 year was named "2026".

| Suite on afs-v15124.local (ERPNext 15.124.1) | Result |
|---|---|
| Financial Budget, full app (FB `a8f8b31`) | **80 tests, OK** (78 + the 2 opening and closing tests) |
| Cash Management, full app (CM `e4d0966`) | **1045 tests: 0 failures**, 2 errors, 91 skipped |
| The 2 errors: `test_payment_instrument_cheque_print` (print view) | Cause: the bench was made with `--skip-assets`, so Frappe's `assets.json` was missing (`bundled_asset` got None). After `bench build --app frappe` on that bench, the module ran **12 tests, OK** |

So on 15.124.1 nothing fails, and the 8 fixture failures are gone there too.

UAT on 15.124.1: the AMC data was built on `afs-v15124.local` the documented way (§6: `uat_manufacturing.SITE` set to the other disposable site, here from a temporary wrapper outside the repository). Results:
- `uat_verify.run`: **138 / 138**;
- `run_permissions`: **30 / 30**;
- `uat_group.verify`: **30 / 30**.

One behaviour difference: the one-off `correct_usd_receipt` step was not needed. ERPNext 15.124.1 puts the invoice rate (48) on the USD receipt's reference row itself, where 15.121.6 left 1 and needed the cancel-and-correct case. The statements are the same.

### 10.5 The 8 Cash Management fixture failures: fixed in the fixture only

CM commit `e4d0966` (separate commit) changes only `_invoice` in `test_bank_statement_end_to_end.py`, which the other two modules reuse. The item is put in its own leaf group, "CM E2E Item Group", and the fixture asserts that neither that group nor any ancestor carries Item Tax rows. No assertion or expected amount changed.

| | Item group | 3 modules (127 tests) |
|---|---|---|
| Before | first leaf group of the site = "_Test Item Group Tax Child Override" (15 % excise) | 8 failures (§8.2) |
| After | "CM E2E Item Group", untaxed and checked | **127 OK, 0 failures** |

The group is created inside the test transaction and rolled back; it is not left on the site.

## 11. PR review round (2026-12-12)

The PR #1 review findings and the Cash Budget point were reproduced and fixed. Each has a regression test that fails on the previous code (FB `42db4af`, CM `ca8aad0`). The findings, fixes and verdict are in MERGE_READINESS.md.

| Suite | Result |
|---|---|
| FB, full app | 87/87 on afs-test.local and on afs-fbonly.local (80 before, plus 7 new tests) |
| CM, full app | 1046 tests, 0 failures, 91 skipped (1045 before, plus 1 new test) |
| CM Financial view | 17/17 (1 new test) |
| UAT, UAT permissions, group | 138/138, 30/30, 30/30 |
| Excel over HTTP | 16/16 |

### 11.1 Round 2: source-specific Company permission (2026-12-12)

Fixes FB `e0cc27d`, CM `d470da7`; details in MERGE_READINESS.md §2b, and the skipped tests in §8.

| Suite | Result |
|---|---|
| FB, full app | 91/91 on afs-test.local and on afs-fbonly.local (87 before, plus 4 new tests) |
| CM, full app | 1047 tests, 0 failures, 91 skipped (1 new test); the skips need itreasurypro (66), HRMS (24) or Lending (1) |
| CM Financial view | 18/18 |
| UAT, UAT permissions, group (restricted partial user, Prepared Report) | 138/138, 30/30, 30/30 |
| Excel over HTTP | 16/16 |


## 12. Allocation Scope and Reference Only sources (2026-12-20)

Base `00b196e` (0.5.2), Frappe 15.121.3 / ERPNext 15.121.6. Only the two disposable sites were used.

```bash
bench --site afs-test.local run-tests --app financial_budget
bench --site afs-fbonly.local run-tests --app financial_budget
```

| Check | Result |
|---|---|
| FB, full app, afs-test.local (with Cash Management) | 276 tests OK, 1 skipped (for a site without Cash Management) |
| FB, full app, afs-fbonly.local (without it) | 276 tests OK, 1 skipped (for a site with it). The site first needed ERPNext's setup data (units, item groups, price lists) for the Cash Plan and Group Reporting tests |
| Report output of 0.5.2 and of this change, afs-test.local: 7 mappings, 204 report runs, 5,906 rows | 0 differences in hashes, columns, rows and summary, apart from the new columns, card and note of the allocated view |
| `bench migrate` | Both sites; existing rules got `All P&L Accounts`, no hash changed |
| Form and report in a browser (headless Chromium, afs-test.local) | Scope and line fields, P&L lines only, line cleared when the scope changes, reference and retained columns in Default View and Full Scope, drill-down link of a reference amount; no page errors |
| Allocation-only Data Import against a replica of a large real mapping (7,314 rules, 130 allocation rows, 59 column rows), rolled back | 230 rows added; every saved rule, column, allocation row and setting unchanged; original = allocated + retained for 918 of 918 account, cost center and measure combinations |

One existing assertion changed: a Reference Only column that holds an allocation **source** used to be refused and is now allowed. The test checks that a **target** is refused.

Acceptance figures (`test_scoped_allocation`, 22 tests):
- A: 1,000,000 of expenses gives 494,400 / 86,300 / 57,900 / 236,800 / 124,600, a reference of 1,000,000, a Total of 1,000,000, difference 0.
- B: with 300,000 of income and Expenses Only, the income is retained once and the result is -700,000 before and after.
- C: only OPERATIONS: 400,000 shared; salaries 500,000, depreciation 100,000 and income 300,000 retained; every line total unchanged.

Not run for this change: the UAT scripts, a newer Frappe/ERPNext version, and a performance measurement.

## 13. Month ranges (2026-12-20)

Base `738222a` (0.6.0), on the two disposable sites.

| Check | Result |
|---|---|
| FB, full app | 278 tests OK, 1 skipped, on afs-test.local and on afs-fbonly.local. New: `test_advanced_pl_month_range`, `test_advanced_bs_monthly_columns` |
| Advanced P&L of 0.6.0 and of this change: 7 mappings, 204 report runs, 5,906 rows | Identical |
| Both reports in a browser (headless Chromium, afs-test.local) | Filters, a column for each month, Configured Columns over a range; no page errors |

Not run: the UAT scripts, a performance measurement, and the new filters in the Arabic interface. The balance sheet is
calculated once for each month shown.
