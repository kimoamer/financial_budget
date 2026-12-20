import frappe


def execute():
	"""A setting added to a saved Single is empty, not its default: turn it on once."""
	frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 1)
