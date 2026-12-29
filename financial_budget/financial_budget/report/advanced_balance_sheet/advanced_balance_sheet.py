"""Advanced Balance Sheet (the company's template) at one date: Plan, Actual, Variance, Last Year."""

import frappe
from frappe import _
from frappe.utils import add_days, fmt_money, formatdate, get_last_day, getdate

from financial_budget.financial_budget.advanced_statements import balance_sheet, notes_html
from financial_budget.financial_budget.advanced_statements.mapping import Mapping


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("company") or not filters.get("date"):
		return get_columns(filters), []
	frappe.has_permission("Company", "read", doc=filters.company, throw=True)
	rows, summary, notes = balance_sheet.build(filters)
	months = month_ends(filters)
	if months:
		rows = add_months(filters, months, rows, notes)
	currency = frappe.get_cached_value("Company", filters.company, "default_currency")
	for row in rows:
		row["currency"] = currency
		if row.get("row_kind") == "total":
			row["statement_aggregate"] = "'Total'"
	return (
		get_columns(filters, months),
		rows,
		_message(summary, notes, currency),
		None,
		_report_summary(summary, currency),
	)


def month_ends(filters):
	"""The month ends from the month of `from_date` to the last one before the Balance Date."""
	if not filters.get("from_date"):
		return []
	if getdate(filters.from_date) > getdate(filters.date):
		frappe.throw(_("Monthly Columns From is after the Balance Date"))
	out, end = [], get_last_day(filters.from_date)
	while end < getdate(filters.date):
		out.append(end)
		end = get_last_day(add_days(end, 1))
	return out


def add_months(filters, months, rows, notes):
	"""`rows` with the balance at each month end as m0, m1, ... A line or an account that has a balance
	only in an earlier month gets a row of its own."""
	balance = Mapping(filters.company).balance
	currency = frappe.get_cached_value("Company", filters.company, "default_currency")
	merged = {(row.line_code, row.get("account")): row for row in rows}
	for i, end in enumerate(months):
		month = balance_sheet.build({**filters, "date": end, "show_plan": 0, "show_last_year": 0})
		for row in month[0]:
			key = (row.line_code, row.get("account"))
			if key not in merged:
				merged[key] = frappe._dict(row, actual=0.0, variance=None, last_year=None)
			merged[key][f"m{i}"] = row.get("actual")
		checks = month[1]
		if abs(checks.balance_difference) > 0.005 or checks.classification != "Complete":
			notes.append(
				_("{0}: assets - equity and liabilities {1}, unclassified {2}").format(
					formatdate(end),
					fmt_money(checks.balance_difference, currency=currency),
					fmt_money(checks.unclassified_actual, currency=currency),
				)
			)
	order = {r.line_code: i for i, r in enumerate(balance.rows)}
	return [merged[key] for key in sorted(merged, key=lambda k: (order[k[0]], k[1] or ""))]


def get_columns(filters=None, months=()):
	"""Plan and Last Year columns only when their checkbox is ticked (an unticked box is absent)."""
	f = filters or {}
	cur = {"fieldtype": "Currency", "options": "currency", "width": 130}
	cols = [{"fieldname": "line", "label": _("Line"), "fieldtype": "Data", "width": 248, "sticky": True}]
	cols += [
		{
			"fieldname": f"m{i}",
			"label": formatdate(end, "MMM YYYY"),
			"header_group": [f"{_('Month End')} · {getdate(end).year}"],
			"statement_leaf": formatdate(end, "MMM"),
			**cur,
		}
		for i, end in enumerate(months)
	]
	as_of = _("Balance Date")
	if f.get("date"):
		as_of += " · " + formatdate(f["date"])
	measure_start = len(cols)
	if f.get("show_plan"):
		cols.append({"fieldname": "plan", "label": _("Plan"), **cur})
	cols.append({"fieldname": "actual", "label": _("Actual"), **cur})
	if f.get("show_plan"):
		cols.append({"fieldname": "variance", "label": _("Variance (Actual - Plan)"), **cur})
	if f.get("show_last_year"):
		cols.append({"fieldname": "last_year", "label": _("Last Year (same date)"), **cur})
	for col in cols[measure_start:]:
		col["header_group"] = [as_of]
		if col["fieldname"] == "variance":
			col["statement_leaf"] = _("Variance")
	controls_start = len(cols)
	if f.get("show_plan"):
		cols.append(
			{"fieldname": "plan_status", "label": _("Plan Status"), "fieldtype": "Data", "width": 140}
		)
	cols += [
		{"fieldname": "status", "label": _("Control"), "fieldtype": "Data", "width": 180},
		{
			"fieldname": "account",
			"label": _("Account"),
			"fieldtype": "Link",
			"options": "Account",
			"width": 200,
		},
		{"fieldname": "mapping_rule", "label": _("Mapping Rule"), "fieldtype": "Data", "width": 130},
		{"fieldname": "shadowed_rules", "label": _("Shadowed Rules"), "fieldtype": "Data", "width": 120},
		{"fieldname": "line_code", "label": _("Line Code"), "fieldtype": "Data", "width": 130},
	]
	for col in cols[controls_start:]:
		is_control = col["fieldname"] in ("plan_status", "status")
		col["header_group"] = [_("Control") if is_control else _("Classification")]
	return cols


def _report_summary(s, currency=None):
	ind = lambda ok: "Green" if ok else "Red"  # noqa: E731
	tol = 0.005
	return [
		{
			"value": s.balance_difference,
			"label": _("Assets - Equity and Liabilities"),
			"datatype": "Currency",
			"currency": currency,
			"indicator": ind(abs(s.balance_difference) <= tol),
		},
		{
			"value": s.profit_check.difference,
			"label": _("Balancing Profit vs GL Profit"),
			"datatype": "Currency",
			"currency": currency,
			"indicator": ind(abs(s.profit_check.difference) <= tol),
		},
		{
			"value": _(s.classification),
			"label": _("Classification"),
			"datatype": "Data",
			"indicator": ind(s.classification == "Complete"),
		},
		{
			"value": _(s.plan_coverage),
			"label": _("Plan Coverage"),
			"datatype": "Data",
			"indicator": ind(s.plan_coverage in ("Planned", "Not requested")),
		},
		{
			"value": _(s.cash_scope.status),
			"label": _("Cash Line vs Cash Scope"),
			"datatype": "Data",
			"indicator": ind(
				s.cash_scope.status in ("Matched", "Cash Management not installed", "No Cash Line")
			),
		},
	]


def _message(s, notes, currency=None):
	parts = [
		_("Balance at {0}; template {1}; mapping {2}; plan: Budgeted Balance Sheet scenario Base.").format(
			s.date, s.template, s.mapping_hash
		)
	]
	if abs(s.profit_check.difference) > 0.005:
		parts.append(
			_(
				"ERPNext's balancing profit {0} differs from this year's P&L {1} plus earlier unclosed profit {2} by {3}: an opening imbalance or entries outside the P&L."
			).format(
				fmt_money(s.profit_check.provisional + s.profit_check.unclosed, currency=currency),
				fmt_money(s.profit_check.pl_net, currency=currency),
				fmt_money(s.profit_check.prior, currency=currency),
				fmt_money(s.profit_check.difference, currency=currency),
			)
		)
	if s.classification != "Complete":
		parts.append(
			_("Unclassified balances {0} are shown in the Unclassified lines.").format(
				fmt_money(s.unclassified_actual, currency=currency)
			)
		)
	cash = s.cash_scope
	if cash.status == "Scope Difference":
		parts.append(
			_(
				"Cash line {0} vs cash scope {1}. Only in the Cash line: {2}. Only in the cash scope: {3}."
			).format(
				fmt_money(cash.cash_line_balance, currency=currency),
				fmt_money(cash.cash_scope_balance, currency=currency),
				", ".join(cash.accounts_only_in_bs_cash) or "-",
				", ".join(cash.accounts_only_in_cash_scope) or "-",
			)
		)
	return notes_html(parts + list(notes))
