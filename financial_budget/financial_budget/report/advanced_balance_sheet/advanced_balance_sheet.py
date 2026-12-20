"""Advanced Balance Sheet (the company's template) at one date: Plan, Actual, Variance, Last Year."""

import frappe
from frappe import _
from frappe.utils import fmt_money

from financial_budget.financial_budget.advanced_statements import balance_sheet, notes_html


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("company") or not filters.get("date"):
		return get_columns(filters), []
	frappe.has_permission("Company", "read", doc=filters.company, throw=True)
	rows, summary, notes = balance_sheet.build(filters)
	currency = frappe.get_cached_value("Company", filters.company, "default_currency")
	for row in rows:
		row["currency"] = currency
	return (
		get_columns(filters),
		rows,
		_message(summary, notes, currency),
		None,
		_report_summary(summary, currency),
	)


def get_columns(filters=None):
	"""Plan and Last Year columns only when their checkbox is ticked (an unticked box is absent)."""
	f = filters or {}
	cur = {"fieldtype": "Currency", "options": "currency", "width": 150}
	cols = [{"fieldname": "line", "label": _("Line"), "fieldtype": "Data", "width": 320}]
	if f.get("show_plan"):
		cols.append({"fieldname": "plan", "label": _("Plan"), **cur})
	cols.append({"fieldname": "actual", "label": _("Actual"), **cur})
	if f.get("show_plan"):
		cols.append({"fieldname": "variance", "label": _("Variance (Actual - Plan)"), **cur})
	if f.get("show_last_year"):
		cols.append({"fieldname": "last_year", "label": _("Last Year (same date)"), **cur})
	if f.get("show_plan"):
		cols.append(
			{"fieldname": "plan_status", "label": _("Plan Status"), "fieldtype": "Data", "width": 140}
		)
	return [
		*cols,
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
