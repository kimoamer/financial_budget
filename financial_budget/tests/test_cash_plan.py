"""Cash Plan: when the plan's income and expense are received and paid, and the balance sheet that follows.

Hand figures (test_release's ledger): 8,600 in the bank at the end of August 2026, 7,200 of it earlier profit;
then sales of 1,000 and rent of 400 a month. Sales carry 10% tax and are collected 60% in the month and 40% in
the next; rent is paid the month after; the tax is paid the month after.
  September: receives 660. October to June: receives 1,100, pays 400 rent and 100 tax.
  June: 8,600 + 660 + 9 x 600 = 14,660, with 440 to collect, 400 to pay and 100 tax due.
Everything is rolled back."""

import unittest
from unittest.mock import patch

import frappe
from erpnext.accounts.report.cash_flow import cash_flow as report
from frappe.utils import flt, getdate

from financial_budget.financial_budget import cash_plan as engine
from financial_budget.tests import fixtures
from financial_budget.tests.fixtures import COMPANY, acc
from financial_budget.tests.test_planning import RENT, SALES, A, B, rule, user
from financial_budget.tests.test_release import TestRelease as Base

CASH, DEBTORS, CREDITORS = acc("FB Cash"), acc("FB Debtors"), acc("FB Creditors")
TAX, LOAN, CAPITAL = acc("FB Tax"), acc("FB Loan"), acc("FB Capital")
TREASURY = "erpnext_cash_management"


class TestPercentages(unittest.TestCase):
	def test_reads_lists_that_add_up(self):
		self.assertEqual(engine.percentages("60, 40%"), [60, 40])
		self.assertEqual(engine.percentages("0، 100"), [0, 100])
		self.assertEqual(engine.percentages("", whole=False), [])
		for text, whole in (
			("60, 30", True),
			("", True),
			("120, -20", True),
			("60 40", True),
			("80, 30", False),
		):
			with self.assertRaises(ValueError, msg=text):
				engine.percentages(text, whole)


class TestCashPlan(Base):
	def setUp(self):
		super().setUp()
		if not frappe.db.exists("Account", TAX):
			frappe.get_doc(
				doctype="Account",
				account_name="FB Tax",
				parent_account=acc("FB Liabilities"),
				company=COMPANY,
			).insert()
		self.timing = frappe.get_doc(
			doctype="Cash Timing",
			company=COMPANY,
			cash_account=CASH,
			retained_account=CAPITAL,
			receivable_account=DEBTORS,
			receivable_category="FB Collections",
			payable_account=CREDITORS,
			payable_category="FB Payments",
			tax_account=TAX,
			tax_category="FB Taxes",
			tax_months=1,
			rules=[
				{
					"account": acc("FB Operating Income"),
					"category": "FB Collections",
					"schedule": "60, 40",
					"tax_percent": 10,
				},
				{"account": RENT, "category": "FB Payments", "schedule": "0, 100"},
			],
		).insert()

	def cash(self, source, submit=True, **fields):
		doc = frappe.get_doc(doctype="Cash Plan", plan_version=source.name, **fields).insert()
		if submit:
			if doc.gaps:
				doc.update({"gaps_accepted": 1, "gaps_reason": "Test"})
				doc.save()
			doc.submit()
			doc.reload()
		return doc

	def balances(self, doc, date="2027-06-30"):
		return {
			r.account: r.planned_closing_balance
			for r in frappe.get_doc("Budgeted Balance Sheet", doc.balance_sheet).accounts
			if getdate(r.period_end_date) == getdate(date) and flt(r.planned_closing_balance)
		}

	def in_force(self):
		return frappe.get_all(
			"Budgeted Balance Sheet", filters={"company": COMPANY, "docstatus": 1}, pluck="name"
		)

	def differences(self):
		result, _original = fixtures.run(report, fixtures.filters())
		row = next(r for r in result[1] if r and r.get("section") == frappe._("Unreconciled Difference"))
		return row["fb_status"], result

	def test_cash_by_month_and_the_balance_sheet_that_follows(self):
		ledger = frappe.db.count("GL Entry")
		doc = self.cash(self.approved())
		self.assertEqual((doc.status, doc.problems, doc.gaps), ("Active", "", ""))
		self.assertEqual(
			[(m.receipts, m.payments, m.closing) for m in doc.months],
			[(660, 0, 9260), *[(1100, 500, 9260 + 600 * n) for n in range(1, 10)]],
		)
		self.assertEqual((doc.closing_cash, doc.lowest_cash, doc.after_year), (14660, 9260, -60))
		self.assertEqual(
			self.balances(doc), {CASH: 14660, DEBTORS: 440, CREDITORS: 400, TAX: 100, CAPITAL: 7200}
		)
		sheet = frappe.get_doc("Budgeted Balance Sheet", doc.balance_sheet)
		self.assertEqual(len(sheet.periods), 12)
		self.assertTrue(all(not p.difference for p in sheet.periods))
		self.assertEqual(sheet.periods[-1].planned_profit_loss, 7400)
		self.assertEqual(self.differences()[0], "Reconciled")
		self.assertEqual(frappe.db.count("GL Entry"), ledger)

	def test_loans_and_amounts_without_cash(self):
		depreciation, gathered = acc("FB Depreciation"), acc("FB Acc Depreciation")
		self.timing.append(
			"rules", {"account": depreciation, "treatment": "No Cash", "balance_account": gathered}
		)
		self.timing.minimum_cash = 60000
		self.timing.save()
		amount = rule("Monthly Amount", depreciation, B, amount=120)
		source = self.approved(rules=[amount])
		self.release(source)  # the report adds depreciation back from ERPNext's Budget
		loan = {"category": "FB Loans", "account": LOAN, "section": "Financing", "reason": "Test"}
		doc = self.cash(
			source,
			items=[
				{**loan, "date": "2026-10-05", "direction": "Cash In", "amount": 50000},
				{**loan, "date": "2027-01-05", "direction": "Cash Out", "amount": 20000},
			],
		)
		self.assertIn("Cash is short of the least to keep", doc.gaps)
		self.assertEqual(doc.closing_cash, 14660 + 30000)
		held = self.balances(doc)
		self.assertEqual((held[LOAN], held[gathered]), (30000, -1200))
		status, result = self.differences()
		self.assertEqual(status, "Reconciled")
		financing = next(
			r for r in result[1] if r and r.get("section") == "'" + frappe._("Net Cash from Financing") + "'"
		)
		self.assertIn(50000, financing.values())

	def test_open_invoices_follow_their_due_dates(self):
		for doctype, name in (("Customer", "FB Customer"), ("Item", "FB Service")):
			if not frappe.db.exists(doctype, name):
				values = {
					"Customer": {
						"customer_name": name,
						"customer_group": leaf("Customer Group"),
						"territory": leaf("Territory"),
					},
					"Item": {
						"item_code": name,
						"item_group": leaf("Item Group"),
						"is_stock_item": 0,
						"stock_uom": "Nos",
					},
				}[doctype]
				frappe.get_doc(doctype=doctype, **values).insert()
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", None)
		invoice = frappe.get_doc(
			doctype="Sales Invoice",
			company=COMPANY,
			customer="FB Customer",
			posting_date="2026-08-05",
			set_posting_time=1,
			debit_to=DEBTORS,
			currency="EGP",
			conversion_rate=1,
			cost_center=A,
			items=[
				{"item_code": "FB Service", "qty": 1, "rate": 900, "income_account": SALES, "cost_center": A}
			],
			payment_schedule=[
				{"due_date": due, "invoice_portion": share, "payment_amount": 900 * share / 100}
				for due, share in (("2026-08-20", 40), ("2026-10-15", 30), ("2027-08-15", 30))
			],
		).insert()
		invoice.submit()
		party = {"party_type": "Customer", "party": "FB Customer"}
		against = {"reference_type": "Sales Invoice", "reference_name": invoice.name}
		fixtures.journal("2026-08-25", [(CASH, 160, 0), (DEBTORS, 0, 160, {**party, **against})])
		fixtures.journal("2026-08-26", [(CASH, 70, 0), (DEBTORS, 0, 70, {**party, "is_advance": "Yes"})])
		self.assertEqual(
			sorted(engine.open_instalments(COMPANY, "Receivable", "2026-08-31"), key=lambda r: (r[2], r[1])),
			[
				(DEBTORS, getdate("2026-08-31"), -70),
				(DEBTORS, getdate("2026-08-20"), 200),
				(DEBTORS, getdate("2026-10-15"), 270),
				(DEBTORS, getdate("2027-08-15"), 270),
			],
		)
		self.timing.receivable_overdue = "50"
		self.timing.save()
		doc = self.cash(self.approved(), submit=False)
		found = {str(r.to_date): r.amount for r in doc.lines if r.source == "Open Balances"}
		# 200 - 70 advance are overdue: half of it is expected in September
		self.assertEqual(found, {"2026-09-30": 65, "2026-10-31": 270})
		self.assertIn("Overdue from customers", doc.gaps)

	def test_a_later_plan_replaces_it_and_reversal_brings_it_back(self):
		first = self.cash(self.approved())
		sheet = first.balance_sheet
		second = self.cash(self.approved(), items=[self.loan()])
		first.reload()
		self.assertEqual(
			(first.status, second.status, second.previous_plan), ("Superseded", "Active", first.name)
		)
		self.assertEqual(self.in_force(), [second.balance_sheet])
		self.assertRaises(frappe.ValidationError, first.cancel)
		for _again in range(2):  # a second round must not bring the adjustments back twice
			second.cancel()
			first.reload()
			self.assertEqual(first.status, "Active")
			self.assertEqual(self.in_force(), [first.balance_sheet])
			self.assertNotEqual(first.balance_sheet, sheet)
			self.assertEqual(self.balances(first)[CASH], 14660)
			self.assertEqual(self.differences()[0], "Reconciled")
			second = self.cash(frappe.get_doc("Plan Version", second.plan_version), items=[self.loan()])
		second.cancel()
		first.reload()
		first.cancel()
		self.assertEqual(self.in_force(), [])

	@staticmethod
	def loan():
		return {
			"date": "2026-10-05", "direction": "Cash In", "amount": 500, "category": "FB Loans",
			"account": LOAN, "section": "Financing", "reason": "Test",
		}  # fmt: skip

	def test_a_failure_changes_nothing(self):
		first = self.cash(self.approved())
		second = self.cash(self.approved(), submit=False)
		frappe.db.savepoint("before_failure")
		with patch.object(type(second), "write_sheet", side_effect=frappe.ValidationError("stopped")):
			self.assertRaises(frappe.ValidationError, second.submit)
		frappe.db.rollback(save_point="before_failure")
		self.assertEqual(self.in_force(), [first.balance_sheet])

	def test_what_stops_it(self):
		self.assertIn("is not approved", self.cash(fresh_plan(), submit=False).problems)
		source = self.approved()
		draft = self.cash(source, submit=False)
		self.timing.rules = self.timing.rules[:1]
		self.timing.save()
		self.assertRaisesRegex(frappe.ValidationError, "figures changed", draft.submit)
		frappe.db.rollback(save_point="release_test")

	def test_what_must_be_resolved(self):
		self.timing.rules = self.timing.rules[:1]
		self.timing.retained_account = None
		self.timing.save()
		doc = self.cash(self.approved(), submit=False)
		self.assertEqual(doc.status, "Blocked")
		self.assertIn(f"no row for: {RENT}", doc.problems)
		self.assertIn("Profit of earlier years, 7,200.00", doc.problems)
		self.assertRaisesRegex(frappe.ValidationError, "no row for", doc.submit)

	def test_an_asset_used_up_without_a_purchase_is_shown(self):
		self.timing.rules[1].update({"treatment": "No Cash", "balance_account": acc("FB Equipment")})
		self.timing.save()
		doc = self.cash(self.approved(), submit=False)
		self.assertIn(
			f"Goes below zero, so a purchase or another movement is missing: {acc('FB Equipment')}", doc.gaps
		)

	def test_timing_is_checked(self):
		for change in (
			{"schedule": "60, 30"},
			{"account": CASH},
			{"treatment": "No Cash", "balance_account": SALES},
			{"treatment": "No Cash", "balance_account": None},
		):
			timing = frappe.get_doc("Cash Timing", COMPANY)
			timing.rules[0].update(change)
			self.assertRaises(frappe.ValidationError, timing.save)

	def test_rights(self):
		source = self.approved()
		frappe.set_user(user("fb.cash.user@example.com", "Accounts User"))
		doc = self.cash(source, submit=False)
		self.assertIn("You need the right to", doc.problems)
		self.assertRaises(frappe.PermissionError, doc.submit)

	def test_cash_budget_needs_its_app(self):
		if TREASURY in frappe.get_installed_apps():
			self.skipTest("Cash Management is installed")
		self.assertRaisesRegex(
			frappe.ValidationError, "needs the app", self.cash, self.approved(), submit=False, to_treasury=1
		)

	def test_cash_budget_is_set_then_revised_then_restored(self):
		if TREASURY not in frappe.get_installed_apps():
			self.skipTest("Cash Management is not installed")
		source = self.approved()
		draft = self.cash(source, submit=False, to_treasury=1)
		self.assertIn("Not an enabled Liquidity Category", draft.problems)
		for name, direction, kind in (
			("FB Collections", "Inflow", "Operating"),
			("FB Payments", "Outflow", "Operating"),
			("FB Taxes", "Outflow", "Operating"),
			("FB Loans", "Inflow", "Financing"),
		):
			frappe.get_doc(
				doctype="Liquidity Category",
				category_name=name,
				direction=direction,
				category_type=kind,
				enabled=1,
			).insert()
		draft.save()
		draft.submit()
		first = frappe.get_doc("Cash Budget", draft.cash_budget)
		self.assertEqual(
			(first.docstatus, first.control_mode, first.total_inflows, first.total_outflows),
			(1, "Warn", 10560, 4500),
		)
		source = self.approved()
		self.assertIn("would stay as it is", self.cash(source, submit=False).problems)
		second = self.cash(source, to_treasury=1, items=[self.loan()])
		self.assertEqual(second.cash_budget, first.name)
		self.assertEqual(self.planned(first), 10560 + 500)
		second.cancel()
		self.assertEqual(self.planned(first), 10560)
		draft.reload()
		self.assertEqual((draft.status, draft.cash_budget), ("Active", first.name))
		draft.cancel()
		self.assertEqual(frappe.db.get_value("Cash Budget", first.name, "docstatus"), 2)

	@staticmethod
	def planned(budget):
		budget.reload()
		return sum(r.revised_amount for r in budget.budget_lines if r.direction == "Inflow")


def leaf(doctype):
	return frappe.db.get_value(doctype, {"is_group": 0})


def fresh_plan():
	from financial_budget.tests.test_planning import plan

	return plan(scenario="Base")


# the cases of the class it takes its ledger and helpers from are not run a second time
for name in [n for n in vars(Base) if n.startswith("test_")]:
	if name not in vars(TestCashPlan):
		setattr(TestCashPlan, name, None)
del Base
