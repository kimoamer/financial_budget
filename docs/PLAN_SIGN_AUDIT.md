# University scholarship plan sign: audit

Read-only. Nothing in this audit changes budgets, mappings, accounts or the report's calculations.

## Reported symptom

From the university's Advanced P&L:

| Line | Plan |
|---|---|
| Total Revenue | 423,252,704.78 |
| Scholarship Discount | -42,603,981.67 |
| Net Revenue | 465,856,686.45 |

The actual scholarship is deducted correctly, but the planned scholarship increases Net Revenue: 423,252,704.78 + 42,603,981.67 = 465,856,686.45 exactly. The magnitude is right and only the sign is wrong, so this is one sign flip, not a doubled amount.

## How the plan sign is decided (code)

1. **Template** (University v1):
   - SCHOLARSHIP is a Mapped line with display sign **Reversed**.
   - `NET_REVENUE = TOTAL_REVENUE + SCHOLARSHIP` adds profit contributions.
   - A deduction therefore has a negative contribution and is shown positive. The template treats the actual correctly.
2. **Budget input:** ERPNext budgets are entered as positive amounts.
3. **Plan sign (Advanced P&L, always deterministic):** `sign_policy.deterministic_contra` checks, in order:
   1. the **Plan Sign Policy** of the most specific mapping rule covering the account (Natural / Contra);
   2. else the account's **Balance Must Be**;
   3. else the **root type**.
   For an Income account the root type means natural, so the budget counts as revenue. The actual never decides.
4. `signed_plan`: income +, expense −, contra reversed.

**The two possible readings of a shown plan of −42.6M:**
- *Positive budget, not contra:* +42.6M contribution, shown −42.6M, so Net Revenue = Total + 42.6M. This matches the report.
- *Negative budget, contra:* also +42.6M. Both readings give the same figure, so the raw budget sign must be read to tell them apart.

## Diagnosis against the five possible causes

| Cause | Finding from the code | To confirm on the university site |
|---|---|---|
| 1. Budget input sign | Only applies if the scholarship budgets were entered negative | `amount_as_entered` of the budgets |
| 2. Mapping sign policy | The SCHOLARSHIP rule likely has no Plan Sign Policy (or has Natural) | `plan_sign_policy` of the account |
| 3. Contra-revenue treatment | **Most likely cause.** Without Contra, a positive budget on an Income account is read as revenue, while its debit actual is a deduction. The template's Reversed display and `+ SCHOLARSHIP` formula are correct; the plan side is just not marked as contra. | `causes` starts with "3 Contra treatment not configured" |
| 4. Sign normalization | The legacy policy (standard reports with budget columns) reads it as contra because its actual is negative. The Advanced P&L does not let the actual decide. So the two disagree for this account, and the report flags it as "Needs Sign Review". | `plan_sign.legacy_reports` differs from `advanced_report` |
| 5. Parent/child budget overlap | Would double or drop amounts, not flip the sign. The figures show a pure sign flip. | `overlap_status` of the budgets; a budget on group account 49000 |

**Reproduced in a rolled-back test** (`test_scholarship_plan_sign_audit`), on the University template with a 12,000 positive scholarship budget and a −5,000 actual:
- **With Contra:** Scholarship plan 12,000 and Net Revenue = Total Revenue − 12,000.
- **Without a policy:** Scholarship plan −12,000 and Net Revenue = Total Revenue + 12,000. This is the university symptom. The actual is unchanged.
- The audit reports cause 3 and the cause 4 difference, and leaves the budgets untouched.

**Not verified:** the university database is not on this machine, so the root cause above is not confirmed on real data. Run the diagnostic below on the university site.

## Diagnostic for the university site (read-only)

After deploying this commit:

```bash
bench --site <university-site> execute financial_budget.financial_budget.advanced_statements.plan_sign_audit.run --kwargs '{"company": "<university company>", "fiscal_year": "<fiscal year>", "like": "Scholarship"}'
```

- **What it covers:** every account whose name contains "Scholarship" (49000 - Scholarship - HUS, 49100 - Students Scholarships - HUS) and their descendants.
- **What it returns, per account:**
  - root type, group flag, parent and Balance Must Be;
  - the mapping rule and its Plan Sign Policy;
  - the sign the Advanced P&L uses and what decided it, plus the legacy sign;
  - every budget as entered, with its submission and parent/child overlap status;
  - the report's actual and plan per cost center;
  - the causes that apply.
- **Report lines:** it also returns the scholarship, Total Revenue and Net Revenue lines with their plan, actual, plan status, display sign and formula.

Without deploying, the same inputs can be read in SQL (`bench --site <university-site> mariadb`):

```sql
select name, root_type, is_group, parent_account, balance_must_be from tabAccount
 where name like '49%- HUS';
select m.company, m.sign_policy_mode, m.overlap_policy_mode, r.idx, r.account, r.cost_center, r.report_line, r.sign_policy
 from `tabFinancial Statement Mapping Rule` r join `tabFinancial Statement Mapping` m on m.name = r.parent
 where r.account like '49%- HUS' or r.report_line = 'SCHOLARSHIP';
select b.name, b.docstatus, b.fiscal_year, b.cost_center, ba.account, ba.budget_amount
 from `tabBudget` b join `tabBudget Account` ba on ba.parent = b.name
 where ba.account like '49%- HUS' order by b.fiscal_year, ba.account, b.cost_center;
```

## Recommended configuration (not applied)

If the diagnostic shows positive budgets and no Plan Sign Policy (cause 3):

1. In the company's **Financial Statement Mapping**, set **Plan Sign Policy = Contra** on the rule that maps the scholarship accounts. A rule on group 49000 covers 49100.
2. Save, review the preview, and run the report again.
3. Expected result: the Scholarship plan is shown as +42,603,981.67, and Net Revenue plan = 423,252,704.78 − 42,603,981.67 = 380,648,723.11.

Do not reverse or resubmit the budgets. Do not set Balance Must Be = Debit on the accounts either: ERPNext would then refuse entries that leave them in credit.

If the budgets were instead entered negative (cause 1), the plan is already contra by coincidence. The figures then show the result of a negative input under a Contra policy, and the fix is a budget data decision for the university, not a code change.

## Partial Plan indicators (separate)

A line's Plan Status comes from its own (account, cost center) details:
- **Partial Plan** when some details are planned and others have actual or last-year amounts without a budget. It also appears when more than one non-planned status mixes (No Plan, Needs Sign Review, Parent Budget / Allocation Not Confirmed, Unallocated Plan).
- **A total** is Partial as soon as any part is not Planned.

So a scholarship detail flagged "Needs Sign Review" alone makes Net Revenue, Operating Surplus and Net Surplus show Partial Plan, even when every revenue line is fully budgeted. Setting the Contra policy clears that flag. The remaining Partial lines are then cost centers with actuals but no budget.

To list them per line:

```bash
bench --site <university-site> execute financial_budget.financial_budget.advanced_statements.plan_sign_audit.partial_plans --kwargs '{"company": "<university company>", "fiscal_year": "<fiscal year>"}'
```

On afs-test.local (AFS University, 2026-2027): Tuition is Partial with 1 planned and 4 unbudgeted cost centers, and Total Revenue, Net Revenue, Operating Surplus and Net Surplus inherit it.
