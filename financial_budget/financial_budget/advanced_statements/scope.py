"""Reporting scope of the Advanced P&L: companies and cost-center subtrees, resolved server-side.

The selector sends one entry per company:

	{"company": C}                                             the whole company, including entries
	                                                           without a cost center
	{"company": C, "cost_centers": [...], "unassigned": 0|1}   these subtrees, and optionally the
	                                                           entries without a cost center
	  "exact": [...]                                           optional: these cost centers on their
	                                                           own, without their descendants

Anything not sent is excluded. A cost center listed together with one of its ancestors is dropped
(the ancestor already holds it), so no amount is counted twice. Every company and cost center is
checked against the user's permissions here, whatever the browser sent. This is a management
reporting scope (Combined), not a consolidation: nothing is eliminated or translated.
"""

import hashlib
import json

import frappe
from frappe import _

from financial_budget.financial_budget.advanced_statements import readers

UNASSIGNED = "__unassigned__"


class Slice(frappe._dict):
	"""One company's part of the scope. cost_centers None = the whole company."""

	def includes(self, cost_center):
		if self.cost_centers is None:
			return True
		if not cost_center:
			return self.unassigned
		return cost_center in self.cost_centers


def cost_center_filter(filters):
	"""The Cost Center filter as a list (a list, a JSON list or one name)."""
	centers = filters.get("cost_center")
	if isinstance(centers, str):
		centers = frappe.parse_json(centers) if centers.startswith("[") else [centers]
	return [c for c in centers or [] if c]


def requested(filters):
	"""Raw entries from the scope filter, or the single-company filters of earlier versions."""
	raw = filters.get("scope")
	if raw and cost_center_filter(filters):  # never silently ignored
		frappe.throw(
			_(
				"The Cost Center filter cannot be combined with a Reporting Scope: clear it, or choose the cost centers in Reporting Scope."
			)
		)
	if raw:
		entries = json.loads(raw) if isinstance(raw, str) else raw
		if not isinstance(entries, list) or not all(
			isinstance(e, dict) and e.get("company") for e in entries
		):
			frappe.throw(_("Invalid reporting scope."))
		return entries
	if not filters.get("company"):
		return []
	return [
		{"company": filters.company, "cost_centers": cost_center_filter(filters) or None, "unassigned": 0}
	]


def resolve(filters):
	"""[Slice] in request order; raises on a company or cost center the user may not read."""
	entries = requested(filters)
	if not entries:
		frappe.throw(_("Select a company or a reporting scope."))
	merged = {}
	for e in entries:
		m = merged.setdefault(e["company"], {"whole": False, "nodes": [], "exact": [], "unassigned": False})
		if e.get("cost_centers") is None and not e.get("exact"):
			m["whole"] = True
		else:
			m["nodes"].extend(e.get("cost_centers") or [])
			m["exact"].extend(e.get("exact") or [])
			m["unassigned"] = m["unassigned"] or bool(int(e.get("unassigned") or 0))
	slices = []
	for company, m in merged.items():
		frappe.has_permission("Company", "read", doc=company, throw=True)
		tree = CostCenterTree(company)
		allowed = readers.restricted_cost_centers(company)
		s = Slice(company=company, tree=tree, restricted=allowed is not None, notes=[])
		if m["whole"] and allowed is None:
			s.update(cost_centers=None, unassigned=True, nodes=[], exact=[])
		elif m["whole"]:
			# a user limited to some cost centers sees those only, never the entries without one
			top = tree.topmost(sorted(allowed, key=lambda n: tree.nodes[n].lft))
			members = set().union(*(tree.subtree(n) for n in top)) & allowed if top else set()
			if not members:  # never widen an empty permitted scope to the whole company
				frappe.throw(
					_("You do not have access to any cost center of {0}.").format(company),
					frappe.PermissionError,
				)
			s.update(cost_centers=members, unassigned=False, nodes=top, exact=[])
		else:
			if m["unassigned"] and allowed is not None:
				frappe.throw(
					_("You do not have access to entries without a cost center in {0}.").format(company),
					frappe.PermissionError,
				)
			for node in m["nodes"] + m["exact"]:
				if node not in tree.nodes:
					frappe.throw(_("Cost Center {0} does not belong to {1}.").format(node, company))
				if allowed is not None and node not in allowed:
					frappe.throw(
						_("You do not have access to Cost Center {0}.").format(node), frappe.PermissionError
					)
			top = tree.topmost(m["nodes"])
			dropped = sorted(set(m["nodes"]) - set(top))
			if dropped:
				s.notes.append(
					_("{0}: {1} already included through a selected parent; counted once.").format(
						company, ", ".join(dropped)
					)
				)
			members = set()
			for node in top:
				members |= tree.subtree(node)
			exact = [n for n in dict.fromkeys(m["exact"]) if n not in members]  # else already included
			members |= set(exact)
			if allowed is not None:  # a permission that hides descendants keeps them hidden
				members &= allowed
			if not members and not m["unassigned"]:  # an empty selection is never the whole company
				frappe.throw(_("Select at least one cost center of {0}.").format(company))
			s.update(cost_centers=members, unassigned=m["unassigned"], nodes=top, exact=exact)
		slices.append(s)
	_check_currency(slices)
	return slices


def _check_currency(slices):
	currencies = {
		s.company: frappe.get_cached_value("Company", s.company, "default_currency") for s in slices
	}
	if len(set(currencies.values())) > 1:
		frappe.throw(
			_(
				"Companies with different currencies cannot be added together without a translation policy: {0}. Select companies with one currency."
			).format(", ".join(f"{c} ({cur})" for c, cur in currencies.items())),
			title=_("Different currencies"),
		)
	for s in slices:
		s.currency = currencies[s.company]


def check_fiscal_years(slices, fiscal_year, view, from_date, notes):
	"""All companies must share the reference fiscal year when amounts cover several of its months.

	Dates within one month ("Month") are the same dates in every company and may be combined; the
	difference is noted."""
	ref = frappe.get_cached_doc("Fiscal Year", fiscal_year)
	from erpnext.accounts.utils import get_fiscal_year

	differ = []
	for s in slices:
		try:
			fy = get_fiscal_year(from_date, company=s.company, as_dict=True)
		except Exception:
			frappe.clear_last_message()
			frappe.throw(_("{0} has no fiscal year covering {1}.").format(s.company, from_date))
		if (fy.year_start_date, fy.year_end_date) != (ref.year_start_date, ref.year_end_date):
			differ.append(f"{s.company} ({fy.year_start_date} - {fy.year_end_date})")
	if not differ:
		return False
	if view != "Month":
		frappe.throw(
			_(
				"Dates across several months are not comparable across different fiscal years: {0} vs {1} ({2} - {3}). Select dates within one month, or companies with the same fiscal year."
			).format(", ".join(differ), fiscal_year, ref.year_start_date, ref.year_end_date),
			title=_("Different fiscal years"),
		)
	notes.append(
		_(
			"Different fiscal years ({0}): the same calendar dates are used for every company; Last Year is the same dates a year earlier."
		).format(", ".join(differ))
	)
	return True


def summary(slices):
	"""Human description: 'A: Entire company; B: BU A, BU B (+ unassigned)'."""
	parts = []
	for s in slices:
		if s.cost_centers is None:
			text = _("Entire company")
		else:
			names = [s.tree.label(n) for n in s.nodes]
			names += [_("{0} (own entries only)").format(s.tree.label(n)) for n in s.get("exact") or []]
			text = ", ".join(names) or _("no cost center")
			if s.unassigned:
				text += " + " + _("Unassigned Cost Center")
		if s.restricted:
			text += " " + _("(your permitted cost centers only)")
		parts.append(f"{s.company}: {text}")
	return "; ".join(parts)


class CostCenterTree:
	def __init__(self, company):
		rows = frappe.get_all(
			"Cost Center",
			filters={"company": company},
			fields=["name", "cost_center_name", "parent_cost_center", "lft", "rgt", "is_group", "disabled"],
			order_by="lft",
		)
		# the hierarchy this run read, checked again before a prepared result is published
		trees = frappe.flags.fb_cost_center_trees or {}
		trees[company] = hierarchy_hash(rows)
		frappe.flags.fb_cost_center_trees = trees
		self.company = company
		self.nodes = {r.name: r for r in rows}
		self.root = next((r.name for r in rows if not r.parent_cost_center), None)
		for r in rows:
			depth, p = 0, r.parent_cost_center
			while p:
				depth += 1
				p = self.nodes[p].parent_cost_center if p in self.nodes else None
			r.depth = depth

	def subtree(self, name):
		n = self.nodes[name]
		return {k for k, r in self.nodes.items() if n.lft <= r.lft and r.rgt <= n.rgt}

	def topmost(self, names):
		"""Drop names that sit below another listed name."""
		names = [n for n in dict.fromkeys(names) if n in self.nodes]
		return [
			n
			for n in names
			if not any(
				o != n and self.nodes[o].lft < self.nodes[n].lft and self.nodes[n].rgt < self.nodes[o].rgt
				for o in names
			)
		]

	def at_level(self, name, level):
		"""Ancestor-or-self of `name` at depth `level` (1 = below the company root), or None if shallower."""
		r = self.nodes.get(name)
		if not r or r.depth < level:
			return None
		while r.depth > level:
			r = self.nodes[r.parent_cost_center]
		return r.name

	def label(self, name):
		r = self.nodes.get(name)
		return r.cost_center_name if r else name

	def native_nodes(self, members):
		"""Cost centers to pass to ERPNext's own report, which adds every child of a listed group:
		only nodes whose whole subtree is in `members`."""
		return sorted(n for n in members if self.subtree(n) <= members)


def hierarchy_hash(rows):
	"""Fingerprint of a company's cost center hierarchy. lft/rgt are left out: Frappe renumbers them
	across every company's tree when any cost center is added."""
	shape = sorted(
		[r.name, r.parent_cost_center or "", int(r.is_group or 0), int(r.disabled or 0)] for r in rows
	)
	return hashlib.sha256(json.dumps(shape).encode()).hexdigest()[:16]


def current_hierarchy(company):
	"""The committed hierarchy of `company`, with a locking read (a job reads from an older snapshot)."""
	rows = frappe.db.get_values(
		"Cost Center",
		{"company": company},
		["name", "parent_cost_center", "is_group", "disabled"],
		as_dict=True,
		for_update=True,
	)
	return hierarchy_hash(rows)


@frappe.whitelist()
def get_scope_tree():
	"""Companies and cost centers this user may read, for the scope selector (permissions applied)."""
	companies = frappe.get_list(
		"Company",
		fields=["name", "parent_company", "default_currency", "is_group", "lft"],
		order_by="lft",
		limit_page_length=0,
	)
	names = [c.name for c in companies]
	centers = frappe.get_list(
		"Cost Center",
		filters={"company": ("in", names)} if names else {"name": ""},
		fields=["name", "cost_center_name", "parent_cost_center", "is_group", "company", "lft"],
		order_by="company, lft",
		limit_page_length=0,
	)
	return {"companies": companies, "cost_centers": centers}
