"""The approved revenue plan in a Plan Version: preview, apply, ownership, sharing, freezing and release.

Figures are typed from the specification (tests FB-T01 to FB-T11 and the sample F01), not taken from results."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, getdate

from financial_budget.api.epm_v1 import read_released_plan
from financial_budget.financial_budget import admin_shares, release, revenue_plan
from financial_budget.financial_budget.budget_reader import get_budget_rows
from financial_budget.tests import revenue_source as rs
from financial_budget.tests.fixtures import journal
from financial_budget.tests.revenue_source import (
	COMPANY,
	FEB,
	JAN,
	Source,
	acc,
	accept,
	apply,
	approve,
	cells,
	center,
	limits,
	plan,
	rule,
	sale,
)
from financial_budget.tests.test_planning import user

NORTH, SOUTH = rs.CUSTOMERS
YEAR_END = "2027-12-31"


def counts():
	return [
		frappe.db.count(d)
		for d in ("Plan Rule", "Plan Line Item", "Budget", revenue_plan.DETAIL, revenue_plan.REQUEST)
	]


def ledgers():
	return [frappe.db.count("GL Entry"), frappe.db.count("Stock Ledger Entry")]


class RevenueCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		rs.setup()
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", "2026-11-30")
		frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 0)

	def setUp(self):
		frappe.db.savepoint("revenue_case")
		self.source = Source()
		patcher = patch.object(revenue_plan, "source_reader", return_value=self.source)
		patcher.start()
		self.addCleanup(patcher.stop)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.lang = "en"
		frappe.db.rollback(save_point="revenue_case")
		frappe.clear_cache(doctype="Financial Budget Settings")

	def assertRefused(self, text, call, *args, error=frappe.ValidationError, **kwargs):
		with self.assertRaises(error) as caught:
			call(*args, **kwargs)
		self.assertIn(text, str(caught.exception))


class TestApply(RevenueCase):
	def test_preview_writes_nothing_and_apply_writes_once(self):
		"""FB-T01: four sources of 9,000, 6,000, 6,000 and 9,000 in one cell."""
		doc = plan(
			rules=[
				{
					"account": acc("5301"),
					"cost_center": center("A01"),
					"method": "Monthly Amount",
					"amount": 700,
					"source": "Contract",
				}
			]
		)
		before = counts()
		first = revenue_plan.preview(doc.name, JAN, "2027-01-31")
		self.assertEqual(
			first["fingerprint"], revenue_plan.preview(doc.name, JAN, "2027-01-31")["fingerprint"]
		)
		self.assertEqual(counts(), before)
		(sales,) = [c for c in first["cells"] if c["account"] == acc("4101")]
		self.assertEqual(
			(sales["source"], sales["sources"], sales["change"], sales["baseline"]), (30000, 4, 30000, 0)
		)
		self.assertEqual([r["signed_base_amount"] for r in sales["rows"]], [9000, 6000, 6000, 9000])

		args = (doc.name, JAN, "2027-01-31", first["fingerprint"])
		self.assertNotIn("repeated", revenue_plan.apply_approved_plan(*args, request_id="one"))
		after = counts()
		self.assertTrue(revenue_plan.apply_approved_plan(*args, request_id="one")["repeated"])
		self.assertEqual(counts(), after)
		self.assertRefused(
			"something else",
			revenue_plan.apply_approved_plan,
			doc.name,
			JAN,
			"2027-02-28",
			first["fingerprint"],
			request_id="one",
		)
		doc.reload()
		apply(doc, end="2027-01-31")  # again with a new preview: replaced, not added
		self.assertEqual(
			cells(doc),
			{
				("4101", "S01"): 30000,
				("5101", "S01"): 19600,
				("5201", "S01"): 1200,
				("5202", "S01"): 2000,
				("5111", "P01"): 5000,
				("5112", "P01"): 2000,
				("5113", "P01"): 3400,
				("5199", "P01"): -10000,
				("5301", "A01"): 700,
			},
		)
		rows = revenue_plan.details(doc.name, account=acc("4101"), layer="POSTING")
		self.assertEqual((len(rows), sum(r.signed_base_amount for r in rows)), (4, 30000))
		self.assertEqual({r.mapping_rule.split()[1] for r in rows}, {"v1"})

	def test_changed_preview_is_refused(self):
		doc = plan()
		seen = revenue_plan.preview(doc.name, JAN, "2027-01-31")
		self.source.rows[0]["signed_base_amount"] = 9001
		self.assertRefused(
			"changed after the preview",
			revenue_plan.apply_approved_plan,
			doc.name,
			JAN,
			"2027-01-31",
			seen["fingerprint"],
		)
		self.source.rows[0]["signed_base_amount"] = 9000
		doc.append(
			"rules",
			{
				"account": acc("5301"),
				"cost_center": center("A01"),
				"method": "Monthly Amount",
				"amount": 5,
				"source": "New",
			},
		)
		doc.save()
		self.assertRefused(
			"changed after the preview",
			revenue_plan.apply_approved_plan,
			doc.name,
			JAN,
			"2027-01-31",
			seen["fingerprint"],
		)

	def test_what_stops_an_apply(self):
		doc = plan()
		self.source.issues = [
			{"code": "NO_COST_PLAN", "severity": "ERROR", "period_start": JAN, "message": "No cost plan"}
		]
		seen = revenue_plan.preview(doc.name, JAN, "2027-01-31")
		self.assertTrue(seen["blocked"])
		self.assertRefused(
			"No cost plan", revenue_plan.apply_approved_plan, doc.name, JAN, "2027-01-31", seen["fingerprint"]
		)
		self.source.issues = []
		self.source.rows = [
			*rs.two_months(),
			rs.row(JAN, "COMMERCIAL_DISCOUNT", "tier", -1, customer=NORTH),
		]
		self.assertIn(
			"No rule says where Commercial Discount goes", str(revenue_plan.preview(doc.name, JAN)["issues"])
		)
		self.source.rows = [r for r in rs.two_months() if r["layer"] == "POSTING"]
		next(r for r in reversed(self.source.rows) if r["account"])["account"] = "4101 - Sales - XX"
		self.assertIn("does not exist", str(revenue_plan.preview(doc.name, FEB, "2027-02-28")["issues"]))
		for start, end in ((JAN, "2027-01-15"), ("2026-12-01", "2027-01-31"), ("2027-01-02", "2027-01-31")):
			self.assertRefused("Choose whole months", revenue_plan.preview, doc.name, start, end)
		self.assertRefused("type Budget", revenue_plan.preview, plan(plan_type="Forecast").name, JAN)

	def test_closest_rule_wins_and_equal_ones_conflict(self):
		doc = plan()
		rule("Gross Sales", "4101", "S02", match_item_group="FSP Teas")
		seen = revenue_plan.preview(doc.name, JAN, "2027-01-31")
		self.assertEqual(
			{c["cost_center"]: c["source"] for c in seen["cells"] if c["account"] == acc("4101")},
			{center("S01"): 15000, center("S02"): 15000},
		)
		self.assertRefused(
			"covers the same amounts", rule, "Gross Sales", "4102", "S02", match_item_group="FSP Teas"
		)
		tied = rule("Gross Sales", "4102", "S02", match_item_group="FSP Teas", priority=1)
		tied.db_set("priority", 0)  # as an import into the table would leave it
		self.assertIn("none is closer", str(revenue_plan.preview(doc.name, JAN, "2027-01-31")["issues"]))
		tied.reload()
		tied.update(
			{"priority": 0, "customer": NORTH, "account": acc("4101")}
		)  # narrower on the customer: no tie
		tied.save()
		self.assertEqual(tied.revision, 2)
		self.assertFalse(revenue_plan.preview(doc.name, JAN, "2027-01-31")["blocked"])

	def test_rule_months_are_whole(self):
		self.assertRefused("first day of a month", rule, "Gross Sales", "4101", "S02", from_date="2027-01-15")
		self.assertRefused(
			"cannot name one", rule, "Factory Cost Absorbed", "5199", None, sales_channel="LOCAL"
		)
		rule("Gross Sales", "4101", "S02", from_date=FEB, priority=1)
		seen = revenue_plan.preview(plan().name, JAN, "2027-02-28")
		self.assertEqual(
			[
				(c["month"], c["cost_center"], c["source"])
				for c in seen["cells"]
				if c["account"] == acc("4101")
			],
			[(JAN, center("S01"), 30000), (FEB, center("S02"), 20000)],
		)

	def test_foreign_currency_and_discounts(self):
		"""FB-T03: 100 at 50 is 5,000 once. 450 off 9,000 is 8,550, in one account or beside it."""
		self.source.rows = [
			sale(JAN, "FSP-A", NORTH, 5000, source_amount=100, exchange_rate=50, source_currency="USD"),
			sale(JAN, "FSP-B", SOUTH, 9000),
			rs.row(
				JAN, "LINE_DISCOUNT", "off", -450, item_code="FSP-B", item_group="FSP Teas", customer=SOUTH
			),
		]
		doc = plan()
		apply(doc, end="2027-01-31")
		self.assertEqual(cells(doc), {("4101", "S01"): 13550})
		found = revenue_plan.details(doc.name, source_currency="USD")
		self.assertEqual(
			[(r.source_amount, r.exchange_rate, r.signed_base_amount) for r in found], [(100, 50, 5000)]
		)
		beside = rule("Line Discount", "4102", "S01", priority=1)
		apply(doc, end="2027-01-31")
		self.assertEqual(cells(doc), {("4101", "S01"): 14000, ("4102", "S01"): -450})
		self.assertEqual(doc.profit, 13550)
		self.assertEqual(beside.revision, 1)

	def test_cost_of_goods_sold_is_divided_as_its_sales_are(self):
		"""700 of 1,000 sold here and 300 abroad. No rule for one of them is an answer for both."""
		whole = rs.row(
			JAN, "COGS", "one", -1000, item_code="FSP-A", item_group="FSP Herbs", coverage="ACCOUNT_PENDING"
		)
		shares = [
			rs.row(
				JAN,
				"COGS_SALE",
				f"one-{customer}",
				-amount,
				"ATTRIBUTION",
				whole["source_key"],
				item_code="FSP-A",
				item_group="FSP Herbs",
				customer=customer,
				sales_channel=channel,
				product_cost_center=center("S01"),
			)
			for customer, channel, amount in ((NORTH, "Local", 700), (SOUTH, "Export", 300))
		]
		self.source.rows = [sale(JAN, "FSP-A", NORTH, 2000), whole, *shares]
		doc = plan()
		apply(doc, end="2027-01-31")
		self.assertEqual(cells(doc)[("5101", "S01")], 1000)
		rule("Cost of Goods Sold", "5201", None, sales_channel="Export")
		apply(doc, end="2027-01-31")
		self.assertEqual((cells(doc)[("5101", "S01")], cells(doc)[("5201", "S01")]), (700, 300))
		self.assertEqual(doc.profit, 1000)
		shares[1]["signed_base_amount"] = -299
		found = revenue_plan.preview(doc.name, JAN, "2027-01-31")
		self.assertIn("do not explain its cost", str(found["issues"]))
		self.assertEqual([(p["event"], p["amount"]) for p in found["pending"]], [("COGS", -1000)])

	def test_one_amount_has_one_source(self):
		by_hand = {
			"account": acc("5201"),
			"cost_center": center("S01"),
			"method": "Monthly Amount",
			"amount": 900,
			"source": "Contract",
		}
		doc = plan(rules=[by_hand])
		seen = revenue_plan.preview(doc.name, JAN, "2027-01-31")
		self.assertTrue(seen["blocked"])
		self.assertIn("plans the same amounts as the source", str(seen["issues"]))
		doc.rules[0].from_date = FEB  # the other months are the user's
		doc.save()
		apply(doc, end="2027-01-31")
		self.assertEqual((cells(doc)[("5201", "S01")], cells(doc, FEB)[("5201", "S01")]), (1200, 900))
		doc.append(
			"adjustments",
			{
				"adjustment_type": "Change by Percent",
				"account": acc("5201"),
				"value": 10,
				"reason": "Board",
				"from_date": JAN,
				"to_date": "2027-01-31",
			},
		)
		doc.save()
		self.assertEqual(doc.status, "Blocked")
		self.assertIn("Look for an adjustment", doc.problems)
		self.assertTrue(revenue_plan.preview(doc.name, JAN, "2027-01-31")["blocked"])
		doc.set("adjustments", [])
		doc.append("rules", {"method": "Growth", "quantity_change": 10, "source": "Every account"})
		doc.save()
		seen, _answer = apply(doc, end="2027-01-31")
		self.assertIn("no longer changes", str(seen["notes"]))
		self.assertEqual(cells(doc)[("5201", "S01")], 1200)

	def test_only_apply_changes_what_it_wrote(self):
		doc = plan()
		apply(doc)
		before = doc.detail_fingerprint
		doc.update({"detail_fingerprint": "x", "revenue_months": "{}"})
		doc.save()
		self.assertEqual(doc.detail_fingerprint, before)
		for change in (
			lambda d: d.rules[0].update({"amount": 1}),
			lambda d: d.rules.pop(),
			lambda d: d.append(
				"rules", {**rs_rule(d.rules[0]), "from_date": "2027-03-01", "to_date": "2027-03-31"}
			),
		):
			doc.reload()
			change(doc)
			self.assertRefused("changed only by applying it again", doc.save)
		doc.reload()
		row = frappe.get_doc(revenue_plan.DETAIL, {"plan_version": doc.name})
		row.signed_base_amount = 1
		for call in (row.save, row.delete, frappe.copy_doc(row).insert):
			self.assertRefused("written only by applying", call, error=frappe.PermissionError)
		copied = frappe.copy_doc(doc).insert()  # Duplicate in the browser: the amounts go, the plan stays
		self.assertEqual((copied.rules, copied.revenue_months), ([], None))
		revenue_plan.remove(doc.name)
		doc.reload()
		self.assertEqual(
			(doc.rules, doc.revenue_months, frappe.db.count(revenue_plan.DETAIL, {"plan_version": doc.name})),
			([], None, 0),
		)

	def test_last_years_sales_do_not_come_back(self):
		"""The plan covers all the sales of a month, so the baseline of another cost center is zero in it."""
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", None)
		for month in range(1, 12):
			journal(
				f"2026-{month:02d}-10",
				[
					(acc("4101"), 0, 100, {"cost_center": center("S02")}),
					(acc("5201"), 30, 0, {"cost_center": center("P01")}),
					(
						frappe.db.get_value(
							"Account", {"company": COMPANY, "account_type": "Cash", "is_group": 0}
						),
						70,
						0,
						{},
					),
				],
				company=COMPANY,
			)
		doc = plan()
		self.assertEqual(cells(doc), {("4101", "S02"): 100, ("5201", "P01"): 30})
		seen, _answer = apply(doc, end="2027-01-31")
		zero = next(
			c for c in seen["cells"] if (c["account"], c["cost_center"]) == (acc("4101"), center("S02"))
		)
		self.assertEqual((zero["source"], zero["change"], zero["state"]), (0, -100, "Confirmed zero"))
		self.assertIn("stays in the plan beside", str(seen["notes"]))
		january = cells(doc)
		self.assertEqual(
			(january[("4101", "S02")], january[("4101", "S01")], january[("5201", "P01")]), (0, 30000, 30)
		)
		self.assertEqual(cells(doc, FEB)[("4101", "S02")], 100)  # not applied: still the baseline
		self.assertIn("stay in the plan beside those of the Revenue Budget", doc.gaps)
		# the freight of S01 leaves the source: nothing brings an amount back, and P01 keeps its own
		self.source.rows = [r for r in rs.two_months() if r["account"] != acc("5201")]
		seen, _answer = apply(doc, end="2027-01-31")
		self.assertIn("Removed", {c["state"] for c in seen["cells"] if c["account"] == acc("5201")})
		self.assertEqual({k: v for k, v in cells(doc).items() if k[0] == "5201"}, {("5201", "P01"): 30})


def rs_rule(row):
	return {f: row.get(f) for f in ("account", "cost_center", "method", "source", "origin", "amount")}


class TestReview(RevenueCase):
	def test_same_total_from_other_customers_needs_a_new_preview(self):
		"""FB-T02: 1,000 moved between customers keeps the total and still stops the approval."""
		doc = plan()
		apply(doc)
		accept(doc).send_for_review()
		for r in self.source.rows[:2]:
			r["signed_base_amount"] += 1000 if r["customer"] == NORTH else -1000
		self.assertRefused("changed after it was applied: Jan 2027", doc.submit)
		doc.reload()
		self.source.rows = rs.two_months()
		doc.submit()
		self.assertEqual(doc.status, "Approved")

	def test_mapping_change_needs_a_new_preview(self):
		doc = plan()
		apply(doc)
		accept(doc).send_for_review()
		moved = frappe.get_doc("Revenue Budget Mapping", {"company": COMPANY, "event": "Gross Sales"})
		moved.cost_center = center("S02")
		moved.save()
		self.assertRefused("Preview and apply it again", doc.submit)
		moved.cost_center = center("S01")
		moved.save()  # back to the same place, but it is another version of the rule
		doc.reload()
		self.assertRefused("Preview and apply it again", doc.submit)

	def test_language_does_not_matter(self):
		doc = plan()
		apply(doc)
		accept(doc).send_for_review()
		frappe.local.lang = "ar"
		doc.submit()
		self.assertEqual(doc.status, "Approved")

	def test_approver_must_read_the_source(self):
		doc = plan()
		apply(doc)
		accept(doc).send_for_review()
		with patch.object(revenue_plan, "source_reader", return_value=None):
			self.assertRefused("not installed", doc.submit)
		doc.reload()

		def refuse(*_args, **_kwargs):
			raise frappe.PermissionError

		with patch.object(revenue_plan, "source_reader", return_value=refuse):
			self.assertRefused("may not read the whole revenue plan", doc.submit)

	def test_details_changed_behind_the_plan(self):
		doc = plan()
		apply(doc)
		accept(doc).send_for_review()
		name = frappe.db.get_value(revenue_plan.DETAIL, {"plan_version": doc.name, "customer": NORTH}, "name")
		frappe.db.set_value(revenue_plan.DETAIL, name, "customer", SOUTH)
		self.assertRefused("details of the revenue plan changed", doc.submit)

	def test_new_version_has_its_own_details(self):
		doc = plan()
		apply(doc)
		approve(doc)
		new = frappe.get_doc("Plan Version", doc.new_version())
		self.assertEqual((cells(new), new.detail_fingerprint), (cells(doc), doc.detail_fingerprint))
		count = {p: frappe.db.count(revenue_plan.DETAIL, {"plan_version": p}) for p in (doc.name, new.name)}
		self.assertEqual(count[doc.name], count[new.name])
		self.source.rows[0]["signed_base_amount"] = 9500
		self.assertRefused("changed after it was applied", accept(new).send_for_review)
		apply(new)
		self.assertEqual((cells(new)[("4101", "S01")], cells(doc)[("4101", "S01")]), (30500, 30000))
		self.assertRefused("is approved", revenue_plan.preview, doc.name, JAN)


class TestAdministration(RevenueCase):
	def draft(self, amount=1000):
		doc = plan(
			rules=[
				{
					"account": acc("5301"),
					"cost_center": center("A01"),
					"method": "Monthly Amount",
					"amount": amount,
					"source": "Contract",
					"source_key": "ADM01",
					"from_date": JAN,
					"to_date": "2027-01-31",
				}
			]
		)
		apply(doc)
		rs.other_months(doc)
		return doc

	def file(self, doc, *shares, **changes):
		rows = [",".join(admin_shares.COLUMNS) + ",customer,sales_channel,reason"]
		for n, share in enumerate(shares):
			item, amount, reason = (*share, "")[:3]
			row = dict(
				plan_version=doc.name,
				admin_source_key="ADM01",
				period_start=JAN,
				rb_revision="ICP-R1",
				share_id=f"ADM01-{n}",
				item_code=item,
				amount=amount,
				customer="",
				sales_channel="",
				reason=reason,
			)
			rows.append(",".join(str(v) for v in {**row, **changes}.values()))
		return "\n".join(rows)

	def test_shares_explain_the_cost_and_do_not_change_it(self):
		"""FB-T04: 600 and 400, then 300 and 700. The budget stays 1,000."""
		doc = self.draft()
		for shares in ((600, 400), (300, 700)):
			admin_shares.import_shares(doc.name, self.file(doc, *zip(rs.ITEMS, shares, strict=True)))
			doc.reload()
			rows = revenue_plan.details(doc.name, layer=revenue_plan.ADMIN)
			self.assertEqual(
				sorted((r.item_code, r.signed_base_amount) for r in rows),
				[("FSP-A", -shares[0]), ("FSP-B", -shares[1])],
			)
			self.assertEqual(
				(cells(doc)[("5301", "A01")], doc.profit, doc.status), (1000, 8800, "Calculated")
			)

	def test_a_share_goes_to_the_center_of_the_sales_of_its_item(self):
		"""The cost of goods sold of an item may come without a product center, and may be read before its sales."""
		doc = self.draft()
		read = revenue_plan.details

		def cost_first(name, **filters):
			rows = [
				dict(r, product_cost_center=None) if r.event == "COGS" else r for r in read(name, **filters)
			]
			return sorted((frappe._dict(r) for r in rows), key=lambda r: r.event)

		with patch.object(revenue_plan, "details", cost_first):
			for shares in ([("FSP-A", 600), ("FSP-B", 400)], [("FSP-A", 600), ("", 400, "Idle office")]):
				admin_shares.import_shares(doc.name, self.file(doc, *shares))
				found = {
					r.item_code: r.receiving_cost_center for r in read(doc.name, layer=revenue_plan.ADMIN)
				}
				named = {item: center("S01") for item, *_rest in shares if item}
				self.assertEqual({k: v for k, v in found.items() if k}, named)
				self.assertFalse(found.get(None))

	def test_what_a_file_may_not_say(self):
		doc = self.draft()
		good = [("FSP-A", 600), ("FSP-B", 400)]
		for content, text in (
			(
				self.file(doc, ("FSP-A", 600), ("FSP-B", 399)),
				"the shares are 999.00 and the plan has 1,000.00",
			),
			(self.file(doc, *good, share_id="same"), "once for each cost"),
			(self.file(doc, *good, admin_source_key="ADM02"), "has the key ADM02"),
			(self.file(doc, *good, plan_version="PLV-1"), "for the plan PLV-1"),
			(self.file(doc, *good, rb_revision="ICP-R0"), "prepared for ICP-R0"),
			(self.file(doc, *good, period_start="2027-03-01"), "was not applied"),
			(self.file(doc, ("FSP-X", 600), ("FSP-B", 400)), "has no FSP-X"),
			(self.file(doc, ("FSP-A", "1e3")), None),
			(self.file(doc, ("FSP-A", 1100), ("FSP-B", -100)), "positive number"),
			(self.file(doc, ("FSP-A", 600), ("", 400)), "needs a reason"),
			(self.file(doc, *good).replace("share_id", "share"), "must have these columns"),
		):
			errors = admin_shares.preview_shares(doc.name, content)["errors"]
			self.assertEqual(bool(errors), bool(text), content)
			if text:
				self.assertIn(text, str(errors))
				self.assertRaises(frappe.ValidationError, admin_shares.import_shares, doc.name, content)
		self.assertFalse(
			frappe.db.exists(revenue_plan.DETAIL, {"plan_version": doc.name, "layer": revenue_plan.ADMIN})
		)
		admin_shares.import_shares(doc.name, self.file(doc, ("FSP-A", 600), ("", 400, "Idle office")))
		doc.reload()
		self.assertEqual(doc.status, "Calculated")

	def test_a_change_of_the_cost_or_of_the_items_asks_for_new_shares(self):
		doc = self.draft()
		admin_shares.import_shares(doc.name, self.file(doc, ("FSP-A", 600), ("FSP-B", 400)))
		doc.reload()
		doc.rules[0].amount = 1200
		doc.save()
		self.assertIn("The shares of ADM01 in Jan 2027 are 1,000.00, and the plan has 1,200.00", doc.problems)
		doc.rules[0].amount = 1000
		doc.save()
		self.assertEqual(doc.status, "Calculated")
		self.source.cost = "ICP-R2"
		apply(doc)
		self.assertIn("were prepared for ICP-R1", doc.problems)

	def two_months(self, *keys, scenario="Halves"):
		"""One account and cost center planned by an assumption for January and another for February."""
		doc = plan(
			scenario=scenario,
			rules=[
				{
					"account": acc("5301"),
					"cost_center": center("A01"),
					"method": "Monthly Amount",
					"amount": 1000,
					"source": "Contract",
					"source_key": key,
					"from_date": month,
					"to_date": rs.month_end(month),
				}
				for key, month in zip(keys, (JAN, FEB), strict=True)
			],
		)
		apply(doc)
		rs.other_months(doc)
		return doc

	def kept(self, doc):
		"""{(key, month): amount} of the shares of the plan."""
		out = {}
		for r in revenue_plan.details(doc.name, layer=revenue_plan.ADMIN):
			place = r.allocation_ref, str(r.period_start)
			out[place] = flt(out.get(place, 0) - r.signed_base_amount, 2)
		return out

	def test_two_assumptions_of_one_cost(self):
		"""Each has its own month in the file made for it, so the cost of 2,000 is shared once and not as 4,000."""
		doc = self.two_months("ADM-JAN", "ADM-FEB")
		for key in ("ADM-JAN", "ADM-FEB"):
			admin_shares.import_shares(doc.name, admin_shares.shares_by_net_sales(doc.name, key))
		self.assertEqual(self.kept(doc), {("ADM-JAN", JAN): 1000, ("ADM-FEB", FEB): 1000})
		doc.reload()
		self.assertEqual(doc.status, "Calculated", doc.problems)

	def test_one_cost_twice_in_a_file(self):
		doc = self.two_months("ADM-JAN", "ADM-FEB")
		rows = self.file(doc, ("FSP-A", 600), ("FSP-B", 400), admin_source_key="ADM-JAN")
		again = self.file(doc, ("FSP-A", 600), ("FSP-B", 400), admin_source_key="ADM-FEB")
		content = "\n".join([rows, *again.split("\n")[1:]])
		errors = admin_shares.preview_shares(doc.name, content)["errors"]
		self.assertEqual(len(errors), 1, errors)
		for text in ("5301", "A01", "Jan 2027", "ADM-JAN", "ADM-FEB"):
			self.assertIn(text, errors[0])
		self.assertRaisesRegex(
			frappe.ValidationError, "ADM-FEB", admin_shares.import_shares, doc.name, content
		)
		self.assertEqual(self.kept(doc), {})

	def test_one_cost_in_two_files(self):
		doc = self.two_months("ADM-JAN", "ADM-FEB")
		shares = ("FSP-A", 600), ("FSP-B", 400)
		by = {key: self.file(doc, *shares, admin_source_key=key) for key in ("ADM-JAN", "ADM-FEB")}
		# January is the first one's cost: the shares of the other are replaced by its own, and not the other way
		admin_shares.import_shares(doc.name, by["ADM-FEB"])
		self.assertEqual(self.kept(doc), {("ADM-FEB", JAN): 1000})
		admin_shares.import_shares(doc.name, by["ADM-JAN"])
		self.assertEqual(self.kept(doc), {("ADM-JAN", JAN): 1000})
		for call in (admin_shares.preview_shares, admin_shares.import_shares):
			if call is admin_shares.preview_shares:
				self.assertIn("ADM-JAN", str(call(doc.name, by["ADM-FEB"])["errors"]))
			else:
				self.assertRaisesRegex(frappe.ValidationError, "ADM-JAN", call, doc.name, by["ADM-FEB"])
		self.assertEqual(self.kept(doc), {("ADM-JAN", JAN): 1000})
		# the same file again replaces itself, as before
		admin_shares.import_shares(doc.name, by["ADM-JAN"])
		self.assertEqual(self.kept(doc), {("ADM-JAN", JAN): 1000})

	def test_shares_whose_assumption_is_gone_do_not_stand_in_the_way(self):
		doc = self.two_months("ADM-JAN", "ADM-FEB")
		shares = ("FSP-A", 600), ("FSP-B", 400)
		admin_shares.import_shares(doc.name, self.file(doc, *shares, admin_source_key="ADM-JAN"))
		doc.reload()
		doc.rules[0].source_key = "ADM-NEW"
		doc.save()
		admin_shares.import_shares(doc.name, self.file(doc, *shares, admin_source_key="ADM-NEW"))
		self.assertEqual(self.kept(doc), {("ADM-NEW", JAN): 1000})
		doc.reload()
		self.assertEqual(doc.status, "Calculated", doc.problems)

	def test_a_draft_that_has_a_cost_twice_already(self):
		"""Imported by a version that took both: the plan cannot be approved until one set is imported again."""
		doc = self.two_months("ADM-JAN", "ADM-FEB")
		shares = ("FSP-A", 600), ("FSP-B", 400)
		with patch.object(admin_shares.File, "check_once"), patch.object(admin_shares, "check"):
			for key in ("ADM-JAN", "ADM-FEB"):
				admin_shares.import_shares(doc.name, self.file(doc, *shares, admin_source_key=key))
		self.assertEqual(len(self.kept(doc)), 2)
		doc.reload()
		doc.save()
		self.assertEqual(doc.status, "Blocked")
		for text in ("5301", "Jan 2027", "ADM-JAN", "ADM-FEB"):
			self.assertIn(text, doc.problems)
		self.assertRaises(frappe.ValidationError, approve, doc)
		doc.reload()
		admin_shares.import_shares(doc.name, self.file(doc, *shares, admin_source_key="ADM-JAN"))
		self.assertEqual(self.kept(doc), {("ADM-JAN", JAN): 1000})
		doc.reload()
		self.assertEqual(doc.status, "Calculated", doc.problems)

	def test_shares_by_net_sales(self):
		doc = self.draft()
		content = admin_shares.shares_by_net_sales(doc.name, "ADM01")
		self.assertEqual(admin_shares.preview_shares(doc.name, content)["errors"], [])
		admin_shares.import_shares(doc.name, content)
		rows = revenue_plan.details(doc.name, layer=revenue_plan.ADMIN)
		self.assertEqual(
			{(r.item_code, r.customer): -r.signed_base_amount for r in rows},
			{("FSP-A", NORTH): 300, ("FSP-A", SOUTH): 200, ("FSP-B", NORTH): 200, ("FSP-B", SOUTH): 300},
		)
		self.assertEqual({r.sales_row_id for r in rows}, {f"{i}-{c}" for i in rs.ITEMS for c in rs.CUSTOMERS})


class TestExactRelease(RevenueCase):
	def released(self, doc=None):
		if not doc:
			doc = plan()
			apply(doc)
			approve(doc)
		new = limits(doc)
		new.submit()
		new.reload()
		return new

	def test_two_months_of_the_sample(self):
		"""F01: profit 6,800 and 3,000; with 1,000 of administration in January 5,800 and 3,000."""
		doc = plan(
			rules=[
				{
					"account": acc("5301"),
					"cost_center": center("A01"),
					"method": "Monthly Amount",
					"amount": 1000,
					"source": "Contract",
					"from_date": JAN,
					"to_date": "2027-01-31",
				}
			]
		)
		before = ledgers()
		apply(doc)
		approve(doc)
		new = self.released(doc)
		self.assertEqual(ledgers(), before)
		self.assertEqual(doc.profit, 8800)
		rows, _notes = get_budget_rows(COMPANY, "Cost Center", getdate(JAN), getdate(YEAR_END))
		held = {
			(r.account.split(" ")[0], r.dimension.split(" ")[0]): (
				r.budget_amount,
				[flt(s[2], 2) for s in r.segments[:3]],
			)
			for r in rows
		}
		self.assertEqual(held[("4101", "S01")], (50000, [30000, 20000, 0]))
		self.assertEqual(held[("5201", "S01")], (3000, [1200, 1800, 0]))
		self.assertEqual(
			held[("5199", "P01")], (20000, [10000, 10000, 0])
		)  # a limit is positive; the sign is the account's
		self.assertEqual({r.status for r in rows}, {"Counted"})
		self.assertTrue(new.limits_fingerprint)
		for end, profit in (("2027-01-31", 5800), ("2027-02-28", 8800), (YEAR_END, 8800)):
			found = read_released_plan(COMPANY, JAN, end, new.name)
			self.assertEqual(found["status"], "COMPLETE")
			self.assertEqual(total(found), profit)
		self.assertEqual(total(read_released_plan(COMPANY, FEB, "2027-02-28", new.name)), 3000)

	def test_a_cent_moved_between_months_is_refused(self):
		"""FB-06: 100.01 for 100.00 in January and 99.99 for 100.00 in February pass the old tolerance."""
		doc = plan()
		apply(doc)
		approve(doc)
		planned = [100.0, 100.0, *([0.0] * 10)]
		saved = [100.01, 99.99, *([0.0] * 10)]
		exact = release.Limits(doc)
		self.assertTrue(exact.exact)
		self.assertFalse(exact.agree(saved, planned))
		key = (acc("5201"), center("S01"))
		exact.limits = {key: (200, None, planned)}
		self.assertEqual(
			[(str(d.month), d.difference) for d in release.differences(exact, {key: saved})],
			[(JAN, 0.01), (FEB, -0.01)],
		)
		by_hand = release.Limits(
			approve(
				plan(
					scenario="By Hand",
					rules=[
						{
							"account": acc("5301"),
							"method": "Monthly Amount",
							"cost_center": center("A01"),
							"amount": 5,
							"source": "x",
						}
					],
				)
			)
		)
		self.assertTrue(by_hand.agree(saved, planned))  # plans without the link keep the tolerance

	def test_accounts_that_nearly_agree_get_their_own_months(self):
		"""Two accounts whose months differ by a cent share one distribution in a plan made by hand, and the
		saved months are then a cent off. The amounts of the source are saved as they are."""
		amounts = {JAN: {"5201": 100.0, "5202": 100.01}, FEB: {"5201": 100.0, "5202": 99.99}}
		self.source.rows = [
			rs.cost(month, "SELLING_EXPENSE", number, -amount, number, "S01")
			for month, row in amounts.items()
			for number, amount in row.items()
		]
		linked = plan()
		apply(linked)
		by_hand = plan(
			scenario="By Hand",
			rules=[
				{
					"account": acc(number),
					"cost_center": center("S01"),
					"method": "Monthly Amount",
					"amount": amount,
					"source": "x",
					"from_date": month,
					"to_date": rs.month_end(month),
				}
				for month, row in amounts.items()
				for number, amount in row.items()
			],
		)
		found = {}
		for doc in (by_hand, linked):
			approve(doc)
			new = limits(doc)
			new.submit()
			held = release.read_back(new, release.Limits(doc))
			found[doc.name] = [flt(v, 2) for v in held[(acc("5202"), center("S01"))][:2]]
		self.assertEqual(found, {by_hand.name: [100.0, 100.0], linked.name: [100.01, 99.99]})

	def test_swapped_cost_centers_are_refused(self):
		"""FB-T05: 11,200 and 8,800 swapped. The company still has 20,000; the centers are off by 2,400."""
		self.source.rows = [
			rs.cost(JAN, "SELLING_EXPENSE", k, -v, "5201", k) for k, v in (("S01", 11200), ("S02", 8800))
		]
		doc = plan()
		apply(doc, end="2027-01-31")
		approve(doc)
		new = limits(doc)
		insert = frappe.model.document.Document.insert

		def swapped(self, *args, **kwargs):
			if self.doctype == "Budget":
				self.cost_center = center("S02" if self.cost_center == center("S01") else "S01")
			return insert(self, *args, **kwargs)

		with patch.object(frappe.model.document.Document, "insert", swapped), patch.object(release, "verify"):
			with self.assertRaises(frappe.ValidationError) as caught:
				new.submit()
		text = str(caught.exception)
		self.assertIn(
			f"{center('S01')}, Jan 2027: planned 11,200.00, saved 8,800.00, difference -2,400.00", text
		)
		self.assertIn(
			f"{center('S02')}, Jan 2027: planned 8,800.00, saved 11,200.00, difference 2,400.00", text
		)

	def test_missing_extra_and_double_lines(self):
		new = self.released()
		held = release.read_back(
			new, exact := release.Limits(frappe.get_doc("Plan Version", new.plan_version))
		)
		self.assertEqual(release.differences(exact, held), [])
		key = (acc("5199"), center("P01"))
		self.assertEqual(
			[d.difference for d in release.differences(exact, {k: v for k, v in held.items() if k != key})],
			[10000, 10000],
		)
		extra = {**held, (acc("5301"), center("A01")): [0.0] * 12}
		self.assertEqual(
			[(d.account, d.month) for d in release.differences(exact, extra)], [(acc("5301"), None)]
		)
		used = frappe.db.get_value(
			"Plan Release Target",
			{"parent": new.name, "monthly_distribution": ("is", "set")},
			"monthly_distribution",
		)
		doc = frappe.get_doc("Monthly Distribution", used)
		doc.percentages[1].db_set("month", "January")
		self.assertRefused("Written twice", release.read_back, new, exact)

	def test_a_budget_above_hides_the_limit(self):
		doc = plan()
		apply(doc)
		approve(doc)
		top = frappe.db.get_value("Cost Center", {"company": COMPANY, "is_group": 1})
		frappe.get_doc(
			doctype="Budget",
			budget_against="Cost Center",
			company=COMPANY,
			cost_center=top,
			fiscal_year=doc.fiscal_year,
			accounts=[{"account": acc("5201"), "budget_amount": 1}],
		).insert().submit()
		new = frappe.get_doc(doctype="Plan Release", plan_version=doc.name).insert()
		self.assertEqual(new.status, "Blocked")
		self.assertIn("on a cost center above", new.problems)

	def test_what_a_budget_cannot_hold_stops_the_release(self):
		"""An amount of the source that would be left out is not a point to accept."""
		frappe.db.set_value("Account", acc("5199"), "balance_must_be", "")
		doc = plan()
		apply(doc)
		approve(doc)
		with patch.object(release.Resolver, "contra", return_value=False):
			new = frappe.get_doc(doctype="Plan Release", plan_version=doc.name).insert()
		self.assertIn(
			"cannot hold these amounts of the Revenue Budget as they are: " + acc("5199"), new.problems
		)
		self.assertIn(
			"limits for every month",
			frappe.get_doc(doctype="Plan Release", plan_version=doc.name, monthly_limits="Year Only")
			.insert()
			.problems,
		)

	def test_a_source_that_changed_is_not_released(self):
		doc = plan()
		apply(doc)
		approve(doc)
		new = limits(doc)
		self.source.rows[0]["customer"] = SOUTH
		self.assertRefused("changed after it was applied", new.submit)

	def test_queued_release_checks_again(self):
		"""FB-T08: the mapping changes while a large release waits for the background job."""
		doc = plan()
		apply(doc)
		approve(doc)
		new = limits(doc)
		frappe.db.set_value(
			"Revenue Budget Mapping",
			{"company": COMPANY, "event": "Gross Sales"},
			"cost_center",
			center("S02"),
		)
		with (
			patch("financial_budget.financial_budget.doctype.plan_release.plan_release.IN_REQUEST", 0),
			patch.object(frappe.model.document.Document, "queue_action") as queued,
		):
			new.submit()
		queued.assert_called_once()
		self.assertRefused("Preview and apply it again", frappe.get_doc("Plan Release", new.name)._submit)
		self.assertFalse(release.active_release(COMPANY, doc.fiscal_year))

	def two_releases(self):
		first = self.released()
		plan_two = frappe.get_doc(
			"Plan Version", frappe.get_doc("Plan Version", first.plan_version).new_version()
		)
		self.source.rows[0]["signed_base_amount"] = 9500
		apply(plan_two)
		approve(plan_two)
		second = limits(plan_two)
		second.submit()
		second.reload()
		first.reload()
		return first, second

	def budgets(self, new):
		"""What ERPNext enforces: every amount and share as written, whatever this app says about signs."""
		return sorted(
			(r.account, r.cost_center, r.budget_amount, r.monthly_distribution or "")
			for name in release.own_budgets(new.name)
			for b in [frappe.get_doc("Budget", name)]
			for r in [
				frappe._dict(
					a.as_dict(), cost_center=b.cost_center, monthly_distribution=b.monthly_distribution
				)
				for a in b.accounts
			]
		)

	def test_reversal_puts_back_what_was_written(self):
		first, second = self.two_releases()
		old = [frappe.get_doc("Budget", n) for n in sorted(release.own_budgets(first.name))]
		before = self.budgets(first)
		second.cancel()
		first.reload()
		self.assertEqual(self.budgets(first), before)
		self.assertEqual({b.docstatus for b in old}, {2})

	def test_reversal_stops_when_the_signs_changed(self):
		"""The loaded cost was released as a positive limit of a credit account. Read as an expense, it is another plan."""
		first, second = self.two_releases()
		frappe.db.set_value("Account", acc("5199"), "balance_must_be", "")
		with patch.object(release.Resolver, "contra", return_value=False):
			self.assertRefused("cannot be put back as they were", second.cancel)

	def test_reversal_stops_when_the_monthly_shares_changed(self):
		first, second = self.two_releases()
		used = next(t.monthly_distribution for t in first.targets if t.monthly_distribution)
		shares = frappe.get_doc("Monthly Distribution", used).percentages
		shares[0].db_set("percentage_allocation", shares[0].percentage_allocation - 1)
		shares[1].db_set("percentage_allocation", shares[1].percentage_allocation + 1)
		self.assertRefused("cannot be put back as they were", second.cancel)

	def test_a_month_without_sales_is_a_mistake_until_someone_says_so(self):
		doc = plan()
		apply(doc)
		self.assertEqual(doc.status, "Blocked")
		self.assertIn("These months have no sales in the plan: Mar 2027", doc.problems)
		self.assertIn("Dec 2027", doc.problems)
		accept(doc)
		self.assertEqual((doc.status, doc.profit), ("Calculated", 9800))

	def test_failure_and_reversal_keep_one_release(self):
		first = self.released()
		old = release.own_budgets(first.name)
		second_plan = frappe.get_doc(
			"Plan Version", frappe.get_doc("Plan Version", first.plan_version).new_version()
		)
		self.source.rows[0]["signed_base_amount"] = 9500
		apply(second_plan)
		approve(second_plan)
		second = limits(second_plan)
		frappe.db.savepoint("before_failure")
		with patch.object(release, "verify_exactly", side_effect=frappe.ValidationError("cut")):
			self.assertRaises(frappe.ValidationError, second.submit)
		frappe.db.rollback(save_point="before_failure")
		self.assertEqual(release.active_release(COMPANY, first.fiscal_year), first.name)
		self.assertEqual(read_released_plan(COMPANY, JAN, "2027-01-31", first.name)["status"], "COMPLETE")

		second = frappe.get_doc("Plan Release", second.name)
		second.submit()
		self.assertEqual(total(read_released_plan(COMPANY, JAN, "2027-01-31", second.name)), 7300)
		old_one = read_released_plan(COMPANY, JAN, "2027-01-31", first.name)
		self.assertEqual((old_one["status"], total(old_one)), ("ARCHIVED", 6800))
		second.reload()
		second.cancel()
		first.reload()
		self.assertEqual(release.active_release(COMPANY, first.fiscal_year), first.name)
		self.assertFalse(release.own_budgets(first.name) & old)
		self.assertIn(
			min(old),
			frappe.get_all(
				"Comment", {"reference_name": first.name, "comment_type": "Info"}, pluck="content"
			)[0],
		)
		again = read_released_plan(COMPANY, JAN, "2027-01-31", first.name)
		self.assertEqual((again["status"], total(again)), ("COMPLETE", 6800))


def total(envelope, layer="POSTING", **filters):
	return flt(
		sum(
			r["signed_base_amount"]
			for r in envelope["rows"]
			if r["layer"] == layer and all(r[k] == v for k, v in filters.items())
		),
		2,
	)


class TestReleasedPlan(RevenueCase):
	def setUp(self):
		super().setUp()
		self.plan = plan(
			rules=[
				{
					"account": acc("5301"),
					"cost_center": center("A01"),
					"method": "Monthly Amount",
					"amount": 1000,
					"source": "Contract",
					"source_key": "ADM01",
					"from_date": JAN,
					"to_date": "2027-01-31",
				}
			]
		)
		apply(self.plan)
		admin_shares.import_shares(self.plan.name, admin_shares.shares_by_net_sales(self.plan.name, "ADM01"))
		self.plan.reload()
		approve(self.plan)
		self.release = limits(self.plan)
		self.release.submit()

	def read(self, start=JAN, end="2027-01-31", **values):
		return read_released_plan(COMPANY, start, end, self.release.name, **values)

	def test_both_views_have_the_same_profit(self):
		found, divided = self.read(), self.read(view="AFTER")
		self.assertEqual(total(found), 5800)
		money = [r["signed_base_amount"] for r in divided["rows"] if r["layer"] != "DRIVER"]
		self.assertEqual(flt(sum(money), 2), 5800)
		self.assertEqual(total(found, event="ADMINISTRATION"), -1000)
		self.assertEqual(total(found, "ATTRIBUTION", event="ADMINISTRATION"), -1000)
		self.assertEqual(
			[r for r in divided["rows"] if r["layer"] == "POSTING" and r["event"] == "ADMINISTRATION"], []
		)
		sold = [r for r in divided["rows"] if r["event"] == "SALES_QTY"]
		self.assertEqual(sum(r["qty"] for r in sold), 3000)  # each quantity once, and never as money
		self.assertEqual({r["signed_base_amount"] for r in sold}, {None})
		self.assertEqual(
			(found["schema_version"], found["currency"], found["precision"]), ("epm.v1", "EGP", 2)
		)
		# the source may change after the release; its answer is not asked for again
		calls = self.source.calls
		self.source.rows = []
		self.assertEqual(self.read()["fingerprint"], found["fingerprint"])
		self.assertEqual(self.source.calls, calls)

	def test_the_rows_keep_their_order(self):
		"""An app that reads epm.v1 may show the rows as they come. Frappe reads an order without a direction as descending."""
		kept = frappe.get_all(
			revenue_plan.DETAIL,
			{"plan_version": self.plan.name, "layer": ("!=", revenue_plan.FACTORY)},
			pluck="source_key",
			order_by="name asc",
		)
		self.assertEqual([r.source_key for r in revenue_plan.details(self.plan.name)], kept)
		order = {key: at for at, key in enumerate(kept)}
		found = [order[r["source_key"]] for r in self.read()["rows"] if r["source_key"] in order]
		self.assertTrue(found)
		self.assertEqual(found, sorted(found))

	def test_part_of_a_month(self):
		"""FB-T07: 15 of 31 days of 30,000 are 14,516.13, and the limit of the month does not change."""
		found = self.read(end="2027-01-15")
		self.assertEqual(total(found, account=acc("4101")), 14516.13)
		self.assertEqual({i["code"] for i in found["issues"]}, {"DAILY_SHARE"})
		self.assertEqual(total(self.read(), account=acc("4101")), 30000)

	def test_a_changed_limit_is_a_conflict(self):
		row = frappe.db.get_value("Budget Account", {"account": acc("5201"), "docstatus": 1}, "name")
		frappe.db.set_value("Budget Account", row, "budget_amount", 3100)
		found = self.read()
		self.assertEqual(
			(found["status"], found["rows"], found["issues"][0]["code"]), ("CONFLICT", [], "LIMITS_CHANGED")
		)
		self.assertIn(acc("5201"), found["issues"][0]["message"])

	def test_changed_details_are_a_conflict(self):
		frappe.db.set_value(
			revenue_plan.DETAIL,
			{"plan_version": self.plan.name, "event": "SALES_GROSS", "customer": NORTH},
			"signed_base_amount",
			1,
		)
		self.assertEqual(self.read()["status"], "CONFLICT")

	def test_another_group_of_a_customer_does_not_change_the_release(self):
		"""ERPNext writes the new group of a customer into every document that links both. What was released is not one of
		them, nor is a plan that waits for its approval, nor a rule for that customer."""
		buyer = frappe.get_doc("Customer", NORTH)
		groups = [
			frappe.get_doc(
				doctype="Customer Group",
				customer_group_name=name,
				parent_customer_group="All Customer Groups",
			)
			.insert()
			.name
			for name in ("FSP Shops", "FSP Schools")
		]
		buyer.update({"customer_group": groups[0]})
		buyer.save()
		for row in self.source.rows:
			if row["customer"] == NORTH:
				row["customer_group"] = groups[0]
		one = rule("Line Discount", "4101", "S02", customer=NORTH)
		waiting = frappe.get_doc("Plan Version", plan(scenario="Another").name)
		apply(waiting)
		waiting.reload()
		approve(waiting)
		release = limits(waiting)
		release.submit()
		draft = plan(scenario="Draft")
		apply(draft)

		def seen():
			found = read_released_plan(COMPANY, JAN, "2027-01-31", release.name)
			return (
				found["status"],
				found["fingerprint"],
				{r["customer_group"] for r in found["rows"] if r["customer"] == NORTH},
				revenue_plan.check_source(frappe.get_doc("Plan Version", draft.name)),
				frappe.db.get_value(one.doctype, one.name, ["match_customer_group", "revision"]),
			)

		before = seen()
		self.assertEqual(before[2], {groups[0]})
		self.assertEqual(before[3], [])
		buyer.reload()
		buyer.update({"customer_group": groups[1]})
		buyer.save()
		self.assertEqual(seen()[:3], before[:3])
		self.assertEqual(seen()[3], [])
		one.reload()
		one.save()
		self.assertEqual(one.revision, before[4][1])
		# a new name of the group is followed, as Frappe does for the other groups
		frappe.rename_doc("Customer Group", groups[0], "FSP Colleges", force=True)
		self.assertEqual(seen()[2], {"FSP Colleges"})

	def test_finance_book(self):
		frappe.get_doc(doctype="Finance Book", finance_book_name="FSP Tax").insert()
		self.assertEqual(self.read(finance_book="FSP Tax")["status"], "PARTIAL")
		self.assertRefused("Unknown view", self.read, view="BOTH")
		self.assertRefused("ask for dates inside it", self.read, end="2028-01-31")

	def test_partial_access_is_refused(self):
		"""FB-T09: a limit on a customer, a cost center or another company shows nothing, not a smaller plan."""
		reader, draft = user("fsp-reader@example.com", "Accounts Manager"), plan(scenario="Another")
		for doctype, value in (
			("Customer", NORTH),
			("Cost Center", center("S01")),
			("Company", "FB Test Co"),
		):
			frappe.set_user("Administrator")
			held = frappe.get_doc(
				doctype="User Permission", user=reader, allow=doctype, for_value=value
			).insert()
			frappe.set_user(reader)
			for call in (self.read, lambda: revenue_plan.preview(draft.name, JAN)):
				self.assertRaises(frappe.PermissionError, call)
			frappe.set_user("Administrator")
			held.delete()
		frappe.set_user(reader)
		self.assertEqual(self.read()["status"], "COMPLETE")
		self.assertFalse(revenue_plan.preview(draft.name, JAN)["blocked"])
		frappe.set_user(user("fsp-other@example.com", "Sales User"))
		self.assertRaises(frappe.PermissionError, self.read)
		self.assertRaises(frappe.PermissionError, frappe.get_list, revenue_plan.DETAIL)


class TestLinesOfShares(RevenueCase):
	"""After allocation a share of an administration cost is on the statement line of its own posting, which is known by
	the account and the cost center of the cost and never by who receives it."""

	# S02 has no rule
	LINES = {"A01": "OPEX_ADMIN", "P01": "COGS_MFG", "S02": "UNCL_EXPENSE"}  # noqa: RUF012
	COSTS = {"A01": 1000, "P01": 400, "S02": 70}  # noqa: RUF012
	OTHERS = {  # noqa: RUF012
		"4101": "REV_LOCAL",
		"4102": "REV_DISCOUNT",
		"5101": "COGS_RAW",
		"5201": "OPEX_SELL",
		"5202": "OPEX_SELL",
		**dict.fromkeys(("5111", "5112", "5113", "5199"), "COGS_MFG"),
	}

	def setUp(self):
		super().setUp()
		frappe.get_doc(
			doctype="Financial Statement Mapping",
			company=COMPANY,
			rules=[
				*({"account": acc(number), "report_line": line} for number, line in self.OTHERS.items()),
				*(
					{"account": acc("5301"), "cost_center": center(place), "report_line": line}
					# S01 receives every share, and its own rule for the account says another line
					for place, line in (("A01", "OPEX_ADMIN"), ("P01", "COGS_MFG"), ("S01", "OPEX_SELL"))
				),
			],
		).insert()
		self.plan = plan(
			rules=[
				{
					"account": acc("5301"),
					"cost_center": center(place),
					"method": "Monthly Amount",
					"amount": amount,
					"source": "Contract",
					"source_key": f"ADM-{place}",
					"from_date": JAN,
					"to_date": rs.month_end(FEB),
				}
				for place, amount in self.COSTS.items()
			]
		)
		apply(self.plan)
		for place in self.COSTS:
			self.share(f"ADM-{place}")
		self.plan.reload()
		approve(self.plan)
		self.release = limits(self.plan)
		self.release.submit()

	def share(self, key):
		admin_shares.import_shares(self.plan.name, admin_shares.shares_by_net_sales(self.plan.name, key))

	def read(self, view="AFTER", end="2027-02-28"):
		return read_released_plan(COMPANY, JAN, end, self.release.name, view=view)

	def shares(self, envelope):
		return [r for r in envelope["rows"] if r["layer"] == "ATTRIBUTION" and r["event"] == "ADMINISTRATION"]

	def stored(self, **values):
		"""One share of the cost of A01 in January as it is kept, changed behind the release."""
		name = frappe.db.get_value(
			revenue_plan.DETAIL,
			{
				"plan_version": self.plan.name,
				"layer": revenue_plan.ADMIN,
				"original_cost_center": center("A01"),
				"period_start": JAN,
			},
		)
		frappe.db.set_value(revenue_plan.DETAIL, name, values)
		return name

	def assertConflict(self, *said):
		found = self.read()
		self.assertEqual((found["status"], found["rows"]), ("CONFLICT", []))
		(message,) = [i["message"] for i in found["issues"] if i["code"] == "SHARES_DETACHED"]
		for text in said:
			self.assertIn(text, message)
		self.assertEqual(self.read("ORIGINAL")["status"], "COMPLETE")

	def test_a_share_is_on_the_line_of_its_own_posting(self):
		original, divided = self.read("ORIGINAL"), self.read()
		postings = {r["source_key"]: r for r in original["rows"] if r["layer"] == "POSTING"}
		found = {}
		for share in self.shares(divided):
			source = postings[share["root_key"]]
			for field in ("account", "original_cost_center", "period_start", "statement_line"):
				self.assertEqual(share[field], source[field], (field, share["source_key"]))
			self.assertEqual(share["receiving_cost_center"], center("S01"))
			key = (
				share["original_cost_center"].split(" ")[0],
				share["period_start"],
				share["statement_line"],
			)
			found[key] = flt(found.get(key, 0) + share["signed_base_amount"], 2)
		self.assertEqual(
			found,
			{
				(place, month, line): -self.COSTS[place]
				for place, line in self.LINES.items()
				for month in (JAN, FEB)
			},
		)

	def test_each_line_of_the_company_is_the_same_after_the_allocation(self):
		sums = []
		for view in ("ORIGINAL", "AFTER"):
			lines = {}
			for r in self.read(view)["rows"]:
				if r["account"] == acc("5301") and (view == "AFTER" or r["layer"] == "POSTING"):
					lines[r["statement_line"]] = flt(
						lines.get(r["statement_line"], 0) + r["signed_base_amount"], 2
					)
			sums.append(lines)
		self.assertEqual(sums[0], {"OPEX_ADMIN": -2000, "COGS_MFG": -800, "UNCL_EXPENSE": -140})
		self.assertEqual(sums[1], sums[0])

	def test_only_the_line_is_added_and_nothing_is_stored(self):
		"""A release made before this needs no new release: its documents and its fingerprints stay."""

		def kept():
			doc = frappe.get_doc("Plan Release", self.release.name)
			rows = revenue_plan.details(self.plan.name)
			return (
				doc.modified,
				doc.detail_fingerprint,
				doc.limits_fingerprint,
				revenue_plan.rows_fingerprint(rows),
				[(r.source_key, r.statement_line) for r in rows if r.layer == revenue_plan.ADMIN],
			)

		before, original = kept(), self.read("ORIGINAL")
		first, second = self.read(), self.read()
		self.assertEqual((first["fingerprint"], first["rows"]), (second["fingerprint"], second["rows"]))
		self.assertEqual(kept(), before)
		self.assertEqual({line for _key, line in before[-1]}, {None})
		again = self.read("ORIGINAL")
		self.assertEqual((again["rows"], again["fingerprint"]), (original["rows"], original["fingerprint"]))
		self.assertEqual({r["statement_line"] for r in self.shares(original)}, {None})
		shares = {r["source_key"]: r for r in self.shares(original)}
		self.assertEqual(len(shares), len(self.shares(first)))
		for share in self.shares(first):
			self.assertEqual({**share, "statement_line": None}, shares[share["source_key"]])

	def test_a_share_that_has_its_line(self):
		name = self.stored(statement_line="OPEX_ADMIN")
		key = frappe.db.get_value(revenue_plan.DETAIL, name, "source_key")
		found = self.read()
		self.assertEqual(found["status"], "COMPLETE")
		(share,) = [r for r in self.shares(found) if r["source_key"] == key]
		self.assertEqual(share["statement_line"], "OPEX_ADMIN")
		self.stored(statement_line="OPEX_SELL")
		self.assertConflict("5301", "A01", "Jan 2027")

	def test_a_share_without_its_posting(self):
		"""It names another cost of the same account, or none: it was left out of the answer without a word."""
		self.stored(root_key="FB|ADM-GONE|2027-01-01")
		self.assertConflict("5301", "A01", "Jan 2027")

	def test_a_share_of_another_month_or_cost_center(self):
		(other,) = {
			r["root_key"]
			for r in self.shares(self.read())
			if r["original_cost_center"] == center("P01") and r["period_start"] == FEB
		}
		self.stored(root_key=other)
		self.assertConflict("5301", "A01", "Jan 2027")

	def test_two_postings_with_the_key_of_one_share(self):
		(root,) = {
			r["root_key"]
			for r in self.shares(self.read())
			if r["original_cost_center"] == center("A01") and r["period_start"] == JAN
		}
		for name in frappe.get_all(
			revenue_plan.DETAIL,
			{
				"plan_version": self.plan.name,
				"layer": revenue_plan.ADMIN,
				"original_cost_center": center("P01"),
				"period_start": JAN,
			},
			pluck="name",
		):
			frappe.db.set_value(revenue_plan.DETAIL, name, "root_key", root)
		self.assertConflict("5301", "A01")

	def test_a_cost_that_was_shared_twice(self):
		"""Two assumptions of one account and cost center, each with a file of its own for the whole amount: only one of
		the two sets can be the shares of the cost."""
		doc = plan(
			scenario="Twice",
			rules=[
				{
					"account": acc("5301"),
					"cost_center": center("A01"),
					"method": "Monthly Amount",
					"amount": 1000,
					"source": "Contract",
					"source_key": key,
					"from_date": month,
					"to_date": rs.month_end(month),
				}
				for key, month in (("ADM-JAN", JAN), ("ADM-FEB", FEB))
			],
		)
		apply(doc)
		# since 0.10.0 the import refuses it: this release was made by a version that did not
		with (
			patch.object(admin_shares, "owner", return_value=None),
			patch.object(admin_shares.File, "check_once"),
			patch.object(admin_shares, "check"),
		):
			for key in ("ADM-JAN", "ADM-FEB"):
				admin_shares.import_shares(doc.name, admin_shares.shares_by_net_sales(doc.name, key))
			doc.reload()
			approve(doc)
		self.release = limits(doc)
		self.release.submit()
		self.assertEqual(total(self.read("ORIGINAL"), event="ADMINISTRATION"), -2000)
		self.assertEqual(total(self.read("ORIGINAL"), "ATTRIBUTION", event="ADMINISTRATION"), -4000)
		self.assertConflict("5301", "A01", "Jan 2027", "Feb 2027")

	def test_other_shares_do_not_take_a_line(self):
		"""The rows of the source came with theirs, or without: that is for whoever reads them to see."""
		freight = {
			"plan_version": self.plan.name,
			"layer": "ATTRIBUTION",
			"event": "SELLING_SHARE",
		}
		name = frappe.db.get_value(revenue_plan.DETAIL, freight)
		frappe.db.set_value(revenue_plan.DETAIL, name, "statement_line", None)
		key = frappe.db.get_value(revenue_plan.DETAIL, name, "source_key")
		(share,) = [r for r in self.read()["rows"] if r["source_key"] == key]
		self.assertIsNone(share["statement_line"])
