"""Group Statement and Intercompany Matching: two companies, two currencies, what is between them taken off.

Hand figures at the end of August 2026 (second month), in EGP. One USD is 48 at the end of July and 52 at the end
of August: income and expense at 50, balances at 52.
  Parent, EGP: sales 1,000 and rent 400 in July; 10,400 paid for the capital of the subsidiary; a service of 5,200
  sold to it on credit. Profit 5,800.
  Subsidiary, USD: capital 200 received; sales 300 in cash; the parent's service, 100, on credit.
  Profit 200 = 10,000 at 50, and 400 of translation difference up to 52.
Everything is rolled back."""

import frappe
from frappe.desk.query_report import run as run_report
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.financial_budget import group_reporting
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.tests import fixtures
from financial_budget.tests.fixtures import COMPANY, FY, acc
from financial_budget.tests.test_planning import RENT, SALES, SERVICES, A, B, entry, user

SUB, GROUP = "FB Group Sub", "FB Test Group"
CASH, DEBTORS, CAPITAL = acc("FB Cash"), acc("FB Debtors"), acc("FB Capital")


def sub(name):
	return f"{name} - FGS"


def mapping(company, rules, template=None):
	frappe.get_doc(
		doctype="Financial Statement Mapping",
		company=company,
		template="Manufacturing v1",
		pl_template=template,
		sign_policy_mode="Deterministic",
		overlap_policy_mode="Normalized",
		policy_review_note="Test",
		rules=[{"account": a, "report_line": line} for a, line in rules.items()],
	).insert()


class TestGroupReporting(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", None)
		fixtures.setup_company()
		cls.subsidiary()
		for day, rate in (("2026-07-31", 48), ("2026-08-31", 52)):
			frappe.get_doc(
				doctype="Currency Exchange",
				date=day,
				from_currency="USD",
				to_currency="EGP",
				exchange_rate=rate,
				for_buying=1,
				for_selling=1,
			).insert()
		if not frappe.db.exists("Account", acc("FB Investment")):
			frappe.get_doc(
				doctype="Account",
				account_name="FB Investment",
				parent_account=acc("FB Fixed Assets"),
				company=COMPANY,
			).insert()
		entry("2026-07-10", SALES, 1000, A)
		entry("2026-07-10", RENT, 400, B)
		fixtures.journal("2026-07-05", [(acc("FB Investment"), 10400, 0), (CASH, 0, 10400)])
		fixtures.journal("2026-07-05", [(sub("Cash"), 200, 0), (sub("Capital Stock"), 0, 200)], SUB)
		fixtures.journal("2026-07-15", [(sub("Cash"), 300, 0), (sub("Sales"), 0, 300)], SUB)
		cls.trade()
		mapping(
			COMPANY,
			{
				SALES: "REV_LOCAL",
				SERVICES: "OI",
				RENT: "OPEX_ADMIN",
				CASH: "BS_CASH",
				DEBTORS: "BS_RECEIVABLE",
				acc("FB Investment"): "BS_NONCURRENT_OTHER",
				CAPITAL: "BS_CAPITAL",
			},
		)
		mapping(
			SUB,
			{
				sub("Sales"): "REV_SUB",
				sub("Administrative Expenses"): "OPEX_ADMIN",
				sub("Cash"): "BS_CASH",
				sub("Creditors"): "BS_PAYABLE",
				sub("Capital Stock"): "BS_CAPITAL",
			},
			cls.template(),
		)

	@staticmethod
	def subsidiary():
		if not frappe.db.exists("Company", SUB):
			frappe.get_doc(
				doctype="Company",
				company_name=SUB,
				abbr="FGS",
				default_currency="USD",
				country="Egypt",
				create_chart_of_accounts_based_on="Standard Template",
				chart_of_accounts="Standard",
			).insert()
		fixtures._fiscal_years(SUB)

	@staticmethod
	def trade():
		def leaf(doctype):
			return frappe.db.get_value(doctype, {"is_group": 0})

		frappe.get_doc(
			doctype="Item", item_code="FB Group Service", item_group=leaf("Item Group"), is_stock_item=0, stock_uom="Nos"
		).insert()
		customer = frappe.get_doc(
			doctype="Customer",
			customer_name="FB Sub as Customer",
			customer_group=leaf("Customer Group"),
			territory=leaf("Territory"),
			is_internal_customer=1,
			represents_company=SUB,
			companies=[{"company": COMPANY}],
		).insert()
		supplier = frappe.get_doc(
			doctype="Supplier",
			supplier_name="FB Parent as Supplier",
			supplier_group=leaf("Supplier Group"),
			is_internal_supplier=1,
			represents_company=COMPANY,
			companies=[{"company": SUB}],
		).insert()
		item = {"item_code": "FB Group Service", "qty": 1}
		for values in (
			dict(
				doctype="Sales Invoice",
				company=COMPANY,
				customer=customer.name,
				debit_to=DEBTORS,
				currency="EGP",
				cost_center=A,
				items=[{**item, "rate": 5200, "income_account": SERVICES, "cost_center": A}],
			),
			dict(
				doctype="Purchase Invoice",
				company=SUB,
				supplier=supplier.name,
				credit_to=sub("Creditors"),
				currency="USD",
				cost_center=sub("Main"),
				items=[
					{
						**item,
						"rate": 100,
						"expense_account": sub("Administrative Expenses"),
						"cost_center": sub("Main"),
					}
				],
			),
		):
			frappe.get_doc(
				posting_date="2026-08-10", set_posting_time=1, due_date="2026-09-10", conversion_rate=1, **values
			).insert().submit()

	@staticmethod
	def template():
		"""The built-in statement with one line under another code."""
		doc = frappe.get_doc(
			doctype="Financial Statement Template",
			template_name="FB Sub Statement",
			statement_type=st.PL,
			version="1",
			status="Active",
			lines=[
				{k: v.replace("REV_LOCAL", "REV_SUB") if isinstance(v, str) else v for k, v in line.items()}
				for line in st.legacy_lines()
			],
		)
		return doc.insert().name

	def setUp(self):
		frappe.db.savepoint("group_test")
		self.group = frappe.get_doc(
			doctype="Reporting Group",
			group_name=GROUP,
			currency="EGP",
			translation_line="BS_RETAINED",
			companies=[{"company": COMPANY}, {"company": SUB}],
			lines=[{"company": SUB, "line_code": "REV_SUB", "group_line": "REV_EXPORT"}],
			accounts=[
				{
					"company": COMPANY,
					"account": acc("FB Investment"),
					"counterpart": SUB,
					"kind": "Investment and Capital",
				},
				{
					"company": SUB,
					"account": sub("Capital Stock"),
					"counterpart": COMPANY,
					"kind": "Investment and Capital",
				},
			],
		).insert()
		self.group.add_missing_lines()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="group_test")

	def matching(self, submit=True, **fields):
		doc = frappe.get_doc(
			doctype="Intercompany Matching", reporting_group=GROUP, fiscal_year=FY, month=2, **fields
		).insert()
		if submit:
			if doc.gaps:
				doc.update({"gaps_accepted": 1, "gaps_reason": "Test"})
				doc.save()
			doc.submit()
		return doc

	def statement(self, statement="Profit and Loss", **filters):
		result = run_report(
			"Group Statement",
			{"reporting_group": GROUP, "fiscal_year": FY, "month": 2, "statement": statement, **filters},
		)
		rows = [r for r in result["result"] if isinstance(r, dict)]
		return {
			r["line_code"]: [flt(r.get(c), 2) for c in ("c0", "c1", "combined", "eliminations", "group_total")]
			for r in rows
			if r.get("c0") is not None or r.get("combined") is not None
		}, result

	def test_companies_under_the_lines_and_currency_of_the_group(self):
		lines, result = self.statement()
		self.assertEqual(lines["REV_LOCAL"], [1000, 0, 1000, 0, 1000])
		self.assertEqual(lines["REV_EXPORT"], [0, 15000, 15000, 0, 15000])  # through the dictionary
		self.assertEqual(lines["OPEX_ADMIN"], [400, 5000, 5400, 0, 5400])
		self.assertEqual(lines["NET_PROFIT"], [5800, 10000, 15800, 0, 15800])
		self.assertIn("Nothing is eliminated", result["message"])
		lines, result = self.statement("Balance Sheet")
		self.assertEqual(lines["BS_YEAR_PROFIT"], [5800, 10000, 15800, 0, 15800])
		self.assertEqual(lines["BS_RETAINED"], [0, 400, 400, 0, 400])
		self.assertEqual(lines["BS_TOTAL_ASSETS"], [5800, 26000, 31800, 0, 31800])
		self.assertEqual(lines["BS_TOTAL_FINANCE"], lines["BS_TOTAL_ASSETS"])
		self.assertIn("closing rate 52", result["message"])

	def test_each_company_equals_its_own_statement(self):
		lines, _result = self.statement(companies=[COMPANY])
		own = run_report("Advanced Profit and Loss", {"company": COMPANY, "fiscal_year": FY, "month": 2, "view": "YTD"})
		for row in own["result"]:
			if isinstance(row, dict) and row.get("line_code") in lines and not row.get("account"):
				self.assertEqual(lines[row["line_code"]][0], flt(row["actual"], 2), row["line_code"])

	def test_only_the_agreed_part_is_eliminated(self):
		doc = self.matching()
		self.assertEqual(
			[(p.kind, p.company, p.amount, p.counterpart_amount, p.eliminated, p.difference) for p in doc.pairs],
			[
				("Balances", COMPANY, 5200, 5200, 5200, 0),
				("Income and Expense", COMPANY, 5200, 5000, 5000, 200),
				("Investment and Capital", COMPANY, 10400, 10400, 10400, 0),
			],
		)
		self.assertIn("a difference of", doc.gaps)
		lines, result = self.statement(show_detail=1)
		self.assertIn(doc.name, result["message"])
		self.assertNotIn("books changed", result["message"])
		lines, _result = self.statement()
		self.assertEqual(lines["OI"], [5200, 0, 5200, -5000, 200])
		self.assertEqual(lines["OPEX_ADMIN"], [400, 5000, 5400, -5000, 400])
		self.assertEqual(lines["NET_PROFIT"], [5800, 10000, 15800, 0, 15800])
		lines, _result = self.statement("Balance Sheet")
		self.assertEqual(lines["BS_RECEIVABLE"][-2:], [-5200, 0])
		self.assertEqual(lines["BS_PAYABLE"][-2:], [-5200, 0])
		self.assertEqual(lines["BS_CAPITAL"][-2:], [-10400, 0])
		self.assertEqual(lines["BS_TOTAL_ASSETS"][-1], 16200)
		self.assertEqual(lines["BS_TOTAL_FINANCE"][-1], 16200)
		doc.cancel()
		self.assertEqual(self.statement()[0]["OI"], [5200, 0, 5200, 0, 5200])

	def test_a_change_in_the_books_is_told(self):
		self.matching()
		fixtures.journal("2026-08-20", [(acc("FB Investment"), 100, 0), (CASH, 0, 100)])
		self.assertIn("The books changed after", self.statement()[1]["message"])

	def test_other_eliminations_must_balance(self):
		entries = [{"group_line": "COGS_RAW", "amount": 300, "reason": "Profit in stock"}]
		doc = self.matching(submit=False, entries=entries)
		self.assertIn("Other eliminations change assets by", doc.problems)
		doc.append("entries", {"group_line": "BS_NONCURRENT_OTHER", "amount": -300, "reason": "Profit in stock"})
		doc.update({"gaps_accepted": 1, "gaps_reason": "Test"})
		doc.save()
		doc.update({"gaps_accepted": 1})
		doc.save()
		doc.submit()
		self.assertEqual(self.statement()[0]["NET_PROFIT"], [5800, 10000, 15800, -300, 15500])
		lines, _result = self.statement("Balance Sheet")
		self.assertEqual(lines["BS_YEAR_PROFIT"][-1], 15500)
		self.assertEqual(lines["BS_TOTAL_ASSETS"][-1], lines["BS_TOTAL_FINANCE"][-1])

	def test_a_line_missing_from_the_dictionary_is_shown(self):
		self.group.lines = []
		self.group.save()
		lines, result = self.statement()
		self.assertEqual(lines["UNCL_INCOME"], [0, 15000, 15000, 0, 15000])
		self.assertEqual(lines["NET_PROFIT"][2], 15800)
		self.assertIn("REV_SUB", result["message"])
		self.assertIn("Lines missing from the group's dictionary", self.matching(submit=False).problems)

	def test_a_rate_is_never_guessed(self):
		frappe.db.delete("Currency Exchange", {"from_currency": "USD", "to_currency": "EGP"})
		frappe.db.delete("Currency Exchange", {"from_currency": "EGP", "to_currency": "USD"})
		self.assertRaisesRegex(frappe.ValidationError, "No Currency Exchange", self.statement)
		self.assertEqual(group_reporting.exchange_rate("EGP", "EGP", "2026-08-31")[0], 1)

	def test_a_company_the_user_may_not_read(self):
		self.matching()
		email = user("fb.group@example.com", "Accounts User")
		frappe.get_doc(
			doctype="User Permission", user=email, allow="Company", for_value=COMPANY, apply_to_all_doctypes=1
		).insert()
		frappe.set_user(email)
		lines, result = self.statement()
		self.assertEqual([c["label"] for c in result["columns"]][1:3], [COMPANY, "Sum of Companies"])
		self.assertNotIn(SUB, frappe.as_json(result["result"]))
		self.assertIn("1 of 2 companies", result["message"])
		self.assertEqual(lines["OI"][3], 0)
		self.assertEqual(frappe.get_list("Intercompany Matching"), [])
		self.assertRaises(frappe.PermissionError, self.matching, submit=False)

	def test_the_group_is_checked(self):
		for values in (
			{"translation_line": None},
			{"translation_line": "BS_CASH"},
			{"lines": [{"company": SUB, "line_code": "REV_SUB", "group_line": "OPEX_ADMIN"}]},
			{"lines": [{"company": SUB, "line_code": "REV_LOCAL", "group_line": "REV_LOCAL"}]},
			{"accounts": [{"company": COMPANY, "account": sub("Cash"), "counterpart": SUB, "kind": "Balances"}]},
			{"accounts": [{"company": COMPANY, "account": CASH, "counterpart": COMPANY, "kind": "Balances"}]},
		):
			doc = frappe.get_doc("Reporting Group", GROUP)
			doc.update(values)
			self.assertRaises(frappe.ValidationError, doc.save)
