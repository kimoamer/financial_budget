"""Temporary Cost Center Allocation in the Advanced P&L (reporting only).

Company FS Uni (FSU), fiscal year 2026-07-01..2027-06-30, leaf cost centers:
  IT, Library (shared sources); Faculties {Pharmacy, Engineering, Business, Physical Therapy,
  Organic Agriculture}. Allocation 2026-07-01..2026-12-31:
  IT -> Pharmacy 49.44, Engineering 8.63, Business 5.79, Physical Therapy 23.68, Organic Agriculture 12.46
  Library -> Pharmacy 50, Engineering 50
GL (Journal Entries, rolled back):
  2026-08-10 Marketing 100,000 @ IT; Salary 10,000 @ Library; Sales 50,000 @ Pharmacy
  2027-02-10 Marketing 20,000 @ IT (after the allocation: stays on IT)
  2025-08-10 Marketing 40,000 @ IT (last year)
Budgets 2026-2027: Marketing 200,000 @ IT (room for the extra postings of the tests); Sales 12,000 @ Faculties (a group budget)
Hand figures, Jul-Dec 2026: Pharmacy gets 49,440 + 5,000; Engineering 8,630 + 5,000;
Business 5,790; Physical Therapy 23,680; Organic Agriculture 12,460; IT and Library 0.
"""

import frappe
from frappe.desk.query_report import _export_query, generate_report_result, run
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import income_statement
from financial_budget.financial_budget.advanced_statements import mapping as mapping_module
from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta
from financial_budget.tests import fixtures as fx
from financial_budget.tests import test_flexible_scope as fs
from financial_budget.tests.test_advanced_statements import mapping

UNI = "FS Uni"
FACULTIES = {
	"Pharmacy": 49.44,
	"Engineering": 8.63,
	"Business": 5.79,
	"Physical Therapy": 23.68,
	"Organic Agriculture": 12.46,
}
fs.ABBR[UNI] = "FSU"
fs.TREE[UNI] = [
	("IT", None, 0),
	("Library", None, 0),
	("Faculties", None, 1),
	*((name, "Faculties", 0) for name in FACULTIES),
]
USER = "fs-alloc-restricted@example.com"
n = fs.n


def uni(name):
	return n(name, UNI)


def it_rules():
	return [(uni("IT"), uni(t), pct) for t, pct in FACULTIES.items()]


def library_rules():
	return [(uni("Library"), uni("Pharmacy"), 50), (uni("Library"), uni("Engineering"), 50)]


class TestTemporaryAllocation(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.set_settings(enabled=1, enable_profit_and_loss=1)
		for company in (UNI, fs.TEX):
			fs.setup_company(company)
			fx._fiscal_years(company)
		fs.post(
			UNI,
			"2026-08-10",
			[
				("Marketing Expenses", "IT", -100000),
				("Salary", "Library", -10000),
				("Sales", "Pharmacy", 50000),
			],
		)
		fs.post(UNI, "2027-02-10", [("Marketing Expenses", "IT", -20000)])
		fs.post(UNI, "2025-08-10", [("Marketing Expenses", "IT", -40000)])
		fs.post(fs.TEX, "2026-08-10", [("Sales", "Tex Sales", 700)])
		fx.budget([(uni("Marketing Expenses"), 200000)], cost_center=uni("IT"), company=UNI)
		fx.budget([(uni("Sales"), 12000)], cost_center=uni("Faculties"), company=UNI)
		cls.mapping = mapping("Deterministic", "Normalized", fs.rules(UNI), company=UNI).name
		mapping("Deterministic", "Normalized", fs.rules(fs.TEX), company=fs.TEX)

	def setUp(self):
		frappe.db.savepoint("fs_alloc")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="fs_alloc")

	# helpers
	def allocate(self, rules=None, from_date="2026-07-01", to_date="2026-12-31", enable=1, **kw):
		doc = frappe.get_doc("Financial Statement Mapping", self.mapping)
		doc.update(
			dict(
				enable_temporary_allocation=enable,
				allocation_from_date=from_date,
				allocation_to_date=to_date,
				allocate_actual=kw.get("actual", 1),
				allocate_budget=kw.get("budget", 1),
			)
		)
		doc.set("allocation_rules", [])
		for src, tgt, pct in it_rules() + library_rules() if rules is None else rules:
			doc.append(
				"allocation_rules",
				{"source_cost_center": src, "target_cost_center": tgt, "allocation_percentage": pct},
			)
		doc.save()
		return doc

	def pl(self, entries=None, allocated=True, month=6, **kw):
		f = dict(
			fiscal_year=fx.FY,
			month=month,
			view="YTD",
			show_plan=1,
			show_last_year=1,
			show_detail=1,
			check_native=1,
			group_by="Cost Center",
			allocation_view=ta.ALLOCATED if allocated else ta.ORIGINAL,
		)
		f.update(kw, scope=frappe.as_json(entries or [{"company": UNI}]))
		rows, summary, notes, _ctx, groups = income_statement.build(f)
		labels = [label for _k, label in groups]
		lines = {r.line_code: r for r in rows if r.row_kind not in ("detail", "disclosure")}

		def at(cc, code="OPEX_SELL", measure="actual"):
			label = uni(cc)
			return lines[code].get(f"g{labels.index(label)}_{measure}") if label in labels else None

		return frappe._dict(
			rows=rows, lines=lines, summary=summary, notes=notes, at=at, labels=labels,
			details=[r for r in rows if r.row_kind == "detail"],
		)  # fmt: skip

	def assert_same_totals(self, a, b, measures=("actual", "plan", "last_year")):
		for code in ("REV_LOCAL", "OPEX_SELL", "OPEX_ADMIN", "NET_PROFIT"):
			for m in measures:
				self.assertAlmostEqual(flt(a.lines[code][m]), flt(b.lines[code][m]), 6, f"{code} {m}")

	# feature disabled, enabled, disabled again
	def test_disabled_keeps_original_output(self):
		before = self.pl(allocated=False).rows
		self.assertEqual(self.pl(allocated=True).rows, before)  # not configured: original cost centers
		self.assertIn("not configured", "".join(self.pl(allocated=True).notes))
		self.allocate()
		self.assertEqual(self.pl(allocated=False).rows, before)  # the original view never changes
		self.allocate(enable=0)  # rules kept as history, nothing applied
		self.assertEqual(self.pl(allocated=True).rows, before)
		doc = frappe.get_doc("Financial Statement Mapping", self.mapping)
		self.assertEqual(len(doc.allocation_rules), 7)
		self.assertEqual(doc.config_hash, mapping_module.config_hash(doc))

	def test_hash_changes_only_with_enabled_allocation(self):
		plain = frappe.get_doc("Financial Statement Mapping", self.mapping).config_hash
		self.assertNotEqual(self.allocate().config_hash, plain)
		self.assertEqual(self.allocate(enable=0).config_hash, plain)

	# the example: 100,000 over five faculties, a second source, exact reconciliation
	def test_shares_and_reconciliation(self):
		self.allocate()
		original, after = self.pl(allocated=False), self.pl()
		for faculty, pct in FACULTIES.items():
			self.assertAlmostEqual(after.at(faculty), 100000 * pct / 100, 6, faculty)
		self.assertAlmostEqual(after.at("Pharmacy", "OPEX_ADMIN"), 5000)
		self.assertAlmostEqual(after.at("Engineering", "OPEX_ADMIN"), 5000)
		self.assertAlmostEqual(flt(after.at("IT")), 0)  # moved, not copied
		self.assertAlmostEqual(original.at("IT"), 100000)
		self.assert_same_totals(original, after)
		self.assertAlmostEqual(after.lines["OPEX_SELL"].actual, 100000)
		note = "".join(after.notes)
		self.assertIn("Temporary Allocation: Active for FS Uni", note)
		self.assertIn("2 source cost center(s)", note)
		self.assertIn("reconciliation difference", note)
		self.assertEqual(after.summary.actual_match, "Matched")  # the check compares the posted GL
		# drill-down: the share names its source, percentage and source amount, never as posted on it
		share = next(
			d
			for d in after.details
			if d.get("allocated_from") == uni("IT") and d.cost_center == uni("Pharmacy")
		)
		self.assertAlmostEqual(share.allocation_pct, 49.44)
		self.assertAlmostEqual(share.source_actual, 100000)
		self.assertAlmostEqual(share.actual, 49440)
		self.assertIn("allocated 49.44% from", share.line)
		self.assertFalse(
			[d for d in after.details if d.cost_center == uni("IT") and abs(flt(d.actual)) > 0.005]
		)

	def test_actual_only_budget_only_and_both(self):
		original = self.pl(allocated=False)
		it_plan = original.at("IT", measure="plan")  # Jul-Dec of the 200,000 budget, by its days
		self.assertGreater(it_plan, 0)
		self.allocate(budget=0)
		r = self.pl()
		self.assertAlmostEqual(r.at("Pharmacy"), 49440)
		self.assertAlmostEqual(r.at("IT", measure="plan"), it_plan)
		self.assertIsNone(r.at("Pharmacy", measure="plan"))
		self.allocate(actual=0)
		r = self.pl()
		self.assertAlmostEqual(r.at("IT"), 100000)
		self.assertAlmostEqual(r.at("Pharmacy", measure="plan"), it_plan * 0.4944, 2)
		self.assertAlmostEqual(flt(r.at("IT", measure="plan")), 0, 6)
		self.allocate()
		r = self.pl()
		self.assertAlmostEqual(r.at("Pharmacy"), 49440)
		self.assertAlmostEqual(
			sum(r.at(f, measure="plan") for f in FACULTIES), it_plan, 6
		)  # the shares add up to the source budget
		self.assert_same_totals(original, r)

	# last year by its own dates; a range across the end date; boundaries
	def test_last_year_uses_historical_dates(self):
		self.allocate()  # 2026-07-01..2026-12-31: the 2025 entry is outside
		r = self.pl()
		self.assertAlmostEqual(r.at("IT", measure="last_year"), 40000)
		self.assertAlmostEqual(flt(r.at("Pharmacy", measure="last_year")), 0)
		self.allocate(from_date="2025-07-01")
		r = self.pl()
		self.assertAlmostEqual(r.at("Pharmacy", measure="last_year"), 40000 * 0.4944)
		self.assertAlmostEqual(flt(r.at("IT", measure="last_year")), 0)
		self.assert_same_totals(self.pl(allocated=False), r)

	def test_period_across_the_end_date(self):
		self.allocate()
		original, r = self.pl(allocated=False, month=12), self.pl(month=12)  # Jul 2026 - Jun 2027
		self.assertAlmostEqual(r.at("IT"), 20000)  # February 2027: after the end date, as posted
		self.assertAlmostEqual(r.at("Pharmacy"), 49440)
		full = original.at("IT", measure="plan")
		self.assertAlmostEqual(full, 200000, 6)
		# the budget days after the end date stay on IT, the others are shared
		self.assertAlmostEqual(
			r.at("IT", measure="plan") + sum(r.at(f, measure="plan") for f in FACULTIES), full, 6
		)
		self.assertGreater(r.at("IT", measure="plan"), 0)
		self.assert_same_totals(original, r)
		by_month = self.pl(month=12, group_by="Period", periodicity="Monthly")
		self.assert_same_totals(original, by_month)

	def test_date_boundaries(self):
		fs.post(UNI, "2026-09-15", [("Marketing Expenses", "IT", -1000)])
		fs.post(UNI, "2026-09-16", [("Marketing Expenses", "IT", -3000)])
		self.allocate(from_date="2026-08-10", to_date="2026-09-15")  # both ends included
		r = self.pl()
		self.assertAlmostEqual(r.at("Pharmacy"), 101000 * 0.4944, 6)
		self.assertAlmostEqual(r.at("IT"), 3000)

	# signs and rounding
	def test_negative_and_reversed_amounts(self):
		fs.post(UNI, "2026-09-01", [("Marketing Expenses", "IT", 30000)])  # a credit: reverses part
		fs.post(UNI, "2026-09-02", [("Sales", "IT", -500)])  # a debit on income
		self.allocate()
		original, r = self.pl(allocated=False), self.pl()
		self.assertAlmostEqual(r.at("Pharmacy"), 70000 * 0.4944, 6)
		self.assertAlmostEqual(r.at("Pharmacy", "REV_LOCAL"), 50000 - 500 * 0.4944, 6)
		self.assert_same_totals(original, r)

	def test_rounding_is_deterministic_and_exact(self):
		targets = [(uni(t), pct) for t, pct in FACULTIES.items()]
		shares = ta.split(333.33, targets, 2)
		self.assertEqual([s for _t, s, _p in shares[:-1]], [164.8, 28.77, 19.3, 78.93])
		self.assertAlmostEqual(sum(s for _t, s, _p in shares), 333.33, 9)
		self.assertEqual(shares, ta.split(333.33, targets, 2))
		fs.post(UNI, "2026-09-01", [("Marketing Expenses", "IT", -333.33)])
		self.allocate()
		self.assert_same_totals(self.pl(allocated=False), self.pl())

	# validation
	def test_validation(self):
		it, ph, en = uni("IT"), uni("Pharmacy"), uni("Engineering")
		bad = {
			"percentage": [(it, ph, 0), (it, en, 100)],
			"over 100": [(it, ph, 120)],
			"not 100%": [(it, ph, 60), (it, en, 30)],
			"listed twice": [(it, ph, 50), (it, ph, 50)],
			"itself": [(it, it, 100)],
			"cascading": [(it, ph, 100), (ph, en, 100)],
			"circular": [(it, ph, 100), (ph, it, 100)],
			"does not belong": [(it, n("Tex Sales", fs.TEX), 100)],
			"group": [(it, uni("Faculties"), 100)],
		}
		expected = {"over 100": "at most 100", "circular": "cannot also be a source"}
		expected["cascading"] = "cannot also be a source"
		for case, rules in bad.items():
			with self.subTest(case), self.assertRaises(frappe.ValidationError) as e:
				self.allocate(rules)
			self.assertIn(expected.get(case, case), str(e.exception))
		with self.assertRaisesRegex(frappe.ValidationError, "on or before"):
			self.allocate(from_date="2026-12-31", to_date="2026-07-01")
		with self.assertRaises(frappe.ValidationError):
			self.allocate(from_date=None)
		frappe.db.set_value("Cost Center", ph, "disabled", 1)
		with self.assertRaisesRegex(frappe.ValidationError, "is disabled"):
			self.allocate()
		frappe.db.set_value("Cost Center", ph, "disabled", 0)
		self.assertTrue(self.allocate().enable_temporary_allocation)

	def test_group_budget_keeps_its_behaviour(self):
		self.allocate()
		original, r = self.pl(allocated=False), self.pl()
		self.assertEqual(original.lines["REV_LOCAL"].plan, r.lines["REV_LOCAL"].plan)

		def disclosures(result):
			return [(row.line_code, row.plan) for row in result.rows if row.row_kind == "disclosure"]

		self.assertTrue(disclosures(r))
		self.assertEqual(disclosures(original), disclosures(r))  # the Faculties budget stays on its group

	# scope, permissions, other companies
	def test_partial_selection_gets_its_share_only(self):
		self.allocate()
		r = self.pl([fs.entry(UNI, ["Pharmacy"])])
		self.assertAlmostEqual(r.lines["OPEX_SELL"].actual, 49440)
		self.assertAlmostEqual(r.lines["OPEX_SELL"].plan, self.pl().at("Pharmacy", measure="plan"))
		self.assertAlmostEqual(r.lines["OPEX_ADMIN"].actual, 5000)
		r = self.pl([fs.entry(UNI, ["IT"])])
		self.assertAlmostEqual(flt(r.lines["OPEX_SELL"].actual), 0)
		r = self.pl(group_by="Business Unit")
		self.assertAlmostEqual(r.at("Faculties"), 100000)

	def restricted(self, *cost_centers):
		if not frappe.db.exists("User", USER):
			frappe.get_doc(doctype="User", email=USER, first_name="FS Alloc", send_welcome_email=0).insert()
		user = frappe.get_doc("User", USER)
		user.add_roles("Accounts User", "Accounts Manager")
		for cc in cost_centers:
			frappe.get_doc(
				doctype="User Permission",
				user=USER,
				allow="Cost Center",
				for_value=uni(cc),
				apply_to_all_doctypes=1,
			).insert()
		frappe.set_user(USER)

	def test_restricted_user(self):
		self.allocate()
		self.restricted("Pharmacy")
		with self.assertRaisesRegex(frappe.PermissionError, "needs access to the shared cost centers"):
			self.pl()
		self.assertAlmostEqual(self.pl(allocated=False).lines["OPEX_SELL"].actual, 0)  # original still works
		frappe.set_user("Administrator")
		self.restricted("IT", "Library")  # with Pharmacy from above
		r = self.pl([fs.entry(UNI, ["Pharmacy"])])
		self.assertAlmostEqual(r.lines["OPEX_SELL"].actual, 49440)
		self.assertNotIn(uni("Engineering"), r.labels)

	def test_other_companies_are_isolated(self):
		self.allocate()
		entries = [{"company": UNI}, {"company": fs.TEX}]
		r = self.pl(entries, group_by="Company")
		self.assertAlmostEqual(r.lines["REV_LOCAL"].actual, 50700)
		self.assertIn("not configured for FS Tex", "".join(r.notes))
		self.assert_same_totals(self.pl(entries, allocated=False, group_by="Company"), r)

	# standard ERPNext Cost Center Allocation
	def standard(self, valid_from):
		doc = frappe.get_doc(
			doctype="Cost Center Allocation",
			company=UNI,
			main_cost_center=uni("IT"),
			valid_from=valid_from,
			allocation_percentages=[{"cost_center": uni(t), "percentage": p} for t, p in FACULTIES.items()],
		)
		doc.insert()
		doc.submit()
		return doc

	def test_standard_allocation_after_the_cutover(self):
		self.allocate()
		self.standard("2027-03-01")
		fs.post(UNI, "2027-03-10", [("Marketing Expenses", "IT", -10000)])  # ERPNext splits it when posting
		r = self.pl(month=12)
		self.assertAlmostEqual(r.at("Pharmacy"), 49440 + 4944)  # temporary share + posted share, once each
		self.assertAlmostEqual(r.at("IT"), 20000)
		self.assert_same_totals(self.pl(allocated=False, month=12), r)

	def test_standard_allocation_overlap_is_refused(self):
		self.allocate(to_date="2027-06-30")
		self.standard("2027-03-01")  # submitted after the temporary allocation was saved
		with self.assertRaisesRegex(frappe.ValidationError, "overlaps the temporary allocation"):
			self.pl()
		self.pl(allocated=False)  # the original view still works
		with self.assertRaisesRegex(frappe.ValidationError, "overlaps the temporary allocation"):
			self.allocate(to_date="2027-06-30")

	# report paths and source documents
	def test_report_api_prepared_report_and_export(self):
		self.allocate()
		f = dict(
			company=UNI, fiscal_year=fx.FY, month=6, view="YTD", show_plan=1, show_detail=1,
			group_by="Cost Center", allocation_view=ta.ALLOCATED,
		)  # fmt: skip
		api = run("Advanced Profit and Loss", filters=frappe.as_json(f), ignore_prepared_report=True)
		prepared = generate_report_result(
			frappe.get_doc("Report", "Advanced Profit and Loss"), filters=dict(f)
		)
		for result in (api, prepared):
			shares = [r for r in result["result"] if isinstance(r, dict) and r.get("allocated_from")]
			self.assertTrue(shares)
			self.assertIn("allocated_from", [c["fieldname"] for c in result["columns"]])
		params = frappe._dict(
			report_name="Advanced Profit and Loss",
			file_format_type="CSV",
			filters=dict(f),
			visible_idx=[],
			include_indentation=0,
		)
		csv = _export_query(params, {"delimiter": ",", "quoting": 2}, populate_response=False)[2].decode()
		self.assertIn("49440", csv.replace(",", "").replace(".00", ""))
		self.assertIn("Allocated From", csv)

	def test_no_entry_or_budget_is_changed(self):
		def snapshot():
			return [
				frappe.db.sql(
					f"select count(*), max(modified), sum(crc32(concat_ws('|', name, {cols}))) from `tab{dt}`"
				)[0]
				for dt, cols in (
					("GL Entry", "cost_center, debit, credit, is_cancelled"),
					("Journal Entry", "docstatus, total_debit"),
					("Budget", "docstatus, cost_center"),
					("Budget Account", "budget_amount, account"),
				)
			]

		self.allocate()
		before = snapshot()
		self.pl()
		self.pl(month=12, group_by="Period")
		self.assertEqual(snapshot(), before)
