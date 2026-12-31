"""Require the real parent document even when Frappe loads a row on its own."""

import frappe
from erpnext.accounts.doctype.sales_invoice_item.sales_invoice_item import SalesInvoiceItem


class InvoiceItemWithParentAccess(SalesInvoiceItem):
	def load_from_db(self):
		# The framework's generic has_permission(doctype, doc=row) also needs
		# a real parent. Children read with their invoice are already attached
		# by BaseDocument and do not pass through this standalone loader.
		super().load_from_db()
		if self.parenttype == "Sales Invoice" and self.parentfield == "items" and self.parent:
			self.parent_doc = frappe.get_doc("Sales Invoice", self.parent)
		return self

	def has_permission(self, permtype="read", *, debug=False, user=None):
		# Preserve the framework's role, field level and attached-parent restrictions.
		if not super().has_permission(permtype, debug=debug, user=user):
			return False
		if permtype not in ("read", "print", "export", "email", "select"):
			return True

		# In early v15 a standalone child has a parent_doc property whose value
		# is None. The ordinary child check can then stop at doctype permission.
		if self.is_new():
			return bool(self.parent_doc and self.parent_doc.doctype == "Sales Invoice")

		link = frappe.db.get_value(
			"Sales Invoice Item", self.name, ["parent", "parenttype", "parentfield"], as_dict=True
		)
		if not link or not link.parent or link.parenttype != "Sales Invoice" or link.parentfield != "items":
			return False
		if (self.parent, self.parenttype, self.parentfield) != (link.parent, link.parenttype, link.parentfield):
			return False
		try:
			return frappe.has_permission("Sales Invoice", "read", doc=link.parent, user=user, debug=debug)
		except frappe.DoesNotExistError:
			return False
