"""Detailed actual readers that keep the account AND cost center, with ERPNext's own filter semantics.

ERPNext's get_accounting_entries() does not return cost_center, so the P&L reader builds its own
SELECT but applies ERPNext's apply_additional_conditions() (PCV exclusion, finance book, project,
cost center with children, accounting dimensions) and the GL Entry match conditions (user
permissions) of the installed revision. Filters are copied first: those helpers mutate them.
"""

import copy

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import add_days, flt, getdate

from financial_budget.financial_budget import access


def pl_actuals(company, from_date, to_date, filters=None, ignore_closing_entries=True, by_date=False):
	"""{(account, cost_center): profit contribution (credit - debit)} for Income/Expense leaves;
	with by_date, keyed (account, cost_center, posting_date).

	Same rows as the standard Profit and Loss Statement: not cancelled, Period Closing Vouchers
	excluded, posting date in [from_date, to_date], opening entries dated in the range included."""
	from erpnext.accounts.report.financial_statements import apply_additional_conditions
	from frappe.desk.reportview import build_match_conditions

	flt_filters = frappe._dict(copy.deepcopy(dict(filters or {})))
	flt_filters.company = company
	gle = frappe.qb.DocType("GL Entry")
	acc = frappe.qb.DocType("Account")
	pl_accounts = (
		frappe.qb.from_(acc)
		.select(acc.name)
		.where((acc.company == company) & (acc.root_type.isin(["Income", "Expense"])))
	)
	query = (
		frappe.qb.from_(gle)
		.select(
			*([gle.account, gle.cost_center] + ([gle.posting_date] if by_date else [])),
			Sum(gle.debit).as_("debit"),
			Sum(gle.credit).as_("credit"),
		)
		.where(gle.company == company)
		.where(gle.is_cancelled == 0)
		.where(gle.posting_date <= getdate(to_date))
		.where(gle.account.isin(pl_accounts))
	)
	query = apply_additional_conditions(
		"GL Entry", query, getdate(from_date) if from_date else None, ignore_closing_entries, flt_filters
	)
	sql, params = query.walk()
	match = build_match_conditions("GL Entry")
	if match:
		sql += " and " + match
	sql += " GROUP BY `tabGL Entry`.`account`, `tabGL Entry`.`cost_center`"
	if by_date:
		sql += ", `tabGL Entry`.`posting_date`"
	out = {}
	for r in frappe.db.sql(sql, params, as_dict=True):
		key = (r.account, r.cost_center or None) + ((r.posting_date,) if by_date else ())
		out[key] = flt(out.get(key)) + flt(r.credit) - flt(r.debit)
	return out


def native_pl(company, from_date, to_date, filters=None):
	"""Leaf totals of the standard Profit and Loss Statement for the same range and filters,
	as profit contribution: {account: amount}, plus net profit. None if ERPNext returns nothing."""
	from erpnext.accounts.report.profit_and_loss_statement import profit_and_loss_statement as pl

	f = frappe._dict(copy.deepcopy(dict(filters or {})))
	f.update(
		company=company,
		filter_based_on="Date Range",
		period_start_date=getdate(from_date),
		period_end_date=getdate(to_date),
		periodicity="Yearly",
		accumulated_values=0,
		show_zero_values=1,
		selected_view="Report",
		presentation_currency=None,
		show_budget=0,
	)
	result = pl.execute(f)
	data = result[1] if result else None
	if not data:
		return None
	roots = dict(
		frappe.get_all(
			"Account",
			filters={"company": company, "root_type": ("in", ["Income", "Expense"])},
			fields=["name", "root_type"],
			as_list=True,
		)
	)
	groups = set(frappe.get_all("Account", filters={"company": company, "is_group": 1}, pluck="name"))
	leaves, net = {}, None
	for row in data:
		if not row:
			continue
		account = row.get("account")
		if account in roots and account not in groups:
			total = flt(row.get("total"))
			leaves[account] = total if roots[account] == "Income" else -total
		elif account == "'" + _("Profit for the year") + "'":
			net = flt(row.get("total"))
	return frappe._dict(leaves=leaves, net=net)


def previous_fiscal_year(company, fiscal_year):
	from financial_budget.financial_budget.budget_reader import get_fiscal_years

	fy = frappe.get_cached_doc("Fiscal Year", fiscal_year)
	day = add_days(fy.year_start_date, -1)
	found = get_fiscal_years(company, day, day)
	return found[-1] if found else None


def restricted_cost_centers(company, sources=("GL Entry", "Budget")):
	"""Cost centers of `company` the user may see in every one of `sources`, or None when no source
	restricts the user on Cost Center.

	A permission applies to one doctype (applicable_for) or to all. Each source keeps its own set and
	the result is their intersection: a cost center allowed only for Budget never opens its GL."""
	entries = frappe.permissions.get_user_permissions(frappe.session.user).get("Cost Center", [])
	allowed = None
	for source in sources:
		# descendants are already expanded unless the permission hides them
		docs = {e.doc for e in entries if not e.get("applicable_for") or e.get("applicable_for") == source}
		if docs:
			allowed = docs if allowed is None else allowed & docs
	if allowed is None:
		return None
	return set(
		frappe.get_all(
			"Cost Center", filters={"company": company, "name": ("in", list(allowed) or [""])}, pluck="name"
		)
	)


def source_restriction(doctype, company, handled=()):
	"""Why this user may not read every `doctype` record of `company`, or None when they may.

	The reports read `doctype` with direct queries, which skip Frappe's record filters, so every
	filter Frappe would apply must be absent (or be one the caller applies itself: `handled`):
	- read permission on the doctype, granted by a role without "only if creator";
	- user permissions that apply to this doctype (applicable_for empty or this doctype) on any
	  link of the doctype or its child tables, or on the doctype itself (document-level). A Company
	  restriction is accepted only when it allows `company`: it is checked per source, because a
	  restriction applicable to Budget alone does not restrict reading the Company document;
	- permission query conditions or has_permission hooks of other apps."""
	user = frappe.session.user
	if not frappe.has_permission(doctype, "read"):
		return _("no read permission on {0}").format(_(doctype))
	meta = frappe.get_meta(doctype)
	if "read" in (frappe.permissions.get_role_permissions(meta, user=user).get("if_owner") or {}):
		return _("{0} is readable only by its creator").format(_(doctype))
	linked = {doctype} | {f.options for f in meta.get_link_fields() if f.options}
	for table in meta.get_table_fields():
		linked |= {f.options for f in frappe.get_meta(table.options).get_link_fields() if f.options}
	for allow, entries in frappe.permissions.get_user_permissions(user).items():
		if allow not in linked or allow in handled:
			continue
		docs = frappe.permissions.filter_allowed_docs_for_doctype(entries, doctype, with_default_doc=False)
		if not docs or (allow == "Company" and company in docs):
			continue
		return _("your access to {0} is limited by {1}").format(_(doctype), _(allow))
	for hook in ("permission_query_conditions", "has_permission"):
		if any(not m.startswith("financial_budget.") for m in frappe.get_hooks(hook, {}).get(doctype) or []):
			return _("{0} has record-level permission rules").format(_(doctype))
	return None


def restricted_scope(allowed=("Company",), doctypes=("GL Entry", "Budget", "Budget Account"), user=None):
	"""What user permissions restrict this user on, except `allowed`: the link doctypes of `doctypes`, and what
	their totals are made of without naming it (access.hidden_limits: a customer, an item, ...).

	A restriction narrows what part of a company the user may see. A report that cannot apply it
	to every number it shows must refuse instead of showing company totals."""
	perms = frappe.permissions.get_user_permissions(user or frappe.session.user)
	if not perms:
		return []
	linked = set()
	for doctype in doctypes:
		linked.update(f.options for f in frappe.get_meta(doctype).get_link_fields() if f.options)
	out = [d for d in access.hidden_limits(user, doctypes) if d not in allowed]
	for doctype, entries in perms.items():
		if doctype in allowed or doctype not in linked or doctype in out:
			continue
		if any(not e.get("applicable_for") or e.get("applicable_for") in doctypes for e in entries):
			out.append(doctype)
	return sorted(out)
