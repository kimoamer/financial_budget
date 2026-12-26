"""The real app Revenue Budget and this one on one site: from approved sales and costs to released limits.

Skipped where Revenue Budget is not installed, or its version has no read_approved_plan or no sample data
(revenue_budget.tests.january and mixed). The figures are those of the two shared examples of the
specification: January 2027, a profit of 52,000; and local with export sales, a net revenue of 474,180."""

import unittest

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.api.epm_v1 import read_released_plan
from financial_budget.financial_budget import admin_shares, revenue_plan
from financial_budget.tests.revenue_source import accept, apply, approve, limits, make

try:
	from revenue_budget.tests import factory, january, mixed
except ImportError:
	factory = january = mixed = None

START, END = "2027-01-01", "2027-01-31"


def installed():
	return bool(january) and revenue_plan.source_reader() is not None


def account(company, name, root="Expense", **values):
	abbr = frappe.get_cached_value("Company", company, "abbr")
	parent = frappe.db.get_value(
		"Account", {"company": company, "root_type": root, "parent_account": ("is", "not set")}
	)
	return make(
		"Account", f"{name} - {abbr}", account_name=name, company=company, parent_account=parent, **values
	)


def rule(company, event, name, place=None, **values):
	frappe.get_doc(
		dict(
			doctype="Revenue Budget Mapping",
			company=company,
			event=event,
			account=name,
			cost_center=place,
			center_source="This Rule" if place else "Product",
			**values,
		)
	).insert()


def plan(company, *costs):
	"""A plan of 2027 whose administration is entered here: [(key, account, cost center, amount)]."""
	return frappe.get_doc(
		doctype="Plan Version",
		company=company,
		fiscal_year="2027",
		scenario="Base",
		method="Monthly Average",
		cutoff_date="2026-11-30",
		reference_from="2026-01-01",
		reference_to="2026-11-30",
		rules=[
			dict(
				source_key=key,
				account=name,
				cost_center=place,
				amount=amount,
				method="Monthly Amount",
				source="Contract",
				from_date=START,
				to_date=END,
			)
			for key, name, place, amount in costs
		],
	).insert()


def release(doc):
	new = limits(doc)
	new.submit()
	return new


def total(rows, **filters):
	return flt(
		sum(r["signed_base_amount"] or 0 for r in rows if all(r[k] == v for k, v in filters.items())), 2
	)


class IntegrationCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not installed():
			raise unittest.SkipTest("Revenue Budget is not installed on this site")
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", "2026-11-30")
		frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 0)
		cls.build()

	def setUp(self):
		frappe.db.savepoint("integration_case")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="integration_case")


class TestJanuary(IntegrationCase):
	@classmethod
	def build(cls):
		january.masters()
		january.budgets()
		january.cost_plan()
		cls.company = january.COMPANY
		cls.sales = account(cls.company, "Herb Sales", "Income")
		cls.given = account(cls.company, "Discounts Given", "Income", balance_must_be="Debit")
		cls.sold = account(cls.company, "Herbs Sold")
		cls.administration = account(cls.company, "Administration")
		frappe.db.set_value("Account", january.account("loading"), "balance_must_be", "Credit")
		rule(cls.company, "Gross Sales", cls.sales, match_item_group=january.GROUP)
		rule(cls.company, "Line Discount", cls.given)
		rule(cls.company, "Cost of Goods Sold", cls.sold)

	def released(self):
		doc = plan(self.company, ("ADM01", self.administration, january.center("2001"), 6000))
		apply(doc, START, END)
		admin_shares.import_shares(doc.name, admin_shares.shares_by_net_sales(doc.name, "ADM01"))
		doc.reload()
		approve(doc)
		return doc, release(doc)

	def test_the_plan_of_january(self):
		doc, new = self.released()
		self.assertEqual(doc.profit, 52000)
		found = read_released_plan(self.company, START, END, new.name)
		self.assertEqual(found["status"], "Complete", found["issues"])
		posted = [r for r in found["rows"] if r["layer"] == "POSTING"]
		self.assertEqual(
			{
				e: total(posted, event=e)
				for e in ("GROSS_SALES", "LINE_DISCOUNT", "COGS", "SELLING", "ADMINISTRATION")
			},
			{
				"GROSS_SALES": 180000,
				"LINE_DISCOUNT": -10000,
				"COGS": -100000,
				"SELLING": -12000,
				"ADMINISTRATION": -6000,
			},
		)
		self.assertEqual(
			{k: total(posted, original_cost_center=january.center(k)) for k in january.CENTERS},
			{"7101": 70000, "1001": 0, "3001": -12000, "2001": -6000},
		)
		self.assertEqual(sum(flt(r["qty"]) for r in posted if r["event"] == "GROSS_SALES"), 8500)

		final = read_released_plan(self.company, START, END, new.name, view="AFTER")["rows"]
		cells = {(i, c): total(final, item_code=i, customer=c) for i, c in january.SALES}
		self.assertEqual(
			cells,
			{
				("H0015", "NILE"): 20279.41,
				("H0015", "SAFA"): 8691.18,
				("H1029", "NILE"): 12731.08,
				("H1029", "SAFA"): 10298.33,
			},
		)
		self.assertEqual(
			{i: total(final, item_code=i) for i in ("H0015", "H1029")}, {"H0015": 28970.59, "H1029": 23029.41}
		)
		self.assertEqual(
			{c: total(final, customer=c) for c in ("NILE", "SAFA")}, {"NILE": 33010.49, "SAFA": 18989.51}
		)
		self.assertEqual(
			{k: total(final, receiving_cost_center=january.center(k)) for k in ("7101", "1001")},
			{"7101": 52000, "1001": 0},
		)

	def test_a_new_version_of_the_sales(self):
		"""100 more units for SAFA at 20 net. The release keeps its figures; a draft made before must be applied
		again, after the cost plan is approved for the new sales."""
		doc, first = self.released()
		before = read_released_plan(self.company, START, END, first.name)
		new = frappe.get_doc("Plan Version", doc.new_version())
		budget = frappe.get_doc(
			"Customer Revenue Budget", {"company": self.company, "customer": "SAFA", "docstatus": 1}
		)
		factory.change(budget, "Quantity Change", [dict(item_code="H1029", new_qty=1600)])
		with self.assertRaises(frappe.ValidationError) as caught:
			accept(new).send_for_review()
		self.assertIn("was approved for other versions of the sales", str(caught.exception))
		new.reload()
		self.assertTrue(revenue_plan.preview(new.name, START, END)["blocked"])
		old = frappe.get_doc(
			"Item Cost Plan", {"company": self.company, "docstatus": 1, "cost_status": "Active"}
		)
		frappe.get_doc("Item Cost Plan", old.create_revision()).submit()

		apply(new, START, END)
		self.assertIn(
			"were prepared for", new.problems
		)  # the administration was shared for the old cost plan
		admin_shares.import_shares(new.name, admin_shares.shares_by_net_sales(new.name, "ADM01"))
		new.reload()
		approve(new)
		second = release(new)
		self.assertEqual(
			total(read_released_plan(self.company, START, END, second.name)["rows"], layer="POSTING"), 54000
		)
		archived = read_released_plan(self.company, START, END, first.name)
		self.assertEqual((archived["status"], archived["fingerprint"]), ("Archived", before["fingerprint"]))


class TestMixed(IntegrationCase):
	@classmethod
	def build(cls):
		mixed.build()
		cls.company = mixed.COMPANY
		frappe.db.set_value("Account", "Costs Loaded on Stock - MXT", "balance_must_be", "Credit")
		cls.local = account(cls.company, "Local Sales", "Income")
		cls.export = account(cls.company, "Export Sales", "Income")
		cls.sold = account(cls.company, "Goods Sold")
		cls.administration = account(cls.company, "Administration")
		for event in ("Gross Sales", "Line Discount"):
			rule(cls.company, event, cls.local)
			rule(cls.company, event, cls.export, sales_channel="EXPORT")
		rule(cls.company, "Commercial Discount", cls.local)
		rule(cls.company, "Cost of Goods Sold", cls.sold)

	def test_channels_and_products(self):
		centers = {"MIX-H": "7101 H - MXT", "MIX-D": "7303 D - MXT"}
		office = make(
			"Cost Center",
			"Office - MXT",
			cost_center_name="Office",
			company=self.company,
			parent_cost_center=f"{self.company} - MXT",
		)
		doc = plan(self.company, ("ADM01", self.administration, office, 20000))
		apply(doc, START, END)
		cost = admin_shares.cost_version(doc, START)
		admin_shares.import_shares(
			doc.name,
			"\n".join(
				[
					",".join(admin_shares.COLUMNS),
					f"{doc.name},ADM01,{START},{cost},H,MIX-H,12000",
					f"{doc.name},ADM01,{START},{cost},D,MIX-D,8000",
				]
			),
		)
		doc.reload()
		approve(doc)
		found = read_released_plan(self.company, START, END, release(doc).name)
		posted = [r for r in found["rows"] if r["layer"] == "POSTING"]
		self.assertEqual(total(posted, account=self.export), 189000)  # 300 x 6 x 55 and 200 x 9 x 50
		self.assertEqual(total(posted, account=self.local), 285180)  # 171,000 and 120,000 less 5,820
		self.assertEqual(
			{
				c: total(posted, account=self.local, original_cost_center=c, event="COMMERCIAL_DISCOUNT")
				for c in centers.values()
			},
			{"7101 H - MXT": -3420, "7303 D - MXT": -2400},
		)
		self.assertEqual(total(posted, event="COGS"), -278500)
		final = read_released_plan(self.company, START, END, found["release_id"], view="AFTER")["rows"]
		self.assertEqual({i: total(final, item_code=i) for i in centers}, {"MIX-H": 95050, "MIX-D": 52740})
		# the rent that no item carries is a cost of the month: 143,590 before 2,000 other income,
		# 2,000 of depreciation and 1,200 of interest, which are entered in this app
		self.assertEqual(doc.profit, 95050 + 52740 - 3000)
