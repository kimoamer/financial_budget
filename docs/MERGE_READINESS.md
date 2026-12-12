# Merge Readiness: financial_budget PR #1 and erpnext_cash_management PR #46

Date: 2026-12-12. Disposable test sites only: `afs-test.local` (both apps) and `afs-fbonly.local` (FB without Cash Management). No production server, no other site, no core change. Nothing was merged or deployed.

## 1. Heads to review

| App | PR | Base | Head before this round | Head after this round |
|---|---|---|---|---|
| financial_budget | #1 | `version-15` (`2765346`) | `2098e05` | `42db4af` and `abaad03` (round 1, pushed); **`e0cc27d`** and the documentation commit on top (round 2, to push) |
| erpnext_cash_management | #46 | `master` (`b2ffd99` at the last fetch) | `e4d0966` | `ca8aad0` (round 1, pushed); **`d470da7`** (round 2, to push) |

This machine has no GitHub credentials, so round 2 is not pushed yet (§7).

The PR #1 description lists the "Hold merge until resolved" findings. The PR #46 description could not be read here, because the repository is private and there is no token on this machine. The Cash Budget point of the request was reviewed in the code (§2, S7).

## 2. Findings, proof and fixes

Every finding below was reproduced by a test that **fails on the previous code** and passes on the fix. Each new test was run against the stashed old code: all 9 failed.

| # | Area | Finding (how it showed) | Fix | Regression test | Commit |
|---|---|---|---|---|---|
| S1 | Permissions | `restricted_cost_centers` merged GL Entry and Budget cost center permissions into one set. A center allowed for Budget only could be selected, and its Budget was read for a user who may not read it | Each source keeps its own set; the scope is their intersection (fail closed) | `test_permissions_of_each_source_apply_together` | FB `42db4af` |
| S2 | Permissions | `scope.resolve` expanded an explicitly selected group to its whole subtree. With `hide_descendants`, the budgets of hidden children were shown (BU A Sales plan visible to a user allowed BU A only) | Selected subtrees are intersected with the permitted centers | `test_hidden_descendants_stay_hidden` | FB `42db4af` |
| S3 | Permissions | An empty permitted scope (user allowed cost centers of another company only) produced an empty cost center list. The ERPNext P&L check then ran on the **whole company** and disclosed its net in the summary | Refused with PermissionError. An explicit empty selection is rejected too | `test_empty_permitted_scope_is_refused` | FB `42db4af` |
| S4 | Permissions | `_native_check` passed an empty or partial cost center list to ERPNext's P&L, which treats `[]` as no filter and adds every child of a listed group | The check runs only when the scope is exactly a set of whole subtrees. Otherwise it is not run ("Not checked"), never widened | `test_hidden_descendants_stay_hidden` (check not run) | FB `42db4af` |
| S5 | Permissions | The P&L plan read Budget with a raw query, with no read permission check on Budget. The BS plan read Budgeted Balance Sheet the same way. Policy Impact read GL Entry and submitted BBS but checked only Budget | P&L plan needs Budget read; BS plan needs BBS read. Both hide the plan with a note. Policy Impact requires Budget, GL Entry and BBS read | `test_no_plan_without_read_permission_on_budget`; BBS part of `test_advanced_bs_balances_and_profit_check` | FB `42db4af` |
| S6 | Permissions (effect) | Standard ERPNext gives **Budget read to Accounts Manager only**. Accounts User and Auditor, who may open the reports, now see no plan in the Advanced P&L | Intended consequence of S5. To show the plan to those roles, grant Budget read through Role Permissions | — | — |
| S7 | Permissions (CM) | The cash Financial Statement view checked GL Entry and Historical Liquidity Classification, but read Cash Budget with `get_all`, with no Cash Budget permission | Plan hidden with a note when the user cannot read Cash Budget | `test_no_plan_without_read_permission_on_cash_budget` | CM `ca8aad0` |
| A1 | Accounting | Plan coverage was flagged per account. The same account with a budget on one cost center and none on another showed "Planned" everywhere, and coverage "Complete" | Flags per (account, cost center). A child inherits a budgeted parent inside the scope (Unallocated Plan); a budget on an ancestor outside the scope stays "Parent Budget / Allocation Not Confirmed" | `test_plan_coverage_per_cost_center` | FB `42db4af` |
| A2 | Accounting | A line with a plan on some centers and none on others was labelled "No Plan" | "Partial Plan"; the total shows the known plan only | same test | FB `42db4af` |
| C1 | Report options | Advanced P&L total columns (Plan, Variance, Favourable, Plan Status, Last Year, Growth, ratios) and Advanced BS Plan / Variance / Last Year stayed visible when unticked | Each column follows its checkbox | `test_columns_follow_their_checkboxes`; BS columns in `test_advanced_bs_balances_and_profit_check` | FB `42db4af` |
| C2 | Report options | Standard P&L / BS / Cash Flow budget layer: an unticked Show Variance or Show Variance % was read as on, because Frappe leaves an unticked box out of the filters and the server defaulted it to 1 (existed on `version-15` before this PR) | Absent means off; the browser still sends 1 by default | `test_unticked_variance_boxes_are_off` | FB `42db4af` |
| C3 | Report options | Same pattern in Advanced P&L/BS `show_plan`, `check_native`, group columns (found in the browser run) | Absent means off | `test_flexible_scope` column checks | FB `f983d41` (pushed) |

## 2b. Round 2: source-specific Company permission (re-review of `abaad03`)

The re-review comment on PR #1 left one blocker. A Company user permission limited to one doctype (`applicable_for`) restricts only that doctype in Frappe (`filter_allowed_docs_for_doctype`), not the Company document. So the report's Company check passed while Budget, BBS and GL were read for that company with direct queries. The PR #46 review comments were not readable here (private repository); the same pattern in the cash view was fixed too.

| # | Finding (proved by a test that fails on the previous code) | Fix | Regression test | Commit |
|---|---|---|---|---|
| S8 | Company restricted for Budget only: the plan of another company was shown (report API, Prepared Report, CSV) | Plan hidden with the reason; the GL figures the user may read stay | `test_company_restriction_for_budget_only` | FB `e0cc27d` |
| S9 | Company restricted for GL Entry only: another company's P&L ran (ERPNext's check disclosed its net), and the Advanced BS and Policy Impact read its GL | Refused (PermissionError) on every path | `test_company_restriction_for_gl_only` | FB `e0cc27d` |
| S10 | Creator-only read of Budget ("if owner" role) still gave every budget; a document-level restriction on Budgeted Balance Sheet was ignored by the BS plan and Policy Impact | Plan hidden / report refused. A document-level Budget restriction was already refused by the P&L | `test_document_and_owner_restrictions_on_budget`, `test_document_restriction_on_budgeted_balance_sheet` | FB `e0cc27d` |
| S11 | Cash Financial view: same Company pattern for GL Entry, Historical Liquidity Classification and Cash Budget | GL/HLC refused; Cash Budget plan hidden | `test_company_restriction_for_one_source_is_applied_to_that_source` | CM `d470da7` |

The guard runs once per company and source, before any amount is read or added (`readers.source_restriction` in FB, `source_restriction` in the cash view).

**Confirmed before committing:**

| Condition | Evidence |
|---|---|
| Uses Frappe's own permissions, no separate permission system | Only `frappe.has_permission`, `get_role_permissions` (if owner), `get_user_permissions` with Frappe's `filter_allowed_docs_for_doctype`, and the app hooks `permission_query_conditions` / `has_permission`. No new doctype, role, setting or table |
| Advanced P&L kept for users restricted to authorised companies and cost centers | `uat_group` partial user (North + South, two cost centers): 51,000 through report, detail rows and Prepared Report; `uat_verify.run_permissions` 30/30; `test_restricted_user_scope` |
| No unrestricted company access needed for supported partial scopes | A Company restriction is accepted when it allows the company; Cost Center restrictions are applied by the scope (`handled`), not refused. Same partial user and tests as above |
| Authorised Actual and Plan unchanged | `uat_verify.run` 138/138 (Actual, Plan, LY against GL and hand figures), group 30/30, Excel 16/16; the allowed company keeps its plan in `test_company_restriction_for_budget_only` |

## 3. Reviewed, no change needed

| Point | Result |
|---|---|
| GL Entry permission | All three reports run through `frappe.desk.query_report`, which checks the report roles and `GL Entry` (or `Budget` for Policy Impact) report permission. Excel export and Prepared Report use the same `run`. Prepared Report runs as its owner (TEST_RESULTS §10.2) |
| GL rows read directly | `readers.pl_actuals` applies ERPNext's `apply_additional_conditions` and the GL Entry match conditions (user permissions) of the installed revision; then the scope filter |
| Company-level reads (Advanced BS, Policy Impact, CM Financial view) | A user limited by any link field below the company is refused (`restricted_scope`) |
| Financial Statement Mapping | Configuration, not amounts. Read by every report role in the standard permissions; only rule names are shown |
| `get_all` on Account, Cost Center, Fiscal Year | Structure only (names, tree, dates). No amounts. The scope selector uses `get_list` (permissions applied) |
| Missing vs Zero plan | `None` vs `0.0` kept through `_put`, `_totals` and the rows; CM `test_missing_plan_is_not_a_zero_plan` |
| Last Year and different fiscal years | YTD refused across different fiscal years; Month view the same dates a year earlier; different FY lengths noted (`test_currency_and_fiscal_year_blocks`) |
| Ratios, variance %, aggregation | Each group's own totals; never summed or averaged |

## 4. Branches

- **financial_budget:** `version-15` is the base and an ancestor of the PR head, so the merge is a fast-forward with no conflict. The local `develop` has no commit outside `version-15` (it is 4 behind), so nothing is lost. No branch was created or deleted.
- **erpnext_cash_management:** `master` is the base. Every local branch other than the PR branch is already contained in `upstream/master` as of the last fetch (2026-12-11). The PR branch is 5 commits ahead and 0 behind that `master`. No branch was created or deleted.
- **`feature/bank-statement-safe-rollback`: not reviewed.** It is not on this machine, and the private repository cannot be fetched without credentials. It needs its own review. Merging `master` (64 commits ahead of it) into it, or rebasing it, should come first, then its own test run. Do not delete it before `master` contains its 3 commits.

## 5. Test results (afs-test.local unless stated)

| Suite | Result |
|---|---|
| FB, full app | 91/91 (afs-test.local), 91/91 (afs-fbonly.local, without Cash Management) |
| CM, full app | 1047 tests, 0 failures, 91 skipped (§8) |
| CM Financial view module | 18/18 |
| UAT from real documents | 138/138 |
| UAT permissions | 30/30 |
| Parent company group and restricted group user (with Prepared Report) | 30/30 |
| Excel over HTTP (real logins, including restricted users) | 16/16 |

ERPNext 15.124.1 was not rerun for this round.

## 6. Verdict

| | Status |
|---|---|
| Critical findings of the PR #1 description and re-review | **Closed** (S1 to S5, S8 to S10, A1, A2, C1 to C3), each with a regression test |
| financial_budget PR #1 | **Ready to merge after** round 2 is pushed and the reviewer re-reviews that head |
| erpnext_cash_management PR #46 | **Ready to merge after** `d470da7` is pushed, and only once its review comments (not readable here) have been checked against this list (S7, S11) |
| `feature/bank-statement-safe-rollback` | **Not ready**: not reviewed (§4) |
| Production deployment | **NO-GO** until the data gates of FINAL_ACCEPTANCE §3 are passed. Also decide S6 (Budget read for Accounts User) before go-live |

## 7. To push (from a machine with GitHub access)

```bash
cd apps/financial_budget && git push origin feature/advanced-statements
```

```bash
cd apps/erpnext_cash_management && git push upstream feature/cash-flow-financial-mode
```

## 8. The 91 skipped Cash Management tests

Counted from a verbose run of the whole app on afs-test.local (1047 tests, OK, skipped=91). Every skip is a test that needs an optional app that is not installed on this site. None hides a failure; no skip comes from this PR.

| Skips | Test class | Reason given by the test | Why |
|---|---|---|---|
| 32 | `TestDirectToBankDeposits` | itreasurypro is not installed on this site | Treasury app integration |
| 24 | `TestTreasuryAppIntegration` | itreasurypro is not installed on this site | Treasury app integration (13 of these are also marked "transit route", but the app check comes first) |
| 10 | `TestChequeEncashment` | itreasurypro is not installed on this site | Treasury app integration |
| 23 | `TestEmployeeAdvanceCheque` | HRMS is not installed | Employee Advance cheques need HRMS |
| 1 | `TestCashForecastSettings` (`test_hr_kept_in_reads_them_when_hrms_is_installed`) | HRMS is not installed on this site | Reads Salary Slip and Expense Claim |
| 1 | `TestLoanDisbursementScope` (whole class, 5 tests, counted once by unittest) | Lending is not installed | Loan disbursement source needs Lending |
| **91** | | | |

The skips that depend on fixture data (`_Test Company 1` without a root cost center, a bank account without a Liquidity Source) did not trigger. To run the 66 + 24 + 1, use a disposable site with `itreasurypro`, `hrms` and `lending` installed.

