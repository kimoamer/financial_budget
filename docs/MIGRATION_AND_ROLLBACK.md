# Migration and Rollback: Advanced Financial Statements

This complements `installation.md` and `rollback.md`, which cover the original budget wrappers. Nothing here has been run on a production or shared site. It was rehearsed only on the disposable `afs-test.local` and `afs-fbonly.local`.

## 1. What a migrate adds

| App | Schema / records | Data written by migrate |
|---|---|---|
| financial_budget | New DocTypes *Financial Statement Mapping* and *Financial Statement Mapping Rule* (child). New Script Reports *Advanced Profit and Loss*, *Advanced Balance Sheet*, *Financial Statement Policy Impact*. Workspace card "Advanced Statements". `translations/ar.csv`. Final acceptance phase: new Advanced P&L filters (Reporting Scope, Columns By, Cost Center Level, Periodicity, Show Ratios) and one whitelisted read method `scope.get_scope_tree`; no DocType or field change | None. No patch; no Budget, BBS, Account or GL change |
| erpnext_cash_management | One new optional field `cash_flow_statement_section` (Select) on *Liquidity Category*. A new View filter on the existing *Cash Flow Statement*. Two links in the "Budgeting" card. Final acceptance phase: a "Show Last Year" check on the Financial view (no schema change). 63 Arabic strings | None. The new field is empty, so Treasury categories stay "in review" until the accountant fills it |

Configurable Reporting Columns (REPORTING_VIEW.md §6): a new child DocType *Financial Statement Column* and 7 fields on the mapping, no patch and no data change; existing mapping hashes are unchanged.

Behaviour after migrate, before anyone configures anything:
- **Every existing report gives the same numbers as before.**
  - A company with no mapping, or with a mapping left on Legacy/Legacy, keeps the old sign and overlap behaviour. The 48 original tests pass unchanged.
  - The Cash Flow Statement opens in **Budget Control**, the previous behaviour.
- The Advanced P&L with no Reporting Scope works exactly as before: one company, the optional Cost Center filter, Combined columns. The scope is chosen per run; nothing about it is stored.
- The two apps stay independent. FB works without Cash Management: the cash link is hidden and the BS cash check says the app is absent. Cash Management works without FB.

## 2. Release steps (by the site owner, not done here)

1. **Backup** the target site (database and files), and record the current SHAs of both apps.
2. **Merge the branches** through the normal review process:
   - FB `feature/advanced-statements`;
   - cash `feature/cash-flow-financial-mode`.
3. **On a staging copy of production:**
   - `bench --site <staging> migrate`, then `bench --site <staging> clear-cache`;
   - run both app suites;
   - run the data gates (FINAL_ACCEPTANCE §3).
4. **On production**, only after the data gates pass: `bench --site <site> migrate`, then a smoke run of each report for one company and month.
5. **Per company**, when the accountant is ready:
   - create the mapping on Legacy/Legacy;
   - check Unclassified = 0 and "Matched";
   - run Policy Impact and review the flagged plans through the normal workflow;
   - then switch the sign and overlap modes with a review note.

Verified on ERPNext 15.124.1 (Frappe 15.124.0) on a separate bench: install, migrate, both suites, UAT, permissions and the group UAT all pass (TEST_RESULTS §10.4). The test environment needed Frappe assets built (`bench build`) for the print-view tests; a production bench has them.

For any later ERPNext version, recheck:
- the native P&L and BS helpers;
- the "Provisional Profit / Loss" row;
- the GL drill-down filter keys (`categorize_by`).

## 3. Rollback

Rollback options are ordered from lightest to heaviest. None of them changes approved documents, GL, Budget or Account records, because the release never changed them.

| Level | Action | Effect |
|---|---|---|
| 1. Policy only | On the company's *Financial Statement Mapping*, set Sign Policy and Overlap Policy back to **Legacy** (keep a review note). The change log keeps who and when | The existing budget P&L, BBS planned profit and FB planned cash flow return to the old behaviour for that company at once |
| 2. Hide the reports | Remove the report roles or disable the three reports (*Report* → Disabled). In Cash Management, users simply keep the default Budget Control view | Original reports are untouched. Hiding is **not** enough for a resolver defect: use level 1 or 3 |
| 3a. Flexible scope only | Revert the FB commit "feat(advanced p&l): flexible organizational reporting scope" | Nothing stored depends on it; the report returns to one company and the Cost Center filter |
| 3. Code | Check out the previous SHAs (FB `2765346`, cash `b2ffd99`), then `bench build`, `bench --site <site> migrate` and `clear-cache`. Rerun the old suites (FB 48, cash 117 baseline) | The DocTypes and the new field stay in the database (Frappe does not drop them). They are unused and harmless. Delete them only if wanted, after a backup |
| 4. Full removal | Level 3, then delete the mapping DocTypes, the three reports and the `cash_flow_statement_section` field from a console, after a backup | Mapping records are lost; there is no other data to lose |

Effects that persist after a rollback:
- **Amendments outlive a rollback.** If the accountant amended or re-approved a submitted Budgeted Balance Sheet after reviewing Policy Impact, that was a normal accounting action and stays. A rollback does not undo it (PLAN §15.7).
- **No historical rebuild is ever part of the release.** Any cash Historical Rebuild is a separate, authorised operation.

## 4. Verification after migrate or rollback

```bash
bench --site <site> run-tests --app financial_budget
```

```bash
bench --site <site> run-tests --app erpnext_cash_management
```

Expected results:
- FB: 78 OK (65 OK at the earlier code acceptance; 48 OK after a level 3 rollback).
- Cash: 1045 tests, no failures beyond the 8 pre-existing bank-statement and cheque failures (TEST_RESULTS §8.2 explains them).

Open each report for one company and month, and compare:
- Advanced P&L "Actual vs ERPNext P&L" must read Matched;
- the Advanced BS difference must be 0;
- the Cash view coverage status.
