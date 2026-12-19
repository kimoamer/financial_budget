# Consolidation Roadmap

Since 0.5.0 the **Group Statement** does the part described in [GROUP_REPORTING.md](GROUP_REPORTING.md): a group record, a
line dictionary, a presentation currency, matching and eliminations. What is left here: ownership, minority interest,
goodwill, historical rates for equity, and group fiscal calendars. The Advanced P&L itself is unchanged.

The Advanced P&L can now **combine** several companies, business units and cost centers into one report. Combining is not consolidating. This document states what the report does today, what a real consolidation would need, and where it would plug in. It was written before the Group Statement.

## 1. What "Combined" means today

- The amounts of the selected companies and cost centers are **added as recorded** in each company's GL and budgets.
- Each company's own mapping is applied first. Rows are then joined on the template line code (`REV_LOCAL`, `COGS_MFG`, ...).
- No elimination, no translation, no minority interest, no ownership percentage.
- The report says so on every run: *"Combined, not consolidated: amounts of ... are added together as recorded; intercompany balances are not eliminated and nothing is translated."*
- The word "Consolidated" is never used for this output.

Refused rather than guessed:

| Situation | Behaviour |
|---|---|
| Companies with different currencies | Refused ("Different currencies"). No default rate is applied. |
| Different fiscal years, YTD view | Refused. The Month view is allowed (same calendar dates) and says the years differ. |
| Different statement templates | Refused, with each company's template named. |
| A company without a mapping | Shown in the Unclassified lines, never dropped. |
| A company without a budget | Plan coverage "Incomplete", with a note naming the company. |

## 2. What a consolidation needs, and what exists for it

| Need | Exists now | Missing |
|---|---|---|
| Group structure and ownership | ERPNext `Company.parent_company` tree (the scope selector shows it) | Ownership %, control dates, acquisition and disposal dates; a "consolidation group" record with its own reporting currency and fiscal calendar |
| Intercompany identification | GL `party_type`/`party` and ERPNext's inter-company invoices and journal entries | A rule set that names intercompany accounts and counterpart companies; matching of both sides; a mismatch report with tolerance |
| Eliminations | None (deliberately) | Elimination entries (revenue/COGS, receivable/payable, dividends, unrealised profit in inventory), kept outside the companies' books and auditable |
| Currency translation | `Currency Exchange` records; ERPNext's presentation-currency helper (it loses the system Exchange Gain/Loss amount: see TEST_RESULTS §8.3) | Rate policy per line type (closing rate for BS, average for P&L, historical for equity); a translation reserve (CTA); rate source and date stamped on every run |
| Non-controlling interest | None | NCI share of profit and equity from ownership % |
| Calendar alignment | Fiscal-year check in `scope.check_fiscal_years` | Mapping of each company's fiscal periods to the group calendar |
| Mapping compatibility | Same template required; rows joined by line code | A group chart that maps each company's lines into group lines when templates differ |
| Budgets | Detailed budget reader per company; partial plans flagged | Group plan rules (eliminate intercompany budget too) |
| Permissions | Per company and cost center, server-side | A role that may see the consolidated group even when it cannot read every company's detail, with the detail hidden |

## 3. Where it would plug in

- **Scope:** `advanced_statements/scope.py` already resolves a list of company slices with permissions, currency and fiscal-year checks. A consolidation group would become one more way to produce that list.
- **Engine:** `income_statement.build` reads each company once and fills one "book" per column group plus the total. Eliminations would be a further, separately labelled book (an "Eliminations" column), never subtracted silently from a company's own column.
- **Translation:** a translation step would sit between each company's book and the total, with the rate shown per company. Until then the currency check stays a hard stop.
- **Balance Sheet:** the Advanced Balance Sheet is still single-company. Consolidating it needs translation reserve and NCI first.

## 4. Order of work if consolidation is approved

1. A business decision on the group: ownership, currencies, rate policy, eliminations in scope (owner: finance).
2. A consolidation group record and intercompany account rules.
3. Intercompany matching report (read-only), reviewed for at least one closed period.
4. Eliminations book in the P&L, then translation, then NCI.
5. Balance Sheet consolidation.
6. Acceptance against an accountant's manual consolidation of a closed period.
