"""Group Statement: the companies of a Reporting Group side by side, then what is between them taken off."""

import frappe
from frappe import _
from frappe.utils import flt, formatdate

from financial_budget.financial_budget import group_reporting
from financial_budget.financial_budget.advanced_statements import balance_template as bt
from financial_budget.financial_budget.advanced_statements import notes_html

TOLERANCE = 0.005
SUM, CHANGES, GROUP = "combined", "eliminations", "group_total"


def execute(filters=None):
	f = frappe._dict(filters or {})
	if not (f.reporting_group and f.fiscal_year and f.month):
		return [], []
	group_reporting.check_access()
	doc = frappe.get_doc("Reporting Group", f.reporting_group)
	doc.check_permission("read")
	chosen = f.get("companies")
	if isinstance(chosen, str):
		chosen = frappe.parse_json(chosen)
	group = group_reporting.Group(doc, f.fiscal_year, f.month, chosen)
	sheet, plan = f.statement == "Balance Sheet", f.measure == "Plan"
	read = group.balance_sheet if sheet else group.profit_and_loss
	cells = {
		f"c{i}": read(company, f.measure.lower() if plan else "actual")
		for i, company in enumerate(group.companies)
	}
	changes, notes = eliminations(group, sheet, plan)

	lines = {key: {} for key in (*cells, SUM, CHANGES, GROUP)}  # {column: {line: amount}}
	details = {}  # {line: {text: {column: amount}}}

	def put(line, text, column, amount):
		for key in (column, GROUP) if column == CHANGES else (column, SUM, GROUP):
			lines[key][line] = lines[key].get(line, 0.0) + amount
			row = details.setdefault(line, {}).setdefault((column == CHANGES, text), {})
			row[key] = row.get(key, 0.0) + amount

	for column, amounts in cells.items():
		for (line, account), amount in amounts.items():
			put(line, account, column, amount)
	for line, text, amount in changes:
		put(line, text, CHANGES, amount)
	shown = {key: group_reporting.totals(amounts, group, f.statement) for key, amounts in lines.items()}
	rows = build_rows(group, sheet, shown, details if f.show_detail else {})
	return (
		columns(group),
		rows,
		notes_html(notes + describe(group, sheet, plan)),
		None,
		summary(group, sheet, shown),
	)


def eliminations(group, sheet, plan):
	"""([(line, text, amount)], notes) of the approved matching of the same date."""
	if plan:
		return [], [_("The plan is added up as it is: nothing between the companies is eliminated from it")]
	name = group_reporting.approved_matching(group)
	if not name:
		return [], [
			_("Nothing is eliminated: no Intercompany Matching is approved for {0}").format(
				formatdate(group.end)
			)
		]
	matching = frappe.get_doc("Intercompany Matching", name)
	if not matching.has_permission("read"):
		return [], [_("Nothing is eliminated: the approved matching covers companies you may not read")]
	notes = [_("Eliminations from {0}. Nothing is posted.").format(name)]
	if group.complete:
		if matching.key(*group.match()) != matching.fingerprint:
			notes.append(
				_("The books changed after {0} was approved. Review it and approve a new one").format(name)
			)
		if matching.gaps:
			notes.append(_("Differences accepted: {0}").format(matching.gaps_reason))
	elif matching.entries:
		notes.append(_("Other eliminations are left out, because only a part of the group is shown"))
	return matching.changes(group)[int(sheet)], notes


def describe(group, sheet, plan):
	notes = []
	if not group.complete:
		notes.append(
			_("A part of the group: {0} of {1} companies").format(
				len(group.companies), len(group.doc.companies)
			)
		)
	for company, rate in group.rates.items():
		if rate.currency != group.currency:
			notes.append(
				_("{0}: closing rate {1} of {2}; average of the month-end rates {3}").format(
					company, flt(rate.closing, 6), formatdate(rate.closing_date), flt(rate.average, 6)
				)
			)
	if group.missing:
		notes.append(
			_("Not in the line dictionary, shown as unclassified: {0}").format(
				", ".join(f"{c}: {code}" for c, code in sorted(group.missing))
			)
		)
	notes.append(_("A management view: no minority interest, no goodwill, and equity at the closing rate"))
	return notes


def columns(group):
	money = {"fieldtype": "Currency", "options": "currency", "width": 150}
	return [
		{"fieldname": "line", "label": _("Line"), "fieldtype": "Data", "width": 300},
		*({"fieldname": f"c{i}", "label": c, **money} for i, c in enumerate(group.companies)),
		{"fieldname": SUM, "label": _("Sum of Companies"), **money},
		{"fieldname": CHANGES, "label": _("Eliminations"), **money},
		{"fieldname": GROUP, "label": _("After Eliminations"), **money},
		{"fieldname": "line_code", "label": _("Line Code"), "fieldtype": "Data", "width": 120},
	]


def build_rows(group, sheet, shown, details):
	definition, out = group.balance if sheet else group.definition, []
	for r in definition.rows:
		if r.line_type == "Ratio":
			continue
		row = frappe._dict(
			line=definition.label(r.line_code),
			line_code=r.line_code,
			indent=r.indent,
			bold=int(bool(r.highlight)),
			currency=group.currency,
		)
		if r.line_type == "Heading":
			out.append(row)
			continue
		sign = 1 if sheet else r.display
		row.update({column: sign * flt(lines.get(r.line_code)) for column, lines in shown.items()})
		empty = not any(abs(row[column]) > TOLERANCE for column in shown)
		if empty and (r.hide_if_zero or r.line_type == "System"):
			continue
		if not r.get("detail_only"):
			out.append(row)
		for (_change, text), amounts in sorted(
			details.get(r.line_code, {}).items(), key=lambda d: (d[0][0], d[0][1] or "")
		):
			if text and any(abs(v) > TOLERANCE for v in amounts.values()):
				out.append(
					frappe._dict(
						line=text,
						line_code=r.line_code,
						indent=r.indent + 1,
						currency=group.currency,
						**{column: sign * v for column, v in amounts.items()},
					)
				)
	return out


def summary(group, sheet, shown):
	total = shown[GROUP]
	if not sheet:
		return [money(group, _("Net Profit"), total[group.definition.net])]
	difference = total[group.balance.role[bt.DIFFERENCE]]
	return [
		money(group, _("Total Assets"), total[group.balance.role[bt.TOTAL_ASSETS]]),
		{
			**money(group, _("Assets - Equity and Liabilities"), difference),
			"indicator": "Green" if abs(difference) < 0.05 else "Red",
		},
	]


def money(group, label, value):
	return {"label": label, "value": value, "datatype": "Currency", "currency": group.currency}
