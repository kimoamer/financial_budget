# Advanced Financial Statements: implementation results (Code Acceptance)

Status: **G1-CODE and G2-CODE passed** on unit fixtures and on an end-to-end manufacturing UAT built from
real documents (see `TEST_RESULTS.md`). **DATA ACCEPTANCE PENDING**: no production copy was used (D01).
Work is committed on local feature branches only; nothing is pushed or merged.

Final-phase documents: `FINAL_ACCEPTANCE.md`, `REQUIREMENTS_TRACEABILITY.md` (item-by-item gap analysis),
`TEST_RESULTS.md`, `MIGRATION_AND_ROLLBACK.md`, `ACCOUNTANT_USER_GUIDE_AR.md`.

## 1. Baseline (T00)

| Item | Value |
|---|---|
| Test site | `afs-test.local` (new, disposable; `allow_tests`, scheduler paused, mail muted) |
| financial_budget | `2765346810be0341c782b3b4f55877d6947ae0ac`, branch `feature/advanced-statements` |
| erpnext_cash_management | `b2ffd99e652fc89e76e0d68103ee9e7821289690`, branch `feature/cash-flow-financial-mode` |
| ERPNext / Frappe | 15.121.6 (`4cea6a7f83`) / 15.121.3 (`0b282e81ef`); the plan names 15.124.1 |
| Baseline tests before any change | Financial Budget 48/48; Cash Management 117/117 (7 modules); whole Cash Management app 1029 with 8 pre-existing failures |

No other site was installed into, migrated or written to.

## 2. What was built

### Financial Budget (`financial_budget/financial_budget/`)

| Part | File | Notes |
|---|---|---|
| Template (Manufacturing v1) | `advanced_statements/templates.py` | P&L and BS lines, totals, margins; Unclassified line per root type |
| Mapper | `advanced_statements/mapping.py`, DocTypes *Financial Statement Mapping* (+ *Rule*) | One mapping per company. Account (+ optional Cost Center) → line. Precedence: account specificity, then cost center specificity; equal rank with different lines = **Conflict** (goes to Unclassified, never picked by row order) |
| Sign resolver (D03) | `advanced_statements/sign_policy.py` | Explicit Plan Sign Policy > Balance Must Be > natural root sign. Never reads actuals |
| Overlap policy (D04) | `budget_reader.get_budget_rows` | `get_budget_segments()` keeps its contract. Normalized mode decides parent/child on the whole company before the scope filter |
| Detailed actual reader | `advanced_statements/readers.py` | GL by account + cost center with ERPNext's own `apply_additional_conditions` (PCV, finance book, cost center, dimensions) and GL match conditions (user permissions) |
| Advanced P&L | `report/advanced_profit_and_loss` | Plan / Actual / Variance / Var% / Last Year / margins; From Date to To Date (see below); Columns By × Periodicity; cost center filter; drill to General Ledger; checks itself against ERPNext's P&L |
| Advanced Balance Sheet | `report/advanced_balance_sheet` | Leaf balances from ERPNext's Balance Sheet; plan from submitted Budgeted Balance Sheet (Base); cash line vs Cash Management scope |
| Policy Impact (read-only) | `report/financial_statement_policy_impact` | Per account legacy vs deterministic sign and plan delta; submitted Budgeted Balance Sheets whose stored profit would differ; child budgets covered by a parent |

### Advanced P&L dates, Periodicity and columns

- **From Date / To Date** are inclusive and never widened to whole months. They must lie in one
  fiscal year of the company (derived from the dates); a range across fiscal years is refused with
  a message. The Dates buttons (This Month, Last Month, Year to Date, Full Fiscal Year) only fill
  in the two dates; Year to Date and Full Fiscal Year use the fiscal year of To Date.
- **Last Year** is the same days of the same fiscal months of the previous fiscal year; a month end
  stays a month end, so whole months compare with whole months.
- **Plan of a partial month**: the existing budget rule, unchanged: a month's budget is spread over
  its days (`budget_periods.allocate`), so 10 of 31 days get 10/31 of the month. Variance on a
  partial month compares against that day share; there is no other proration.
- **Columns By** (Combined, Company, Business Unit, Cost Center, Configured Columns) and
  **Periodicity** (Total Period, Monthly, Quarterly, Yearly) are independent. With both, each group
  gets one column per period, in the group order; the periods are fiscal months / quarters cut at
  the dates. Every amount is counted once in its group and once in the Total; ratios are computed
  from each column's own totals. Reference Only columns stay outside the Total in every period.
- Temporary Allocation splits each GL row by its own posting date and each budget month by its
  days, so a month holds only its own shares and the periods add up to the Total Period.
- Saved reports and links with the month filters of before (Fiscal Year, Up to Fiscal Month,
  YTD / Month / Month Range, Columns By Period) open on the same dates; Group Statement still calls
  the engine with them.
- The report columns are financial measures only. Account, cost center, company, line code, plan
  status, Favourable, Control and the allocation source fields stay in the row data (drill-down,
  checks, Group Statement) but are not columns, so they are neither shown, exported nor printed.

Activation is per company on the mapping document: `sign_policy_mode` and `overlap_policy_mode`,
both default **Legacy**. Changing either needs a review note; who and when are recorded.
Companies without a mapping keep the legacy behaviour exactly (all 48 old tests unchanged).

### Cash Management (`erpnext_cash_management/erpnext_cash_management/`)

The existing **Cash Flow Statement** report gets a `View` filter: **Budget Control** (default,
unchanged) and **Financial Statement** (`cash_flow_financial.py`). No second cash report exists.

- Built only on `reconcile_cash()` / `summarize()`. A category amount is the classified cash of
  vouchers whose classification agrees with the GL (Matched / Internal Transfer).
- Every other voucher is shown under "Cash Not Yet in a Statement Section" with its GL amount, by
  exception status. Nothing is spread over categories.
- `opening + sections + review + exchange revaluation = closing`. Opening and closing both come from the GL.
- Treasury categories need the new **Cash Flow Statement Section** field on Liquidity Category; until it is set they stay in review.
- Disabled categories with movement are still shown.
- Coverage is **Complete** only with none of these:
  - an exception;
  - an unconfirmed section;
  - a GL difference;
  - a net-zero receipt+payment voucher;
  - a late opening entry;
  - an internal transfer with non-cash legs;
  - a pending scope rebuild.
- Plan (D05):
  - Only submitted, Base, Approved or Frozen Cash Budgets count. Closed and other statuses are listed, not used.
  - Foreign-currency budgets count only when their stored base amounts match the exchange rate.
  - Only budget lines wholly inside the period count, with no prorating; any line that is cut is reported as not comparable.
- Company-level only:
  - the category, bank, dimension and finance-book filters are refused, and so is any scenario other than Base;
  - users restricted on Account, Cost Center, Bank Account, Liquidity Category, Project or Branch are refused, server-side.

## 3. Tests (G1-CODE, G2-CODE)

| Suite | Result | Log (test site run) |
|---|---|---|
| Financial Budget, old modules | 48/48 | `test_budget_reader` 6, `test_profit_and_loss` 15, `test_balance_sheet` 10, `test_cash_flow` 7, `test_monkey_patch` 10 |
| Financial Budget, new `test_advanced_statements` | 17/17 | |
| Cash Management, baseline modules | 117/117 | cash_flow_statement 2, reconciliation 14, account_scope 25, canonical_actual 3, related_party 28, category_budget_effect 39, controls_v2 6 |
| Cash Management, new `test_cash_flow_financial_view` | 7/7 | includes the FX revaluation regression test |
| End-to-end UAT (`tests/uat_verify.py`) | 130/130 | real documents, hand-worked expectations |
| Permissions UAT (`uat_verify.run_permissions`) | 30/30 | screen, export, Prepared Report |

What the new tests prove (actuals always from submitted Journal Entries):

**Mapper**
- An account + cost center rule beats an account rule.
- A leaf account beats a group, even when the group rule has a matching cost center.
- A missing cost center never matches a cost center rule.
- Equal-rank rules with different lines are a Conflict.
- Unmapped accounts go to Unclassified.
- Validation rejects:
  - a wrong root type;
  - a cost center or sign policy on a Balance Sheet line;
  - mapping to a total;
  - duplicate rules.

**Sign policy**
- A scholarship (contra income) is contra with actual +, 0 and −.
- Legacy shows its defect: a zero actual looks natural, and a negative actual flips a natural account.
- Activating one company leaves another on Legacy.
- After activation, the existing P&L budget column follows it (12,600 → 11,400 in the fixture).
- Account settings are untouched.

**Submitted plans**
- Activation changes nothing stored. The Policy Impact report lists the Budgeted Balance Sheet (stored 9,000 vs 7,800).

**Overlap**
- With a parent budget of 1,200 and a child of 600, filtering on the child counts 600 under Legacy.
- Under Normalized the same filter counts nothing and shows "Parent Budget / Allocation Not Confirmed".
- A sibling's budget is not treated as parent coverage.
- The whole company counts 1,200 once in both modes.

**Advanced P&L**
- It equals ERPNext's P&L account by account.
- Unclassified income is shown, never hidden, and margins are marked unverified while it exists.
- A month view and a cost center filter work.
- A parent cost center budget whose children map to different lines becomes "Unallocated Plan".
- A negative budget is flagged for sign review.

**Advanced Balance Sheet**
- Assets = equity + liabilities.
- ERPNext's balancing profit is split into this year (1,550) and earlier unclosed profit (700), both from the GL.

**Cash view**
- Sections follow the ledger.
- A Treasury category waits for its section.
- Unexplained cash goes to review with an exact GL tie-out.
- A net-zero voucher is flagged.
- Filters and restricted users are refused.
- The Budget Control view is unchanged.
- The plan comes only from approved Base budgets inside the period, and cut lines are not prorated.

## 4. Real problems found during implementation

1. **Overlapping company-less fiscal years make ERPNext itself wrong.**
   - ERPNext's test records create company-less calendar years. On the same site our July fiscal year then overlaps them.
   - `get_fiscal_year(2027-06-30)` returns the calendar year, so ERPNext's own Cash Flow drops "Profit for the year".
   - Fix in fixtures: fiscal years are now company-scoped.
   - On the disposable site only, the company-less test years were scoped to the existing test companies.
   - **Check in production:** a company must not have two fiscal years covering one date.
2. **ERPNext's Balance Sheet folds unclosed prior-year profit into "Provisional Profit / Loss"** (no separate row on 15.121.6 with a date range).
   - The Advanced BS now splits it from the GL: current year, and prior years not closed by a Period Closing Voucher.
   - It flags any remainder as an opening imbalance.
3. **A Journal Entry without a row filter is not classified** by a Liquidity Mapping Rule (status Unmapped). Rules need an account row filter. This matters for the accountant's setup.
4. **The existing Cash Budget defaults its currency to a non-company currency on this site.**
   - The Financial view correctly used the base amounts (120 × rate). The test now sets the currency explicitly.

## 5. Not done / known limits

The end-to-end manufacturing UAT is now built and passed. It includes:
- stock, COGS and manufacture;
- invoices, returns and advances;
- a closed year (PCV), a partial PCV and an unclosed year;
- FX revaluation, a loan and cheques;
- cancel and amend, back-dated entries;
- a non-cash settlement and two companies.

The remaining gaps are listed in `REQUIREMENTS_TRACEABILITY.md` §9. The main one: real data has not been tested. The cash Last Year column (TEST_RESULTS §8.1) and ERPNext 15.124.1 (§10.4) are done.

Also recorded there:
- Cash Budget lines split by bank or dimension are summed at company level.
- Liquidity Category has no company, so a confirmed statement section applies to every company.

## 6. Data gates (DATA ACCEPTANCE PENDING)

Needs a copy of real data and the accountant:

1. **Mapping.** Map the chart for each company, then confirm the Advanced P&L shows Unclassified = 0 and "Actual vs ERPNext P&L = Matched" for every month of a closed year.
2. **Signs.** Run Policy Impact for each company and fiscal year:
   - set an explicit Plan Sign Policy for every flagged account;
   - review every listed submitted Budgeted Balance Sheet;
   - amend or reapprove those through the normal workflow;
   - only then activate Deterministic.
3. **Overlap.** Review the "Overlap" rows, then activate Normalized.
4. **Balance Sheet.** Check that "Balancing Profit vs GL Profit" = 0 and that the cash line matches the cash scope at each month end.
5. **Cash.**
   - Set the statement section of every Treasury category.
   - Clear the reconciliation exceptions for the period.
   - Require Coverage = Complete.
   - Compare the totals with the accountant's statement.

## 7. Activation and rollback

- **Activate:**
  1. Install the apps (`bench --site <site> migrate`).
  2. Create the company's *Financial Statement Mapping* with modes Legacy.
  3. Map accounts and check the reports.
  4. Run Policy Impact.
  5. Switch the modes with a review note.
- **Rollback:** set both modes back to Legacy; nothing else changed. Removing the code needs no data change: no GL, Budget, Account or submitted document was modified.

---

## ملخص للمحاسب (عربي)

- **التقارير الجديدة في Financial Budget:**
  - قائمة الدخل المتقدمة.
  - الميزانية المتقدمة.
  - تقرير أثر السياسات للمعاينة فقط.
- **في Cash Management:** تقرير قائمة التدفقات النقدية الموجود به الآن مرشح "View"، فيه "Financial Statement" بجانب "Budget Control" الحالي.
- **خطوات الإعداد لكل شركة:**
  1. أنشئ *Financial Statement Mapping* واربط الحسابات بالبنود. مركز التكلفة اختياري لبنود قائمة الدخل.
  2. تأكد أن "Unclassified" = صفر، وأن "Actual vs ERPNext P&L" = Matched.
  3. شغّل تقرير أثر السياسات. حدد Plan Sign Policy للحسابات المعلّمة، وراجع الخطط المعتمدة المذكورة. لا يتم تعديل أي مستند معتمد تلقائيًا.
  4. فعّل السياسة Deterministic أو Normalized مع كتابة ملاحظة المراجعة.
  5. للتدفقات النقدية: حدد "Cash Flow Statement Section" لكل تصنيف Treasury، وعالج استثناءات المطابقة النقدية.
- **التقارير لا تخفي أي مبلغ غير مصنف.** المبالغ غير المصنفة تظهر في بنود "Unclassified" أو "Cash Not Yet in a Statement Section".
