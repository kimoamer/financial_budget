import frappe
from frappe import _
from frappe.utils import flt

from financial_budget.financial_budget import group_reporting, planning, release
from financial_budget.financial_budget.advanced_statements import balance_template as bt


class IntercompanyMatching(release.Reviewed):
	"""Approving it lets the Group Statement of the same date take these amounts off. Nothing is posted."""

	def validate(self):
		group_reporting.check_access()
		group = group_reporting.Group(
			frappe.get_doc("Reporting Group", self.reporting_group), self.fiscal_year, self.month
		)
		if group.hidden:
			frappe.throw(_("Matching needs access to every company of the group"), frappe.PermissionError)
		self.to_date, self.currency = group.end, group.currency
		pairs, lines = group.match()
		key = self.key(pairs, lines)  # before the rows become documents and gain fields
		self.set("pairs", pairs)
		self.set("lines", lines)
		result = frappe._dict(problems=[], gaps=[], gap_keys=[])
		self.check_entries(group, result)
		if group.missing:
			result.problems.append(
				_("Lines missing from the group's dictionary: {0}").format(
					release.listed([f"{c}: {code}" for c, code in sorted(group.missing)])
				)
			)
		other = group_reporting.approved_matching(group)
		if other and other != self.name:
			result.problems.append(_("{0} is approved for the same date. Cancel it first").format(other))
		tolerance = flt(group.doc.tolerance)
		for pair in pairs:
			if abs(pair["difference"]) > tolerance:
				result.gap_keys.append([str(v) for v in pair.values()])
				result.gaps.append(
					_("{0} and {1}, {2}: a difference of {3} stays in the group's figures").format(
						pair["company"], pair["counterpart"], _(pair["kind"]), group.money(pair["difference"])
					)
				)
		before = self.get_doc_before_save()
		if self._action == "submit" and before and before.fingerprint != key:
			frappe.throw(_("The figures changed since the last save. Save, review them, then submit"))
		self.fingerprint = key
		self.review(result)

	def key(self, pairs, lines):
		found = [[str(v) for v in row.values()] for row in (*pairs, *lines)]
		return planning.digest([found, [[r.group_line, str(flt(r.amount)), r.reason] for r in self.entries]])

	def check_entries(self, group, result):
		assets = finance = 0.0
		for row in self.entries:
			if row.group_line in group.definition.mappable:
				finance += group.definition.by_code[row.group_line].display * flt(row.amount)
			elif row.group_line in group.balance.mappable:
				if row.group_line in group.balance.credit_side:
					finance += flt(row.amount)
				else:
					assets += flt(row.amount)
			else:
				frappe.throw(_("Row {0}: {1} is not a line of the group").format(row.idx, row.group_line))
		difference = flt(assets - finance, group.digits)
		if difference:
			result.problems.append(
				_("Other eliminations change assets by {0} more than liabilities, equity and profit").format(
					group.money(difference)
				)
			)

	def on_cancel(self):
		self.db_set("status", "Reversed")

	def changes(self, group):
		"""(P&L changes, balance sheet changes): [(group line, text, amount)], the profit of the first in the second.
		Of a part of the group, only what is between the companies shown."""
		pl, bs, profit = [], [], 0.0
		for row in self.lines:
			if not {row.company, row.counterpart} <= set(group.companies):
				continue
			target = pl if row.group_line in group.definition.by_code else bs
			target.append((row.group_line, f"{row.company} - {row.counterpart}", flt(row.amount)))
			profit += flt(row.amount) if target is pl else 0.0
		for row in self.entries if group.complete else []:
			if row.group_line in group.definition.by_code:
				amount = group.definition.by_code[row.group_line].display * flt(row.amount)
				pl.append((row.group_line, row.reason, amount))
				profit += amount
			else:
				bs.append((row.group_line, row.reason, flt(row.amount)))
		if flt(profit, group.digits):
			bs.append((group.balance.role[bt.YEAR_PROFIT], _("Profit of the eliminations"), profit))
		return pl, bs


def closed_groups():
	"""Groups with a company this user may not read: their matching shows its figures."""
	return {
		r.parent
		for r in frappe.get_all("Reporting Group Company", fields=["parent", "company"])
		if not frappe.has_permission("Company", "read", doc=r.company)
	}


def has_permission(doc, ptype=None, user=None):
	if (user or frappe.session.user) == frappe.session.user and doc.reporting_group in closed_groups():
		return False


def get_permission_query_conditions(user=None):
	closed = closed_groups()
	if closed:
		names = ", ".join(frappe.db.escape(g) for g in closed)
		return f"`tabIntercompany Matching`.reporting_group not in ({names})"
	return ""
