"""Exercise the earlier v15 response and row formats even on a recent Bench."""

import unittest
from datetime import date
from unittest.mock import patch

import frappe
from erpnext.accounts.report import financial_statements
from frappe import _
from frappe.desk import query_report

from financial_budget.financial_budget import cash_flow, profit_and_loss
from financial_budget.tests.export_compat import _export_query


class TestExportCompatibility(unittest.TestCase):
	def test_legacy_endpoint_restores_request_and_preserves_csv_options(self):
		request, response = frappe.local.form_dict, frappe.local.response
		params = frappe._dict(report_name="Budget.v1", filters={"company": "FB"}, file_format_type="CSV")

		def serve():
			form = frappe.local.form_dict
			self.assertIsNot(form, request)
			self.assertIsNot(frappe.local.response, response)
			self.assertEqual((form.csv_delimiter, form.csv_quoting), ("|", 2))
			self.assertEqual(form.export_in_background, 0)
			form.filters.clear()
			frappe.local.response.update(filename="Budget.v1.csv", filecontent=b"line|plan")

		with (
			patch.object(query_report, "_export_query", None, create=True),
			patch.object(query_report, "export_query", serve),
		):
			result = _export_query(params, {"delimiter": "|", "quoting": 2}, populate_response=False)
		self.assertEqual(result, ("Budget.v1", "csv", b"line|plan"))
		self.assertEqual(params.filters, {"company": "FB"})
		self.assertIs(frappe.local.form_dict, request)
		self.assertIs(frappe.local.response, response)

	def test_legacy_permission_error_propagates_and_restores_request(self):
		request, response = frappe.local.form_dict, frappe.local.response
		with (
			patch.object(query_report, "_export_query", None, create=True),
			patch.object(query_report, "export_query", side_effect=frappe.PermissionError),
			self.assertRaises(frappe.PermissionError),
		):
			_export_query(frappe._dict(report_name="Budget"), {}, populate_response=False)
		self.assertIs(frappe.local.form_dict, request)
		self.assertIs(frappe.local.response, response)

	def test_modern_export_error_does_not_retry_via_another_endpoint(self):
		with (
			patch.object(query_report, "_export_query", side_effect=frappe.PermissionError, create=True),
			patch.object(query_report, "export_query") as endpoint,
			self.assertRaises(frappe.PermissionError),
		):
			_export_query(frappe._dict(report_name="Budget"), {}, populate_response=False)
		endpoint.assert_not_called()


class TestReportCompatibility(unittest.TestCase):
	def test_missing_expense_section_keeps_income_and_existing_net(self):
		period = frappe._dict(
			key="dec_2026", year_start_date=date(2026, 1, 1), year_end_date=date(2026, 12, 31)
		)
		filters = frappe._dict(company="FB", presentation_currency="EGP", accumulated_values=0)
		accounts = {
			"FB Sales": frappe._dict(name="FB Sales", root_type="Income"),
			"FB Costs": frappe._dict(name="FB Costs", root_type="Expense", is_group=1),
			"FB Rent": frappe._dict(name="FB Rent", root_type="Expense", parent_account="FB Costs"),
			"FB Other": frappe._dict(name="FB Other", root_type="Expense", parent_account="FB Costs"),
		}
		income = {"account": "FB Sales", "dec_2026": 500}
		net = {"account": "'" + _("Profit for the year") + "'", "dec_2026": 500}
		native = ([], [income, net], None)
		expenses = [accounts[name] for name in ("FB Costs", "FB Rent", "FB Other")]
		with patch.object(financial_statements, "get_accounts", return_value=expenses) as fetch:
			result = profit_and_loss.with_empty_sections(
				filters, native, lambda f: native, accounts, {"FB Rent": []}, [period]
			)
		fetch.assert_called_once_with("FB", "Expense")
		rows = result[1]
		self.assertEqual([r for r in rows if not r.get("fb_budget_only")], [income, net])
		self.assertEqual([r["account"] for r in rows[1:-2]], ["FB Costs", "FB Rent"])
		total = "'" + _("Total {0} ({1})").format(_("Expense"), _("Debit")) + "'"
		self.assertEqual(rows[-2]["account"], total)
		self.assertTrue(all(r["dec_2026"] == 0 and r["currency"] == "EGP" for r in rows[1:-1]))
		self.assertEqual(rows[-1], net)
		self.assertEqual(native[1], [income, net])

	def test_only_operating_profit_gets_its_missing_section(self):
		label = "'" + _("Profit for the year") + "'"
		sections = [
			{"section_name": "Operations", "section_header": "Ops", "section_footer": "Ops total"},
			{"section_name": "Investing", "section_header": "Inv", "section_footer": "Inv total"},
		]
		rows = [
			{"parent_section": "Ops", "account": label, "total": 1750},
			{"parent_section": "Inv", "account": label},
			{"parent_section": "Ops", "account": label, "section": "FB Other"},
		]
		index = cash_flow._index_rows(rows, sections)
		self.assertEqual(index["line_idx"][("Ops", "net")], 0)
		self.assertEqual((rows[0]["section"], rows[0]["total"]), (label, 1750))
		self.assertNotIn("section", rows[1])
		self.assertEqual(rows[2]["section"], "FB Other")
