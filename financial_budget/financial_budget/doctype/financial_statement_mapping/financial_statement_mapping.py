import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from financial_budget.financial_budget.advanced_statements import temporary_allocation
from financial_budget.financial_budget.advanced_statements.mapping import config_hash, validate_rules


class FinancialStatementMapping(Document):
	def validate(self):
		validate_rules(self)
		temporary_allocation.validate(self)
		before = self.get_doc_before_save()
		old = (before.sign_policy_mode, before.overlap_policy_mode) if before else ("Legacy", "Legacy")
		new = (self.sign_policy_mode, self.overlap_policy_mode)
		if old != new:
			if new != ("Legacy", "Legacy") and not (self.policy_review_note or "").strip():
				frappe.throw(
					_(
						"Enter a Review Note (impact report reviewed, accountant decision) before activating a plan policy."
					)
				)
			self.policy_changed_by = frappe.session.user
			self.policy_changed_on = now_datetime()
		self.config_hash = config_hash(self)
