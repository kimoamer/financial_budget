"""The factory's cost that did not go into stock, shared between the items of a plan.

The figures are those of the task: 400 posted, 240 loaded on goods and 160 left, of which 75 and 25 are given and 60
kept on purpose. They are typed here, not taken from a result."""

import csv
import io
import json

import frappe
from frappe.utils import flt

from financial_budget.api.epm_v1 import read_released_plan
from financial_budget.financial_budget import admin_shares, factory_shares, revenue_plan
from financial_budget.tests import revenue_source as rs
from financial_budget.tests.revenue_source import (
	COMPANY,
	FEB,
	JAN,
	Source,
	acc,
	apply,
	approve,
	cells,
	center,
	cost,
	limits,
	plan,
	quantity,
	row,
	sale,
)
from financial_budget.tests.test_planning import user
from financial_budget.tests.test_revenue_plan import RevenueCase, ledgers, total

NORTH, SOUTH = rs.CUSTOMERS
HEAD = (*factory_shares.COLUMNS, *factory_shares.OPTIONAL)


def family(month, key, whole, loaded=0, left=None, account="5113", **values):
	"""The rows Revenue Budget sends for one factory cost: the cost, what was loaded on goods, and what is left."""
	posting = cost(
		month, "FACTORY_EXPENSE", key, -whole, account, "P01", statement_line="LABOR_EXPENSE", **values
	)
	root = posting["source_key"]
	out = [posting]
	if loaded:
		out.append(
			row(
				month,
				"ABSORPTION",
				key,
				loaded,
				parent=root,
				original_cost_center="P01",
				statement_line="LABOR_ABSORBED",
				coverage="ACCOUNT_PENDING",
			)
		)
		out.append(
			dict(
				row(month, "CONVERSION_SHARE", key, None, "DRIVER", root, item_code="FSP-A", qty=10),
				source_amount=loaded,
			)
		)
	left = whole - loaded if left is None else left
	if left:
		out.append(
			row(
				month,
				"RETAINED",
				key,
				-left,
				"ATTRIBUTION",
				root,
				receiving_cost_center=center("P01"),
				statement_line="LABOR_EXPENSE",
				coverage="RETAINED",
				reason="Not planned on goods -> Period",
			)
		)
	return out


def sold(month=JAN):
	rows = [
		sale(month, "FSP-A", NORTH, 1000),
		sale(month, "FSP-A", SOUTH, 500),
		sale(month, "FSP-B", NORTH, 500),
	]
	return [*rows, *map(quantity, rows)]


def made(month, item):
	return dict(row(month, "PRODUCTION", item, None, "DRIVER", item_code=item, qty=10), source_amount=80)


class FactoryCase(RevenueCase):
	def setUp(self):
		super().setUp()
		self.source.rows = [*sold(), *family(JAN, "WAGES", 400, 240), made(JAN, "FSP-A")]

	def draft(self, end="2027-01-31", **values):
		doc = plan(**values)
		apply(doc, end=end)
		rs.other_months(doc)  # this test plans no sales in them
		return doc

	def listed(self, doc):
		return factory_shares.costs_of(doc.name)

	def listed_of(self, doc):
		return factory_shares.of_plan(doc.name)[0]

	def file(self, doc, *shares, **changes):
		"""shares: (item, amount, {column: value}). The rest is what the plan says of its only cost."""
		found = self.listed(doc)["costs"]
		one = next((c for c in found if c["source_key"].split("|")[1] == changes.pop("cost", "WAGES")), None)
		out = io.StringIO()
		writer = csv.DictWriter(out, HEAD, restval="")
		writer.writeheader()
		for item, amount, *more in shares:
			writer.writerow(
				{
					"plan_version": doc.name,
					"source_key": one["source_key"],
					"period_start": one["month"],
					"source_revision": one["revision"],
					"item_code": item,
					"amount": amount,
					**(more[0] if more else {}),
					**changes,
				}
			)
		return out.getvalue()

	def write(self, doc, content, **values):
		seen = factory_shares.preview_attribution(doc.name, content)
		self.assertEqual(seen["errors"], [])
		answer = factory_shares.attribute_costs(doc.name, content, seen["fingerprint"], **values)
		doc.reload()
		return answer

	def usual(self, doc, **values):
		content = self.file(doc, ("FSP-A", 75), ("FSP-B", 25), ("", 60, {"reason": "Idle capacity"}))
		return self.write(doc, content, **values)

	def refused(self, doc, text, content):
		seen = factory_shares.preview_attribution(doc.name, content)
		self.assertIn(text, " | ".join(seen["errors"]))
		before = self.kept(doc)
		self.assertRefused(text, factory_shares.attribute_costs, doc.name, content, seen["fingerprint"])
		self.assertEqual(self.kept(doc), before)

	def kept(self, doc):
		return sorted(
			(r.item_code or "", r.customer or "", r.signed_base_amount, r.coverage)
			for r in revenue_plan.factory_details(doc.name)
		)

	def release(self, doc):
		approve(doc)
		found = limits(doc)
		found.submit()
		return found

	def read(self, found, view="AFTER", start=JAN, end="2027-01-31"):
		return read_released_plan(COMPANY, start, end, found.name, view=view)

	def leaves(self, envelope):
		return sorted(
			(r["item_code"] or "", r["signed_base_amount"], r["coverage"])
			for r in envelope["rows"]
			if r["event"] == "RETAINED"
		)


class TestAttribution(FactoryCase):
	def test_what_the_plan_shows_of_each_cost(self):
		doc = self.draft()
		(one,) = self.listed(doc)["costs"]
		self.assertEqual(
			{
				f: one[f]
				for f in (
					"month",
					"source_name",
					"account",
					"cost_center",
					"whole",
					"loaded",
					"left",
					"shared",
					"kept",
					"open",
					"error",
				)
			},
			{
				"month": JAN,
				"source_name": NORTH,
				"account": acc("5113"),
				"cost_center": center("P01"),
				"whole": 400,
				"loaded": 240,
				"left": 160,
				"shared": 0,
				"kept": 0,
				"open": 160,
				"error": None,
			},
		)
		head, line = list(csv.reader(io.StringIO(self.listed(doc)["content"])))
		self.assertEqual(tuple(head), HEAD)
		self.assertEqual(line[:4], [doc.name, one["source_key"], JAN, one["revision"]])

	def test_seventy_five_twenty_five_and_sixty(self):
		doc = self.draft()
		plan_before = cells(doc)
		budgets, books = frappe.db.count("Budget"), ledgers()
		source = [r for r in revenue_plan.details(doc.name)]
		content = self.file(doc, ("FSP-A", 75), ("FSP-B", 25), ("", 60, {"reason": "Idle capacity"}))
		seen = factory_shares.preview_attribution(doc.name, content)
		self.assertEqual(self.kept(doc), [])  # looking writes nothing
		self.assertEqual(
			[(r["item_code"], r["before"], r["amount"], r["change"]) for r in seen["rows"]],
			[("FSP-A", 0, 75, 75), ("FSP-B", 0, 25, 25), (None, 0, 60, 60)],
		)
		(one,) = seen["costs"]
		self.assertEqual([one[f] for f in ("left", "shared", "kept", "open")], [160, 100, 60, 0])
		self.write(doc, content)
		self.assertEqual(
			self.kept(doc),
			[
				("", "", -60, "RETAINED"),
				("FSP-A", "", -75, "NO_CUSTOMER"),
				("FSP-B", "", -25, "NO_CUSTOMER"),
			],
		)
		# what came from the source is as it came, and the plan has the same amounts
		self.assertEqual(revenue_plan.details(doc.name), source)
		self.assertEqual(cells(doc), plan_before)
		self.assertEqual((frappe.db.count("Budget"), ledgers()), (budgets, books))
		self.assertFalse(doc.problems)
		rows = revenue_plan.factory_details(doc.name)
		(retained,) = [r for r in source if r.event == "RETAINED"]
		for r in rows:
			self.assertEqual(
				(r.parent_key, r.root_key, r.account, r.original_cost_center, cstr(r.period_start)),
				(
					retained.source_key,
					retained.root_key,
					retained.account,
					retained.original_cost_center,
					JAN,
				),
			)
		self.assertEqual(len({r.source_key for r in rows}), 3)

	def test_after_has_the_shares_in_the_place_of_what_was_left(self):
		doc = self.draft()
		self.usual(doc)
		found = self.release(doc)
		original, after = self.read(found, "ORIGINAL"), self.read(found)
		self.assertEqual((original["status"], after["status"]), ("COMPLETE", "COMPLETE"))
		self.assertEqual(
			self.leaves(after),
			[("", -60, "RETAINED"), ("FSP-A", -75, "NO_CUSTOMER"), ("FSP-B", -25, "NO_CUSTOMER")],
		)
		self.assertEqual(self.leaves(original), [("", -160, "RETAINED")])
		whole = [r["signed_base_amount"] for r in after["rows"] if r["layer"] != "DRIVER"]
		self.assertEqual(flt(sum(whole), 2), total(original))
		self.assertEqual(total(original), 2000 - 160)
		family_net = {
			"ORIGINAL": total(original, event="FACTORY_EXPENSE") + total(original, event="ABSORPTION"),
			"AFTER": sum(
				r["signed_base_amount"]
				for r in after["rows"]
				if r["event"] in ("FACTORY_EXPENSE", "ABSORPTION", "RETAINED") and r["layer"] != "DRIVER"
			),
		}
		self.assertEqual(family_net, {"ORIGINAL": -160, "AFTER": -160})
		loaded = [r["signed_base_amount"] for r in after["rows"] if r["coverage"] == "ABSORBED"]
		self.assertEqual((loaded, total(after, event="ABSORPTION")), ([-240], 240))
		keys = {r["layer"] for r in after["rows"]}
		self.assertLessEqual(keys, {"POSTING", "ATTRIBUTION", "COMPONENT", "DRIVER"})  # as the contract says
		# the stock and the sales are the same in both views
		for event in ("SALES_QTY", "PRODUCTION", "CONVERSION_SHARE"):
			self.assertEqual(
				[(r["item_code"], r["qty"]) for r in after["rows"] if r["event"] == event],
				[(r["item_code"], r["qty"]) for r in original["rows"] if r["event"] == event],
			)
		# a reader of the postings sees the rows of the source, and none of this app's
		self.assertEqual(len(original["rows"]), len(revenue_plan.details(doc.name)))

	def test_without_shares_nothing_is_different(self):
		found = self.release(self.draft())
		after = self.read(found)
		self.assertEqual(self.leaves(after), [("", -160, "RETAINED")])
		self.assertFalse(found.factory_fingerprint)
		self.assertNotIn("factory", after["manifest"])

	def test_what_is_kept_is_not_what_was_not_finished(self):
		"""60 with a reason belong to nobody. 60 that no line speaks of are not known yet."""
		doc = self.draft()
		self.write(doc, self.file(doc, ("FSP-A", 75), ("FSP-B", 25)))
		(one,) = self.listed(doc)["costs"]
		self.assertEqual([one[f] for f in ("shared", "kept", "open")], [100, 0, 60])
		self.assertIn("60.00", doc.gaps)  # someone accepts it before the plan is approved
		found = self.release(doc)
		after = self.read(found)
		self.assertEqual(
			self.leaves(after),
			[("", -60, "UNALLOCATED"), ("FSP-A", -75, "NO_CUSTOMER"), ("FSP-B", -25, "NO_CUSTOMER")],
		)
		(issue,) = [i for i in after["issues"] if i["code"] == "FACTORY_NOT_SHARED"]
		self.assertEqual(issue["severity"], "WARNING")
		self.assertIn("60.00", issue["message"])

	def test_percentages(self):
		doc = self.draft()
		more = {"basis": "Machine hours of the budget"}
		self.write(
			doc,
			self.file(
				doc,
				("FSP-A", "", {"percent": 33.333333, **more}),
				("FSP-B", "", {"percent": 33.333333, **more}),
				("", "", {"percent": 33.333334, "reason": "Idle capacity", **more}),
			),
		)
		self.assertEqual(sorted(a for _i, _c, a, _o in self.kept(doc)), [-53.34, -53.33, -53.33])
		rows = revenue_plan.factory_details(doc.name)
		self.assertEqual({r.share_basis for r in rows}, {"Machine hours of the budget"})
		self.assertEqual({flt(r.share_percent, 2) for r in rows}, {33.33})
		self.refused(doc, "basis", self.file(doc, ("FSP-A", "", {"percent": 50})))
		self.refused(doc, "either", self.file(doc, ("FSP-A", 10, {"percent": 50, **more})))
		self.refused(doc, "either", self.file(doc, ("FSP-A", "")))

	def test_a_customer_only_with_a_sale(self):
		doc = self.draft()
		content = self.file(
			doc,
			("FSP-A", 75, {"customer": SOUTH}),
			("FSP-B", 25, {"sales_row_id": f"FSP-B-{NORTH}"}),
		)
		self.write(doc, content)
		self.assertEqual(
			self.kept(doc), [("FSP-A", SOUTH, -75, "COMPLETE"), ("FSP-B", NORTH, -25, "COMPLETE")]
		)
		self.refused(doc, SOUTH, self.file(doc, ("FSP-B", 25, {"customer": SOUTH})))

	def test_who_may_have_a_share(self):
		"""An item of the month's plan, sold or made. A kept part names nobody and says why."""
		self.source.rows.append(made(JAN, "FSP-B"))
		self.source.rows = [
			r for r in self.source.rows if r["event"] == "PRODUCTION" or r["item_code"] != "FSP-B"
		]
		doc = self.draft()
		self.write(doc, self.file(doc, ("FSP-B", 25)))  # made and not sold: no sale says its cost center
		(r,) = revenue_plan.factory_details(doc.name)
		self.assertEqual((r.item_group, r.receiving_cost_center), ("FSP Teas", center("P01")))
		self.refused(doc, "Nothing", self.file(doc, ("Nothing", 25)))
		self.refused(doc, "reason", self.file(doc, ("", 25)))
		self.refused(
			doc, "customer", self.file(doc, ("", 25, {"reason": "Idle capacity", "customer": NORTH}))
		)

	def test_more_than_what_is_left(self):
		"""200 is less than the 400 of the cost and more than the 160 that are left of it."""
		doc = self.draft()
		self.refused(doc, "160.00", self.file(doc, ("FSP-A", 200)))
		self.refused(doc, "160.00", self.file(doc, ("FSP-A", 150), ("", 10.01, {"reason": "Idle"})))
		self.refused(doc, "sign", self.file(doc, ("FSP-A", -75)))
		self.refused(doc, "zero", self.file(doc, ("FSP-A", 0)))
		self.refused(doc, "cent", self.file(doc, ("FSP-A", 1.005)))

	def test_the_same_beneficiary_twice(self):
		doc = self.draft()
		self.refused(doc, "twice", self.file(doc, ("FSP-A", 75), ("FSP-A", 25)))
		both = ("FSP-A", 25, {"customer": NORTH}), ("FSP-A", 50, {"customer": SOUTH})
		self.write(doc, self.file(doc, *both))
		self.refused(
			doc,
			"twice",
			self.file(doc, ("", 30, {"reason": "Idle capacity"}), ("", 30, {"reason": "Strike"})),
		)

	def test_nothing_loaded_and_all_loaded(self):
		self.source.rows = [
			*sold(),
			*family(JAN, "WAGES", 400),
			*family(JAN, "POWER", 100, 100, account="5112"),
		]
		doc = self.draft()
		found = {c["source_key"].split("|")[1]: c for c in self.listed(doc)["costs"]}
		self.assertEqual([found["WAGES"][f] for f in ("whole", "loaded", "left")], [400, 0, 400])
		self.assertEqual([found["POWER"][f] for f in ("whole", "loaded", "left")], [100, 100, 0])
		self.assertIsNone(found["POWER"]["error"])
		self.assertNotIn("POWER", self.listed(doc)["content"])  # nothing of it is left to share
		self.write(doc, self.file(doc, ("FSP-A", 300), ("FSP-B", 100)))
		after = self.read(self.release(doc))
		self.assertEqual(self.leaves(after), [("FSP-A", -300, "NO_CUSTOMER"), ("FSP-B", -100, "NO_CUSTOMER")])
		self.assertEqual(sum(r["signed_base_amount"] for r in after["rows"] if r["layer"] != "DRIVER"), 1600)

	def test_a_credit(self):
		"""A cost that the plan gives back: what is left of it is an income of 50, and so are its shares."""
		self.source.rows = [*sold(), *family(JAN, "WAGES", -50)]
		doc = self.draft()
		(one,) = self.listed(doc)["costs"]
		self.assertEqual([one["whole"], one["left"]], [-50, -50])
		self.refused(doc, "sign", self.file(doc, ("FSP-A", 30)))
		self.write(doc, self.file(doc, ("FSP-A", -30), ("FSP-B", -20)))
		self.assertEqual([a for _i, _c, a, _o in self.kept(doc)], [30, 20])
		after = self.read(self.release(doc))
		self.assertEqual(sum(r["signed_base_amount"] for r in after["rows"] if r["layer"] != "DRIVER"), 2050)

	def test_a_source_that_does_not_agree_with_itself(self):
		"""400 less 240 is 160. A source that says 150, or says nothing, is not guessed for."""
		self.source.rows = [*sold(), *family(JAN, "WAGES", 400, 240, left=150)]
		doc = plan()
		seen = revenue_plan.preview(doc.name, JAN, "2027-01-31")
		self.assertTrue(seen["blocked"])
		(issue,) = [i for i in seen["issues"] if i["code"] == "FACTORY_LEFT"]
		self.assertIn("WAGES|RETAINED", issue["message"])
		self.source.rows = [r for r in self.source.rows if r["event"] != "RETAINED"]
		doc = self.draft(scenario="Silent")
		(one,) = self.listed(doc)["costs"]
		self.assertIn("WAGES", one["error"])
		self.assertEqual(one["left"], None)
		self.assertNotIn("WAGES", self.listed(doc)["content"])

	def test_only_a_factory_cost(self):
		"""What is left of a selling cost has the same name in the source and is not for this action."""
		freight = cost(JAN, "SELLING_EXPENSE", "FREIGHT", -90, "5201", "S01")
		self.source.rows += [
			freight,
			row(JAN, "RETAINED", "FREIGHT", -90, "ATTRIBUTION", freight["source_key"], coverage="RETAINED"),
		]
		doc = self.draft()
		self.assertEqual([c["source_key"].split("|")[1] for c in self.listed(doc)["costs"]], ["WAGES"])
		content = self.file(doc, ("FSP-A", 75)).replace("|WAGES|RETAINED", "|FREIGHT|RETAINED")
		self.refused(doc, "FREIGHT", content)


class TestChange(FactoryCase):
	def two_months(self):
		self.source.rows += [*sold(FEB), *family(FEB, "WAGES", 400, 240)]
		return self.draft(end="2027-02-28")

	def test_one_month_does_not_change_the_other(self):
		doc = self.two_months()
		by = {}
		for one in self.listed(doc)["costs"]:
			by[one["month"]] = one
		self.usual(doc)
		content = self.file(doc, ("FSP-B", 160))
		feb = content.replace(by[JAN]["source_key"], by[FEB]["source_key"]).replace(JAN, FEB)
		self.refused(doc, "revision", feb)  # a file of January is not one of February
		feb = feb.replace(by[JAN]["revision"], by[FEB]["revision"])
		self.write(doc, feb)
		self.assertEqual(len(self.kept(doc)), 4)
		self.write(doc, content)  # January again: its three rows give way to one
		self.assertEqual(self.kept(doc), [("FSP-B", "", -160, "NO_CUSTOMER")] * 2)
		wrong = content.replace(f",{JAN},", f",{FEB},")
		self.refused(doc, "month", wrong)

	def test_one_request_is_answered_once(self):
		doc = self.draft()
		content = self.file(doc, ("FSP-A", 75))
		seen = factory_shares.preview_attribution(doc.name, content)
		args = (doc.name, content, seen["fingerprint"])
		first = factory_shares.attribute_costs(*args, request_id="one")
		written = frappe.get_all(revenue_plan.DETAIL, {"plan_version": doc.name}, ["name", "creation"])
		again = factory_shares.attribute_costs(*args, request_id="one")
		self.assertEqual(dict(first, repeated=True), again)
		self.assertEqual(
			frappe.get_all(revenue_plan.DETAIL, {"plan_version": doc.name}, ["name", "creation"]), written
		)
		self.assertRefused(
			"something else",
			factory_shares.attribute_costs,
			doc.name,
			self.file(doc, ("FSP-A", 80)),
			seen["fingerprint"],
			request_id="one",
		)
		# another person's look from before the shares were written
		self.assertRefused("Preview it again", factory_shares.attribute_costs, *args, request_id="two")

	def test_a_source_that_changed(self):
		doc = self.draft()
		self.usual(doc)
		content = self.file(doc, ("FSP-A", 75))
		seen = factory_shares.preview_attribution(doc.name, content)
		apply(doc, end="2027-01-31")  # the same source again: the shares are still right
		self.assertFalse(doc.problems)
		self.assertEqual(len(self.kept(doc)), 3)
		self.source.rows = [*sold(), *family(JAN, "WAGES", 400, 300), made(JAN, "FSP-A")]
		apply(doc, end="2027-01-31")
		self.assertIn("WAGES", doc.problems)
		self.assertEqual(doc.status, "Blocked")
		self.assertRefused("WAGES", doc.send_for_review)
		self.refused(doc, "revision", content)
		self.assertRefused(
			"Preview it again", factory_shares.attribute_costs, doc.name, content, seen["fingerprint"]
		)
		self.write(doc, self.file(doc, ("FSP-A", 100)))
		self.assertFalse(doc.problems)

	def test_a_cost_that_left_the_plan(self):
		doc = self.draft()
		self.usual(doc)
		(one,) = self.listed(doc)["costs"]
		self.source.rows = sold()
		apply(doc, end="2027-01-31")
		self.assertIn("WAGES", doc.problems)
		(gone,) = self.listed(doc)["costs"]
		self.assertEqual((gone["source_key"], gone["shared"], gone["kept"]), (one["source_key"], 100, 60))
		factory_shares.remove_attribution(doc.name, one["source_key"])
		doc.reload()
		self.assertEqual((self.kept(doc), doc.problems or "", doc.factory_fingerprint), ([], "", None))

	def test_a_new_version_starts_without_shares(self):
		doc = self.draft()
		self.usual(doc)
		approve(doc)
		new = frappe.get_doc("Plan Version", doc.new_version())
		self.assertEqual((self.kept(new), new.factory_fingerprint), ([], None))
		self.assertEqual(len(self.kept(doc)), 3)
		self.assertIn(doc.name, new.gaps)  # said, not dropped in silence
		self.usual(new)
		self.assertNotIn(doc.name, new.gaps or "")

	def test_removing_the_sales_removes_their_shares(self):
		doc = self.draft()
		self.usual(doc)
		revenue_plan.remove(doc.name)
		doc.reload()
		self.assertEqual((self.kept(doc), doc.factory_fingerprint), ([], None))

	def test_administration_has_its_own_shares(self):
		doc = self.draft(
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
		self.usual(doc)
		admin_shares.import_shares(doc.name, admin_shares.shares_by_net_sales(doc.name, "ADM01"))
		doc.reload()
		before = doc.detail_fingerprint
		self.write(doc, self.file(doc, ("FSP-A", 100), ("", 60, {"reason": "Idle capacity"})))
		self.assertEqual(
			doc.detail_fingerprint, before
		)  # one says the source, the other what was decided here
		self.assertEqual(len(revenue_plan.details(doc.name, layer=revenue_plan.ADMIN)), 3)
		after = self.read(self.release(doc))
		self.assertEqual(total(after, "ATTRIBUTION", event="ADMINISTRATION"), -1000)
		self.assertEqual(total(after, "ATTRIBUTION", event="RETAINED"), -160)


class TestApproval(FactoryCase):
	def test_shares_do_not_change_the_limits(self):
		doc = self.draft()
		first = self.release(self.draft(scenario="Plain"))
		self.usual(doc)
		second = self.release(doc)
		self.assertTrue(second.factory_fingerprint)
		self.assertEqual(second.factory_fingerprint, doc.factory_fingerprint)
		self.assertEqual(second.limits_fingerprint, first.limits_fingerprint)
		self.assertEqual((second.income, second.expense), (first.income, first.expense))

	def test_a_new_version_with_other_shares_only(self):
		"""The limits are written again and are the same to the cent. No ledger is touched, and each release keeps its own
		shares, also after the second one is reversed."""
		books = ledgers()
		doc = self.draft()
		self.usual(doc)
		first = self.release(doc)
		new = frappe.get_doc("Plan Version", doc.new_version())
		self.write(new, self.file(new, ("FSP-B", 160)))
		second = self.release(new)
		self.assertEqual(second.limits_fingerprint, first.limits_fingerprint)
		self.assertNotEqual(second.factory_fingerprint, first.factory_fingerprint)
		parts = [("", -60, "RETAINED"), ("FSP-A", -75, "NO_CUSTOMER"), ("FSP-B", -25, "NO_CUSTOMER")]
		self.assertEqual(self.leaves(self.read(second)), [("FSP-B", -160, "NO_CUSTOMER")])
		self.assertEqual(self.read(first)["status"], "ARCHIVED")
		self.assertEqual(self.leaves(self.read(first)), parts)
		second.reload()
		second.cancel()
		again = self.read(first)
		self.assertEqual((again["status"], self.leaves(again)), ("COMPLETE", parts))
		self.assertEqual(
			frappe.db.get_value("Plan Release", first.name, "limits_fingerprint"), first.limits_fingerprint
		)
		self.assertEqual(ledgers(), books)

	def test_shares_changed_behind_the_plan(self):
		doc = self.draft()
		self.usual(doc)
		name = frappe.db.get_value(
			revenue_plan.DETAIL,
			{"plan_version": doc.name, "item_code": "FSP-A", "layer": revenue_plan.FACTORY},
		)
		frappe.db.set_value(revenue_plan.DETAIL, name, "signed_base_amount", -70)
		self.assertRefused("changed after", doc.send_for_review)
		frappe.db.set_value(revenue_plan.DETAIL, name, "signed_base_amount", -75)
		doc.reload()
		found = self.release(doc)
		frappe.db.set_value(revenue_plan.DETAIL, name, "item_code", "FSP-B")
		after = self.read(found)
		self.assertEqual((after["status"], after["rows"]), ("CONFLICT", []))
		self.assertIn("FACTORY_SHARES_CHANGED", {i["code"] for i in after["issues"]})
		self.assertEqual(self.read(found, "ORIGINAL")["status"], "COMPLETE")  # the plan itself is whole

	def test_a_plan_under_review_goes_back(self):
		doc = self.draft()
		rs.accept(doc).send_for_review()
		self.assertEqual(doc.status, "Under Review")
		self.usual(doc)
		self.assertEqual(doc.status, "Calculated")

	def test_only_a_draft_and_only_who_sees_the_whole_plan(self):
		doc = self.draft()
		content = self.file(doc, ("FSP-A", 75))
		seen = factory_shares.preview_attribution(doc.name, content)
		calls = (
			(factory_shares.costs_of, doc.name),
			(factory_shares.preview_attribution, doc.name, content),
			(factory_shares.attribute_costs, doc.name, content, seen["fingerprint"]),
			(factory_shares.remove_attribution, doc.name, "x"),
		)
		reader = user("fsp-factory@example.com", "Accounts Manager")
		frappe.get_doc(doctype="User Permission", user=reader, allow="Customer", for_value=NORTH).insert()
		for person in (reader, user("fsp-other@example.com", "Sales User")):
			frappe.set_user(person)
			for call, *args in calls:
				self.assertRaises(frappe.PermissionError, call, *args)
		frappe.set_user("Administrator")
		approve(doc)
		for call, *args in calls:
			self.assertRefused("is approved", call, *args)

	def test_kept_with_the_plan(self):
		"""What the plan was approved with says which part was given to whom, on which line, and which was kept."""
		doc = self.draft()
		self.usual(doc)
		approve(doc)
		(one,) = json.loads(frappe.db.get_value("Plan Version", doc.name, "classification_snapshot"))[
			"factory"
		]
		self.assertEqual(
			[one["month"], one["left"], one["shared"], one["kept"], one["open"]], [JAN, 160, 100, 60, 0]
		)
		self.assertEqual(one["reason"], "Idle capacity")
		(cost,) = self.listed_of(doc)
		for field in ("source_key", "source_name", "revision", "account", "cost_center", "statement_line"):
			self.assertEqual(one[field], cost.about()[field])
			self.assertTrue(one[field], field)
		self.assertEqual(one["policy"], revenue_plan.applied(doc)[JAN]["policy"])
		self.assertTrue(one["policy"])

	def test_a_part_of_a_month_has_no_shares(self):
		doc = self.draft()
		self.usual(doc)
		found = self.read(self.release(doc), end="2027-01-15")
		self.assertEqual({i["code"] for i in found["issues"]} & {"DAILY_SHARE"}, {"DAILY_SHARE"})
		self.assertFalse([r for r in found["rows"] if r["layer"] == "ATTRIBUTION"])


def cstr(value):
	return frappe.utils.cstr(value)
