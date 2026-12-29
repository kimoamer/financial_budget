"""Allocation Scope and Reference Only columns as allocation sources, on a generated company.

SA Research Uni (SAR), fiscal year 2026-09-01..2027-08-31 (September to August). Cost centers:
Faculties {Pharmacy, Engineering, Business, Physiotherapy, Agriculture}, Research {Lab, Field}, Hub.
Lab and Field are the Reference Only column Research; Lab is an allocation source, Field is not.
GL (Journal Entries, rolled back):
  2026-10-10 @ Lab: Sales 300,000; Marketing -400,000; Salary -500,000; Depreciation -100,000
             @ Field: Salary -7,000 (reference only: outside the Total in both views)
  2025-10-10 @ Lab: Sales 20,000; Marketing -80,000 (last year)
Budgets 2026-2027 @ Lab: Sales 360,000; Marketing 1,200,000; Salary 600,000 (1/12 a month).
Rules: Sales is Tuition, on Research it is Research Fees; Marketing is Operations, on Pharmacy it is
General & Administration; Scholarship is a contra income account; Telephone has no rule.

Hand figures, Sep-Oct 2026, Expenses Only over the five faculties (49.44, 8.63, 5.79, 23.68, 12.46 %):
  allocated 1,000,000: 494,400 + 86,300 + 57,900 + 236,800 + 124,600; retained income 300,000;
  EBT -700,000 before and after (Full Scope: -707,000, with Field). Plan (2 months): 60,000 - 200,000 - 100,000 = -240,000. Last year -60,000.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import import_guard, income_statement
from financial_budget.financial_budget.advanced_statements import mapping as mapping_module
from financial_budget.financial_budget.advanced_statements import reporting_view as rv
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta
from financial_budget.financial_budget.doctype.financial_statement_template.financial_statement_template import (
	import_lines,
)
from financial_budget.tests import fixtures as fx
from financial_budget.tests import test_configurable_statements as tcs
from financial_budget.tests import test_flexible_scope as fs
from financial_budget.tests.export_compat import _export_query

UNI = "SA Research Uni"
FY, LAST_FY = "SA 2026-2027", "SA 2025-2026"
FACULTIES = {
	"Pharmacy": 49.44,
	"Engineering": 8.63,
	"Business": 5.79,
	"Physiotherapy": 23.68,
	"Agriculture": 12.46,
}
fs.ABBR[UNI] = "SAR"
fs.TREE[UNI] = [
	("Faculties", None, 1),
	*((name, "Faculties", 0) for name in FACULTIES),
	("Research", None, 1),
	("Lab", "Research", 0),
	("Field", "Research", 0),
	("Hub", None, 0),
]
MAP, RULE = "Financial Statement Mapping", "Financial Statement Allocation Rule"
TEMPLATE = "SA University (test)"
LINES = """line_code,line_label,line_type,system_role,allowed_account_roots,display_sign,formula,numerator_line,denominator_line,highlight
HEAD,Income,Heading,,,,,,,0
TUITION,Tuition Fees,Mapped,,Income,Natural,,,,0
RESEARCH_FEES,Research Fees,Mapped,,Income,Natural,,,,0
SCHOLARSHIP,Scholarship Discount,Mapped,,Income,Natural,,,,0
OTHER,Other Income and Expense,Mapped,,"Income, Expense",Natural,,,,0
NET_REVENUE,Net Revenue,Total,,,Natural,TUITION + RESEARCH_FEES + SCHOLARSHIP + OTHER,,,1
OPERATIONS,Operating Expenses,Mapped,,Expense,Reversed,,,,0
SALARIES,Salaries,Mapped,,Expense,Reversed,,,,0
GENERAL_ADMIN,General & Administration,Mapped,,Expense,Reversed,,,,0
DEPRECIATION,Depreciation,Mapped,,Expense,Reversed,,,,0
COSTS,Costs,Total,,,Reversed,OPERATIONS + SALARIES + GENERAL_ADMIN + DEPRECIATION,,,1
UNCL_INCOME,Unclassified Income,System,Unclassified Income,,Natural,,,,0
UNCL_EXPENSE,Unclassified Expense,System,Unclassified Expense,,Reversed,,,,0
EBT,EBT,Total,Net Result,,Natural,NET_REVENUE + COSTS + UNCL_INCOME + UNCL_EXPENSE,,,1
MARGIN,Margin,Ratio,,,,,EBT,NET_REVENUE,0
"""
RULES = [  # (account, cost center, line, plan sign)
	("Sales", None, "TUITION", None),
	("Sales", "Research", "RESEARCH_FEES", None),
	("Scholarship", None, "SCHOLARSHIP", "Contra"),
	("Marketing Expenses", None, "OPERATIONS", None),
	("Marketing Expenses", "Pharmacy", "GENERAL_ADMIN", None),
	("Salary", None, "SALARIES", None),
	("Depreciation Charge", None, "DEPRECIATION", None),
]
COLUMNS = [(name.upper(), name, name, 1, 0) for name in FACULTIES] + [
	("RESEARCH", "Research", "Lab", 0, 1),
	("RESEARCH", "Research", "Field", 0, 1),
]
REFERENCE, RETAINED = "Research (reference, not in Total)", "Research (retained, not allocated)"
MEASURES = ("actual", "plan", "last_year")
USER = "sa-scoped-restricted@example.com"


def c(name):
	return fs.n(name, UNI)


def shares(source="Lab", scope=ta.EXPENSES, line=None, split=None):
	"""Rule rows of one source: (source, target, %, scope, line)."""
	return [(source, t, pct, scope, line) for t, pct in (split or FACULTIES).items()]


class TestScopedAllocation(FrappeTestCase):
	importer = tcs.TestConfigurableStatements.importer  # the native Data Import, inside the savepoint
	run_import = tcs.TestConfigurableStatements.run_import

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.set_settings(enabled=1, enable_profit_and_loss=1)
		fs.setup_company(UNI)
		fx.limit_open_years(UNI)
		for name, start, end in (
			(FY, "2026-09-01", "2027-08-31"),
			(LAST_FY, "2025-09-01", "2026-08-31"),
		):
			frappe.get_doc(
				doctype="Fiscal Year",
				year=name,
				year_start_date=start,
				year_end_date=end,
				companies=[{"company": UNI}],
			).insert()
		# Depreciation Charge: plain, as ERPNext takes journals on its Depreciation accounts from assets only
		for name, beside in (("Scholarship", "Sales"), ("Depreciation Charge", "Salary")):
			parent = frappe.db.get_value("Account", c(beside), "parent_account")
			frappe.get_doc(doctype="Account", account_name=name, parent_account=parent, company=UNI).insert()
		cls.post(
			"2026-10-10",
			("Sales", "Lab", 300000),
			("Marketing Expenses", "Lab", -400000),
			("Salary", "Lab", -500000),
			("Depreciation Charge", "Lab", -100000),
			("Salary", "Field", -7000),
		)
		cls.post("2025-10-10", ("Sales", "Lab", 20000), ("Marketing Expenses", "Lab", -80000))
		for account, amount in (("Sales", 360000), ("Marketing Expenses", 1200000), ("Salary", 600000)):
			fx.budget([(c(account), amount)], cost_center=c("Lab"), company=UNI, fiscal_year=FY)
		frappe.get_doc(doctype="Financial Statement Template", template_name=TEMPLATE,
			statement_type=st.PL, version="1").insert()  # fmt: skip
		import_lines(TEMPLATE, LINES)
		template = frappe.get_doc("Financial Statement Template", TEMPLATE)
		template.status = "Active"
		template.save()
		frappe.get_doc(
			doctype=MAP,
			company=UNI,
			template="Manufacturing v1",
			pl_template=TEMPLATE,
			sign_policy_mode="Deterministic",
			overlap_policy_mode="Normalized",
			policy_review_note="impact reviewed",
			rules=[
				{
					"account": c(a),
					"cost_center": c(cc) if cc else None,
					"report_line": line,
					"sign_policy": sign,
				}
				for a, cc, line, sign in RULES
			],
		).insert()

	def setUp(self):
		frappe.db.savepoint("sa_scoped")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.flags.in_import = False
		frappe.db.rollback(save_point="sa_scoped")

	# helpers
	@staticmethod
	def post(date, *rows):
		return fs.post(UNI, date, list(rows))

	def configure(self, rules=None, columns=COLUMNS, basis="Source", enable=1, **kw):
		doc = frappe.get_doc(MAP, UNI)
		doc.update(
			dict(
				enable_temporary_allocation=enable,
				allocation_from_date="2025-09-01",
				allocation_to_date="2027-08-31",
				allocate_actual=1,
				allocate_budget=1,
				allocation_mapping_basis=basis,
				enable_default_reporting_view=1 if columns else 0,
				default_allocation_view=ta.ALLOCATED,
			)
		)
		doc.update(kw)
		doc.set(
			"allocation_rules",
			[
				dict(
					source_cost_center=c(src),
					target_cost_center=c(tgt),
					allocation_percentage=pct,
					allocation_scope=scope,
					report_line=line,
				)
				for src, tgt, pct, scope, line in (shares() if rules is None else rules)
			],
		)
		doc.set(
			"reporting_columns",
			[
				dict(
					column_code=code,
					column_label=label,
					cost_center=c(cc),
					include_descendants=0,
					include_by_default=default,
					reference_only=reference,
				)
				for code, label, cc, default, reference in columns or ()
			],
		)
		doc.save()
		return doc

	def pl(self, view=rv.DEFAULT, allocated=True, month=2, period="YTD", **kw):
		f = dict(
			company=UNI,
			fiscal_year=FY,
			month=month,
			view=period,
			show_plan=1,
			show_last_year=1,
			show_detail=1,
			check_native=1,
			group_by=rv.CONFIGURED if view else "Cost Center",
			allocation_view=ta.ALLOCATED if allocated else ta.ORIGINAL,
			reporting_view=view,
		)
		f.update(kw)
		rows, summary, notes, _ctx, groups = income_statement.build(f)
		labels = [label for _k, label in groups]
		lines = {r.line_code: r for r in rows if r.row_kind not in ("detail", "disclosure")}

		def at(label, code="EBT", measure="actual"):
			return flt(lines[code].get(f"g{labels.index(label)}_{measure}")) if code in lines else 0.0

		def total(code="EBT", measure="actual"):
			return flt(lines[code][measure]) if code in lines else 0.0

		return frappe._dict(
			rows=rows, lines=lines, labels=labels, at=at, total=total, summary=summary, notes=" ".join(notes),
			details=[r for r in rows if r.row_kind == "detail"],
		)  # fmt: skip

	def assert_reconciled(self, r, source="Lab"):
		"""original = allocated + retained per account, for every measure, and the Total holds the
		shares and the retained amounts once: never the reference copy."""
		regular = [x for x in r.labels if "(reference" not in x]
		for code in r.lines:
			if r.lines[code].row_kind in ("heading", "ratio"):
				continue
			for m in MEASURES:
				self.assertAlmostEqual(sum(r.at(x, code, m) for x in regular), r.total(code, m), 4, (code, m))
		ref = r.labels.index(REFERENCE)
		originals = {d.account: d for d in r.details if d.get("reference") and d.cost_center == c(source)}
		self.assertTrue(originals)
		for account, original in originals.items():
			for m in MEASURES:
				parts = [
					flt(d[m])
					for d in r.details
					if d.account == account
					and not d.get("reference")
					and (d.get("allocated_from") == c(source) or d.cost_center == c(source))
				]
				self.assertAlmostEqual(sum(parts), flt(original.get(f"g{ref}_{m}")), 4, (account, m))
				self.assertIsNone(original.get(m))  # nothing in the Total columns

	def restricted(self, *cost_centers):
		if not frappe.db.exists("User", USER):
			frappe.get_doc(doctype="User", email=USER, first_name="SA Scoped", send_welcome_email=0).insert()
		frappe.get_doc("User", USER).add_roles("Accounts User", "Accounts Manager")
		for cc in cost_centers:
			frappe.get_doc(
				doctype="User Permission",
				user=USER,
				allow="Cost Center",
				for_value=c(cc),
				apply_to_all_doctypes=1,
			).insert()
		frappe.set_user(USER)

	def gl(self, row, cost_center):
		"""Debit - credit of ERPNext's General Ledger for a detail row's drill-down filters."""
		from erpnext.accounts.report.general_ledger.general_ledger import execute as general_ledger

		rows = general_ledger(
			frappe._dict(company=UNI, account=[row.account], cost_center=[cost_center],
				from_date=row.from_date, to_date=row.to_date, include_default_book_entries=1,
				group_by="Group by Voucher (Consolidated)")
		)[1]  # fmt: skip
		total = next(x for x in rows if x.get("account") == "'Total'")
		return flt(total.debit) - flt(total.credit)

	# the acceptance scenarios
	def test_expenses_of_a_reference_source(self):
		self.configure()
		before, r = self.pl(allocated=False), self.pl()
		self.assertEqual(r.labels, [*FACULTIES, REFERENCE, RETAINED])
		self.assertEqual(before.labels, r.labels)
		expected = {
			"Pharmacy": 494400,
			"Engineering": 86300,
			"Business": 57900,
			"Physiotherapy": 236800,
			"Agriculture": 124600,
		}
		for faculty, amount in expected.items():
			self.assertAlmostEqual(r.at(faculty, "COSTS"), amount, 2, faculty)
			self.assertAlmostEqual(r.at(faculty, "NET_REVENUE"), 0)  # income is never allocated
			self.assertAlmostEqual(before.at(faculty), 0)
		# Research as posted in both views: Lab and Field, outside the Total
		for result in (before, r):
			self.assertAlmostEqual(result.at(REFERENCE, "COSTS"), 1007000)
			self.assertAlmostEqual(result.at(REFERENCE, "RESEARCH_FEES"), 300000)
			self.assertAlmostEqual(result.at(REFERENCE), -707000)
			self.assertAlmostEqual(result.total("COSTS"), 1000000)  # never 2,000,000
			self.assertAlmostEqual(result.total("RESEARCH_FEES"), 300000)
			self.assertAlmostEqual(result.total(), -700000)
			self.assert_reconciled(result)
		# retained: everything before the allocation, the income after it
		self.assertAlmostEqual(before.at(RETAINED), -700000)
		self.assertAlmostEqual(r.at(RETAINED), 300000)
		self.assertAlmostEqual(r.at(RETAINED, "COSTS"), 0)
		self.assertEqual(r.summary.actual_match, "Matched")  # the posted GL of the same scope
		for text in (
			"Temporary Allocation scope: Expenses Only (1 source cost center(s))",
			"-700,000.00 = allocated",
			"Field - SAR are not allocation sources",
		):
			self.assertIn(text, r.notes)

	def test_budget_and_last_year_follow_the_same_rules(self):
		self.configure()
		before, r = self.pl(allocated=False), self.pl()
		for measure, net, costs, income in (
			("plan", -240000, 300000, 60000),
			("last_year", -60000, 80000, 20000),
		):
			for result in (before, r):
				self.assertAlmostEqual(result.total("EBT", measure), net, 2)
				self.assertAlmostEqual(result.at(REFERENCE, "EBT", measure), net, 2)  # original amounts
			self.assertAlmostEqual(r.at(RETAINED, "EBT", measure), income, 2)
			self.assertAlmostEqual(r.at("Pharmacy", "COSTS", measure), costs * 0.4944, 2)
			self.assertAlmostEqual(r.at("Pharmacy", "NET_REVENUE", measure), 0)
		self.assertAlmostEqual(r.lines["EBT"].variance, -700000 + 240000, 2)
		self.assertAlmostEqual(r.lines["EBT"].growth_pct, (-700000 + 60000) / 60000 * 100, 4)
		# the same eligibility with only one side allocated: the other is retained whole
		self.configure(allocate_budget=0)
		actual_only = self.pl()
		self.assertAlmostEqual(actual_only.at(RETAINED, "EBT", "plan"), -240000, 2)
		self.assertAlmostEqual(actual_only.total("EBT", "plan"), -240000, 2)
		self.assertAlmostEqual(actual_only.at("Pharmacy", "COSTS"), 494400, 2)
		self.assert_reconciled(actual_only)

	# scopes
	def test_income_only(self):
		self.configure(shares(scope=ta.INCOME))
		r = self.pl()
		self.assertAlmostEqual(r.at("Pharmacy", "RESEARCH_FEES"), 148320, 2)
		self.assertAlmostEqual(r.at("Pharmacy", "COSTS"), 0)
		self.assertAlmostEqual(r.at(RETAINED), -1000000, 2)  # expenses of a reference source are kept
		self.assertAlmostEqual(r.total(), -700000, 2)
		self.assert_reconciled(r)

	def test_specific_report_lines_with_their_own_percentages(self):
		half = {"Pharmacy": 50, "Engineering": 50}
		self.configure(
			shares(scope=ta.LINES, line="SALARIES", split=half) + shares(scope=ta.LINES, line="DEPRECIATION")
		)
		r = self.pl()
		self.assertAlmostEqual(r.at("Engineering", "SALARIES"), 250000)
		self.assertAlmostEqual(r.at("Engineering", "DEPRECIATION"), 8630)
		self.assertAlmostEqual(r.at("Engineering", "OPERATIONS"), 0)
		self.assertAlmostEqual(r.at(RETAINED, "OPERATIONS"), 400000)  # a line nobody selected
		self.assertAlmostEqual(r.at(RETAINED, "RESEARCH_FEES"), 300000)
		self.assertAlmostEqual(r.total("EBT"), -700000)
		self.assertAlmostEqual(r.at("Engineering", "SALARIES", "plan"), 50000, 2)
		self.assertAlmostEqual(r.at(RETAINED, "OPERATIONS", "plan"), 200000, 2)
		self.assert_reconciled(r)
		# the line is the one of the source's own mapping, whatever the basis or the target's rules
		self.configure(shares(scope=ta.LINES, line="RESEARCH_FEES"), basis="Target")
		r = self.pl()
		self.assertAlmostEqual(r.at("Pharmacy", "TUITION"), 148320, 2)  # classified by the target
		self.assertAlmostEqual(r.at("Pharmacy", "RESEARCH_FEES"), 0)
		self.configure(shares(scope=ta.LINES, line="TUITION"))  # Lab has no Tuition: nothing is shared
		self.assertAlmostEqual(self.pl().at(RETAINED), -700000)

	def test_two_scopes_of_one_source(self):
		self.configure(shares() + shares(scope=ta.INCOME, split={"Agriculture": 100}))
		r = self.pl()
		self.assertAlmostEqual(r.at("Agriculture", "RESEARCH_FEES"), 300000)
		self.assertAlmostEqual(r.at("Agriculture", "COSTS"), 124600, 2)
		self.assertAlmostEqual(r.at(RETAINED), 0)
		self.assertAlmostEqual(r.total(), -700000, 2)
		self.assert_reconciled(r)

	def test_classification_by_account_metadata_never_by_sign(self):
		self.post(
			"2026-10-12",
			("Scholarship", "Lab", -20000),  # a debit on an income account: a discount, not an expense
			("Marketing Expenses", "Lab", 5000),  # a credit on an expense account: a recovery
			("Telephone Expenses", "Lab", -30),  # no rule: unclassified, still an expense
			("Salary", "Lab", -333.33),
		)
		fx.budget([(c("Scholarship"), 24000)], cost_center=c("Lab"), company=UNI, fiscal_year=FY)
		self.configure()
		before, r = self.pl(allocated=False), self.pl()
		self.assertAlmostEqual(r.at(RETAINED, "SCHOLARSHIP"), -20000)
		self.assertAlmostEqual(r.at("Pharmacy", "SCHOLARSHIP"), 0)
		self.assertAlmostEqual(r.at(RETAINED, "SCHOLARSHIP", "plan"), -4000, 2)  # a contra budget reduces
		self.assertAlmostEqual(r.at("Pharmacy", "OPERATIONS"), 395000 * 0.4944, 2)
		self.assertAlmostEqual(r.at(RETAINED, "UNCL_EXPENSE"), 0)
		self.assertAlmostEqual(r.total("UNCL_EXPENSE"), 30)
		salary = sum(r.at(f, "SALARIES") for f in FACULTIES)
		self.assertEqual(round(salary, 2), 500333.33)  # every cent once
		for m in MEASURES:
			self.assertAlmostEqual(before.total("EBT", m), r.total("EBT", m), 4)
		self.assertAlmostEqual(r.total(), -700000 - 20000 + 5000 - 30 - 333.33, 2)
		self.assert_reconciled(r)
		# Income Only shares the discount with the income, with its own sign
		self.configure(shares(scope=ta.INCOME))
		self.assertAlmostEqual(self.pl().at("Pharmacy", "SCHOLARSHIP"), -20000 * 0.4944, 2)

	def test_source_and_target_classification(self):
		self.configure()
		source = self.pl()
		for line, amount in (("OPERATIONS", 400000), ("SALARIES", 500000), ("DEPRECIATION", 100000)):
			self.assertAlmostEqual(source.at("Pharmacy", line), amount * 0.4944, 2)
		self.assertAlmostEqual(source.at("Pharmacy", "GENERAL_ADMIN"), 0)
		self.configure(basis="Target")
		target = self.pl()
		self.assertAlmostEqual(target.at("Pharmacy", "GENERAL_ADMIN"), 400000 * 0.4944, 2)  # its own rule
		self.assertAlmostEqual(target.at("Engineering", "OPERATIONS"), 400000 * 0.0863, 2)
		for label in source.labels:
			self.assertAlmostEqual(source.at(label), target.at(label), 2, label)
		share = next(
			d
			for d in target.details
			if d.get("allocated_from") and d.cost_center == c("Pharmacy") and d.line_code == "GENERAL_ADMIN"
		)
		self.assertEqual(share.source_line, "Operating Expenses")  # the original line stays visible

	# views, periods, boundaries
	def test_default_custom_and_full_scope(self):
		self.configure()
		default = self.pl()
		entry = rv.get_default_view(UNI)["scope"]  # what the Reporting Scope dialog opens on
		self.assertIn(c("Lab"), str(entry))
		self.assertNotIn(c("Field"), str(entry))
		custom = self.pl(rv.CUSTOM, scope=frappe.as_json(entry))
		partial = "Research (partial) (reference, not in Total)"  # Lab only
		self.assertEqual(custom.labels, [*FACULTIES, partial, RETAINED])
		self.assertAlmostEqual(custom.at(partial), -700000)
		self.assertAlmostEqual(custom.at(RETAINED), 300000)
		for code in ("NET_REVENUE", "COSTS", "EBT"):
			for m in MEASURES:
				self.assertAlmostEqual(custom.total(code, m), default.total(code, m), 4)
		full = self.pl(
			rv.FULL
		)  # the whole company: Field is in the Total too, so it is in the retained column
		self.assertEqual(full.labels, [*FACULTIES, REFERENCE, RETAINED])
		self.assertAlmostEqual(full.at(REFERENCE), -707000)
		self.assertAlmostEqual(full.at(RETAINED), 300000 - 7000)
		self.assertAlmostEqual(full.total(), -707000)
		self.assert_reconciled(full)
		self.assert_reconciled(self.pl(rv.FULL, allocated=False))
		for result in (full, self.pl(rv.FULL, allocated=False), self.pl(None, allocated=False)):
			self.assertAlmostEqual(result.total(), -707000)
			self.assertEqual(result.summary.actual_match, "Matched")
		# the same scope in the other breakdowns of the Default View
		for group_by in ("Combined", "Cost Center", "Business Unit"):
			self.assertAlmostEqual(self.pl(group_by=group_by).total(), -700000, 2, group_by)

	def test_reference_column_without_sources_is_unchanged(self):
		self.configure(shares("Hub", ta.ALL))
		full = self.pl(rv.FULL)
		self.assertEqual(full.labels, [*FACULTIES, "Research"])  # an ordinary column of the Total
		self.assertAlmostEqual(full.at("Research"), -707000)
		self.assertAlmostEqual(full.total(), -707000)

	def test_scoped_source_in_no_column_keeps_its_retained_amounts(self):
		self.post("2026-10-15", ("Marketing Expenses", "Hub", -900), ("Sales", "Hub", 100))
		self.configure(shares("Hub"))
		for result in (self.pl(allocated=False), r := self.pl()):
			self.assertEqual(result.labels, [*FACULTIES, REFERENCE, c("Hub")])
			self.assertAlmostEqual(result.total(), -800)
		self.assertAlmostEqual(r.at(c("Hub")), 100)
		self.assertAlmostEqual(sum(r.at(f, "COSTS") for f in FACULTIES), 900)

	def test_only_operations_and_account_hierarchy(self):
		group = frappe.db.get_value("Account", c("Marketing Expenses"), "parent_account")
		doc = frappe.get_doc(MAP, UNI)
		doc.set("rules", [r for r in doc.rules if r.account != c("Marketing Expenses")])
		doc.append(
			"rules", {"account": group, "report_line": "OPERATIONS"}
		)  # generic; Salary has its own rule
		doc.save()
		self.configure(shares(scope=ta.LINES, line="OPERATIONS"))
		for result in (self.pl(allocated=False), r := self.pl()):
			for line, amount in (
				("OPERATIONS", 400000),
				("SALARIES", 500000),
				("DEPRECIATION", 100000),
				("RESEARCH_FEES", 300000),
				("EBT", -700000),
			):
				self.assertAlmostEqual(result.total(line), amount, 2, line)  # one rule wins: once each
			self.assert_reconciled(result)
		self.assertAlmostEqual(sum(r.at(f, "OPERATIONS") for f in FACULTIES), 400000)
		self.assertAlmostEqual(sum(r.at(f, "SALARIES") for f in FACULTIES), 0)
		self.assertAlmostEqual(r.at(RETAINED, "OPERATIONS"), 0)
		self.assertAlmostEqual(r.at(RETAINED), 300000 - 500000 - 100000)

	def test_periods_of_a_september_fiscal_year(self):
		self.post("2026-09-01", ("Salary", "Lab", -1000.01), ("Sales", "Lab", 10))  # first day
		self.post("2027-08-31", ("Marketing Expenses", "Lab", -2000.02))  # last day
		self.configure()
		year, before = self.pl(month=12), self.pl(month=12, allocated=False)
		self.assertAlmostEqual(year.total(), -700000 - 1000.01 + 10 - 2000.02, 2)
		self.assertAlmostEqual(year.total("EBT", "plan"), 360000 - 1200000 - 600000, 2)
		self.assert_reconciled(year)
		for m in MEASURES:
			self.assertAlmostEqual(year.total("EBT", m), before.total("EBT", m), 4)
		for periodicity, count in (("Monthly", 12), ("Quarterly", 4)):
			r = self.pl(month=12, group_by="Period", periodicity=periodicity)
			self.assertEqual(len(r.labels), count)
			self.assertTrue(r.labels[0].startswith("Sep 2026") and r.labels[-1].endswith("Aug 2027"))
			for code in ("RESEARCH_FEES", "OPERATIONS", "SALARIES", "EBT"):
				for m in MEASURES:
					self.assertAlmostEqual(r.total(code, m), year.total(code, m), 4)
					self.assertAlmostEqual(sum(r.at(x, code, m) for x in r.labels), r.total(code, m), 4)
		self.assertAlmostEqual(self.pl(month=1, period="Month").total(), -1000.01 + 10, 2)
		october = self.pl(period="Month")
		self.assertAlmostEqual(october.total(), -700000)
		self.assertAlmostEqual(october.at(REFERENCE), -707000)
		self.assert_reconciled(october)

	def test_allocation_dates(self):
		self.post("2026-10-09", ("Marketing Expenses", "Lab", -1000))
		self.post("2026-10-11", ("Marketing Expenses", "Lab", -3000))
		self.configure(allocation_from_date="2026-10-10", allocation_to_date="2026-10-10")
		r = self.pl()
		self.assertAlmostEqual(r.at("Pharmacy", "OPERATIONS"), 400000 * 0.4944, 2)  # that day only
		self.assertAlmostEqual(r.at(RETAINED, "OPERATIONS"), 4000)
		self.assertAlmostEqual(r.at(RETAINED, "OPERATIONS", "last_year"), 80000)  # last year is outside
		self.assertAlmostEqual(r.total(), -704000)
		self.assert_reconciled(r)

	# drill-down
	def test_drill_down_reconciles(self):
		self.configure()
		r = self.pl()
		marketing = [d for d in r.details if d.account == c("Marketing Expenses")]
		share = next(d for d in marketing if d.get("allocated_from") and d.cost_center == c("Pharmacy"))
		self.assertEqual(
			(share.allocated_from, share.allocation_pct, share.source_line),
			(c("Lab"), 49.44, "Operating Expenses"),
		)
		self.assertAlmostEqual(share.source_actual, 400000)
		kinds = {(d.amount_type, d.cost_center) for d in r.details if d.account == c("Sales")}
		self.assertEqual(kinds, {("Reference", c("Lab")), ("Retained", c("Lab"))})
		self.assertEqual(share.amount_type, "Allocated")
		self.assertEqual(r.summary.allocation_difference, 0)
		self.assertIn("difference ", r.notes)
		self.assertAlmostEqual(share.actual, 197760, 2)
		self.assertAlmostEqual(self.gl(share, share.allocated_from), share.source_actual)
		original = next(d for d in marketing if d.get("reference"))
		self.assertEqual(original.status, "Reference column: not in the Total")
		self.assertAlmostEqual(self.gl(original, c("Lab")), 400000)
		retained = next(
			d
			for d in r.details
			if d.account == c("Sales") and d.actual is not None and d.cost_center == c("Lab")
		)
		self.assertEqual(retained.status, "Retained: outside the allocation scope")
		self.assertAlmostEqual(retained.actual, 300000)
		self.assertAlmostEqual(retained.get(f"g{r.labels.index(RETAINED)}_actual"), 300000)
		self.assertIsNone(retained.get(f"g{r.labels.index(REFERENCE)}_actual"))
		self.assertEqual((retained.from_date, retained.to_date), ("2026-09-01", "2026-10-31"))
		self.assertAlmostEqual(self.gl(retained, c("Lab")), -300000)
		for code in ("RESEARCH_FEES", "OPERATIONS", "SALARIES", "DEPRECIATION"):
			for m in MEASURES:
				self.assertAlmostEqual(
					sum(flt(d.get(m)) for d in r.details if d.line_code == code),
					r.total(code, m),
					4,
					(code, m),
				)

	def test_export_names_the_columns(self):
		self.configure()
		params = frappe._dict(
			report_name="Advanced Profit and Loss",
			file_format_type="CSV",
			filters=dict(company=UNI, fiscal_year=FY, month=2, view="YTD", show_plan=1, show_detail=1,
				group_by=rv.CONFIGURED, reporting_view=rv.DEFAULT, allocation_view=ta.ALLOCATED),
			visible_idx=[],
			include_indentation=0,
		)  # fmt: skip
		text = _export_query(params, {"delimiter": ",", "quoting": 2}, populate_response=False)[2].decode()
		for part in (REFERENCE, RETAINED, "(allocated 49.44% from"):  # a share names its source in its Line
			self.assertIn(part, text)
		header = text.splitlines()[0]
		for part in ("Amount Type", "Source Line", "Control"):  # technical fields: row data, not exported
			self.assertNotIn(part, header)
		self.assertNotIn("Retained: outside the allocation scope", text)

	# validation
	def test_invalid_scopes_are_refused(self):
		half = {"Pharmacy": 50, "Engineering": 50}
		overlap = "would be allocated twice"
		line = "is not a Mapped line of P&L template"
		bad = [
			(shares(split={"Pharmacy": 60, "Engineering": 30}), "Expenses Only. total 90.0%, not 100%"),
			(shares() + shares(scope=ta.INCOME, split={"Pharmacy": 99}), "Income Only. total 99.0%"),
			(shares(split=half) + shares(split={"Pharmacy": 50}), "is listed twice"),
			(
				[*shares(split=half), ("Lab", "Pharmacy", 40, ta.EXPENSES, None)],
				"conflicting percentages .50.0% and 40.0%",
			),
			(shares() + shares(scope=ta.ALL), overlap),
			(shares() + shares(scope=None), overlap),  # an empty scope is All P&L Accounts
			(shares() + shares(scope=ta.LINES, line="SALARIES"), overlap),
			(shares(scope=ta.INCOME) + shares(scope=ta.LINES, line="OTHER"), overlap),  # takes both roots
			(shares(scope=ta.LINES), line),
			(shares(scope=ta.LINES, line="HEAD"), line),
			(shares(scope=ta.LINES, line="COSTS"), line),
			(shares(scope=ta.LINES, line="MARGIN"), line),
			(shares(scope=ta.LINES, line="UNCL_EXPENSE"), line),
			(shares(scope=ta.LINES, line="ADMIN_SALARIES"), line),  # a line of an earlier template
			(shares(scope=ta.LINES, line="BS_CASH"), line),
			(shares(line="SALARIES"), "only for the Allocation Scope Specific Report Lines"),
			(shares(scope="Assets"), "unknown Allocation Scope"),
			(
				shares()
				+ shares("Hub", ta.INCOME, split={"Lab": 100}),  # Lab shares expenses only: still refused
				"cannot also be a source",
			),
		]
		for rules, message in bad:
			with self.subTest(message), self.assertRaisesRegex(frappe.ValidationError, message):
				self.configure(rules)
		# disjoint scopes of one source, and the same scope on another source
		self.configure(
			shares(scope=ta.INCOME)
			+ shares(scope=ta.LINES, line="SALARIES", split=half)
			+ shares(scope=ta.LINES, line="DEPRECIATION")
			+ shares("Hub")
		)

	def test_reference_column_takes_sources_never_targets(self):
		self.configure()  # Lab, a source, is in the reference column
		with self.assertRaisesRegex(frappe.ValidationError, "can hold allocation sources but never a target"):
			self.configure(shares("Hub", split={"Pharmacy": 50, "Field": 50}))
		# a line that leaves the template after saving: the allocated view is refused, not guessed
		self.configure(shares(scope=ta.LINES, line="SALARIES"))
		frappe.db.set_value(RULE, {"parent": UNI}, "report_line", "GONE")
		with self.assertRaisesRegex(frappe.ValidationError, "is not a Mapped line"):
			self.pl()
		self.pl(allocated=False)

	def test_standard_allocation_of_a_reference_source(self):
		def standard(valid_from):
			doc = frappe.get_doc(
				doctype="Cost Center Allocation",
				company=UNI,
				main_cost_center=c("Lab"),
				valid_from=valid_from,
				allocation_percentages=[{"cost_center": c(t), "percentage": p} for t, p in FACULTIES.items()],
			)
			doc.insert()
			doc.submit()

		self.configure()
		standard("2027-03-01")
		with self.assertRaisesRegex(frappe.ValidationError, "overlaps the temporary allocation"):
			self.pl()
		with self.assertRaisesRegex(frappe.ValidationError, "overlaps the temporary allocation"):
			self.configure()

	# permissions
	def test_restricted_users(self):
		self.configure()
		self.restricted("Pharmacy", "Field")
		with self.assertRaisesRegex(frappe.PermissionError, "needs access to the shared cost centers"):
			self.pl()
		r = self.pl(allocated=False)
		shown = str(r.rows) + r.notes + str(rv.get_default_view(UNI)["scope"])
		for hidden in (c("Lab"), "300000", "400000", "700000", "707000", RETAINED):
			self.assertNotIn(hidden, shown)
		self.assertAlmostEqual(r.at("Research (partial) (reference, not in Total)", "SALARIES"), 7000)
		self.assertAlmostEqual(r.total(), 0)
		doc = frappe.get_doc(MAP, UNI, for_update=False)
		with self.assertRaises(frappe.PermissionError):  # nor save rules on cost centers they may not read
			doc.save()
		frappe.set_user("Administrator")
		self.restricted("Lab")  # with Pharmacy and Field
		r = self.pl()
		self.assertAlmostEqual(r.at("Pharmacy", "COSTS"), 494400, 2)
		self.assertNotIn("Engineering", r.labels)
		self.assertAlmostEqual(r.at(RETAINED), 300000)
		self.assertAlmostEqual(r.total(), 300000 - 494400, 2)  # their part of the scope only

	# compatibility
	def test_defaults_keep_hash_and_figures(self):
		no_scope = [(s, t, p, None, None) for s, t, p, _scope, _line in shares("Hub")]
		self.post("2026-10-15", ("Marketing Expenses", "Hub", -900), ("Sales", "Hub", 100))
		old = self.configure(no_scope)
		rows = self.pl().rows
		explicit = self.configure(shares("Hub", ta.ALL))
		self.assertEqual(explicit.config_hash, old.config_hash)
		self.assertEqual(self.pl().rows, rows)
		# Research is a reference column and not a source: outside the Total, no retained column
		r = self.pl()
		self.assertEqual(r.labels, [*FACULTIES, REFERENCE])
		self.assertAlmostEqual(r.total(), -800)  # income and expenses of Hub, all allocated
		self.assertNotIn("Temporary Allocation scope", r.notes)
		# every behaviour-changing value is in the hash; a disabled allocation is not
		hashes = {
			self.configure(rules).config_hash
			for rules in (
				shares("Hub"),
				shares("Hub", ta.INCOME),
				shares("Hub", ta.LINES, "SALARIES"),
				shares("Hub", ta.LINES, "DEPRECIATION"),
			)
		}
		self.assertEqual(len(hashes | {old.config_hash}), 5)
		off = self.configure(shares(), enable=0)
		self.assertEqual(off.config_hash, self.configure([], enable=0).config_hash)
		off = self.configure(shares(), enable=0)
		r = self.pl()  # not enabled: Research is informational only, as before
		self.assertEqual(r.labels, [*FACULTIES, REFERENCE])
		self.assertAlmostEqual(r.total(), 0)
		self.assertEqual(off.config_hash, mapping_module.config_hash(frappe.get_doc(MAP, UNI)))

	def test_budget_parts_decides_by_account(self):
		self.configure()
		seen = []
		real = ta.budget_parts

		def spy(segments, start, end, account, cost_center, a, sign=1):
			parts = real(segments, start, end, account, cost_center, a, sign)
			seen.append((account, any(via for _cc, _amount, via in parts)))
			return parts

		with patch.object(ta, "budget_parts", spy):
			self.pl()
		self.assertEqual(dict(seen), {c("Sales"): False, c("Marketing Expenses"): True, c("Salary"): True})

	# Data Import
	def test_import_and_preview(self):
		def label(f):
			return ("ID" if f == "name" else frappe.get_meta(RULE).get_label(f)) + " (Allocation Rules)"

		fields = ("name", "source_cost_center", "target_cost_center", "allocation_percentage")
		old = [label(f) for f in (*fields, "remarks")]

		def old_file(doc):  # made before scopes existed; only the remark is new
			rules = [[*(r.get(f) for f in fields), "approved"] for r in doc.allocation_rules]
			return [["ID", *old], *([UNI if i == 0 else "", *r] for i, r in enumerate(rules))]

		self.configure(shares("Hub", ta.ALL))
		saved = frappe.get_doc(MAP, UNI)
		# a file made before scopes existed: same rules, same hash
		_imp, log = self.run_import(MAP, old_file(saved))
		self.assertTrue(all(entry.success for entry in log), log)
		self.assertEqual(frappe.db.get_value(MAP, UNI, "config_hash"), saved.config_hash)
		# the same old file over scoped rules never widens them to all accounts
		scoped = self.configure(shares(scope=ta.LINES, line="SALARIES"))
		_imp, log = self.run_import(MAP, old_file(scoped))
		self.assertTrue(all(entry.success for entry in log), log)
		now = frappe.get_doc(MAP, UNI)
		self.assertEqual(
			{(r.allocation_scope, r.report_line, r.remarks) for r in now.allocation_rules},
			{(ta.LINES, "SALARIES", "approved")},
		)
		self.assertEqual(now.config_hash, scoped.config_hash)
		# a new file sets scopes and lines by their labels; nothing else of the mapping changes
		header = ["ID", *old[1:4], label("allocation_scope"), label("report_line")]
		new = [(c("Lab"), c(t), p, ta.EXPENSES, "") for t, p in FACULTIES.items()]
		file = [header, *([UNI if i == 0 else "", *r] for i, r in enumerate(new))]
		importer, log = self.run_import(MAP, file)
		self.assertFalse([x for x in importer.import_file.header.columns if x.skip_import])
		self.assertTrue(all(entry.success for entry in log), log)
		doc = frappe.get_doc(MAP, UNI)
		self.assertEqual({r.allocation_scope for r in doc.allocation_rules}, {ta.EXPENSES})
		self.assertEqual([r.name for r in doc.rules], [r.name for r in saved.rules])
		self.assertEqual([r.name for r in doc.reporting_columns], [r.name for r in now.reporting_columns])
		self.assertAlmostEqual(self.pl().at(RETAINED), 300000)
		# the preview reports a bad line and saves nothing
		bad = [header, [UNI, c("Lab"), c("Pharmacy"), 100, ta.LINES, "ADMIN_SALARIES"]]
		result = import_guard.preview(self.importer(MAP, bad).data_import.name)[0]
		self.assertIn("is not a Mapped line", " ".join(result.errors))
		self.assertEqual(frappe.db.get_value(MAP, UNI, "config_hash"), doc.config_hash)
