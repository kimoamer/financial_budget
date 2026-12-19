# Group Reporting

The statements of several companies side by side, under one set of lines and one currency, and then without what the
companies did with each other. Nothing is posted. It is a management view, not a legal consolidation.

## Setting it up

A **Reporting Group** holds:

- the presentation currency and the group's P&L and Balance Sheet templates;
- the companies;
- the **line dictionary**: which line of the group each line of a company belongs to. A company on the group's own
  template needs no rows. *List Missing Lines* fills in the rest and proposes the same code. A line that is not in the
  dictionary is shown as unclassified and named in the notes, so the total stays complete;
- **accounts between companies**: loans, current accounts, investments and recharges used with one other company.
  Customers and suppliers with *Represents Company* are found without being listed;
- the line that holds translation differences, when a company has another currency.

## Currency

Rates come from Currency Exchange records only. A missing rate stops the report.

| Amount | Rate |
| --- | --- |
| Income and expense | average of the month-end rates from the start of the year |
| Balances, equity included | the rate at the report date |
| Profit in the balance sheet | the profit of the P&L; the rest goes to the line for translation differences |

## Matching and eliminations

An **Intercompany Matching** compares, for one month end, what each company shows with the other:

| Kind | One side | Other side |
| --- | --- | --- |
| Income and Expense | income of sales invoices to the other, or listed income accounts | expense of purchase invoices from the other, or listed expense accounts |
| Balances | receivables and listed assets | payables and listed liabilities |
| Investment and Capital | listed investment | listed capital |

Only the part both sides agree on is eliminated, from both. A difference above the tolerance stays in the group's
figures and needs a reason. *Other Eliminations* takes what the ledger does not show, such as profit in stock bought from
the group; those rows must balance. After approval the **Group Statement** of the same date shows the eliminations in
their own column. If the books change afterwards the report says so.

## Access

A company the user may not read is left out, and the report says it shows a part of the group. The matching opens only
for someone who may read every company in it.

## Limits

- Year to date only, and every company needs the same fiscal year dates.
- Eliminations apply to actual figures; the plan is only added up.
- A purchase from the group that went into stock has no expense to match, so the sale stays as a difference until an
  *Other Elimination* is entered.
- No minority interest, goodwill, ownership percentages or historical rates for equity. Ratio lines are not shown.
