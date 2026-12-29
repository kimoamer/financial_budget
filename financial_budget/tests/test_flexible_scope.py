"""Advanced P&L flexible reporting scope: several companies, business units and cost centers.

Data (all posted by submitted Journal Entries, rolled back), fiscal year 2026-07-01..2027-06-30:

FS Foods (FSF): BU A {BU A Sales, BU A Production, BU A Operations}, BU B {BU B Sales, BU B Production},
                Shared Services
  2026-08-10  Sales 1,000 @ BU A Sales; Sales 500 @ BU B Sales; COGS 300 @ BU A Production;
              COGS 200 @ BU B Production; Salary 100 @ BU A Operations; Marketing 80 @ Shared Services
  2026-09-05  Sales 200 @ BU A Sales
  2025-08-10  Sales 800 @ BU A Sales (last year)
  Budgets 2026-2027: Sales 1,200 @ BU A Sales (Jul-Aug 200); COGS 1,200 @ BU A, a parent (Jul-Aug 200)
FS Tex (FST): Tex Sales, Tex Production
  2026-08-10  Sales 700 @ Tex Sales; COGS 250 @ Tex Production; Salary 60 @ Tex Sales (not mapped)
  Budget: Sales 2,400 @ Tex Sales (Jul-Aug 400)
FS Health (FSH): Health Sales, Health Production; its Sales is mapped to Export Sales; no budget
  2026-08-10  Sales 300 @ Health Sales; COGS 120 @ Health Production

Hand-computed for Jul-Aug 2026 (YTD, month 2), scope FSF BU A + BU B, FST whole, FSH Production:
  Local Sales 1,000 + 500 + 700 = 2,200   Manufacturing Overheads 300 + 200 + 250 + 120 = 870
  G&A 100   Unclassified expense 60   Net Profit 2,200 - 870 - 100 - 60 = 1,170
  Gross Profit 1,330, gross margin 1,330 / 2,200 = 60.4545 %
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import income_statement, scope
from financial_budget.financial_budget.budget_reader import COVERED_BY_PARENT
from financial_budget.financial_budget.report.advanced_profit_and_loss import (
	advanced_profit_and_loss as report,
)
from financial_budget.tests import fixtures as fx
from financial_budget.tests.test_advanced_statements import mapping

FOODS, TEX, HEALTH, DOLLAR, CAL = "FS Foods", "FS Tex", "FS Health", "FS Dollar", "FS Calendar"
ABBR = {FOODS: "FSF", TEX: "FST", HEALTH: "FSH", DOLLAR: "FSD", CAL: "FSC"}
TREE = {
	FOODS: [
		("BU A", None, 1),
		("BU A Sales", "BU A", 0),
		("BU A Production", "BU A", 0),
		("BU A Operations", "BU A", 0),
		("BU B", None, 1),
		("BU B Sales", "BU B", 0),
		("BU B Production", "BU B", 0),
		("Shared Services", None, 0),
	],
	TEX: [("Tex Sales", None, 0), ("Tex Production", None, 0)],
	HEALTH: [("Health Sales", None, 0), ("Health Production", None, 0)],
	DOLLAR: [("Dollar Sales", None, 0)],
	CAL: [("Cal Sales", None, 0)],
}
USER = "fs-scope-restricted@example.com"


def n(name, company):
	"""Account or cost center name in a company."""
	return f"{name} - {ABBR[company]}"


def setup_company(company, currency="EGP"):
	if not frappe.db.exists("Company", company):
		frappe.get_doc(
			doctype="Company",
			company_name=company,
			abbr=ABBR[company],
			default_currency=currency,
			country="Egypt",  # a new country runs ERPNext regional setup, whose DDL would commit the test
			create_chart_of_accounts_based_on="Standard Template",
			chart_of_accounts="Standard",
		).insert()
	root = fx.main_cc(company)
	root = frappe.db.get_value("Cost Center", root, "parent_cost_center") or root
	for name, parent, is_group in TREE[company]:
		if not frappe.db.exists("Cost Center", n(name, company)):
			frappe.get_doc(
				doctype="Cost Center",
				cost_center_name=name,
				parent_cost_center=n(parent, company) if parent else root,
				company=company,
				is_group=is_group,
			).insert()


def post(company, date, rows):
	"""rows: [(account, cost center, profit contribution)]; the bank side balances the entry."""
	lines = []
	for account, cc, amount in rows:
		debit, credit = (0, amount) if amount > 0 else (-amount, 0)
		lines.append((n(account, company), debit, credit, {"cost_center": n(cc, company)}))
	net = sum(r[2] for r in rows)
	lines.append((n("Cash", company), net if net > 0 else 0, -net if net < 0 else 0))
	return fx.journal(date, lines, company)


def rules(company, sales_line="REV_LOCAL", salary=True):
	out = [
		(n("Sales", company), None, sales_line, None),
		(n("Cost of Goods Sold", company), None, "COGS_MFG", None),
		(n("Marketing Expenses", company), None, "OPEX_SELL", None),
	]
	if salary:
		out.append((n("Salary", company), None, "OPEX_ADMIN", None))
	return out


def entry(company, cost_centers=None, unassigned=0):
	e = {"company": company}
	if cost_centers is not None:
		e.update(cost_centers=[n(c, company) for c in cost_centers], unassigned=unassigned)
	return e


class TestFlexibleScope(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.set_settings(enabled=1, enable_profit_and_loss=1)
		for company in (FOODS, TEX, HEALTH):
			setup_company(company)
			fx._fiscal_years(company)
		post(
			FOODS,
			"2026-08-10",
			[
				("Sales", "BU A Sales", 1000),
				("Sales", "BU B Sales", 500),
				("Cost of Goods Sold", "BU A Production", -300),
				("Cost of Goods Sold", "BU B Production", -200),
				("Salary", "BU A Operations", -100),
				("Marketing Expenses", "Shared Services", -80),
			],
		)
		post(FOODS, "2026-09-05", [("Sales", "BU A Sales", 200)])
		post(FOODS, "2025-08-10", [("Sales", "BU A Sales", 800)])
		post(
			TEX,
			"2026-08-10",
			[
				("Sales", "Tex Sales", 700),
				("Cost of Goods Sold", "Tex Production", -250),
				("Salary", "Tex Sales", -60),
			],
		)
		post(
			HEALTH,
			"2026-08-10",
			[("Sales", "Health Sales", 300), ("Cost of Goods Sold", "Health Production", -120)],
		)
		fx.budget([(n("Sales", FOODS), 1200)], cost_center=n("BU A Sales", FOODS), company=FOODS)
		fx.budget([(n("Cost of Goods Sold", FOODS), 1200)], cost_center=n("BU A", FOODS), company=FOODS)
		fx.budget([(n("Sales", TEX), 2400)], cost_center=n("Tex Sales", TEX), company=TEX)
		mapping("Deterministic", "Normalized", rules(FOODS), company=FOODS)
		mapping("Deterministic", "Normalized", rules(TEX, salary=False), company=TEX)
		mapping("Deterministic", "Normalized", rules(HEALTH, sales_line="REV_EXPORT"), company=HEALTH)

	def setUp(self):
		frappe.db.savepoint("fs_scope")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="fs_scope")  # tests post their own extra data

	def run_pl(self, entries, **kw):
		f = dict(
			fiscal_year=fx.FY,
			month=2,
			view="YTD",
			show_plan=1,
			show_last_year=1,
			show_detail=1,
			check_native=1,
		)
		f.update(kw, scope=frappe.as_json(entries))
		rows, summary, notes, _ctx, groups = income_statement.build(f)
		return frappe._dict(
			rows=rows,
			lines={r.line_code: r for r in rows if r.row_kind != "detail" and r.row_kind != "disclosure"},
			details=[r for r in rows if r.row_kind == "detail"],
			summary=summary,
			notes=notes,
			groups=[label for _k, label in groups],
		)

	def col(self, result, label, code, measure="actual"):
		return result.lines[code].get(f"g{result.groups.index(label)}_{measure}")

	def gl_net(self, company, cost_centers=None, from_date="2026-07-01", to_date="2026-08-31"):
		"""Independent expectation: credit - debit of P&L accounts straight from the GL."""
		cond, values = "", [company, from_date, to_date]
		if cost_centers is not None:
			cond = " and g.cost_center in %s"
			values.append(tuple(n(c, company) for c in cost_centers))
		return flt(
			frappe.db.sql(
				f"""select sum(g.credit - g.debit) from `tabGL Entry` g join `tabAccount` a on a.name = g.account
				where g.company = %s and g.posting_date between %s and %s and g.is_cancelled = 0
				and a.root_type in ('Income', 'Expense'){cond}""",
				values,
			)[0][0]
		)

	# 4, 5, 6, 7, 10, 14: several companies, whole + parts, exclusions, mappings, totals and ratios
	def test_combined_scope_matches_hand_figures_gl_and_single_reports(self):
		entries = [entry(FOODS, ["BU A", "BU B"]), entry(TEX), entry(HEALTH, ["Health Production"])]
		r = self.run_pl(entries)
		self.assertEqual(r.lines["REV_LOCAL"].actual, 2200)
		self.assertEqual(r.lines["REV_EXPORT"].actual, 0)  # Health Sales is outside the scope
		self.assertEqual(r.lines["COGS_MFG"].actual, 870)
		self.assertEqual(r.lines["OPEX_ADMIN"].actual, 100)
		self.assertEqual(r.lines["OPEX_SELL"].actual, 0)  # Shared Services excluded
		self.assertEqual(r.lines["UNCL_EXPENSE"].actual, 60)  # Tex Salary is not mapped: shown, not dropped
		self.assertEqual(r.lines["NET_PROFIT"].actual, 1170)
		self.assertAlmostEqual(r.lines["GP"].actual_pct, 1330 / 2200 * 100, places=6)
		self.assertEqual(r.summary.classification, "Incomplete")
		self.assertEqual(r.summary.actual_match, "Matched")
		gl = (
			self.gl_net(
				FOODS, ["BU A Sales", "BU A Production", "BU A Operations", "BU B Sales", "BU B Production"]
			)
			+ self.gl_net(TEX)
			+ self.gl_net(HEALTH, ["Health Production"])
		)
		self.assertAlmostEqual(r.lines["NET_PROFIT"].actual, gl)
		single = sum(
			self.run_pl([e]).lines["NET_PROFIT"].actual
			for e in (entry(FOODS, ["BU A", "BU B"]), entry(TEX), entry(HEALTH, ["Health Production"]))
		)
		self.assertAlmostEqual(r.lines["NET_PROFIT"].actual, single)
		message = report._message(r.summary, r.notes, "EGP")
		self.assertIn("Combined, not consolidated", message)
		self.assertTrue(message.startswith("<details><summary>"))  # folded until opened
		self.assertNotIn("Consolidated", r.summary.scope)

	# 1, 2, 3, 8: business units with Sales/Production/Operations, a shared account, shared services
	def test_by_business_unit(self):
		r = self.run_pl([entry(FOODS)], group_by="Business Unit")
		bu_a, bu_b, shared = n("BU A", FOODS), n("BU B", FOODS), n("Shared Services", FOODS)
		self.assertEqual(r.groups, [bu_a, bu_b, shared])
		self.assertEqual(self.col(r, bu_a, "REV_LOCAL"), 1000)  # one Sales account split by cost center
		self.assertEqual(self.col(r, bu_b, "REV_LOCAL"), 500)
		self.assertEqual(self.col(r, bu_a, "NET_PROFIT"), 600)
		self.assertEqual(self.col(r, bu_b, "NET_PROFIT"), 300)
		self.assertEqual(self.col(r, shared, "OPEX_SELL"), 80)  # shown on its own, never spread over BUs
		self.assertEqual(self.col(r, shared, "NET_PROFIT"), -80)
		self.assertEqual(r.lines["NET_PROFIT"].actual, 820)
		self.assertAlmostEqual(r.lines["NET_PROFIT"].actual, self.gl_net(FOODS))
		# ratios from each group's own totals
		self.assertAlmostEqual(self.col(r, bu_a, "GP", "actual_pct"), 700 / 1000 * 100)
		self.assertAlmostEqual(self.col(r, bu_b, "GP", "actual_pct"), 300 / 500 * 100)
		# growth: BU A sales 1,000 against 800 last year
		self.assertEqual(self.col(r, bu_a, "REV_LOCAL", "last_year"), 800)
		self.assertAlmostEqual(self.col(r, bu_a, "REV_LOCAL", "growth_pct"), 25.0)
		cols = [
			c["fieldname"] for c in report.get_columns([(None, bu_a)], {"show_plan": 1, "show_last_year": 1})
		]
		self.assertIn("g0_growth_pct", cols)
		self.assertNotIn(
			"g0_plan", [c["fieldname"] for c in report.get_columns([(None, bu_a)], {"show_plan": 0})]
		)
		# the browser leaves an unchecked box out of the filters: absent means off
		self.assertNotIn("g0_plan", [c["fieldname"] for c in report.get_columns([(None, bu_a)], {})])
		unchecked = self.run_pl([entry(FOODS)], show_plan=None, check_native=None)
		self.assertIsNone(unchecked.lines["NET_PROFIT"].plan)
		self.assertEqual(unchecked.summary.plan_coverage, "Not requested")
		self.assertIsNone(unchecked.summary.actual_match)  # no ERPNext P&L check

	def test_by_cost_center_and_display_level(self):
		r = self.run_pl([entry(FOODS, ["BU A"])], group_by="Cost Center")
		self.assertEqual(
			r.groups,
			[
				n("BU A", FOODS) + " (direct)",
				n("BU A Sales", FOODS),
				n("BU A Production", FOODS),
				n("BU A Operations", FOODS),
			],
		)
		self.assertEqual(self.col(r, n("BU A Sales", FOODS), "REV_LOCAL"), 1000)
		# the parent's own budget stays on the parent: never spread to its children
		self.assertEqual(self.col(r, n("BU A", FOODS) + " (direct)", "COGS_MFG", "plan"), 200)
		self.assertIsNone(self.col(r, n("BU A Production", FOODS), "COGS_MFG", "plan"))
		lvl = self.run_pl([entry(FOODS)], group_by="Cost Center", cc_level=1)
		self.assertEqual(lvl.groups, [n("BU A", FOODS), n("BU B", FOODS), n("Shared Services", FOODS)])

	def test_by_company_and_by_period(self):
		entries = [entry(FOODS), entry(TEX), entry(HEALTH)]
		r = self.run_pl(entries, group_by="Company")
		self.assertEqual(r.groups, [FOODS, TEX, HEALTH])
		self.assertEqual(self.col(r, FOODS, "NET_PROFIT"), 820)
		self.assertEqual(self.col(r, TEX, "NET_PROFIT"), 390)
		self.assertEqual(self.col(r, HEALTH, "NET_PROFIT"), 180)
		self.assertEqual(self.col(r, HEALTH, "REV_EXPORT"), 300)  # its own mapping, before aggregation
		self.assertEqual(r.lines["NET_PROFIT"].actual, 1390)
		months = self.run_pl([entry(FOODS)], group_by="Period", periodicity="Monthly", month=3)
		self.assertEqual(months.groups, ["Jul 2026", "Aug 2026", "Sep 2026"])
		self.assertEqual(self.col(months, "Aug 2026", "REV_LOCAL"), 1500)
		self.assertEqual(self.col(months, "Sep 2026", "REV_LOCAL"), 200)
		self.assertEqual(self.col(months, "Aug 2026", "REV_LOCAL", "last_year"), 800)
		self.assertAlmostEqual(self.col(months, "Aug 2026", "REV_LOCAL", "plan"), 100)  # 1,200 / 12
		self.assertEqual(months.lines["REV_LOCAL"].actual, 1700)
		quarter = self.run_pl([entry(FOODS)], group_by="Period", periodicity="Quarterly", month=3)
		self.assertEqual(quarter.groups, ["Jul 2026 - Sep 2026"])
		self.assertEqual(self.col(quarter, "Jul 2026 - Sep 2026", "REV_LOCAL"), 1700)

	# parent and child selected together: counted once
	def test_parent_and_child_selected_together(self):
		both = self.run_pl([entry(FOODS, ["BU A", "BU A Sales"])], group_by="Business Unit")
		alone = self.run_pl([entry(FOODS, ["BU A"])])
		self.assertEqual(both.lines["NET_PROFIT"].actual, 600)
		self.assertEqual(both.lines["NET_PROFIT"].actual, alone.lines["NET_PROFIT"].actual)
		self.assertEqual(both.lines["COGS_MFG"].plan, alone.lines["COGS_MFG"].plan)
		self.assertTrue(any("already included" in m for m in both.notes))
		twice = self.run_pl([entry(FOODS), entry(FOODS, ["BU A Sales"])])
		self.assertEqual(twice.lines["NET_PROFIT"].actual, 820)

	# 9, 11: parent budget, Unallocated Plan, no invented allocation, company without plan
	def test_parent_budget_and_partial_plans(self):
		r = self.run_pl([entry(FOODS, ["BU A"])])
		self.assertAlmostEqual(r.lines["COGS_MFG"].plan, 200)
		disclosure = [x for x in r.rows if x.row_kind == "disclosure" and x.line_code == "COGS_MFG"]
		self.assertAlmostEqual(disclosure[0].plan, 200)
		self.assertAlmostEqual(r.lines["REV_LOCAL"].plan, 200)
		self.assertAlmostEqual(r.lines["REV_LOCAL"].variance, 800)
		child = self.run_pl([entry(FOODS, ["BU A Production"])])
		self.assertIsNone(child.lines["COGS_MFG"].plan)  # the parent's budget is not spread down
		self.assertIn(COVERED_BY_PARENT, child.summary.plan_flags)
		mixed = self.run_pl([entry(FOODS, ["BU A"]), entry(HEALTH)])
		self.assertEqual(mixed.summary.plan_coverage, "Incomplete")
		self.assertTrue(any(HEALTH in m and "no budget" in m for m in mixed.notes))
		self.assertEqual(mixed.lines["REV_TOTAL"].plan_status, "Partial Plan")

	# 12: currencies and fiscal years
	def test_currency_and_fiscal_year_blocks(self):
		setup_company(DOLLAR, "USD")
		fx._fiscal_years(DOLLAR)
		with self.assertRaisesRegex(frappe.ValidationError, "different currencies"):
			self.run_pl([entry(FOODS), entry(DOLLAR)])
		setup_company(CAL)
		frappe.get_doc(
			doctype="Fiscal Year",
			year="FS Calendar 2026",
			year_start_date="2026-01-01",
			year_end_date="2026-12-31",
			companies=[{"company": CAL}],
		).insert()
		post(CAL, "2026-08-10", [("Sales", "Cal Sales", 50)])
		mapping("Deterministic", "Normalized", rules(CAL), company=CAL)
		with self.assertRaisesRegex(frappe.ValidationError, "not comparable across different fiscal years"):
			self.run_pl([entry(FOODS), entry(CAL)])
		with self.assertRaisesRegex(frappe.ValidationError, "Dates across several months are not comparable"):
			self.run_pl([entry(FOODS), entry(CAL)], view="Month Range", from_month=1)
		month = self.run_pl([entry(FOODS), entry(CAL)], view="Month")
		self.assertEqual(month.lines["REV_LOCAL"].actual, 1550)
		self.assertEqual(month.lines["REV_LOCAL"].last_year, 800)
		self.assertTrue(any("Different fiscal years" in m for m in month.notes))

	# template compatibility: blocked with the reason, never a silent drop
	def test_incompatible_templates_are_refused(self):
		from financial_budget.financial_budget.advanced_statements import statement_template as st
		from financial_budget.financial_budget.doctype.financial_statement_template.financial_statement_template import (
			new_version,
		)

		v1 = st.seed_manufacturing().name
		v2 = frappe.get_doc("Financial Statement Template", new_version(v1, "Manufacturing v2 (test)", "2"))
		v2.lines[0].line_label = "Export Revenue"  # same codes, another version: not the same template
		v2.status = "Active"
		v2.save()
		tex = frappe.get_doc("Financial Statement Mapping", {"company": TEX})
		tex.pl_template = v2.name
		tex.save()
		with self.assertRaisesRegex(frappe.ValidationError, "different statement templates"):
			self.run_pl([entry(FOODS), entry(TEX)])
		tex.pl_template = v1  # the seeded v1 is the built-in v1 of FOODS (no P&L Template): combined
		tex.save()
		combined = self.run_pl([entry(FOODS), entry(TEX)]).lines["REV_LOCAL"].actual
		alone = [self.run_pl([entry(c)]).lines["REV_LOCAL"].actual for c in (FOODS, TEX)]
		self.assertEqual(combined, sum(alone))
		# a company without any mapping is shown as unclassified, never dropped
		frappe.delete_doc(
			"Financial Statement Mapping",
			frappe.db.get_value("Financial Statement Mapping", {"company": HEALTH}),
		)
		r = self.run_pl([entry(FOODS), entry(HEALTH)])
		self.assertEqual(r.lines["UNCL_INCOME"].actual, 300)
		self.assertEqual(r.lines["NET_PROFIT"].actual, 1000)

	# 13: restricted user, server-side
	def test_restricted_user_scope(self):
		if not frappe.db.exists("User", USER):
			frappe.get_doc(
				doctype="User",
				email=USER,
				first_name="FS Restricted",
				send_welcome_email=0,
				roles=[{"role": "Accounts User"}],
			).insert()
		for doctype, value in (("Company", FOODS), ("Cost Center", n("BU A Sales", FOODS))):
			frappe.get_doc(doctype="User Permission", user=USER, allow=doctype, for_value=value).insert()
		frappe.set_user(USER)
		r = self.run_pl([entry(FOODS)], group_by="Business Unit")
		self.assertEqual(r.lines["NET_PROFIT"].actual, 1000)  # BU A Sales only: no parent or company total
		self.assertEqual(r.groups, [n("BU A", FOODS)])
		self.assertNotIn(HEALTH, r.summary.scope)
		self.assertIsNone(r.lines["COGS_MFG"].plan)  # the parent BU A budget is not shown to this user
		for denied in ([entry(FOODS, ["BU B"])], [entry(TEX)], [entry(FOODS, ["BU A Sales"], unassigned=1)]):
			with self.assertRaises(frappe.PermissionError):
				self.run_pl(denied)
		tree = scope.get_scope_tree()
		self.assertEqual({c.name for c in tree["companies"]}, {FOODS})
		self.assertNotIn(n("BU B Sales", FOODS), {c.name for c in tree["cost_centers"]})

	def restrict(self, *perms):
		"""USER limited to FOODS and to the given (cost center, applicable_for, hide_descendants)."""
		if not frappe.db.exists("User", USER):
			frappe.get_doc(
				doctype="User",
				email=USER,
				first_name="FS Restricted",
				send_welcome_email=0,
				roles=[{"role": "Accounts User"}],
			).insert()
		frappe.get_doc("User", USER).add_roles("Accounts Manager")  # Budget is readable by this role only
		frappe.get_doc(doctype="User Permission", user=USER, allow="Company", for_value=FOODS).insert()
		for cc, applicable_for, hide in perms:
			frappe.get_doc(
				doctype="User Permission",
				user=USER,
				allow="Cost Center",
				for_value=cc,
				applicable_for=applicable_for,
				apply_to_all_doctypes=0 if applicable_for else 1,
				hide_descendants=hide,
			).insert()
		frappe.set_user(USER)

	# review: a permission that hides descendants must not open them through the selected parent
	def test_hidden_descendants_stay_hidden(self):
		self.restrict((n("BU A", FOODS), None, 1))
		r = self.run_pl([entry(FOODS, ["BU A"])])
		self.assertIsNone(r.lines["REV_LOCAL"].plan)  # the BU A Sales budget sits below BU A: hidden
		self.assertAlmostEqual(r.lines["COGS_MFG"].plan, 200)  # the budget on BU A itself
		self.assertEqual(r.lines["NET_PROFIT"].actual, 0)
		self.assertEqual({d.cost_center for d in r.details}, {n("BU A", FOODS)})
		self.assertIsNone(r.summary.actual_match)  # ERPNext would add the hidden children: not run

	# review: a cost center allowed for Budget only does not open its GL, and the reverse
	def test_permissions_of_each_source_apply_together(self):
		self.restrict((n("BU A Sales", FOODS), None, 0), (n("BU B Sales", FOODS), "Budget", 0))
		with self.assertRaises(frappe.PermissionError):
			self.run_pl([entry(FOODS, ["BU B Sales"])])
		r = self.run_pl([entry(FOODS)])
		self.assertEqual(r.lines["NET_PROFIT"].actual, 1000)
		self.assertNotIn(n("BU B Sales", FOODS), {d.cost_center for d in r.details})

	# review: an empty permitted scope is refused, never read as the whole company
	def test_empty_permitted_scope_is_refused(self):
		self.restrict((n("Tex Sales", TEX), None, 0))
		with self.assertRaises(frappe.PermissionError):
			self.run_pl([entry(FOODS)])
		frappe.set_user("Administrator")
		with self.assertRaisesRegex(frappe.ValidationError, "at least one cost center"):
			self.run_pl([{"company": FOODS, "cost_centers": [], "unassigned": 0}])

	# review: the plan is read from Budget directly, so it needs read permission on Budget
	def test_no_plan_without_read_permission_on_budget(self):
		real = frappe.has_permission
		with patch.object(
			frappe,
			"has_permission",
			lambda doctype, *a, **kw: doctype != "Budget" and real(doctype, *a, **kw),
		):
			r = self.run_pl([entry(FOODS)])
		self.assertIsNone(r.lines["REV_LOCAL"].plan)
		self.assertEqual(r.summary.plan_coverage, "Not requested")
		self.assertTrue(any("read permission on Budget" in m for m in r.notes))
		self.assertEqual(r.lines["NET_PROFIT"].actual, 820)

	# review: plan coverage per account AND cost center, not per account
	def test_plan_coverage_per_cost_center(self):
		r = self.run_pl([entry(FOODS, ["BU A", "BU B"])])
		status = {(d.account, d.cost_center): d.plan_status for d in r.details}
		sales, cogs = n("Sales", FOODS), n("Cost of Goods Sold", FOODS)
		self.assertEqual(status[(sales, n("BU A Sales", FOODS))], "Planned")
		self.assertEqual(status[(sales, n("BU B Sales", FOODS))], "No Plan")  # same account, no budget
		self.assertEqual(status[(cogs, n("BU A Production", FOODS))], "Planned")  # held on its parent
		self.assertEqual(status[(cogs, n("BU B Production", FOODS))], "No Plan")
		self.assertEqual(r.lines["REV_LOCAL"].plan_status, "Partial Plan")
		self.assertAlmostEqual(r.lines["REV_LOCAL"].plan, 200)  # the known plan only, never invented
		self.assertEqual(r.summary.plan_coverage, "Incomplete")
		alone = self.run_pl([entry(FOODS, ["BU A Sales"])])
		self.assertEqual(alone.lines["REV_LOCAL"].plan_status, "Planned")

	# review: every column follows its checkbox (an unticked box is absent from the filters)
	def test_columns_follow_their_checkboxes(self):
		fields = lambda f: {c["fieldname"] for c in report.get_columns([], f)}  # noqa: E731
		hidden = fields({})
		for name in (
			"plan",
			"variance",
			"favourable",
			"plan_status",
			"last_year",
			"growth_pct",
			"ratio_base",
		):
			self.assertNotIn(name, hidden)
		self.assertIn("actual", hidden)
		shown = fields({"show_plan": 1, "show_last_year": 1, "show_ratios": 1})
		self.assertTrue({"plan", "variance", "last_year", "growth_pct", "plan_pct", "ly_pct"} <= shown)
		self.assertNotIn("plan_pct", fields({"show_ratios": 1}))

	def company_user(self, *perms, roles=("Accounts User", "Accounts Manager")):
		"""USER with `roles` and the given (doctype, for_value, applicable_for) user permissions."""
		if not frappe.db.exists("User", USER):
			frappe.get_doc(
				doctype="User", email=USER, first_name="FS Restricted", send_welcome_email=0
			).insert()
		user = frappe.get_doc("User", USER)
		user.remove_roles(*[r.role for r in user.roles])
		user.add_roles(*roles)
		for allow, value, applicable_for in perms:
			frappe.get_doc(
				doctype="User Permission",
				user=USER,
				allow=allow,
				for_value=value,
				applicable_for=applicable_for,
				apply_to_all_doctypes=0 if applicable_for else 1,
			).insert()
		frappe.set_user(USER)

	def pl_paths(self, company):
		"""The Advanced P&L of `company` through the report API, Prepared Report and CSV export."""
		from frappe.desk.query_report import generate_report_result, run

		from financial_budget.tests.export_compat import _export_query

		f = dict(company=company, fiscal_year=fx.FY, month=2, view="YTD", show_plan=1, check_native=1)
		out = [run("Advanced Profit and Loss", filters=frappe.as_json(f), ignore_prepared_report=True)]
		out.append(
			generate_report_result(frappe.get_doc("Report", "Advanced Profit and Loss"), filters=dict(f))
		)
		params = frappe._dict(
			report_name="Advanced Profit and Loss",
			file_format_type="CSV",
			filters=dict(f),
			visible_idx=[],
			include_indentation=0,
		)
		csv = _export_query(params, {"delimiter": ",", "quoting": 2}, populate_response=False)[2].decode()
		return out, csv

	# review: a Company restriction that applies to Budget only still limits the direct Budget read
	def test_company_restriction_for_budget_only(self):
		self.company_user(("Company", FOODS, "Budget"))
		(api, prepared), csv = self.pl_paths(TEX)  # the Company document of TEX is still readable
		for result in (api, prepared):
			rows = {r.get("line_code"): r for r in result["result"] if isinstance(r, dict)}
			self.assertEqual(rows["REV_LOCAL"]["actual"], 700)  # GL of TEX is not restricted
			self.assertIsNone(rows["REV_LOCAL"].get("plan"))  # its Budget is
		self.assertIn("Plan is hidden", csv + "".join(str(m) for m in api.get("message") or []))
		self.assertNotIn("400", csv)  # the TEX Sales plan for July-August
		mine = self.run_pl([entry(FOODS)])  # the allowed company keeps its whole-company plan
		self.assertAlmostEqual(mine.lines["REV_LOCAL"].plan, 200)

	# review: a Company restriction that applies to GL Entry only refuses another company's figures
	def test_company_restriction_for_gl_only(self):
		from financial_budget.financial_budget.advanced_statements import balance_sheet
		from financial_budget.financial_budget.report.financial_statement_policy_impact import (
			financial_statement_policy_impact as impact,
		)

		self.company_user(("Company", FOODS, "GL Entry"))
		with self.assertRaises(frappe.PermissionError):
			self.pl_paths(TEX)
		from frappe.desk.query_report import generate_report_result

		for name in ("Advanced Profit and Loss", "Advanced Balance Sheet"):
			with self.assertRaises(frappe.PermissionError):
				generate_report_result(
					frappe.get_doc("Report", name),
					filters=dict(company=TEX, fiscal_year=fx.FY, month=2, date="2026-08-31"),
				)
		with self.assertRaises(frappe.PermissionError):
			balance_sheet.build(dict(company=TEX, date="2026-08-31"))
		with self.assertRaises(frappe.PermissionError):
			impact.execute(dict(company=TEX, fiscal_year=fx.FY))
		self.assertEqual(self.run_pl([entry(FOODS)]).lines["NET_PROFIT"].actual, 820)

	# review: document-level and creator-only restrictions on Budget hide the plan
	def test_document_and_owner_restrictions_on_budget(self):
		budget = frappe.db.get_value(
			"Budget", {"company": FOODS, "cost_center": n("BU A Sales", FOODS), "docstatus": 1}
		)
		self.company_user(("Budget", budget, None))
		with self.assertRaises(frappe.PermissionError):  # refused outright: no figure at all
			self.run_pl([entry(FOODS)])
		frappe.set_user("Administrator")
		frappe.db.delete("User Permission", {"user": USER})
		role = "FS Budget Creator Reader"
		if not frappe.db.exists("Role", role):
			frappe.get_doc(doctype="Role", role_name=role, desk_access=1).insert()
		from frappe.permissions import add_permission, update_permission_property

		add_permission("Budget", role, 0)
		update_permission_property("Budget", role, 0, "if_owner", 1)
		try:
			self.company_user(roles=("Accounts User", role))
			r = self.run_pl([entry(FOODS)])
			self.assertIsNone(r.lines["REV_LOCAL"].plan)
			self.assertTrue(any("only by its creator" in m for m in r.notes))
		finally:
			frappe.set_user("Administrator")
			frappe.clear_cache(doctype="Budget")

	# the report tree: a total sums the lines above it and never folds the rows below
	def test_totals_are_never_tree_parents(self):
		fx.assert_tree(self, self.run_pl([entry(FOODS)]).rows)  # show_detail on

	# 15: drill-down rows stay inside the scope and add up to the totals; export columns follow the view
	def test_detail_rows_and_report_output_match_the_scope(self):
		entries = [entry(FOODS, ["BU A"]), entry(HEALTH, ["Health Production"])]
		r = self.run_pl(entries)
		self.assertTrue(r.details)
		allowed = {n(c, FOODS) for c in ("BU A", "BU A Sales", "BU A Production", "BU A Operations")} | {
			n("Health Production", HEALTH)
		}
		self.assertTrue({d.cost_center for d in r.details} <= allowed)
		self.assertEqual({d.company for d in r.details}, {FOODS, HEALTH})
		self.assertAlmostEqual(
			sum(d.actual * (1 if d.line_code.startswith("REV") else -1) for d in r.details),
			r.lines["NET_PROFIT"].actual,
		)
		cols, _rows, message, _chart, summary = report.execute(
			frappe._dict(
				company=FOODS,
				fiscal_year=fx.FY,
				month=2,
				view="YTD",
				group_by="Company",
				scope=frappe.as_json(entries),
				check_native=1,
			)
		)
		self.assertEqual([c["fieldname"] for c in cols][:2], ["line", "g0_actual"])
		self.assertIn(f"{FOODS}: Actual", [c["label"] for c in cols])
		self.assertIn("Scope: ", message)
		self.assertEqual(summary[0]["value"], "Matched")

	def test_unassigned_and_direct_rules(self):
		"""ERPNext refuses P&L entries without a cost center and postings on group cost centers, so
		these rows only come from imported history: the rules are checked without planting GL rows."""
		s = scope.resolve(frappe._dict(scope=frappe.as_json([entry(FOODS)])))[0]
		self.assertTrue(s.includes(None))
		part = scope.resolve(frappe._dict(scope=frappe.as_json([entry(FOODS, ["BU A"])])))[0]
		self.assertFalse(part.includes(None))
		self.assertFalse(part.includes(n("BU B Sales", FOODS)))
		labels = {}
		group = income_statement._grouper("Business Unit", s, 0, False, 0, labels, [])
		self.assertEqual(group(None, 0), (FOODS, scope.UNASSIGNED))
		self.assertEqual(labels[(FOODS, scope.UNASSIGNED)][1], "Unassigned Cost Center")
		root = s.tree.root
		self.assertEqual(group(root, 0), (FOODS, root, "direct"))
		self.assertEqual(group(n("BU A Sales", FOODS), 0), (FOODS, n("BU A", FOODS)))
		with_unassigned = scope.resolve(
			frappe._dict(scope=frappe.as_json([entry(FOODS, ["BU A"], unassigned=1)]))
		)[0]
		self.assertTrue(with_unassigned.includes(None))

	# Cost Center Allocation is applied by ERPNext when posting: the report reads it once
	def test_cost_center_allocation_is_counted_once(self):
		frappe.get_doc(
			doctype="Cost Center",
			cost_center_name="Tex Shared",
			parent_cost_center=frappe.db.get_value("Cost Center", n("Tex Sales", TEX), "parent_cost_center"),
			company=TEX,
		).insert()
		frappe.get_doc(
			doctype="Cost Center Allocation",
			main_cost_center=n("Tex Shared", TEX),
			company=TEX,
			valid_from="2026-07-01",
			allocation_percentages=[
				{"cost_center": n("Tex Sales", TEX), "percentage": 60},
				{"cost_center": n("Tex Production", TEX), "percentage": 40},
			],
		).submit()
		post(TEX, "2026-08-20", [("Marketing Expenses", "Tex Shared", -100)])
		r = self.run_pl([entry(TEX)], group_by="Cost Center")
		self.assertEqual(r.lines["OPEX_SELL"].actual, 100)
		self.assertEqual(self.col(r, n("Tex Sales", TEX), "OPEX_SELL"), 60)
		self.assertEqual(self.col(r, n("Tex Production", TEX), "OPEX_SELL"), 40)
		self.assertNotIn(n("Tex Shared", TEX), r.groups)
		self.assertAlmostEqual(r.lines["NET_PROFIT"].actual, self.gl_net(TEX))
