"""Advanced Profit and Loss: Plan, Actual, Variance, Last Year by line of the company's P&L template."""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from financial_budget.financial_budget.advanced_statements import income_statement, notes_html
from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("fiscal_year") or not (filters.get("company") or filters.get("scope")):
		return get_columns(), []
	if filters.get("company") and not filters.get("scope"):
		frappe.has_permission("Company", "read", doc=filters.company, throw=True)
	rows, summary, notes, _ctx, groups = income_statement.build(filters)
	for row in rows:  # detail rows carry their General Ledger drill-down dates from the engine
		row["currency"] = summary.currency
	# with a Reporting View or Configured Columns the Total says what it covers
	shown = summary.get("reporting_view") or filters.get("group_by") == "Configured Columns"
	columns = get_columns(groups, filters, summary.total_scope if shown else None)
	if filters.get("in_thousands"):
		notes = [_("Amounts are in thousands of {0}.").format(summary.currency), *notes]
		in_thousands(columns, rows, summary.currency)
	return (columns, rows, _message(summary, notes, summary.currency), None, _report_summary(summary))


def in_thousands(columns, rows, currency):
	"""Presentation only, after every total and ratio is computed: amount columns divided by 1,000.
	Percentages and the reconciliation figures of the message and summary are not scaled."""
	money = [c["fieldname"] for c in columns if c["fieldtype"] == "Currency"]
	for row in rows:
		for field in money:
			if row.get(field):
				row[field] = flt(row[field]) / 1000
	# the unit sits in the frozen Line header, so it stays visible while scrolling and in Excel
	columns[0]["label"] = _("Line ({0} '000)").format(currency)
	if rows and rows[0].get("row_kind") == "disclosure":
		rows[0]["line"] += " | " + _("Amounts in {0} '000").format(currency)


# Measure order of every group and of the Total: Last Year, Plan, Actual, Variance, Variance %, Growth %.
GROUP_COLUMNS = (
	("last_year", "Last Year", "Currency", "show_last_year"),
	("plan", "Plan", "Currency", "show_plan"),
	("actual", "Actual", "Currency", None),
	("variance", "Variance", "Currency", "show_plan"),
	("variance_pct", "Variance %", "Percent", "show_plan"),
	("growth_pct", "Growth %", "Percent", "show_last_year"),
	("actual_pct", "Actual %", "Percent", "show_ratios"),
)


def get_columns(groups=(), filters=None, total_scope=None):
	"""Line, then for each group of the breakdown its selected measures, then the scope total.
	total_scope: Selected Scope / Full Company, named in the total columns when given."""
	f = frappe._dict(filters or {})
	cur = {"fieldtype": "Currency", "options": "currency", "width": 140}
	pct = {"fieldtype": "Percent", "width": 90}
	# sticky: the DataTable's native frozen column, kept by Frappe across refreshes
	out = [{"fieldname": "line", "label": _("Line"), "fieldtype": "Data", "width": 320, "sticky": True}]
	for i, (_key, label) in enumerate(groups):
		for field, text, fieldtype, switch in GROUP_COLUMNS:
			if switch and not f.get(switch):
				continue
			out.append(
				{
					"fieldname": f"g{i}_{field}",
					"label": f"{label}: {_(text)}",
					**(cur if fieldtype == "Currency" else pct),
				}
			)
	total = (f"{_('Total')} ({total_scope}): " if total_scope else _("Total") + ": ") if groups else ""
	plan, ly, ratios = ("show_plan",), ("show_last_year",), ("show_ratios",)
	totals = [  # (column, the checkboxes it needs)
		({"fieldname": "last_year", "label": total + _("Last Year Actual"), **cur}, ly),
		({"fieldname": "plan", "label": total + _("Plan"), **cur}, plan),
		({"fieldname": "actual", "label": total + _("Actual"), **cur}, ()),
		({"fieldname": "variance", "label": total + _("Variance (Actual - Plan)"), **cur}, plan),
		({"fieldname": "variance_pct", "label": total + _("Variance %"), **pct}, plan),
		({"fieldname": "growth_pct", "label": total + _("Growth %"), **pct}, ly),
		({"fieldname": "favourable", "label": _("Favourable?"), "fieldtype": "Data", "width": 110}, plan),
		({"fieldname": "ratio_base", "label": _("Ratio Base"), "fieldtype": "Data", "width": 140}, ratios),
		({"fieldname": "plan_pct", "label": _("Plan %"), **pct}, ratios + plan),
		({"fieldname": "actual_pct", "label": _("Actual %"), **pct}, ratios),
		({"fieldname": "ly_pct", "label": _("Last Year %"), **pct}, ratios + ly),
		({"fieldname": "plan_status", "label": _("Plan Status"), "fieldtype": "Data", "width": 200}, plan),
	]
	if f.get("allocation_view") == ta.ALLOCATED:  # drill-down of temporary allocation shares
		cc = {"fieldtype": "Link", "options": "Cost Center", "width": 160}
		totals += [
			({"fieldname": "amount_type", "label": _("Amount Type"), "fieldtype": "Data", "width": 110}, ()),
			({"fieldname": "allocated_from", "label": _("Allocated From"), **cc}, ()),
			({"fieldname": "allocation_pct", "label": _("Allocation %"), **pct}, ()),
			({"fieldname": "source_line", "label": _("Source Line"), "fieldtype": "Data", "width": 180}, ()),
			({"fieldname": "source_actual", "label": _("Source Actual"), **cur}, ()),
			({"fieldname": "source_plan", "label": _("Source Plan"), **cur}, plan),
			({"fieldname": "source_last_year", "label": _("Source Last Year"), **cur}, ly),
		]
	return [
		*out,
		*(col for col, needs in totals if all(f.get(n) for n in needs)),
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
		{
			"fieldname": "company",
			"label": _("Company"),
			"fieldtype": "Link",
			"options": "Company",
			"width": 140,
		},
		{"fieldname": "mapping_rule", "label": _("Mapping Rule"), "fieldtype": "Data", "width": 130},
		{"fieldname": "shadowed_rules", "label": _("Shadowed Rules"), "fieldtype": "Data", "width": 120},
		{"fieldname": "line_code", "label": _("Line Code"), "fieldtype": "Data", "width": 110},
	]


def _report_summary(s):
	ind = lambda ok: "Green" if ok else "Red"  # noqa: E731
	out = [
		{
			"value": _(s.get("actual_match") or "Not checked"),
			# with temporary allocation the check still compares the GL as posted, not the shares
			"label": _("Posted GL vs ERPNext P&L") if s.get("allocated") else _("Actual vs ERPNext P&L"),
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
	if s.get("allocated"):  # original - allocated - retained of the source cost centers
		out.append(
			{
				"value": s.allocation_difference,
				"label": _("Allocation Difference"),
				"datatype": "Currency",
				"currency": s.currency,
				"indicator": ind(not s.allocation_difference),
			}
		)
	return out


def _message(s, notes, currency=None):
	parts = [
		_("Scope: {0}").format(s.scope),
		_(
			"Period {0} to {1} ({2}); mapping {3}; company sign policy for existing reports: {4}. This report always uses the deterministic sign policy and the normalized parent/child budget policy."
		).format(s.from_date, s.to_date, _(s.view), s.mapping_hash, _(s.sign_mode)),
		_("P&L template {0}.").format(s.template),
	]
	if s.get("reporting_view"):
		parts.append(
			_("Reporting View: {0}; allocation: {1}; Total: {2}.").format(
				_(s.reporting_view), _(s.allocation_view), s.total_scope
			)
		)
	if s.get("combined"):
		parts.append(
			_(
				"Combined, not consolidated: amounts of {0} are added together as recorded; intercompany balances are not eliminated and nothing is translated."
			).format(", ".join(s.companies))
		)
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
				fmt_money(s.unclassified_actual, currency=currency),
				fmt_money(s.unclassified_plan, currency=currency),
				fmt_money(s.conflict_amount, currency=currency),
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
	return notes_html(parts + list(notes))
