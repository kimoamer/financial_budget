"""Plan Version: monthly plan from closed actual figures, assumptions, management's changes, approval.

The fixtures' fiscal year runs July 2026 to June 2027, the one before it July 2025 to June 2026. Hand figures:
last year 1,000 sales a month (Ops A) and 400 rent a month (Ops B); this year July and August 1,100 and 400.
Everything is rolled back.
"""

import json
import unittest

import frappe
from frappe.desk.query_report import run as run_report
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_months, flt, getdate

from financial_budget.financial_budget import planning
from financial_budget.tests import fixtures
from financial_budget.tests.fixtures import COMPANY, FY, acc

A, B = acc("FB Ops A"), acc("FB Ops B")
SALES, SERVICES, RENT = acc("FB Sales"), acc("FB Services"), acc("FB Rent")
REPORT = "Plan Comparison"


def entry(date, account, amount, center):
	"""A positive amount is income for Sales and Services, expense for the rest."""
	side = (0, amount) if account in (SALES, SERVICES) else (amount, 0)
	other = (side[1], side[0])
	return fixtures.journal(
		date,
		[(account, *side, {"cost_center": center}), (acc("FB Cash"), *other, {"cost_center": center})],
	)


def plan(cutoff="2026-08-31", method="Same Months", save=True, **fields):
	doc = frappe.get_doc(
		doctype="Plan Version",
		company=COMPANY,
		fiscal_year=FY,
		cutoff_date=cutoff,
		method=method,
		**{"scenario": "Test", **fields},
	)
	return doc.insert() if save else doc


def rule(method, account=None, center=None, **values):
	return {"method": method, "account": account, "cost_center": center, "source": "Test", **values}


def change(kind, account=None, center=None, **values):
	return {"adjustment_type": kind, "account": account, "cost_center": center, "reason": "Test", **values}


def amounts(doc, field="amount", **filters):
	return [
		flt(v, 2)
		for v in frappe.get_all(
			"Plan Line Item", filters={"plan_version": doc.name, **filters}, order_by="from_date", pluck=field
		)
	]


def user(email, *roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			doctype="User",
			email=email,
			first_name=email.split("@")[0],
			send_welcome_email=0,
			roles=[{"role": r} for r in roles],
		).insert(ignore_permissions=True)
	return email


class TestSpread(unittest.TestCase):
	def test_adds_up_exactly(self):
		self.assertEqual(planning.spread(100, [1, 1, 1], 2), [33.33, 33.34, 33.33])
		self.assertEqual(planning.spread(80, [36, 24], 2), [48, 32])
		self.assertEqual(planning.spread(-100, [1, 1, 1], 2), [-33.33, -33.34, -33.33])
		self.assertEqual(planning.spread(70, [100, -30], 2), [100, -30])


class TestPlanning(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fixtures.setup_company()
		for i in range(12):
			day = add_months("2025-07-10", i)
			entry(day, SALES, 1000, A)
			entry(day, RENT, 400, B)
		for day in ("2026-07-10", "2026-08-10"):
			entry(day, SALES, 1100, A)
			entry(day, RENT, 400, B)

	def setUp(self):
		frappe.db.savepoint("planning_test")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="planning_test")
		frappe.clear_cache(doctype="Financial Budget Settings")

	def ready(self, **fields):
		"""Accepts what the fixtures always leave open: the books are not closed."""
		doc = plan(**fields)
		self.assertIn("The books are not closed", doc.gaps)
		doc.update({"gaps_accepted": 1, "gaps_reason": "Test data"})
		doc.save()
		return doc

	def rows(self, doc, **filters):
		result = run_report(REPORT, {"company": COMPANY, "plan_version": doc.name, **filters})
		return {r["label"]: r for r in result["result"] if isinstance(r, dict) and r.get("label")}, result

	# baseline

	def test_closed_months_stay_actual_and_the_rest_repeats_last_year(self):
		before = frappe.db.count("GL Entry"), frappe.db.count("Budget")
		doc = plan()
		self.assertEqual((doc.status, doc.revision, doc.problems), ("Calculated", 1, ""))
		self.assertEqual((str(doc.reference_from), str(doc.reference_to)), ("2025-07-01", "2026-06-30"))
		self.assertEqual(amounts(doc, account=SALES), [1100, 1100, *[1000] * 10])
		self.assertEqual(amounts(doc, account=RENT), [400] * 12)
		self.assertEqual(len(amounts(doc, account=SALES, kind="Actual")), 2)
		self.assertEqual((doc.total_income, doc.total_expense, doc.profit), (12200, 4800, 7400))
		self.assertEqual((frappe.db.count("GL Entry"), frappe.db.count("Budget")), before)

	def test_average_adds_up_and_leaves_out_one_time_amounts(self):
		one = entry("2026-07-20", RENT, 100, B)
		doc = plan(method="Monthly Average")
		self.assertEqual((str(doc.reference_from), str(doc.reference_to)), ("2026-07-01", "2026-08-31"))
		self.assertEqual(amounts(doc, account=RENT)[2:], [450] * 10)  # (400 + 100 + 400) / 2
		doc.append(
			"exclusions", {"voucher_type": "Journal Entry", "voucher_no": one.name, "reason": "Repair"}
		)
		doc.save()
		self.assertEqual(amounts(doc, account=RENT), [500, 400, *[400] * 10])  # the closed month keeps it
		self.assertEqual(amounts(doc, "excluded", account=RENT)[2:], [-50] * 10)
		self.assertEqual(doc.exclusions[0].profit_effect, -100)
		doc.append(
			"exclusions",
			{"voucher_type": "Journal Entry", "voucher_no": one.name, "account": RENT, "reason": "x"},
		)
		self.assertRaisesRegex(frappe.ValidationError, "left out twice", doc.save)

	def test_thirds_lose_nothing(self):
		entry("2026-07-20", SERVICES, 100, A)
		doc = plan(cutoff="2026-09-30", method="Monthly Average")
		planned = amounts(doc, account=SERVICES, kind="Plan")
		self.assertEqual(
			(len(planned), flt(sum(planned), 2), min(planned), max(planned)), (9, 300, 33.33, 33.34)
		)

	def test_gaps_are_shown_not_filled(self):
		entry("2026-07-20", SERVICES, 90, B)  # no such income last year
		doc = plan(reference_from="2025-09-01", reference_to="2026-06-30")
		self.assertIn(f"{SERVICES}, {B}", doc.gaps)
		self.assertFalse(amounts(doc, account=SERVICES, kind="Plan"))
		self.assertRaisesRegex(frappe.ValidationError, "Accept these points", doc.send_for_review)
		# points nobody has seen yet cannot be accepted in advance
		entry("2026-07-21", acc("FB Salaries"), 70, B)
		doc.reload()
		doc.update({"gaps_accepted": 1, "gaps_reason": "Known"})
		doc.save()
		self.assertFalse(doc.gaps_accepted)

	def test_preparer_and_approver_may_read_different_languages(self):
		frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 0)
		doc = self.ready()
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "ar"
		doc.save()
		self.assertTrue(doc.gaps_accepted)
		self.assertNotIn("The books", doc.gaps)
		doc.send_for_review()
		frappe.local.lang = "en"
		doc.submit()
		self.assertEqual(doc.status, "Approved")

	def test_dates(self):
		for fields, text in (
			({"cutoff": "2026-08-30"}, "last day of a month"),
			({"cutoff": "2027-01-31"}, "must be over"),
			({"cutoff": "2026-06-30", "reference_from": "2025-07-01", "reference_to": "2026-05-31"}, "June"),
			({"reference_from": "2026-01-01", "reference_to": "2026-08-31"}, "one fiscal year"),
			(
				{"method": "Monthly Average", "reference_from": "2026-07-01", "reference_to": "2026-09-30"},
				"must be closed",
			),
			({"rules": [rule("Growth", from_date="2026-10-05")]}, "first day"),
			({"rules": [rule("Monthly Amount", acc("FB Operating Expenses"), B, amount=1)]}, "is a group"),
			({"rules": [rule("Growth", acc("FB Cash"))]}, "not an income or expense"),
			({"adjustments": [change("Target Amount", center=A, value=5)]}, "do not add up"),
		):
			with self.subTest(text):
				self.assertRaisesRegex(frappe.ValidationError, text, plan, **fields)

	# assumptions

	def test_quantity_and_price_are_kept_apart_and_the_narrowest_row_wins(self):
		income = acc("FB Operating Income")
		doc = plan(
			rules=[
				rule("Growth", quantity_change=50),
				rule("Growth", income, quantity_change=10, price_change=5),
				rule("Growth", SALES, A, price_change=20, from_date="2027-06-01"),
			]
		)
		self.assertFalse(doc.problems)
		self.assertEqual(amounts(doc, account=SALES)[2:], [*[1155] * 9, 1200])
		self.assertEqual(amounts(doc, "quantity_effect", account=SALES)[2:], [*[100] * 9, 0])
		self.assertEqual(amounts(doc, "price_effect", account=SALES)[2:], [*[55] * 9, 200])
		self.assertEqual(amounts(doc, account=RENT)[2:], [600] * 10)

	def test_equally_narrow_rows_block(self):
		doc = plan(
			rules=[rule("Growth", SALES, quantity_change=1), rule("Growth", None, A, quantity_change=2)]
		)
		self.assertEqual(doc.status, "Blocked")
		self.assertIn("neither is more specific", doc.problems)
		self.assertEqual(len(doc.problems.split("\n")), 1)
		doc.append("rules", rule("Growth", SALES, A, quantity_change=3))
		doc.save()
		self.assertFalse(doc.problems)
		self.assertEqual(amounts(doc, account=SALES)[2], 1030)

	def test_contract_and_quantity_rows_replace_the_baseline(self):
		seasons = frappe.get_doc(
			doctype="Monthly Distribution",
			distribution_id="FB Plan Seasons",
			percentages=[
				{"month": "September", "percentage_allocation": 25},
				{"month": "October", "percentage_allocation": 75},
			],
		).insert()
		doc = plan(
			rules=[
				rule("Monthly Amount", RENT, B, amount=500, from_date="2027-01-01"),
				rule(
					"Quantity and Rate", SERVICES, A, quantity=1000, rate=3, monthly_distribution=seasons.name
				),
				rule("Total Amount", acc("FB Salaries"), B, amount=1000),
			]
		)
		self.assertEqual(amounts(doc, account=RENT), [*[400] * 6, *[500] * 6])
		self.assertEqual(amounts(doc, "rule_effect", account=RENT)[-1], 100)
		self.assertEqual(amounts(doc, account=SERVICES), [750, 2250])
		self.assertEqual(amounts(doc, "quantity", account=SERVICES), [250, 750])
		self.assertEqual(sum(amounts(doc, account=acc("FB Salaries"))), 1000)

	# management adjustments

	def three(self, *adjustments):
		"""40, 36 and 24 thousand in one month."""
		month = {"from_date": "2026-07-01", "to_date": "2026-07-31"}
		empty = rule("Growth", quantity_change=-100)
		return plan(
			cutoff="2026-06-30",
			rules=[
				empty,
				rule("Total Amount", SALES, A, amount=40000, **month),
				rule("Total Amount", SALES, B, amount=36000, **month),
				rule("Total Amount", SERVICES, A, amount=24000, **month),
			],
			adjustments=list(adjustments),
		)

	def test_target_respects_locked_amounts(self):
		group = acc("FB Operating Income")
		doc = self.three(change("Lock", SALES, A), change("Target Amount", group, value=120000))
		july = {"from_date": "2026-07-01"}
		self.assertFalse(doc.problems)
		self.assertEqual(amounts(doc, account=SALES, cost_center=A, **july), [40000])
		self.assertEqual(amounts(doc, account=SALES, cost_center=B, **july), [48000])
		self.assertEqual(amounts(doc, account=SERVICES, **july), [32000])
		row = doc.adjustments[1]
		self.assertEqual((row.before, row.fixed, row.after), (100000, 40000, 120000))
		self.assertEqual((doc.system_profit, doc.profit), (100000, 120000))

		doc.adjustments[1].value = 30000  # below what is locked
		doc.save()
		self.assertEqual(doc.status, "Blocked")
		self.assertIn("10,000", doc.problems)
		self.assertEqual(doc.profit, 100000)  # nothing is cut to force it
		self.assertRaises(frappe.ValidationError, doc.send_for_review)

	def test_closed_months_count_in_the_target(self):
		doc = plan(adjustments=[change("Target Amount", SALES, value=15000)])
		self.assertEqual(amounts(doc, account=SALES), [1100, 1100, *[1280] * 10])
		self.assertEqual(doc.adjustments[0].fixed, 2200)

	def test_quantity_and_rate_keep_the_original(self):
		month = {"from_date": "2026-09-01", "to_date": "2026-09-30"}
		doc = plan(
			rules=[rule("Quantity and Rate", SERVICES, A, quantity=110000, rate=44, **month)],
			adjustments=[change("Quantity and Rate", SERVICES, A, quantity=130000, rate=46, **month)],
		)
		line = frappe.get_all(
			"Plan Line Item", filters={"plan_version": doc.name, "account": SERVICES}, fields=["*"]
		)[0]
		self.assertEqual((line.system_amount, line.amount, line.adjustment), (4840000, 5980000, 1140000))
		self.assertEqual(
			(line.system_quantity, line.system_rate, line.quantity, line.rate), (110000, 44, 130000, 46)
		)

	def test_nothing_to_divide_by(self):
		group = acc("FB Operating Expenses")
		doc = plan(
			rules=[rule("Growth", quantity_change=-100)],
			adjustments=[change("Target Amount", group, value=2000)],
		)
		self.assertIn("nothing to divide by", doc.problems)
		doc.adjustments[0].update({"account": RENT, "cost_center": B, "value": 1800})
		doc.save()  # one account and one center: equal months after the 800 already spent
		self.assertFalse(doc.problems)
		self.assertEqual(amounts(doc, account=RENT), [400, 400, *[100] * 10])

	# review, approval, versions

	def test_review_and_approval(self):
		maker = user("fb-maker@example.com", "Accounts Manager")
		checker = user("fb-checker@example.com", "Accounts Manager")
		frappe.set_user(maker)
		doc = self.ready(adjustments=[change("Change by Percent", SALES, value=10)])
		self.assertEqual(doc.adjustments[0].requested_by, maker)
		self.assertRaisesRegex(frappe.ValidationError, "Send the plan for review", doc.submit)
		doc.reload()
		doc.send_for_review()
		self.assertEqual(doc.status, "Under Review")
		self.assertRaisesRegex(frappe.ValidationError, "someone else must approve", doc.submit)

		frappe.set_user(checker)
		doc = frappe.get_doc("Plan Version", doc.name)
		doc.adjustments[0].update({"value": "10", "from_date": ""})  # as a browser sends the same row
		doc.profit = 999999  # whatever the browser sends, the server's figure is kept
		doc.submit()
		self.assertEqual((doc.status, doc.approved_by, doc.profit), ("Approved", checker, 8400))

		frappe.set_user(maker)
		draft = frappe.get_doc("Plan Version", doc.new_version())
		self.assertEqual((draft.revision, draft.parent_version, draft.docstatus), (2, doc.name, 0))
		self.assertEqual(draft.adjustments[0].requested_by, maker)
		draft.adjustments[0].value = 20
		draft.save()
		self.assertEqual(sum(amounts(doc, account=SALES)), 13200)
		self.assertEqual(sum(amounts(draft, account=SALES)), 14200)
		rows, _result = self.rows(draft, view="Compare Versions", compare_with=doc.name)
		self.assertEqual(
			(rows[SALES]["other"], rows[SALES]["amount"], rows[SALES]["difference"]), (13200, 14200, 1000)
		)

	def test_ledger_change_after_review_stops_approval(self):
		doc = self.ready()
		frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 0)
		doc.send_for_review()
		entry("2026-08-20", RENT, 10, B)
		self.assertRaisesRegex(frappe.ValidationError, "changed since", doc.submit)

	def test_old_copy_cannot_overwrite(self):
		doc = plan()
		old = frappe.get_doc("Plan Version", doc.name)
		doc.notes = "first"
		doc.save()
		old.notes = "second"
		self.assertRaises(frappe.TimestampMismatchError, old.save)

	# report

	def test_report_against_the_ledger(self):
		entry("2026-09-10", SALES, 900, A)
		entry("2026-09-11", RENT, 450, B)
		entry("2026-09-12", acc("FB Salaries"), 50, B)
		# the plan was made before September was posted
		doc = plan(rules=[rule("Monthly Amount", SERVICES, B, amount=0)])
		period = {"from_date": "2026-09-01", "to_date": "2026-09-30"}
		rows, result = self.rows(doc, **period)
		sales, rent = rows[SALES], rows[RENT]
		self.assertEqual((sales["last_year"], sales["amount"], sales["actual"]), (1000, 1000, 900))
		self.assertEqual(
			(sales["difference"], sales["difference_pct"], sales["effect"]), (-100, -10, "Unfavourable")
		)
		self.assertEqual(
			(rent["difference"], rent["difference_pct"], rent["effect"]), (50, 12.5, "Unfavourable")
		)
		self.assertEqual(rows[acc("FB Salaries")]["effect"], "No Plan")
		self.assertNotIn("amount", rows[acc("FB Salaries")])
		self.assertEqual((rows["Profit"]["amount"], rows["Profit"]["actual"]), (600, 400))
		self.assertIn("financial_budget", result["message"])

		centers, _result = self.rows(doc, group_by="Cost Centers", **period)
		self.assertEqual(
			(centers["FB Ops - FBT"]["amount"], centers[A]["actual"], centers[B]["actual"]), (600, 900, -500)
		)
		self.assertEqual(centers["Profit"]["actual"], 400)

	def test_built_and_months_views_agree(self):
		doc = plan(
			rules=[rule("Growth", quantity_change=10)],
			adjustments=[change("Change by Amount", SALES, value=500)],
		)
		built, _r = self.rows(doc, view="How the Plan Was Built")
		row = built["Profit"]
		parts = (
			"closed",
			"baseline",
			"excluded",
			"quantity_effect",
			"price_effect",
			"rule_effect",
			"adjustment",
		)
		self.assertEqual(sum(row[p] for p in parts), row["amount"])
		self.assertEqual(row["amount"], doc.profit)
		months, _r = self.rows(doc, view="Months")
		self.assertEqual(months["Profit"]["amount"], doc.profit)
		self.assertEqual(months[SALES]["2026-07-01"], 1100)

	def test_limited_user_sees_their_part_only(self):
		doc = plan()
		limited = user("fb-limited@example.com", "Accounts User")
		frappe.permissions.add_user_permission("Cost Center", B, limited)
		frappe.set_user(limited)
		self.assertFalse(frappe.has_permission("Plan Version", "read", doc=doc.name))
		self.assertFalse(frappe.get_list("Plan Version"))
		self.assertRaises(frappe.PermissionError, plan)
		rows, _result = self.rows(doc, to_date="2026-08-31")
		self.assertEqual((rows[RENT]["amount"], rows["Profit"]["amount"]), (800, -800))
		self.assertNotIn(SALES, rows)
		self.assertRaises(frappe.PermissionError, self.rows, doc, cost_center=json.dumps([A]))
		self.assertEqual(
			{r.cost_center for r in frappe.get_list("Plan Line Item", fields=["cost_center"])}, {B}
		)

	def test_baselines_on_months_they_did_not_see(self):
		# June, July, August 2026 hidden. A year earlier: no June 2025, so no seasonal estimate
		result = planning.compare_baselines(COMPANY, "2026-08-31")
		self.assertIsNone(result["error"]["Same Months"])
		# average of July 2025 to May 2026: 1,000 and 400, against 1,000 / 1,100 / 1,100 and 400
		self.assertEqual((result["error"]["Monthly Average"], result["size"]), (200, 4400))
