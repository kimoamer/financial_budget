# Temporary Cost Center Allocation (Advanced P&L)

A transitional, reporting-only split of shared cost centers (for example IT) across other cost centers (for example faculties). It is used until standard ERPNext Cost Center Allocation is in use. It posts nothing: no GL Entry, Journal Entry or Budget is created or changed.

## Where it lives

| Part | File |
|---|---|
| Settings and rules | Financial Statement Mapping, collapsible section "Temporary Cost Center Allocation"; child doctype **Financial Statement Allocation Rule** (`source_cost_center`, `target_cost_center`, `allocation_percentage`, `allocation_scope`, `report_line`, `remarks`) |
| All allocation logic and validation | `advanced_statements/temporary_allocation.py` |
| Integration | `advanced_statements/income_statement.py` (calls `ta.prepare`, `ta.allocate_rows`, `ta.budget_parts`, `ta.note`), `advanced_statements/mapping.py` (configuration hash), the Advanced P&L report (filter "Allocation View" and drill-down columns) |
| Tests | `tests/test_temporary_allocation.py` (28 tests), `tests/test_scoped_allocation.py` (22 tests) |

Mapping fields: `enable_temporary_allocation` (default 0), `allocation_from_date`, `allocation_to_date` (both required when enabled), `allocate_actual` (default 1; it also applies to Last Year), `allocate_budget` (default 1), `allocation_rules`.

## Allocation Scope: which accounts of a source are shared

Each rule row has an **Allocation Scope**:

| Scope | Shared accounts of the source cost center |
|---|---|
| All P&L Accounts (default) | Every Income and Expense account, as before scopes existed |
| Expenses Only | Accounts whose Root Type is Expense |
| Income Only | Accounts whose Root Type is Income |
| Specific Report Lines | Accounts mapped, on the source, to the row's **Applicable Report Line**. One row per line and target |

- The account's Root Type or its report line **on the source cost center** decides, never the sign of an amount. A credit note on an expense account is still an expense. This does not depend on the Allocation Mapping Basis, which only decides the line a share is shown on.
- What is outside the scope is **retained** on the source: original = allocated + retained, for every account, cost center, period and measure (Actual, Plan, Last Year). The report notes print this equation.
- One source can have several scopes with their own percentages, for example one split for salaries and another for depreciation. Each scope, and each report line, must total 100%.
- Example: income 300,000 and expenses 1,000,000 on one source, Expenses Only. The targets receive 1,000,000 of expenses, the source retains 300,000 of income, and the result is −700,000 before and after.

## Sources shown in a Reference Only column

Reference Only (Reporting Columns) controls **presentation and the Total, not what is allocated**. Its cost centers can be sources; they can never be targets, because a share there would be outside the Total.

A Reference Only column with at least one source gives two columns, in both Allocation Views:

| Column | Content | In the Total |
|---|---|---|
| `<label> (reference, not in Total)` | The original amounts of all its cost centers, as posted and budgeted | No |
| `<label> (retained, not allocated)` | What the allocation left on its cost centers in the scope. In the Original Cost Centers view nothing is shared, so this is all of their amounts | Yes, once |

- Default View: a cost center of the column that is **not** a source stays reference only and outside the Total; a report note names it.
- **So making a reference cost center a source adds its result to the Default View Total, in both Allocation Views.** A column without sources changes nothing.
- Full Scope and Custom Scope: the same two columns. Every cost center of the scope is in the Total there, so those that are not sources are in the retained column too. A Reference Only column without sources stays an ordinary column of the Total.
- A source with a narrower scope that is in no default or reference column gets a column of its own in the Default View, so its retained amounts stay in the Total.

## Calculation

For each company in the reporting scope, when the report's Allocation View is **After Temporary Allocation**:

1. Read the GL with the existing reader and the user's permissions, by posting date (`readers.pl_actuals`).
2. Split each row that is on a source cost center and dated inside [From, To], by **largest remainder** in currency units:
   - each target gets the floor of its exact quota (`amount × % / total %`, computed with exact fractions);
   - the units left go to the largest remainders, ties by target name.

   So:
   - the shares add up exactly to the row;
   - every share has the row's sign (credits, reversals and negative amounts included);
   - the order of the rule rows never changes a figure;
   - one cent over five faculties goes to the one with the largest quota.

   Rows outside the dates stay on their posted cost center. A report range that crosses the end date is decided row by row.
3. Last Year rows follow the same rules, by their own historical dates.
4. Budget: each month segment of a source budget (monthly distribution, `budget_periods`) is split **once**:
   - its days inside [From, To] go to the targets, by the same largest-remainder rule;
   - its other days stay on the source.

   Monthly, quarterly and YTD columns therefore add the same shares. Budget day shares finer than a cent keep that fraction on the largest share, so a budget row is never changed by the split.

A report period with no budget days inside the allocation dates gets no share at all: no plan, and no Planned status. An allocated budget of 0 inside the dates is a plan of 0, with Planned status.
5. Then the existing mapping (with the target cost center), the scope selection, and the aggregation run as before. A selected faculty gets only its share. A source that was read only for its shares is dropped by the scope.

Only Income and Expense accounts are read by the P&L, so Balance Sheet accounts are never allocated. Shares are never split again: a target cannot be a source. The Balance Sheet, Policy Impact, Cash Flow and Cash Management are not touched.

Drill-down: a share has its own account row, "Account / Target (allocated x% from Source)", with the columns Allocated From, Allocation %, Source Actual, Source Plan and Source Last Year. Its Actual link opens the General Ledger of the **source** cost center:
- dated from the later of the report start and Allocation From, to the earlier of the report end and Allocation To;
- with the report's Finance Book and "Include Default FB Entries".

**Amount Type** says what each account row is: Direct (posted there, not part of the allocation), Allocated (a share), Retained (left on a source) or Reference (an original amount, outside the Total). **Source Line** is the line of the account on the source. Cost Center is the target of a share, and Mapping Rule the rule that classified it. The card **Allocation Difference** is original - allocated - retained of the sources over Actual, Plan and Last Year; the view is refused if it is not 0.

Its total equals Source Actual (tested against ERPNext's General Ledger report). A share is never shown as an entry posted on the target.

The source's own row keeps only its entries outside the allocation dates. Its drill-down is dated to that part of the report period when it is one range, for example 2027-01-01 to 2027-06-30 for a July–June report with an allocation ending 2026-12-31. When the allocation lies inside the report period, the kept entries form two ranges, which one General Ledger link cannot show. The link then covers the whole period, and the row's Control column says "Drill-down also lists the entries of … to …, which are allocated to the targets".

Plan status of a share: only a budget share of the same account, target and source makes it Planned. With Actual-only allocation the share shows No Plan; the source's own Planned is never inherited. A source whose budget days were all shared shows No Plan for its remaining actual. Whole-company and partial reports give the same status.

Report notes (folded under "Report notes"):
- "Temporary Allocation: Active for …": the dates, what is allocated, the number of source cost centers and the amount moved per measure.
- "Temporary Allocation reconciliation, before the scope": Actual, Plan (signed as profit, every budget read) and Last Year, read and reported, with what they cover. That is "all cost centers of the company", or "the cost centers read for this report" when the scope or the user's permissions limit what is read; a partial total is never called company-wide. If read and reported differ at the currency precision, the allocated view is refused.

The summary card of the check against ERPNext is labelled **Posted GL vs ERPNext P&L** in the allocated view: it compares the GL as posted, never the shares. In the original view it keeps its label, and the notes say the allocation is inactive.

## Validation (server side, on save, when enabled)

- From and To are set, and From ≤ To.
- Actual, Budget or both are selected.
- At least one rule.
- Source and target belong to the mapping company, are leaf cost centers, and are not disabled.
- No self-allocation.
- Each percentage is more than 0 and at most 100.
- The percentages of each source total 100% in each Allocation Scope (and each report line), at the field precision.
- No duplicate source, target and scope; a duplicate with another percentage is reported as a conflict.
- The scopes of one source do not overlap: All P&L Accounts with anything else, or Expenses Only with a report line that takes expenses.
- Applicable Report Line is a Mapped line of the company's P&L template (not a heading, total, ratio or system line), and is set only for Specific Report Lines.
- No target is in a Reference Only column.
- No target is also a source. This covers both cascading and circular rules.
- No submitted standard **Cost Center Allocation** that starts on or before To and has a source as its main cost center or as one of its targets (double allocation).
- No cost of the period that **Controlling** already gave, when that app is installed and **Allocate Actual** is on: what an applied Allocation Run moved, and what a Sales Cost Link ties to a sale. Reverse the run or delete the link first, or leave the cost center, the accounts or the dates out. Decided with the rules being saved, under the lock of the Company, which an approval in Controlling takes too.

A disabled allocation is kept as history and is not validated.

The form offers only leaf, enabled cost centers of the mapping company. Group budgets keep their current behaviour (Unallocated Plan on the group), because rules accept leaves only.

## Safety at report time

- **Invalid configuration**, for example a cost center disabled after the rules were saved: the allocated view is refused with the reasons; it does not warn and continue. The original view still works.
- **Standard allocation overlap** (for example a Cost Center Allocation submitted after the rules were saved): the allocated view is refused with the conflicting document named. The original view still works.
- **Overlap with Controlling** (from before 0.11.0): the allocated view of those dates is refused with the documents named. The original view and other periods still work.
- **Permissions**: the GL is read with the existing match conditions, and the scope is intersected with the user's permitted cost centers. A user who may not read every source cost center of the company (on both GL Entry and Budget) cannot use the allocated view, because a share cannot be computed from a partial source. The original view still works. A user who may read the sources and some targets sees only those targets' shares.
- Companies without an enabled allocation are shown as posted, with a note. Allocations never cross companies.
- The allocation settings are part of the mapping's configuration hash, but only when enabled. Mappings without an allocation keep their existing hash. Allocation Scope and Applicable Report Line enter it only when a rule uses a scope other than All P&L Accounts, so existing allocations keep theirs too.

## Configuration for Heliopolis University El Salam

1. Open Financial Statement Mapping of the university company, then the section **Temporary Cost Center Allocation**.
2. Tick **Enable Temporary Allocation**. Set **Allocation From** (for example 2026-07-01) and **Allocation To**: the day before standard allocation starts (for example 2026-12-31).
3. Keep **Allocate Actual** and **Allocate Budget** ticked, or untick one.
4. Add one row per source and target, using the ERPNext cost center names. For example, `9011 - IT - HUS` to `1011 - Pharmacy - HUS` 49.44, `1010 - Engineering - HUS` 8.63, `1012 - Business & Economics - HUS` 5.79, `1013 - Physical Therapy - HUS` 23.68, `1014 - Organic Agriculture - HUS` 12.46 (total 100).
5. Save. Any error lists the row and the reason.
6. In Advanced Profit and Loss, set **Allocation View** to "After Temporary Allocation". The filter is shown only when some mapping has the allocation enabled.

The university mapping sheet is not on this machine, so the dry-run import preview (§11 of the request) was not prepared. When the sheet is available, enter its leaf rows in a mapping on a test site first. The save validation reports every missing, cross-company, group, disabled or duplicated cost center by row; nothing is resolved silently. Then compare "Original" and "After" for the same period: company totals must be equal.

## Cutover and rollback

- **Cutover to standard allocation**: set Allocation To to the day before the standard Cost Center Allocation's Valid From. Saving is refused if they overlap.
  - Entries up to Allocation To keep their temporary shares in the reports.
  - Later entries are split by ERPNext when posted, so they are counted once.
  - Reports across the date combine both.
- **Disable**: untick Enable Temporary Allocation. The rules are kept. The allocated view then shows the original cost centers, and the original view is unchanged at every step.
- **Rollback of the code**: revert the feature commit. The mapping fields and the child table then stay in the database unused, until a `bench migrate` with their removal.
- **Removal later**: once historical reporting no longer needs the temporary shares, remove:
  - `temporary_allocation.py`;
  - its calls in `income_statement.py` and `mapping.py`;
  - the report filter and columns;
  - the mapping fields;
  - the child doctype.

  No historical configuration is deleted automatically.

## Performance

- When the allocated view is used for a company with an enabled allocation, the GL is read grouped by posting date as well, so it returns more rows: one per account, cost center and day instead of one per account and cost center.
- Splitting adds one pass over those rows.
- The original view and companies without an allocation run exactly as before.

Measured on afs-test.local (laptop-class bench), on AFS Scale Co with about 111,000 GL rows:
- 100,000 synthetic rows across 18 months, 35% of them on four shared cost centers, were inserted in one transaction and rolled back afterwards, so 0 were left;
- four sources, with 13 rules;
- best of 3 runs, cold caches.

| Advanced P&L | Original | After allocation | Ratio |
|---|---:|---:|---:|
| YTD Jul–Nov | 4.66 s | 4.49 s | 0.96 |
| YTD full year (crosses Allocation To) | 5.10 s | 7.66 s | 1.50 |
| YTD with account rows (445 / 900 rows) | 4.54 s | 6.00 s | 1.32 |
| Columns by cost center | 4.59 s | 6.01 s | 1.31 |
| Columns by period, monthly, full year | 10.68 s | 12.67 s | 1.19 |
| Partial scope, Business Unit A | 3.48 s | 4.82 s | 1.38 |

Net profit (Actual, Plan, Last Year) was the same in both views for every whole-company case. The partial scope differs on purpose: it receives its shares. This is a synthetic volume test, not the university's data.

## Verification (review of PR #3, 2026-12-15)

| Check | Result |
|---|---|
| `test_temporary_allocation` | 25/25 (28/28 with the edge cases below). Seven new tests: largest remainder (small, negative, many targets, ties), row order, month/quarter/YTD budget shares, share plan coverage (Actual-only, Budget-only, whole vs partial), drill-down against ERPNext's General Ledger, independent GL reconciliation and labels, refusal of a configuration that no longer validates, real XLSX export read back with openpyxl |
| Full financial_budget suite, Frappe 15.121.3 / ERPNext 15.121.6 | 118/118 on afs-test.local and on afs-fbonly.local (without Cash Management) |
| Full financial_budget suite, Frappe 15.124.0 / ERPNext 15.124.1 | 118/118 on afs-v15124.local (after `bench migrate` of that test site) |
| UAT from real documents, permissions, restricted group user | 138/138, 30/30, 30/30 |
| Prepared Report on a real RQ worker (`bench worker`) | Completed in 2 s with an RQ job id; the 43 rows equal a direct run, including 10 shares and their clipped drill-down dates |
| Performance | See the table above |

The university's deployed Frappe/ERPNext versions were not available here. Both 15.121 and 15.124 pass. Compare the university's versions (`bench version`) with these before installing.

Edge cases (2026-12-15, after PR #4):
- no budget share or Planned status outside the allocation dates, and a zero budget kept as a plan of 0;
- the source's kept entries are drilled down on their own dates, or the limit is stated.

Three new tests, which fail on the previous code. financial_budget 121/121 on afs-test.local and afs-fbonly.local; UAT 138/138, permissions 30/30, group 30/30.

Allocation Scope and Reference Only sources (2026-12-20): see TEST_RESULTS.md §12.

## Limitations

- A source with All P&L Accounts that is in no default or reference column keeps what is outside the allocation dates outside the Default View scope, as before; Full Scope shows it.
- A budget entered on a **group** cost center is never shared and is not part of a retained column (rules accept leaves only).
- Leaf cost centers only; no allocation of group cost centers or of entries without a cost center.
- One level only; no cascading.
- Percentages are fixed for the whole date range. To change them, end one configuration and enter the new percentages. There is one range per mapping, so a mid-period change needs a second rule set, which this version does not support.
- Shares are computed for the report and are not stored.
- The view needs read access to every source cost center.
- Advanced P&L only. The ERPNext P&L, Budget Variance, Advanced Balance Sheet and Cash Flow show posted cost centers.
