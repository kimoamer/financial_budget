import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from financial_budget.financial_budget.advanced_statements import (
	balance_template,
	import_guard,
	reporting_view,
	temporary_allocation,
)
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements.mapping import (
	compatibility,
	config_hash,
	line_codes,
	line_label,
	validate_rules,
)


class FinancialStatementMapping(Document):
	def check_if_latest(self):
		temporary_allocation.lock(self)  # before Frappe locks the row of this document
		super().check_if_latest()

	def validate(self):
		import_guard.protect(self)  # a P&L-only or Balance-Sheet-only Rules import keeps the other kind
		before = self.get_doc_before_save()
		for field, kind, message in (
			("pl_template", st.PL, _("P&L Template {0} must be an Active Profit and Loss template.")),
			("bs_template", st.BS, _("Balance Sheet Template {0} must be an Active Balance Sheet template.")),
		):
			name = self.get(field)
			if name and name != (before.get(field) if before else None):
				if frappe.db.get_value(
					"Financial Statement Template", name, ["status", "statement_type"]
				) != (
					"Active",
					kind,
				):
					frappe.throw(message.format(name))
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
			st.expire_prepared_reports(
				_("Outdated: mapping of {0} changed").format(self.company), company=self.company
			)

	def on_trash(self):
		st.expire_prepared_reports(
			_("Outdated: mapping of {0} deleted").format(self.company), company=self.company
		)


def _mapping(name):
	doc = frappe.get_doc("Financial Statement Mapping", name)
	doc.check_permission("read")
	return doc


def _definitions(template, bs_template):
	return (
		st.load(template) if template else st.legacy(),
		balance_template.load(bs_template) if bs_template else balance_template.built_in(),
	)


@frappe.whitelist()
def template_lines(template=None, bs_template=None):
	"""Options of the Report Line selector: [{value, label, roots}], P&L lines of the template first."""
	frappe.has_permission("Financial Statement Mapping", "read", throw=True)
	definition, balance = _definitions(template, bs_template)
	codes = line_codes(definition, balance)
	return [
		{"value": code, "label": f"{code}: {line_label(definition, code, balance)}", "roots": list(roots)}
		for code, roots in sorted(codes.items(), key=lambda x: (x[0] not in definition.mappable, x[0]))
	]


@frappe.whitelist()
def template_compatibility(name, template=None, bs_template=None):
	"""Preview of a template change for a saved mapping. Changes nothing."""
	doc = _mapping(name)
	definition, balance = _definitions(template, bs_template)
	fit = compatibility(doc, definition, balance)
	pl_codes = set(definition.mappable)
	fit.balance_sheet = [r for r in fit.compatible if r.report_line not in pl_codes]
	fit.compatible = [r for r in fit.compatible if r.report_line in pl_codes]
	return fit
