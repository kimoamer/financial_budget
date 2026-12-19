"""Balance Sheet templates: the structure of the Advanced Balance Sheet as configuration.

The same document as the P&L templates (statement_template), with other protected lines. The side of a
line is never typed: it is the side whose total reaches it. A mapped Liability account on the assets side,
or an Asset account on the other one, reduces its line.

Integrity does not depend on the labels: every line that receives amounts must reach exactly one of the two
totals, exactly once, so the Balance Difference is the difference of the ledger itself.
"""

import frappe
from frappe import _
from frappe.utils import cint

from financial_budget.financial_budget.advanced_statements import templates

BUILT_IN = "Balance Sheet v1"
PREFIX = "BS_"  # a mapping holds P&L and Balance Sheet lines together: their codes never meet
ROOTS = ("Asset", "Liability", "Equity")
TOTAL_ASSETS, TOTAL_FINANCE = "Total Assets", "Total Equity and Liabilities"
YEAR_PROFIT, UNCLOSED_PROFIT = "Profit for the Year", "Unclosed Prior Profit"
DIFFERENCE, CASH = "Balance Difference", "Cash Line"
UNCLASSIFIED = {
	"Asset": "Unclassified Asset",
	"Liability": "Unclassified Liability",
	"Equity": "Unclassified Equity",
}
# protected line: the type it must have
ROLES = {
	TOTAL_ASSETS: "Total",
	TOTAL_FINANCE: "Total",
	**dict.fromkeys((YEAR_PROFIT, UNCLOSED_PROFIT, DIFFERENCE, *UNCLASSIFIED.values()), "System"),
	CASH: "Mapped",  # optional: the line compared with Cash Management
}
BUILT_IN_ROLES = {
	"BS_TOTAL_ASSETS": TOTAL_ASSETS,
	"BS_TOTAL_FINANCE": TOTAL_FINANCE,
	"BS_YEAR_PROFIT": YEAR_PROFIT,
	"BS_UNCLOSED_PROFIT": UNCLOSED_PROFIT,
	"BS_DIFFERENCE": DIFFERENCE,
	"BS_CASH": CASH,
	**{templates.UNCLASSIFIED[root]: role for root, role in UNCLASSIFIED.items()},
}


def built_in_lines():
	"""The fixed structure of v1 as template lines: same codes, labels, order, totals and signs."""
	out = []
	for code, label, kind, _display, roots in templates.BS_ROWS:
		role = BUILT_IN_ROLES.get(code)
		line_type = {"line": "Mapped", "total": "Total"}.get(kind, "System")
		if role == DIFFERENCE:
			line_type = "System"
		out.append(
			frappe._dict(
				line_code=code,
				line_label=label,
				line_type=line_type,
				system_role=role,
				allowed_account_roots=", ".join(roots) if kind == "line" else None,
				display_sign="Natural",
				formula=" + ".join(p for p, _sign in templates.BS_TOTALS[code])
				if line_type == "Total"
				else None,
				indent=0,
				hide_if_zero=1 if kind == "unclassified" else 0,
				highlight=1 if kind == "total" else 0,
			)
		)
	return out


def problems(lines):
	"""Every reason the lines cannot be activated: [message], each naming the row and line code."""
	from financial_budget.financial_budget.advanced_statements import statement_template as st

	out, by_code = st.read_codes(lines)
	if not by_code:
		return out
	for r in by_code.values():
		where = _("Row {0} ({1})").format(r.idx, r.line_code)
		roots = st.roots_of(r.allowed_account_roots)
		if not r.line_code.startswith(PREFIX):
			out.append(_("{0}: the code of a Balance Sheet line starts with {1}.").format(where, PREFIX))
		if not (r.line_label or "").strip():
			out.append(_("{0}: the Line Label is missing.").format(where))
		if r.line_type not in ("Mapped", "Heading", "Total", "System"):
			out.append(_("{0}: a Balance Sheet has no {1} lines.").format(where, _(r.line_type or "?")))
			continue
		if r.line_type == "Mapped":
			if not roots:
				out.append(_("{0}: a Mapped line needs its Allowed Account Roots.").format(where))
			bad = [x for x in roots if x not in ROOTS]
			if bad:
				out.append(
					_("{0}: {1} cannot be shown in a Balance Sheet; use {2}.").format(
						where, ", ".join(bad), ", ".join(ROOTS)
					)
				)
		elif roots:
			out.append(_("{0}: only Mapped lines take Allowed Account Roots.").format(where))
		if bool((r.formula or "").strip()) != (r.line_type == "Total"):
			out.append(
				_("{0}: a Total needs a Formula.").format(where)
				if r.line_type == "Total"
				else _("{0}: only Total lines take a Formula.").format(where)
			)
		if r.system_role and ROLES.get(r.system_role) != r.line_type:
			out.append(
				_("{0}: {1} does not fit a {2} line here.").format(where, _(r.system_role), _(r.line_type))
			)
		if r.line_type == "System" and not r.system_role:
			out.append(_("{0}: a System line needs its System Role.").format(where))
		if r.display_sign == "Reversed" or r.numerator_line or r.denominator_line or cint(r.detail_only):
			out.append(
				_("{0}: Reversed, ratios and Detail Only are for Profit and Loss templates.").format(where)
			)
		if r.parent_line:
			parent = by_code.get(r.parent_line)
			if not parent or parent.line_type != "Heading" or parent.line_code == r.line_code:
				out.append(_("{0}: Parent Line {1} must be another Heading.").format(where, r.parent_line))
	for role in ROLES:
		found = len([r for r in by_code.values() if r.system_role == role])
		if found > 1 or (not found and role != CASH):
			out.append(_("The template needs exactly one {0} line; it has {1}.").format(_(role), found))
	more, leaves = st.formula_leaves(by_code)
	out += more
	totals = {
		r.system_role: r.line_code for r in by_code.values() if r.system_role in (TOTAL_ASSETS, TOTAL_FINANCE)
	}
	if more or len(totals) < 2 or any(code not in leaves for code in totals.values()):
		return out
	assets, finance = leaves[totals[TOTAL_ASSETS]], leaves[totals[TOTAL_FINANCE]]
	for code, r in by_code.items():
		if r.line_type not in ("Mapped", "System"):
			continue
		sides = (code in assets) + (code in finance)
		if r.system_role == DIFFERENCE:
			if sides:
				out.append(
					_("Row {0} ({1}): the Balance Difference belongs to no total.").format(r.idx, code)
				)
		elif sides != 1:
			out.append(
				_("Row {0} ({1}): the line must reach either {2} or {3}, once; it reaches {4}.").format(
					r.idx,
					code,
					totals[TOTAL_ASSETS],
					totals[TOTAL_FINANCE],
					_("both") if sides else _("neither"),
				)
			)
	return out


class Definition:
	"""A validated Balance Sheet template, as the engine reads it."""

	def __init__(self, name, version, lines):
		from financial_budget.financial_budget.advanced_statements import statement_template as st

		issues = problems(lines)
		if issues:
			frappe.throw(
				_("Template {0} cannot be used:").format(name) + "<br>" + "<br>".join(issues),
				title=_("Invalid template"),
			)
		self.name, self.version, self.hash = name, version, st.definition_hash(st.BS, lines)
		self.rows = []
		for line in lines:
			r = frappe._dict({f: line.get(f) for f in st.FIELDS})
			r.kind = st.ROW_KIND[r.line_type]
			if r.line_type == "System":
				r.kind = {DIFFERENCE: "total"}.get(
					r.system_role, "unclassified" if r.system_role in UNCLASSIFIED.values() else "system"
				)
			r.roots = tuple(st.roots_of(r.allowed_account_roots))
			r.indent, r.hide_if_zero, r.highlight = cint(r.indent), cint(r.hide_if_zero), cint(r.highlight)
			self.rows.append(r)
		self.by_code = {r.line_code: r for r in self.rows}
		self.mappable = {r.line_code: r.roots for r in self.rows if r.line_type == "Mapped"}
		self.role = {r.system_role: r.line_code for r in self.rows if r.system_role}
		self.unclassified = {root: self.role[role] for root, role in UNCLASSIFIED.items()}
		parts = {r.line_code: st.formula_codes(r.formula) for r in self.rows if r.line_type == "Total"}
		_issues, leaves = st.formula_leaves(self.by_code)
		self.credit_side = set(leaves[self.role[TOTAL_FINANCE]])
		self.totals = [(code, [(p, 1) for p in parts[code]]) for code in leaves]
		self.totals.append(
			(self.role[DIFFERENCE], [(self.role[TOTAL_ASSETS], 1), (self.role[TOTAL_FINANCE], -1)])
		)

	def label(self, code):
		r = self.by_code.get(code)
		if not r:
			return templates.label(code)
		if r.arabic_label and (frappe.local.lang or "").startswith("ar"):
			return r.arabic_label
		return _(r.line_label)


_BUILT_IN = {}


def built_in():
	"""The structure of every mapping without a Balance Sheet Template."""
	if "bs" not in _BUILT_IN:
		_BUILT_IN["bs"] = Definition(BUILT_IN, "1", built_in_lines())
	return _BUILT_IN["bs"]


def load(name):
	doc = frappe.get_doc("Financial Statement Template", name)
	return Definition(doc.name, doc.version, doc.lines)


def for_mapping(doc):
	name = doc.get("bs_template") if doc else None
	return load(name) if name else built_in()


def seed():
	"""The built-in structure as an Active template, to copy and change. Idempotent; selected nowhere."""
	if frappe.db.exists("Financial Statement Template", BUILT_IN):
		return
	frappe.get_doc(
		doctype="Financial Statement Template",
		template_name=BUILT_IN,
		statement_type="Balance Sheet",
		version="1",
		status="Active",
		description="The fixed Balance Sheet structure as a template. Duplicate it to add or rename lines.",
		lines=[dict(line) for line in built_in_lines()],
	).insert(ignore_permissions=True)
