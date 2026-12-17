"""Temporary Cost Center Allocation: a reporting-only split of shared cost centers.

The rules live on the company's Financial Statement Mapping. In the Advanced P&L view "After
Temporary Allocation", P&L amounts of a source cost center are shown on its targets by percentage:
GL rows (Actual, Last Year) by their own posting date, budgets by their days, inside the
allocation dates only. Nothing is posted and no Budget changes. Every split adds up to the amount
it splits, so company totals are the same before and after.

Transitional: once standard Cost Center Allocation is used, disable it; to remove it, delete this
module, its calls in income_statement and the P&L report, the mapping fields and the Financial
Statement Allocation Rule doctype.
"""

from fractions import Fraction

import frappe
from frappe import _
from frappe.utils import add_days, date_diff, flt, fmt_money, getdate

from financial_budget.financial_budget.advanced_statements import readers
from financial_budget.financial_budget.budget_periods import allocate

ORIGINAL, ALLOCATED = "Original Cost Centers", "After Temporary Allocation"
FIELDS = ("actual", "plan", "ly")


def enabled(doc):
	return bool(doc and doc.get("enable_temporary_allocation") and doc.get("allocation_rules"))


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
	out, pairs, totals = [], set(), {}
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
		if (src, tgt) in pairs:
			out.append(_("{0}: {1} to {2} is listed twice.").format(row, src, tgt))
		pairs.add((src, tgt))
		totals[src] = totals.get(src, 0.0) + pct
	precision = rules[0].precision("allocation_percentage")
	for src, total in sorted(totals.items()):
		if flt(total, precision) != 100:
			out.append(_("The percentages of {0} total {1}%, not 100%.").format(src, flt(total, precision)))
	cascade = sorted({t for _s, t in pairs} & set(totals))
	if cascade:
		out.append(
			_("{0}: a target cannot also be a source (no cascading or circular allocation).").format(
				", ".join(cascade)
			)
		)
	return out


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


def prepare(s, view, notes):
	"""The allocation of slice `s` for this report, or None for the original cost centers.

	Refused (the original view still works) when standard allocation overlaps it, or when the user
	may not read a source cost center: its share cannot be computed without reading all of it."""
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
	rules = {}
	for r in sorted(doc.allocation_rules, key=lambda r: r.idx):
		rules.setdefault(r.source_cost_center, []).append(
			(r.target_cost_center, flt(r.allocation_percentage))
		)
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
		rules=rules,
		basis=doc.get("allocation_mapping_basis") or "Target",
		precision=frappe.get_precision("GL Entry", "debit") or 2,
		sources=set(),
		moved=dict.fromkeys(FIELDS, 0.0),
		before=dict.fromkeys(FIELDS, 0.0),
		after=dict.fromkeys(FIELDS, 0.0),
	)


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
	if moved:
		a.sources.add(source)
		a.moved[field] += abs(moved)


def allocate_rows(rows, a, keep_date, field):
	"""GL rows {(account, cc, posting date): amount} -> ({(account, cc, [date,] via): amount},
	{key: source amount}). via = (source cost center, percentage) for a share, else None.
	Each row is decided by its own posting date, so a range across Allocation To is split exactly."""
	rules = a.rules if a.actual else {}
	out, source = {}, {}
	for (account, cc, day), amount in rows.items():
		targets = rules.get(cc) if a.from_date <= getdate(day) <= a.to_date else None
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


def budget_parts(segments, start, end, cost_center, a, sign=1):
	"""[(cost center, amount, via)] of one budget row's amount in [start, end] (budget sign).

	Each month segment is split once: its days inside the allocation dates go to the targets, the
	others stay on the cost center. A month, a quarter and the year to date therefore add the same
	shares, and the parts always add up to the row."""
	total = allocate(segments, start, end)
	targets = a.rules.get(cost_center) if a.budget else None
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


def note(a, s, currency):
	"""Report notes: what was split, and the reconciliation of what was read with what is reported,
	before the scope. Refused when they differ at the currency precision."""
	money = lambda v: fmt_money(v, currency=currency)  # noqa: E731
	labels = (("actual", _("Actual")), ("plan", _("Plan")), ("ly", _("Last Year")))
	wrong = [label for k, label in labels if flt(a.before[k] - a.after[k], a.precision)]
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
	]
