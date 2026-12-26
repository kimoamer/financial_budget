import frappe
from frappe import _
from frappe.model.document import Document


class RevenuePlanRequest(Document):
	"""Written only by applying a revenue plan. Neither a person, the API nor an import changes these rows."""

	def refuse(self, *args, **kwargs):
		frappe.throw(_("These rows are written only by applying the revenue plan"), frappe.PermissionError)

	validate = before_rename = on_trash = refuse
