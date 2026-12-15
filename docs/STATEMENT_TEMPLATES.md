# Financial Statement Templates (Phase 1: dynamic P&L)

The structure of the Advanced Profit and Loss is configuration: a **Financial Statement Template** holds the lines, their order, formulas and ratios. A **Financial Statement Mapping** classifies a company's accounts and cost centers into the template's lines. The existing engine reads and calculates.

```text
Financial Statement Template   lines, order, formulas, ratios, display signs (presentation)
        |
Financial Statement Mapping    account (+ cost center) -> line code, plan sign policy, allocation
        |
Engine (income_statement)      authorized GL and Budget -> temporary allocation -> mapping
        |                      -> template lines -> totals in dependency order -> ratios
Advanced Profit and Loss
```

A new structure (university, hospital, trading, services, holding) is a new template: no Python or JavaScript change. One engine serves every template.

## 1. Dependency analysis (before this change, `version-15` at 1501c3d)

| Place | Fixed dependency | Now |
|---|---|---|
| `advanced_statements/templates.py` | `PL_ROWS` (20 lines with labels, kinds, display signs, roots), `PL_TOTALS` (6 formulas), `PL_RATIOS` (9 ratios), `PL_MARGINS`, `UNCLASSIFIED`, `TEMPLATES = {"Manufacturing v1"}` | Kept unchanged as the source of the built-in Manufacturing v1 and of the seed. The P&L no longer reads them directly. |
| `advanced_statements/income_statement.py` | `Book` built from `PL_ROWS`; `_totals` from `PL_TOTALS`; `_rows` from `PL_ROWS`/`PL_RATIOS`/`PL_MARGINS`; `templates.UNCLASSIFIED` for parent budgets; `_check_templates` compared the mapping's `template` Select | Everything comes from the company's template definition. Combined reports compare template identity (name + definition hash). |
| `advanced_statements/mapping.py` | `templates.line_codes()`, `templates.label()`, `templates.statement_of()`, `templates.UNCLASSIFIED` in `resolve` | The rule codes are validated against the mapping's P&L template plus the Balance Sheet lines. Unmapped accounts go to the template's Unclassified lines. |
| Financial Statement Mapping Rule | `report_line` Select with the 12 v1 P&L codes and 16 Balance Sheet codes | Autocomplete filled from the selected template. Validation is server-side (a Select would have refused any new code). |
| Financial Statement Mapping | `template` Select with one option, "Manufacturing v1" | Kept (labelled Balance Sheet Template). New optional **P&L Template** link. |
| `report/advanced_profit_and_loss` (py, js) | Description "manufacturing template"; bold when `row_kind == "total"` | Bold from the line's Highlight. The message names the template, version and hash. |
| `advanced_statements/balance_sheet.py` | `BS_ROWS`, `BS_TOTALS`, `BS_CREDIT_SIDE`, Balance Sheet codes | Unchanged (Phase 2). |
| Financial Statement Policy Impact, `sign_policy.py`, `scope.py`, `readers.py`, `temporary_allocation.py`, `budget_reader`, `budget_periods` | No line codes, formulas or labels | Unchanged. |
| erpnext_cash_management | Does not import the advanced statements (only comments mention financial_budget) | Unchanged. Its financial view tests were run. |
| Tests | `test_flexible_scope.test_incompatible_templates_are_refused` mocked the `template` Select | Rewritten on real template versions. Every other test runs unchanged. |
| Patches | none for statements | `patches/v15/seed_statement_templates.py` |

## 2. Schema

**Financial Statement Template** (named by Template Name; each version is its own document)

| Field | Type | Notes |
|---|---|---|
| Template Name | Data, unique | e.g. "University v1" |
| Statement Type | Profit and Loss / Balance Sheet | Only Profit and Loss can be activated in Phase 1 |
| Version | Data | |
| Status | Draft / Active / Archived | Lines change only in Draft. Active and Archived versions are fixed, and cannot return to Draft. |
| Based On | Link (self), read only | Set by Duplicate as New Version |
| Configuration Hash | Data, read only | sha256 of the statement type and every line field |
| Description | Small Text | |
| Statement Lines | Table: Financial Statement Template Line | Row order is the report order |

**Financial Statement Template Line** (child)

| Field | Shown for | Meaning |
|---|---|---|
| Line Code | all | Stable identifier (capitals, digits, `_`). Rules and formulas use it; a label change never affects it. |
| Line Label, Arabic Label | all | The Arabic label is shown when the user's language is Arabic |
| Line Type | all | Mapped / Heading / Total / Ratio / System |
| System Role | Total, System | Net Result (a Total), Unclassified Income / Unclassified Expense (System lines) |
| Parent Line | all | A Heading above it; presentation only, a heading never sums |
| Allowed Account Roots | Mapped | Income, Expense |
| Display Sign | Mapped, Total, System | Natural / Reversed; presentation only |
| Formula | Total | Line codes joined by `+` |
| Numerator Line | Ratio | |
| Denominator Line, Ratio Label | not Heading | On a Ratio line: the denominator. On another line: the base of its % column. |
| Indent, Hide If Zero, Highlight | all | Presentation |

**Financial Statement Mapping**: new optional field **P&L Template**, a link restricted to Active Profit and Loss templates. Empty means the built-in Manufacturing v1. The existing `template` field stays for the Balance Sheet. **Financial Statement Mapping Rule**: `report_line` is now Autocomplete, with the same stored values (line codes).

No other DocType changed. The temporary allocation child table is unchanged.

## 3. Calculation and accounting integrity

- Amounts stay profit contributions: actual = credit − debit; plan = the deterministic signed budget, contra accounts included (`sign_policy`). A Total adds the contributions of the codes it names, so a cost (already negative) is never subtracted twice. Display Sign changes only the shown value.
- Formulas are line codes joined by `+`, parsed by a regular expression; there is no `eval` and no expression language. They are calculated in dependency order (a topological sort), not display order: a Net Surplus shown first is still computed last.
- Ratios divide this group's own totals (numerator / denominator of the period, cost center or company column), never an average of monthly percentages. A zero denominator gives no value.
- **Validation (activation is refused, each message names the row and line code):**
  - duplicate or malformed codes, and codes reserved for the Balance Sheet;
  - unknown, self, Heading or Ratio references in a formula;
  - a formula naming a line twice;
  - circular formulas, with the cycle printed;
  - a line counted twice in any total (through two subtotals);
  - roots other than Income/Expense on a Mapped line, and roots on any other line type;
  - a Ratio without a numerator and a denominator, or with the same line for both;
  - a Parent Line that is not a Heading;
  - not exactly one Net Result, one Unclassified Income and one Unclassified Expense line;
  - **a Net Result that does not include every Mapped and System line exactly once.**

  A Draft can be saved with problems, which are listed as warnings; Validate Template and Preview Statement list them too.
- **Protected controls:**
  - The template names its Net Result and its two Unclassified lines. Unmapped and conflicting accounts are shown on those lines, never dropped.
  - Subtotals that exclude the Unclassified lines are marked "Not verified: unclassified amounts" while any exists; this is the old Manufacturing margin rule, now derived from the formulas.
  - At report time, every column group checks that the Net Result equals the sum of every amount read (income − expenses) for Actual, Plan and Last Year. On a difference the statement is refused ("Net result not reconciled"). Activation validation makes this impossible; the check stays as a guard.
  - The existing GL reconciliation against ERPNext's P&L is unchanged.

## 4. Mapping

- **P&L Template** selects the structure. Rules keep their account and cost center precedence, account-group mapping, Plan Sign Policy and conflict detection (unchanged code).
- A rule's line must be a Mapped line of the selected template, or a Balance Sheet line, and must accept the account's root. On save, every rule that does not fit is listed (row, account, line, reason) and nothing is saved. Rules are never deleted or remapped automatically.
- Changing the P&L Template on the form shows a compatibility preview first: compatible P&L rules, Balance Sheet rules (not affected), rules whose line is missing, and rules whose root is not allowed (`template_compatibility`).
- The Report Line selector lists the template's Mapped lines and the Balance Sheet lines, filtered by the row's account root.

## 5. Versions, hashes and prepared reports

- A published version (Active or Archived) is fixed. **Duplicate as New Version** creates a Draft with Based On set; activating it changes no mapping. A mapping moves to it only when someone selects it.
- The mapping's configuration hash includes the P&L template's name, version and definition hash, when one is selected. With no P&L Template the payload is unchanged, so a mapping without a template keeps its hash.
- Frappe offers a Completed Prepared Report again whenever its filters match. Saving a mapping whose configuration hash changes therefore marks the Completed prepared reports of Advanced P&L, Advanced Balance Sheet and Policy Impact as Error, "Outdated: …"; they are kept, not deleted. The migration does the same when it selects Manufacturing v1 on a mapping. A template cannot change once published, so a template save never needs this.

## 6. Multi-company

Companies of a combined report must use the same template version (name and definition hash). Otherwise the report is refused with the template and version of each company, and the user runs each company alone. Lines are never merged by label or by code across templates. A company without a mapping adopts the template of the others; all its amounts are unclassified. The seeded Manufacturing v1 and the built-in one are the same definition, so a migrated company and an unmigrated company still combine.

Later: a Group Reporting Template with explicit group mapping (line of a company template → group line). This is not implemented.

## 7. Temporary Cost Center Allocation

Unchanged (PRs #3–#5). The pipeline is authorized GL/Budget → allocation → mapping → template lines → totals and ratios. Shares are tagged by account, cost center and source, never by line. They therefore work with any template: tested with the University template (shares on MARKETING, DEPRECIATION and the Unclassified line; company totals equal in both views).

## 8. Migration and rollback

**Migration** (`bench migrate`; patch `financial_budget.patches.v15.seed_statement_templates`, post model sync). The patch is idempotent:
1. Creates the template **Manufacturing v1** (Active, version 1) from `templates.py`: the same 20 codes, labels, display signs, 6 formulas, 9 ratios and order. Its hash equals the built-in definition's hash.
2. Sets P&L Template = Manufacturing v1 on every mapping without one. The rules, allocation and policies are untouched, and the stored configuration hash is recomputed.
3. Marks Completed prepared reports of the statements as outdated, only if a mapping was changed.

If a template named Manufacturing v1 exists with another definition, the patch changes no mapping and prints why. New sites get the template from `after_install`.

**Rollback:**
- Revert the commit. The template tables and the `pl_template` column stay unused in the database until a later migrate removes them.
- The previous code ignores `pl_template`. Rule values are line codes in both versions, so existing mappings keep working. Rules saved against a custom template use codes the old Select does not list; the old code would show those accounts as Unclassified, and the old form refuses to save them until they are remapped.
- Prepared reports marked outdated stay as they are; run them again.

## 9. Designer

Everything uses standard Frappe forms. Buttons on the template:
- **Validate Template**;
- **Preview Statement**: indentation, types, formulas or accounts, ratio bases and the problems list;
- **Activate Template**;
- **Import Statement Lines**: CSV with a header naming Line fields, Draft only, all or nothing;
- **Duplicate as New Version**.

Field visibility follows the Line Type. An importable example is `financial_budget/statement_templates/university_v1.csv`.

## 10. University (Heliopolis University El Salam)

**Template** `statement_templates/university_v1.csv` (20 lines). The source workbook's classifications are kept as lines:

| Code | Line | Type | Formula / ratio |
|---|---|---|---|
| REVENUE | Revenue | Heading | |
| TUITION, STUDENT_SERVICES, RESEARCH, DONATIONS | Tuition Fees, Other Student Services, Research Fees, Revenues-Donation | Mapped (Income) | % of Total Revenue |
| TOTAL_REVENUE | Total Revenue | Total | TUITION + STUDENT_SERVICES + RESEARCH + DONATIONS |
| SCHOLARSHIP | Scholarship Discount | Mapped (Income, Expense), Reversed | % of Total Revenue |
| NET_REVENUE | Net Revenue | Total | TOTAL_REVENUE + SCHOLARSHIP |
| EXPENSES | Expenses | Heading | |
| SALARIES, OPERATIONS, MARKETING | Salaries & Overheads, Operation & Maintenance, Marketing | Mapped (Expense), Reversed | % of Net Revenue |
| OPERATING_SURPLUS | Operating Surplus | Total | NET_REVENUE + SALARIES + OPERATIONS + MARKETING; Operating Margin % |
| DEPRECIATION, BANK_CHARGES, INTEREST | Depreciation, Bank Charges, Interest | Mapped (Expense), Reversed | |
| UNCL_INCOME, UNCL_EXPENSE | Unclassified Income / Expense | System | |
| NET_SURPLUS | Net Surplus | Total, Net Result | OPERATING_SURPLUS + DEPRECIATION + BANK_CHARGES + INTEREST + UNCL_INCOME + UNCL_EXPENSE |
| NET_MARGIN | Net Surplus Margin | Ratio | NET_SURPLUS / NET_REVENUE |

**Dry-run import** (`advanced_statements/workbook_preview.py`, configured by `statement_templates/university_v1.json`). It reads the workbook's "Maping" sheet and writes CSV files; nothing is imported. Output in `docs/university_import/`:
- `mapping_rules_preview.csv`: one rule per account row with its line code, status and notes;
- `allocation_rules_preview.csv`: one rule per source and target, with the original percentage and the percentage at the field precision (3 decimals);
- `summary.json`.

Result on the workbook "Heliopolis University Budget 2026-2027 - Version 1", sheet Maping, run on afs-test.local:
- **Template:** 20 lines, no validation problem. Imported on afs-test.local as "University v1" (Active, hash 77f162c1087ea58c).
- **Mapping rules: 115 account rows.**
  - 109 are ready.
  - 5 are ready but flagged for review: the classification is kept as the sheet gives it and is not changed without approval.
    - 43400 Interest Of Time Deposit → Other Student Services;
    - 64111 Income Tax and 64112 Deferred Tax → Operation & Maintenance;
    - 63112 Exchange Gain/Loss → Bank Charges;
    - 63114 Gain/Loss on Asset Disposal → Operation & Maintenance.
  - 1 has no category: 4000 Income, a group heading.
- **Allocation: 118 source rows × 5 targets.** Each percentage is kept exactly as a fraction and stored with 3 decimals: 49.439, 8.627, 5.791, 23.685 and 12.458, which total 100.000.
  - **75 sources are ready.**
  - **14 are blocked: probably group cost centers**, because others are numbered under them and a source must be a leaf: 1000-2000 Faculties, 5000, 9000, 5100, 5600, 6100, 6600, 7100, 7700, 8100, 1000, 2000, 2100, 9100.
  - **28 are ambiguous: one number is used by two names** (13 numbers):
    - 9999, 1999 and 2098 ("General" vs "General Administration / Faculties / admin faculties");
    - 2111 (Transportation vs Hotel - Farm);
    - 5104, 5105, 5106 and 5607;
    - 6107 (MA4SURE-PRIMA vs ICARDA);
    - 6606, 7101, 7701, 8101 and 9101.

    ERPNext allows one name per number, so one of each pair is an old name.
  - **1 duplicate row:** 5109 CBL appears twice with the same percentages.
- **Targets:** the sheet gives target names, not ERPNext names. They were resolved to 1011 Pharmacy, 1010 Engineering, 1012 Business & Economics, 1013 Physical Therapy and 1014 Organic Agriculture. Three need confirmation:
  - "Pharmacy" also matches 10111 Pharmacy store;
  - "Physical Therapy" also matches 1310 physical therapy clinic;
  - "Organic Agriculture" also matches 6100 OA - Organic Agriculture and 9100 COAE.
- **Not allocated (no percentages):** 9018 Communication, the five faculties, 1310, 10111, 10141 and 10143.
- **ERPNext link check:** not run. The university company is not on the test sites, so no name was assumed to be a valid Link. Run the same command on a copy of the university site, with `company`. It then reports, row by row:
  - missing accounts and cost centers;
  - other-company accounts and cost centers;
  - group accounts and cost centers;
  - disabled accounts and cost centers;
  - roots the line does not allow.

## 11. Verification

Run on 2026-12-15, Frappe 15.121.3 / ERPNext 15.121.6, test sites only.

| Check | Result |
|---|---|
| Manufacturing before/after, identical data | Advanced P&L of the 6 mapped companies on afs-test.local × 2 fiscal years × 7 views: YTD, month, account rows, by cost center, by business unit, quarterly, monthly. **84 cases, 1,675 rows: all identical** (every column, row and summary value). Run with the version-15 code (1501c3d), then after the migration. |
| Seeded template | "Manufacturing v1" hash 221785515937734c equals the built-in definition; all 6 mappings selected it; patch exit 0 on afs-test.local and afs-fbonly.local |
| `test_statement_templates` (new) | **24/24.** Seeded v1 = built-in, university and service templates from configuration, added line, reorder/rename, dependency order and ratios from totals (monthly, quarterly), invalid formulas (12 cases), circular formulas, double inclusion, missing amount blocks activation, rules that do not fit, unclassified accounts, incorrect final result refused, account/cost center precedence, budget and contra signs, temporary allocation, partial scope, restricted user, multi-company, fixed versions, hash and prepared reports, idempotent migration, XLSX export, import checks |
| Full financial_budget suite | **145/145** on afs-test.local and **145/145** on afs-fbonly.local (without Cash Management). These are the 121 existing tests, one of them rewritten on real template versions, plus the 24 new tests. |
| Cash Management `test_cash_flow_financial_view` | 18/18 |
| UAT (afs-test.local) | uat_verify 138/138, permissions 30/30, restricted group 30/30 |
| Prepared Report on a real RQ worker | The University v1 template on AFS Manufacturing Co (mapping switched for the run and restored, hash back to 206ed9f7ceecbc35). Prepared report Completed in 1.0 s, job id afs-test.local::521758cb…; its 38 rows equal a direct run; ERPNext check Matched. After the restore, Frappe no longer offers the old result. |
| JavaScript | `node --check` passes for the template form, mapping form and report. The forms were not clicked through in a browser. |

**Performance:**
- Data: AFS Scale Co on afs-test.local, 111,040 GL rows; 100,000 of them are synthetic, generated with a fixed seed, inserted in one transaction and rolled back (0 left).
- Method: best of 3 runs, caches cleared. The same data was timed with the version-15 code (changes stashed) and with this change.

| Advanced P&L, Manufacturing v1 | version-15 | Templates |
|---|---:|---:|
| YTD full year | 0.71 s | 0.73 s |
| YTD with account rows (445 rows) | 0.69 s | 0.70 s |
| Columns by cost center | 0.70 s | 0.74 s |
| Columns by month | 6.09 s | 4.48 s |

Net profit (Actual, Plan, Last Year) was identical in every case. The template adds one document read per company and report; the month view difference is cache variance, not an improvement.

## 12. Limitations

- Phase 1 covers the P&L. The Balance Sheet keeps the fixed v1 structure. Balance Sheet templates can be created as Drafts but not activated.
- Formulas are sums of line codes. A subtraction is expressed by the sign of the amount, which is how every v1 formula works; no constants and no other operators.
- A combined report needs one template version for all its companies. There is no group template or group mapping yet.
- Ratio rows show their values in the % columns ("Show Ratios").
- Rules accept a template's Mapped lines and the Balance Sheet lines; a P&L template cannot reuse a Balance Sheet code.
- The workbook names could not be checked against ERPNext here: the university company is not on the test sites. Run the dry run on a copy of the university site.

## 13. Phase 2 plan (Balance Sheet)

1. Add Balance Sheet line roles: Total Assets, Total Equity and Liabilities, Difference, Current Year Profit, Unclosed Prior Years Profit, and Unclassified Asset, Liability and Equity. Add a line side (asset/credit) to replace `BS_CREDIT_SIDE`, and allow formula terms with a sign for the difference line.
2. Seed "Manufacturing v1 Balance Sheet" from `BS_ROWS`, `BS_TOTALS` and `BS_CREDIT_SIDE`, with the same hash check as the P&L seed. Add an optional **Balance Sheet Template** link on the mapping.
3. Make `balance_sheet.py` build its lines from the definition. Keep its readers: closing balances (not period movements), current-year profit from the P&L, retained earnings, unclosed prior-year profit and natural signs.
4. Validation: every asset-root line reaches Total Assets once; every liability and equity line reaches Total Equity and Liabilities once. At report time, refuse the statement if Total Assets − Total Equity and Liabilities differs from the independent root-type balance check.
5. Tests: compare the Manufacturing Balance Sheet before and after on the same fixtures, and add a university Balance Sheet.
