# Configurable statements: Detail Only lines, Allocation Mapping Basis, Reference columns, Data Import

Every choice below is made in documents (Financial Statement Template and its lines, the company's
Financial Statement Mapping with its Rules, Allocation Rules and Reporting Columns). The code holds no
company, template, line, account or cost center name. A mapping or template that does not use these
settings keeps its behaviour, its figures and its configuration hash (checked on afs-test.local: 7 mappings,
3 templates, the built-in Manufacturing v1, and 114 report runs identical before and after).

## Field contract

| DocType | Field | Type, default | Label | Data Import header |
|---|---|---|---|---|
| Financial Statement Template Line | `detail_only` | Check, 0 | Detail Only | `Detail Only (Statement Lines)` |
| Financial Statement Mapping | `allocation_mapping_basis` | Select `Target` / `Source`, Target | Allocation Mapping Basis | `Allocation Mapping Basis` |
| Financial Statement Allocation Rule | `allocation_scope` | Select, `All P&L Accounts` | Allocation Scope | `Allocation Scope (Allocation Rules)` |
| Financial Statement Allocation Rule | `report_line` | Autocomplete, empty | Applicable Report Line | `Applicable Report Line (Allocation Rules)` |
| Financial Statement Column | `reference_only` | Check, 0 | Reference Only | `Reference Only (Reporting Columns)` |

An empty value is the default. Hashes: `detail_only` enters the template definition hash only when set;
`allocation_mapping_basis` enters the mapping hash only when `Source`; `reference_only` enters it only
when set; `allocation_scope` and `report_line` enter it only when the scope is not `All P&L Accounts`.
Changing any of them expires the company's prepared reports, like every other mapping change.

## Detail Only (template line)

- Only a Mapped line can be Detail Only (a Total, Ratio, System or Net Result line is refused).
- The line is not a row of the summary, nor of its print or export. Its amounts still count in every
  formula and ratio that names it, and its accounts still appear in the drill-down (Show Detail).
- The existing activation check still applies: every mapped line is counted once in the Net Result,
  so a Detail Only component reached through a subtotal can never be added a second time.
- Unclassified Income/Expense are System lines: they stay visible whenever they hold an amount.
- Display labels may repeat; rows keep their own line codes.

## Allocation Mapping Basis (mapping, temporary allocation)

- **Target** (default): an allocated share is classified by the rules of the receiving cost center (the
  behaviour so far).
- **Source**: the share is classified by the rules of the shared (source) cost center. The share still
  belongs to its target: it is shown in the target's column, counted in the target's scope and totals,
  and its drill-down keeps the source, percentage and source amount.
- Applies the same way to Actual, Last Year and Plan shares when their allocation options are on.
  Direct postings, plan that is not allocated, and amounts outside the allocation window keep their own
  cost center's rules under both bases. Totals per target, company totals and reconciliation are the
  same under both bases; only the line of a share can differ.

## Reference Only columns (Default Reporting View)

- A column with `Reference Only` set and `Include by Default` cleared. Any number, in any position.
- In the **Default View** its cost centers are read on their own, as posted (before any allocation), and
  shown as `<label> (reference, not in Total)`. This copy is never part of the Total, its ratios, plan
  flags, checks or reconciliation.
- Its cost centers can be **sources** of the temporary allocation. What is not allocated is then shown in
  `<label> (retained, not allocated)`, inside the Total: see TEMPORARY_ALLOCATION.md. For the others,
  changing a reference amount changes nothing else in the report.
- Its ratios come from its own numerator and denominator.
- The drill-down lists its accounts marked `Reference column: not in the Total` with no Total amounts.
- Validation: the flag must agree on every row of a column code; its cost centers cannot overlap another
  column (checked again at run time, after cost center tree changes); it cannot be a target of
  the temporary allocation.
- Permissions: only the reference cost centers the user may read are shown; a user who may read none
  of them sees no reference column (never the whole company).
- **Full Scope** and **Custom Scope**: every configured column is inside the Total there; one with allocation
  sources is split into its reference copy and its retained column.
  So the Default View Total is the default columns (and the sources shown as reference), while Full Scope
  is the whole company total.

## Native Data Import

`Allow Import` is on for Financial Statement Template and Financial Statement Mapping; only System
Manager has the Import permission. Every import is validated by the same server code as a form save.

- **New template version**: Data Import → Financial Statement Template → *Insert New Records*. Lines go
  in the `... (Statement Lines)` columns; a new template is a Draft until activated. A published
  template is never changed by an import (a retry with the same name fails and changes nothing).
- **Mapping update**: *Update Existing Records*, column `ID` = the company. A table with values in the
  file replaces that table of the mapping; a table without values is kept. Blank cells of a shorter
  table create no rows. An update never creates a mapping.
- **Mixed Rules protection**: when the file's Rules hold only Profit and Loss accounts (by account root
  type), the saved Balance Sheet rules are kept with their IDs and values, and the reverse. A file with
  both kinds replaces all rules. A row ID of another company's mapping, or of a rule of the other kind,
  is refused. A failed row is rolled back by the importer; a retry of the same file keeps one copy.
- **Allocation Rules from an older file**: a row with the ID of a saved rule and no Allocation Scope keeps
  its saved scope and line; it is never widened to all accounts.
- **Preview** (read only, nothing is saved):
  `financial_budget.financial_budget.advanced_statements.import_guard.preview(data_import)` returns
  per document: rows added and removed per table, rules kept by the protection, validation errors
  (missing links, conflicts, totals), and for a mapping with a Default View the cost centers with
  entries in the last year that no column holds. It needs read on the Data Import and Import on the
  DocType.

## Tests

`financial_budget/tests/test_configurable_statements.py` generates two fictional companies with
unrelated cost center trees and fiscal years (July and calendar), one shared template, company-local
rules, and covers each section above, including restricted users, export, query counts and the
native importer (`Importer.import_data`, with its per-record commit kept inside the test transaction).
