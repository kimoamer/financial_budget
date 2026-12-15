# Advanced P&L: Configurable Reporting Columns and Default Scope

Branch `feature/configurable-reporting-columns`, from `version-15` at e479005. Test sites only (afs-test.local, afs-fbonly.local). Nothing was pushed, merged or migrated outside them.

## 1. Analysis (before this change)

- The Advanced P&L engine (`income_statement.build`) runs in this order:
  - read GL and budgets;
  - apply Temporary Allocation (`temporary_allocation`), when "After Temporary Allocation" is chosen;
  - keep the rows in the Reporting Scope (`scope.resolve`: companies, cost center subtrees, unassigned; restricted users are limited to their User Permissions);
  - map accounts to template lines;
  - group into columns (`_grouper`: Combined, Period, Company, Cost Center, Business Unit);
  - compute totals and ratios from the grouped totals.
- Columns were always cost center or company names. A user had to rebuild the faculty scope by hand on every run, and a faculty spread over several branches (Research) could not be one column.
- **Design:** add one more grouping mode, "Configured Columns", and one stored, per-company preference. No new engine, report or designer.
  - The columns are a key function on the existing grouping step, so each GL row still lands in exactly one column and the Total is the same Books total as before.
  - The Default View only chooses a scope. Every amount still comes from the existing scope, allocation and permission code.

## 2. Schema

New child DocType **Financial Statement Column** (`istable`), table `reporting_columns` on *Financial Statement Mapping*:

| Field | Type | Rule |
|---|---|---|
| column_code | Data, required | `^[A-Z][A-Z0-9_]{0,59}$`. A stable key. Rows with the same code form one column (several disjoint branches, e.g. Research + Farm Research) |
| column_label | Data, required | Shown in the report; the cost center keeps its own name |
| arabic_label | Data | Shown when the user's language is Arabic |
| cost_center | Link Cost Center, required | Must exist, belong to the mapping's company and be enabled |
| include_descendants | Check, default 1 | Unchecked on a group: only entries posted on the group itself. They are never spread to its children |
| include_by_default | Check, default 1 | In the Default View scope. Unchecked: the column is used only when its cost centers are selected |
| remarks | Small Text | Free text |

New fields on *Financial Statement Mapping* (section "Default Reporting View"):
- `enable_default_reporting_view` (Check, 0);
- `default_allocation_view` (Original Cost Centers / After Temporary Allocation);
- `include_unassigned` (Check);
- `reporting_columns`.

Validation runs on save only when the view is enabled, and again on every run against the current cost center tree. It refuses:
- a bad code;
- rows of one code with different labels or default flag;
- missing, disabled or other-company cost centers;
- two codes covering the same cost center (overlap, including a group and one of its descendants);
- no columns;
- an empty Default View.

## 3. Behaviour

| View | Scope | Columns |
|---|---|---|
| **Default View** (opened automatically when the company has one) | The `include_by_default` columns, plus unassigned if set. For a restricted user: only the permitted part, with a note; nothing permitted → PermissionError. Never widened to the whole company | Configured, in row order. Every configured column is shown, even with no amounts |
| **Custom Scope** (Reporting Scope dialog, preselected from the default) | The user's selection. Not saved | Configured columns for the selected members. A column only partly selected is labelled "(partial)" with a note. Selected cost centers outside every column get their own cost center column |
| **Full Scope** | The whole company (still limited by permissions) | Configured columns first, then one column per other cost center |
| **Reset to Default** | Back to the Default View and its allocation view | |

- **The Total is automatic.**
  - Its header says "Total (Selected Scope)" or "Total (Full Company)".
  - The first row of the result discloses the view, columns, scope, allocation and total. It also appears in the Excel export.
- **"Configured Columns" is one company at a time.** Companies are never merged by code or label. Use Columns By Company or Cost Center for several companies.
- **All existing Columns By options and filters are unchanged.** With no Reporting View, the report is byte-for-byte the same (see §7).

### Amounts in thousands and decimals (all views)

- **"Amounts in Thousands"** (filter, off by default) divides every amount column by 1,000 after all totals and ratios are computed. Percentages are unchanged.
  - The Line header becomes "Line (in thousands)".
  - The disclosure row and the report notes say so.
  - The Excel export carries the same values and labels.
- **The screen drops trailing decimal zeros**, per value, in the user's number format:
  - 500,000.00 → 500,000; 970,336.60 → 970,336.6; 250,560.99 stays;
  - 25.000% → 25%; 42.609% stays.
  - Heading and disclosure rows show blank amounts instead of 0.00.

  This is display only: stored values and exports are not rounded.
- **Browser check (UAT company, Default View).**
  - In thousands: Tuition 500 / plan 1,000 / last year 400, Net 590.
  - After allocation: Pharmacy net 250.56 next to 220.
  - Unticked: 250,561 and 970,336.6.
  - No console errors.

## 4. Integrity

- **Order:** GL → temporary allocation → scope → mapping → configured columns → totals.
- **No double counting.**
  - A cost center can be in one column only, so every amount lands in one column.
  - The sum of the columns equals the total. The tests check this for every line and measure.
- **Ratios** are computed from each column's own totals, never averaged.
- **Allocation is unchanged.**
  - Research keeps only what is left after its allocated share moves to the faculties.
  - The net of the same scope is identical in both allocation views.
- **A parent's own postings stay on the parent:**
  - they appear in the column of the branch that holds the parent;
  - they are never spread to children;
  - drill-down rows carry the real cost center ID, never a column label.

## 5. Permissions, caching

- **Permissions.** The Default View is a preference, not a grant.
  - `get_default_view` needs Company read permission.
  - It returns only the permitted members, and hides "unassigned" from restricted users.
  - Allocated shares still need access to the whole source, as before.
- **Config hash.** The hash covers the view only when it is enabled, so a mapping without it keeps its hash (all 6 existing mappings unchanged after migrate).
- **Prepared reports** use the existing, company-scoped expiry:
  - every mapping save that changes the hash marks that company's prepared reports as expired;
  - creating or deleting a mapping does the same;
  - any Cost Center insert, update, rename or trash does the same for companies with the view enabled;
  - the Prepared Report validate guard stops a result read before a configuration change from being published.

## 6. Migration and rollback

- **Migrate:** `bench --site <site> migrate` creates the child table and the 7 mapping fields. There is no patch and no data change.
  - Run twice on afs-test.local: mapping hashes and rows identical.
  - Also migrated on afs-fbonly.local.
- **Rollback:**
  - Level 1: untick *Enable Default Reporting View*. The report is back to before, and the hash returns to its old value.
  - Level 2: revert the commit, then `migrate` and `clear-cache`. The empty table and fields stay (Frappe does not drop them) and are harmless.

## 7. Verification (2026-12-15, Frappe 15.121 / ERPNext 15.121)

| Check | Result |
|---|---|
| `test_reporting_view` (new) | **23/23.** Amounts in thousands (every amount ÷ 1,000, ratios unchanged, header/disclosure/notes); Hash unchanged when disabled; hash covers every setting; default columns, order and zero columns; rename, reorder, Arabic; disjoint branches and group without descendants; invalid configurations (overlap ×2, conflicting labels, bad code, empty default, no columns, disabled, other company, missing); hierarchy change refused and prepared reports expired (that company only); default allocation view, Research counted once; Custom Scope extra / excluded / partial; Full Scope and full-company total; identical scope = identical amounts and ratios; existing modes, multi-company refusal; company without a view; parent postings and drill-down; restricted user (permitted columns only, never the full company, Custom outside permissions refused); hidden descendants stay hidden; restricted user with no default member; allocated source permission; prepared reports and a running report; mapping create/delete; XLSX labels, order, disclosure; templates and other mappings untouched |
| Full financial_budget suite | **172/172** on afs-test.local after the thousands change (171/171 before it, also on afs-fbonly.local) |
| Cash Management `test_cash_flow_financial_view` | 18/18 |
| UAT scripts (afs-test.local) | uat_verify 138/138, permissions 30/30, restricted group 30/30 |
| Before/after, existing behaviour | 6 mapped companies × 2 fiscal years × 7 views (YTD, month, account rows, cost center, business unit, quarterly, monthly), run with the e479005 code and with this branch: **84 cases, 1,675 rows: all identical** |
| Prepared Report on a real RQ worker | Default View of the UAT company: Completed, same columns and disclosure row as a direct run. A configuration change then marked it expired in the same transaction (change rolled back afterwards) |
| Data Import | The UAT columns imported with Data Import, "Update Existing Records": 7 rows replace the table (not appended) |

### Browser UAT (Chrome, `bench --site afs-test.local serve --port 8011`, Administrator)

The test company is "AFS University" (AFU).

**Data:**
- Faculties: Pharmacy, Engineering, Business & Economics, Physical Therapy, Organic Agriculture.
- Research (group): Research Center, Lab. Top level: Farm Research, IT, Library, Admin.
- IT is allocated to the five faculties: 49.439 / 8.627 / 5.791 / 23.685 / 12.458 %, from July to December 2026.

**Hand figures** (fiscal year AMC 2026-2027, YTD December):
- Faculty tuition 500,000 / 300,000 / 150,000 / 120,000 / 80,000;
- faculty salaries 200,000 / 150,000 / 60,000 / 50,000 / 40,000;
- Research 30,000 + 20,000 + Farm Research 10,000;
- IT 100,000; Library 15,000; Admin 25,000.

**Steps:**

1. **Mapping form.**
   - Expanded "Default Reporting View" and ticked Enable.
   - Added the PHARMACY row by typing in the grid, and the other six rows (RESEARCH twice: Research and Farm Research) through the form model.
   - Saved.
2. **An overlapping row** (LAB → Lab, inside Research) was refused on save: "Lab - AFU overlaps column RESEARCH: a cost center can belong to one column only, or its amounts would be shown twice."
3. **Opened the report.** It switched itself to Default View / Configured Columns.
   - Columns: Pharmacy, Engineering, Business, Physiotherapy, Agriculture, Research, then "Total (Selected Scope)".
   - Net 590,000 = hand figure (1,150,000 − 500,000 − 60,000).
4. **Allocation view → After Temporary Allocation.**
   - Pharmacy 250,561 (500,000 − 200,000 − 49,439), Engineering 141,373, Business 84,209, Physiotherapy 46,315, Agriculture 27,542, Research −60,000.
   - Sum 490,000 = total.
5. **Reporting Scope dialog.**
   - Opened preselected with the 7 default cost centers (and the Research subtree).
   - Unticked Engineering, ticked Admin, Apply.
   - View became Custom Scope. Engineering is gone, and "Admin - AFU" appears as its own column (−25,000).
   - Total 323,627 = 490,000 − 141,373 − 25,000 = sum of columns.
6. **Reset to Default.** Back to Default View, the configured allocation view (Original), the six columns, and net 590,000.
7. **Full Scope.**
   - The six columns, then IT − 100,000, Library − 15,000, Admin − 25,000.
   - "Total (Full Company)" 450,000 = sum of columns = hand figure.
8. **Excel export** (server-side `_export_query`, same filters as step 3).
   - Headers in configured order plus "Total (Selected Scope): Actual".
   - The first row is the disclosure.
   - Net columns 300,000 / 150,000 / 90,000 / 70,000 / 40,000 / −60,000 sum to 590,000.

Not done in the browser: a restricted user's session (covered by the tests and the permission UAT scripts), and an Arabic-language session (covered by a test).

## 8. University example

The university's ERPNext data is not on this machine: no database copy and no cost center export (STATEMENT_TEMPLATES §10). **No cost center ID could be verified.**

`docs/university_import/reporting_columns_draft.csv` is a Data Import file ("Update Existing Records" on Financial Statement Mapping).

**Its contents:**
- The five faculty columns PHARMACY, ENGINEERING, BUSINESS, PHYSIOTHERAPY and AGRICULTURE.
- Each points to the target name resolved from the allocation workbook: 1011 Pharmacy, 1010 Engineering, 1012 Business & Economics, 1013 Physical Therapy, 1014 Organic Agriculture.
- Each row's remark says it is unverified.

**What is still open:**
- Three names are ambiguous in the workbook:
  - 10111 Pharmacy store;
  - 1310 physical therapy clinic;
  - 6100 OA / 9100 COAE.

  If any of them sits under a faculty, *Include Descendants* puts it in that faculty's column.
- **RESEARCH is left out.** Its cost centers are not known, and none is invented. Add its rows (one per disjoint branch, same code and label) once the accountant names them.

**Before importing on a copy of the university site:**
1. Check each ID in the Cost Center list.
2. Import.
3. The save validates overlap, company and disabled cost centers. Then open the report and compare each column with a Cost Center filtered run.

## 9. Limitations

- **Phase 1 is single-company** for Configured Columns.
- **The scope dialog cannot express "a group without its descendants".** Ticking a group selects its subtree. A column configured without descendants is still honoured in the Default View.
- **A report already running when a cost center is moved is not marked outdated by the guard** (the guard compares mapping hashes). Results stored afterwards are expired by the Cost Center hooks, and the next run validates against the current tree.
- **The disclosure row is the first data row.** Sorting or filtering the grid in the browser can move it; the export keeps it first.
