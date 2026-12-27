# Changelog

Versions follow [Semantic Versioning](https://semver.org): a fix raises the last number, a new function the middle
one, and a change that breaks stored data or the exchange contract the first.

## 0.11.0 - 2026-12-27

Run `bench migrate`.

### Added
- **The rules behind an approved plan** (FB-04). The copy of the statement that is kept with a *Plan Version* names the row
  of the mapping that decided each amount, the *Revenue Budget Mapping* rule and version that placed each sale and cost, and
  what was decided of the factory's costs: source, line, reason, basis and costing policy. A statement *As Published* shows
  the rule by the row it had in the mapping. Copies from before are read as they are and need no new release.
- **The factory's cost that did not go into stock** (FB-03, D-11). *Attribute Factory Period Costs* in a draft Plan Version
  gives what is left of a factory cost to items, by amounts or percentages prepared elsewhere, and keeps a part on purpose
  with its reason. Only the view after allocation has the shares, in the place of the source's `RETAINED` row. The plan, its
  Budgets and the ledgers do not change. New in *Revenue Plan Detail*: the layer `FACTORY_ANALYTIC`, *Percentage of the Cost*
  and *Basis of the Share*. Plans and releases from before read as they did.
- *Sales Currency* in *Revenue Budget Mapping*, blank in every rule of today.
- `financial_budget.api.temporary_allocation_v1.read_rules`, for an app that divides the same ledger: what the Temporary
  Allocation splits, by account, cost center and date.
- *Plan %* for each column of the *Advanced Profit and Loss*, when the plan and the ratios are shown (FB-05, D-15). It is
  the plan of the line over the plan of its base in the same column. Without a plan or with a base of zero it is empty.

### Fixed
- *New Version* and *Test the Baselines* of an approved *Plan Version* work for who prepared the plan. They were refused to
  everyone without the right to submit, because Frappe asks that right for the page's copy of an approved document.
- A new group on a customer's card changed the details of a released plan and its fingerprint, and a plan that was not
  released yet was refused because "the details changed" (FB-04, INT-02). ERPNext writes the group into every document that
  links both, so *Revenue Plan Detail* keeps it as text now. It still follows a new name of the group, and a user limited to
  a group still sees its details only. A rule for one customer is not a new version either when the customer's group changes.
- An install asked `api.github.com` who owns ERPNext and stopped where that address is closed (INT-03, D-10). It names the
  owner itself now.
- The message of the *Advanced Profit and Loss* called every company Deterministic, whatever its setting (FB-05, D-17). It
  says now which sign policy signed the plan on the page and by what (*Plan Sign Policy*, *Balance Must Be*, *Root Type*),
  that a released plan keeps the signs it was approved with, and for which reports the company's setting counts. No figure
  changes.
- **Two people changing one draft at once.** Applying the revenue plan, importing administration shares and giving factory
  shares wait for each other, but the one that waited could still read the rows from before the other had written, and keep a
  fingerprint of them. The plan was then refused at its review. They read the rows under the lock now.
- **One cost divided in both apps** (INT-01, D-19). The Temporary Allocation could be enabled for actual amounts that an
  applied Allocation Run of Controlling, or its link of a cost to a sale, had already given. Saving is now refused and
  names the document, the cost center, the amount and the dates. The rules being saved decide, under a lock both apps
  take. Rules for the budget alone, another month, another cost center or an account outside the scope are not affected.
  An overlap from before is told at every save and stops the view *After Temporary Allocation* of its dates; the original
  view answers as always. Controlling stays optional: without it nothing changes, a version before 0.13.0 gives a warning,
  and one that cannot be read stops the setting, not the ledger.
- **Export sales on the local account** (FB-02, D-06). With one channel in a month, a sale of another channel than `LOCAL`
  took the income account of its item without a word. It now needs a rule for its channel, which may name that same
  account. A draft that was applied without one is stopped at its review, approval or release. Published releases are not
  read again and stay as they are.
- A sale in another currency than the closest rule is meant for went to its account without a word. It is stopped when
  the rule names a currency, and gets a warning when no rule does.
- Of two equal rules with one destination, the name decided whether the account of the item was replaced.
- **Who sees the figures of a whole company** (FB-01, D-05). A user limited to a customer, a customer group, a territory,
  a sales person, a channel, a brand, an item or a supplier saw the totals of all of them: the figures do not name them, so
  Frappe had nothing to filter by. One rule, `financial_budget/access.py`, now holds for lists, documents, prints,
  exports, tables asked for without their document, reports, prepared results, the budget columns of the standard
  reports and the API. Such a user is refused with the reason, and is not given a zero or a smaller plan.
  Unchanged: a user without limits, one limited to a company, one limited to a cost center (their part in *Plan
  Comparison*), a limit that holds for other documents only, and the employee record of the user.
- A user limited to one company saw what was applied to the plans of the others in *Revenue Plan Request*.

## 0.10.0 - 2026-12-27

Run `bench migrate`: three fields are added, and no document is changed.

### Added
- A Plan Version keeps the financial statement it was approved with, and a release is read with it: template, lines,
  rules, signs and the cost centers of each reporting column. See *The statement of a release* in `docs/PLANNING.md`.
- A plan is not approved when its statement changed since the review, and not released when it changed since the approval.
- `financial_budget.api.classification_v1.read_classification`, for an app that puts actual amounts beside a release.
- The filter *As Published by Plan Release* in Advanced Profit and Loss.
- A release from before this version says *Legacy Unverified*. Its figures and fingerprints are not changed.

### Fixed
- The mapping of today moved the amounts entered by hand of a plan that was already released, while the amounts of the
  Revenue Budget stayed on their lines.
- **Share Administration Costs** stored one cost twice when two assumptions name the same account and cost center, one
  for January and one for February, say: the file made for each had the months of both. Such a file now has the months
  of its own assumption. An import that would share the cost of a month under a second key is refused and names both. It
  takes the place of the other shares only where the month is its own assumption's, or theirs is not in the plan any more.
- A draft that has such shares already is *Blocked* until one of the two files is imported again. A release made with
  them stays as it is, and its reading after allocation is the conflict it was.

## 0.9.1 - 2026-12-27

### Fixed
- `read_released_plan` after allocation gave the shares of the administration costs without their statement line, so a
  statement by the template showed those costs as unclassified expense and its profit before tax too high. Each share now
  has the line of its own posting, found by its root key and never by the account alone or by who receives it. Nothing
  stored changes: a release made before is read correctly without a new one, and the view as posted is the same as it was.
- A share that does not lead to its own cost in the same month, account and cost center was left out without a word. The
  plan after allocation is now a conflict that names the cost, and has no rows.

## 0.9.0 - 2026-12-26

The approved plan of the app Revenue Budget goes into a Plan Version, and a released plan can be read with its
details. New doctypes and fields: run `bench migrate`. Without Revenue Budget everything works as before, and a plan
that does not use it is calculated and released exactly as in 0.8.0.

### Added
- *Revenue Budget Mapping*: the account and the cost center of gross sales, discounts, returns, cost of goods sold and the
  credit for cost loaded on stock, by item, item group, customer, customer group and sales channel. The highest priority wins, then the narrowest rule; two rules
  that say different things stop the plan.
- Plan Version: **Preview Revenue Budget** shows each account and month beside the plan, with the source rows behind it;
  **Apply Approved Plan** writes whole open months. A change of the source, the mapping or the plan after the preview is
  refused, and the same request twice writes once.
- *Revenue Plan Detail* keeps the rows, by item, customer, channel and component. Only their POSTING rows make the
  budget. They are frozen with the plan, and an adjustment on an amount that has them stops the plan.
- The preview opens with what the source plans, before any account is chosen, and lists the amounts that have no place
  yet. Draft budgets and months without sales hold the approval, each with its name.
- **Share Administration Costs**: a CSV file, or net sales, says which part of a cost belongs to which sale, item and
  customer. The share goes to the product center of its sale. The budget does not change.
- Plan Release: a plan with the Revenue Budget is released only if every saved Budget equals it **to the cent**. Before,
  100.01 was accepted for 100.00; plans without the Revenue Budget keep that tolerance.
- `financial_budget.api.epm_v1.read_released_plan`: the released plan for other apps, in the format `epm.v1`, as posted
  or after allocation. It names what changed since the release instead of hiding it.

### Fixed
- Two plans of one company released at the same moment were both in force, and their Budgets were there twice. The
  second one now stops with a message. The same for cash plans, for reversals, and for the number of a new version.
- After a reversal, the release that comes back lists the cancelled Budgets it replaces, and the reversal stops when they
  no longer read as they did.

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
