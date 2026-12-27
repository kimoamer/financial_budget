"""Plan Release: an approved plan becomes ERPNext's limits, replaces the ones before, and can be taken back.

Hand figures (test_planning's ledger): sales 1,100 in July and August then 1,000 a month; rent 400 a month.
Everything is rolled back."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.budget.budget import BudgetError, get_accumulated_monthly_budget
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_months, flt, getdate

from financial_budget.financial_budget import release
from financial_budget.financial_budget.advanced_statements.sign_policy import Resolver
from financial_budget.financial_budget.budget_reader import get_budget_segments
from financial_budget.financial_budget.doctype.planning_schedule import planning_schedule
from financial_budget.tests import fixtures
from financial_budget.tests import revenue_source as rs
from financial_budget.tests.fixtures import COMPANY, FY, acc
from financial_budget.tests.test_planning import (
	RENT,
	SALES,
	SERVICES,
	A,
	B,
	amounts,
	change,
	entry,
	plan,
	user,
)

YEAR = (getdate("2026-07-01"), getdate("2027-06-30"))


class TestRelease(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		rs.setup()  # another company
		fixtures.setup_company()
		for i in range(12):
			day = add_months("2025-07-10", i)
			entry(day, SALES, 1000, A)
			entry(day, RENT, 400, B)
		for day in ("2026-07-10", "2026-08-10"):
			entry(day, SALES, 1100, A)
			entry(day, RENT, 400, B)
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", "2026-08-31")
		frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 0)

	def setUp(self):
		frappe.db.savepoint("release_test")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="release_test")
		frappe.clear_cache(doctype="Financial Budget Settings")

	def approved(self, **fields):
		doc = plan(**{"scenario": "Base", **fields})
		if doc.gaps:
			doc.update({"gaps_accepted": 1, "gaps_reason": "Test"})
			doc.save()
		doc.send_for_review()
		doc.submit()
		return doc

	def release(self, source, submit=True, accept=True, **fields):
		doc = frappe.get_doc(doctype="Plan Release", plan_version=source.name, **fields).insert()
		if accept and doc.gaps:
			doc.update({"gaps_accepted": 1, "gaps_reason": "Test"})
			doc.save()
		if submit:
			doc.submit()
			doc.reload()
		return doc

	def held(self):
		"""{account: months} as Financial Budget's reports read the submitted Budgets."""
		segments, _notes = get_budget_segments(COMPANY, "Cost Center", *YEAR)
		return {account: [flt(v, 2) for _s, _e, v in rows] for account, rows in segments.items()}

	def test_limits_are_the_plan_month_by_month(self):
		doc = self.release(self.approved())
		self.assertEqual(
			(doc.status, doc.budgets, doc.income, doc.expense, doc.left_out), ("Active", 2, 12200, 4800, 0)
		)
		self.assertEqual(self.held(), {SALES: [1100, 1100, *[1000] * 10], RENT: [400] * 12})
		sales = next(t for t in doc.targets if t.income)
		self.assertEqual(
			flt(get_accumulated_monthly_budget(sales.monthly_distribution, "2026-08-31", FY, 12200), 2), 2200
		)
		self.assertIsNone(next(t for t in doc.targets if t.expense).monthly_distribution)  # equal months
		self.assertRaises(frappe.LinkExistsError, frappe.get_doc("Budget", sales.budget).cancel)

	def test_erpnext_enforces_them(self):
		self.release(self.approved(), monthly_action="Stop")
		entry("2026-09-10", RENT, 400, B)  # 1,200 to September
		self.assertRaises(BudgetError, entry, "2026-09-11", RENT, 1, B)

	def test_sales_and_production_are_never_stopped(self):
		"""A delivery posts its own cost: it may pass the plan, and the reports still show the limit."""
		frappe.db.set_value("Account", RENT, "account_type", "Cost of Goods Sold")
		self.release(self.approved(), annual_action="Stop", monthly_action="Stop")
		entry("2026-09-10", RENT, 9000, B)
		self.assertEqual(self.held()[RENT], [400] * 12)

	def test_year_only(self):
		doc = self.release(self.approved(), submit=False, accept=False, monthly_limits="Year Only")
		self.assertIn("1 limits differ between months", doc.gaps)
		self.assertRaisesRegex(frappe.ValidationError, "Accept these points", doc.submit)
		doc.reload()
		doc.update({"gaps_accepted": 1, "gaps_reason": "Known"})
		doc.save()
		doc.submit()
		self.assertEqual(self.held()[SALES], [1016.67] * 12)

	def test_a_new_plan_replaces_the_limits_and_reversal_puts_them_back(self):
		source = self.approved()
		first = self.release(source)
		old = {t.budget for t in first.targets}
		second_plan = frappe.get_doc("Plan Version", source.new_version())
		second_plan.append("adjustments", change("Target Amount", RENT, B, value=5800))
		second_plan.save()
		second_plan.send_for_review()
		second_plan.submit()
		self.assertIn("is newer", self.release(source, submit=False).problems)
		second = self.release(second_plan)
		first.reload()
		self.assertEqual((first.status, second.previous_release), ("Superseded", first.name))
		self.assertEqual(self.held()[RENT], [400, 400, *[500] * 10])
		self.assertEqual({frappe.db.get_value("Budget", b, "docstatus") for b in old}, {2})
		second.cancel()
		first.reload()
		self.assertEqual((first.status, second.reload().status), ("Active", "Reversed"))
		self.assertEqual(self.held(), {SALES: [1100, 1100, *[1000] * 10], RENT: [400] * 12})
		self.assertFalse(old & {t.budget for t in first.targets})
		self.assertEqual(release.active_release(COMPANY, FY), first.name)
		first.cancel()
		self.assertEqual(self.held(), {})

	def test_a_failure_leaves_the_old_limits(self):
		source = self.approved()
		self.release(source)
		before = self.held()
		again = self.release(source, submit=False)
		self.assertIn("already released this plan", again.gaps)
		frappe.db.savepoint("failed_release")  # what a request does on an error
		with patch.object(release, "verify", side_effect=frappe.ValidationError("no connection")):
			self.assertRaises(frappe.ValidationError, again.submit)
		frappe.db.rollback(save_point="failed_release")
		self.assertEqual(self.held(), before)
		note = frappe.db.after_rollback._functions.pop()
		with patch.object(frappe.db, "commit"):
			note()
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{"reference_name": again.name, "content": ("like", "%did not change: no connection%")},
			)
		)
		again.reload()
		again.submit()  # the same release again, once
		self.assertEqual(self.held(), before)

	def test_the_monthly_shares_of_another_company(self):
		"""ERPNext's Monthly Distribution names no company. One that another company uses is never changed, not even when
		it was made by a release here, and the limits of that company stay as they are."""
		# written as it is: the calendar years of the test site already hold that company
		frappe.get_doc(
			doctype="Fiscal Year Company",
			parent=FY,
			parenttype="Fiscal Year",
			parentfield="companies",
			company=rs.COMPANY,
		).db_insert()
		frappe.clear_cache()
		source = self.approved()
		first = self.release(source)
		shares = next(t.monthly_distribution for t in first.targets if t.monthly_distribution)
		theirs = frappe.get_doc(
			doctype="Budget",
			budget_against="Cost Center",
			company=rs.COMPANY,
			cost_center=rs.center("A01"),
			fiscal_year=FY,
			monthly_distribution=shares,
			accounts=[{"account": rs.acc("5301"), "budget_amount": 1200}],
		)
		theirs.insert().submit()

		def seen():
			doc = frappe.get_doc("Monthly Distribution", shares)
			return (
				doc.modified,
				[(r.month, r.percentage_allocation) for r in doc.percentages],
				frappe.db.get_value("Budget", theirs.name, ["modified", "docstatus", "monthly_distribution"]),
			)

		before = seen()
		new = frappe.get_doc("Plan Version", source.new_version())
		new.append("adjustments", change("Target Amount", SALES, A, value=99000))
		new.save()
		new.send_for_review()
		new.submit()
		second = self.release(new)
		self.assertNotIn(shares, {t.monthly_distribution for t in second.targets})
		self.assertEqual(seen(), before)
		second.cancel()
		self.assertEqual(seen(), before)
		first.reload()
		first.cancel()
		self.assertEqual(seen(), before)

	def test_the_same_request_again(self):
		"""A release is approved once. The answer that was lost is asked for again and nothing is written twice."""
		doc = self.release(self.approved(), submit=False)
		late = frappe.get_doc("Plan Release", doc.name)
		doc.submit()
		budgets = frappe.get_all("Budget", {"company": COMPANY, "docstatus": 1}, pluck="name")
		self.assertRaises(frappe.ValidationError, late.submit)
		frappe.get_doc("Plan Release", doc.name).submit()  # Frappe takes it for a change of an approved document
		self.assertEqual(
			frappe.get_all("Budget", {"company": COMPANY, "docstatus": 1}, pluck="name"), budgets
		)
		late = frappe.get_doc("Plan Release", doc.name)
		doc.reload()
		doc.cancel()
		self.assertRaises(frappe.ValidationError, late.cancel)
		self.assertEqual(frappe.get_all("Budget", {"company": COMPANY, "docstatus": 1}, pluck="name"), [])

	def test_what_stops_a_release(self):
		source = self.approved()
		frappe.get_doc(
			doctype="Budget",
			budget_against="Cost Center",
			company=COMPANY,
			cost_center=B,
			fiscal_year=FY,
			accounts=[{"account": RENT, "budget_amount": 10}],
		).insert()
		doc = self.release(source, submit=False)
		self.assertEqual(doc.status, "Blocked")
		self.assertIn("already limit the same accounts", doc.problems)
		self.assertRaisesRegex(frappe.ValidationError, "already limit", doc.submit)
		self.assertIn("a forecast", self.release(self.approved(plan_type="Forecast"), submit=False).problems)
		self.assertIn("is not approved", self.release(plan(), submit=False).problems)
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", None)
		entry("2026-08-20", RENT, 5, B)
		self.assertIn("closed months changed", self.release(source, submit=False).problems)

	def test_what_a_budget_cannot_hold_is_listed(self):
		def monthly(account, amount, **dates):
			return {
				"method": "Monthly Amount",
				"account": account,
				"cost_center": A,
				"amount": amount,
				"source": "T",
				**dates,
			}

		salaries = acc("FB Salaries")
		source = self.approved(
			rules=[
				monthly(salaries, -50),  # a recovery
				monthly(SERVICES, 100, from_date="2026-09-01", to_date="2026-09-30"),
				monthly(SERVICES, -100, from_date="2026-10-01", to_date="2026-10-31"),
			]
		)
		doc = self.release(source, submit=False, accept=False)
		self.assertIn(f"the months cancel out: {SERVICES}", doc.gaps)
		self.assertIn(f"Set Balance Must Be on the account: {salaries}", doc.gaps)
		self.assertEqual((doc.left_out, doc.expense), (200, 4300))
		strict = lambda company: Resolver(company, mode="Deterministic")  # noqa: E731
		with patch.object(release, "Resolver", strict):
			doc.save()
		self.assertIn(f"a negative limit would stop every expense: {salaries}", doc.gaps)
		self.assertEqual((doc.left_out, doc.expense), (700, 4800))
		frappe.db.set_value("Account", salaries, "balance_must_be", "Credit")  # a deduction, said so
		doc.save()
		self.assertNotIn(salaries, doc.gaps)
		doc.update({"gaps_accepted": 1, "gaps_reason": "Test"})
		doc.save()
		doc.submit()
		self.assertEqual(self.held()[salaries], [0, 0, *[50] * 10])  # entered positive, read as a deduction

	def test_rights(self):
		source = self.approved()
		frappe.set_user(user("fb-release-user@example.com", "Accounts User"))
		self.assertRaises(frappe.PermissionError, self.release, source)
		frappe.set_user(user("fb-release-manager@example.com", "Accounts Manager"))
		self.assertEqual(self.release(source).status, "Active")

	def test_forecast_after_a_month_is_closed(self):
		self.approved(adjustments=[change("Target Amount", RENT, B, value=5800)])
		schedule = frappe.get_doc(
			doctype="Planning Schedule", company=COMPANY, assign_to="Administrator", forecast=1
		).insert()
		(first,) = planning_schedule.make_drafts(schedule, "2026-09-10")
		doc = frappe.get_doc("Plan Version", first)
		self.assertEqual(
			(doc.plan_type, doc.scenario, str(doc.cutoff_date), doc.status, doc.total_expense),
			("Forecast", "Rolling", "2026-08-31", "Calculated", 5800),
		)
		self.assertTrue(frappe.db.exists("ToDo", {"reference_name": first, "allocated_to": "Administrator"}))
		self.assertEqual(planning_schedule.make_drafts(schedule, "2026-09-20"), [])  # once for each month
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", None)
		entry("2026-08-20", RENT, 30, B)
		entry("2026-09-10", RENT, 450, B)
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", "2026-09-30")
		(second,) = planning_schedule.make_drafts(schedule, "2026-10-05")
		doc = frappe.get_doc("Plan Version", second)
		self.assertEqual(doc.parent_version, first)
		self.assertIn(f"Closed months differ from {first} by 30.00", doc.gaps)
		self.assertEqual(amounts(doc, account=RENT)[:3], [400, 430, 450])
		self.assertEqual(flt(sum(amounts(doc, account=RENT)), 2), 5800)
		self.assertFalse(frappe.db.exists("Budget", {"company": COMPANY}))

	def test_next_year(self):
		frappe.get_doc(
			doctype="Fiscal Year",
			year="FBT 2027-2028",
			year_start_date="2027-07-01",
			year_end_date="2028-06-30",
			companies=[{"company": COMPANY}],
		).insert()
		schedule = frappe.get_doc(
			doctype="Planning Schedule", company=COMPANY, assign_to="Administrator", annual=1, annual_months=3
		).insert()
		self.assertEqual(planning_schedule.make_drafts(schedule, "2027-03-31"), [])
		(name,) = planning_schedule.make_drafts(schedule, "2027-04-01")
		doc = frappe.get_doc("Plan Version", name)
		self.assertEqual((doc.fiscal_year, doc.plan_type, doc.scenario), ("FBT 2027-2028", "Budget", "Base"))
		# no entries in June 2025 to test Same Months on, so the average of the two closed months is taken
		self.assertEqual((doc.method, doc.total_income, doc.total_expense), ("Monthly Average", 13200, 4800))
