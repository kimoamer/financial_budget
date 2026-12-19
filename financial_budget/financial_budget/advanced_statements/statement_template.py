"""Financial Statement Template: the P&L structure as configuration (lines, formulas, ratios).

A template only describes presentation. Amounts stay profit contributions (credit - debit for actual,
signed plan for budget); a Total adds the contributions of the lines it names, so a cost is never
subtracted twice. Display Sign changes the shown value only.

Accounting integrity does not depend on the formulas: validation requires the Net Result line to
include every mapped and unclassified line exactly once, and the report checks it against the sum of
every amount it read (see income_statement).
"""

import hashlib
import json
import re

import frappe
from frappe import _
from frappe.utils import cint

from financial_budget.financial_budget.advanced_statements import balance_template, templates

LEGACY = "Manufacturing v1"
IDENTITY = ("template_name", "statement_type", "version", "based_on")  # fixed once published
PL, BS = "Profit and Loss", "Balance Sheet"
MAPPED, HEADING, TOTAL, RATIO, SYSTEM = "Mapped", "Heading", "Total", "Ratio", "System"
NET_RESULT, UNCL_INCOME, UNCL_EXPENSE = "Net Result", "Unclassified Income", "Unclassified Expense"
PL_ROOTS = ("Income", "Expense")
AMOUNT_TYPES = (MAPPED, TOTAL, SYSTEM)
ROW_KIND = {MAPPED: "line", TOTAL: "total", SYSTEM: "unclassified", HEADING: "heading", RATIO: "ratio"}
CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,59}$")
FIELDS = (  # the definition: what the hash covers and what an import file may set
	"line_code",
	"line_label",
	"arabic_label",
	"line_type",
	"system_role",
	"parent_line",
	"allowed_account_roots",
	"display_sign",
	"formula",
	"numerator_line",
	"denominator_line",
	"ratio_label",
	"indent",
	"hide_if_zero",
	"highlight",
	"detail_only",
)
# hashed only when set, so every definition without them keeps its hash
OPTIONAL = ("detail_only",)
# prepared reports built on a mapping or template that changed are not offered again
REPORTS = ("Advanced Profit and Loss", "Advanced Balance Sheet", "Financial Statement Policy Impact")


def roots_of(value):
	return [r.strip() for r in (value or "").replace("\n", ",").split(",") if r.strip()]


def formula_codes(value):
	"""Line codes of a formula: codes joined by '+'. None when the text is anything else."""
	text = (value or "").strip()
	if not text:
		return []
	parts = [p.strip() for p in text.lstrip("+").split("+")]
	return parts if all(CODE.match(p) for p in parts) else None


def definition_hash(statement_type, lines):
	payload = [statement_type] + [
		[str(line.get(f) or "") for f in FIELDS if f not in OPTIONAL]
		+ [f"{f}={cint(line.get(f))}" for f in OPTIONAL if cint(line.get(f))]
		for line in lines
	]
	return hashlib.sha256(json.dumps(payload).encode()).hexdigest()[:16]


def legacy_lines():
	"""Manufacturing v1 as template lines, from the fixed v1 definitions (labels, signs, formulas,
	ratios and order unchanged)."""
	ratio = {num: (text, den) for text, num, den in templates.PL_RATIOS}
	out = []
	for code, label, kind, display, roots in templates.PL_ROWS:
		role = None
		if kind == "unclassified":
			role = UNCL_INCOME if roots == ("Income",) else UNCL_EXPENSE
		elif code == "NET_PROFIT":
			role = NET_RESULT
		text, den = ratio.get(code, (None, None))
		out.append(
			frappe._dict(
				line_code=code,
				line_label=label,
				line_type={"line": MAPPED, "total": TOTAL, "unclassified": SYSTEM}[kind],
				system_role=role,
				allowed_account_roots=", ".join(roots) if kind == "line" else None,
				display_sign="Natural" if display > 0 else "Reversed",
				formula=" + ".join(templates.PL_TOTALS[code]) if kind == "total" else None,
				denominator_line=den,
				ratio_label=text,
				indent=0,
				hide_if_zero=1 if kind == "unclassified" else 0,
				highlight=1 if kind == "total" else 0,
			)
		)
	return out


def read_codes(lines):
	"""([problem], {line code: row}) of the rows whose code is usable."""
	out, by_code = [], {}
	rows = [
		frappe._dict({f: line.get(f) for f in FIELDS}, idx=line.get("idx") or i + 1)
		for i, line in enumerate(lines)
	]
	if not rows:
		return [_("Add the statement lines.")], {}
	for r in rows:
		where = _("Row {0} ({1})").format(r.idx, r.line_code or _("no code"))
		if not r.line_code or not CODE.match(r.line_code):
			out.append(
				_("{0}: the Line Code must be capitals, digits and _ and start with a letter.").format(where)
			)
		elif r.line_code in by_code:
			out.append(_("{0}: duplicate Line Code; also row {1}.").format(where, by_code[r.line_code].idx))
		else:
			by_code[r.line_code] = r
	return out, by_code


def problems(statement_type, lines):
	"""Every reason the lines cannot be activated: [message], each naming the row and line code."""
	if statement_type == BS:
		return balance_template.problems(lines)
	out, by_code = read_codes(lines)
	if not by_code:
		return out
	for r in by_code.values():
		if r.line_code in {c for c, *_x in templates.BS_ROWS}:
			where = _("Row {0} ({1})").format(r.idx, r.line_code)
			out.append(_("{0}: the code is reserved for the Balance Sheet.").format(where))
	for r in by_code.values():
		where = _("Row {0} ({1})").format(r.idx, r.line_code)
		roots = roots_of(r.allowed_account_roots)
		if not (r.line_label or "").strip():
			out.append(_("{0}: the Line Label is missing.").format(where))
		if r.line_type not in (MAPPED, HEADING, TOTAL, RATIO, SYSTEM):
			out.append(_("{0}: unknown Line Type {1}.").format(where, r.line_type))
			continue
		if r.display_sign not in ("Natural", "Reversed") and r.line_type in AMOUNT_TYPES:
			out.append(_("{0}: Display Sign must be Natural or Reversed.").format(where))
		if r.line_type == MAPPED:
			if not roots:
				out.append(_("{0}: a Mapped line needs its Allowed Account Roots.").format(where))
			bad = [x for x in roots if x not in PL_ROOTS]
			if bad:
				out.append(
					_("{0}: {1} cannot be shown in a P&L; use {2}.").format(
						where, ", ".join(bad), ", ".join(PL_ROOTS)
					)
				)
		elif roots:
			out.append(_("{0}: only Mapped lines take Allowed Account Roots.").format(where))
		if cint(r.detail_only) and r.line_type != MAPPED:  # totals, system and net rows stay shown
			out.append(_("{0}: only a Mapped line can be Detail Only.").format(where))
		if r.line_type == TOTAL and not (r.formula or "").strip():
			out.append(_("{0}: a Total needs a Formula.").format(where))
		if r.line_type != TOTAL and (r.formula or "").strip():
			out.append(_("{0}: only Total lines take a Formula.").format(where))
		if r.line_type == SYSTEM and r.system_role not in (UNCL_INCOME, UNCL_EXPENSE):
			out.append(_("{0}: a System line is Unclassified Income or Unclassified Expense.").format(where))
		if r.system_role == NET_RESULT and r.line_type != TOTAL:
			out.append(_("{0}: the Net Result is a Total.").format(where))
		if r.system_role and r.system_role not in (NET_RESULT, UNCL_INCOME, UNCL_EXPENSE):
			out.append(_("{0}: {1} is for Balance Sheet templates.").format(where, _(r.system_role)))
		if r.system_role in (UNCL_INCOME, UNCL_EXPENSE) and r.line_type != SYSTEM:
			out.append(_("{0}: {1} is a System line.").format(where, _(r.system_role)))
		if r.parent_line:
			parent = by_code.get(r.parent_line)
			if not parent or parent.line_type != HEADING or parent.line_code == r.line_code:
				out.append(_("{0}: Parent Line {1} must be another Heading.").format(where, r.parent_line))
		refs = [("Denominator Line", r.denominator_line)]
		if r.line_type == RATIO:
			refs.append(("Numerator Line", r.numerator_line))
			if not r.numerator_line or not r.denominator_line:
				out.append(_("{0}: a Ratio needs a Numerator Line and a Denominator Line.").format(where))
			elif r.numerator_line == r.denominator_line:
				out.append(_("{0}: the numerator and the denominator are the same line.").format(where))
		elif r.numerator_line:
			out.append(_("{0}: only Ratio lines take a Numerator Line.").format(where))
		if r.line_type == HEADING and r.denominator_line:
			out.append(_("{0}: a Heading has no ratio.").format(where))
		for field, code in refs:
			if not code:
				continue
			target = by_code.get(code)
			if not target or target.line_type not in AMOUNT_TYPES:
				out.append(
					_("{0}: {1} {2} is not a line with amounts in this template.").format(
						where, _(field), code
					)
				)
			elif code == r.line_code:
				out.append(_("{0}: {1} refers to the line itself.").format(where, _(field)))
	for role in (NET_RESULT, UNCL_INCOME, UNCL_EXPENSE):
		found = [r for r in by_code.values() if r.system_role == role]
		if len(found) != 1:
			out.append(_("The template needs exactly one {0} line; it has {1}.").format(_(role), len(found)))
	more, leaves = formula_leaves(by_code)
	out += more
	net = [r for r in by_code.values() if r.system_role == NET_RESULT]
	if net and net[0].line_code in leaves:
		got = leaves[net[0].line_code]
		missing = [c for c, r in by_code.items() if r.line_type in (MAPPED, SYSTEM) and c not in got]
		if missing:
			out.append(
				_("Row {0} ({1}): the Net Result leaves out {2}; every amount must reach it once.").format(
					net[0].idx, net[0].line_code, ", ".join(missing)
				)
			)
	return out


def formula_leaves(by_code):
	"""([problem], {total: {mapped or system line: times counted}}), totals in dependency order."""
	out = []
	parts = {}
	for r in by_code.values():
		if r.line_type != TOTAL or not (r.formula or "").strip():
			continue
		where = _("Row {0} ({1})").format(r.idx, r.line_code)
		codes = formula_codes(r.formula)
		if codes is None:
			out.append(
				_(
					"{0}: the Formula must be line codes joined by +; amounts already carry their sign (a cost is negative)."
				).format(where)
			)
			continue
		if r.line_code in codes:
			out.append(_("{0}: the Formula refers to the line itself.").format(where))
			continue
		bad = [c for c in codes if c not in by_code or by_code[c].line_type not in AMOUNT_TYPES]
		if bad:
			out.append(
				_("{0}: the Formula refers to {1}, which is not a line with amounts.").format(
					where, ", ".join(bad)
				)
			)
			continue
		twice = sorted({c for c in codes if codes.count(c) > 1})
		if twice:
			out.append(_("{0}: the Formula names {1} more than once.").format(where, ", ".join(twice)))
			continue
		parts[r.line_code] = codes
	order, cycle = _order(parts)
	if cycle:
		return [*out, _("Circular formulas: {0}.").format(" → ".join(cycle))], {}
	leaves = {}
	for code in order:  # how many times each mapped/system line is counted in each total
		count = {}
		for p in parts[code]:
			for leaf, n in (leaves[p] if p in parts else {p: 1}).items():
				count[leaf] = count.get(leaf, 0) + n
		leaves[code] = count
		twice = sorted(k for k, n in count.items() if n > 1)
		if twice:
			out.append(
				_("Row {0} ({1}): {2} is counted more than once in this total.").format(
					by_code[code].idx, code, ", ".join(twice)
				)
			)
	return out, leaves


def _order(parts):
	"""Totals in dependency order (a total after the totals it uses), else the cycle found."""
	order, state = [], {}

	def visit(code, path):
		if state.get(code) == "done":
			return None
		if state.get(code) == "open":
			return [*path[path.index(code) :], code]
		state[code] = "open"
		for p in parts.get(code, ()):
			if p in parts and (cycle := visit(p, [*path, code])):
				return cycle
		state[code] = "done"
		order.append(code)
		return None

	for code in parts:
		if cycle := visit(code, []):
			return [], cycle
	return order, None


class Definition:
	"""A validated P&L template, as the engine reads it."""

	def __init__(self, name, version, lines, statement_type=PL):
		issues = problems(statement_type, lines)
		if issues:
			frappe.throw(
				_("Template {0} cannot be used:").format(name) + "<br>" + "<br>".join(issues),
				title=_("Invalid template"),
			)
		self.name, self.version = name, version
		self.hash = definition_hash(statement_type, lines)
		self.rows = []
		for line in lines:
			r = frappe._dict({f: line.get(f) for f in FIELDS})
			r.kind = ROW_KIND[r.line_type]
			r.display = -1 if r.display_sign == "Reversed" else 1
			r.roots = tuple(roots_of(r.allowed_account_roots))
			r.indent, r.hide_if_zero, r.highlight = cint(r.indent), cint(r.hide_if_zero), cint(r.highlight)
			r.detail_only = cint(r.detail_only)
			self.rows.append(r)
		self.by_code = {r.line_code: r for r in self.rows}
		parts = {r.line_code: formula_codes(r.formula) for r in self.rows if r.line_type == TOTAL}
		self.totals = [(code, parts[code]) for code in _order(parts)[0]]
		self.amount_codes = [r.line_code for r in self.rows if r.line_type in AMOUNT_TYPES]
		self.mappable = {r.line_code: r.roots for r in self.rows if r.line_type == MAPPED}
		role = {r.system_role: r.line_code for r in self.rows if r.system_role}
		self.net = role[NET_RESULT]
		self.unclassified = {"Income": role[UNCL_INCOME], "Expense": role[UNCL_EXPENSE]}
		uncl = set(self.unclassified.values())
		leaves = {}
		for code, codes in self.totals:
			leaves[code] = set().union(*(leaves.get(p, {p}) for p in codes))
		# subtotals an unclassified amount would belong to: not verified while one exists
		self.margins = {code for code, got in leaves.items() if not got & uncl}

	@property
	def identity(self):
		return (self.name, self.hash)

	def label(self, code):
		r = self.by_code.get(code)
		if not r:
			return templates.label(code)
		if r.arabic_label and (frappe.local.lang or "").startswith("ar"):
			return r.arabic_label
		return _(r.line_label)


_LEGACY = {}


def legacy():
	"""The built-in Manufacturing v1: used by a mapping without a P&L Template."""
	if "pl" not in _LEGACY:
		_LEGACY["pl"] = Definition(LEGACY, "1", legacy_lines())
	return _LEGACY["pl"]


def load(name):
	doc = frappe.get_doc("Financial Statement Template", name)
	return Definition(doc.name, doc.version, doc.lines, doc.statement_type)


def for_mapping(doc):
	"""The P&L definition of a mapping: its P&L Template, else the built-in Manufacturing v1."""
	name = doc.get("pl_template") if doc else None
	return load(name) if name else legacy()


def report_companies(filters):
	"""Companies a prepared report's filters cover (company and scope), or None when unknown."""
	try:
		f = json.loads(filters) if isinstance(filters, str) else (filters or {})
		out = {f["company"]} if f.get("company") else set()
		scope = f.get("scope")
		if scope:
			scope = json.loads(scope) if isinstance(scope, str) else scope
			out |= {e["company"] for e in scope if e.get("company")}
		return out or None
	except (TypeError, ValueError, KeyError, AttributeError):
		return None


def expire_prepared_reports(reason, company=None):
	"""Completed prepared reports are matched on their filters only: after a configuration change
	they would be shown again with the old structure. Those covering `company` (or whose companies
	cannot be read) are kept, marked as outdated; other companies' reports are not touched."""
	# a locking read: it sees a result published since this transaction started
	for name, filters in frappe.db.sql(
		"""select name, filters from `tabPrepared Report`
		where report_name in %s and status = 'Completed' for update""",
		(REPORTS,),
	):
		covered = report_companies(filters)
		if company is None or covered is None or company in covered:
			frappe.db.set_value(
				"Prepared Report", name, {"status": "Error", "error_message": reason}, update_modified=False
			)


def record_configuration(company, stored_hash):
	"""The mapping configuration a report read, checked again before a prepared result is published."""
	used = frappe.flags.fb_statement_config or {}
	used[company] = stored_hash
	frappe.flags.fb_statement_config = used


def guard_prepared_report(doc, method=None):
	"""Prepared Report validate: a result is published (Completed) only if no mapping and no cost
	center hierarchy it read changed while it ran. The job reads from one snapshot, so the current
	values are read with a locking read: a change saved first is seen here; one saved after waits
	for this commit, then expires it (mapping save, or the Cost Center hooks)."""
	from financial_budget.financial_budget.advanced_statements import scope

	used = frappe.flags.fb_statement_config or {}
	trees = frappe.flags.fb_cost_center_trees or {}  # cost center hierarchies the run expanded
	if doc.report_name not in REPORTS or doc.status != "Completed" or not (used or trees):
		return
	covered = report_companies(doc.filters) or set(used) | set(trees)
	changed = sorted(
		company
		for company, stored in used.items()
		if company in covered
		and frappe.db.get_value(
			"Financial Statement Mapping", {"company": company}, "config_hash", for_update=True
		)
		!= stored
	)
	moved = sorted(
		company
		for company, stored in trees.items()
		if company in covered and scope.current_hierarchy(company) != stored
	)
	reasons = []
	if changed:
		reasons.append(
			_(
				"Outdated: the statement configuration of {0} changed while the report was running. Run it again."
			).format(", ".join(changed))
		)
	if moved:
		reasons.append(
			_(
				"Outdated: the cost centers of {0} were added, moved, renamed or disabled while the report was running. Run it again."
			).format(", ".join(moved))
		)
	if reasons:
		doc.status = "Error"
		doc.error_message = " ".join(reasons)


def seed_manufacturing():
	"""Create the Manufacturing v1 template (Active) from the fixed v1 definitions. Idempotent: an
	existing template of that name is never changed."""
	if frappe.db.exists("Financial Statement Template", LEGACY):
		return frappe.get_doc("Financial Statement Template", LEGACY)
	doc = frappe.get_doc(
		doctype="Financial Statement Template",
		template_name=LEGACY,
		statement_type=PL,
		version="1",
		status="Active",
		description="Manufacturing statement of v1, created from the fixed definitions it replaces.",
		lines=[dict(line) for line in legacy_lines()],
	)
	doc.insert(ignore_permissions=True)
	return doc
