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

## Variance

Actual less plan, as in the Advanced Profit and Loss. *Effect* says whether it helps or hurts profit. A line
without a plan says *No Plan*; a plan of zero shows zero.

## Limits

- The calculation runs inside the request: 115,000 lines took 27 seconds on the test machine.
- Profit and loss accounts by cost center. Projects and other dimensions are not planned.
- Units of a quantity are not converted; the rate is for the unit the quantity is written in.
