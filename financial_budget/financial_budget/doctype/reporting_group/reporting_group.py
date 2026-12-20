import frappe
from frappe import _
from frappe.model.document import Document

from financial_budget.financial_budget.advanced_statements import balance_template as bt
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements.mapping import Mapping


class ReportingGroup(Document):
	def validate(self):
		pl, bs = self.templates()
		companies = [r.company for r in self.companies]
		if len(set(companies)) != len(companies):
			frappe.throw(_("A company is listed twice"))
		foreign = [
			c for c in companies if frappe.get_cached_value("Company", c, "default_currency") != self.currency
		]
		if self.translation_line or foreign:
			if "Equity" not in bs.mappable.get(self.translation_line, ()):
				frappe.throw(
					_("Choose an equity line for translation differences: {0} uses another currency").format(
						", ".join(foreign)
					)
					if foreign
					else _("The line for translation differences must be an equity line")
				)
		self.check_lines(pl, bs, companies)
		self.check_accounts(companies)

	def templates(self):
		for field, kind in (("pl_template", st.PL), ("bs_template", st.BS)):
			name = self.get(field)
			if name and frappe.db.get_value("Financial Statement Template", name, "statement_type") != kind:
				frappe.throw(_("{0} is not a template of type {1}").format(name, _(kind)))
		return (
			st.load(self.pl_template) if self.pl_template else st.legacy(),
			bt.load(self.bs_template) if self.bs_template else bt.built_in(),
		)

	def check_lines(self, pl, bs, companies):
		own, seen = {}, set()
		for row in self.lines:
			where = _("Line Dictionary, row {0}").format(row.idx)
			if row.company not in companies:
				frappe.throw(_("{0}: {1} is not in the group").format(where, row.company))
			if row.company not in own:
				mapping = Mapping(row.company)
				own[row.company] = (mapping.definition, mapping.balance)
			source = next((d for d in own[row.company] if row.line_code in d.mappable), None)
			if not source:
				frappe.throw(_("{0}: {1} has no line {2}").format(where, row.company, row.line_code))
			row.line_label = source.label(row.line_code)
			if (row.company, row.line_code) in seen:
				frappe.throw(_("{0}: the line is listed twice").format(where))
			seen.add((row.company, row.line_code))
			group = pl if source is own[row.company][0] else bs
			if row.group_line and not set(source.mappable[row.line_code]) <= set(
				group.mappable.get(row.group_line, ())
			):
				frappe.throw(
					_("{0}: {1} cannot hold the accounts of {2}").format(
						where, row.group_line, row.line_label
					)
				)

	def check_accounts(self, companies):
		seen = set()
		for row in self.accounts:
			where = _("Accounts Between Companies, row {0}").format(row.idx)
			account = frappe.get_cached_value("Account", row.account, ["company", "is_group"], as_dict=True)
			if account.company != row.company or account.is_group:
				frappe.throw(
					_("{0}: choose an account of {1} that is not a group").format(where, row.company)
				)
			if row.company == row.counterpart or not {row.company, row.counterpart} <= set(companies):
				frappe.throw(_("{0}: choose two different companies of the group").format(where))
			if row.account in seen:
				frappe.throw(_("{0}: the account is listed twice").format(where))
			seen.add(row.account)

	@frappe.whitelist()
	def add_missing_lines(self):
		"""Lists the lines of each company whose template is not the group's. The same code is proposed."""
		self.check_permission("write")
		have, added = {(r.company, r.line_code) for r in self.lines}, 0
		for company in [r.company for r in self.companies]:
			frappe.has_permission("Company", "read", doc=company, throw=True)
			mapping = Mapping(company)
			for group, own in zip(self.templates(), (mapping.definition, mapping.balance), strict=True):
				if (own.name, own.hash) == (group.name, group.hash):
					continue
				for code, roots in own.mappable.items():
					if (company, code) not in have:
						fits = set(roots) <= set(group.mappable.get(code, ()))
						self.append(
							"lines",
							{
								"company": company,
								"line_code": code,
								"line_label": own.label(code),
								"group_line": code if fits else None,
							},
						)
						added += 1
		if added:
			self.save()
		return added


@frappe.whitelist()
def line_options(pl_template=None, bs_template=None):
	"""Lines of both templates for the choosers of the forms."""
	frappe.has_permission("Reporting Group", "read", throw=True)
	group = frappe.get_doc(doctype="Reporting Group", pl_template=pl_template, bs_template=bs_template)
	return [
		{"value": code, "label": definition.label(code), "description": code, "equity": "Equity" in roots}
		for definition in group.templates()
		for code, roots in definition.mappable.items()
	]
