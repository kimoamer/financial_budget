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

import frappe
from frappe import _
from frappe.utils import flt, fmt_money, getdate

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
		warnings=problems(doc),
		precision=frappe.get_precision("GL Entry", "debit") or 2,
		sources=set(),
		moved=dict.fromkeys(FIELDS, 0.0),
		difference=dict.fromkeys(FIELDS, 0.0),
	)


def split(amount, targets, precision):
	"""[(target, share, percentage)] adding up to `amount`: shares are rounded to the currency in rule
	order and the last target takes the rounding difference."""
	out, left = [], amount
	for target, pct in targets[:-1]:
		share = flt(amount * pct / 100, precision)
		out.append((target, share, pct))
		left -= share
	out.append((targets[-1][0], left, targets[-1][1]))
	return out


def _count(a, field, source, amount, shares):
	a.sources.add(source)
	a.moved[field] += abs(amount)
	a.difference[field] += amount - sum(s for _t, s, _p in shares)


def allocate_rows(rows, a, keep_date, field):
	"""GL rows {(account, cc, posting date): amount} -> ({(account, cc, [date,] via): amount},
	{key: source amount}). via = (source cost center, percentage) for a share, else None.
	Each row is decided by its own posting date, so a range across Allocation To is split exactly."""
	rules = a.rules if a.actual else {}
	out, source = {}, {}
	for (account, cc, day), amount in rows.items():
		targets = rules.get(cc) if a.from_date <= getdate(day) <= a.to_date else None
		if targets:
			shares = split(amount, targets, a.precision)
			_count(a, field, cc, amount, shares)
			parts = [(t, share, (cc, pct)) for t, share, pct in shares]
		else:
			parts = [(cc, amount, None)]
		for target, share, via in parts:
			key = (account, target, *((day,) if keep_date else ()), via)
			out[key] = out.get(key, 0.0) + share
			if via:
				source[key] = source.get(key, 0.0) + amount
	return out, source


def budget_parts(segments, start, end, cost_center, a):
	"""[(cost center, amount, via)] of one budget row's amount in [start, end] (budget sign): the
	days inside the allocation dates go to the targets, the rest stays on the cost center."""
	total = allocate(segments, start, end)
	targets = a.rules.get(cost_center) if a.budget else None
	lo, hi = max(getdate(start), a.from_date), min(getdate(end), a.to_date)
	if not targets or lo > hi:
		return [(cost_center, total, None)]
	inside = allocate(segments, lo, hi)
	shares = split(inside, targets, a.precision)
	_count(a, "plan", cost_center, inside, shares)
	rest = total - inside
	return ([(cost_center, rest, None)] if abs(rest) > 1e-9 else []) + [
		(t, share, (cost_center, pct)) for t, share, pct in shares
	]


def note(a, currency):
	"""Report note: what was moved and the reconciliation, company-wide before the scope is applied."""
	money = lambda v: fmt_money(v, currency=currency)  # noqa: E731
	moved = "; ".join(
		f"{label} {money(a.moved[k])}"
		for k, label in (("actual", _("Actual")), ("plan", _("Plan")), ("ly", _("Last Year")))
		if a.moved[k]
	)
	diff = max(abs(flt(v, a.precision)) for v in a.difference.values())
	out = [
		_(
			"Temporary Allocation: Active for {0}, {1} ({2}); {3} source cost center(s) allocated; amount moved: {4}; reconciliation difference {5}. Shares are reporting allocations, not posted entries."
		).format(
			a.company,
			a.period,
			", ".join(t for on, t in ((a.actual, _("Actual and Last Year")), (a.budget, _("Budget"))) if on),
			len(a.sources),
			moved or money(0),
			money(diff),
		)
	]
	out += [_("Temporary Allocation warning: {0}").format(w) for w in a.warnings]
	return out
