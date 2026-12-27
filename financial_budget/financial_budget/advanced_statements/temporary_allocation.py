"""Temporary Cost Center Allocation: a reporting-only split of shared cost centers.

The rules live on the company's Financial Statement Mapping. In the Advanced P&L view "After
Temporary Allocation", P&L amounts of a source cost center are shown on its targets by percentage:
GL rows (Actual, Last Year) by their own posting date, budgets by their days, inside the
allocation dates only. Nothing is posted and no Budget changes. Every split adds up to the amount
it splits, so company totals are the same before and after.

Allocation Scope of a rule: which accounts of the source are shared (all P&L accounts, expenses, income
or one report line of the source's mapping). Any other amount is retained on the source cost center:
original = allocated + retained, for every account, cost center and period.

Transitional: once standard Cost Center Allocation is used, disable it; to remove it, delete this
module, its calls in income_statement and the P&L report, the mapping fields and the Financial
Statement Allocation Rule doctype.
"""

from fractions import Fraction
from itertools import combinations

import frappe
from frappe import _
from frappe.utils import add_days, date_diff, flt, fmt_money, formatdate, getdate

from financial_budget.financial_budget.advanced_statements import readers, statement_template
from financial_budget.financial_budget.budget_periods import allocate

ORIGINAL, ALLOCATED = "Original Cost Centers", "After Temporary Allocation"
FIELDS = ("actual", "plan", "ly")
ALL, EXPENSES, INCOME = "All P&L Accounts", "Expenses Only", "Income Only"
LINES = "Specific Report Lines"  # one rule row per line
SHOWN = 10  # overlaps a message names
ROOTS = {ALL: ("Income", "Expense"), EXPENSES: ("Expense",), INCOME: ("Income",)}


def enabled(doc):
	return bool(doc and doc.get("enable_temporary_allocation") and doc.get("allocation_rules"))


def scope_of(rule):
	"""(Allocation Scope, report line) of a rule. No scope: all P&L accounts, as before scopes existed."""
	return rule.get("allocation_scope") or ALL, rule.get("report_line") or ""


def config(doc):
	"""The allocation part of the mapping hash; None when off, so other mappings keep their hash."""
	if not enabled(doc):
		return None
	return [
		str(doc.allocation_from_date),
		str(doc.allocation_to_date),
		int(doc.allocate_actual or 0),
		int(doc.allocate_budget or 0),
		sorted(
			(r.source_cost_center, r.target_cost_center, flt(r.allocation_percentage))
			+ (scope_of(r) if scope_of(r) != (ALL, "") else ())  # other mappings keep their hash
			for r in doc.allocation_rules
		),
	]


def validate(doc):
	"""Server-side checks of an enabled allocation; a disabled one is kept as history, unchecked."""
	if not doc.get("enable_temporary_allocation"):
		return
	errors = problems(doc)
	if not errors:
		errors = [_conflict_message(c) for c in standard_conflicts(doc)]
	if errors:
		frappe.throw("<br>".join(errors), title=_("Temporary Cost Center Allocation"))
	refuse_given_twice(doc)


def problems(doc):
	"""Configuration errors of the allocation of `doc`, as messages."""
	if not doc.allocation_from_date or not doc.allocation_to_date:
		return [_("Set Allocation From and Allocation To before enabling the temporary allocation.")]
	if getdate(doc.allocation_from_date) > getdate(doc.allocation_to_date):
		return [_("Allocation From must be on or before Allocation To.")]
	if not (doc.allocate_actual or doc.allocate_budget):
		return [_("Select Allocate Actual, Allocate Budget or both.")]
	rules = doc.get("allocation_rules") or []
	if not rules:
		return [_("Add at least one allocation rule.")]
	names = {r.source_cost_center for r in rules} | {r.target_cost_center for r in rules}
	centers = {
		c.name: c
		for c in frappe.get_all(
			"Cost Center",
			filters={"name": ("in", [n for n in names if n] or [""])},
			fields=["name", "company", "is_group", "disabled"],
		)
	}
	definition = statement_template.for_mapping(doc)
	out, pairs, totals = [], {}, {}
	for r in rules:
		row = _("Allocation row {0}").format(r.idx)
		src, tgt = r.source_cost_center, r.target_cost_center
		for cc in (src, tgt):
			c = centers.get(cc)
			if not c or c.company != doc.company:
				out.append(_("{0}: Cost Center {1} does not belong to {2}.").format(row, cc, doc.company))
			elif c.is_group:
				out.append(_("{0}: {1} is a group; use leaf cost centers only.").format(row, cc))
			elif c.disabled:
				out.append(_("{0}: Cost Center {1} is disabled.").format(row, cc))
		if src == tgt:
			out.append(_("{0}: {1} cannot be allocated to itself.").format(row, src))
		pct = flt(r.allocation_percentage, r.precision("allocation_percentage"))
		if not 0 < pct <= 100:
			out.append(_("{0}: the percentage must be more than 0 and at most 100.").format(row))
		scope, line = part = scope_of(r)
		if scope == LINES:
			if line not in definition.mappable:
				out.append(
					_(
						"{0}: Applicable Report Line {1} is not a Mapped line of P&L template {2} (headings, totals and ratios hold no account)."
					).format(row, line or _("(empty)"), definition.name)
				)
		elif scope not in ROOTS:
			out.append(_("{0}: unknown Allocation Scope {1}.").format(row, scope))
		elif line:
			out.append(
				_("{0}: Applicable Report Line is only for the Allocation Scope {1}.").format(row, _(LINES))
			)
		key = (src, tgt, part)
		if key in pairs:
			out.append(
				_("{0}: {1} to {2} is listed twice.").format(row, src, tgt)
				if pairs[key] == pct
				else _(
					"{0}: {1} to {2} is listed twice with conflicting percentages ({3}% and {4}%)."
				).format(row, src, tgt, pairs[key], pct)
			)
		pairs[key] = pct
		totals.setdefault(src, {}).setdefault(part, 0.0)
		totals[src][part] += pct
	precision = rules[0].precision("allocation_percentage")
	for src, parts in sorted(totals.items()):
		for part, total in sorted(parts.items()):
			if flt(total, precision) != 100:
				name = src if part == (ALL, "") else f"{src} ({_scope_text(part, definition)})"
				out.append(
					_("The percentages of {0} total {1}%, not 100%.").format(name, flt(total, precision))
				)
		for one, other in combinations(sorted(parts), 2):
			if one[0] == other[0] == LINES:
				continue  # an account of the source is mapped to one line only
			if _roots(one, definition) & _roots(other, definition):
				out.append(
					_(
						"{0}: the scopes {1} and {2} overlap: the same account would be allocated twice."
					).format(src, _scope_text(one, definition), _scope_text(other, definition))
				)
	cascade = sorted({tgt for _src, tgt, _part in pairs} & set(totals))
	if cascade:
		out.append(
			_("{0}: a target cannot also be a source (no cascading or circular allocation).").format(
				", ".join(cascade)
			)
		)
	return out


def _roots(part, definition):
	"""Account root types a (scope, line) can hold."""
	scope, line = part
	return set(definition.mappable.get(line, ()) if scope == LINES else ROOTS.get(scope, ()))


def _scope_text(part, definition):
	scope, line = part
	return f"{_(scope)}: {definition.label(line)}" if line else _(scope)


def standard_conflicts(doc):
	"""Submitted standard Cost Center Allocations that start by Allocation To and split a source or
	land on one: their GL rows are already split by ERPNext, so splitting them again doubles it."""
	sources = sorted({r.source_cost_center for r in doc.get("allocation_rules") or []})
	if not sources or not doc.allocation_to_date:
		return []
	cca = frappe.qb.DocType("Cost Center Allocation")
	pct = frappe.qb.DocType("Cost Center Allocation Percentage")
	return (
		frappe.qb.from_(cca)
		.left_join(pct)
		.on(pct.parent == cca.name)
		.select(cca.name, cca.main_cost_center, cca.valid_from)
		.distinct()
		.where(
			(cca.docstatus == 1)
			& (cca.company == doc.company)
			& (cca.valid_from <= getdate(doc.allocation_to_date))
			& (cca.main_cost_center.isin(sources) | pct.cost_center.isin(sources))
		)
		.run(as_dict=True)
	)


def _conflict_message(c):
	return _(
		"Cost Center Allocation {0} ({1}, valid from {2}) overlaps the temporary allocation: end the temporary allocation before {2} or remove its source."
	).format(c.name, c.main_cost_center, c.valid_from)


def lock(doc):
	"""One decision at a time about the cost of a company: an Allocation Run of Controlling is approved under the same
	lock, then reads this mapping. It is taken before the row of the mapping, so neither waits for the other for ever."""
	if enabled(doc) and doc.allocate_actual:
		frappe.db.get_value("Company", doc.company, "name", for_update=True)


class NotReadable(Exception):
	"""What another app gave of the same cost is not known. `old`: that version of it cannot say."""

	def __init__(self, message, old=False):
		super().__init__(message)
		self.old = old


def given_by_analysis(doc, from_date=None, to_date=None, mapping=None, locked=False):
	"""The cost these rules share that Controlling gave to somebody already: rows of controlling.allocated.v1.

	It is decided here entry by entry, by the rules as they are in `doc`, saved or not. [] without Controlling, and for
	rules of the plan alone. Raises NotReadable. locked: read what others committed since this transaction began."""
	if not enabled(doc) or not doc.allocate_actual or "controlling" not in frappe.get_installed_apps():
		return []
	start = max(getdate(doc.allocation_from_date), getdate(from_date or doc.allocation_from_date))
	end = min(getdate(doc.allocation_to_date), getdate(to_date or doc.allocation_to_date))
	if start > end:
		return []
	try:
		from controlling.api.allocated_v1 import read_allocated

		rows = read_allocated(
			doc.company, start, end, sorted({r.source_cost_center for r in doc.allocation_rules}), lock=locked
		)
	except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
		raise
	except Exception as e:
		missing = isinstance(e, ImportError) and e.name in ("controlling.api", "controlling.api.allocated_v1")
		if missing:  # installed, and from before it could say (0.13.0)
			raise NotReadable(
				_(
					"This version of Controlling does not say which cost its Allocation Runs already gave, so the same cost may be divided in both apps. Compare them, or update Controlling."
				),
				old=True,
			) from e
		frappe.log_error(title="financial_budget: Allocation Runs of Controlling not readable")
		raise NotReadable(
			_("Which cost Controlling already gave could not be read ({0}).").format(type(e).__name__)
		) from e
	if not rows:
		return []
	state = state_of(doc, mapping)
	return [row for row in rows if targets_of(state, row["account"], row["cost_center"])]


def refuse_given_twice(doc):
	"""The rules may not start to share a cost that a run of Controlling, or its link to a sale, already gave.

	What overlapped before this check existed does not keep the accountant from correcting other rules: it is said."""
	lock(doc)
	try:
		rows = given_by_analysis(doc, locked=True)
	except NotReadable as e:
		if e.old:
			frappe.msgprint(str(e), title=_("Double allocation"), indicator="orange")
			return
		frappe.throw(
			str(e) + " " + _("The temporary allocation is not enabled until it can be."),
			title=_("Double allocation"),
		)
	if not rows:
		return
	before = doc.get_doc_before_save()
	known = set()
	if enabled(before) and before.allocate_actual:
		known = {_identity(row) for row in given_by_analysis(before, locked=True)}
	new = [row for row in rows if _identity(row) not in known]
	message = given_message(new or rows)
	if new:
		frappe.throw(message, title=_("Double allocation"))
	frappe.msgprint(message, title=_("Double allocation"), indicator="orange")


def _identity(row):
	return row["kind"], row["reference"], row["account"], row["cost_center"], str(row["posting_date"])


def given_message(rows):
	"""Which documents gave the cost, from where, when and how much. A document the user may not read has no name."""
	found = {}
	for row in rows:
		key = row["kind"], row["document"] or "", row["cost_center"]
		one = found.setdefault(
			key, frappe._dict(first=row["posting_date"], last=row["posting_date"], amount=0)
		)
		one.first, one.last = min(one.first, row["posting_date"]), max(one.last, row["posting_date"])
		one.amount += flt(row["amount"])
		one.told = row["amount"] is not None
	currency = frappe.get_cached_value("Company", rows[0]["company"], "default_currency")
	lines = [
		_("{0} {1}: {2} of {3}, {4} to {5}").format(
			_(kind),
			document or _("(you may not read it)"),
			fmt_money(one.amount, currency=currency) if one.told else _("part of the cost"),
			center,
			formatdate(one.first),
			formatdate(one.last),
		)
		for (kind, document, center), one in sorted(found.items())
	]
	if len(lines) > SHOWN:
		lines[SHOWN:] = [_("{0} more").format(len(lines) - SHOWN)]
	return "<br>".join(
		[
			_(
				"Controlling already gave part of the cost that these rules share, or retains it on purpose, so two decisions would stand on it:"
			),
			*lines,
			_(
				"Reverse the run, delete the link or release the retained cost, or leave this cost center, its accounts or these dates out of the temporary allocation."
			),
		]
	)


def state_of(doc, mapping=None):
	"""What targets_of needs: the rules by source and scope, and the mapping that knows the line of an account."""
	from financial_budget.financial_budget.advanced_statements.mapping import Mapping

	rules = {}
	for r in sorted(doc.allocation_rules, key=lambda r: r.idx or 0):
		rules.setdefault(r.source_cost_center, {}).setdefault(scope_of(r), []).append(
			(r.target_cost_center, flt(r.allocation_percentage))
		)
	return frappe._dict(rules=rules, mapping=mapping or Mapping(doc.company, doc=doc))


def prepare(s, view, notes, mapping, periods=()):
	"""The allocation of slice `s` for this report, or None for the original cost centers. `mapping`
	tells which accounts of a source its rules share (root type, report line).

	Refused (the original view still works) when standard allocation overlaps it, or when the user
	may not read a source cost center: its share cannot be computed without reading all of it. Refused as well when
	Controlling gave some of that cost already, in one of the `periods` [(from, to)] the report reads."""
	from financial_budget.financial_budget.advanced_statements.mapping import get_mapping_doc

	doc = get_mapping_doc(s.company)
	if not enabled(doc):
		if view == ALLOCATED:
			notes.append(
				_("Temporary Allocation: not configured for {0}; original cost centers.").format(s.company)
			)
		return None
	period = _("{0} to {1}").format(doc.allocation_from_date, doc.allocation_to_date)
	if view != ALLOCATED:
		notes.append(
			_("Temporary Allocation: Inactive in this view ({0} is configured for {1}).").format(
				s.company, period
			)
		)
		return None
	errors = problems(doc)  # e.g. a cost center disabled after saving: no allocated figures
	if errors:
		frappe.throw(
			"<br>".join(errors) + "<br>" + _("Correct the allocation rules, or use Original Cost Centers."),
			title=_("Temporary Cost Center Allocation"),
		)
	conflicts = standard_conflicts(doc)
	if conflicts:
		frappe.throw("<br>".join(_conflict_message(c) for c in conflicts), title=_("Double allocation"))
	try:
		given = [row for start, end in periods for row in given_by_analysis(doc, start, end, mapping)]
	except NotReadable as e:
		if not e.old:
			frappe.throw(str(e) + " " + _("Use Original Cost Centers."), title=_("Double allocation"))
		notes.append(str(e))
		given = []
	if given:
		frappe.throw(
			given_message(given) + "<br>" + _("Use Original Cost Centers."), title=_("Double allocation")
		)
	rules = state_of(doc, mapping).rules
	allowed = readers.restricted_cost_centers(s.company)
	hidden = sorted(set(rules) - allowed) if allowed is not None else []
	if hidden:
		frappe.throw(
			_(
				"The view After Temporary Allocation needs access to the shared cost centers {0} of {1}; use Original Cost Centers."
			).format(", ".join(hidden), s.company),
			frappe.PermissionError,
		)
	return frappe._dict(
		company=s.company,
		from_date=getdate(doc.allocation_from_date),
		to_date=getdate(doc.allocation_to_date),
		period=period,
		actual=bool(doc.allocate_actual),
		budget=bool(doc.allocate_budget),
		rules=rules,  # source -> {(scope, line): [(target, percentage)]}
		mapping=mapping,
		basis=doc.get("allocation_mapping_basis") or "Target",
		precision=frappe.get_precision("GL Entry", "debit") or 2,
		sources=set(),
		moved=dict.fromkeys(FIELDS, 0.0),
		before=dict.fromkeys(FIELDS, 0.0),
		after=dict.fromkeys(FIELDS, 0.0),
		original=dict.fromkeys(FIELDS, 0.0),  # of the source cost centers: = allocated + retained
		allocated=dict.fromkeys(FIELDS, 0.0),
		retained=dict.fromkeys(FIELDS, 0.0),
	)


def targets_of(a, account, cost_center):
	"""[(target, percentage)] that share `account` of `cost_center`; None when it is retained there.

	Decided by the account's root type or by its report line on the source cost center, never by the
	sign of an amount. Validation keeps the scopes of one source apart: at most one applies."""
	for (scope, line), targets in a.rules.get(cost_center, {}).items():
		if scope == LINES:
			if a.mapping.resolve(account, cost_center).code == line:
				return targets
		elif a.mapping.accounts[account].root_type in ROOTS[scope]:
			return targets
	return None


def split(amount, targets, precision):
	"""[(target, share, percentage)] in target order, adding up to `amount` exactly.

	Largest remainder in currency units: each target gets the floor of its exact quota, the units
	left go to the largest remainders (ties: target name), so the rule order never matters and every
	share has the sign of `amount`. An amount finer than the currency (a budget day share) keeps that
	fraction on the largest share."""
	scale = 10**precision
	units = round(flt(amount, precision) * scale)
	total = sum(Fraction(str(pct)) for _t, pct in targets)
	quota = {t: abs(units) * Fraction(str(pct)) / total for t, pct in targets}
	got = {t: int(q) for t, q in quota.items()}
	for t in sorted(quota, key=lambda t: (got[t] - quota[t], t))[: abs(units) - sum(got.values())]:
		got[t] += 1
	shares = {t: (1 if units >= 0 else -1) * got[t] / scale for t in got}
	rest = amount - units / scale
	if abs(rest) > 1e-12:
		largest = max(sorted(shares), key=lambda t: abs(shares[t]))
		shares[largest] += rest
	return [(t, shares[t], pct) for t, pct in sorted(targets)]


def _tally(a, field, source, before, parts, sign=1):
	"""Count what was split and both sides of the reconciliation: what was read, what is reported.
	sign turns a budget amount into a profit contribution, like Actual."""
	a.before[field] += sign * before
	a.after[field] += sign * sum(amount for _cc, amount, _via in parts)
	moved = sum(amount for _cc, amount, via in parts if via)
	if source in a.rules:
		a.original[field] += sign * before
		a.allocated[field] += sign * moved
		a.retained[field] += sign * sum(amount for _cc, amount, via in parts if not via)
	if moved:
		a.sources.add(source)
		a.moved[field] += abs(moved)


def allocate_rows(rows, a, keep_date, field):
	"""GL rows {(account, cc, posting date): amount} -> ({(account, cc, [date,] via): amount},
	{key: source amount}). via = (source cost center, percentage) for a share, else None.
	Each row is decided by its own posting date, so a range across Allocation To is split exactly."""
	out, source = {}, {}
	for (account, cc, day), amount in rows.items():
		inside = a.actual and a.from_date <= getdate(day) <= a.to_date
		targets = targets_of(a, account, cc) if inside else None
		if targets:
			parts = [(t, share, (cc, pct)) for t, share, pct in split(amount, targets, a.precision)]
		else:
			parts = [(cc, amount, None)]
		_tally(a, field, cc, amount, parts)
		for target, share, via in parts:
			key = (account, target, *((day,) if keep_date else ()), via)
			out[key] = out.get(key, 0.0) + share
			if via:
				source[key] = source.get(key, 0.0) + amount
	return out, source


def budget_parts(segments, start, end, account, cost_center, a, sign=1):
	"""[(cost center, amount, via)] of one budget row's amount in [start, end] (budget sign). The
	account decides whether the source's rules share it, exactly as for Actual.

	Each month segment is split once: its days inside the allocation dates go to the targets, the
	others stay on the cost center. A month, a quarter and the year to date therefore add the same
	shares, and the parts always add up to the row."""
	total = allocate(segments, start, end)
	targets = targets_of(a, account, cost_center) if a.budget else None
	if not targets:
		_tally(a, "plan", cost_center, total, [(cost_center, total, None)], sign)
		return [(cost_center, total, None)]
	kept, shared = [], {}
	for s, e, amount in segments:
		lo, hi = max(getdate(s), a.from_date), min(getdate(e), a.to_date)
		if lo > hi:
			kept.append((s, e, amount))
			continue
		days = date_diff(e, s) + 1
		if lo > getdate(s):
			kept.append((s, add_days(lo, -1), amount * date_diff(lo, s) / days))
		if hi < getdate(e):
			kept.append((add_days(hi, 1), e, amount * date_diff(e, hi) / days))
		inside = amount * (date_diff(hi, lo) + 1) / days
		for t, share, pct in split(inside, targets, a.precision):
			shared.setdefault((t, pct), []).append((lo, hi, share))
	start, end = getdate(start), getdate(end)

	def meets(pieces):  # budget days in the range: a zero budget there is a plan of 0, no days is no plan
		return any(getdate(lo) <= end and getdate(hi) >= start for lo, hi, _amount in pieces)

	parts = [(cost_center, allocate(kept, start, end), None)] if meets(kept) else []
	parts += [
		(t, allocate(pieces, start, end), (cost_center, pct))
		for (t, pct), pieces in shared.items()
		if meets(pieces)
	]
	_tally(a, "plan", cost_center, total, parts, sign)
	return parts


def retained_ranges(start, end, a):
	"""The parts of [start, end] outside the allocation dates, where a source keeps its own entries."""
	start, end = getdate(start), getdate(end)
	out = []
	if start < a.from_date:
		out.append((start, min(end, add_days(a.from_date, -1))))
	if end > a.to_date:
		out.append((max(start, add_days(a.to_date, 1)), end))
	return out


def difference(a, field):
	"""Reconciliation difference of the source cost centers: original - allocated - retained."""
	return flt(a.original[field] - a.allocated[field] - a.retained[field], a.precision)


def note(a, s, currency):
	"""Report notes: what was split, and the reconciliation of what was read with what is reported,
	before the scope. Refused when they differ at the currency precision."""
	money = lambda v: fmt_money(v, currency=currency)  # noqa: E731
	labels = (("actual", _("Actual")), ("plan", _("Plan")), ("ly", _("Last Year")))
	wrong = [label for k, label in labels if flt(a.before[k] - a.after[k], a.precision) or difference(a, k)]
	if wrong:
		frappe.throw(
			_(
				"Temporary Allocation of {0} does not reconcile for {1}; the allocated view is refused."
			).format(a.company, ", ".join(wrong))
		)
	# the GL is read for every cost center unless the user is restricted; budgets for the scope
	# and the sources of its targets only
	whole = _("all cost centers of {0}").format(a.company)
	part = _("the cost centers read for this report")
	read = {"actual": whole if not s.restricted else part, "ly": whole if not s.restricted else part}
	read["plan"] = whole if s.cost_centers is None else part
	totals = "; ".join(
		_("{0} {1} before and after ({2})").format(label, money(a.before[k]), read[k])
		for k, label in labels
		if a.before[k] or a.moved[k]
	)
	moved = "; ".join(f"{label} {money(a.moved[k])}" for k, label in labels if a.moved[k])
	basis = (
		[
			_(
				"Temporary Allocation: shares are classified by the mapping rules of their source cost center (Allocation Mapping Basis: Source); each share is still shown on its target."
			)
		]
		if a.basis == "Source"
		else []
	)
	scopes = {}
	for parts in a.rules.values():
		for part in parts:
			scopes[part] = scopes.get(part, 0) + 1
	if set(scopes) != {(ALL, "")}:
		basis.append(
			_(
				"Temporary Allocation scope: {0}. Amounts outside the scope of their source cost center are retained on it, not allocated."
			).format(
				"; ".join(
					_("{0} ({1} source cost center(s))").format(_scope_text(part, a.mapping.definition), n)
					for part, n in sorted(scopes.items())
				)
			)
		)
	split = "; ".join(
		_("{0} original {1} = allocated {2} + retained {3}, difference {4}").format(
			label, *(money(v) for v in (a.original[k], a.allocated[k], a.retained[k], difference(a, k)))
		)
		for k, label in labels
		if a.allocated[k] or a.retained[k]
	)
	return [
		*basis,
		_(
			"Temporary Allocation: Active for {0}, {1} ({2}); {3} source cost center(s) allocated; amount moved: {4}. Shares are reporting allocations, not posted entries."
		).format(
			a.company,
			a.period,
			", ".join(t for on, t in ((a.actual, _("Actual and Last Year")), (a.budget, _("Budget"))) if on),
			len(a.sources),
			moved or money(0),
		),
		_("Temporary Allocation reconciliation, before the scope: {0}.").format(totals or money(0)),
		*([_("Source cost centers, as profit contribution: {0}.").format(split)] if split else []),
	]
