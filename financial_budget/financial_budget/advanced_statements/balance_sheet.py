"""Advanced Balance Sheet: the standard Balance Sheet leaf balances at one date, regrouped.

Actual balances come from ERPNext's own Balance Sheet (opening entries, Period Closing Vouchers and
Account Closing Balance handled by the installed revision), never summed again here. Its
Provisional Profit/Loss is a balancing figure, so it is checked against an independent P&L sum.
Plan: the submitted Budgeted Balance Sheet (scenario Base) at the same date, if one ends there.
"""

import copy

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate

from financial_budget.financial_budget.advanced_statements import balance_template as bt
from financial_budget.financial_budget.advanced_statements import readers
from financial_budget.financial_budget.advanced_statements.mapping import MAPPED, Mapping
from financial_budget.financial_budget.budget_reader import PlanIndex

TOLERANCE = 0.005


def native_balances(company, date, filters=None):
	"""{account: natural balance} of leaf accounts, provisional and unclosed profit, at `date`."""
	from erpnext.accounts.report.balance_sheet import balance_sheet as bs
	from erpnext.accounts.utils import get_fiscal_year

	fy_start = get_fiscal_year(date, company=company)[1]
	f = frappe._dict(copy.deepcopy(dict(filters or {})))
	f.update(
		company=company,
		filter_based_on="Date Range",
		period_start_date=fy_start,
		period_end_date=getdate(date),
		periodicity="Yearly",
		accumulated_values=1,
		show_zero_values=0,
		selected_view="Report",
		presentation_currency=None,
		show_budget=0,
	)
	result = bs.execute(f)
	columns, data = result[0], result[1] or []
	key = [c["fieldname"] for c in columns if c.get("fieldtype") == "Currency" and c["fieldname"] != "total"][
		-1
	]
	groups = set(frappe.get_all("Account", filters={"company": company, "is_group": 1}, pluck="name"))
	leaves = {}
	out = frappe._dict(leaves=leaves, provisional=0.0, unclosed=0.0, fy_start=fy_start)
	provisional, unclosed = (
		"'" + _("Provisional Profit / Loss (Credit)") + "'",
		"'" + _("Unclosed Fiscal Years Profit / Loss (Credit)") + "'",
	)
	for row in data:
		if not row:
			continue
		account = row.get("account")
		if account == provisional:
			out.provisional = flt(row.get(key))
		elif account == unclosed:
			out.unclosed = flt(row.get(key))
		elif account and not account.startswith("'") and account not in groups:
			leaves[account] = flt(row.get(key))
	return out


def build(filters):
	f = frappe._dict(filters)
	company, date = f.company, getdate(f.date)
	partial = readers.restricted_scope(allowed=("Company",))
	if partial:
		frappe.throw(
			_(
				"The Advanced Balance Sheet is company-level; your access is limited by {0}. Ask for full company access."
			).format(", ".join(_(d) for d in partial)),
			frappe.PermissionError,
		)
	reason = readers.source_restriction("GL Entry", company)
	if reason:
		frappe.throw(_("{0}: {1}.").format(company, reason), frappe.PermissionError)
	src = frappe._dict(
		finance_book=f.get("finance_book"), include_default_book_entries=f.get("include_default_book_entries")
	)
	mapping = Mapping(company)
	balance, notes = mapping.balance, []
	year_line, unclosed_line = balance.role[bt.YEAR_PROFIT], balance.role[bt.UNCLOSED_PROFIT]
	lines = {r.line_code: frappe._dict(actual=0.0, plan=None, ly=0.0) for r in balance.rows}
	details, unclassified = {}, {"actual": 0.0, "plan": 0.0, "ly": 0.0}

	def put(account, field, amount):
		res = mapping.resolve(account)
		acc = mapping.accounts[account]
		flip = (acc.root_type == "Asset") == (res.code in balance.credit_side)
		value = -amount if flip else amount
		lines[res.code][field] = flt(lines[res.code][field]) + value
		d = details.setdefault(
			(res.code, account),
			frappe._dict(actual=0.0, plan=None, ly=0.0, status=res.status, **mapping.describe(res)),
		)
		d[field] = flt(d[field]) + value
		if res.status != MAPPED and abs(amount) > TOLERANCE:
			unclassified[field] += abs(amount)

	actual = native_balances(company, date, src)
	for account, amount in actual.leaves.items():
		if account in mapping.accounts:
			put(account, "actual", amount)
	# ERPNext's provisional profit is a balancing figure; split it from the GL: this fiscal year's
	# profit, and earlier profit not closed by a Period Closing Voucher (PCV entries included).
	year, prior = _profit_split(company, actual.fy_start, date, src)
	lines[year_line].actual = year
	lines[unclosed_line].actual = prior
	profit_check = frappe._dict(
		provisional=actual.provisional,
		unclosed=actual.unclosed,
		pl_net=year,
		prior=prior,
		difference=actual.provisional + actual.unclosed - year - prior,
	)

	ly = None
	if f.get("show_last_year"):
		from financial_budget.financial_budget.report_integration import shift_year

		ly_date = shift_year(date)
		try:
			ly = native_balances(company, ly_date, src)
		except Exception:
			ly = None
			frappe.clear_last_message()  # said in the notes instead of a message box
			notes.append(
				_("Last Year (same date {0}) is not available: no fiscal year for that date.").format(ly_date)
			)
		if ly:
			for account, amount in ly.leaves.items():
				if account in mapping.accounts:
					put(account, "ly", amount)
			lines[year_line].ly, lines[unclosed_line].ly = _profit_split(company, ly.fy_start, ly_date, src)

	plan_status = None
	show_plan = f.get("show_plan")
	reason = show_plan and readers.source_restriction("Budgeted Balance Sheet", company)
	if reason:  # read directly below: no full access, no plan
		show_plan = None
		notes.append(_("Plan is hidden: {0}.").format(reason))
	if show_plan:
		index = PlanIndex(company, "Base")
		balances = index.balances(date)
		if balances is None:
			plan_status = "No Plan"
			notes.append(
				_(
					"No submitted Budgeted Balance Sheet (scenario Base) has a balance at {0}; an annual plan is never interpolated."
				).format(date)
			)
		else:
			for code in lines:
				lines[code].plan = 0.0
			lines[unclosed_line].plan = None
			for account, amount in balances.items():
				if account in mapping.accounts and not mapping.accounts[account].is_group:
					put(account, "plan", amount)
			lines[year_line].plan = index.profit_loss.get(date)
			missing = [a for a, v in actual.leaves.items() if abs(v) > TOLERANCE and a not in balances]
			plan_status = "Partial Plan" if missing else "Planned"
			if missing:
				notes.append(
					_("{0} account(s) with a balance are not in the plan: {1}").format(
						len(missing), ", ".join(sorted(missing)[:5])
					)
				)

	_totals(lines, balance)
	cash_check = _cash_scope_check(company, date, details, balance.role.get(bt.CASH))
	rows = _rows(balance, lines, details, f, plan_status, ly is not None)
	summary = frappe._dict(
		company=company,
		date=str(date),
		mapping_hash=mapping.hash or _("no mapping"),
		classification="Complete" if unclassified["actual"] <= TOLERANCE else "Incomplete",
		unclassified_actual=unclassified["actual"],
		template=f"{balance.name} ({balance.version})",
		balance_difference=lines[balance.role[bt.DIFFERENCE]].actual,
		profit_check=profit_check,
		plan_coverage=plan_status or "Not requested",
		cash_scope=cash_check,
		last_year_date=ly_date_str(date) if f.get("show_last_year") else None,
	)
	return rows, summary, notes


def _profit_split(company, fy_start, date, src):
	"""(this fiscal year's profit, earlier profit) still in the P&L accounts at `date`.

	Period Closing Voucher entries are included: a closed year's profit sits in Retained Earnings,
	so it must not be shown again as year or unclosed profit."""
	year = sum(readers.pl_actuals(company, fy_start, date, src, ignore_closing_entries=False).values())
	prior = sum(
		readers.pl_actuals(company, None, add_days(fy_start, -1), src, ignore_closing_entries=False).values()
	)
	return year, prior


def ly_date_str(date):
	from financial_budget.financial_budget.report_integration import shift_year

	return str(shift_year(date))


def _totals(lines, balance):
	for code, parts in balance.totals:
		t = lines[code]
		t.actual = sum(sign * flt(lines[p].actual) for p, sign in parts)
		t.ly = sum(sign * flt(lines[p].ly) for p, sign in parts)
		known = [(p, sign) for p, sign in parts if lines[p].plan is not None]
		t.plan = sum(sign * flt(lines[p].plan) for p, sign in known) if known else None


def _rows(balance, lines, details, f, plan_status, has_ly):
	out = []
	for r in balance.rows:
		code, kind = r.line_code, r.kind
		if kind == "heading":
			out.append(
				frappe._dict(line=balance.label(code), line_code=code, row_kind=kind, indent=r.indent, bold=1)
			)
			continue
		line = lines[code]
		plan = line.plan
		diff = None if plan is None else flt(line.actual) - flt(plan)
		if r.hide_if_zero and not any(
			abs(flt(line.get(k) or 0)) > TOLERANCE for k in ("actual", "plan", "ly")
		):
			continue
		status = None
		if code == balance.role[bt.UNCLOSED_PROFIT] and plan_status:
			status = _("Not part of the plan")
		out.append(
			frappe._dict(
				line=balance.label(code),
				line_code=code,
				row_kind=kind,
				indent=r.indent,  # a total sums the lines above it: same level, never a parent of what follows
				bold=r.highlight,
				plan=plan,
				actual=line.actual,
				variance=diff,
				last_year=line.ly if has_ly else None,
				plan_status=plan_status if kind != "total" else None,
				status=status,
			)
		)
		if f.get("show_detail") and kind in ("line", "unclassified"):
			for (dcode, account), d in sorted(details.items()):
				if dcode == code:
					out.append(
						frappe._dict(
							line=account,
							line_code=code,
							row_kind="detail",
							indent=r.indent + 1,
							account=account,
							plan=d.plan,
							actual=d.actual,
							variance=None if d.plan is None else d.actual - d.plan,
							last_year=d.ly if has_ly else None,
							status=d.status if d.status != MAPPED else None,
							mapping_rule=d.mapping_rule,
							shadowed_rules=d.shadowed_rules,
						)
					)
	return out


def _cash_scope_check(company, date, details, cash_line):
	"""Closing cash line vs the Cash Management cash scope on the same date, by account."""
	if "erpnext_cash_management" not in frappe.get_installed_apps():
		return frappe._dict(status="Cash Management not installed")
	if not cash_line:
		return frappe._dict(status="No Cash Line")
	from erpnext_cash_management.erpnext_cash_management.cash_account_scope import get_cash_accounts

	scope = set(get_cash_accounts(company))
	line_accounts = {a for (code, a) in details if code == cash_line}
	balances = {}
	accounts = scope | line_accounts
	if accounts:
		balances = dict(
			frappe.db.sql(
				"""SELECT account, SUM(debit) - SUM(credit) FROM `tabGL Entry`
			WHERE company=%s AND is_cancelled=0 AND posting_date<=%s AND account IN %s GROUP BY account""",
				(company, date, tuple(accounts)),
			)
		)
	scope_total = sum(flt(balances.get(a)) for a in scope)
	line_total = sum(flt(details[(cash_line, a)].actual) for a in line_accounts)
	only_line = sorted(a for a in line_accounts - scope if abs(flt(balances.get(a))) > TOLERANCE)
	only_scope = sorted(a for a in scope - line_accounts if abs(flt(balances.get(a))) > TOLERANCE)
	return frappe._dict(
		status="Matched"
		if abs(scope_total - line_total) <= TOLERANCE and not only_line and not only_scope
		else "Scope Difference",
		cash_scope_balance=scope_total,
		cash_line_balance=line_total,
		accounts_only_in_bs_cash=only_line,
		accounts_only_in_cash_scope=only_scope,
	)
