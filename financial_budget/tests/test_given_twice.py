"""INT-01 (D-19): the Temporary Allocation does not share a cost Controlling already gave to somebody.

Controlling is optional, so its contract controlling.allocated.v1 is a stand-in here: what this app asks for, what it
decides from the answer, and what it does when there is none. The two real apps together are tested in Controlling."""

import sys
import types
from datetime import date
from unittest.mock import Mock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate

from financial_budget.api import temporary_allocation_v1
from financial_budget.financial_budget.advanced_statements import income_statement
from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta
from financial_budget.tests import fixtures as fx
from financial_budget.tests import test_flexible_scope as fs
from financial_budget.tests.test_advanced_statements import mapping

CONTRACT = "controlling.api.allocated_v1"
PARENTS = ("controlling", "controlling.api")


UNI = "FS Given Uni"
fs.ABBR[UNI] = "FSU"
fs.TREE[UNI] = [(name, None, 0) for name in ("IT", "Library", "Pharmacy", "Business")]


def uni(name):
	return fs.n(name, UNI)


class TestGivenTwice(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.set_settings(enabled=1, enable_profit_and_loss=1)
		fs.setup_company(UNI)
		fx._fiscal_years(UNI)
		fs.post(UNI, "2026-08-10", [("Marketing Expenses", "IT", -1000), ("Salary", "Library", -500)])
		cls.mapping = mapping("Deterministic", "Normalized", fs.rules(UNI), company=UNI).name

	def setUp(self):
		self.rows, self.asked = [], []
		frappe.db.savepoint("fs_given")
		self.addCleanup(frappe.db.rollback, save_point="fs_given")

	def allocate(self, rules=None, to_date="2026-12-31", enable=1, actual=1):
		doc = frappe.get_doc("Financial Statement Mapping", self.mapping)
		doc.update(
			dict(
				enable_temporary_allocation=enable,
				allocation_from_date="2026-07-01",
				allocation_to_date=to_date,
				allocate_actual=actual,
				allocate_budget=1,
			)
		)
		doc.set("allocation_rules", [])
		for source, target, percent in rules or [
			(uni("IT"), uni("Pharmacy"), 100),
			(uni("Library"), uni("Pharmacy"), 100),
		]:
			doc.append(
				"allocation_rules",
				{
					"source_cost_center": source,
					"target_cost_center": target,
					"allocation_percentage": percent,
				},
			)
		doc.save()
		return doc

	def pl(self, allocated=True):
		rows, _summary, notes, _ctx, _groups = income_statement.build(
			dict(
				fiscal_year=fx.FY,
				month=6,
				view="YTD",
				group_by="Cost Center",
				allocation_view=ta.ALLOCATED if allocated else ta.ORIGINAL,
				scope=frappe.as_json([{"company": UNI}]),
			)
		)
		return frappe._dict(rows=rows, notes=notes)

	def answer(self, company, start, end, centers, lock=False):
		self.asked.append((company, str(start), str(end), tuple(centers), lock))
		return [
			row
			for row in self.rows
			if row["cost_center"] in centers and getdate(start) <= row["posting_date"] <= getdate(end)
		]

	def given(
		self, account="Marketing Expenses", center="IT", day="2026-08-10", document="ALR-1", amount=1000.0
	):
		self.rows.append(
			dict(
				schema_version="controlling.allocated.v1",
				company=UNI,
				kind="Allocation Run",
				document=document,
				reference=document or "hidden",
				account=uni(account),
				cost_center=uni(center),
				posting_date=date.fromisoformat(day),
				amount=amount,
			)
		)

	def controlling(self, read=None, module=True, installed=True):
		"""Controlling as this app finds it: installed or not, with its contract, without it, or broken."""
		apps = [a for a in frappe.get_installed_apps() if a != "controlling"]
		modules = {name: types.ModuleType(name) for name in PARENTS}
		for parent in modules.values():
			parent.__path__ = []
		modules[CONTRACT] = types.ModuleType(CONTRACT)
		modules[CONTRACT].read_allocated = read or self.answer
		if not module:
			del modules[CONTRACT]
		stop = patch.dict(sys.modules, modules)
		stop.start()
		if not module:
			sys.modules.pop(CONTRACT, None)
		self.addCleanup(stop.stop)
		listed = patch.object(
			frappe, "get_installed_apps", Mock(return_value=[*apps, *(["controlling"] if installed else [])])
		)
		listed.start()
		self.addCleanup(listed.stop)

	def test_refused_and_named(self):
		self.controlling()
		self.given()
		with self.assertRaisesRegex(frappe.ValidationError, "ALR-1.*IT - FSU"):
			self.allocate()
		company, start, end, centers, locked = self.asked[0]
		self.assertEqual((company, start, end, locked), (UNI, "2026-07-01", "2026-12-31", True))
		self.assertEqual(set(centers), {uni("IT"), uni("Library")})

	def test_the_rules_being_saved_decide(self):
		"""Not those in the database: the dates, the kind of amount, the centers and the scope are the new ones."""
		self.controlling()
		self.given()
		self.allocate(to_date="2026-07-31")
		self.allocate(actual=0)
		self.allocate(rules=[(uni("Library"), uni("Pharmacy"), 100)])
		self.allocate(enable=0)
		with self.assertRaisesRegex(frappe.ValidationError, "ALR-1"):
			self.allocate()

	def test_the_scope_of_a_line(self):
		self.controlling()
		self.given()
		doc = frappe.get_doc("Financial Statement Mapping", self.mapping)
		doc.update(
			dict(allocation_from_date="2026-07-01", allocation_to_date="2026-12-31", allocate_actual=1)
		)
		line = ta.state_of(doc).mapping.resolve(uni("Marketing Expenses"), uni("IT")).code
		other = next(
			code
			for code, roots in ta.state_of(doc).mapping.definition.mappable.items()
			if code != line and "Expense" in roots
		)
		for code, found in ((line, 1), (other, 0)):
			doc.set("allocation_rules", [])
			doc.append(
				"allocation_rules",
				{
					"source_cost_center": uni("IT"),
					"target_cost_center": uni("Pharmacy"),
					"allocation_percentage": 100,
					"allocation_scope": ta.LINES,
					"report_line": code,
				},
			)
			doc.enable_temporary_allocation = 1
			self.assertEqual(len(ta.given_by_analysis(doc)), found, code)

	def test_without_controlling(self):
		self.given()
		self.controlling(installed=False)
		self.allocate()
		self.assertEqual(self.asked, [])

	def test_an_older_controlling_is_not_a_broken_one(self):
		"""Without the contract the setting is saved with a warning. One that fails stops it, and the report as posted
		still answers."""
		self.controlling(module=False)
		frappe.clear_messages()
		self.allocate()
		self.assertIn("This version of Controlling", str(frappe.get_message_log()))
		self.assertTrue(any("This version of Controlling" in n for n in self.pl().notes))

	def test_a_reader_that_fails(self):
		self.allocate()
		self.controlling(read=Mock(side_effect=RuntimeError("no table")))
		with self.assertRaisesRegex(frappe.ValidationError, "could not be read"):
			self.pl()
		self.assertTrue(self.pl(allocated=False).rows)
		with self.assertRaisesRegex(frappe.ValidationError, "could not be read"):
			self.allocate(to_date="2026-11-30")

	def test_an_overlap_from_before(self):
		"""Told at every save, refused in the allocated view, and no reason to refuse other changes."""
		it = [(uni("IT"), uni("Pharmacy"), 100)]
		self.allocate(it)
		self.controlling()
		self.given()
		frappe.clear_messages()
		self.allocate(it)
		self.assertIn("ALR-1", str(frappe.get_message_log()))
		with self.assertRaisesRegex(frappe.ValidationError, "ALR-1"):
			self.pl()
		self.assertTrue(self.pl(allocated=False).rows)
		self.given(document="ALR-3", center="Library", day="2026-10-02")
		with self.assertRaisesRegex(frappe.ValidationError, "ALR-3"):
			self.allocate()
		self.allocate(enable=0)  # after which the one from before is an overlap like any other
		with self.assertRaisesRegex(frappe.ValidationError, "ALR-1"):
			self.allocate(it)

	def test_a_document_the_user_may_not_read(self):
		self.controlling()
		self.given(document=None, amount=None)
		with self.assertRaises(frappe.ValidationError) as e:
			self.allocate()
		self.assertIn("you may not read it", str(e.exception))
		self.assertNotIn("0.00", str(e.exception))

	def test_the_company_is_locked_before_the_mapping(self):
		"""An approval in Controlling takes them in the same order."""
		self.allocate()
		seen = []
		real = frappe.db.get_value

		def watch(doctype, *args, **kwargs):
			if kwargs.get("for_update"):
				seen.append(doctype)
			return real(doctype, *args, **kwargs)

		with patch.object(frappe.db, "get_value", watch):
			self.allocate(to_date="2026-11-30")
		self.assertEqual(seen[:2], ["Company", "Financial Statement Mapping"])

	def test_the_contract_for_others(self):
		"""What an app reads of these rules: the same answer as the report's, and the text of the rules."""
		self.assertIsNone(temporary_allocation_v1.read_rules(UNI, "2026-08-01", "2026-08-31"))
		doc = self.allocate(rules=[(uni("IT"), uni("Pharmacy"), 60), (uni("IT"), uni("Business"), 40)])
		for lock in (False, True):
			rules = temporary_allocation_v1.read_rules(UNI, "2026-08-01", "2026-08-31", lock=lock)
			self.assertEqual(rules.schema_version, "financial_budget.temporary_allocation.v1")
			self.assertEqual(
				rules.covers(uni("Salary"), uni("IT"), "2026-08-10"),
				[(uni("Pharmacy"), 60.0), (uni("Business"), 40.0)],
			)
			self.assertIsNone(rules.covers(uni("Salary"), uni("Library"), "2026-08-10"))
			self.assertIsNone(rules.covers(uni("Salary"), uni("IT"), "2027-02-10"))
			self.assertEqual(
				rules.reference, frappe.as_json({"mapping": doc.name, "rules": ta.config(doc)}, indent=None)
			)
		self.assertIsNone(temporary_allocation_v1.read_rules(UNI, "2027-02-01", "2027-02-28"))
		self.allocate(actual=0)
		self.assertIsNone(temporary_allocation_v1.read_rules(UNI, "2026-08-01", "2026-08-31"))
