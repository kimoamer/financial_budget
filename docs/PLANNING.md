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

## Release

`release.py` turns an approved plan of type Budget into ERPNext Budgets, because that is the only place where
ERPNext checks a limit.

- One Budget holds the accounts of one cost center whose months have the same shares, to a hundredth of the currency.
  *Year Only* makes one Budget for each cost center, without monthly limits.
- What a Budget cannot hold is listed under *Not Released* and waits for a reason: an amount without a cost center,
  months that add up to zero, and a negative expense limit, which would stop every expense. ERPNext does not check a
  limit of zero, so those accounts are listed too.
- ERPNext Budgets are positive. A deduction is entered positive when the company's sign policy reads it as one.
- The release stops when: the plan is not approved or a newer version is; the closed months changed since the
  approval; another Budget limits the same account and cost center; or the user lacks the right to write Budgets.
- The saved Budgets are read back and compared with the plan month by month before anything takes effect.
- There is one active release for each company and year. Its Budgets cannot be cancelled on their own.
- Over 200 Budgets are written by a background job.

## Planning Schedule

Runs daily. The last closed month is the latest month end covered by the frozen date in Accounts Settings, an
Accounting Period or a Period Closing Voucher.

- *Rolling forecast*: once for each closed month, from the last forecast of the year, or else from its approved or
  latest plan, with its assumptions and adjustments. Rows that ended before the closing are dropped.
- *Next year*: once, in the months before the year starts. It takes the baseline that came closer to the last three
  closed months.
- A failure in one company is kept in *Last Result* and the error log, and does not stop the others.

## Variance

Actual less plan, as in the Advanced Profit and Loss. *Effect* says whether it helps or hurts profit. A line
without a plan says *No Plan*; a plan of zero shows zero.

## Limits

- The calculation runs inside the request: 115,200 lines took 14 seconds on the test machine, and an unchanged save
  10 seconds.
- Writing a Budget takes about 21 milliseconds: 1,200 of them took 26 seconds, and 43 seconds when they replaced
  1,200 others. When every account has its own monthly shares, every account needs its own Budget.
- The release writes to Budget only. Cash Budget is not written yet.
- Profit and loss accounts by cost center. Projects and other dimensions are not planned.
- Units of a quantity are not converted; the rate is for the unit the quantity is written in.
