"""Advanced Profit and Loss (manufacturing template): Plan, Actual, Variance, Last Year by line."""

import frappe
from frappe import _

from financial_budget.financial_budget.advanced_statements import income_statement


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("company") or not filters.get("fiscal_year"):
		return get_columns(), []
	frappe.has_permission("Company", "read", doc=filters.company, throw=True)
	rows, summary, notes, _ctx = income_statement.build(filters)
	return get_columns(), rows, _message(summary, notes), None, _report_summary(summary)


def get_columns():
	cur = {"fieldtype": "Currency", "width": 140}
	pct = {"fieldtype": "Percent", "width": 90}
	return [
		{"fieldname": "line", "label": _("Line"), "fieldtype": "Data", "width": 320},
		{"fieldname": "plan", "label": _("Plan"), **cur},
		{"fieldname": "actual", "label": _("Actual"), **cur},
		{"fieldname": "variance", "label": _("Variance (Actual - Plan)"), **cur},
		{"fieldname": "variance_pct", "label": _("Variance %"), **pct},
		{"fieldname": "favourable", "label": _("Favourable?"), "fieldtype": "Data", "width": 110},
		{"fieldname": "last_year", "label": _("Last Year Actual"), **cur},
		{"fieldname": "ratio_base", "label": _("Ratio Base"), "fieldtype": "Data", "width": 140},
		{"fieldname": "plan_pct", "label": _("Plan %"), **pct},
		{"fieldname": "actual_pct", "label": _("Actual %"), **pct},
		{"fieldname": "ly_pct", "label": _("Last Year %"), **pct},
		{"fieldname": "plan_status", "label": _("Plan Status"), "fieldtype": "Data", "width": 200},
		{"fieldname": "status", "label": _("Control"), "fieldtype": "Data", "width": 220},
		{
			"fieldname": "account",
			"label": _("Account"),
			"fieldtype": "Link",
			"options": "Account",
			"width": 200,
		},
		{
			"fieldname": "cost_center",
			"label": _("Cost Center"),
			"fieldtype": "Link",
			"options": "Cost Center",
			"width": 160,
		},
		{"fieldname": "line_code", "label": _("Line Code"), "fieldtype": "Data", "width": 110},
	]


def _report_summary(s):
	ind = lambda ok: "Green" if ok else "Red"  # noqa: E731
	out = [
		{
			"value": _(s.get("actual_match") or "Not checked"),
			"label": _("Actual vs ERPNext P&L"),
			"datatype": "Data",
			"indicator": ind(s.get("actual_match") == "Matched"),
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
			"indicator": ind(s.plan_coverage in ("Complete", "Not requested")),
		},
	]
	return out


def _message(s, notes):
	parts = [
		_(
			"Period {0} to {1} ({2}); mapping {3}; company sign policy for existing reports: {4}. This report always uses the deterministic sign policy and the normalized parent/child budget policy."
		).format(s.from_date, s.to_date, _(s.view), s.mapping_hash, _(s.sign_mode))
	]
	if s.get("actual_match") == "Mismatch":
		parts.append(
			_(
				"Actual does not match the standard P&L (native net {0}, detail net {1}); accounts: {2}"
			).format(s.native_net, s.detail_net, ", ".join(s.mismatched_accounts))
		)
	if s.classification != "Complete":
		parts.append(
			_(
				"Unclassified actual {0} / plan {1} (of which conflicting rules {2}): margins above Profit Before Tax are not verified."
			).format(
				frappe.format_value(s.unclassified_actual, "Currency"),
				frappe.format_value(s.unclassified_plan, "Currency"),
				frappe.format_value(s.conflict_amount, "Currency"),
			)
		)
	if s.get("plan_flags"):
		parts.append(_("Plan coverage: {0}").format(", ".join(_(x) for x in s.plan_flags)))
	if s.get("sign_review_accounts"):
		parts.append(
			_("Plan sign needs review (set Plan Sign Policy in Financial Statement Mapping): {0}").format(
				", ".join(s.sign_review_accounts[:10])
			)
		)
	return "<br>".join(frappe.utils.escape_html(p) for p in parts + list(notes))
