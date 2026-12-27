"""The real app Revenue Budget and this one on one site: from approved sales and costs to released limits.

Skipped where Revenue Budget is not installed or has no read_approved_plan. The figures are those of the shared
example of the specification, January 2027: net sales 170,000 and an operating profit of 52,000."""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.api.epm_v1 import read_released_plan
from financial_budget.financial_budget import admin_shares, factory_shares, revenue_plan
from financial_budget.tests.revenue_source import accept, approve, limits

try:
	from revenue_budget.tests import utils as rb
except ImportError:
	rb = None

START, END = "2027-01-01", "2027-01-31"


def installed():
	return bool(rb) and revenue_plan.source_reader() is not None


def total(rows, field="signed_base_amount", **filters):
	return flt(sum(flt(r[field]) for r in rows if all(r[k] == v for k, v in filters.items())), 2)


class IntegrationCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not installed():
			raise unittest.SkipTest("Revenue Budget is not installed on this site")
		cls.data = rb.setup_cost_master_data(rb.setup_master_data())
		company = cls.company = cls.data.company
		cls.given = rb.ensure_account(company, "RB Discounts", "Income")
		cls.sold = rb.ensure_account(company, "RB Goods Sold")
		cls.loaded = rb.ensure_account(company, "RB Loaded on Stock")
		cls.administration = rb.ensure_account(company, "RB Administration")
		cls.export = rb.ensure_account(company, "RB Export Sales", "Income")
		cls.office = rb.ensure_cost_center(company, "2001", "RB Office")
		frappe.db.commit()  # nosemgrep: shared master data, like that of the other app

	def setUp(self):
		frappe.db.set_single_value("Accounts Settings", "acc_frozen_upto", "2026-11-30")
		frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 0)
		frappe.db.set_value("Account", self.given, "balance_must_be", "Debit")
		frappe.db.set_value("Account", self.loaded, "balance_must_be", "Credit")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.clear_cache(doctype="Financial Budget Settings")

	def rule(self, event, account, place=None, **values):
		return frappe.get_doc(
			dict(
				doctype="Revenue Budget Mapping",
				company=self.company,
				event=event,
				account=account,
				cost_center=place,
				center_source="This Rule" if place else "Product",
				**values,
			)
		).insert()

	def rules(self):
		self.rule("Line Discount", self.given)
		self.rule("Cost of Goods Sold", self.sold)
		self.rule("Factory Cost Absorbed", self.loaded)

	def january(self):
		rb.make_sample_sales(self.data)
		return rb.make_cost_plan(self.data)

	def plan(self, *more, scenario="Base"):
		"""A plan of 2027: administration on the office, and no sales in the other months, said in so many words."""
		return frappe.get_doc(
			doctype="Plan Version",
			company=self.company,
			fiscal_year=self.data.fiscal_year,
			scenario=scenario,
			method="Monthly Average",
			cutoff_date="2026-11-30",
			reference_from="2026-01-01",
			reference_to="2026-11-30",
			rules=[
				dict(
					source_key="ADM01",
					account=self.administration,
					cost_center=self.office,
					amount=6000,
					method="Monthly Amount",
					source="Contract",
					from_date=START,
					to_date=END,
				),
				*(
					dict(
						account=account,
						cost_center=self.data.product_line,
						amount=0,
						method="Monthly Amount",
						source="Training sample: January only",
						from_date="2027-02-01",
						to_date="2027-12-31",
					)
					for account in (self.data.income_account, *more)
				),
			],
		).insert()

	def preview(self, doc):
		return revenue_plan.preview(doc.name, START, END)

	def apply(self, doc):
		seen = self.preview(doc)
		revenue_plan.apply_approved_plan(doc.name, START, END, seen["fingerprint"])
		doc.reload()
		return seen

	def released(self):
		self.rules()
		doc = self.plan()
		self.apply(doc)
		admin_shares.import_shares(doc.name, admin_shares.shares_by_net_sales(doc.name, "ADM01"))
		doc.reload()
		approve(doc)
		new = limits(doc)
		new.submit()
		return doc, new

	def issues(self, found, severity="ERROR"):
		return [i["code"] for i in found["issues"] if i["severity"] == severity]


class TestPreview(IntegrationCase):
	def written(self):
		return [
			frappe.db.count(d)
			for d in ("Plan Rule", "Plan Line Item", "Budget", revenue_plan.DETAIL, revenue_plan.REQUEST)
		]

	def test_first_delivery(self):
		"""The totals of the source stand before any account is chosen, and every waiting amount has a name."""
		self.january()
		doc, before = self.plan(), self.written()
		found = self.preview(doc)
		self.assertEqual(self.preview(doc)["fingerprint"], found["fingerprint"])
		self.assertEqual(self.written(), before)
		(month,) = found["summary"]
		self.assertEqual(
			{k: month[k] for k in ("net_sales", "cogs", "factory", "selling", "before_admin")},
			{"net_sales": 170000, "cogs": -100000, "factory": 0, "selling": -12000, "before_admin": 58000},
		)
		self.assertEqual((month["gross_sales"], month["line_discount"], month["qty"]), (180000, -10000, 8500))
		waiting = {}
		for p in found["pending"]:
			waiting[p["event"]] = waiting.get(p["event"], 0) + p["amount"]
		self.assertEqual(waiting, {"LINE_DISCOUNT": -10000, "COGS": -100000, "ABSORPTION": 22000})
		self.assertEqual((found["status"], found["blocked"]), ("COMPLETE", True))
		self.assertIn("RB-ITEM-A", str([i["message"] for i in found["issues"]]))

		self.rules()
		found = self.preview(doc)
		self.assertEqual((found["pending"], found["blocked"], found["summary"]), ([], False, [month]))
		self.assertEqual(self.written(), before)

	def test_a_discount_and_a_return_in_another_currency(self):
		"""Ten units at 10 less 1 each, and two come back: 72 of the customer's currency is 3,600 at 50. The actual's
		same figures are in Controlling's test_epm_v1 (INT-02)."""
		rb.make_budget(
			self.data,
			currency="USD",
			exchange_rate=50,
			items=[
				dict(
					sales_row_id="ABROAD-01",
					item_code="RB-ITEM-A",
					planned_qty=10,
					planned_rate=10,
					discount_mode="Unit Amount",
					discount_unit_amount=1,
					planned_return_quantity=2,
				)
			],
		)
		found = self.preview(self.plan())
		(month,) = found["summary"]
		self.assertEqual(
			(month["net_sales"], month["gross_sales"], month["line_discount"], month["qty"]),
			(3600, 5000, -500, 8),
		)
		source = revenue_plan.source_reader()(company=self.company, period_start=START, period_end=END)
		sold = [r for r in source["rows"] if r["sales_row_id"] == "ABROAD-01" and r["layer"] == "POSTING"]
		self.assertEqual(total(sold), 3600)
		self.assertEqual(total(sold, "source_amount"), 72)
		self.assertEqual({(r["source_currency"], r["exchange_rate"]) for r in sold}, {("USD", 50)})

	def test_sales_without_costs(self):
		rb.make_sample_sales(self.data)
		self.rules()
		found = self.preview(self.plan())
		(month,) = found["summary"]
		self.assertEqual((month["net_sales"], month["cogs"], month["before_admin"]), (170000, None, None))
		self.assertEqual((found["status"], self.issues(found)), ("PARTIAL", ["NO_COST_PLAN"]))
		self.assertTrue(found["blocked"])

	def test_a_stale_cost_plan_shows_no_profit(self):
		self.january()
		self.rules()
		budget = frappe.get_doc(
			"Customer Revenue Budget", {"company": self.company, "customer": self.data.safa, "docstatus": 1}
		)
		rb.make_change(budget, "Quantity Change", [dict(item_code="RB-ITEM-B", new_qty=1600)])
		found = self.preview(self.plan())
		(month,) = found["summary"]
		self.assertEqual((month["net_sales"], month["before_admin"]), (172000, None))
		self.assertIn("COST_PLAN_STALE", self.issues(found))

	def test_an_empty_month(self):
		found = self.preview(self.plan())
		self.assertEqual(
			(found["status"], found["blocked"], self.issues(found)), ("EMPTY", True, ["NO_APPROVED_SALES"])
		)

	def test_a_draft_budget_holds_the_approval(self):
		"""The draft of the plan may take the approved part; it is not approved while a customer is waiting."""
		self.january()
		self.rules()
		rb.make_budget(self.data, customer=rb.ensure_customer("RB Test Third"), submit=False)
		doc = self.plan()
		found = self.apply(doc)
		self.assertFalse(found["blocked"])
		self.assertEqual([h["code"] for h in found["holds"]], ["DRAFT_BUDGETS_PENDING"])
		with self.assertRaisesRegex(frappe.ValidationError, "draft customer budgets"):
			accept(doc).send_for_review()

	def test_who_may_look(self):
		self.january()
		self.rules()
		doc = self.plan()
		reader = rb.ensure_user("rb-finance@example.com", ["Accounts Manager"])
		frappe.set_user(reader)
		self.assertFalse(self.preview(doc)["blocked"])
		frappe.set_user("Administrator")
		frappe.get_doc(
			doctype="User Permission", user=reader, allow="Customer", for_value=self.data.nile
		).insert()
		frappe.set_user(reader)
		self.assertRaises(frappe.PermissionError, self.preview, doc)
		frappe.set_user("Administrator")
		with patch.object(revenue_plan, "source_reader", return_value=None):
			self.assertRaisesRegex(frappe.ValidationError, "not installed", self.preview, doc)


class TestRouting(IntegrationCase):
	def two_channels(self, **export):
		"""1,000 of cost: 70 units sold here and 30 abroad, at 10 each."""
		item = dict(item_code="RB-ITEM-A", planned_rate=40)
		rb.make_budget(self.data, customer=self.data.nile, items=[dict(item, planned_qty=70)])
		rb.make_budget(
			self.data, customer=self.data.safa, is_export=1, items=[dict(item, planned_qty=30, **export)]
		)
		plan = frappe.new_doc("Item Cost Plan")
		plan.update(
			{"company": self.company, "fiscal_year": self.data.fiscal_year, "budget_month": "January"}
		)
		plan.append(
			"items",
			dict(item_code="RB-ITEM-A", material_source="Manual", raw_unit_cost=10, material_reason="Quote"),
		)
		frappe.db.set_single_value("Revenue Budget Settings", "allow_cost_plan_self_approval", 1)
		plan.insert().submit()

	def sold_by(self, found, account):
		return {
			c["cost_center"]: c["source"] for c in found["cells"] if c["account"] == account and c["source"]
		}

	def test_cost_of_goods_sold_follows_the_channel(self):
		self.two_channels()
		abroad = rb.ensure_account(self.company, "RB Goods Sold Abroad")
		self.rule("Gross Sales", self.data.income_account, sales_channel="LOCAL")
		self.rule("Gross Sales", self.export, sales_channel="EXPORT", replaces_item_account=1)
		self.rule("Cost of Goods Sold", self.sold)
		self.rule("Cost of Goods Sold", abroad, sales_channel="EXPORT")
		doc = self.plan(self.export)
		found = self.apply(doc)
		line = self.data.product_line
		self.assertEqual(
			(self.sold_by(found, self.sold), self.sold_by(found, abroad)), ({line: 700}, {line: 300})
		)
		self.assertEqual(found["summary"][0]["cogs"], -1000)
		rows = revenue_plan.details(doc.name)
		self.assertEqual(total(rows, event="COGS", layer="POSTING"), -1000)
		self.assertEqual(
			{(r.account, r.customer): r.signed_base_amount for r in rows if r.event == "COGS_SALE"},
			{(self.sold, self.data.nile): -700, (abroad, self.data.safa): -300},
		)
		self.assertEqual(total(rows, layer="COMPONENT"), -1000)

	def test_a_local_account_on_an_export_line_waits_for_a_person(self):
		self.two_channels()
		self.rule("Cost of Goods Sold", self.sold)
		doc = self.plan(self.export)
		self.assertIn("ACCOUNT_CONFLICT", self.issues(self.preview(doc)))
		here = self.rule("Gross Sales", self.data.income_account, sales_channel="LOCAL")
		self.assertIn("ACCOUNT_CONFLICT", self.issues(self.preview(doc)))
		abroad = self.rule("Gross Sales", self.export, sales_channel="EXPORT")
		found = self.preview(doc)
		self.assertIn("ACCOUNT_CONFLICT", self.issues(found))
		self.assertEqual({p["account"] for p in found["pending"]}, {self.data.income_account})
		abroad.replaces_item_account = 1
		abroad.save()
		found = self.preview(doc)
		self.assertEqual((found["blocked"], found["pending"]), (False, []))
		self.assertEqual(self.sold_by(found, self.export), {self.data.product_line: 1200})
		self.assertEqual(self.sold_by(found, here.account), {self.data.product_line: 2800})

	def test_a_product_moved_later_does_not_move_its_approved_sales(self):
		self.january()
		self.rules()
		doc = self.plan()
		self.apply(doc)
		item = frappe.get_doc("Item", "RB-ITEM-A")
		for row in item.item_defaults:
			if row.company == self.company:
				row.update({"income_account": self.export, "selling_cost_center": self.office})
		item.save(ignore_permissions=True)
		accept(doc).send_for_review()
		doc.submit()
		self.assertEqual((doc.status, doc.profit), ("Approved", 52000))


class TestRelease(IntegrationCase):
	def test_the_plan_of_january(self):
		self.january()
		doc, new = self.released()
		self.assertEqual(doc.profit, 52000)
		found = read_released_plan(self.company, START, END, new.name)
		self.assertEqual(found["status"], "COMPLETE", found["issues"])
		posted = [r for r in found["rows"] if r["layer"] == "POSTING"]
		self.assertEqual(
			{e: total(posted, event=e) for e in {r["event"] for r in posted}},
			{
				"SALES_GROSS": 180000,
				"LINE_DISCOUNT": -10000,
				"COGS": -100000,
				"FACTORY_EXPENSE": -22000,
				"ABSORPTION": 22000,
				"SELLING_EXPENSE": -12000,
				"ADMINISTRATION": -6000,
			},
		)
		data = self.data
		self.assertEqual(
			{
				k: total(posted, original_cost_center=k)
				for k in (data.product_line, data.factory, data.selling, self.office)
			},
			{data.product_line: 70000, data.factory: 0, data.selling: -12000, self.office: -6000},
		)
		shares = [r for r in found["rows"] if r["event"] == "ADMINISTRATION" and r["layer"] == "ATTRIBUTION"]
		self.assertEqual(
			{r["sales_row_id"]: -r["signed_base_amount"] for r in shares},
			{"SALE-01": 2470.59, "SALE-02": 1058.82, "SALE-03": 1411.77, "SALE-04": 1058.82},
		)
		final = read_released_plan(self.company, START, END, new.name, view="AFTER")["rows"]
		cells = {
			(i, c): total(final, item_code=i, customer=c)
			for i in ("RB-ITEM-A", "RB-ITEM-B")
			for c in (data.nile, data.safa)
		}
		self.assertEqual(
			cells,
			{
				("RB-ITEM-A", data.nile): 20279.41,
				("RB-ITEM-A", data.safa): 8691.18,
				("RB-ITEM-B", data.nile): 12731.08,
				("RB-ITEM-B", data.safa): 10298.33,
			},
		)
		self.assertEqual(total(final), 52000)
		self.assertEqual(total(final, receiving_cost_center=data.product_line), 52000)
		self.assertEqual(total(final, "qty", event="SALES_QTY"), 8500)
		(month,) = found["manifest"]["months"]
		self.assertEqual(month["cost"]["doctype"], "Item Cost Plan")
		self.assertEqual(len(month["sales"]), 2)

	def test_a_cost_no_item_carries(self):
		"""500 of power the machines did not need: 57,500 before administration and 51,500 after it."""
		rb.make_sample_sales(self.data)
		rb.make_cost_plan(self.data, totals=rb.idle_power())
		doc, new = self.released()
		self.assertEqual(doc.profit, 51500)
		final = read_released_plan(self.company, START, END, new.name, view="AFTER")["rows"]
		self.assertEqual(total(final), 51500)
		self.assertEqual(total(final, receiving_cost_center=self.data.factory), -500)
		self.assertEqual([r["signed_base_amount"] for r in final if r["event"] == "RETAINED"], [-500])
		self.assertNotIn("UNALLOCATED", {r["coverage"] for r in final})

	def test_that_cost_given_to_items(self):
		"""The same 500, as the source really sends it: 300 and 125 to the items, 75 kept. The 51,500 do not move."""
		rb.make_sample_sales(self.data)
		rb.make_cost_plan(self.data, totals=rb.idle_power())
		self.rules()
		doc = self.plan()
		self.apply(doc)
		admin_shares.import_shares(doc.name, admin_shares.shares_by_net_sales(doc.name, "ADM01"))
		found = factory_shares.costs_of(doc.name)
		self.assertEqual([c["error"] for c in found["costs"] if c["error"]], [])
		(one,) = [c for c in found["costs"] if c["left"]]
		self.assertEqual((one["left"], one["whole"] - one["loaded"]), (500, 500))
		head, line = found["content"].splitlines()
		start = line.split(",")[:4]
		content = "\n".join(
			[
				head,
				",".join([*start, "RB-ITEM-A", "300", "", "", "", "", "", ""]),
				",".join([*start, "RB-ITEM-B", "", "25", "Machine hours", self.data.safa, "", "", ""]),
				",".join([*start, "", "75", "", "", "", "", "", "Strike week"]),
			]
		)
		seen = factory_shares.preview_attribution(doc.name, content)
		self.assertEqual(seen["errors"], [])
		factory_shares.attribute_costs(doc.name, content, seen["fingerprint"])
		doc.reload()
		approve(doc)
		new = limits(doc)
		new.submit()
		self.assertEqual(doc.profit, 51500)
		original = read_released_plan(self.company, START, END, new.name)["rows"]
		self.assertEqual([r["signed_base_amount"] for r in original if r["event"] == "RETAINED"], [-500])
		final = read_released_plan(self.company, START, END, new.name, view="AFTER")["rows"]
		self.assertEqual(total(final), 51500)
		self.assertEqual(
			{
				(r["item_code"], r["customer"]): r["signed_base_amount"]
				for r in final
				if r["event"] == "RETAINED"
			},
			{("RB-ITEM-A", None): -300, ("RB-ITEM-B", self.data.safa): -125, (None, None): -75},
		)
		self.assertEqual(total(final, receiving_cost_center=self.data.factory), -75)
		self.assertEqual(total(final, receiving_cost_center=self.data.product_line), 51575)

	def test_a_new_version_of_the_sales(self):
		"""1,500 units at 1 more. The release keeps its figures; the next version must be applied again."""
		cost = self.january()
		doc, first = self.released()
		before = read_released_plan(self.company, START, END, first.name)
		new = frappe.get_doc("Plan Version", doc.new_version())
		budget = frappe.get_doc(
			"Customer Revenue Budget", {"company": self.company, "customer": self.data.safa, "docstatus": 1}
		)
		rb.make_change(budget, "Price Change", [dict(item_code="RB-ITEM-B", new_rate=23)])
		with self.assertRaises(frappe.ValidationError) as caught:
			accept(new).send_for_review()
		self.assertIn(
			f"{budget.name} of the manifest is no longer the approved document", str(caught.exception)
		)
		new.reload()
		self.assertTrue(self.preview(new)["blocked"])
		from revenue_budget.revenue_budget.doctype.item_cost_plan.item_cost_plan import create_revision

		revision = frappe.get_doc("Item Cost Plan", create_revision(cost.name, "More sales"))
		revision.submit()
		self.apply(new)
		self.assertIn("were prepared for", new.problems)
		admin_shares.import_shares(new.name, admin_shares.shares_by_net_sales(new.name, "ADM01"))
		new.reload()
		approve(new)
		second = limits(new)
		second.submit()
		self.assertEqual(new.profit, 53500)
		archived = read_released_plan(self.company, START, END, first.name)
		self.assertEqual((archived["status"], archived["fingerprint"]), ("ARCHIVED", before["fingerprint"]))
		self.assertEqual(
			(archived["manifest"]["months"][0]["cost"]["name"], cost.name), (cost.name, cost.name)
		)
