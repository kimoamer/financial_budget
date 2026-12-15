# Temporary Cost Center Allocation (Advanced P&L)

A transitional, reporting-only split of shared cost centers (for example IT) across other cost centers (for example faculties). It is used until standard ERPNext Cost Center Allocation is in use. It posts nothing: no GL Entry, Journal Entry or Budget is created or changed.

## Where it lives

| Part | File |
|---|---|
| Settings and rules | Financial Statement Mapping, collapsible section "Temporary Cost Center Allocation"; child doctype **Financial Statement Allocation Rule** (`source_cost_center`, `target_cost_center`, `allocation_percentage`, `remarks`) |
| All allocation logic and validation | `advanced_statements/temporary_allocation.py` |
| Integration | `advanced_statements/income_statement.py` (calls `ta.prepare`, `ta.allocate_rows`, `ta.budget_parts`, `ta.note`), `advanced_statements/mapping.py` (configuration hash), the Advanced P&L report (filter "Allocation View" and drill-down columns) |
| Tests | `tests/test_temporary_allocation.py` (18 tests) |

Mapping fields: `enable_temporary_allocation` (default 0), `allocation_from_date`, `allocation_to_date` (both required when enabled), `allocate_actual` (default 1; it also applies to Last Year), `allocate_budget` (default 1), `allocation_rules`.

## Calculation

For each company in the reporting scope, when the report's Allocation View is **After Temporary Allocation**:

1. Read the GL with the existing reader and the user's permissions, by posting date (`readers.pl_actuals`).
2. Split each row that is on a source cost center and dated inside [From, To]: `share = amount × % / 100`, rounded to the currency in rule order. The last target takes the rounding difference, so the shares always add up to the row. Signs are kept (credits, reversals, negative amounts). Rows outside the dates stay on their posted cost center. A report range that crosses the end date is decided row by row.
3. Last Year rows follow the same rules, by their own historical dates.
4. Budget: each source budget is split by its days (monthly distribution and pro-rating, `budget_periods.allocate`). The days inside [From, To] go to the targets; the other days stay on the source.
5. Then the existing mapping (with the target cost center), the scope selection, and the aggregation run as before. A selected faculty gets only its share. A source that was read only for its shares is dropped by the scope.

Only Income and Expense accounts are read by the P&L, so Balance Sheet accounts are never allocated. Shares are never split again: a target cannot be a source. The Balance Sheet, Policy Impact, Cash Flow and Cash Management are not touched.

Drill-down: a share has its own account row, "Account / Target (allocated x% from Source)", with the columns Allocated From, Allocation %, Source Actual, Source Plan and Source Last Year. Its Actual link opens the General Ledger of the **source** cost center, where the posted entries are. A share is never shown as an entry posted on the target.

Report notes (folded under "Report notes"):
- "Temporary Allocation: Active for …" with the dates, what is allocated, the number of source cost centers, the amount moved per measure, and the reconciliation difference. These figures are company-wide, before the scope.
- Configuration warnings, for example a cost center disabled after the rules were saved.

In the original view, the notes say the allocation is inactive. The check against ERPNext's P&L still compares the posted GL.

## Validation (server side, on save, when enabled)

- From and To are set, and From ≤ To.
- Actual, Budget or both are selected.
- At least one rule.
- Source and target belong to the mapping company, are leaf cost centers, and are not disabled.
- No self-allocation.
- Each percentage is more than 0 and at most 100.
- The percentages of each source total 100%, at the field precision.
- No duplicate source–target pair.
- No target is also a source. This covers both cascading and circular rules.
- No submitted standard **Cost Center Allocation** that starts on or before To and has a source as its main cost center or as one of its targets (double allocation).

A disabled allocation is kept as history and is not validated.

The form offers only leaf, enabled cost centers of the mapping company. Group budgets keep their current behaviour (Unallocated Plan on the group), because rules accept leaves only.

## Safety at report time

- **Standard allocation overlap** (for example a Cost Center Allocation submitted after the rules were saved): the allocated view is refused with the conflicting document named. The original view still works.
- **Permissions**: the GL is read with the existing match conditions, and the scope is intersected with the user's permitted cost centers. A user who may not read every source cost center of the company (on both GL Entry and Budget) cannot use the allocated view, because a share cannot be computed from a partial source. The original view still works. A user who may read the sources and some targets sees only those targets' shares.
- Companies without an enabled allocation are shown as posted, with a note. Allocations never cross companies.
- The allocation settings are part of the mapping's configuration hash, but only when enabled. Mappings without an allocation keep their existing hash.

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

Timing was not measured; check it on a copy of the university data before go-live.

## Limitations

- Leaf cost centers only; no allocation of group cost centers or of entries without a cost center.
- One level only; no cascading.
- Percentages are fixed for the whole date range. To change them, end one configuration and enter the new percentages. There is one range per mapping, so a mid-period change needs a second rule set, which this version does not support.
- Shares are computed for the report and are not stored.
- The view needs read access to every source cost center.
- Advanced P&L only. The ERPNext P&L, Budget Variance, Advanced Balance Sheet and Cash Flow show posted cost centers.
