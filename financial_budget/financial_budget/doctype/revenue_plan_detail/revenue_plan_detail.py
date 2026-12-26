import frappe
from frappe import _
from frappe.model.document import Document


class RevenuePlanDetail(Document):
	"""Written only by applying a revenue plan. Neither a person, the API nor an import changes these rows."""

	def refuse(self, *args, **kwargs):
		frappe.throw(_("These rows are written only by applying the revenue plan"), frappe.PermissionError)

	validate = before_rename = on_trash = refuse


def on_doctype_update():
	frappe.db.add_index("Revenue Plan Detail", ["plan_version", "period_start", "layer"])
	frappe.db.add_index("Revenue Plan Detail", ["plan_version", "account", "original_cost_center"])
