# Test Results: Advanced Financial Statements (final phase)

Run date: 2026-12-11. Sites:
- `afs-test.local`: disposable; both apps installed.
- `afs-fbonly.local`: disposable; Financial Budget without Cash Management.

No other site was installed into, migrated or written to.

| Component | Revision |
|---|---|
| Frappe | 15.121.3 (`0b282e81ef`) |
| ERPNext | 15.121.6 (`4cea6a7f83`). The target 15.124.1 was **not** run (see §7) |
| financial_budget | base `2765346`, branch `feature/advanced-statements` |
| erpnext_cash_management | base `b2ffd99`, branch `feature/cash-flow-financial-mode` |

## 1. Regression suites

| Suite | Site | Original code (base SHA) | With the changes |
|---|---|---|---|
| Financial Budget, full app | afs-test.local | 48 tests, OK | **65 tests, OK** (48 old + 17 new) |
| Financial Budget, full app | afs-fbonly.local (no Cash Management) | n/a | **65 tests, OK** |
| Cash Management, full app | afs-test.local | 1029 tests: 8 failures, 91 skipped | **1036 tests: the same 8 failures**, 91 skipped (1029 old + 7 new) |
| Cash Management, 7 baseline modules | afs-test.local | 117, OK | 117, OK |
| Cash Management, `test_cash_flow_financial_view` | afs-test.local | n/a | **7, OK** |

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

The whole Cash Management app has 1029 tests (1036 with the 7 new ones).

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

The reports use one aggregated query per source (GL by account and cost center; budgets once), with no per-account or per-month loops. **Performance at production volume is not measured** (§7).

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

- **ERPNext 15.124.1 at runtime.**
  - Static check only: no diff in the financial statement helpers, the BS, P&L or Cash Flow reports, the Period Closing Voucher, Account Closing Balance or GL Entry between 15.121.6 and 15.124.1.
  - There are diffs in `budget.py` (purchase order budget check), General Ledger round-off precision, `accounts/utils.py` (advance ledger repost) and Trial Balance JS, plus 127 changed files overall.
  - Must be rerun on the target version.
- Real-data mapping coverage, sign and overlap impact on real budgets, and the accountant's review.
- Volume and timing on a production-size GL.
- The Budgeted Balance Sheet plan path in UAT: it is covered by unit tests; AMC has no Budgeted Balance Sheet, so its BS shows "No Plan".
- Cash: Last Year column (not implemented, see REQUIREMENTS_TRACEABILITY), a cash scope change (stale classifications), foreign-currency Cash Budgets, and currencies with other precision.
