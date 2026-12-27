"""FB-02 (D-06, checks T05-01 and T05-07): where the sales of another channel, or in another currency, may go.

The income account of an item is the one of its local sales. That one account came with one channel proves nothing: a rule
must say that the export of the item goes there too. The currency is compared with what a rule says, never with the name of a group."""

import frappe

from financial_budget.financial_budget import revenue_plan
from financial_budget.tests import revenue_source as rs
from financial_budget.tests.revenue_source import (
	JAN,
	acc,
	accept,
	apply,
	cells,
	center,
	limits,
	plan,
	rule,
	sale,
)
from financial_budget.tests.test_revenue_plan import NORTH, SOUTH, RevenueCase

END = "2027-01-31"


def abroad(customer=SOUTH, amount=1000, **values):
	"""A sale whose income account came from its item, which is that of the local sales."""
	return sale(
		JAN,
		"FSP-A",
		customer,
		amount,
		**{
			"sales_channel": "Export",
			"account": "4101",
			"original_cost_center": "S01",
			"coverage": "COMPLETE",
			**values,
		},
	)


class RoutingCase(RevenueCase):
	def setUp(self):
		super().setUp()
		for name in frappe.get_all("Revenue Budget Mapping", {"company": rs.COMPANY}, pluck="name"):
			frappe.delete_doc("Revenue Budget Mapping", name)
		self.doc = plan()

	def seen(self):
		return revenue_plan.preview(self.doc.name, JAN, END)

	def found(self, severity="ERROR", code=None):
		return [
			i["message"]
			for i in self.seen()["issues"]
			if i["severity"] == severity and code in (None, i["code"])
		]


class TestExport(RoutingCase):
	def test_export_alone_on_the_account_of_the_item(self):
		self.source.rows = [abroad()]
		seen = self.seen()
		self.assertTrue(seen["blocked"])
		self.assertEqual([p["account"] for p in seen["pending"]], [acc("4101")])
		self.assertIn("EXPORT", self.found(code="ACCOUNT_CONFLICT")[0])
		self.assertRefused("", revenue_plan.apply_approved_plan, self.doc.name, JAN, END, seen["fingerprint"])
		self.doc.reload()
		self.assertFalse(self.doc.revenue_months)

	def test_beside_local_sales_on_another_account(self):
		self.source.rows = [sale(JAN, "FSP-B", NORTH, 500, account="4102", coverage="COMPLETE"), abroad()]
		self.assertTrue(self.seen()["blocked"])

	def test_local_sales_need_no_rule(self):
		for channel in ("Local", None):
			self.source.rows = [abroad(sales_channel=channel)]
			self.assertEqual(self.found(), [])

	def test_one_account_for_both_channels_when_a_rule_says_so(self):
		self.source.rows = [abroad(NORTH, 3000, sales_channel="Local"), abroad()]
		self.assertTrue(self.seen()["blocked"])
		rule("Gross Sales", "4101", "S01", sales_channel="Local")
		self.assertTrue(self.seen()["blocked"])
		rule("Gross Sales", "4101", "S01", sales_channel="Export")
		self.assertEqual(self.found(), [])
		apply(self.doc, end=END)
		self.assertEqual(cells(self.doc), {("4101", "S01"): 4000})

	def test_a_rule_for_every_channel(self):
		"""It proves nothing about export unless it takes the place of the item's account."""
		self.source.rows = [abroad()]
		every = rule("Gross Sales", "4101", "S01")
		self.assertTrue(self.seen()["blocked"])
		every.replaces_item_account = 1
		every.save()
		self.assertFalse(self.seen()["blocked"])

	def test_the_rule_must_hold_for_the_month_and_the_customer(self):
		self.source.rows = [abroad()]
		named = rule("Gross Sales", "4101", "S01", sales_channel="Export", from_date="2027-02-01")
		self.assertTrue(self.seen()["blocked"])
		named.update(dict(from_date=JAN, customer=NORTH))
		named.save()
		self.assertTrue(self.seen()["blocked"])
		named.customer = SOUTH
		named.save()
		self.assertFalse(self.seen()["blocked"])

	def test_an_account_is_never_replaced_silently(self):
		self.source.rows = [abroad()]
		other = rule("Gross Sales", "4102", "S01", sales_channel="Export")
		self.assertIn("let the rule replace it", self.found(code="ACCOUNT_CONFLICT")[0])
		other.replaces_item_account = 1
		other.save()
		apply(self.doc, end=END)
		self.assertEqual(cells(self.doc), {("4102", "S01"): 1000})

	def test_equal_rules_of_which_one_replaces(self):
		"""The same destination, and only one of them may take the place of the account that came: not for the order of names."""
		self.source.rows = [abroad()]
		rule("Gross Sales", "4102", "S01", sales_channel="Export", replaces_item_account=1)
		self.assertRefused(
			"covers the same amounts", rule, "Gross Sales", "4102", "S01", sales_channel="Export"
		)
		twin = rule("Gross Sales", "4102", "S01", sales_channel="Export", priority=1)
		twin.db_set("priority", 0)  # as an import into the table would leave it
		self.assertIn("replace", self.found(code="ACCOUNT_CONFLICT")[0])
		self.source.rows = [abroad(account="4102")]  # the account that came is theirs: they agree
		self.assertFalse(self.seen()["blocked"])

	def test_the_discount_goes_with_its_sale(self):
		off = rs.row(
			JAN,
			"LINE_DISCOUNT",
			"off",
			-100,
			item_code="FSP-A",
			item_group="FSP Herbs",
			customer=SOUTH,
			sales_channel="Export",
			account="4101",
			product_cost_center=center("S01"),
		)
		self.source.rows = [abroad(), off]
		rule("Line Discount", "4101", "S01")
		self.assertTrue(self.seen()["blocked"])
		rule("Gross Sales", "4101", "S01", sales_channel="Export")
		self.assertEqual(self.found(), [])

	def test_a_rule_taken_away_after_the_review(self):
		self.source.rows = [abroad()]
		named = rule("Gross Sales", "4101", "S01", sales_channel="Export")
		apply(self.doc, end=END)
		self.doc.revenue_reviewed = 1
		accept(self.doc).send_for_review()
		named.enabled = 0
		named.save()
		self.assertRefused("EXPORT", self.doc.submit)

	def test_a_rule_taken_away_after_the_approval(self):
		self.source.rows = [abroad()]
		named = rule("Gross Sales", "4101", "S01", sales_channel="Export")
		apply(self.doc, end=END)
		accept(self.doc).send_for_review()
		self.doc.submit()
		named.enabled = 0
		named.save()
		self.assertRefused("EXPORT", lambda: limits(self.doc).submit())


class TestCurrency(RoutingCase):
	def euros(self, customer=SOUTH, **values):
		return abroad(
			customer, 1100, **{"source_amount": 20, "exchange_rate": 55, "source_currency": "EUR", **values}
		)

	def dollars(self, customer=NORTH):
		return abroad(customer, 1000, source_amount=20, exchange_rate=50, source_currency="USD")

	def test_no_policy_is_a_warning_and_no_accusation(self):
		self.source.rows = [self.euros()]
		rule("Gross Sales", "4102", "S01", sales_channel="Export", replaces_item_account=1)
		seen = self.seen()
		self.assertFalse(seen["blocked"])
		self.assertEqual(len(self.found("WARNING", "CURRENCY_UNPROVEN")), 1)
		self.assertIn("EUR", self.found("WARNING")[0])
		apply(self.doc, end=END)
		self.assertEqual(
			cells(self.doc), {("4102", "S01"): 1100}
		)  # the amount of the company, never converted again

	def test_the_currency_of_the_company_needs_none(self):
		self.source.rows = [abroad()]
		rule("Gross Sales", "4102", "S01", sales_channel="Export", replaces_item_account=1)
		self.assertEqual(self.found("WARNING"), [])

	def test_each_currency_by_its_own_rule(self):
		self.source.rows = [self.dollars(), self.euros()]
		common = dict(sales_channel="Export", replaces_item_account=1)
		rule("Gross Sales", "4101", "S01", source_currency="USD", **common)
		self.assertIn("EUR", self.found()[0])
		rule("Gross Sales", "4102", "S01", source_currency="EUR", **common)
		self.assertEqual((self.found(), self.found("WARNING")), ([], []))
		apply(self.doc, end=END)
		self.assertEqual(cells(self.doc), {("4101", "S01"): 1000, ("4102", "S01"): 1100})

	def test_the_closest_rule_is_for_another_currency(self):
		"""T05-07: the group of the customer is that of dollars, and the sale is in euros."""
		self.source.rows = [self.euros()]
		common = dict(sales_channel="Export", replaces_item_account=1)
		near = rule("Gross Sales", "4101", "S01", customer=SOUTH, source_currency="USD", **common)
		rule(
			"Gross Sales", "4102", "S01", **common
		)  # the rest of export: not a way around the rule of this customer
		self.assertIn(near.name, self.found(code="CURRENCY")[0])
		self.assertTrue(self.seen()["blocked"])
		near.source_currency = None
		near.save()
		self.assertFalse(self.seen()["blocked"])
		self.assertEqual(len(self.found("WARNING", "CURRENCY_UNPROVEN")), 1)

	def test_a_missing_rate(self):
		rule(
			"Gross Sales",
			"4102",
			"S01",
			sales_channel="Export",
			replaces_item_account=1,
			source_currency="EUR",
		)
		self.source.rows = [self.euros(exchange_rate=None)]
		self.assertIn("rate", self.found(code="EXCHANGE_RATE")[0])

	def test_the_currency_is_a_part_of_the_question(self):
		"""Two sales that differ in nothing else are not answered with one answer."""
		self.source.rows = [self.euros(), dict(self.dollars(SOUTH), source_key="other", root_key="other")]
		common = dict(sales_channel="Export", replaces_item_account=1)
		rule("Gross Sales", "4101", "S01", source_currency="USD", **common)
		rule("Gross Sales", "4102", "S01", source_currency="EUR", **common)
		self.assertEqual(
			sorted((c["account"], c["source"]) for c in self.seen()["cells"] if c["source"]),
			[(acc("4101"), 1000), (acc("4102"), 1100)],
		)

	def test_what_has_no_currency_of_its_own(self):
		self.assertRefused(
			"cannot name one", rule, "Cost of Goods Sold", "5201", "S01", source_currency="USD"
		)
