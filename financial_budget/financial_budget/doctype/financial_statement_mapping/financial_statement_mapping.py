import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from financial_budget.financial_budget.advanced_statements import (
	import_guard,
	reporting_view,
	statement_template,
	temporary_allocation,
)
from financial_budget.financial_budget.advanced_statements.mapping import (
	compatibility,
	config_hash,
	line_codes,
	line_label,
	validate_rules,
)


class FinancialStatementMapping(Document):
	def validate(self):
		import_guard.protect(self)  # a P&L-only or Balance-Sheet-only Rules import keeps the other kind
		before = self.get_doc_before_save()
		if self.pl_template and self.pl_template != (before.pl_template if before else None):
			status, kind = frappe.db.get_value(
				"Financial Statement Template", self.pl_template, ["status", "statement_type"]
			)
			if status != "Active" or kind != statement_template.PL:
				frappe.throw(
					_("P&L Template {0} must be an Active Profit and Loss template.").format(self.pl_template)
				)
		validate_rules(self)
		if (self.allocation_mapping_basis or "Target") not in ("Target", "Source"):
			frappe.throw(_("Allocation Mapping Basis must be Target or Source."))
		temporary_allocation.validate(self)
		reporting_view.validate(self)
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

	def on_update(self):
		before = self.get_doc_before_save()
		if not before or before.config_hash != self.config_hash:  # a new mapping changes the reports too
			statement_template.expire_prepared_reports(
				_("Outdated: mapping of {0} changed").format(self.company), company=self.company
			)

	def on_trash(self):
		statement_template.expire_prepared_reports(
			_("Outdated: mapping of {0} deleted").format(self.company), company=self.company
		)


def _mapping(name):
	doc = frappe.get_doc("Financial Statement Mapping", name)
	doc.check_permission("read")
	return doc


@frappe.whitelist()
def template_lines(template=None):
	"""Options of the Report Line selector: [{value, label, roots}], P&L lines of the template first."""
	frappe.has_permission("Financial Statement Mapping", "read", throw=True)
	definition = statement_template.load(template) if template else statement_template.legacy()
	codes = line_codes(definition)
	return [
		{"value": code, "label": f"{code}: {line_label(definition, code)}", "roots": list(roots)}
		for code, roots in sorted(codes.items(), key=lambda x: (x[0] not in definition.mappable, x[0]))
	]


@frappe.whitelist()
def template_compatibility(name, template=None):
	"""Preview of a P&L Template change for a saved mapping. Changes nothing."""
	doc = _mapping(name)
	definition = statement_template.load(template) if template else statement_template.legacy()
	fit = compatibility(doc, definition)
	pl_codes = set(definition.mappable)
	fit.balance_sheet = [r for r in fit.compatible if r.report_line not in pl_codes]
	fit.compatible = [r for r in fit.compatible if r.report_line in pl_codes]
	return fit
