"""Who may see the figures of a whole company: one rule for the lists, documents, prints, reports, files and the API.

A plan, a budget by account and a profit and loss are totals of all customers and items, and they do not name them.
Frappe limits a record by the links of the record itself, so a user limited to one customer would get the total of all.
Such a user is refused: a smaller figure cannot be made from a total, and a zero would look like a result.

Limits on a company or a cost center are different. The figures carry them, so Frappe and the reports apply them."""

import frappe
from frappe import _
from frappe.model.db_query import DatabaseQuery
from frappe.permissions import get_user_permissions

PLAN, RELEASE, LINE, DETAIL = "Plan Version", "Plan Release", "Plan Line Item", "Revenue Plan Detail"
REQUEST, BALANCE_SHEET = "Revenue Plan Request", "Budgeted Balance Sheet"
# what sales are planned and read by; the names of the DocTypes, whether their app is installed or not
SALES = (
	"Customer",
	"Customer Group",
	"Territory",
	"Sales Person",
	"Sales Channel",
	"Item",
	"Item Group",
	"Brand",
)
# where a limit on one of them hides a part of the figures; one that holds for other documents only hides nothing here
SOURCES = {
	"GL Entry",
	"Customer Revenue Budget",
	"Sales Invoice",
	"Delivery Note",
	PLAN,
	RELEASE,
	LINE,
	DETAIL,
}
# documents and tables with figures of the whole ledger. A table can be asked for without its document
WHOLE_LEDGER = {
	PLAN,
	RELEASE,
	"Cash Plan",
	"Plan Exclusion",
	"Plan Rule",
	"Plan Adjustment",
	"Plan Release Target",
	"Cash Plan Item",
	"Cash Plan Month",
	"Cash Plan Line",
}

# ERPNext writes the new group of a customer into every document that links both. A plan keeps the group of the day it was
# made, so there it is a text, and Frappe does not limit by a text
KEPT_AS_TEXT = {"Customer Group": "customer_group"}


def parties():
	"""What a ledger entry can be of. Not an employee: ERPNext limits the user of every employee to their own
	record, which is about their personal data and not about the accounts."""
	return set(frappe.get_all("Party Type", pluck="name")) - {"Employee"}


def hidden_limits(user=None, doctypes=()):
	"""DocTypes that limit the user and that the figures of a company do not name."""
	limits = get_user_permissions(user or frappe.session.user)
	if not limits:
		return []
	where = SOURCES | set(doctypes)
	return sorted(
		doctype
		for doctype in {*SALES, *parties()} & set(limits)
		if any(not e.get("applicable_for") or e.get("applicable_for") in where for e in limits[doctype])
	)


def allowed(user, doctype, where):
	"""The names of the doctype that the user is limited to in the documents of `where`, for a query."""
	return [
		frappe.db.escape(e.doc, percent=False)
		for e in get_user_permissions(user)[doctype]
		if e.get("applicable_for") in (None, "", where)
	]


def limits(user=None):
	"""The same, with the limits on what a ledger entry names. A company is not one: it has plans of its own."""
	from financial_budget.financial_budget.advanced_statements.readers import restricted_scope

	return restricted_scope(doctypes=("GL Entry",), user=user)


def refuse(found, message=None):
	if found:
		frappe.throw(
			(
				message
				or _(
					"These figures cover the whole company, and your access is limited by {0}. They are not shown."
				)
			).format(", ".join(_(d) for d in found)),
			frappe.PermissionError,
		)


# hooks permission_query_conditions and has_permission


def invoice_item_conditions(user=None, doctype=None):
	"""Protect direct invoice-row lists on early v15 sites that keep their stock Frappe checkout."""
	user = user or frappe.session.user
	if user == "Administrator" or hasattr(DatabaseQuery, "get_parent_row_permission_condition"):
		return ""
	if not frappe.has_permission("Sales Invoice", "read", user=user):
		return "1=0"

	# Ask for the same invoices as the parent's list, including owner rules, explicit
	# shares and customer permissions scoped to Sales Invoice. Never trust a provided customer.
	query = DatabaseQuery("Sales Invoice", user=user)
	query.reference_doctype = "Sales Invoice"
	match = query.build_match_conditions()
	# On v15.69 a share-only constraint lives on the query itself.
	parts = [f"({condition})" for condition in [*query.conditions, match] if condition]
	where = " where " + " and ".join(parts) if parts else ""
	return (
		"(`tabSales Invoice Item`.parenttype = 'Sales Invoice' "
		"and `tabSales Invoice Item`.parentfield = 'items' "
		f"and `tabSales Invoice Item`.parent in (select name from `tabSales Invoice`{where}))"
	)


def query_conditions(user=None, doctype=None):
	user = user or frappe.session.user
	if doctype in WHOLE_LEDGER:
		return "1=0" if limits(user) else ""
	if (
		doctype == REQUEST
	):  # what was applied to a plan, with its amounts; it names the plan and not its company
		if limits(user) or not frappe.has_permission(PLAN, "read", user=user):
			return "1=0"
		own = DatabaseQuery(PLAN, user=user).build_match_conditions()
		return f"`tab{REQUEST}`.`plan_version` in (select `name` from `tab{PLAN}` where {own})" if own else ""
	found = hidden_limits(user, (doctype,))
	if doctype != DETAIL or not found:
		return "1=0" if found else ""
	# a detail names its customer and item, and Frappe leaves out those of others. It keeps the ones that name none, and those are totals
	fields = {f.options: f.fieldname for f in frappe.get_meta(DETAIL).get_link_fields()}
	if not set(found) <= {*fields, *KEPT_AS_TEXT}:
		return "1=0"
	conditions = [f"ifnull(`tab{DETAIL}`.`{(fields | KEPT_AS_TEXT)[d]}`, '') != ''" for d in found]
	for doctype in set(found) - set(fields):
		if own := allowed(user, doctype, DETAIL):
			conditions.append(f"ifnull(`tab{DETAIL}`.`{KEPT_AS_TEXT[doctype]}`, '') in ({', '.join(own)})")
	return " and ".join(conditions)


def has_permission(doc, ptype=None, user=None):
	"""False for a document the lists leave out. None lets Frappe decide."""
	condition = query_conditions(user, doc.doctype)
	if condition == "1=0":
		return False
	if condition and frappe.db.sql(
		f"select `name` from `tab{doc.doctype}` where `name` = %s and not ({condition.replace('%', '%%')})",
		doc.name,
	):
		return False


# results that were made before they are asked for


def is_ours(report):
	report = frappe.get_cached_value("Report", report, ["module", "reference_report"], as_dict=True) or {}
	return report.get("module") == "Financial Budget" or bool(
		report.get("reference_report") and is_ours(report["reference_report"])
	)


def may_open(prepared, user=None):
	"""The result of another person has what that person may see. A user with any limit has to make their own, and
	one of their own from before the limit is marked as outdated."""
	from financial_budget.financial_budget.advanced_statements.readers import restricted_scope

	user = user or frappe.session.user
	return (prepared.owner == user and prepared.status != "Error") or not (
		restricted_scope(allowed=(), doctypes=("GL Entry", "Budget", LINE), user=user)
		or not frappe.has_permission("GL Entry", "read", user=user)
	)


def prepared_report_permission(doc, ptype=None, user=None):
	if doc.report_name and is_ours(doc.report_name) and not may_open(doc, user):
		return False


def check_prepared(report, filters):
	"""Frappe gives a prepared result to whoever knows its name, without looking at the person."""
	filters = frappe.parse_json(filters) if isinstance(filters, str) else filters
	name = filters.get("prepared_report_name") if isinstance(filters, dict) else None
	if not name:
		return
	prepared = frappe.db.get_value("Prepared Report", name, ["owner", "report_name", "status"], as_dict=True)
	if prepared and is_ours(prepared.report_name) and not may_open(prepared):
		frappe.throw(
			_(
				"This result was prepared for another access than yours of today, which is limited. Run the report again."
			),
			frappe.PermissionError,
		)


def limits_changed(doc, method=None):
	"""User Permission: what was prepared for the user before is not shown again."""
	for user in {doc.user, (doc.get_doc_before_save() or doc).user}:
		for prepared in frappe.get_all(
			"Prepared Report", {"owner": user, "status": "Completed"}, ["name", "report_name"]
		):
			if is_ours(prepared.report_name):
				frappe.db.set_value(
					"Prepared Report",
					prepared.name,
					{
						"status": "Error",
						"error_message": _("Outdated: the access of the user changed. Run it again."),
					},
					update_modified=False,
				)
