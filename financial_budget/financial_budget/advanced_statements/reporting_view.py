"""Default Reporting View of the Advanced P&L: named cost center columns and a default scope.

Configuration lives on the Financial Statement Mapping (Reporting Columns). It is presentation and
a default only. Amounts are still read, allocated and permission-checked by the existing engine. A
column aggregates the cost centers of its rows after any temporary allocation. It never allocates
again, and a cost center belongs to one column only, so nothing is counted twice.

Reporting View filter:
	Default View   the company's default columns and scope (include_by_default rows + unassigned);
	               Reference Only columns are shown beside them with their own original amounts,
	               never added to the Total (see build in income_statement). A reference cost
	               center that the temporary allocation shares out is part of the scope: its shares
	               are on their targets and the rest is in a "(retained, not allocated)" column, so
	               its amounts are in the Total once, before and after the allocation
	Custom Scope   the Reporting Scope selection; configured columns are used for their members
	Full Scope     every cost center of the company the user may read
	               In both, a Reference Only column with allocation sources is split the same way; its
	               other cost centers are in the scope too, so they are in the retained column. One
	               without sources is an ordinary column of the Total, as before
	(empty)        the report as before this feature
"""

import re

import frappe
from frappe import _

from financial_budget.financial_budget.advanced_statements import readers, scope, temporary_allocation

DEFAULT, CUSTOM, FULL = "Default View", "Custom Scope", "Full Scope"
VIEWS = (DEFAULT, CUSTOM, FULL)
CONFIGURED = "Configured Columns"
CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,59}$")


def enabled(doc):
	return bool(doc and doc.get("enable_default_reporting_view"))


def config(doc):
	"""Hash payload, only when enabled: every other mapping keeps its configuration hash."""
	if not enabled(doc):
		return None
	return {
		"columns": [
			[
				r.column_code,
				r.column_label,
				r.arabic_label or "",
				r.cost_center,
				int(r.include_descendants or 0),
				int(r.include_by_default or 0),
			]
			+ ([1] if r.get("reference_only") else [])  # only when set: other mappings keep their hash
			for r in sorted(doc.get("reporting_columns", []), key=lambda r: r.idx)
		],
		"allocation_view": doc.default_allocation_view or "",
		"unassigned": int(doc.include_unassigned or 0),
	}


class Columns:
	"""The configured columns of one company, expanded on its current cost center tree."""

	def __init__(self, doc, tree=None):
		self.company = doc.company
		self.tree = tree or scope.CostCenterTree(doc.company)
		self.errors = []
		self.order, self.info, self.members, self.roots = [], {}, {}, {}
		owner = {}  # cost center -> column code
		for r in sorted(doc.get("reporting_columns", []), key=lambda r: r.idx):
			where = _("Reporting Columns row {0}").format(r.idx)
			code, cc = (r.column_code or "").strip(), r.cost_center
			if not CODE.match(code):
				self.errors.append(
					_("{0}: Column Code {1} must be capitals, digits and _ and start with a letter.").format(
						where, code
					)
				)
				continue
			info = (
				r.column_label or "",
				r.arabic_label or "",
				int(r.include_by_default or 0),
				int(r.get("reference_only") or 0),
			)
			if code in self.info and self.info[code] != info:
				self.errors.append(
					_(
						"{0}: column {1} is already defined with another label, Arabic label, Include by Default or Reference Only; rows of one column must agree."
					).format(where, code)
				)
				continue
			if info[2] and info[3]:
				self.errors.append(
					_(
						"{0}: a Reference Only column is never in the Default View scope or its Total; clear Include by Default."
					).format(where)
				)
				continue
			c = frappe.db.get_value("Cost Center", cc, ["company", "disabled", "is_group"], as_dict=1)
			if not c:
				self.errors.append(_("{0}: Cost Center {1} does not exist.").format(where, cc))
				continue
			if c.company != self.company:
				self.errors.append(
					_("{0}: Cost Center {1} belongs to {2}, not {3}.").format(
						where, cc, c.company, self.company
					)
				)
				continue
			if c.disabled:
				self.errors.append(_("{0}: Cost Center {1} is disabled.").format(where, cc))
				continue
			members = self.tree.subtree(cc) if r.include_descendants else {cc}
			clash = sorted({owner[m] for m in members if m in owner and owner[m] != code})
			if clash:
				self.errors.append(
					_(
						"{0}: {1} overlaps column {2}: a cost center can belong to one column only, or its amounts would be shown twice."
					).format(where, cc, ", ".join(clash))
				)
				continue
			if code not in self.info:
				self.order.append(code)
				self.info[code] = info
			self.members.setdefault(code, set()).update(members)  # one column: overlaps counted once
			self.roots.setdefault(code, []).append(cc)
			owner.update(dict.fromkeys(members, code))
		self.owner = owner
		self.retained = set()  # reference cost centers that are allocation sources: see scope_members
		self.scoped = set()  # sources that keep a part of their accounts
		if temporary_allocation.enabled(doc):
			targets = {r.target_cost_center for r in doc.allocation_rules}
			for code in self.reference_codes():
				clash = sorted(self.members[code] & targets)
				if clash:  # its share would be outside the Total
					self.errors.append(
						_(
							"Reference column {0} contains {1}, a target of the temporary allocation; a reference column is outside the Total, so it can hold allocation sources but never a target."
						).format(code, ", ".join(clash))
					)
			self.retained = self.reference_members() & {r.source_cost_center for r in doc.allocation_rules}
			self.scoped = {
				r.source_cost_center
				for r in doc.allocation_rules
				if temporary_allocation.scope_of(r)[0] != temporary_allocation.ALL
			}

	def label(self, code):
		text, arabic, _default, _reference = self.info[code]
		return arabic if arabic and (frappe.local.lang or "").startswith("ar") else text

	def default_codes(self):
		return [c for c in self.order if self.info[c][2]]

	def reference_codes(self):
		return [c for c in self.order if self.info[c][3]]

	def reference_members(self):
		return set().union(*(self.members[c] for c in self.reference_codes()))

	def default_members(self):
		return set().union(*(self.members[c] for c in self.default_codes())) if self.order else set()

	def scope_members(self):
		"""The Default View scope: the default columns, and the allocation sources that are shown as
		reference or keep a part of their accounts. Their amounts are shared out to other columns or
		retained, each once; a source in no column gets one of its own."""
		return self.default_members() | self.retained | self.scoped


class PublishedColumns(Columns):
	"""The columns a plan was published with: the cost centers that were in each then, wherever they are now."""

	def __init__(self, doc, tree=None):
		self.company, self.tree, self.errors = doc.company, tree or scope.CostCenterTree(doc.company), []
		self.order = [c["code"] for c in doc.published_columns]
		self.info = {
			c["code"]: (c["label"], c["arabic_label"], c["default"], c["reference"])
			for c in doc.published_columns
		}
		self.members = {c["code"]: set(c["members"]) & set(self.tree.nodes) for c in doc.published_columns}
		self.roots = {code: sorted(members) for code, members in self.members.items()}
		self.owner = {m: code for code, members in self.members.items() for m in members}
		self.retained, self.scoped = set(), set()  # a plan is published before any temporary allocation


def load(doc, tree=None):
	"""Columns of an enabled mapping; refuses a configuration that is (or has become) invalid."""
	cols = (Columns if doc.get("published_columns") is None else PublishedColumns)(doc, tree)
	if not cols.order and not cols.errors:
		cols.errors.append(_("Add at least one reporting column."))
	if not cols.errors and not cols.default_codes() and not doc.include_unassigned:
		cols.errors.append(
			_("The Default View would be empty: set Include by Default on a column, or Include Unassigned.")
		)
	if cols.errors:
		frappe.throw(
			"<br>".join(cols.errors),
			title=_("Default Reporting View of {0}").format(doc.company),
		)
	return cols


def validate(doc):
	"""Financial Statement Mapping validate: only when the view is enabled (rows may wait while off)."""
	if enabled(doc):
		load(doc)


def effective_filters(f, doc):
	"""The filters the engine runs on, for a Reporting View. Never widens what the user selected:
	permissions are applied afterwards by scope.resolve, which refuses what the user may not read."""
	view = f.get("reporting_view")
	if not view:
		return f
	if view not in VIEWS:
		frappe.throw(_("Unknown Reporting View {0}").format(view))
	if view == CUSTOM:
		return f
	if not f.get("company"):
		frappe.throw(_("Select a company for the {0}.").format(_(view)))
	if scope.cost_center_filter(f):  # never silently ignored
		frappe.throw(
			_(
				"The Cost Center filter cannot be combined with the {0}: clear it, or choose the cost centers in Reporting Scope (Custom Scope)."
			).format(_(view))
		)
	f = frappe._dict(f, cost_center=None)
	if view == FULL:
		f.scope = frappe.as_json([{"company": f.company}])
		return f
	if not enabled(doc):
		frappe.throw(
			_("{0} has no Default Reporting View; use Reporting Scope or Full Scope.").format(f.company)
		)
	cols = load(doc)
	members = cols.scope_members()
	notes = []
	allowed = readers.restricted_cost_centers(f.company)
	if allowed is not None:  # a preference, not a grant: only the permitted part, disclosed
		if members - allowed:
			notes.append(
				_(
					"Default View of {0}: cost centers you may not read are left out; the columns show your permitted cost centers only."
				).format(f.company)
			)
		members &= allowed
		if not members:
			frappe.throw(
				_(
					"The Default View of {0} has no cost center you may read. Use Reporting Scope to select your cost centers."
				).format(f.company),
				frappe.PermissionError,
			)
	f.scope = frappe.as_json([scope_entry(cols.tree, members, doc, allowed)])
	f.allocation_view = f.get("allocation_view") or doc.default_allocation_view
	f.default_members = members  # a cost center without its descendants is that cost center only
	reference = cols.reference_members()
	# exact and permission-checked: an empty permitted set stays empty
	f.reference_members = reference & allowed if allowed is not None else reference
	f.retained_members = cols.retained & members
	f.view_notes = notes
	return f


def scope_entry(tree, members, doc, allowed):
	"""The Default View as a Reporting Scope entry with exactly these members: whole subtrees, and
	the rest (a group without its descendants, a branch partly hidden) as exact cost centers."""
	whole = sorted((n for n in members if tree.subtree(n) <= members), key=lambda n: tree.nodes[n].lft)
	tops = tree.topmost(whole)
	covered = set().union(*(tree.subtree(n) for n in tops))
	entry = {"company": doc.company, "cost_centers": tops}
	exact = sorted(members - covered, key=lambda n: tree.nodes[n].lft)
	if exact:
		entry["exact"] = exact
	entry["unassigned"] = int(doc.include_unassigned or 0) if allowed is None else 0
	return entry


def narrow(slices, f):
	"""Default View: the resolved scope, limited to the configured members (never widened)."""
	if f.get("default_members") is None:
		return []
	s = slices[0]
	s.cost_centers = set(s.tree.nodes if s.cost_centers is None else s.cost_centers) & f.default_members
	s.reference = set(f.get("reference_members") or ())  # shown as posted, never totalled
	s.retained = set(f.get("retained_members") or ())  # reference too, with their own amounts in the scope
	return list(f.get("view_notes") or [])


class _Shown:
	def __init__(self, cols, keys, reference=(), retained=()):
		self.cols, self.keys = cols, keys
		self.reference = set(reference)  # group keys of the reference columns
		self.retained = retained  # cost centers whose own amounts go to a retained column

	def column(self, cc):
		return self.keys.get(self.cols.owner.get(cc)) if cc else None

	def key(self, cc):
		"""Column of an amount of the scope; a reference column takes none (see column)."""
		return ("retained", self.cols.owner[cc]) if cc in self.retained else self.column(cc)


def for_report(slices, dimension, labels, notes, doc=None):
	"""Configured Columns of the report: the columns with members in the scope, in their order
	(also without amounts). A column only partly in the scope is labelled and noted as partial.
	doc: the mapping a plan was published with, instead of the company's."""
	from financial_budget.financial_budget.advanced_statements.mapping import get_mapping_doc

	if dimension != CONFIGURED:
		return None
	if len(slices) > 1:
		frappe.throw(
			_(
				"Configured Columns show one company at a time: companies are never merged by column code or label. Use Columns By Company or Cost Center for several companies."
			),
			title=_("Configured Columns"),
		)
	s = slices[0]
	doc = doc or get_mapping_doc(s.company)
	if not enabled(doc):
		frappe.throw(
			_("{0} has no Default Reporting View, so it has no configured columns.").format(s.company)
		)
	cols = load(doc, s.tree)
	in_scope = set(s.tree.nodes) if s.cost_centers is None else s.cost_centers
	split = cols.reference_codes()
	if s.get("reference") is None:  # Full and Custom Scope: only a reference column with sources is split
		split = [c for c in split if cols.members[c] & cols.retained]
		s.reference = s.retained = set().union(*(cols.members[c] for c in split)) & in_scope
	retained = s.retained
	keys, reference = {}, set()
	for i, code in enumerate(cols.order):
		is_reference = code in split
		members = cols.members[code] & (s.reference if is_reference else in_scope)
		if not members:
			continue
		keys[code] = ("column", code)
		text = cols.label(code)
		if members != cols.members[code]:
			text += " " + _("(partial)")
			notes.append(
				_("Column {0} is partial: {1} of its {2} cost centers are in this scope.").format(
					cols.label(code), len(members), len(cols.members[code])
				)
			)
		if is_reference:
			text = _("{0} (reference, not in Total)").format(text)
			reference.add(keys[code])
		labels[keys[code]] = ((0, -1, i), text)
		if is_reference and members & retained:  # beside it: what the allocation left on its sources
			labels[("retained", code)] = (
				(0, -1, i, 1),
				_("{0} (retained, not allocated)").format(cols.label(code)),
			)
			others = sorted(n for n in members - retained if not s.tree.nodes[n].is_group)
			if others:
				notes.append(
					_(
						"Reference column {0}: {1} are not allocation sources; their amounts are reference only, outside the Total."
					).format(cols.label(code), ", ".join(others))
				)
	if s.unassigned and doc.include_unassigned:  # same key and label as the Cost Center view uses
		labels[(s.company, scope.UNASSIGNED)] = ((0, 1, 10**12), _("Unassigned Cost Center"))
	return _Shown(cols, keys, reference, retained)


def disclosure_row(ctx):
	"""First row: the view, its columns, the allocation view and what the Total covers."""
	parts = [
		ctx.get("classification_basis"),
		_("Reporting View: {0}").format(_(ctx.reporting_view)) if ctx.reporting_view else None,
		_("Columns: {0}").format(", ".join(ctx.column_labels)) if ctx.column_labels else None,
		_("Scope: {0}").format(ctx.scope),
		_("Allocation: {0}").format(_(ctx.allocation_view)),
		_("Total: {0}").format(ctx.total_scope),
	]
	return frappe._dict(line=" | ".join(p for p in parts if p), row_kind="disclosure", indent=0)


def cost_center_changed(doc, method=None, *args):
	"""Cost Center hooks: a configured column expands on the current tree, so prepared results of a
	company with a Default Reporting View are not reused after its hierarchy changes."""
	if frappe.db.get_value(
		"Financial Statement Mapping", {"company": doc.company, "enable_default_reporting_view": 1}
	):
		from financial_budget.financial_budget.advanced_statements import statement_template

		statement_template.expire_prepared_reports(
			_("Outdated: cost centers of {0} changed").format(doc.company), company=doc.company
		)


@frappe.whitelist()
def get_default_view(company):
	"""What the report needs to offer the Default View: its columns, allocation view and scope.
	Cost centers the user may not read are left out of the scope it returns."""
	from financial_budget.financial_budget.advanced_statements.mapping import get_mapping_doc

	frappe.has_permission("Company", "read", doc=company, throw=True)
	doc = get_mapping_doc(company)
	if not enabled(doc):
		return {"enabled": 0}
	cols = Columns(doc)
	allowed = readers.restricted_cost_centers(company)
	members = cols.scope_members() & allowed if allowed is not None else cols.scope_members()
	return {
		"enabled": 1,
		"valid": 0 if cols.errors else 1,
		"allocation_view": doc.default_allocation_view,
		"columns": [
			{"code": c, "label": cols.label(c), "reference": int(c in cols.reference_codes())}
			for c in cols.order
		],
		# the same scope the Default View runs on, so the dialog opens on exactly its members
		"scope": [scope_entry(cols.tree, members, doc, allowed)],
	}
