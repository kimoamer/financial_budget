"""Read-only preview of activating the deterministic sign policy and the normalized overlap policy.

Nothing is written. For one company and fiscal year it lists, per budgeted P&L account, the legacy
and the deterministic plan sign and the plan delta; every submitted Budgeted Balance Sheet whose
stored planned profit would differ; and every child budget a parent budget covers.
"""

import frappe
from frappe import _
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import readers
from financial_budget.financial_budget.advanced_statements.mapping import Mapping
from financial_budget.financial_budget.advanced_statements.sign_policy import (
	Resolver,
	company_modes,
	signed_plan,
)
from financial_budget.financial_budget.budget_periods import allocate
from financial_budget.financial_budget.budget_reader import COVERED_BY_PARENT, get_budget_rows
from financial_budget.financial_budget.doctype.budgeted_balance_sheet.budgeted_balance_sheet import (
	planned_profit_from_budget,
)

TOLERANCE = 0.005


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("company") or not filters.get("fiscal_year"):
		return get_columns(), []
	frappe.has_permission("Company", "read", doc=filters.company, throw=True)
	for doctype in ("Budget", "GL Entry", "Budgeted Balance Sheet"):  # all read directly here
		reason = readers.source_restriction(doctype, filters.company)
		if reason:
			frappe.throw(_("{0}: {1}.").format(filters.company, reason), frappe.PermissionError)
	limited = readers.restricted_scope(allowed=("Company",))
	if limited:
		frappe.throw(
			_("The impact preview covers the whole company; your access is limited by {0}.").format(
				", ".join(_(d) for d in limited)
			),
			frappe.PermissionError,
		)
	rows = build(filters.company, filters.fiscal_year)
	currency = frappe.get_cached_value("Company", filters.company, "default_currency")
	for row in rows:
		row["currency"] = currency
	return get_columns(), rows


def get_columns():
	cur = {"fieldtype": "Currency", "options": "currency", "width": 130}
	return [
		{"fieldname": "section", "label": _("Section"), "fieldtype": "Data", "width": 120},
		{
			"fieldname": "reference",
			"label": _("Account / Document"),
			"fieldtype": "Dynamic Link",
			"options": "reference_type",
			"width": 240,
		},
		{"fieldname": "reference_type", "label": _("Type"), "fieldtype": "Data", "width": 90, "hidden": 1},
		{"fieldname": "detail", "label": _("Detail"), "fieldtype": "Data", "width": 170},
		{"fieldname": "actual_fy", "label": _("FY Actual (report sign)"), **cur},
		{"fieldname": "legacy", "label": _("Legacy"), "fieldtype": "Data", "width": 100},
		{"fieldname": "deterministic", "label": _("Deterministic"), "fieldtype": "Data", "width": 110},
		{"fieldname": "source", "label": _("Deterministic Source"), "fieldtype": "Data", "width": 140},
		{"fieldname": "budget", "label": _("Budget (as entered)"), **cur},
		{"fieldname": "old_plan", "label": _("Plan Profit Effect - Legacy"), **cur},
		{"fieldname": "new_plan", "label": _("Plan Profit Effect - Deterministic"), **cur},
		{"fieldname": "delta", "label": _("Delta"), **cur},
		{"fieldname": "review", "label": _("Review"), "fieldtype": "Data", "width": 260},
	]


def build(company, fiscal_year):
	fy = frappe.get_doc("Fiscal Year", fiscal_year)
	mapping = Mapping(company)
	modes = company_modes(company)
	resolver = Resolver(company, mode="Deterministic", mapping=mapping)
	rows, _notes = get_budget_rows(
		company, "Cost Center", fy.year_start_date, fy.year_end_date, overlap="Legacy"
	)
	budget = {}
	for r in rows:
		acc = mapping.accounts.get(r.account)
		if acc and acc.root_type in ("Income", "Expense"):
			budget[r.account] = budget.get(r.account, 0.0) + allocate(
				r.segments, fy.year_start_date, fy.year_end_date
			)
	actual = dict(
		frappe.get_all(
			"GL Entry",
			filters={
				"company": company,
				"account": ("in", list(budget) or [""]),
				"is_cancelled": 0,
				"posting_date": ("between", [fy.year_start_date, fy.year_end_date]),
			},
			fields=["account", "sum(debit) - sum(credit)"],
			group_by="account",
			as_list=True,
		)
	)
	out, total_old, total_new = [], 0.0, 0.0
	for account in sorted(budget):
		acc = mapping.accounts[account]
		report_actual = flt(actual.get(account)) * (-1 if acc.root_type == "Income" else 1)
		info = resolver.describe(acc, report_actual)
		old = signed_plan(budget[account], acc, info["legacy"])
		new = signed_plan(budget[account], acc, info["deterministic"])
		total_old, total_new = total_old + old, total_new + new
		review = []
		if info["needs_review"]:
			review.append(_("Legacy decided by actual sign; set an explicit Plan Sign Policy"))
		if budget[account] < 0:
			review.append(_("Negative budget entered: confirm it is not reversed twice"))
		if abs(old - new) <= TOLERANCE and not review:
			continue
		out.append(
			dict(
				section=_("Account Sign"),
				reference_type="Account",
				reference=account,
				detail=_(acc.root_type),
				actual_fy=report_actual,
				legacy=_("Contra") if info["legacy"] else _("Natural"),
				deterministic=_("Contra") if info["deterministic"] else _("Natural"),
				source=_(info["source"]),
				budget=budget[account],
				old_plan=old,
				new_plan=new,
				delta=new - old,
				review="; ".join(review),
			)
		)
	out.append(
		dict(
			section=_("Total"),
			detail=_("Budgeted net profit, full year"),
			old_plan=total_old,
			new_plan=total_new,
			delta=total_new - total_old,
			review=_("Current company policy: {0}").format(_(modes.sign)),
		)
	)

	ends = [
		p.period_end_date
		for p in frappe.get_all(
			"Budgeted Balance Sheet Period",
			filters={
				"parenttype": "Budgeted Balance Sheet",
				"parent": (
					"in",
					frappe.get_all(
						"Budgeted Balance Sheet",
						filters={
							"company": company,
							"fiscal_year": fiscal_year,
							"docstatus": 1,
							"profit_loss_source": "ERPNext Budget",
						},
						pluck="name",
					)
					or [""],
				),
			},
			fields=["period_end_date"],
			distinct=True,
		)
	]
	if ends and budget:
		deterministic = planned_profit_from_budget(company, fy, sorted(set(ends)), sign_mode="Deterministic")
		for bbs in frappe.get_all(
			"Budgeted Balance Sheet",
			filters={"company": company, "fiscal_year": fiscal_year, "docstatus": 1},
			fields=["name", "profit_loss_source", "scenario"],
		):
			for p in frappe.get_all(
				"Budgeted Balance Sheet Period",
				filters={"parent": bbs.name, "parenttype": "Budgeted Balance Sheet"},
				fields=["period_end_date", "planned_profit_loss"],
				order_by="period_end_date",
			):
				if bbs.profit_loss_source != "ERPNext Budget":
					continue
				new = flt(deterministic.get(p.period_end_date))
				stored = flt(p.planned_profit_loss)
				if abs(stored - new) > TOLERANCE:
					out.append(
						dict(
							section=_("Submitted Plan"),
							reference_type="Budgeted Balance Sheet",
							reference=bbs.name,
							detail=str(p.period_end_date),
							old_plan=stored,
							new_plan=new,
							delta=new - stored,
							review=_(
								"Stored approved profit differs: review and amend/reapprove through the normal workflow; nothing is changed automatically"
							),
						)
					)

	all_cc = frappe.get_all("Cost Center", filters={"company": company}, pluck="name")
	for r in get_budget_rows(
		company, "Cost Center", fy.year_start_date, fy.year_end_date, scope=all_cc, overlap="Normalized"
	)[0]:
		if r.status == COVERED_BY_PARENT and r.dimension:
			out.append(
				dict(
					section=_("Overlap"),
					reference_type="Budget",
					reference=r.budget,
					detail=r.dimension,
					budget=r.budget_amount,
					review=_(
						"{0}: child budget covered by a parent budget for {1}; under Normalized, a filter on this cost center shows no amount"
					).format(COVERED_BY_PARENT, r.account),
				)
			)
	return out
