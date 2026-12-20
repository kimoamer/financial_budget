import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from financial_budget.financial_budget import cash_plan, planning

PARTY = {"receivable_account": "Receivable", "payable_account": "Payable"}


class CashTiming(Document):
	def validate(self):
		for field in ("cash_account", "retained_account", "tax_account", *PARTY):
			if self.get(field):
				cash_plan.check_account(
					self.company, _(self.meta.get_label(field)), self.get(field), PARTY.get(field)
				)
		for field in ("receivable_overdue", "payable_overdue"):
			self.check_schedule(_(self.meta.get_label(field)), self.get(field), whole=False)
		seen = set()
		for row in self.rules:
			where = _("Row {0}").format(row.idx)
			account = frappe.get_cached_value("Account", row.account, ["company", "root_type"], as_dict=True)
			if account.company != self.company or account.root_type not in planning.ROOTS:
				frappe.throw(
					_("{0}: {1} is not an income or expense account of {2}").format(
						where, row.account, self.company
					)
				)
			if row.account in seen:
				frappe.throw(_("{0}: {1} is listed twice").format(where, row.account))
			seen.add(row.account)
			if row.treatment == "No Cash":
				cash_plan.check_account(self.company, where, row.balance_account)
				row.category = row.schedule = None
				row.tax_percent = 0
			else:
				self.check_schedule(where, row.schedule)
				row.balance_account = None
			if flt(row.tax_percent) and not self.tax_account:
				frappe.throw(_("{0}: choose the Tax Account first").format(where))

	def check_schedule(self, where, text, whole=True):
		try:
			cash_plan.percentages(text, whole)
		except ValueError:
			frappe.throw(
				_("{0}: write percentages that add up to 100, such as 60, 40").format(where)
				if whole
				else _("{0}: write percentages up to 100 in all, such as 50, 30").format(where)
			)
