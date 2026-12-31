"""Focused checks for a standalone row, including supplied users and stale parent links."""

from unittest import TestCase
from unittest.mock import patch

import frappe

from financial_budget.overrides.sales_invoice_item import InvoiceItemWithParentAccess, SalesInvoiceItem


class TestInvoiceItemAccess(TestCase):
	def setUp(self):
		self.row = object.__new__(InvoiceItemWithParentAccess)
		self.row.name = "row"
		self.row.parent = "invoice"
		self.row.parenttype = "Sales Invoice"
		self.row.parentfield = "items"
		self.link = frappe._dict(parent="invoice", parenttype="Sales Invoice", parentfield="items")
		self.base = self.mock(SalesInvoiceItem, "has_permission", True)
		self.lookup = self.mock(frappe.db, "get_value", self.link)
		self.allowed = self.mock(frappe, "has_permission", False)

	def mock(self, obj, name, result):
		patcher = patch.object(obj, name, return_value=result)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def test_standalone_read_supplies_parent_to_generic_permission_checks(self):
		invoice = object.__new__(SalesInvoiceItem)
		self.mock(SalesInvoiceItem, "load_from_db", self.row)
		fetch = self.mock(frappe, "get_doc", invoice)
		self.assertIs(self.row.load_from_db().parent_doc, invoice)
		fetch.assert_called_once_with("Sales Invoice", "invoice")

	def test_parent_access_is_required_for_reads(self):
		self.assertFalse(self.row.has_permission(user="restricted"))
		self.allowed.assert_called_once_with("Sales Invoice", "read", doc="invoice", user="restricted", debug=False)
		self.allowed.return_value = True
		self.assertTrue(self.row.has_permission())
		self.base.return_value = False
		self.assertFalse(self.row.has_permission())

	def test_missing_and_changed_links_fail_closed(self):
		self.allowed.return_value = True
		for link in (None, self.link.copy().update(parent="other"), self.link.copy().update(parent=None),
			self.link.copy().update(parentfield="other"), self.link.copy().update(parenttype="Other")):
			self.lookup.return_value = link
			self.assertFalse(self.row.has_permission())
		self.allowed.assert_not_called()

	def test_denied_other_actions_are_not_granted(self):
		self.base.return_value = False
		self.assertFalse(self.row.has_permission("write"))
		self.lookup.assert_not_called()
