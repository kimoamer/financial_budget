# Planning

## Where a plan figure comes from

`planning.py` calculates; the form, the lines and the report show the same result.

| Step | What happens | Stored on each line |
| --- | --- | --- |
| Closed months | Ledger figures up to *Last Closed Month* | `kind = Actual`, `amount` |
| Baseline | *Same Months* of one closed year, or the *Monthly Average* of closed months | `baseline` |
| One-time amounts | Documents left out of the baseline, never out of the closed months | `excluded` |
| Assumptions | The most specific row for the account, cost center and month | `quantity_effect`, `price_effect`, `rule_effect` |
| Adjustments | In order, on open and unlocked amounts | `adjustment`, `locked` |

Amounts are in the natural sign of the section: income is credit less debit, expense is debit less credit.

## Rules

- The reference is whole, closed months of one fiscal year, so two years are never mixed. The fiscal year does not
  have to follow the calendar.
- Nothing is filled in silently. A reference month without entries, an account used this year that the plan leaves
  empty, a disabled account or cost center, and books still open are listed under *To Confirm*, and the plan waits
  for a reason. If the points change, the acceptance is asked for again.
- An assumption that gives an amount names one account and one cost center. *Growth* may name a group or nothing.
- A target covers every month of its row, closed ones included. What is left after closed and locked amounts is
  divided by the present amounts. If these add up to zero, the plan asks for one account and one cost center.
- A draft is calculated again on every save, and once more on approval. Approval is refused when any figure changed.
- The approver is not the owner, the last editor or someone who asked for an adjustment, unless the setting
  *Separate Plan Approver* is off.
- *Test the Baselines* hides the last three closed months and shows how far each baseline would have been.
- A plan shows company totals, so a user limited to some cost centers cannot open one. *Plan Comparison* shows them
  their own part, in the plan and in the ledger alike.

## Revenue Budget

`revenue_plan.py` takes the approved plan of the app Revenue Budget through `revenue_budget.api.epm_v1.read_approved_plan`.
That app decides quantities, prices, discounts and the cost plan; this one decides accounts, cost centers and the
statement line.

- A rule of *Revenue Budget Mapping* places gross sales, line discounts, returns, commercial discounts, cost of goods
  sold and the credit for cost loaded on stock. Selling and production expenses bring their own account and cost center.
- The cost of goods sold comes as one amount for each item. A rule for a channel or a customer divides it by the cost
  of the sales themselves. An income account that does not fit the channel of its sale waits for a rule.
- The income account of an item is the one of its local sales (`LOCAL`). A sale of another channel takes it only when a
  rule of *Gross Sales* names that channel and that account; a rule for every channel does so when it replaces the account
  of the item (0.11.0). Without one the preview stops, and so do Apply, the approval and the release.
- *Sales Currency* in a rule is a condition: the sale of a customer whose closest rule is for another currency stops the
  preview, and no wider rule takes its place. Without it a sale in a foreign currency gets a warning, not an error. The
  amount of the company comes from the source and is not converted again; a missing exchange rate stops the preview.
- The preview shows what the source plans first, then the amounts that have no place yet, then what would be written.
- Whole open months only. The source owns its accounts and cost centers in these months: an assumption on the same
  amount is refused. A sales account that is not in the source is written as a confirmed zero.
- The rows are stored in *Revenue Plan Detail*. `POSTING` rows are the budget; `ATTRIBUTION`, `COMPONENT`, `DRIVER`,
  `ADMIN_ANALYTIC` and `FACTORY_ANALYTIC` explain it and are never added to it.
- The source and the mapping are read again when the plan is sent for review, approved and released. A draft budget in
  one of the months holds the approval.
- *Share Administration Costs* names the sales row of each share, and the share goes to the product center of that sale.
  A cost is one account and cost center in one month, and is shared once, whatever number of assumptions name it
  (0.10.0): the file made for an assumption has the months whose amount that assumption says, and shares of a month under
  a second key are refused.

### The factory's cost that did not go into stock

Revenue Budget posts a factory cost whole (`FACTORY_EXPENSE`, 400), meets what was loaded on goods with a credit
(`ABSORPTION`, 240) and says what is left (`RETAINED`, 160). What is left belongs to the period and to no item, so no item
has its whole planned profit. *Attribute Factory Period Costs*, in a draft after the revenue plan was applied, takes the
shares that were prepared for it (0.11.0):

- It lists each factory cost with its source and revision, month, account, cost center, statement line, the whole cost,
  what was loaded, what is left, what was given and what is kept. A selling cost with a `RETAINED` row is not listed.
- The file has one line for each item: an amount, or a percentage of what is left with its basis. A line without an item
  is the part kept on purpose and needs a reason. An item must be sold or made in the plan of that month. A customer is
  optional, and is accepted only with a sale of that item to them in the month.
- The preview writes nothing and shows each share now, after, and the change. Writing replaces the shares of the costs
  in the file and of no others. The same request twice is answered once, and a preview from before another change is
  refused.
- The shares never pass what is left: 200 of a cost of 400 with 240 loaded is refused. When the source's own rows do not
  agree on what is left, nothing is worked out in their place: the line is named, and the plan is not applied with it.
- What is neither given nor kept is a point to confirm before the plan is approved, and stays apart in the answer.
- The rows of the source stay as they came. `read_released_plan` gives them as they are in the view `ORIGINAL`; in `AFTER`
  the shares, the kept part (`RETAINED`) and the undecided part (`UNALLOCATED`, with the issue `FACTORY_NOT_SHARED`) take
  the place of the `RETAINED` row. No posting, Budget, Monthly Distribution or administration cost is made, and the limits
  of a release are the same with shares and without.
- The shares have a fingerprint of their own beside that of the source, on the plan and on its release. Applying a changed
  source blocks the plan until they are given again or removed, and a new version starts without them and says so.

## Release

`release.py` turns an approved plan of type Budget into ERPNext Budgets, because that is the only place where
ERPNext checks a limit.

- One Budget holds the accounts of one cost center whose months have the same shares, to a hundredth of the currency.
  *Year Only* makes one Budget for each cost center, without monthly limits.
- What a Budget cannot hold is listed under *Not Released* and waits for a reason: an amount without a cost center,
  months that add up to zero, and a negative expense limit, which would stop every expense. ERPNext does not check a
  limit of zero, so those accounts are listed too.
- Cost of goods sold, valuation, stock adjustment and rounding accounts get a Budget of their own whose action is
  *Ignore*, whatever the release says: sales and production post them, so a limit would refuse a delivery.
- ERPNext Budgets are positive. A deduction is entered positive when the company's sign policy reads it as one.
- The release stops when: the plan is not approved or a newer version is; the closed months or the financial statement
  changed since the approval; another Budget limits the same account and cost center; or the user lacks the right to write Budgets.
- The saved Budgets are read back and compared with the plan month by month before anything takes effect.
- A plan with the Revenue Budget is compared to the cent, and any difference stops the release. A Budget with yearly
  limits only, or on a cost center above, stops it too.
- There is one active release for each company and year. Its Budgets cannot be cancelled on their own.
- Over 200 Budgets are written by a background job.

### The statement of a release

Since 0.10.0 a Plan Version keeps the financial statement it was approved with (`classification.py`): the template with
its lines, the policies, the rules and signs of the P&L accounts, the line of each account and cost center of the plan,
and every cost center in each reporting column. It has no amounts and no customers; the plan and its details are named by
their fingerprints.

- It is taken on the server at every save, and again at the approval. When the template, a policy, a rule, a line or a
  column changed since the plan was sent for review, the approval is refused; since the approval, the release is
  *Blocked*, and it names what changed. A new account or cost center, and a rule for one, change nothing.
- *Classification Snapshot* is of permission level 1, which no role has: it is in no form, list, export or history.
  *Classification Digest* proves it. A copy that is not the one that was released is a conflict, and nothing is read.
- `read_released_plan` puts every amount on the line it was approved with. The fields of epm.v1 are the same.
- `financial_budget.api.classification_v1.read_classification` (epm.classification.v1) gives another app the lines of
  its actual amounts on the same day's rules. An account or a cost center made later has no line in them.
- *Advanced Profit and Loss* has the filter *As Published by Plan Release*: plan, actual, last year and columns, all as
  the release was published, also for one that was replaced. Without it the report is on today's mapping and the
  Budgets in force, as before.
- A release from before 0.10.0 has no copy. It is never made up afterwards: the release says *Legacy Unverified*, its
  fingerprints and figures stay, and amounts entered by hand are on the lines of today's mapping, as they were read
  until now. A plan approved before the update can be released after someone accepts this with a reason.
- An account that is renamed after the approval is another account to the copy.

## Planning Schedule

Runs daily. The last closed month is the latest month end covered by the frozen date in Accounts Settings, an
Accounting Period or a Period Closing Voucher.

- *Rolling forecast*: once for each closed month, from the last forecast of the year, or else from its approved or
  latest plan, with its assumptions and adjustments. Rows that ended before the closing are dropped.
- *Next year*: once, in the months before the year starts. It takes the baseline that came closer to the last three
  closed months.
- A failure in one company is kept in *Last Result* and the error log, and does not stop the others.

## Cash Plan

**Cash Timing**, one for each company, says when income and expense become cash. Each row names an account or a group;
the account's own row applies, or else the nearest group above it.

| In a row | Meaning |
| --- | --- |
| Percentages `60, 40` | 60% in the month itself and 40% in the next. They add up to 100. |
| Tax % | Added to what is received or paid. The net tax is paid after the months set. |
| No Cash | Another balance changes instead of cash: accumulated depreciation, a provision, stock. |

A **Cash Plan** takes a Plan Version and starts from the ledger at its last closed month:

1. Planned income and expense raise what customers owe and what is owed to suppliers, and the percentages settle them.
2. Invoices already open follow the due date of each instalment. Overdue amounts follow their own percentages; the rest
   stays open and is listed as a point to confirm.
3. Taxes due, then loans, capital and purchases of assets entered in the plan.

Every amount changes two accounts, so the planned balance sheet balances. What falls after the year stays in the
balances and is shown as *Due After the Year*. Cost of goods sold can be *Cash*, which means stock is bought again as it
is sold, or *No Cash* against stock, and then the purchases must be entered. A stock that would go below zero is listed.

On submit the figures become a **Budgeted Balance Sheet** with its Cash Flow Planning Adjustments: the plan column of the
Balance Sheet and Cash Flow reports, under the plan's scenario. With *Also Set the Cash Budget*, and Cash Management
installed, the first plan creates a **Cash Budget** and a later one creates a **Cash Budget Revision**, which keeps what
was already spent. Categories must be Liquidity Categories of the same direction. Cancelling a cash plan puts the one
before it back. Documents made by hand for the same year and scenario are never replaced: they are listed, to be
cancelled first. A forecast shows its cash and cannot be submitted.

The Cash Flow report adds depreciation back from ERPNext's Budget, so release the plan first; otherwise the report shows
the depreciation as a difference.

## Variance

Actual less plan, as in the Advanced Profit and Loss. *Effect* says whether it helps or hurts profit. A line
without a plan says *No Plan*; a plan of zero shows zero.

## Limits

- The calculation runs inside the request: 115,200 lines took 14 seconds on the test machine, and an unchanged save
  10 seconds.
- Writing a Budget takes about 21 milliseconds: 1,200 of them took 26 seconds, and 43 seconds when they replaced
  1,200 others. When every account has its own monthly shares, every account needs its own Budget.
- A cash plan of 115,200 plan lines took 13 seconds to calculate and 12 to submit, most of it to check that the
  closed months did not change.
- The cash plan is in the company's currency and at company level, not by cost center. Tax is one account and one
  payment delay. Purchases of stock and assets are entered, not derived from quantities.
- Service and production capacity is not checked: that needs planned quantities by item or service.
- Profit and loss accounts by cost center. Projects and other dimensions are not planned.
- Units of a quantity are not converted; the rate is for the unit the quantity is written in.
