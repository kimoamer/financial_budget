"""FB-01 (D-05, checks T12-08 and T12-09): who sees the figures of a whole company.

A user limited to one customer gets no total of all of them, whichever way they ask; whoever may see them gets the same
figures as before. The sales, costs and shares are those of TestReleasedPlan: 5,800 of profit in January."""

import json
from unittest.mock import patch

import frappe
from frappe.core.doctype.prepared_report.prepared_report import generate_report, make_prepared_report

from financial_budget.financial_budget import access, group_reporting, revenue_plan
from financial_budget.financial_budget.advanced_statements import readers
from financial_budget.tests import test_revenue_plan as base
from financial_budget.tests.revenue_source import COMPANY, CUSTOMERS, ITEMS, JAN, center
from financial_budget.tests.test_planning import user

NORTH = CUSTOMERS[0]
PERCENT = "FSP 100% North"
PREPARED = "frappe.core.doctype.prepared_report.prepared_report"
PERIOD = {"company": COMPANY, "from_date": JAN, "to_date": "2027-01-31"}
STATEMENT = {**PERIOD, "show_plan": 1, "show_ratio": 1, "group_by": "Combined"}
DOCUMENTS = ("Plan Version", "Plan Release", "Plan Line Item", "Revenue Plan Request", "Revenue Plan Detail")
TABLES = {
	"Plan Version": ("Plan Rule", "Plan Adjustment", "Plan Exclusion"),
	"Plan Release": ("Plan Release Target",),
	"Cash Plan": ("Cash Plan Item", "Cash Plan Month", "Cash Plan Line"),
	"Budgeted Balance Sheet": ("Budgeted Balance Sheet Account", "Budgeted Balance Sheet Period"),
}


class TestWhoSeesTheWholeCompany(base.TestReleasedPlan):
	def setUp(self):
		super().setUp()
		if not frappe.db.exists("Customer", PERCENT):
			frappe.get_doc(
				doctype="Customer",
				customer_name=PERCENT,
				customer_group=frappe.db.get_value("Customer", NORTH, "customer_group"),
				territory=frappe.db.get_value("Customer", NORTH, "territory"),
			).insert()
		self.draft = base.plan(scenario="Another")
		self.full = user("fsp-full@example.com", "Accounts User", "Accounts Manager")

	def limited(self, email="fsp-limited@example.com", **more):
		"""One user for each limit: {DocType: name}, for all documents or for those of applicable_for."""
		applicable = more.pop("applicable_for", None)
		frappe.set_user("Administrator")
		name = user(email, "Accounts User", "Accounts Manager")
		frappe.db.delete("User Permission", {"user": name})
		for doctype, value in more.items():
			frappe.get_doc(
				doctype="User Permission",
				user=name,
				allow=doctype.replace("_", " "),
				for_value=value,
				apply_to_all_doctypes=0 if applicable else 1,
				applicable_for=applicable,
			).insert()
		frappe.clear_cache(user=name)
		return name

	def test_invoice_lines_follow_the_customers_of_the_invoices(self):
		from frappe.client import get, get_list, get_value

		# Isolated draft fixtures, no stock movements or ledger postings.
		invoices, rows = [], []
		for customer in (NORTH, CUSTOMERS[1]):
			invoice = frappe.get_doc(doctype="Sales Invoice", company=COMPANY, customer=customer)
			invoice.name = frappe.generate_hash(length=16)
			invoice.db_insert()
			invoices.append(invoice.name)
			line = invoice.append("items", {"item_code": next(iter(ITEMS)), "qty": 1, "rate": 10})
			line.db_insert()
			rows.append(line.name)

		def visible():
			return {
				row.name
				for row in get_list(
					"Sales Invoice Item", parent="Sales Invoice", fields=["name"],
					filters={"parent": ["in", invoices]},
				)
			}

		frappe.set_user(self.full)
		self.assertEqual(visible(), set(rows))
		for scope in (None, "Sales Invoice"):
			frappe.set_user(self.limited(Customer=NORTH, applicable_for=scope))
			self.assertEqual(visible(), {rows[0]})
			self.assertTrue(get_value("Sales Invoice Item", "name", {"name": rows[0]}, parent="Sales Invoice"))
			self.assertFalse(get_value("Sales Invoice Item", "name", {"name": rows[1]}, parent="Sales Invoice"))
			self.assertFalse(frappe.has_permission("Sales Invoice Item", doc=rows[1]))
			self.assertEqual(get("Sales Invoice Item", rows[0], parent="Sales Invoice")["parent"], invoices[0])
			hidden = frappe.get_doc("Sales Invoice Item", rows[1])
			self.assertFalse(frappe.has_permission("Sales Invoice Item", doc=hidden))
			self.assertFalse(hidden.has_permission("read"))
			with self.assertRaises(frappe.PermissionError):
				hidden.check_permission("read")
			with self.assertRaises(frappe.PermissionError):
				get("Sales Invoice Item", rows[1], parent="Sales Invoice")
			hidden.parent = invoices[0]
			self.assertFalse(hidden.has_permission("read"))
		frappe.set_user(self.full)
		self.assertEqual(visible(), set(rows))
		for row, invoice in zip(rows, invoices, strict=True):
			self.assertEqual(get("Sales Invoice Item", row, parent="Sales Invoice")["parent"], invoice)
		self.assertFalse(frappe.get_doc("Sales Invoice Item", rows[1]).has_permission(
			"read", user="fsp-limited@example.com"
		))

	def names(self, doctype):
		return {
			"Plan Version": self.plan.name,
			"Plan Release": self.release.name,
		}.get(doctype) or frappe.db.get_value(doctype, {"plan_version": self.plan.name})

	def report(self, name, **filters):
		from financial_budget.overrides.query_report import run

		return run(name, filters=json.dumps(filters), ignore_prepared_report="true")

	def comparison(self):
		return self.report("Plan Comparison", plan_version=self.plan.name, view="Months")

	def statement(self):
		return self.report("Advanced Profit and Loss", **STATEMENT)

	def places(self):
		"""{place: call} of every way to a total of the company."""
		out = {
			"report Plan Comparison": self.comparison,
			"report Advanced Profit and Loss": self.statement,
			"API": self.read,
			"preview": lambda: revenue_plan.preview(self.draft.name, JAN),
		}
		for doctype in DOCUMENTS:
			doc = frappe.get_doc(doctype, self.names(doctype))
			out[f"document {doctype}"] = lambda doc=doc: doc.check_permission("read")
			out[f"print {doctype}"] = lambda doc=doc: frappe.get_print(doc=doc)
		return out

	def test_nobody_limited_to_a_part_of_the_sales(self):
		limits = {
			"Customer": NORTH,
			"Customer ": PERCENT,
			"Customer_Group": frappe.db.get_value("Customer", NORTH, "customer_group"),
			"Territory": frappe.db.get_value("Customer", NORTH, "territory"),
			"Item": next(iter(ITEMS)),
			"Item_Group": next(iter(ITEMS.values())),
		}
		places = self.places()
		for doctype, value in limits.items():
			frappe.set_user("Administrator")
			name = self.limited(**{doctype.strip(): value})
			frappe.set_user(name)
			for place, call in places.items():
				if place.endswith("Revenue Plan Detail"):
					continue  # below: a detail names its customer
				with self.subTest(limit=value, place=place), self.assertRaises(frappe.PermissionError):
					call()
			for doctype in DOCUMENTS[:4]:
				with self.subTest(limit=value, list=doctype):
					self.assertEqual(frappe.get_list(doctype, fields=["*"]), [])

	def test_the_tables_of_a_plan_asked_for_by_themselves(self):
		frappe.set_user(self.limited(Customer=NORTH))
		for parent, tables in TABLES.items():
			for table in tables:
				with self.subTest(table=table):
					self.assertEqual(frappe.get_list(table, parent_doctype=parent, fields=["*"]), [])
		frappe.set_user(self.full)
		self.assertTrue(frappe.get_list("Plan Release Target", parent_doctype="Plan Release"))
		self.assertTrue(frappe.get_list("Plan Rule", parent_doctype="Plan Version"))

	def test_details_of_the_own_customer_only(self):
		frappe.set_user(self.limited(Customer=NORTH))
		rows = frappe.get_list("Revenue Plan Detail", fields=["name", "customer"], limit_page_length=0)
		self.assertEqual({r.customer for r in rows}, {NORTH})
		other = frappe.db.get_value("Revenue Plan Detail", {"customer": CUSTOMERS[1]})
		total = frappe.db.get_value("Revenue Plan Detail", {"customer": ("is", "not set")})
		self.assertTrue(frappe.has_permission("Revenue Plan Detail", doc=rows[0].name))
		self.assertFalse(frappe.has_permission("Revenue Plan Detail", doc=other))
		self.assertFalse(frappe.has_permission("Revenue Plan Detail", doc=total))
		frappe.set_user(self.limited("fsp-percent@example.com", Customer=PERCENT))
		self.assertEqual(frappe.get_list("Revenue Plan Detail"), [])

	def test_details_of_the_own_group_of_customers_only(self):
		"""The group a detail keeps is the one of the day it was planned, written as text."""
		group = frappe.get_doc(
			doctype="Customer Group", customer_group_name="FSP 5% Own", parent_customer_group="All Customer Groups"
		).insert()
		frappe.db.set_value("Revenue Plan Detail", {"customer": NORTH}, "customer_group", group.name)
		frappe.set_user(self.limited("fsp-group@example.com", Customer_Group=group.name))
		rows = frappe.get_list("Revenue Plan Detail", fields=["name", "customer"], limit_page_length=0)
		self.assertEqual({r.customer for r in rows}, {NORTH})
		self.assertTrue(frappe.has_permission("Revenue Plan Detail", doc=rows[0].name))
		other = frappe.db.get_value("Revenue Plan Detail", {"customer": CUSTOMERS[1]})
		self.assertFalse(frappe.has_permission("Revenue Plan Detail", doc=other))

	def test_whoever_may_sees_the_same_figures(self):
		"""No limit, a limit to this company, one for documents that have no part in these figures, and the own
		employee record, which ERPNext gives to the user of every employee."""
		before = {
			"profit": base.total(self.read()),
			"plan": [r.get("amount") for r in self.comparison()["result"]],
			"statement": [r.get("plan") for r in self.statement()["result"]],
		}
		self.assertEqual(before["profit"], 5800)
		employee = frappe.get_doc(
			doctype="Employee",
			first_name="FSP Reader",
			company=COMPANY,
			gender=frappe.db.get_value("Gender", {}),
			date_of_birth="1990-01-01",
			date_of_joining="2020-01-01",
		).insert()
		for name in (
			self.full,
			self.limited("fsp-company@example.com", Company=COMPANY),
			self.limited("fsp-orders@example.com", Customer=NORTH, applicable_for="Sales Order"),
			self.limited("fsp-employee@example.com", Company=COMPANY, Employee=employee.name),
		):
			frappe.set_user(name)
			with self.subTest(user=name):
				for call in self.places().values():
					call()
				self.assertEqual(
					before,
					{
						"profit": base.total(self.read()),
						"plan": [r.get("amount") for r in self.comparison()["result"]],
						"statement": [r.get("plan") for r in self.statement()["result"]],
					},
				)
				for doctype in DOCUMENTS:
					self.assertIn(
						self.names(doctype), frappe.get_list(doctype, pluck="name", limit_page_length=0)
					)
			frappe.set_user("Administrator")

	def test_a_user_of_another_company(self):
		"""Sees their own company, and nothing of this one."""
		frappe.set_user(self.limited(Company="FB Test Co"))
		for doctype in DOCUMENTS:
			self.assertNotIn(self.names(doctype), frappe.get_list(doctype, pluck="name", limit_page_length=0))
			self.assertFalse(frappe.has_permission(doctype, doc=self.names(doctype)))
		self.assertRaises(frappe.PermissionError, self.read)
		self.assertRaises(frappe.PermissionError, self.comparison)
		self.assertTrue(
			self.report(
				"Advanced Profit and Loss",
				**{**STATEMENT, "company": "FB Test Co", "from_date": "2026-07-01", "to_date": "2026-07-31"},
			)["result"]
		)

	def test_a_limit_to_a_cost_center_stays_as_it_was(self):
		frappe.set_user(self.limited(Cost_Center=center("S01")))
		self.assertEqual(frappe.get_list("Plan Version"), [])
		self.assertEqual(
			{r.cost_center for r in frappe.get_list("Plan Line Item", fields=["cost_center"])},
			{center("S01")},
		)

	def test_the_words_say_why(self):
		frappe.set_user(self.limited(Customer=NORTH))
		for call in (self.comparison, self.statement, self.read):
			with self.assertRaises(frappe.PermissionError) as caught:
				call()
			self.assertIn("Customer", str(caught.exception))
			self.assertNotRegex(str(caught.exception), r"\d{3}")

	def test_a_supplier_and_a_group_of_companies(self):
		supplier = frappe.get_doc(
			doctype="Supplier",
			supplier_name="FSP Supplier",
			supplier_group=frappe.db.get_value("Supplier Group", {"is_group": 0}),
		).insert()
		frappe.set_user(self.limited(Supplier=supplier.name))
		self.assertRaises(frappe.PermissionError, self.statement)
		self.assertRaises(frappe.PermissionError, group_reporting.check_access)

	def test_somebody_else_asks_for_the_right_of_a_user(self):
		"""Frappe asks for another user too, when a document is shared or assigned."""
		name = self.limited(Customer=NORTH)
		for doctype in DOCUMENTS[:4]:
			self.assertFalse(frappe.has_permission(doctype, doc=self.names(doctype), user=name))
			self.assertTrue(frappe.has_permission(doctype, doc=self.names(doctype), user=self.full))

	def test_budget_columns_of_the_standard_report(self):
		from financial_budget.financial_budget import report_integration

		result = ([], [], None)
		with patch(
			"financial_budget.financial_budget.profit_and_loss.build", return_value=([], [], "budget")
		):
			ask = lambda: report_integration.enhance(
				"Profit and Loss Statement", frappe._dict(PERIOD), result, None
			)[2]  # noqa: E731
			frappe.set_user(self.limited(Customer=NORTH))
			self.assertIn("limited by Customer", ask())
			frappe.set_user(self.full)
			self.assertEqual(ask(), "budget")

	# results prepared before

	def prepare(self, name, **filters):
		"""What the worker does, here and now. Frappe commits in it, and that would keep the documents of this test."""
		with patch(f"{PREPARED}.enqueue"), patch.object(frappe.db, "commit"):
			prepared = make_prepared_report(name, filters)["name"]
			generate_report(prepared)
		self.assertEqual(frappe.db.get_value("Prepared Report", prepared, "status"), "Completed")
		return prepared

	def test_a_prepared_result(self):
		from financial_budget.overrides import query_report

		name = "Advanced Profit and Loss"
		frappe.db.set_value("Report", name, "prepared_report", 1)
		frappe.clear_document_cache("Report", name)
		self.addCleanup(frappe.clear_document_cache, "Report", name)
		frappe.set_user(self.full)
		prepared = self.prepare(name, **STATEMENT)
		ask = dict(STATEMENT, prepared_report_name=prepared)
		self.assertTrue(query_report.run(name, filters=json.dumps(ask))["result"])
		self.assertTrue(query_report.run(name, filters=json.dumps(STATEMENT))["result"])
		for limit in ({"Customer": NORTH}, {"Cost_Center": center("S01")}, {"Company": "FB Test Co"}):
			frappe.set_user("Administrator")
			limited = self.limited(**limit)
			frappe.set_user(limited)
			with self.subTest(limit=limit):
				self.assertRaises(frappe.PermissionError, query_report.run, name, filters=json.dumps(ask))
				self.assertFalse(query_report.run(name, filters=json.dumps(STATEMENT)).get("result"))
				self.assertFalse(frappe.has_permission("Prepared Report", doc=prepared))
				frappe.form_dict.update(report_name=name, filters=json.dumps(ask), file_format_type="Excel")
				self.assertRaises(frappe.PermissionError, query_report.export_query)
				attached = frappe.get_doc(
					"File", {"attached_to_doctype": "Prepared Report", "attached_to_name": prepared}
				)
				self.assertFalse(attached.has_permission("read"))

		# the one who had it prepared is limited afterwards
		frappe.set_user("Administrator")
		frappe.get_doc(doctype="User Permission", user=self.full, allow="Customer", for_value=NORTH).insert()
		frappe.set_user(self.full)
		self.assertFalse(query_report.run(name, filters=json.dumps(STATEMENT)).get("result"))
		self.assertRaises(frappe.PermissionError, self.statement)
		self.assertRaises(frappe.PermissionError, query_report.run, name, filters=json.dumps(ask))

	def test_prepared_results_of_other_apps_are_left_alone(self):
		self.assertTrue(access.is_ours("Plan Comparison"))
		self.assertFalse(access.is_ours("General Ledger"))
		frappe.set_user(self.limited(Customer=NORTH))
		access.check_prepared("General Ledger", json.dumps({"prepared_report_name": "no such"}))

	def test_the_policy_reads_what_the_plan_is_made_of(self):
		"""Every commercial link of the detail is one of the dimensions of the rule."""
		plain = {"Company", "Account", "Cost Center", "Plan Version", "Currency", "DocType"}
		links = {f.options for f in frappe.get_meta("Revenue Plan Detail").get_link_fields()}
		self.assertEqual(links - plain - set(access.SALES), set())
		self.assertIn("Customer", access.parties())
		self.assertNotIn("Employee", access.parties())
		self.assertEqual(readers.restricted_scope(user=self.limited(Customer=NORTH)), ["Customer"])


# the cases of the base class are in its own file
for _name in [n for n in dir(base.TestReleasedPlan) if n.startswith("test_")]:
	setattr(
		TestWhoSeesTheWholeCompany, _name, None
	) if _name not in TestWhoSeesTheWholeCompany.__dict__ else None
