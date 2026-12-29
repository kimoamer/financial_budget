"""Financial Statement Templates: the P&L structure as configuration.

Company FS Uni (FSU), fiscal year 2026-07-01..2027-06-30, with the University template imported from
statement_templates/university_v1.csv (no code for it). GL (Journal Entries, rolled back):
  2026-08-10 Sales 50,000 @ Pharmacy; Service 8,000 @ Engineering; Scholarship -5,000 @ Pharmacy;
             Salary -10,000 @ Library; Office Rent -2,000 @ Library; Marketing -6,000 @ IT;
             Depreciation Charge -1,000 @ IT; Telephone -500 @ IT (no rule: Unclassified Expense)
  2026-09-15 Sales 10,000 @ Pharmacy        2025-08-10 Sales 40,000 @ Pharmacy (last year)
Budgets 2026-2027 @ Pharmacy: Sales 120,000; Scholarship 12,000 (Contra: a planned deduction)
Hand figures, YTD Jul-Sep 2026: Tuition 60,000 + Student Services 8,000 = Total Revenue 68,000;
Scholarship 5,000; Net Revenue 63,000; Salaries 10,000, Operations 2,000, Marketing 6,000:
Operating Surplus 45,000; Depreciation 1,000; Unclassified 500; Net Surplus 43,500 (69.05 %).
"""

import os
from io import BytesIO
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import income_statement, templates
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta
from financial_budget.financial_budget.advanced_statements import workbook_preview as wp
from financial_budget.financial_budget.advanced_statements.mapping import compatibility, config_hash
from financial_budget.financial_budget.advanced_statements.workbook_preview import HERE, read_lines
from financial_budget.financial_budget.doctype.financial_statement_template.financial_statement_template import (
	activate,
	import_lines,
	new_version,
	preview,
)
from financial_budget.patches.v15 import seed_statement_templates
from financial_budget.tests import fixtures as fx
from financial_budget.tests import test_flexible_scope as fs
from financial_budget.tests import test_temporary_allocation as tta
from financial_budget.tests.export_compat import _export_query

UNI, TEX = tta.UNI, fs.TEX
TPL = "Financial Statement Template"
UNIVERSITY = "University v1 (test)"
USER = "fs-template-restricted@example.com"
uni = tta.uni
RULES = [
	("Sales", None, "TUITION", None),
	("Service", None, "STUDENT_SERVICES", None),
	("Scholarship", None, "SCHOLARSHIP", "Contra"),
	("Salary", None, "SALARIES", None),
	("Office Rent", None, "OPERATIONS", None),
	("Marketing Expenses", None, "MARKETING", None),
	("Depreciation Charge", None, "DEPRECIATION", None),
]
SERVICE_CSV = """line_code,line_label,line_type,system_role,allowed_account_roots,display_sign,formula,denominator_line,ratio_label,highlight
SERVICE_REVENUE,Service Revenue,Mapped,,Income,Natural,,,,0
DELIVERY,Delivery Costs,Mapped,,Expense,Reversed,,SERVICE_REVENUE,% of revenue,0
GROSS_MARGIN,Gross Margin,Total,,,Natural,SERVICE_REVENUE + DELIVERY,SERVICE_REVENUE,Gross margin %,1
OVERHEADS,Overheads,Mapped,,Expense,Reversed,,,,0
OTHER_INCOME,Other Income,System,Unclassified Income,,Natural,,,,0
OTHER_COSTS,Other Costs,System,Unclassified Expense,,Reversed,,,,0
RESULT,Result,Total,Net Result,,Natural,GROSS_MARGIN + OVERHEADS + OTHER_INCOME + OTHER_COSTS,,,1
"""


def university_csv():
	with open(os.path.join(HERE, "university_v1.csv"), encoding="utf-8") as f:
		return f.read()


def make_template(name, text, version="1"):
	frappe.get_doc(doctype=TPL, template_name=name, statement_type=st.PL, version=version).insert()
	import_lines(name, text)
	activate(name)
	return name


class TestStatementTemplates(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.set_settings(enabled=1, enable_profit_and_loss=1)
		for company in (UNI, TEX):
			fs.setup_company(company)
			fx._fiscal_years(company)
		for name, parent in (("Scholarship", "Direct Income"), ("Depreciation Charge", "Indirect Expenses")):
			if not frappe.db.exists("Account", uni(name)):  # plain accounts: no asset depreciation entry
				frappe.get_doc(
					doctype="Account", account_name=name, parent_account=uni(parent), company=UNI
				).insert()
		fs.post(
			UNI,
			"2026-08-10",
			[
				("Sales", "Pharmacy", 50000),
				("Service", "Engineering", 8000),
				("Scholarship", "Pharmacy", -5000),
				("Salary", "Library", -10000),
				("Office Rent", "Library", -2000),
				("Marketing Expenses", "IT", -6000),
				("Depreciation Charge", "IT", -1000),
				("Telephone Expenses", "IT", -500),
			],
		)
		fs.post(UNI, "2026-09-15", [("Sales", "Pharmacy", 10000)])
		fs.post(UNI, "2025-08-10", [("Sales", "Pharmacy", 40000)])
		fs.post(TEX, "2026-08-10", [("Sales", "Tex Sales", 700), ("Salary", "Tex Sales", -60)])
		fx.budget(
			[(uni("Sales"), 120000), (uni("Scholarship"), 12000)], cost_center=uni("Pharmacy"), company=UNI
		)
		st.seed_manufacturing()
		make_template(UNIVERSITY, university_csv())
		cls.mapping = cls.make_mapping(UNI, UNIVERSITY, RULES)
		cls.make_mapping(TEX, None, [(a, c, line, s) for a, c, line, s in fs.rules(TEX)], plain=True)

	@staticmethod
	def make_mapping(company, template, rules, plain=False):
		doc = frappe.get_doc(
			doctype="Financial Statement Mapping",
			company=company,
			template="Manufacturing v1",
			pl_template=template,
			sign_policy_mode="Deterministic",
			overlap_policy_mode="Normalized",
			policy_review_note="impact reviewed",
			rules=[
				{
					"account": a if plain else fs.n(a, company),
					"cost_center": c,
					"report_line": line,
					"sign_policy": s,
				}
				for a, c, line, s in rules
			],
		)
		doc.insert()
		return doc.name

	def setUp(self):
		frappe.db.savepoint("fs_tpl")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.lang = "en"
		frappe.db.rollback(save_point="fs_tpl")

	# helpers
	def pl(self, entries=None, month=3, **kw):
		f = dict(
			fiscal_year=fx.FY,
			month=month,
			view="YTD",
			show_plan=1,
			show_last_year=1,
			show_ratios=1,
			show_detail=1,
			check_native=1,
		)
		f.update(kw, scope=frappe.as_json(entries or [{"company": UNI}]))
		rows, summary, notes, _ctx, groups = income_statement.build(f)
		main = [r for r in rows if r.row_kind not in ("detail", "disclosure")]
		return frappe._dict(
			rows=rows,
			lines={r.line_code: r for r in main},
			codes=[r.line_code for r in main],
			summary=summary,
			notes=notes,
			groups=groups,
			details=[r for r in rows if r.row_kind == "detail"],
		)

	def remap(self, template, rules=RULES, company=UNI):
		doc = frappe.get_doc("Financial Statement Mapping", {"company": company})
		doc.pl_template = template
		doc.set("rules", [])
		for a, c, line, s in rules:
			doc.append(
				"rules",
				{"account": fs.n(a, company), "cost_center": c, "report_line": line, "sign_policy": s},
			)
		doc.save()
		return doc

	def version(self, name, edit, source=UNIVERSITY):
		doc = frappe.get_doc(TPL, new_version(source, name, "2"))
		lines = [{f: line.get(f) for f in st.FIELDS} for line in doc.lines]
		lines = edit(lines) or lines
		doc.set("lines", [])
		for line in lines:
			doc.append("lines", line)
		doc.status = "Active"
		doc.save()
		return doc.name

	def gl_net(self, company=UNI, from_date="2026-07-01", to_date="2026-09-30"):
		return frappe.db.sql(
			"""select sum(gle.credit - gle.debit) from `tabGL Entry` gle
			join `tabAccount` a on a.name = gle.account
			where gle.company = %s and gle.is_cancelled = 0 and a.root_type in ('Income', 'Expense')
			and gle.posting_date between %s and %s""",
			(company, from_date, to_date),
		)[0][0]

	def lines_of(self, text=None):
		from csv import DictReader
		from io import StringIO

		return [dict(r) for r in DictReader(StringIO(text or university_csv()))]

	def replace(self, lines, code, **values):
		return [dict(line, **values) if line["line_code"] == code else line for line in lines]

	# 1. the existing manufacturing statement
	def test_seeded_manufacturing_v1_equals_the_built_in_statement(self):
		self.assertEqual(st.load(st.LEGACY).hash, st.legacy().hash)
		before = self.pl([{"company": TEX}]).rows
		tex = frappe.get_doc("Financial Statement Mapping", {"company": TEX})
		tex.pl_template = st.LEGACY
		tex.save()
		self.assertEqual(self.pl([{"company": TEX}]).rows, before)
		codes = [c for c, *_r in templates.PL_ROWS]
		self.assertEqual([line.line_code for line in frappe.get_doc(TPL, st.LEGACY).lines], codes)

	# 2-3. new structures from configuration only
	def test_university_template_from_configuration(self):
		r = self.pl()
		self.assertEqual(
			r.codes,
			[
				"REVENUE", "TUITION", "STUDENT_SERVICES", "RESEARCH", "DONATIONS", "TOTAL_REVENUE",
				"SCHOLARSHIP", "NET_REVENUE", "EXPENSES", "SALARIES", "OPERATIONS", "MARKETING",
				"OPERATING_SURPLUS", "DEPRECIATION", "BANK_CHARGES", "INTEREST", "UNCL_EXPENSE",
				"NET_SURPLUS", "NET_MARGIN",
			],
		)  # fmt: skip
		expected = {
			"TUITION": 60000,
			"STUDENT_SERVICES": 8000,
			"TOTAL_REVENUE": 68000,
			"SCHOLARSHIP": 5000,
			"NET_REVENUE": 63000,
			"SALARIES": 10000,
			"OPERATIONS": 2000,
			"MARKETING": 6000,
			"OPERATING_SURPLUS": 45000,
			"DEPRECIATION": 1000,
			"UNCL_EXPENSE": 500,
			"NET_SURPLUS": 43500,
		}
		for code, amount in expected.items():
			self.assertAlmostEqual(r.lines[code].actual, amount, msg=code)
		self.assertAlmostEqual(r.lines["NET_SURPLUS"].actual, self.gl_net())
		self.assertEqual(r.lines["NET_SURPLUS"].line, "Net Surplus")
		self.assertEqual(r.lines["TUITION"].indent, 1)
		self.assertEqual(r.lines["REVENUE"].get("actual"), None)  # a heading carries no amount
		self.assertAlmostEqual(r.lines["TUITION"].last_year, 40000)
		self.assertAlmostEqual(r.lines["TUITION"].actual_pct, 60000 / 68000 * 100)
		self.assertAlmostEqual(r.lines["NET_MARGIN"].actual_pct, 43500 / 63000 * 100)
		self.assertEqual(r.summary.actual_match, "Matched")
		self.assertIn(UNIVERSITY, r.summary.template)
		frappe.local.lang = "ar"
		self.assertEqual(self.pl().lines["NET_SURPLUS"].line, "صافي الفائض")

	def test_service_template_from_configuration(self):
		make_template("Services v1 (test)", SERVICE_CSV)
		self.remap(
			"Services v1 (test)",
			[
				("Income", None, "SERVICE_REVENUE", None),
				("Salary", None, "DELIVERY", None),
				("Indirect Expenses", None, "OVERHEADS", None),
			],
		)
		r = self.pl()
		self.assertAlmostEqual(r.lines["SERVICE_REVENUE"].actual, 63000)
		self.assertAlmostEqual(r.lines["GROSS_MARGIN"].actual, 53000)
		self.assertAlmostEqual(r.lines["OVERHEADS"].actual, 9500)
		self.assertAlmostEqual(r.lines["RESULT"].actual, 43500)
		self.assertAlmostEqual(r.lines["GROSS_MARGIN"].actual_pct, 53000 / 63000 * 100)
		self.assertEqual(r.lines["GROSS_MARGIN"].ratio_base, "Gross margin %")
		self.assertNotIn("OTHER_COSTS", r.lines)  # nothing unclassified: the system line is hidden

	# 4-5. changing the structure through a new version
	def test_adding_a_mapped_line(self):
		def edit(lines):
			at = next(i for i, x in enumerate(lines) if x["line_code"] == "OPERATIONS") + 1
			lines.insert(
				at,
				dict(
					line_code="RENT",
					line_label="Rent",
					line_type="Mapped",
					allowed_account_roots="Expense",
					display_sign="Reversed",
					parent_line="EXPENSES",
					indent=1,
				),
			)
			return self.replace(
				lines, "OPERATING_SURPLUS", formula="NET_REVENUE + SALARIES + OPERATIONS + RENT + MARKETING"
			)

		v2 = self.version("University v2 (test)", edit)
		self.remap(v2, [*[x for x in RULES if x[0] != "Office Rent"], ("Office Rent", None, "RENT", None)])
		r = self.pl()
		self.assertEqual(r.codes.index("RENT"), r.codes.index("OPERATIONS") + 1)
		self.assertAlmostEqual(r.lines["RENT"].actual, 2000)
		self.assertAlmostEqual(r.lines["OPERATIONS"].actual, 0)
		self.assertAlmostEqual(r.lines["NET_SURPLUS"].actual, 43500)

	def test_reordering_and_renaming_lines(self):
		def edit(lines):
			i = next(i for i, x in enumerate(lines) if x["line_code"] == "SALARIES")
			j = next(i for i, x in enumerate(lines) if x["line_code"] == "MARKETING")
			lines[i], lines[j] = lines[j], lines[i]
			return self.replace(lines, "SALARIES", line_label="Staff Costs")

		self.remap(self.version("University v2 (test)", edit))
		r = self.pl()
		self.assertLess(r.codes.index("MARKETING"), r.codes.index("SALARIES"))
		self.assertEqual(r.lines["SALARIES"].line, "Staff Costs")
		self.assertAlmostEqual(r.lines["SALARIES"].actual, 10000)  # the code, not the label, is mapped
		self.assertAlmostEqual(r.lines["NET_SURPLUS"].actual, 43500)

	# 6. formulas and ratios
	def test_formulas_in_dependency_order_and_ratios_from_totals(self):
		lines = self.lines_of()
		net = next(x for x in lines if x["line_code"] == "NET_SURPLUS")
		lines.remove(net)
		lines.insert(0, net)  # shown first, still computed after the totals it adds
		make_template("University reordered (test)", self.csv(lines))
		self.remap("University reordered (test)")
		r = self.pl(group_by="Period", periodicity="Monthly")
		self.assertEqual(r.codes[0], "NET_SURPLUS")
		self.assertAlmostEqual(r.lines["NET_SURPLUS"].actual, 43500)
		labels = [label for _k, label in r.groups]
		margin = r.lines["NET_MARGIN"]
		months = [margin.get(f"g{labels.index(m)}_actual_pct") for m in ("Aug 2026", "Sep 2026")]
		self.assertAlmostEqual(months[0], 33500 / 53000 * 100)
		self.assertAlmostEqual(months[1], 100)
		self.assertIsNone(margin.get(f"g{labels.index('Jul 2026')}_actual_pct"))  # no revenue: no ratio
		self.assertAlmostEqual(margin.actual_pct, 43500 / 63000 * 100)  # never the average of the months
		self.assertAlmostEqual(margin.plan_pct, 27000 / 27000 * 100)  # from the plan totals as well
		quarter = self.pl(group_by="Period", periodicity="Quarterly")
		self.assertAlmostEqual(quarter.lines["NET_MARGIN"].g0_actual_pct, 43500 / 63000 * 100)

	def csv(self, lines):
		from csv import DictWriter
		from io import StringIO

		out = StringIO()
		w = DictWriter(out, fieldnames=list(lines[0]))
		w.writeheader()
		w.writerows(lines)
		return out.getvalue()

	# 7-10. validation
	def test_invalid_formulas_are_refused(self):
		lines = self.lines_of()
		cases = [
			("joined by +", self.replace(lines, "NET_REVENUE", formula="TOTAL_REVENUE - SCHOLARSHIP")),
			("joined by +", self.replace(lines, "NET_REVENUE", formula="TOTAL_REVENUE * 2")),
			("not a line with amounts", self.replace(lines, "NET_REVENUE", formula="TOTAL_REVENUE + NOPE")),
			(
				"refers to the line itself",
				self.replace(lines, "NET_REVENUE", formula="NET_REVENUE + SCHOLARSHIP"),
			),
			("REVENUE, which is not", self.replace(lines, "NET_REVENUE", formula="REVENUE + SCHOLARSHIP")),
			("more than once", self.replace(lines, "TOTAL_REVENUE", formula="TUITION + TUITION + RESEARCH")),
			("duplicate Line Code", [*lines, dict(lines[1])]),
			("starts with BS_", None),
			("cannot be shown in a P&L", self.replace(lines, "TUITION", allowed_account_roots="Asset")),
			("needs a Numerator Line", self.replace(lines, "NET_MARGIN", numerator_line="")),
			("exactly one Net Result", self.replace(lines, "NET_SURPLUS", system_role="")),
			("Parent Line", self.replace(lines, "TUITION", parent_line="TOTAL_REVENUE")),
		]
		for expected, bad in cases:
			found = st.problems(st.BS if bad is None else st.PL, lines if bad is None else bad)
			self.assertTrue(any(expected in p for p in found), f"{expected}: {found}")
		self.assertEqual(st.problems(st.PL, lines), [])

	def test_circular_formulas_are_refused(self):
		lines = self.replace(self.lines_of(), "TOTAL_REVENUE", formula="TUITION + NET_REVENUE")
		found = st.problems(st.PL, lines)
		self.assertTrue(any("Circular formulas" in p and "NET_REVENUE" in p for p in found), found)

	def test_an_amount_counted_twice_is_refused(self):
		lines = self.replace(self.lines_of(), "NET_REVENUE", formula="TOTAL_REVENUE + SCHOLARSHIP + TUITION")
		found = st.problems(st.PL, lines)
		self.assertTrue(any("TUITION is counted more than once" in p for p in found), found)

	def test_a_template_leaving_out_an_amount_cannot_be_activated(self):
		lines = self.replace(
			self.lines_of(),
			"NET_SURPLUS",
			formula="OPERATING_SURPLUS + BANK_CHARGES + INTEREST + UNCL_INCOME + UNCL_EXPENSE",
		)
		self.assertTrue(any("leaves out DEPRECIATION" in p for p in st.problems(st.PL, lines)))
		frappe.get_doc(doctype=TPL, template_name="Broken (test)", statement_type=st.PL, version="1").insert()
		import_lines("Broken (test)", self.csv(lines))  # a Draft may be incomplete
		with self.assertRaisesRegex(frappe.ValidationError, "leaves out DEPRECIATION"):
			activate("Broken (test)")
		self.assertIn("leaves out DEPRECIATION", preview("Broken (test)"))

	def test_rules_must_fit_the_selected_template(self):
		doc = frappe.get_doc("Financial Statement Mapping", {"company": UNI})
		doc.append("rules", {"account": uni("Telephone Expenses"), "report_line": "OPEX_SELL"})
		doc.append("rules", {"account": uni("Service"), "cost_center": uni("IT"), "report_line": "SALARIES"})
		fit = compatibility(doc, st.load(UNIVERSITY))
		self.assertEqual([r.report_line for r in fit.missing], ["OPEX_SELL"])
		self.assertEqual([(r.report_line, r.root_type) for r in fit.invalid_root], [("SALARIES", "Income")])
		with self.assertRaisesRegex(frappe.ValidationError, "Row 8.*OPEX_SELL.*Row 9"):
			doc.save()
		manufacturing = compatibility(
			frappe.get_doc("Financial Statement Mapping", {"company": UNI}), st.legacy()
		)
		self.assertEqual(len(manufacturing.missing), len(RULES))  # nothing is remapped silently

	# 11-13. unclassified, an incorrect result, precedence
	def test_unclassified_accounts_are_shown_and_reconciled(self):
		r = self.pl()
		self.assertAlmostEqual(r.lines["UNCL_EXPENSE"].actual, 500)
		self.assertEqual(r.summary.classification, "Incomplete")
		self.assertTrue(r.lines["OPERATING_SURPLUS"].status)  # an unclassified cost could belong above it
		self.assertFalse(r.lines["NET_SURPLUS"].status)
		telephone = next(d for d in r.details if d.account == uni("Telephone Expenses"))
		self.assertEqual((telephone.line_code, telephone.status), ("UNCL_EXPENSE", "Unmapped"))

	def test_an_incorrect_final_result_is_refused(self):
		lines = self.replace(
			self.lines_of(),
			"NET_SURPLUS",
			formula="OPERATING_SURPLUS + BANK_CHARGES + INTEREST + UNCL_INCOME + UNCL_EXPENSE",
		)
		with patch.object(st, "problems", return_value=[]):
			broken = st.Definition("Broken", "1", lines)
		with patch.object(st, "for_mapping", return_value=broken):
			with self.assertRaisesRegex(frappe.ValidationError, "not reconciled"):
				self.pl()

	def test_account_and_cost_center_precedence(self):
		self.remap(
			UNIVERSITY,
			[
				*RULES,
				("Marketing Expenses", uni("IT"), "OPERATIONS", None),
				("Indirect Expenses", None, "OPERATIONS", None),
			],
		)
		r = self.pl()
		self.assertAlmostEqual(r.lines["MARKETING"].actual, 0)  # the IT rule beats the account rule
		self.assertAlmostEqual(r.lines["OPERATIONS"].actual, 8500)  # rent, IT marketing, telephone (group)
		self.assertAlmostEqual(r.lines["SALARIES"].actual, 10000)  # the leaf rule beats the group rule
		self.assertEqual(r.summary.classification, "Complete")

	# 14. budget signs
	def test_budget_and_contra_signs(self):
		r = self.pl()
		self.assertAlmostEqual(r.lines["TUITION"].plan, 30000)
		self.assertAlmostEqual(r.lines["SCHOLARSHIP"].plan, 3000)  # a planned deduction, shown positive
		self.assertAlmostEqual(r.lines["TOTAL_REVENUE"].plan, 30000)
		self.assertAlmostEqual(r.lines["NET_REVENUE"].plan, 27000)
		self.assertAlmostEqual(r.lines["SCHOLARSHIP"].actual, 5000)

	# 15-17. temporary allocation, partial scope, permissions
	def test_temporary_allocation_with_another_template(self):
		doc = frappe.get_doc("Financial Statement Mapping", {"company": UNI})
		doc.update(
			dict(
				enable_temporary_allocation=1,
				allocation_from_date="2026-07-01",
				allocation_to_date="2026-12-31",
				allocate_actual=1,
				allocate_budget=1,
			)
		)
		for src, tgt, pct in tta.it_rules():
			doc.append(
				"allocation_rules",
				{"source_cost_center": src, "target_cost_center": tgt, "allocation_percentage": pct},
			)
		doc.save()
		after = self.pl(group_by="Cost Center", allocation_view=ta.ALLOCATED)
		before = self.pl(group_by="Cost Center", allocation_view=ta.ORIGINAL)
		for code in ("MARKETING", "DEPRECIATION", "UNCL_EXPENSE", "NET_SURPLUS"):
			self.assertAlmostEqual(after.lines[code].actual, before.lines[code].actual, msg=code)
		labels = [label for _k, label in after.groups]
		self.assertAlmostEqual(after.lines["MARKETING"][f"g{labels.index(uni('Pharmacy'))}_actual"], 2966.4)
		self.assertNotIn(uni("IT"), labels)
		share = next(
			d for d in after.details if d.get("allocated_from") == uni("IT") and d.line_code == "MARKETING"
		)
		self.assertEqual(share.allocation_pct, tta.FACULTIES[share.cost_center.rsplit(" - ", 1)[0]])

	def test_partial_cost_center_selection(self):
		r = self.pl([fs.entry(UNI, ["Pharmacy"])])
		self.assertAlmostEqual(r.lines["TUITION"].actual, 60000)
		self.assertAlmostEqual(r.lines["SCHOLARSHIP"].actual, 5000)
		self.assertAlmostEqual(r.lines["SALARIES"].actual, 0)
		self.assertAlmostEqual(r.lines["NET_SURPLUS"].actual, 55000)

	def test_restricted_user(self):
		if not frappe.db.exists("User", USER):
			frappe.get_doc(
				doctype="User", email=USER, first_name="FS Template", send_welcome_email=0
			).insert()
		frappe.get_doc("User", USER).add_roles("Accounts User", "Accounts Manager")
		frappe.get_doc(
			doctype="User Permission",
			user=USER,
			allow="Cost Center",
			for_value=uni("Pharmacy"),
			apply_to_all_doctypes=1,
		).insert()
		frappe.set_user(USER)
		r = self.pl()
		self.assertAlmostEqual(r.lines["NET_SURPLUS"].actual, 55000)  # Pharmacy only
		self.assertEqual({d.cost_center for d in r.details}, {uni("Pharmacy")})

	# 18. companies on different templates
	def test_combined_companies_need_the_same_template(self):
		with self.assertRaisesRegex(frappe.ValidationError, "different statement templates"):
			self.pl([{"company": UNI}, {"company": TEX}])
		self.assertAlmostEqual(self.pl([{"company": TEX}]).lines["NET_PROFIT"].actual, 640)

	# 19-21. versions, hashes, prepared reports, migration
	def test_a_published_version_is_fixed(self):
		doc = frappe.get_doc(TPL, UNIVERSITY)
		doc.lines[1].line_label = "Fees"
		with self.assertRaisesRegex(frappe.ValidationError, "Create a new version"):
			doc.save()
		doc.reload()
		doc.status = "Draft"
		with self.assertRaisesRegex(frappe.ValidationError, "cannot go back to Draft"):
			doc.save()
		mapping = frappe.get_doc("Financial Statement Mapping", {"company": UNI})
		v2 = self.version(
			"University v2 (test)", lambda lines: self.replace(lines, "TUITION", line_label="Fees")
		)
		self.assertEqual(frappe.get_doc(TPL, v2).based_on, UNIVERSITY)
		mapping.reload()
		self.assertEqual((mapping.pl_template, mapping.config_hash), (UNIVERSITY, config_hash(mapping)))
		self.assertEqual(self.pl().lines["TUITION"].line, "Tuition Fees")  # the mapping did not move
		self.remap(v2)
		self.assertEqual(self.pl().lines["TUITION"].line, "Fees")

	def test_published_version_identity_is_fixed(self):
		for field, value in (
			("version", "1.1"),
			("statement_type", st.BS),
			("based_on", st.LEGACY),
		):
			doc = frappe.get_doc(TPL, UNIVERSITY)
			doc.set(field, value)
			with self.assertRaisesRegex(frappe.ValidationError, "cannot change"):
				doc.save()
		doc = frappe.get_doc(TPL, UNIVERSITY)
		doc.status = "Archived"
		doc.description = "kept for the reports built on it"
		doc.save()  # status and description are not the identity
		with self.assertRaisesRegex(frappe.ValidationError, "only a Draft can be deleted"):
			frappe.delete_doc(TPL, UNIVERSITY, force=1)
		with self.assertRaisesRegex(frappe.ValidationError, "must differ"):
			new_version(UNIVERSITY, "University copy (test)", "1")
		draft = frappe.get_doc(TPL, new_version(UNIVERSITY, "University v9 (test)", "9"))
		draft.version = "9.1"  # a Draft is still free
		draft.save()
		frappe.delete_doc(TPL, draft.name)

	def prepared(self, name, filters=None, status="Completed"):
		frappe.get_doc(
			doctype="Prepared Report",
			name=name,
			report_name="Advanced Profit and Loss",
			status=status,
			filters=frappe.as_json(filters or {}),
		).db_insert()
		return name

	def test_prepared_reports_of_other_companies_are_kept(self):
		mine = self.prepared("fb-tpl-mine", {"company": UNI, "fiscal_year": fx.FY})
		combined = self.prepared(
			"fb-tpl-combined", {"scope": frappe.as_json([{"company": TEX}, {"company": UNI}])}
		)
		other = self.prepared("fb-tpl-other", {"company": TEX, "fiscal_year": fx.FY})
		v2 = self.version(
			"University v2 (test)", lambda lines: self.replace(lines, "TUITION", line_label="Fees")
		)
		self.remap(v2)
		status = dict(
			frappe.get_all("Prepared Report", {"name": ("like", "fb-tpl-%")}, ["name", "status"], as_list=1)
		)
		self.assertEqual((status[mine], status[combined], status[other]), ("Error", "Error", "Completed"))

	def test_a_result_read_before_a_change_is_not_published(self):
		self.assertIn(
			"financial_budget.financial_budget.advanced_statements.statement_template.guard_prepared_report",
			frappe.get_hooks("doc_events")["Prepared Report"]["validate"],
		)

		def finish(name):  # what the job does once the report has run
			doc = frappe.get_doc("Prepared Report", name)
			doc.status = "Completed"
			doc.save(ignore_permissions=True)
			return frappe.db.get_value("Prepared Report", name, ["status", "error_message"])

		filters = {"company": UNI, "fiscal_year": fx.FY}
		self.pl()  # the report reads the mapping, nothing changes: published
		self.assertEqual(finish(self.prepared("fb-tpl-run1", filters, "Started"))[0], "Completed")
		self.pl()  # read with the old configuration ...
		v2 = self.version(
			"University v2 (test)", lambda lines: self.replace(lines, "TUITION", line_label="Fees")
		)
		self.remap(v2)  # ... the mapping changes while the job runs
		status, message = finish(self.prepared("fb-tpl-run2", filters, "Started"))
		self.assertEqual(status, "Error")
		self.assertIn("changed while the report was running", message)
		self.pl()  # run again: the new configuration is published
		self.assertEqual(finish(self.prepared("fb-tpl-run3", filters, "Started"))[0], "Completed")

	def test_workbook_preview_checks_cost_centers_and_contra_signs(self):
		erp = wp._erpnext(UNI)
		leaf = frappe.get_value("Cost Center", {"company": UNI, "is_group": 0, "disabled": 0}, "name")
		group = frappe.get_value("Cost Center", {"company": UNI, "is_group": 1}, "name")
		foreign = frappe.get_value("Cost Center", {"company": TEX, "is_group": 0}, "name")
		for role in ("source", "target"):
			self.assertEqual(erp.cost_center(leaf, role), ("Ready", "ok"))
			self.assertEqual(erp.cost_center(group, role)[0], "Blocked")
			self.assertIn(f"{role} must be a leaf", erp.cost_center(group, role)[1])
			self.assertEqual(erp.cost_center(foreign, role)[0], "Blocked")
			self.assertEqual(erp.cost_center("No Such CC", role)[0], "Blocked")
		frappe.db.set_value("Cost Center", leaf, "disabled", 1)
		self.assertIn("disabled", erp.cost_center(leaf, "target")[1])
		# without the company on the site nothing is Ready
		self.assertEqual(wp._erpnext("No Such Company").cost_center(leaf, "target")[0], "Unverified")
		self.assertEqual(wp.worst("Ready", "Unverified", "Ready (review)"), "Unverified")
		lines = {r["line_code"]: r for r in read_lines(os.path.join(HERE, "university_v1.csv"))}
		self.assertTrue(wp.contra_reasons("Scholarship  Discount", lines["SCHOLARSHIP"]))
		self.assertTrue(wp.contra_reasons("61200 - Student Discounts", lines["TUITION"]))
		self.assertEqual(wp.contra_reasons("41100 - Tuition Fees", lines["TUITION"]), [])

	def test_configuration_hash_and_prepared_reports(self):
		old = frappe.get_doc("Financial Statement Mapping", {"company": UNI}).config_hash
		prepared = frappe._dict(name=self.prepared("fb-template-test"))
		v2 = self.version(
			"University v2 (test)", lambda lines: self.replace(lines, "TUITION", line_label="Fees")
		)
		self.assertEqual(frappe.db.get_value("Prepared Report", prepared.name, "status"), "Completed")
		new = self.remap(v2).config_hash
		self.assertNotEqual(old, new)  # the template identity, version and definition are in the hash
		status, message = frappe.db.get_value("Prepared Report", prepared.name, ["status", "error_message"])
		self.assertEqual(status, "Error")
		self.assertIn("Outdated", message)
		self.assertEqual(self.remap(v2).config_hash, new)  # same configuration, same hash

	def test_migration_is_idempotent(self):
		tex = frappe.get_doc("Financial Statement Mapping", {"company": TEX})
		self.assertFalse(tex.pl_template)
		modified = tex.modified
		before = self.prepared("fb-migration-1")
		seed_statement_templates.execute()
		tex.reload()
		first = (tex.pl_template, tex.config_hash, tex.modified)
		self.assertEqual(first, (st.LEGACY, config_hash(tex), modified))
		self.assertEqual(frappe.db.get_value("Prepared Report", before, "status"), "Error")
		after = self.prepared("fb-migration-2")
		seed_statement_templates.execute()
		tex.reload()
		self.assertEqual((tex.pl_template, tex.config_hash, tex.modified), first)
		self.assertEqual(frappe.db.get_value("Prepared Report", after, "status"), "Completed")
		self.assertEqual(frappe.db.count(TPL, {"name": st.LEGACY}), 1)
		self.assertEqual(frappe.get_doc(TPL, st.LEGACY).config_hash, st.legacy().hash)
		uni_mapping = frappe.get_doc("Financial Statement Mapping", {"company": UNI})
		self.assertEqual(uni_mapping.pl_template, UNIVERSITY)  # a chosen template is kept

	# 22. export
	def test_xlsx_export(self):
		from openpyxl import load_workbook

		params = frappe._dict(
			report_name="Advanced Profit and Loss",
			file_format_type="Excel",
			filters=dict(company=UNI, fiscal_year=fx.FY, month=3, view="YTD", show_ratios=1),
			visible_idx=[],
			include_indentation=0,
		)
		_name, ext, content = _export_query(params, {}, populate_response=False)
		self.assertEqual(ext, "xlsx")
		sheet = load_workbook(BytesIO(content)).active
		header = [c.value for c in sheet[1]]
		rows = {
			r["Line"]: r
			for r in (
				dict(zip(header, (c.value for c in row), strict=False)) for row in sheet.iter_rows(min_row=2)
			)
		}
		self.assertIn("Revenue", rows)
		self.assertEqual(flt(rows["Net Surplus"]["Actual"]), 43500)
		self.assertAlmostEqual(flt(rows["Net Surplus Margin"]["Actual %"]), 43500 / 63000 * 100, places=2)

	def test_import_lines_checks_its_input(self):
		frappe.get_doc(doctype=TPL, template_name="Import (test)", statement_type=st.PL, version="1").insert()
		with self.assertRaisesRegex(frappe.ValidationError, "Unknown: colour"):
			import_lines("Import (test)", "line_code,colour\nX,red")
		with self.assertRaisesRegex(frappe.ValidationError, "Draft template only"):
			import_lines(UNIVERSITY, university_csv())
		self.assertEqual(import_lines("Import (test)", university_csv()), 20)
		self.assertEqual(read_lines(os.path.join(HERE, "university_v1.csv"))[0]["line_code"], "REVENUE")

	def test_scholarship_plan_sign_audit(self):
		"""The university symptom: a positive scholarship budget without a Contra policy adds to Net Revenue."""
		from financial_budget.financial_budget.advanced_statements.plan_sign_audit import partial_plans, run

		entered = frappe.get_all("Budget Account", {"account": uni("Scholarship")}, pluck="budget_amount")
		good = self.pl(month=12)
		self.assertAlmostEqual(good.lines["SCHOLARSHIP"].plan, 12000)  # a planned deduction, shown positive
		self.assertAlmostEqual(good.lines["NET_REVENUE"].plan, good.lines["TOTAL_REVENUE"].plan - 12000)
		audit = run(UNI, fx.FY, like="Scholarship")
		row = audit["accounts"][0]
		self.assertEqual(
			row["plan_sign"],
			{"advanced_report": "Contra", "decided_by": "Plan Sign Policy", "legacy_reports": "Contra"},
		)
		self.assertEqual(row["causes"], ["No sign issue found for this account."])
		self.assertEqual([b["amount_as_entered"] for b in row["budgets"]], [12000])

		self.remap(UNIVERSITY, [(*r[:3], None) if r[0] == "Scholarship" else r for r in RULES])
		bad = self.pl(month=12)
		self.assertAlmostEqual(bad.lines["SCHOLARSHIP"].actual, 5000)  # the actual is still deducted
		self.assertAlmostEqual(bad.lines["SCHOLARSHIP"].plan, -12000)
		self.assertAlmostEqual(bad.lines["NET_REVENUE"].plan, bad.lines["TOTAL_REVENUE"].plan + 12000)
		self.assertAlmostEqual(bad.lines["NET_REVENUE"].actual, good.lines["NET_REVENUE"].actual)
		row = run(UNI, fx.FY, like="Scholarship")["accounts"][0]
		self.assertEqual(row["plan_sign"]["decided_by"], "Root Type")
		self.assertTrue(row["causes"][0].startswith("3 Contra treatment not configured"))
		self.assertTrue(any(c.startswith("4 Sign normalization") for c in row["causes"]))
		self.assertFalse(any(c[0] in "125" for c in row["causes"]))
		partial = partial_plans(UNI, fx.FY)
		self.assertIn(
			uni("Scholarship"), [d["account"] for d in partial["SCHOLARSHIP"]["details"]["Needs Sign Review"]]
		)
		self.assertEqual(partial["NET_REVENUE"]["plan_status"], "Partial Plan")  # inherited from its parts
		self.assertEqual(
			frappe.get_all("Budget Account", {"account": uni("Scholarship")}, pluck="budget_amount"), entered
		)
