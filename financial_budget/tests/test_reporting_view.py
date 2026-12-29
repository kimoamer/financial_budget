"""Default Reporting View: configured cost center columns and default scope of the Advanced P&L.

Company FS Uni (FSU), fiscal year 2026-07-01..2027-06-30 (fixture of test_temporary_allocation),
with more cost centers: Research (group) {Lab A, Lab B}, Farm Research and Admin, top level.
Columns: PHARMACY Pharmacy, ENGINEERING Engineering, BUSINESS Business, PHYSIOTHERAPY Physical
Therapy, AGRICULTURE Organic Agriculture, RESEARCH Research (+ descendants) and Farm Research.
IT, Library and Admin are not configured.
GL (rolled back):
  2026-08-10 Marketing 100,000 @ IT; Salary 10,000 @ Library; Sales 50,000 @ Pharmacy
             Sales 30,000 @ Engineering; Salary 8,000 @ Lab A; Salary 2,000 @ Research (the group,
             historical: set on the GL row, as ERPNext refuses new entries on a group);
             Salary 3,000 @ Farm Research; Marketing 1,000 @ Admin
  2025-08-10 Marketing 40,000 @ IT; Sales 20,000 @ Pharmacy (last year)
Budgets 2026-2027: Marketing 200,000 @ IT; Sales 12,000 @ Faculties; Salary 9,000 @ Lab A.
Hand figures, Jul-Dec 2026, original cost centers:
  Pharmacy 50,000; Engineering 30,000; Business, Physiotherapy, Agriculture 0;
  Research -13,000 (Lab A 8,000 + Research 2,000 + Farm Research 3,000);
  Default View net 67,000; Full Company net 67,000 - 100,000 - 10,000 - 1,000 = -44,000.
"""

from io import BytesIO

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import income_statement
from financial_budget.financial_budget.advanced_statements import reporting_view as rv
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta
from financial_budget.financial_budget.advanced_statements.mapping import config_hash
from financial_budget.tests import fixtures as fx
from financial_budget.tests import test_flexible_scope as fs
from financial_budget.tests import test_temporary_allocation as tta
from financial_budget.tests.export_compat import _export_query
from financial_budget.tests.test_advanced_statements import mapping

UNI, uni = tta.UNI, tta.uni
MAPPING = "Financial Statement Mapping"
COLUMNS = [  # (code, label, cost center, include descendants)
	("PHARMACY", "Pharmacy", "Pharmacy", 1),
	("ENGINEERING", "Engineering", "Engineering", 1),
	("BUSINESS", "Business", "Business", 1),
	("PHYSIOTHERAPY", "Physiotherapy", "Physical Therapy", 1),
	("AGRICULTURE", "Agriculture", "Organic Agriculture", 1),
	("RESEARCH", "Research", "Research", 1),
	("RESEARCH", "Research", "Farm Research", 1),
]
LABELS = ["Pharmacy", "Engineering", "Business", "Physiotherapy", "Agriculture", "Research"]
LINES = ("REV_LOCAL", "OPEX_SELL", "OPEX_ADMIN", "NET_PROFIT")
MEASURES = ("actual", "plan", "last_year")


class TestReportingView(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.set_settings(enabled=1, enable_profit_and_loss=1)
		for company in (UNI, fs.TEX):
			fs.setup_company(company)
			fx._fiscal_years(company)
		root = frappe.db.get_value("Cost Center", uni("Faculties"), "parent_cost_center")
		for name, parent, is_group in (
			("Research", None, 1),
			("Lab A", "Research", 0),
			("Lab B", "Research", 0),
			("Farm Research", None, 0),
			("Admin", None, 0),
		):
			if not frappe.db.exists("Cost Center", uni(name)):
				frappe.get_doc(
					doctype="Cost Center",
					cost_center_name=name,
					parent_cost_center=uni(parent) if parent else root,
					company=UNI,
					is_group=is_group,
				).insert()
		fs.post(
			UNI,
			"2026-08-10",
			[
				("Marketing Expenses", "IT", -100000),
				("Salary", "Library", -10000),
				("Sales", "Pharmacy", 50000),
				("Sales", "Engineering", 30000),
				("Salary", "Lab A", -8000),
				("Salary", "Lab B", -2000),  # moved to the Research group below
				("Salary", "Farm Research", -3000),
				("Marketing Expenses", "Admin", -1000),
			],
		)
		# ERPNext refuses new entries on a group; history can still hold them (a cost center that
		# became a group later): simulated on this test entry only
		frappe.db.set_value(
			"GL Entry", {"company": UNI, "cost_center": uni("Lab B")}, "cost_center", uni("Research")
		)
		fs.post(UNI, "2025-08-10", [("Marketing Expenses", "IT", -40000), ("Sales", "Pharmacy", 20000)])
		fx.budget([(uni("Marketing Expenses"), 200000)], cost_center=uni("IT"), company=UNI)
		fx.budget([(uni("Sales"), 12000)], cost_center=uni("Faculties"), company=UNI)
		fx.budget([(uni("Salary"), 9000)], cost_center=uni("Lab A"), company=UNI)
		cls.mapping = mapping("Deterministic", "Normalized", fs.rules(UNI), company=UNI).name
		if not frappe.db.exists(MAPPING, {"company": fs.TEX}):
			mapping("Deterministic", "Normalized", fs.rules(fs.TEX), company=fs.TEX)

	def setUp(self):
		frappe.db.savepoint("fs_view")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.lang = "en"
		frappe.db.rollback(save_point="fs_view")

	# helpers
	def configure(self, columns=COLUMNS, enable=1, unassigned=0, allocation=ta.ORIGINAL, **row):
		doc = frappe.get_doc(MAPPING, self.mapping)
		doc.update(
			dict(
				enable_default_reporting_view=enable,
				include_unassigned=unassigned,
				default_allocation_view=allocation,
			)
		)
		doc.set("reporting_columns", [])
		for c in columns:
			code, label, cc, desc = c[:4]
			doc.append(
				"reporting_columns",
				dict(
					column_code=code,
					column_label=label,
					cost_center=uni(cc) if cc else None,
					include_descendants=desc,
					include_by_default=c[4] if len(c) > 4 else 1,
					**row,
				),
			)
		doc.save()
		return doc

	def allocate(self, rules):
		doc = frappe.get_doc(MAPPING, self.mapping)
		doc.update(
			dict(
				enable_temporary_allocation=1,
				allocation_from_date="2026-07-01",
				allocation_to_date="2026-12-31",
				allocate_actual=1,
				allocate_budget=1,
			)
		)
		doc.set("allocation_rules", [])
		for src, tgt, pct in rules:
			doc.append(
				"allocation_rules",
				{
					"source_cost_center": uni(src),
					"target_cost_center": uni(tgt),
					"allocation_percentage": pct,
				},
			)
		doc.save()

	def pl(self, view=rv.DEFAULT, entries=None, group_by=rv.CONFIGURED, **kw):
		f = dict(
			company=UNI,
			fiscal_year=fx.FY,
			month=6,
			view="YTD",
			show_plan=1,
			show_last_year=1,
			show_ratios=1,
			show_detail=1,
			check_native=1,
			group_by=group_by,
			reporting_view=view,
		)
		if entries is not None:
			f["scope"] = frappe.as_json(entries)
		f.update(kw)
		rows, summary, notes, _ctx, groups = income_statement.build(f)
		labels = [label for _k, label in groups]
		lines = {r.line_code: r for r in rows if r.row_kind not in ("detail", "disclosure")}

		def at(label, code="NET_PROFIT", measure="actual"):
			return flt(lines[code].get(f"g{labels.index(label)}_{measure}"))

		return frappe._dict(
			rows=rows, lines=lines, summary=summary, notes=" ".join(notes), labels=labels, at=at,
			details=[r for r in rows if r.row_kind == "detail"],
			disclosure=[r for r in rows if r.row_kind == "disclosure" and not r.line_code],
		)  # fmt: skip

	def assert_columns_add_up(self, r):
		for code in LINES:
			for m in MEASURES:
				total = r.lines[code].get(m)
				if total is None:
					continue
				parts = sum(flt(r.lines[code].get(f"g{i}_{m}")) for i in range(len(r.labels)))
				self.assertAlmostEqual(parts, flt(total), 2, f"{code} {m}")

	def assert_same_totals(self, a, b):
		for code in LINES:
			for m in MEASURES:
				self.assertAlmostEqual(flt(a.lines[code].get(m)), flt(b.lines[code].get(m)), 2, f"{code} {m}")

	# configuration
	def test_disabled_keeps_hash_and_behaviour(self):
		doc = frappe.get_doc(MAPPING, self.mapping)
		before = doc.config_hash
		legacy = self.pl(view=None, group_by="Cost Center", entries=[{"company": UNI}])
		self.assertFalse(legacy.disclosure)  # nothing new without a Reporting View
		self.assertEqual(self.configure(enable=0).config_hash, before)  # rows kept while off
		enabled = self.configure()
		self.assertNotEqual(enabled.config_hash, before)
		self.assertEqual(enabled.config_hash, config_hash(enabled))
		self.assert_same_totals(
			legacy, self.pl(view=None, group_by="Cost Center", entries=[{"company": UNI}])
		)

	def test_hash_covers_every_setting(self):
		base = self.configure().config_hash
		changes = [
			dict(columns=[*COLUMNS[:-1], ("RESEARCH", "Research", "Farm Research", 0)]),
			dict(columns=[COLUMNS[1], COLUMNS[0], *COLUMNS[2:]]),
			dict(columns=[("PHARMA", "Pharmacy", "Pharmacy", 1), *COLUMNS[1:]]),
			dict(columns=[("PHARMACY", "Pharmacy Faculty", "Pharmacy", 1), *COLUMNS[1:]]),
			dict(columns=[*COLUMNS[:2], ("BUSINESS", "Business", "Business", 1, 0), *COLUMNS[3:]]),
			dict(allocation=ta.ALLOCATED),
			dict(unassigned=1),
		]
		seen = {base}
		for change in changes:
			h = self.configure(**change).config_hash
			self.assertNotIn(h, seen, change)
			seen.add(h)

	def test_default_view_columns_order_and_zero_columns(self):
		self.configure()
		r = self.pl()
		self.assertEqual(r.labels, LABELS)  # configured order, Business etc. shown without amounts
		self.assertEqual(r.at("Pharmacy"), 50000)
		self.assertEqual(r.at("Engineering"), 30000)
		self.assertEqual(r.at("Business"), 0)
		self.assertEqual(r.at("Research"), -13000)  # Lab A + the group's own entry + Farm Research
		self.assertEqual(flt(r.lines["NET_PROFIT"].actual), 67000)
		self.assertEqual(r.summary.total_scope, "Selected Scope")
		self.assertIn("Reporting View: Default View", r.disclosure[0].line)
		self.assertIn("Total: Selected Scope", r.disclosure[0].line)
		self.assert_columns_add_up(r)

	def test_rename_reorder_and_arabic_label(self):
		cols = [("PHARMACY", "Pharmacy Faculty", "Pharmacy", 1), *COLUMNS[1:]]
		self.configure(columns=[cols[1], cols[0], *cols[2:]])
		r = self.pl()
		self.assertEqual(r.labels[:2], ["Engineering", "Pharmacy Faculty"])
		self.assertEqual(frappe.db.get_value("Cost Center", uni("Pharmacy"), "cost_center_name"), "Pharmacy")
		doc = frappe.get_doc(MAPPING, self.mapping)
		for row in doc.reporting_columns:
			if row.column_code == "PHARMACY":
				row.arabic_label = "الصيدلة"
		doc.save()
		frappe.local.lang = "ar"
		self.assertIn("الصيدلة", self.pl().labels)

	def test_disjoint_branches_and_group_without_descendants(self):
		self.configure(columns=[*COLUMNS[:5], ("RESEARCH", "Research", "Research", 0)])
		r = self.pl()
		self.assertEqual(r.at("Research"), -2000)  # only what is posted on the group itself
		self.assertEqual(flt(r.lines["NET_PROFIT"].actual), 78000)  # Lab A and Farm are not in the view
		# the same cost center twice in one column is counted once
		self.configure(columns=[*COLUMNS, ("RESEARCH", "Research", "Lab A", 1)])
		self.assertEqual(self.pl().at("Research"), -13000)

	def test_invalid_configurations_are_refused(self):
		cases = [
			([("PHARMACY", "Pharmacy", "Faculties", 1), ("ENGINEERING", "Engineering", "Engineering", 1)], "overlaps"),
			([("A", "A", "Lab A", 1), ("B", "B", "Lab A", 1)], "overlaps"),
			([("RESEARCH", "Research", "Research", 1), ("RESEARCH", "Studies", "Farm Research", 1)], "must agree"),
			([("pharmacy", "Pharmacy", "Pharmacy", 1)], "capitals"),
			([("PHARMACY", "Pharmacy", "Pharmacy", 1, 0)], "would be empty"),
			([], "at least one"),
		]  # fmt: skip
		for columns, message in cases:
			with self.assertRaisesRegex(frappe.ValidationError, message, msg=message):
				self.configure(columns=columns)
		frappe.db.set_value("Cost Center", uni("Business"), "disabled", 1)
		with self.assertRaisesRegex(frappe.ValidationError, "is disabled"):
			self.configure()
		frappe.db.set_value("Cost Center", uni("Business"), "disabled", 0)
		other = frappe.db.get_value("Cost Center", {"company": fs.TEX, "is_group": 0})
		doc = frappe.get_doc(MAPPING, self.mapping)
		doc.enable_default_reporting_view = 1
		doc.append("reporting_columns", dict(column_code="TEX", column_label="Tex", cost_center=other))
		with self.assertRaisesRegex(frappe.ValidationError, "belongs to"):
			doc.save()
		doc = frappe.get_doc(MAPPING, self.mapping)
		doc.enable_default_reporting_view = 1
		doc.append("reporting_columns", dict(column_code="X", column_label="X", cost_center="No Such CC"))
		with self.assertRaises(frappe.ValidationError):  # Frappe's link check, or ours
			doc.save()

	def test_hierarchy_change_invalidates_configuration_and_prepared_results(self):
		self.configure()
		name = self.prepared({"company": UNI, "fiscal_year": fx.FY})
		other = self.prepared({"company": fs.TEX, "fiscal_year": fx.FY})
		cc = frappe.get_doc("Cost Center", uni("Engineering"))
		cc.parent_cost_center = uni("Research")  # now inside the RESEARCH column as well
		cc.save()
		self.assertEqual(frappe.db.get_value("Prepared Report", name, "status"), "Error")
		self.assertEqual(frappe.db.get_value("Prepared Report", other, "status"), "Completed")
		with self.assertRaisesRegex(frappe.ValidationError, "overlaps"):
			self.pl()

	# reporting
	def test_default_allocation_view_and_research_counted_once(self):
		self.allocate([("Lab A", "Pharmacy", 50), ("Lab A", "Engineering", 50)])
		self.configure(allocation=ta.ALLOCATED)
		r = self.pl(allocation_view=None)  # no explicit choice: the configured default
		self.assertEqual(r.summary.allocation_view, ta.ALLOCATED)
		self.assertEqual(r.at("Research"), -5000)  # Lab A's 8,000 moved to the faculties
		self.assertEqual(r.at("Pharmacy"), 46000)
		self.assertEqual(r.at("Engineering"), 26000)
		self.assert_columns_add_up(r)
		original = self.pl(allocation_view=ta.ORIGINAL)  # the user can always switch back
		self.assertEqual(original.at("Research"), -13000)
		self.assert_same_totals(original, r)  # same scope, same net: only moved between columns
		full = [self.pl(rv.FULL, allocation_view=v) for v in (ta.ORIGINAL, ta.ALLOCATED)]
		self.assert_same_totals(*full)

	def test_configured_columns_by_dates_and_periodicity(self):
		"""Configured Columns x Periodicity: the configured columns in their order, each with its periods,
		nothing added; a Reference Only column (RESEARCH, as agreed for the university) is never in
		the Total, in any period."""
		doc = self.configure()
		for row in doc.reporting_columns:
			if row.column_code == "RESEARCH":
				row.include_by_default, row.reference_only = 0, 1
		doc.save()
		dates = dict(fiscal_year=None, month=None, from_date="2026-07-01", to_date="2026-12-31")
		research = "Research (reference, not in Total)"
		total = self.pl(**dates)
		self.assertEqual(total.labels, [*LABELS[:-1], research])
		self.assertEqual(total.at(research), -13000)
		self.assertEqual(total.lines["NET_PROFIT"].actual, 80000)  # Pharmacy + Engineering, not Research
		months = ["Jul 2026", "Aug 2026", "Sep 2026", "Oct 2026", "Nov 2026", "Dec 2026"]
		quarters = ["Jul 2026 - Sep 2026", "Oct 2026 - Dec 2026"]
		for periodicity, periods, august in (("Monthly", months, 1), ("Quarterly", quarters, 0)):
			r = self.pl(**dates, periodicity=periodicity)
			self.assertEqual(r.labels, [f"{c} · {p}" for c in total.labels for p in periods], periodicity)
			self.assertEqual(list(r.lines), list(total.lines))  # the same lines: hidden ones stay hidden
			self.assertEqual(r.at(f"{research} · {periods[august]}"), -13000)
			regular = [j for j, x in enumerate(r.labels) if "(reference" not in x]
			for code in LINES:
				for m in MEASURES:
					got = flt(r.lines[code].get(m))
					self.assertAlmostEqual(got, flt(total.lines[code].get(m)), 2, (periodicity, code, m))
					added = sum(flt(r.lines[code].get(f"g{j}_{m}")) for j in regular)
					self.assertAlmostEqual(added, got, 2, (periodicity, code, m))  # Research left out
					for i, label in enumerate(total.labels):  # a column's periods = the column
						parts = [j for j, x in enumerate(r.labels) if x.startswith(f"{label} · ")]
						self.assertAlmostEqual(
							sum(flt(r.lines[code].get(f"g{j}_{m}")) for j in parts),
							flt(total.lines[code].get(f"g{i}_{m}")),
							2,
							(periodicity, label, code, m),
						)

	def test_custom_scope_extra_excluded_and_partial(self):
		self.configure()
		before = frappe.get_doc(MAPPING, self.mapping).config_hash
		default = [fs.entry(UNI, ["Pharmacy", "Engineering", "Business", "Physical Therapy",
			"Organic Agriculture", "Research", "Farm Research"])]  # fmt: skip
		self.assert_same_totals(self.pl(), self.pl(rv.CUSTOM, default))  # from the default, same result
		extra = self.pl(
			rv.CUSTOM, [dict(default[0], cost_centers=[*default[0]["cost_centers"], uni("Admin")])]
		)
		self.assertEqual(extra.labels, [*LABELS, uni("Admin")])  # appended as a cost center column
		self.assertEqual(extra.at(uni("Admin")), -1000)
		self.assert_columns_add_up(extra)
		within = self.pl(rv.CUSTOM, [fs.entry(UNI, ["Pharmacy", "Lab B", "Lab A"])])
		self.assertEqual(within.labels, ["Pharmacy", "Research (partial)"])  # no column of its own
		self.assertIn("Research is partial: 2 of its 4", within.notes)
		excluded = self.pl(rv.CUSTOM, [fs.entry(UNI, ["Pharmacy", "Research", "Farm Research"])])
		self.assertNotIn("Engineering", excluded.labels)
		self.assertEqual(frappe.get_doc(MAPPING, self.mapping).config_hash, before)  # never saved

	def test_full_scope_and_full_company_total(self):
		self.configure()
		full = self.pl(rv.FULL)
		self.assertEqual(full.labels[:6], LABELS)
		# none dropped; the Faculties group budget is plan held on the group, shown on its own
		self.assertEqual(
			set(full.labels[6:]), {uni("IT"), uni("Library"), uni("Admin"), f"{uni('Faculties')} (direct)"}
		)
		self.assertEqual(full.summary.total_scope, "Full Company")
		self.assertEqual(flt(full.lines["NET_PROFIT"].actual), -44000)
		self.assert_columns_add_up(full)
		legacy = self.pl(view=None, group_by="Combined", entries=[{"company": UNI}])
		self.assert_same_totals(legacy, full)
		self.assertEqual(self.pl().summary.total_scope, "Selected Scope")

	def test_identical_scope_identical_amounts_and_ratios(self):
		self.configure()
		default = self.pl()
		members = [uni(c[2]) for c in COLUMNS]
		legacy = self.pl(view=None, group_by="Combined", entries=[{"company": UNI, "cost_centers": members}])
		self.assert_same_totals(legacy, default)
		den = st.legacy().by_code["NET_PROFIT"].denominator_line
		self.assertTrue(den)
		checked = 0
		for i, label in enumerate(default.labels):  # each column's ratio from its own totals
			base = flt(default.lines[den].get(f"g{i}_actual"))
			pct = default.lines["NET_PROFIT"].get(f"g{i}_actual_pct")
			if abs(base) > 0.005:
				num = flt(default.lines["NET_PROFIT"].get(f"g{i}_actual"))
				self.assertAlmostEqual(pct, num / base * 100, 4, label)
				checked += 1
			else:
				self.assertIsNone(pct, label)
		self.assertGreaterEqual(checked, 2)

	def test_existing_grouping_modes_are_respected(self):
		self.configure()
		default = self.pl()
		by_cc = self.pl(group_by="Cost Center")
		self.assertIn(uni("Lab A"), by_cc.labels)
		self.assert_same_totals(default, by_cc)
		self.assert_same_totals(default, self.pl(group_by="Period"))
		self.assert_same_totals(default, self.pl(group_by="Combined"))
		entries = [{"company": UNI}, {"company": fs.TEX}]
		with self.assertRaisesRegex(frappe.ValidationError, "one company at a time"):
			self.pl(rv.CUSTOM, entries)
		fs.post(fs.TEX, "2026-08-10", [("Sales", "Tex Sales", 700)])
		self.assertEqual(self.pl(rv.CUSTOM, entries, group_by="Company").labels, [UNI, fs.TEX])

	def test_company_without_a_default_view(self):
		with self.assertRaisesRegex(frappe.ValidationError, "has no Default Reporting View"):
			self.pl()
		self.assertEqual(rv.get_default_view(UNI), {"enabled": 0})
		self.configure()
		v = rv.get_default_view(UNI)
		self.assertEqual([c["label"] for c in v["columns"]], LABELS)
		with self.assertRaisesRegex(frappe.ValidationError, "has no Default Reporting View"):
			self.pl(company=fs.TEX)

	def test_parent_postings_and_drill_down(self):
		self.configure()
		r = self.pl()
		research = [d for d in r.details if d.get(f"g{r.labels.index('Research')}_actual")]
		self.assertEqual(
			{d.cost_center for d in research}, {uni("Lab A"), uni("Research"), uni("Farm Research")}
		)
		for d in r.details:  # real cost center IDs, never a column label
			self.assertTrue(frappe.db.exists("Cost Center", d.cost_center), d.cost_center)
		direct = [d for d in r.details if d.cost_center == uni("Research")]
		self.assertEqual(sum(flt(d.actual) for d in direct), 2000)  # a cost, shown once, never spread

	# security
	def restricted(self, *cost_centers):
		tta.TestTemporaryAllocation.restricted(self, *cost_centers)

	def test_restricted_user_sees_permitted_columns_only(self):
		self.configure()
		self.restricted("Pharmacy", "Lab A")
		r = self.pl()
		self.assertEqual(r.labels, ["Pharmacy", "Research (partial)"])
		self.assertIn("may not read are left out", r.notes)
		self.assertEqual(flt(r.lines["NET_PROFIT"].actual), 42000)
		self.assertEqual({d.cost_center for d in r.details}, {uni("Pharmacy"), uni("Lab A")})
		full = self.pl(rv.FULL)
		self.assertEqual(full.summary.total_scope, "Selected Scope")  # never the full company
		self.assert_same_totals(r, full)
		with self.assertRaises(frappe.PermissionError):
			self.pl(rv.CUSTOM, [fs.entry(UNI, ["Engineering"])])
		v = rv.get_default_view(UNI)
		self.assertEqual(set(v["scope"][0]["cost_centers"]), {uni("Pharmacy"), uni("Lab A")})
		self.assertEqual(v["scope"][0]["unassigned"], 0)

	def test_hidden_descendants_stay_hidden(self):
		self.configure()
		self.restricted()
		frappe.set_user("Administrator")
		frappe.get_doc(
			doctype="User Permission", user=tta.USER, allow="Cost Center", for_value=uni("Research"),
			apply_to_all_doctypes=1, hide_descendants=1,
		).insert()  # fmt: skip
		frappe.set_user(tta.USER)
		r = self.pl()
		self.assertEqual(r.labels, ["Research (partial)"])
		self.assertEqual({d.cost_center for d in r.details}, {uni("Research")})  # not Lab A / Lab B
		self.assertEqual(r.at("Research (partial)"), -2000)

	def test_restricted_user_without_any_default_member(self):
		self.configure()
		self.restricted("Admin")
		with self.assertRaisesRegex(frappe.PermissionError, "no cost center you may read"):
			self.pl()
		self.assertEqual(self.pl(rv.FULL).labels, [uni("Admin")])

	def test_allocated_source_permission(self):
		self.allocate([("Lab A", "Pharmacy", 50), ("Lab A", "Engineering", 50)])
		self.configure(allocation=ta.ALLOCATED)
		self.restricted("Pharmacy")
		with self.assertRaises(frappe.PermissionError):  # the share needs the whole source
			self.pl(allocation_view=None)

	# caching and export
	def prepared(self, filters, status="Completed"):
		name = frappe.generate_hash(length=10)
		frappe.get_doc(
			doctype="Prepared Report",
			name=name,
			report_name="Advanced Profit and Loss",
			status=status,
			filters=frappe.as_json(filters),
		).db_insert()
		return name

	def test_prepared_reports_and_running_report(self):
		mine = self.prepared({"company": UNI, "fiscal_year": fx.FY})
		other = self.prepared({"company": fs.TEX, "fiscal_year": fx.FY})
		self.configure()
		status = lambda n: frappe.db.get_value("Prepared Report", n, "status")  # noqa: E731
		self.assertEqual((status(mine), status(other)), ("Error", "Completed"))
		running = self.prepared(
			{"company": UNI, "fiscal_year": fx.FY, "reporting_view": rv.DEFAULT}, "Started"
		)
		self.pl()  # the job reads the configuration ...
		self.configure(columns=[COLUMNS[1], COLUMNS[0], *COLUMNS[2:]])  # ... which changes meanwhile
		doc = frappe.get_doc("Prepared Report", running)
		doc.status = "Completed"
		doc.save(ignore_permissions=True)
		self.assertEqual(status(running), "Error")

	def test_mapping_creation_and_deletion_expire_results(self):
		other = self.prepared({"company": UNI, "fiscal_year": fx.FY})
		tex = self.prepared({"company": fs.TEX, "fiscal_year": fx.FY})
		frappe.delete_doc(MAPPING, frappe.db.get_value(MAPPING, {"company": fs.TEX}))
		self.assertEqual(frappe.db.get_value("Prepared Report", tex, "status"), "Error")
		self.assertEqual(frappe.db.get_value("Prepared Report", other, "status"), "Completed")
		again = self.prepared({"company": fs.TEX, "fiscal_year": fx.FY})
		mapping("Deterministic", "Normalized", fs.rules(fs.TEX), company=fs.TEX)
		self.assertEqual(frappe.db.get_value("Prepared Report", again, "status"), "Error")

	def test_xlsx_export_keeps_labels_order_and_disclosure(self):
		from openpyxl import load_workbook

		self.configure()
		params = frappe._dict(
			report_name="Advanced Profit and Loss",
			file_format_type="Excel",
			filters=dict(company=UNI, fiscal_year=fx.FY, month=6, view="YTD", show_plan=1,
				group_by=rv.CONFIGURED, reporting_view=rv.DEFAULT, allocation_view=ta.ORIGINAL),
			visible_idx=[],
			include_indentation=0,
		)  # fmt: skip
		_name, ext, content = _export_query(params, {}, populate_response=False)
		self.assertEqual(ext, "xlsx")
		sheet = load_workbook(BytesIO(content)).active
		header = [c.value for c in sheet[1]]
		actual = [h for h in header if h and h.endswith(": Actual")]
		self.assertEqual(
			actual, [f"{label}: Actual" for label in LABELS] + ["Total (Selected Scope): Actual"]
		)
		rows = [dict(zip(header, (c.value for c in row), strict=False)) for row in sheet.iter_rows(min_row=2)]
		self.assertTrue(rows[0]["Line"].startswith("Reporting View: Default View"))
		self.assertNotIn("Line Code", header)  # technical fields are row data, not exported columns
		data = rv_execute(params.filters)[1]  # the sheet has the report rows in their order
		net = rows[next(i for i, r in enumerate(data) if r.get("line_code") == "NET_PROFIT")]
		self.assertEqual(flt(net["Research: Actual"]), -13000)
		self.assertEqual(flt(net["Total (Selected Scope): Actual"]), 67000)

	def test_amounts_in_thousands(self):
		from financial_budget.financial_budget.report.advanced_profit_and_loss.advanced_profit_and_loss import (
			execute,
		)

		self.configure()
		f = dict(company=UNI, fiscal_year=fx.FY, month=6, view="YTD", show_plan=1, show_last_year=1,
			show_ratios=1, group_by=rv.CONFIGURED, reporting_view=rv.DEFAULT)  # fmt: skip
		cols, rows, _m, *_ = execute(dict(f))
		k_cols, k_rows, k_msg, *_ = execute(dict(f, in_thousands=1))
		self.assertEqual([c["label"] for c in k_cols[1:]], [c["label"] for c in cols[1:]])
		cur = k_rows[1]["currency"]
		self.assertEqual(k_cols[0]["label"], f"Line ({cur} '000)")
		self.assertTrue(k_rows[0]["line"].endswith(f"| Amounts in {cur} '000"))
		self.assertIn("Amounts are in thousands", k_msg)
		self.assertEqual(execute(dict(f, in_thousands=1))[1], k_rows)  # each run scales once
		checked = 0
		for a, b in zip(rows, k_rows, strict=True):
			for c in cols:
				if c["fieldtype"] not in ("Currency", "Percent") or a.get(c["fieldname"]) is None:
					continue
				scale = 1000 if c["fieldtype"] == "Currency" else 1  # ratios are not scaled
				self.assertAlmostEqual(flt(b[c["fieldname"]]), flt(a[c["fieldname"]]) / scale, 9)
				checked += 1
		self.assertGreater(checked, 100)
		net = next(r for r in k_rows if r.get("line_code") == "NET_PROFIT")
		self.assertAlmostEqual(net["actual"], 67)
		self.assertAlmostEqual(net["g5_actual"], -13)  # Research

	# PR #6 follow-up: no filter silently ignored, running reports, exact scope, saved filters
	def test_cost_center_filter_is_never_silently_ignored(self):
		self.configure()
		pharmacy = [uni("Pharmacy")]
		for view in (rv.DEFAULT, rv.FULL):
			with self.assertRaisesRegex(frappe.ValidationError, "Cost Center filter cannot be combined"):
				self.pl(view, cost_center=pharmacy)
		with self.assertRaisesRegex(frappe.ValidationError, "Cost Center filter cannot be combined"):
			self.pl(rv.CUSTOM, [fs.entry(UNI, ["Engineering"])], cost_center=pharmacy)
		with self.assertRaisesRegex(frappe.ValidationError, "Cost Center filter cannot be combined"):
			self.pl(None, [fs.entry(UNI, ["Engineering"])], group_by="Cost Center", cost_center=pharmacy)
		# Custom Scope on the Cost Center filter alone: what the report switches to when it is picked
		r = self.pl(rv.CUSTOM, cost_center=frappe.as_json(pharmacy))
		self.assertEqual(r.labels, ["Pharmacy"])
		self.assertEqual(flt(r.lines["NET_PROFIT"].actual), 50000)
		self.assertIn("Reporting View: Custom Scope", r.disclosure[0].line)

	def test_default_view_scope_is_exact_and_round_trips(self):
		# Research without its descendants: only what is posted on the group itself
		self.configure(columns=[*COLUMNS[:5], ("RESEARCH", "Research", "Research", 0), COLUMNS[6]])
		v = rv.get_default_view(UNI)
		entry = v["scope"][0]
		self.assertEqual(entry["exact"], [uni("Research")])
		self.assertNotIn(uni("Research"), entry["cost_centers"])
		self.assertIn(uni("Farm Research"), entry["cost_centers"])
		default = self.pl()
		self.assertEqual(default.at("Research"), -5000)  # 2,000 on the group + Farm Research 3,000
		self.assertIn("Research (own entries only)", default.disclosure[0].line)
		custom = self.pl(rv.CUSTOM, v["scope"])  # the dialog opened on the default and applied unchanged
		self.assertEqual(custom.labels, default.labels)
		self.assert_same_totals(default, custom)
		self.assertEqual(custom.at("Research"), -5000)
		# the subtree form of the same names would have widened it: what the old dialog sent
		wide = self.pl(
			rv.CUSTOM, [dict(entry, cost_centers=[*entry["cost_centers"], uni("Research")], exact=[])]
		)
		self.assertIn(uni("Lab A"), wide.labels)  # extra cost centers the Default View does not hold
		self.assertEqual(flt(wide.lines["NET_PROFIT"].actual), flt(default.lines["NET_PROFIT"].actual) - 8000)

	def test_exact_scope_members_are_checked(self):
		other = frappe.db.get_value("Cost Center", {"company": fs.TEX, "is_group": 0})
		with self.assertRaisesRegex(frappe.ValidationError, "does not belong to"):
			self.pl(None, [{"company": UNI, "cost_centers": [], "exact": [other]}], group_by="Cost Center")
		r = self.pl(None, [{"company": UNI, "cost_centers": [uni("Lab A")], "exact": [uni("Research")]}],
			group_by="Cost Center")  # fmt: skip
		self.assertEqual(flt(r.lines["NET_PROFIT"].actual), -10000)  # Lab A 8,000 + the group's 2,000
		self.restricted("Pharmacy")
		with self.assertRaises(frappe.PermissionError):
			self.pl(
				None,
				[{"company": UNI, "cost_centers": [], "exact": [uni("Research")]}],
				group_by="Cost Center",
			)

	def test_running_report_and_cost_center_hierarchy(self):
		def finish(name):  # what the job does once the report has run
			doc = frappe.get_doc("Prepared Report", name)
			doc.status = "Completed"
			doc.save(ignore_permissions=True)
			return frappe.db.get_value("Prepared Report", name, ["status", "error_message"])

		self.configure()
		filters = {"company": UNI, "fiscal_year": fx.FY, "reporting_view": rv.DEFAULT}
		frappe.flags.fb_cost_center_trees = None
		self.pl()  # nothing changes while it runs: published
		self.assertEqual(finish(self.prepared(filters, "Started"))[0], "Completed")
		self.pl()  # the job read the tree ...
		cc = frappe.get_doc("Cost Center", uni("Admin"))
		cc.parent_cost_center = uni("Research")  # ... a cost center moves meanwhile
		cc.save()
		status, message = finish(self.prepared(filters, "Started"))
		self.assertEqual(status, "Error")
		self.assertIn("cost centers of FS Uni were added, moved, renamed or disabled", message)
		self.pl()  # run again on the new tree: published
		self.assertEqual(finish(self.prepared(filters, "Started"))[0], "Completed")
		# another company's hierarchy does not hold this company's result back
		frappe.get_doc(
			doctype="Cost Center", cost_center_name="Tex Probe", company=fs.TEX, is_group=0,
			parent_cost_center=frappe.db.get_value("Cost Center", {"company": fs.TEX, "is_group": 1}),
		).insert()  # fmt: skip
		self.assertEqual(finish(self.prepared(filters, "Started"))[0], "Completed")
		# a disabled cost center counts as a change too
		self.pl()
		frappe.db.set_value("Cost Center", uni("Library"), "disabled", 1)
		self.assertEqual(finish(self.prepared(filters, "Started"))[0], "Error")

	def test_xlsx_export_of_an_exact_custom_scope(self):
		from openpyxl import load_workbook

		self.configure(columns=[*COLUMNS[:5], ("RESEARCH", "Research", "Research", 0), COLUMNS[6]])
		f = dict(company=UNI, fiscal_year=fx.FY, month=6, view="YTD", group_by=rv.CONFIGURED,
			reporting_view=rv.CUSTOM, scope=frappe.as_json(rv.get_default_view(UNI)["scope"]))  # fmt: skip
		params = frappe._dict(report_name="Advanced Profit and Loss", file_format_type="Excel",
			filters=f, visible_idx=[], include_indentation=0)  # fmt: skip
		_name, _ext, content = _export_query(params, {}, populate_response=False)
		sheet = load_workbook(BytesIO(content)).active
		header = [c.value for c in sheet[1]]
		rows = [dict(zip(header, (c.value for c in row), strict=False)) for row in sheet.iter_rows(min_row=2)]
		self.assertIn("Reporting View: Custom Scope", rows[0]["Line"])
		self.assertIn("Research (own entries only)", rows[0]["Line"])
		self.assertNotIn("Line Code", header)  # technical fields are row data, not exported columns
		data = rv_execute(params.filters)[1]  # the sheet has the report rows in their order
		net = rows[next(i for i, r in enumerate(data) if r.get("line_code") == "NET_PROFIT")]
		self.assertEqual(flt(net["Research: Actual"]), -5000)
		self.assertEqual(flt(net["Total (Selected Scope): Actual"]), 75000)  # 50,000 + 30,000 - 5,000
		params.filters = dict(f, reporting_view=rv.DEFAULT, scope=None, cost_center=[uni("Pharmacy")])
		with self.assertRaisesRegex(frappe.ValidationError, "Cost Center filter cannot be combined"):
			_export_query(params, {}, populate_response=False)

	def test_templates_and_other_mappings_untouched(self):
		self.configure()
		self.assertEqual(st.load(st.LEGACY).hash, st.legacy().hash)
		tex = frappe.get_doc(MAPPING, {"company": fs.TEX})
		self.assertEqual(tex.config_hash, config_hash(tex))
		self.assertFalse(tex.enable_default_reporting_view)

	# Presentation: measure order, frozen Line column, unit, Excel panes
	def test_measure_order_in_every_mode(self):
		from financial_budget.financial_budget.report.advanced_profit_and_loss.advanced_profit_and_loss import (
			execute,
		)

		self.configure()
		order = ["last_year", "plan", "actual", "variance", "variance_pct", "growth_pct"]
		base = dict(company=UNI, fiscal_year=fx.FY, month=6, view="YTD", allocation_view=ta.ORIGINAL)
		modes = [
			{"group_by": "Combined"},
			{"group_by": rv.CONFIGURED, "reporting_view": rv.DEFAULT},
			{"group_by": "Cost Center"},
			{"group_by": "Business Unit"},
			{"group_by": "Company"},
			{"group_by": "Period", "periodicity": "Quarterly"},
		]
		for mode in modes:
			for plan, ly in ((1, 1), (1, 0), (0, 1), (0, 0)):
				f = dict(base, **mode, show_plan=plan, show_last_year=ly, show_ratios=1)
				cols = execute(f)[0]
				self.assertEqual(cols[0]["fieldname"], "line")
				self.assertTrue(cols[0]["sticky"])
				wanted = [m for m in order if (plan or m not in ("plan", "variance", "variance_pct"))]
				wanted = [m for m in wanted if (ly or m not in ("last_year", "growth_pct"))]
				fields = [c["fieldname"] for c in cols]
				groups = sorted({x.split("_")[0] for x in fields if x[0] == "g" and x[1:2].isdigit()})
				self.assertTrue(groups or mode["group_by"] == "Combined", mode)
				for prefix in [*(g + "_" for g in groups), ""]:
					got = [
						x[len(prefix) :] for x in fields if x.startswith(prefix) and x[len(prefix) :] in order
					]
					self.assertEqual(got, wanted, (mode, plan, ly, prefix))
				# the additional columns follow the measures
				self.assertLess(fields.index(wanted[-1]), fields.index("actual_pct"))

	def test_xlsx_freezes_header_and_line_column(self):
		from openpyxl import load_workbook

		from financial_budget.overrides import query_report as qr

		self.configure()
		# another app may be registered after this one: whichever answers the page has to come through ours
		self.assertIn(qr.OURS_EXPORT, frappe.get_hooks("override_whitelisted_methods")[qr.EXPORT])
		answers = frappe.get_attr(frappe.override_whitelisted_method(qr.EXPORT))
		f = dict(company=UNI, fiscal_year=fx.FY, month=6, view="YTD", show_plan=1, show_last_year=1,
			group_by=rv.CONFIGURED, reporting_view=rv.DEFAULT, in_thousands=1)  # fmt: skip

		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		self.addCleanup(setattr, frappe.local, "response", frappe.local.response)
		frappe.local.response = frappe._dict(docs=[])

		def export(report, include_filters=0, **filters):
			frappe.local.form_dict = frappe._dict(report_name=report, file_format_type="Excel",
				filters=frappe.as_json(filters), visible_idx="[]", include_indentation=0,
				include_filters=include_filters, applied_filters=frappe.as_json(filters))  # fmt: skip
			frappe.response.clear()
			answers()
			return load_workbook(BytesIO(frappe.response["filecontent"])).active

		plain = _export_query(frappe._dict(report_name="Advanced Profit and Loss", file_format_type="Excel",
			filters=f, visible_idx=[], include_indentation=0), {}, populate_response=False)[2]  # fmt: skip
		plain = load_workbook(BytesIO(plain)).active
		for include_filters in (0, 1):
			sheet = export("Advanced Profit and Loss", include_filters, **f)
			header = next(r for r in range(1, 30) if str(sheet.cell(r, 1).value).startswith("Line ("))
			self.assertEqual(sheet.freeze_panes, f"B{header + 1}")
			self.assertIn("'000)", sheet.cell(header, 1).value)  # the unit stays in the frozen header
		self.assertIsNone(plain.freeze_panes)
		sheet = export("Advanced Profit and Loss", **f)
		# identical cells to Frappe's own export, in the same column order as the report
		self.assertEqual(
			[[c.value for c in r] for r in sheet.iter_rows()],
			[[c.value for c in r] for r in plain.iter_rows()],
		)
		labels = [c["label"] for c in rv_execute(f)[0]]
		self.assertEqual([c.value for c in sheet[1]], labels)
		# other reports are exported untouched
		other = export(
			"General Ledger",
			company=UNI,
			from_date="2026-07-01",
			to_date="2026-12-31",
			group_by="Group by Voucher (Consolidated)",
		)
		self.assertIsNone(other.freeze_panes)


def rv_execute(filters):
	from financial_budget.financial_budget.report.advanced_profit_and_loss.advanced_profit_and_loss import (
		execute,
	)

	return execute(dict(filters))
