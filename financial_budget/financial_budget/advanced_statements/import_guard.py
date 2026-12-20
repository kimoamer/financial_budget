"""Native Data Import of Financial Statement Templates and Mappings.

Frappe's Update Existing Records loads the saved document and calls doc.update(row): a child table
with values in the file replaces the whole saved table; one without values is kept as is. The
Rules table of a mapping mixes P&L and Balance Sheet rules, so a file holding only one kind would
erase the other. protect() runs in the mapping's validate, only for an import update, and puts the
saved rows of the omitted kind back exactly once, with their IDs and values. A file holding both
kinds is an explicit full replacement. Form saves are unchanged. An Allocation Rule row with the ID of
a saved one and no Allocation Scope (a file made before scopes existed) keeps its saved scope.

preview() shows what an import file would change, without saving anything.
"""

import frappe
from frappe import _

from financial_budget.financial_budget.advanced_statements import readers

MAPPING, TEMPLATE = "Financial Statement Mapping", "Financial Statement Template"
PL_ROOTS = ("Income", "Expense")


def check_children(doc):
	"""A child row ID that belongs to another document (another company's mapping, another
	template) is refused: saving it would move that row here."""
	for df in doc.meta.get_table_fields():
		names = [r.name for r in doc.get(df.fieldname) or [] if r.name and not r.get("__islocal")]
		if not names:
			continue
		owners = frappe.get_all(
			df.options, filters={"name": ("in", names)}, fields=["name", "parent", "parenttype"]
		)
		foreign = [o.name for o in owners if (o.parent, o.parenttype) != (doc.name, doc.doctype)]
		if foreign:
			frappe.throw(
				_("{0}: row ID {1} belongs to another document; leave the ID empty to add a new row.").format(
					_(df.label), ", ".join(sorted(foreign))
				)
			)


def _kinds(accounts):
	"""{account: "pl" | "bs"} from the account's root type."""
	rows = frappe.get_all("Account", filters={"name": ("in", list(accounts))}, fields=["name", "root_type"])
	return {r.name: "pl" if r.root_type in PL_ROOTS else "bs" for r in rows}


def merge_rules(rules, before_rules):
	"""(rows to keep from before, message) for an import that supplies `rules`.

	Only one kind supplied: the saved rows of the other kind are kept. Both kinds: a full
	replacement, nothing kept. A supplied ID of a saved row of the other kind is ambiguous."""
	kinds = _kinds({r.account for r in [*rules, *before_rules] if r.account})
	missing = sorted({r.account for r in rules if r.account and r.account not in kinds})
	if missing:
		frappe.throw(_("Rules: Account {0} does not exist.").format(", ".join(missing)))
	supplied = {kinds[r.account] for r in rules if r.account}
	if len(supplied) != 1:
		return [], None
	kind = supplied.pop()
	before_kind = {r.name: kinds.get(r.account) for r in before_rules}
	crossed = [r.name for r in rules if r.name in before_kind and before_kind[r.name] != kind]
	if crossed:
		frappe.throw(
			_(
				"Rules: row ID {0} was a {1} rule and is now supplied with a {2} account; import both kinds in one file to replace it, or use a new row."
			).format(", ".join(crossed), *(_label(k) for k in ("bs" if kind == "pl" else "pl", kind)))
		)
	ids = {r.name for r in rules if r.name}
	keep = [r for r in before_rules if before_kind[r.name] != kind and r.name not in ids]
	return keep, _("Rules: {0} {1} rule(s) not in the file were kept.").format(
		len(keep), _label("bs" if kind == "pl" else "pl")
	) if keep else None


def _label(kind):
	return _("Profit and Loss") if kind == "pl" else _("Balance Sheet")


def _is_import_update(doc):
	return bool(frappe.flags.in_import) and not doc.is_new()


def protect(doc):
	"""Mapping validate: keep the saved Rules of the kind an import update did not supply."""
	check_children(doc)
	if not _is_import_update(doc):
		return
	before = doc.get_doc_before_save()
	if not before or before.company != doc.company:
		frappe.throw(_("An import updates the mapping of its own company only."))
	scoped = {r.name: r for r in before.get("allocation_rules") or []}
	for row in doc.get("allocation_rules") or []:
		if row.name in scoped and not row.allocation_scope:  # never widened to all accounts unasked
			row.allocation_scope = scoped[row.name].allocation_scope
			row.report_line = row.report_line or scoped[row.name].report_line
	keep, message = merge_rules(doc.get("rules") or [], before.get("rules") or [])
	if not keep:
		return
	rows = [r.as_dict() for r in [*doc.rules, *keep]]
	# the saved order: kept and matched rows where they were, then the new rows
	position = {r.name: r.idx for r in before.rules}
	order = sorted(range(len(rows)), key=lambda i: (position.get(rows[i].name, len(position) + 1), i))
	doc.set("rules", [])
	for idx, i in enumerate(order, 1):
		doc.append("rules", {**rows[i], "idx": idx})
	frappe.msgprint(message, alert=True)


def _diff(before, after, table):
	b = {r.name: r for r in before.get(table) or []}
	a = {r.name for r in after.get(table) or [] if r.name}
	return frappe._dict(
		added=[r.as_dict() for r in after.get(table) or [] if not r.name or r.name not in b],
		removed=[r.as_dict() for n, r in b.items() if n not in a],
		kept=len(a & set(b)),
	)


@frappe.whitelist()
def preview(data_import):
	"""What a Data Import of a template or mapping would change; saves nothing.

	For each document: rows added and removed per table, rows kept by the Rules protection,
	the validation errors the save would raise (missing links, conflicts, totals), and for a
	mapping the cost centers with entries outside its reporting columns."""
	from frappe.core.doctype.data_import.importer import Importer

	di = frappe.get_doc("Data Import", data_import)
	di.check_permission("read")
	if di.reference_doctype not in (MAPPING, TEMPLATE):
		frappe.throw(_("Preview is for {0} and {1} imports.").format(_(MAPPING), _(TEMPLATE)))
	frappe.has_permission(di.reference_doctype, "import", throw=True)
	importer = Importer(di.reference_doctype, data_import=di)
	out = []
	frappe.db.savepoint("fb_import_preview")
	flags = frappe.flags.in_import
	try:
		frappe.flags.in_import = True
		for payload in importer.import_file.get_payloads_for_import():
			out.append(_preview_doc(di, payload.doc))
	finally:
		frappe.flags.in_import = flags
		frappe.db.rollback(save_point="fb_import_preview")  # nothing written, even by a hook
	return out


def _preview_doc(di, row):
	doctype = di.reference_doctype
	name = row.get("name") or row.get("company" if doctype == MAPPING else "template_name")
	result = frappe._dict(name=name, errors=[], tables={}, kept=[], outside_scope=[])
	update = di.import_type == "Update Existing Records"
	if update and not frappe.db.exists(doctype, name):
		result.errors.append(
			_("{0} {1} does not exist; an update never creates it.").format(_(doctype), name)
		)
		return result
	before = frappe.get_doc(doctype, name) if update else frappe.new_doc(doctype)
	if update:
		before.check_permission("write")
	else:
		frappe.has_permission(doctype, "create", throw=True)
	doc = frappe.get_doc(doctype, name) if update else frappe.new_doc(doctype)
	doc.update(row)
	doc._doc_before_save = before if update else None
	doc._action = "save" if update else "insert"
	for check in (doc._validate_links, lambda: doc.run_method("validate")):
		try:
			check()
		except frappe.ValidationError as e:
			result.errors.append(str(e))
			break
	frappe.clear_messages()
	for df in doc.meta.get_table_fields():
		result.tables[df.fieldname] = _diff(before, doc, df.fieldname)
	if update and doctype == MAPPING:
		saved = {r.name for r in before.rules}
		supplied = {r.name for r in row.get("rules") or [] if r.get("name")}
		result.kept = [r.as_dict() for r in doc.rules if r.name in saved and r.name not in supplied]
	if doctype == MAPPING and doc.get("enable_default_reporting_view") and not result.errors:
		result.outside_scope = _outside_scope(doc)
	return result


def _outside_scope(doc):
	"""Cost centers of the company with entries in the last year that no reporting column holds;
	only those the user may see."""
	from frappe.utils import add_years, today

	from financial_budget.financial_budget.advanced_statements import reporting_view, scope

	tree = scope.CostCenterTree(doc.company)
	cols = reporting_view.load(doc, tree)
	held = set().union(*cols.members.values()) if cols.members else set()
	posted = readers.pl_actuals(doc.company, add_years(today(), -1), today())
	allowed = readers.restricted_cost_centers(doc.company)
	return sorted(
		{cc for _account, cc in posted if cc and cc not in held and (allowed is None or cc in allowed)}
	)
