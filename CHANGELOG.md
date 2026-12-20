# Changelog

Versions follow [Semantic Versioning](https://semver.org): a fix raises the last number, a new function the middle
one, and a change that breaks stored data or the exchange contract the first.

## 0.7.0 - 2026-12-20

### Added
- Advanced Profit and Loss: the Period **Month Range**, from one fiscal month to another. It opens with a column for each
  month and the total of the range; Columns By can then be changed. Plan and Last Year cover the same months.
- Advanced Balance Sheet: **Monthly Columns From** adds the balance at the end of each month before the Balance Date.

A month range is refused for companies with different fiscal years, like year to date. The Group Statement still runs from
the start of the year, because its eliminations are approved up to a month end.

## 0.6.0 - 2026-12-20

A shared or research cost center can give away its expenses and keep its income, and still be shown as posted.

### Added
- **Allocation Scope** on each rule of the temporary allocation: All P&L Accounts (as before), Expenses Only, Income Only,
  or Specific Report Lines with an **Applicable Report Line**, one row per line. The account or its line on the source
  decides, never the sign of an amount. What is outside the scope is retained on the source.
- The cost centers of a **Reference Only** column can be sources of the allocation. The report then shows two columns:
  the original amounts, outside the Total, and *(retained, not allocated)*, inside it once. The same in Default View,
  Full Scope and Custom Scope.
- Advanced Profit and Loss, after the allocation: **Amount Type** (Direct, Allocated, Retained, Reference), **Source
  Line**, and the card **Allocation Difference** (original - allocated - retained).
- Data Import takes the two new columns. An older file never widens a saved scope.

### Changed
- A reference cost center that becomes a source adds its result to the Default View Total. Reference columns without
  sources, existing rules and their configuration hashes are unchanged.

Needs `bench migrate`; see [docs/TEMPORARY_ALLOCATION.md](docs/TEMPORARY_ALLOCATION.md).

## 0.5.2 - 2026-12-20

### Added
- The Arabic texts that were missing: budget filters of the standard reports, settings, temporary allocation and the
  checks of a statement template.

### Fixed
- Tests: they passed only on a site whose fiscal years list their companies. Years open to every company are now
  limited inside the test, and rolled back with it.

## 0.5.1 - 2026-12-20

Found while running a simulated factory for five months.

### Fixed
- A released limit on cost of goods sold, valuation, stock adjustment or rounding no longer warns or stops: with *Stop*,
  ERPNext refused a delivery once sales passed the plan. These accounts still have a Budget, so the reports compare them.
  A release that is already active keeps its Budgets; release the plan again to change them.
- The Profit and Loss Statement with *Show Budget* was blank for a year without entries, and left income out until the
  first income was posted. Budgeted accounts now show in both cases.
- The warning about a deduction without a sign now says what follows from it: the reports would add it to the expenses.
- Amounts under one unit of currency, which come from rounding, are no longer listed as points to confirm.

## 0.5.0 - 2026-12-19

Several companies under one set of lines and one currency.

### Added
- **Reporting Group**: companies, presentation currency, the group's templates, a dictionary from each company's lines
  to the group's, and the accounts used between companies.
- **Intercompany Matching**: what each company shows with the other, the part both agree on, and the differences, for
  approval. Nothing is posted.
- Report **Group Statement**: profit and loss or balance sheet by company, their sum, the approved eliminations, and the
  result after them. See [docs/GROUP_REPORTING.md](docs/GROUP_REPORTING.md).

## 0.4.0 - 2026-12-19

The cash and the balance sheet that follow from a plan.

### Added
- **Cash Timing**, for each company: when each income and expense account is received or paid, taxes, overdue amounts,
  and accounts that change another balance instead of cash.
- **Cash Plan**: cash by month from a Plan Version, the invoices open at the last closed month, taxes, and loans or
  purchases entered by hand. On submit it makes the Budgeted Balance Sheet and its Cash Flow Planning Adjustments, and
  if chosen the Cash Budget of ERPNext Cash Management. Cancelling it puts the cash plan before it back.
- Cash Flow Planning Adjustment shows the Budgeted Balance Sheet it was made with.
- Arabic for the planned rows of the Cash Flow report.

## 0.3.0 - 2026-12-19

An approved plan becomes ERPNext's limits, and drafts can be prepared after each closing.

### Added
- **Plan Release**: checks an approved Plan Version, shows the Budgets it becomes, and on submit replaces the limits
  of the company and year with them. Cancelling it puts the limits before it back. Both happen in one database
  transaction; a failure changes nothing and is noted in the comments.
- **Planning Schedule**, for each company: a rolling forecast after each month is closed, and a draft plan for next
  year. Off until someone creates it. Drafts still need review and approval, and a forecast never changes limits.
- A plan made from another one lists the closed months that changed since.

## 0.2.0 - 2026-12-19

The lines of the balance sheet are configuration, as those of the profit and loss already were.

### Added
- **Balance Sheet Template** on Financial Statement Mapping: a Financial Statement Template of type Balance Sheet,
  with the company's own lines, headings, order and Arabic labels. Left empty, the structure is the one used so far.
- **Balance Sheet v1**, an Active template equal to the built-in structure, to duplicate and change.
- Checks before activation: every line reaches either Total Assets or Total Equity and Liabilities, exactly once;
  the profit lines, the difference and the unclassified lines cannot be mapped, left out or repeated.

### Changed
- The report names the template it used. The figures of a mapping without a Balance Sheet Template do not change,
  and it keeps its configuration hash.

## 0.1.0 - 2026-12-19

Monthly planning from closed actual figures. Nothing is posted, and no budget or spending limit is changed.

### Added
- **Plan Version**: the profit and loss plan of a company, year, type and scenario, by account, cost center and
  month. Closed months keep their actual figures; the rest comes from the same months of a closed year or from a
  monthly average, then the assumptions, then management's adjustments. Every figure keeps the parts it was made of.
- Assumptions by account and cost center: quantity and price change, a monthly or total amount, quantity and rate.
  The most specific one applies, once; two equally specific ones stop the plan.
- Management adjustments: target, change by amount or percent, quantity and rate, and lock. Closed and locked
  amounts come off a target first; a target below them is refused, with the difference.
- Review and approval by someone else, refused when the ledger changed since the review. An approved version is
  never edited; a new version is made from it.
- Report **Plan Comparison**: plan and actual, how the plan was built, months, and two versions side by side, by
  account or cost center.
- Setting **Separate Plan Approver**, on by default.

## 0.0.1

Budget columns in the standard statements, budgeted balance sheet, advanced statements, statement templates,
temporary allocation and reporting columns.
