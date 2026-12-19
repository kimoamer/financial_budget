# Changelog

Versions follow [Semantic Versioning](https://semver.org): a fix raises the last number, a new function the middle
one, and a change that breaks stored data or the exchange contract the first.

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
