import csv
import io

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, escape_html

from financial_budget.financial_budget.advanced_statements import import_guard
from financial_budget.financial_budget.advanced_statements import statement_template as st


class FinancialStatementTemplate(Document):
	def validate(self):
		import_guard.check_children(self)  # an imported row ID of another template is never moved here
		self.config_hash = st.definition_hash(self.statement_type, self.lines)
		before = self.get_doc_before_save()
		if before and before.status != "Draft":
			changed = [f for f in st.IDENTITY if (before.get(f) or "") != (self.get(f) or "")]
			if changed:
				frappe.throw(
					_("Template {0} is {1}: {2} cannot change. Create a new version.").format(
						self.name, _(before.status), ", ".join(_(self.meta.get_label(f)) for f in changed)
					)
				)
			if self.status == "Draft":
				frappe.throw(_("A published version cannot go back to Draft. Create a new version."))
			if before.config_hash != self.config_hash:
				frappe.throw(
					_(
						"Template {0} is {1}: its lines are fixed, so reports and mappings using it never change silently. Create a new version to change it."
					).format(self.name, _(before.status))
				)
		issues = st.problems(self.statement_type, self.lines)
		if issues and self.status == "Active":
			frappe.throw(
				_("The template cannot be activated:") + "<br>" + "<br>".join(issues),
				title=_("Invalid template"),
			)
		if issues:
			frappe.msgprint(
				"<br>".join(issues), title=_("To fix before activation"), indicator="orange", alert=False
			)

	def on_trash(self):
		if self.name == st.LEGACY:
			frappe.throw(_("{0} is the built-in template of existing mappings.").format(self.name))
		if self.status != "Draft":  # a published version is evidence of the reports built on it
			frappe.throw(
				_("Template {0} is {1}: only a Draft can be deleted.").format(self.name, _(self.status))
			)


def _doc(name, perm="read"):
	doc = frappe.get_doc("Financial Statement Template", name)
	doc.check_permission(perm)
	return doc


@frappe.whitelist()
def validate_template(name):
	doc = _doc(name)
	return st.problems(doc.statement_type, doc.lines)


@frappe.whitelist()
def activate(name):
	doc = _doc(name, "write")
	doc.status = "Active"
	doc.save()
	return doc.status


@frappe.whitelist()
def new_version(name, template_name, version):
	"""A Draft copy of a template, to change it without touching the published version."""
	source = _doc(name)
	frappe.has_permission("Financial Statement Template", "create", throw=True)
	if (version or "").strip() == (source.version or "").strip():
		frappe.throw(_("The new version must differ from {0} ({1}).").format(source.version, source.name))
	doc = frappe.copy_doc(source)
	doc.update(dict(template_name=template_name, version=version, status="Draft", based_on=source.name))
	doc.insert()
	return doc.name


@frappe.whitelist()
def import_lines(name, text, replace=0):
	"""Add lines from CSV text with a header row of Line fields (line_code, line_label, line_type, ...).
	Draft templates only; nothing is saved when a row is wrong."""
	doc = _doc(name, "write")
	if doc.status != "Draft":
		frappe.throw(_("Lines can be imported into a Draft template only."))
	reader = csv.DictReader(io.StringIO((text or "").strip()))
	unknown = [h for h in reader.fieldnames or [] if h and h.strip() not in st.FIELDS]
	if not reader.fieldnames or "line_code" not in reader.fieldnames or unknown:
		frappe.throw(
			_("The first row must name the columns: {0}. Unknown: {1}").format(
				", ".join(st.FIELDS), ", ".join(unknown) or "-"
			)
		)
	rows = []
	for row in reader:
		line = {k.strip(): (v or "").strip() for k, v in row.items() if k}
		for k in ("indent", "hide_if_zero", "highlight", "detail_only"):
			line[k] = cint(line.get(k))
		line["line_type"] = line.get("line_type") or st.MAPPED
		line["display_sign"] = line.get("display_sign") or "Natural"
		rows.append(line)
	if cint(replace):
		doc.set("lines", [])
	for line in rows:
		doc.append("lines", line)
	doc.save()
	return len(rows)


@frappe.whitelist()
def preview(name):
	"""The statement structure as it will be shown: order, indentation, formulas, ratios, problems."""
	doc = _doc(name)
	issues = st.problems(doc.statement_type, doc.lines)
	cells = []
	for line in doc.lines:
		rule = ""
		if line.line_type == st.TOTAL:
			rule = "= " + (line.formula or "")
		elif line.line_type == st.RATIO:
			rule = f"{line.numerator_line or '?'} / {line.denominator_line or '?'}"
		elif line.line_type == st.MAPPED:
			rule = _("accounts: {0}").format(line.allowed_account_roots or "-")
		elif line.line_type == st.SYSTEM:
			rule = _(line.system_role or "")
		if cint(line.detail_only):
			rule += " · " + _("Detail Only")
		if line.denominator_line and line.line_type != st.RATIO:
			rule += f" · {line.ratio_label or '%'}: / {line.denominator_line}"
		label = escape_html(line.line_label or "")
		if line.highlight or line.line_type == st.HEADING:
			label = f"<b>{label}</b>"
		pad = 16 * cint(line.indent)
		cells.append(
			f"<tr><td style='padding-left:{pad + 6}px'>{label}</td><td><code>{escape_html(line.line_code or '')}</code></td>"
			f"<td>{_(line.line_type or '')}</td><td>{_('Reversed') if line.display_sign == 'Reversed' else ''}</td>"
			f"<td>{escape_html(rule)}</td></tr>"
		)
	head = "".join(
		f"<th>{_(h)}</th>" for h in ("Line", "Code", "Line Type", "Display Sign", "Formula / Accounts")
	)
	table = f"<div style='overflow-x:auto'><table class='table table-bordered table-sm'><thead><tr>{head}</tr></thead><tbody>{''.join(cells)}</tbody></table></div>"
	if issues:
		box = "".join(f"<li>{escape_html(i)}</li>" for i in issues)
		status = f"<div class='alert alert-warning'><b>{_('Problems')}</b><ul>{box}</ul></div>"
	else:
		status = f"<div class='alert alert-success'>{_('No problems: the template can be activated.')}</div>"
	return status + table
