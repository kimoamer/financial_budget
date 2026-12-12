import frappe
from frappe import _


def notes_html(lines):
	"""The report notes, folded by default: the summary cards above the table carry the verdicts."""
	body = "<br>".join(frappe.utils.escape_html(line) for line in lines)
	return f"<details><summary>{frappe.utils.escape_html(_('Report notes ({0})').format(len(lines)))}</summary>{body}</details>"
