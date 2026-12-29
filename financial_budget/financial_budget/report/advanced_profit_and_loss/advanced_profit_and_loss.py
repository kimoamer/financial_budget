"""Advanced Profit and Loss: Plan, Actual, Variance, Last Year by line of the company's P&L template."""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from financial_budget.financial_budget.advanced_statements import income_statement, notes_html
from financial_budget.financial_budget.budget_reader import get_fiscal_years


def execute(filters=None):
	filters = frappe._dict(filters or {})
	dates = filters.get("from_date") or filters.get("fiscal_year")  # fiscal year: month filters of before
	if not dates or not (filters.get("company") or filters.get("scope")):
		return get_columns(), []
	if filters.get("company") and not filters.get("scope"):
		frappe.has_permission("Company", "read", doc=filters.company, throw=True)
	rows, summary, notes, _ctx, groups = income_statement.build(filters)
	tones = {_("Favourable"): "good", _("Unfavourable"): "bad"}
	for row in rows:  # detail rows carry their General Ledger drill-down dates from the engine
		row["currency"] = summary.currency
		if row.get("row_kind") in ("total", "ratio"):
			# Smart identifies ERPNext's quoted totals even when a formula has no children.
			row["statement_aggregate"] = "'Total'"
		# The sign of a variance alone cannot distinguish expenses from revenues.
		# The engine assesses the total, never apply that verdict to another group.
		verdict = row.get("favourable")
		if filters.get("show_plan") and verdict in tones:
			row["cell_states"] = {
				field: {"state": tones[verdict], "reason": verdict}
				for field in ("variance", "variance_pct")
				if row.get(field) is not None
			}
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


# Measure order of every group and of the Total: Last Year, Plan, Actual, Variance, Variance %, Growth %,
# then the percentages of the ratio base, with the checkboxes each one needs.
GROUP_COLUMNS = (
	("last_year", "Last Year", "Currency", ("show_last_year",)),
	("plan", "Plan", "Currency", ("show_plan",)),
	("actual", "Actual", "Currency", ()),
	("variance", "Variance", "Currency", ("show_plan",)),
	("variance_pct", "Variance %", "Percent", ("show_plan",)),
	("growth_pct", "Growth %", "Percent", ("show_last_year",)),
	("plan_pct", "Plan %", "Percent", ("show_ratios", "show_plan")),
	("actual_pct", "Actual %", "Percent", ("show_ratios",)),
)


def _header(key, label):
	"""Only the engine's nested (group key, bucket) carries a period suffix.

	A company, reporting column or cost center may itself contain a middle dot.
	"""
	if isinstance(key, tuple) and len(key) == 2 and isinstance(key[0], tuple) and isinstance(key[1], int):
		title, separator, period = label.rpartition(" · ")
		if separator and title and period:
			return [title, period]
	return [label]


def get_columns(groups=(), filters=None, total_scope=None):
	"""Line, then for each group of the breakdown its selected measures, then the scope total.
	total_scope: Selected Scope / Full Company, named in the total columns when given."""
	f = frappe._dict(filters or {})
	cur = {"fieldtype": "Currency", "options": "currency", "width": 112 if f.get("in_thousands") else 130}
	pct = {"fieldtype": "Percent", "width": 90}
	# sticky: the DataTable's native frozen column, kept by Frappe across refreshes
	out = [{"fieldname": "line", "label": _("Line"), "fieldtype": "Data", "width": 248, "sticky": True}]
	headers = []
	for i, (key, label) in enumerate(groups):
		headers.append(_header(key, label))
		for field, text, fieldtype, needs in GROUP_COLUMNS:
			if not all(f.get(switch) for switch in needs):
				continue
			out.append(
				{
					"fieldname": f"g{i}_{field}",
					"label": f"{label}: {_(text)}",
					"header_group": headers[i],
					"statement_leaf": _(text),
					**(cur if fieldtype == "Currency" else pct),
				}
			)
	scope = f"{_('Total')} ({total_scope})" if total_scope else _("Total")
	total = scope + ": " if headers else ""
	plan, ly, ratios = ("show_plan",), ("show_last_year",), ("show_ratios",)
	totals = [  # (column, the checkboxes it needs)
		({"fieldname": "last_year", "label": total + _("Last Year Actual"), **cur}, ly),
		({"fieldname": "plan", "label": total + _("Plan"), **cur}, plan),
		({"fieldname": "actual", "label": total + _("Actual"), **cur}, ()),
		({"fieldname": "variance", "label": total + _("Variance (Actual - Plan)"), **cur}, plan),
		({"fieldname": "variance_pct", "label": total + _("Variance %"), **pct}, plan),
		({"fieldname": "growth_pct", "label": total + _("Growth %"), **pct}, ly),
		({"fieldname": "ratio_base", "label": _("Ratio Base"), "fieldtype": "Data", "width": 140}, ratios),
		({"fieldname": "plan_pct", "label": _("Plan %"), **pct}, ratios + plan),
		({"fieldname": "actual_pct", "label": _("Actual %"), **pct}, ratios),
		({"fieldname": "ly_pct", "label": _("Last Year %"), **pct}, ratios + ly),
	]
	# financial measures only: the rows keep account, cost center, company, line code, plan status and
	# allocation source for drill-down and checks (TECHNICAL_FIELDS), but they are not report columns,
	# so they are neither shown nor exported nor printed
	# Native Frappe/CSV needs the full original labels. Compact labels apply
	# only when all levels are actually shown in the optional grid.
	timed = any(len(path) > 1 for path in headers)
	for col, needs in totals:
		if not all(f.get(switch) for switch in needs):
			continue
		key = col["fieldname"]
		is_ratio = key in ("ratio_base", "plan_pct", "actual_pct", "ly_pct")
		if headers:
			path = [scope]
			if timed:
				path.append(_("Ratio") if is_ratio else _("Total Period"))
			col["header_group"] = path
			col["statement_leaf"] = col["label"] if is_ratio else col["label"][len(total):]
			col["statement_total"] = True
		elif any(f.get(s) for s in ("show_plan", "show_last_year", "show_ratios")):
			col["header_group"] = [_("Ratio") if is_ratio else _("Period")]
		if key == "variance" and col.get("header_group"):
			col["statement_leaf"] = _("Variance")
		out.append(col)
	return out


TECHNICAL_FIELDS = (
	"favourable",
	"plan_status",
	"amount_type",
	"allocated_from",
	"allocation_pct",
	"source_line",
	"source_actual",
	"source_plan",
	"source_last_year",
	"status",
	"account",
	"cost_center",
	"company",
	"mapping_rule",
	"shadowed_rules",
	"line_code",
)


@frappe.whitelist()
def legacy_filters(filters):
	"""From Date, To Date and Periodicity for the month filters of a saved report or a link from before
	them (Fiscal Year, Up to Fiscal Month, YTD / Month / Month Range, Columns By Period)."""
	given = {k: v for k, v in frappe.parse_json(filters).items() if v not in (None, "")}
	f = frappe._dict({"month": 12, "view": "YTD", "from_month": 1, **given})  # the defaults of before
	from_date, to_date, _months, _fy = income_statement.report_dates(frappe._dict(f, from_date=None), None)
	out = {"from_date": str(from_date), "to_date": str(to_date), "periodicity": "Total Period"}
	out.update(fiscal_year="", month="", view="", from_month="")
	if f.get("group_by") == income_statement.PERIOD:
		out.update(group_by="Combined", periodicity=f.get("periodicity") or "Monthly")
	return out


@frappe.whitelist()
def fiscal_year_dates(company, date):
	"""[start, end] of the fiscal year of `company` holding `date`, for the date shortcuts."""
	frappe.has_permission("Company", "read", doc=company, throw=True)
	years = get_fiscal_years(company, date, date)
	if not years:
		frappe.throw(_("{0} has no fiscal year covering {1}.").format(company, date))
	return [str(years[0].year_start_date), str(years[0].year_end_date)]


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


def _signs(s):
	"""How the plan on this page got its signs, and where the setting of the company counts instead."""
	if not s.plan_shown:
		return []
	if s.plan_release:
		return [
			_(
				"Signs of the plan: the ones approved with {0}. No sign policy and no rule for budgets on parent cost centers is applied to them."
			).format(s.plan_release)
		]
	out = [
		_(
			"Signs of the plan: {0}, which this report always uses, by {1}. Budgets on parent and child cost centers: {2}."
		).format(
			_("Deterministic"),
			", ".join(_(source) for source in s.signed_by) or _("no budget"),
			_("Normalized"),
		)
	]
	modes = {mode for _company, mode in s.sign_mode}
	setting = (
		_("set to {0} for this company").format(_(s.sign_mode[0][1]))
		if len(s.sign_mode) == 1
		else _("set to {0}").format(
			_(modes.pop()) if len(modes) == 1 else ", ".join(f"{c}: {_(m)}" for c, m in s.sign_mode)
		)
	)
	out.append(
		_(
			"The Budget Sign Policy of the Financial Statement Mapping, {0}, counts for the standard Profit and Loss, the Budgeted Balance Sheet and the limits of a Plan Release."
		).format(setting)
	)
	return out


def _message(s, notes, currency=None):
	parts = [
		_("Scope: {0}").format(s.scope),
		_("Period {0} to {1} (fiscal year {2}, {3}); mapping {4}.").format(
			s.from_date, s.to_date, s.fiscal_year, _(s.view), s.mapping_hash
		),
		*_signs(s),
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
