"""Advanced statements: mapping precedence, deterministic sign policy, normalized overlap,
company-scoped activation, Advanced P&L / Balance Sheet against ERPNext, impact preview, permissions.

Actuals come only from submitted Journal Entries (normal posting); everything is rolled back."""

from unittest.mock import patch

import frappe
from erpnext.accounts.report.profit_and_loss_statement import profit_and_loss_statement as pl
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import balance_sheet, income_statement
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements.mapping import (
	CONFLICT,
	MAPPED,
	UNMAPPED,
	Mapping,
	get_mapping_doc,
)
from financial_budget.financial_budget.advanced_statements.sign_policy import Resolver
from financial_budget.financial_budget.budget_reader import (
	COUNTED,
	COVERED_BY_PARENT,
	get_budget_rows,
	get_budget_segments,
)
from financial_budget.tests import fixtures as fx
from financial_budget.tests.fixtures import acc

OPS, OPS_A, OPS_B = (f"{n} - {fx.ABBR}" for n in ("FB Ops", "FB Ops A", "FB Ops B"))
KEY = "jun_2027"


def cc(name):
	return {"cost_center": name}


def mapping(sign="Legacy", overlap="Legacy", rules=None, note="impact reviewed", company=None):
	rules = (
		rules
		if rules is not None
		else [
			(acc("FB Sales"), None, "REV_LOCAL", None),
			(acc("FB Scholarships"), None, "REV_DISCOUNT", "Contra"),
			(acc("FB Operating Expenses"), None, "OPEX_ADMIN", None),
			(acc("FB Salaries"), OPS_A, "COGS_MFG", None),
			(acc("FB Cash"), None, "BS_CASH", None),
			(acc("FB Equipment"), None, "BS_FIXED", None),
			(acc("FB Acc Depreciation"), None, "BS_FIXED", None),
			(acc("FB Debtors"), None, "BS_DEBTORS", None),
			(acc("FB Creditors"), None, "BS_CREDITORS", None),
			(acc("FB Loan"), None, "BS_LOANS", None),
			(acc("FB Capital"), None, "BS_CAPITAL", None),
		]
	)
	doc = frappe.get_doc(
		doctype="Financial Statement Mapping",
		company=company or fx.COMPANY,
		template="Manufacturing v1",
		sign_policy_mode=sign,
		overlap_policy_mode=overlap,
		policy_review_note=note,
		rules=[
			{"account": a, "cost_center": c, "report_line": line, "sign_policy": s} for a, c, line, s in rules
		],
	)
	doc.insert()
	return doc


class TestAdvancedStatements(fx.BudgetTestCase, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.setup_company()
		fx.set_settings(
			enabled=1, enable_profit_and_loss=1, enable_balance_sheet=1, display_zero_budget_accounts=0
		)
		frappe.get_doc(
			doctype="Account",
			account_name="FB Scholarships",
			parent_account=acc("FB Operating Income"),
			company=fx.COMPANY,
			is_group=0,
		).insert()
		cash = acc("FB Cash")
		fx.journal("2026-07-01", [(cash, 1000, 0), (acc("FB Capital"), 0, 1000)])
		fx.journal("2026-07-10", [(cash, 2000, 0), (acc("FB Sales"), 0, 2000, cc(OPS_A))])
		fx.journal("2026-07-12", [(cash, 300, 0), (acc("FB Services"), 0, 300, cc(OPS_B))])
		fx.journal("2026-07-15", [(acc("FB Rent"), 250, 0, cc(OPS_B)), (cash, 0, 250)])
		fx.journal(
			"2026-07-20",
			[
				(acc("FB Salaries"), 400, 0, cc(OPS_A)),
				(acc("FB Salaries"), 100, 0, cc(OPS_B)),
				(cash, 0, 500),
			],
		)
		fx.journal("2026-08-01", [(acc("FB Equipment"), 3000, 0), (cash, 0, 1000), (acc("FB Loan"), 0, 2000)])
		fx.journal(
			"2025-09-01", [(cash, 700, 0), (acc("FB Sales"), 0, 700, cc(OPS_A))]
		)  # previous fiscal year

	# ---- mapper ---------------------------------------------------------------------------
	def test_mapping_precedence(self):
		m = Mapping(fx.COMPANY, doc=mapping())
		self.assertEqual(m.resolve(acc("FB Salaries"), OPS_A).code, "COGS_MFG")  # account + CC rule wins
		self.assertEqual(m.resolve(acc("FB Salaries"), OPS_B).code, "OPEX_ADMIN")  # group rule, no CC
		self.assertEqual(
			m.resolve(acc("FB Salaries"), None).code, "OPEX_ADMIN"
		)  # no CC never matches a CC rule
		self.assertEqual(m.resolve(acc("FB Rent"), OPS_A).code, "OPEX_ADMIN")  # inherited from the group
		services = m.resolve(acc("FB Services"), OPS_B)
		self.assertEqual((services.code, services.status), ("UNCL_INCOME", UNMAPPED))
		sales = m.resolve(acc("FB Sales"), OPS_A)
		self.assertEqual(sales.status, MAPPED)

	def test_mapping_cc_rule_on_parent_cost_center_covers_children(self):
		m = Mapping(
			fx.COMPANY,
			rules=[
				{"account": acc("FB Operating Expenses"), "report_line": "OPEX_ADMIN"},
				{"account": acc("FB Operating Expenses"), "cost_center": OPS, "report_line": "OPEX_SELL"},
				{"account": acc("FB Rent"), "report_line": "COGS_MFG"},
			],
		)
		# account specificity first: the leaf rule beats a group rule even with a matching CC
		self.assertEqual(m.resolve(acc("FB Rent"), OPS_A).code, "COGS_MFG")
		self.assertEqual(m.resolve(acc("FB Salaries"), OPS_A).code, "OPEX_SELL")
		self.assertEqual(m.resolve(acc("FB Salaries"), None).code, "OPEX_ADMIN")

	def test_equal_rank_different_lines_is_conflict(self):
		m = Mapping(
			fx.COMPANY,
			rules=[
				{"idx": 1, "account": acc("FB Rent"), "report_line": "OPEX_ADMIN"},
				{"idx": 2, "account": acc("FB Rent"), "report_line": "OPEX_SELL"},
			],
		)
		res = m.resolve(acc("FB Rent"))
		self.assertEqual((res.status, res.code, res.conflict), (CONFLICT, "UNCL_EXPENSE", [1, 2]))

	def test_mapping_validation(self):
		bad = [
			[(acc("FB Sales"), None, "OPEX_ADMIN", None)],  # Income in an expense line
			[(acc("FB Cash"), OPS_A, "BS_CASH", None)],  # CC on a balance sheet line
			[(acc("FB Cash"), None, "BS_CASH", "Contra")],  # sign on a balance sheet line
			[(acc("FB Sales"), None, "REV_TOTAL", None)],  # a total cannot be mapped
			[(acc("FB Rent"), None, "OPEX_ADMIN", None), (acc("FB Rent"), None, "OPEX_SELL", None)],
		]
		for rules in bad:
			with self.subTest(rules=rules), self.assertRaises(frappe.ValidationError):
				mapping(rules=rules)

	def test_activation_needs_review_note_and_is_recorded(self):
		with self.assertRaises(frappe.ValidationError):
			mapping(sign="Deterministic", note="")
		doc = mapping(sign="Deterministic")
		self.assertEqual(doc.policy_changed_by, frappe.session.user)
		self.assertTrue(doc.config_hash)

	# ---- sign policy ------------------------------------------------------------------------
	def test_deterministic_sign_does_not_depend_on_actual(self):
		m = Mapping(fx.COMPANY, doc=mapping())
		r = Resolver(fx.COMPANY, mode="Deterministic", mapping=m)
		scholarships = m.accounts[acc("FB Scholarships")]
		services = m.accounts[acc("FB Services")]
		for actual in (300, 0, -300):
			self.assertTrue(r.contra(scholarships, actual))  # explicit Contra rule
			self.assertFalse(r.contra(services, actual))  # natural root sign
		legacy = Resolver(fx.COMPANY, mode="Legacy", mapping=m)
		self.assertFalse(legacy.contra(scholarships, 0))  # the defect: zero actual looked natural
		self.assertTrue(legacy.contra(services, -1))  # and a negative actual flipped a natural account
		frappe.db.set_value("Account", acc("FB Services"), "balance_must_be", "Debit")
		m2 = Mapping(fx.COMPANY, rules=[])
		self.assertTrue(
			Resolver(fx.COMPANY, mode="Deterministic", mapping=m2).contra(
				m2.accounts[acc("FB Services")], 500
			)
		)

	def test_activation_is_company_scoped_and_existing_report_follows_it(self):
		fx.budget([(acc("FB Sales"), 12000), (acc("FB Scholarships"), 600)])
		self.assertEqual(Resolver(fx.COMPANY).mode, "Legacy")  # no mapping: legacy
		income = acc("FB Operating Income")
		rows = fx.rows_by_account(fx.run(pl, fx.filters(periodicity="Yearly"))[0])
		self.assertAlmostEqual(
			rows[income]["fb_budget_" + KEY], 12600
		)  # legacy defect: zero actual looks natural
		mapping(sign="Deterministic")
		fx.setup_company("FB Test Co 2", "FBT2")
		self.assertEqual(Resolver("FB Test Co 2").mode, "Legacy")
		self.assertEqual(Resolver(fx.COMPANY).mode, "Deterministic")
		result, original = fx.run(pl, fx.filters(periodicity="Yearly"))
		fx.assert_actuals_unchanged(self, result, original)
		rows = fx.rows_by_account(result)
		self.assertAlmostEqual(rows[income]["fb_budget_" + KEY], 11400)
		self.assertEqual(frappe.db.get_value("Account", acc("FB Scholarships"), "balance_must_be") or "", "")

	def test_activation_never_changes_a_submitted_plan(self):
		from financial_budget.tests import planning_data as pdata

		fx.budget(
			[
				(acc("FB Sales"), 12000),
				(acc("FB Rent"), 2400),
				(acc("FB Depreciation"), 1200),
				(acc("FB Scholarships"), 600),
			]
		)
		bbs = fx.plan(pdata.plan_rows(cash_closing=10700))
		stored = frappe.db.get_value(
			"Budgeted Balance Sheet Period", {"parent": bbs.name}, "planned_profit_loss"
		)
		self.assertAlmostEqual(stored, 9000)  # legacy: the scholarship added to profit
		mapping(sign="Deterministic")
		self.assertAlmostEqual(
			frappe.db.get_value("Budgeted Balance Sheet Period", {"parent": bbs.name}, "planned_profit_loss"),
			stored,
		)
		from financial_budget.financial_budget.report.financial_statement_policy_impact import (
			financial_statement_policy_impact as impact,
		)

		out = impact.build(fx.COMPANY, fx.FY)
		plans = [r for r in out if r.get("reference") == bbs.name]
		self.assertEqual(len(plans), 1)
		self.assertAlmostEqual(plans[0]["new_plan"], 7800)
		signs = {r.get("reference"): r for r in out if r.get("reference_type") == "Account"}
		self.assertAlmostEqual(signs[acc("FB Scholarships")]["delta"], -1200)

	# review: a document-level restriction on Budgeted Balance Sheet limits its direct reads
	def test_document_restriction_on_budgeted_balance_sheet(self):
		from financial_budget.financial_budget.report.financial_statement_policy_impact import (
			financial_statement_policy_impact as impact,
		)
		from financial_budget.tests import planning_data as pdata

		mapping()
		fx.budget(
			[
				(acc("FB Sales"), 12000),
				(acc("FB Rent"), 2400),
				(acc("FB Depreciation"), 1200),
				(acc("FB Scholarships"), 600),
			]
		)
		bbs = fx.plan(pdata.plan_rows(cash_closing=10700))
		date = str(bbs.accounts[0].period_end_date)
		f = dict(company=fx.COMPANY, date=date, show_plan=1)
		self.assertNotEqual(balance_sheet.build(f)[1].plan_coverage, "Not requested")
		user = "fb-bbs-restricted@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(doctype="User", email=user, first_name="FB BBS", send_welcome_email=0).insert()
		frappe.get_doc("User", user).add_roles("Accounts User", "Accounts Manager")
		frappe.get_doc(
			doctype="User Permission", user=user, allow="Budgeted Balance Sheet", for_value=bbs.name
		).insert()
		frappe.set_user(user)
		try:
			_rows, summary, notes = balance_sheet.build(f)
			self.assertEqual(summary.plan_coverage, "Not requested")
			self.assertTrue(any("limited by Budgeted Balance Sheet" in m for m in notes))
			with self.assertRaises(frappe.PermissionError):
				impact.execute(dict(company=fx.COMPANY, fiscal_year=fx.FY))
		finally:
			frappe.set_user("Administrator")

	# ---- overlap ----------------------------------------------------------------------------
	def test_parent_child_budget_overlap(self):
		fx.budget([(acc("FB Rent"), 1200)], cost_center=OPS)
		fx.budget([(acc("FB Rent"), 600)], cost_center=OPS_A)
		args = (fx.COMPANY, "Cost Center", "2026-07-01", "2027-06-30")
		legacy = get_budget_segments(*args, scope=[OPS_A], overlap="Legacy")[0]
		self.assertAlmostEqual(
			sum(a for _s, _e, a in legacy[acc("FB Rent")]), 600
		)  # parent outside the filter
		normalized = get_budget_segments(*args, scope=[OPS_A], overlap="Normalized")[0]
		self.assertNotIn(acc("FB Rent"), normalized)
		rows = get_budget_rows(*args, scope=[OPS_A], overlap="Normalized")[0]
		self.assertEqual({(r.dimension, r.status) for r in rows}, {(OPS_A, COVERED_BY_PARENT)})
		self.assertEqual([r.segments for r in rows], [[]])
		# Ops B has no own budget: status only, no amount
		rows_b = get_budget_rows(*args, scope=[OPS_B], overlap="Normalized")[0]
		self.assertEqual({(r.dimension, r.status) for r in rows_b}, {(None, COVERED_BY_PARENT)})
		# whole company: both modes count only the parent, once
		for mode in ("Legacy", "Normalized"):
			whole = get_budget_rows(*args, scope=None, overlap=mode)[0]
			self.assertEqual(
				[(r.dimension, r.budget_amount) for r in whole if r.status == COUNTED], [(OPS, 1200)]
			)

	def test_sibling_budget_is_not_parent_coverage(self):
		fx.budget([(acc("FB Rent"), 600)], cost_center=OPS_B)
		rows = get_budget_rows(
			fx.COMPANY, "Cost Center", "2026-07-01", "2027-06-30", scope=[OPS_A], overlap="Normalized"
		)[0]
		self.assertEqual(rows, [])

	# ---- Advanced P&L ------------------------------------------------------------------------
	def pl(self, **kw):
		f = dict(
			company=fx.COMPANY,
			fiscal_year=fx.FY,
			month=12,
			view="YTD",
			show_plan=1,
			show_last_year=1,
			show_detail=1,
			check_native=1,
		)
		f.update(kw)
		return income_statement.build(f)[:4]

	def test_advanced_pl_matches_erpnext_and_discloses_unclassified(self):
		mapping()
		fx.budget([(acc("FB Sales"), 12000), (acc("FB Rent"), 2400)])
		rows, summary, _notes, _ctx = self.pl()
		self.assertEqual(summary.actual_match, "Matched")
		self.assertAlmostEqual(summary.detail_net, 2000 + 300 - 250 - 500)
		lines = {r.line_code: r for r in rows if r.row_kind != "detail"}
		self.assertAlmostEqual(lines["REV_LOCAL"].actual, 2000)
		self.assertAlmostEqual(lines["REV_LOCAL"].plan, 12000)
		self.assertAlmostEqual(lines["REV_LOCAL"].last_year, 700)
		self.assertAlmostEqual(lines["COGS_MFG"].actual, 400)  # Ops A salaries, shown positive as a cost
		self.assertAlmostEqual(lines["OPEX_ADMIN"].actual, 350)  # rent 250 + Ops B salaries 100
		self.assertAlmostEqual(lines["OPEX_ADMIN"].plan, 2400)
		self.assertEqual(lines["OPEX_ADMIN"].favourable, "Favourable")
		self.assertAlmostEqual(lines["UNCL_INCOME"].actual, 300)  # services: unmapped, never hidden
		self.assertAlmostEqual(lines["NET_PROFIT"].actual, summary.detail_net)
		self.assertEqual(summary.classification, "Incomplete")
		self.assertTrue(lines["GP"].status)  # margins flagged while anything is unclassified
		self.assertEqual(lines["COGS_MFG"].plan_status, "No Plan")  # actual without budget: not zero

	def test_system_exchange_gain_is_kept_with_a_presentation_currency(self):
		"""ERPNext's own Exchange Gain Or Loss journal keeps its amount only in company currency
		(0 in account currency). ERPNext's P&L with a Presentation Currency equal to the company
		currency reads that 0 (convert_to_presentation_currency); the Advanced P&L must not."""
		from erpnext.accounts.utils import create_gain_loss_journal

		if not frappe.db.exists("Party Type", "Customer"):  # sites without the setup wizard
			frappe.get_doc(doctype="Party Type", party_type="Customer", account_type="Receivable").insert()
		usd = frappe.get_doc(
			doctype="Account", account_name="FB Debtors USD", parent_account=acc("FB Current Assets"),
			company=fx.COMPANY, account_type="Receivable", account_currency="USD",
		).insert().name
		customer = frappe.get_doc(
			doctype="Customer", customer_name="FB FX Customer",
			customer_group=frappe.db.get_value("Customer Group", {"is_group": 0}),
			territory=frappe.db.get_value("Territory", {"is_group": 0}), default_currency="USD",
		).insert().name
		gain = frappe.get_cached_value("Company", fx.COMPANY, "exchange_gain_loss_account")
		je = create_gain_loss_journal(
			fx.COMPANY, "2026-08-15", "Customer", customer, usd, gain, 400, "debit", "credit",
			None, None, None, None, None, None, fx.main_cc(), None,
		)
		self.assertEqual(
			frappe.db.get_value("GL Entry", {"voucher_no": je, "account": gain, "is_cancelled": 0},
				["credit", "credit_in_account_currency"]),
			(400, 0),
		)
		doc = mapping()
		doc.append("rules", {"account": gain, "report_line": "FX"})
		doc.save()

		rows, summary, _n, _c = self.pl(presentation_currency="EGP")
		lines = {r.line_code: r for r in rows if r.row_kind != "detail"}
		self.assertAlmostEqual(lines["FX"].actual, -400)  # a gain reduces the Currency Difference cost
		self.assertEqual(summary.actual_match, "Matched")
		gl = frappe.db.sql(
			"""SELECT SUM(g.credit - g.debit) FROM `tabGL Entry` g JOIN `tabAccount` a ON a.name = g.account
			WHERE g.company=%s AND g.is_cancelled=0 AND a.root_type IN ('Income', 'Expense')
			  AND g.voucher_type != 'Period Closing Voucher' AND g.posting_date BETWEEN %s AND %s""",
			(fx.COMPANY, "2026-07-01", "2027-06-30"),
		)[0][0]
		self.assertAlmostEqual(summary.detail_net, gl)

	def test_advanced_pl_month_view_and_cost_center_filter(self):
		mapping()
		rows, summary, _n, ctx = self.pl(month=1, view="Month", cost_center=[OPS_A])
		self.assertEqual((str(ctx.from_date), str(ctx.to_date)), ("2026-07-01", "2026-07-31"))
		self.assertEqual(summary.actual_match, "Matched")
		lines = {r.line_code: r for r in rows if r.row_kind != "detail"}
		self.assertAlmostEqual(lines["NET_PROFIT"].actual, 2000 - 400)

	def test_advanced_pl_month_range(self):
		mapping()
		fx.journal("2026-09-05", [(acc("FB Cash"), 90, 0), (acc("FB Sales"), 0, 90, cc(OPS_A))])
		fx.journal("2026-10-05", [(acc("FB Cash"), 7, 0), (acc("FB Sales"), 0, 7, cc(OPS_A))])
		fx.journal("2025-08-05", [(acc("FB Cash"), 5, 0), (acc("FB Sales"), 0, 5, cc(OPS_A))])
		fx.budget([(acc("FB Sales"), 12000)])
		f = dict(company=fx.COMPANY, fiscal_year=fx.FY, month=3, from_month=2, view="Month Range",
			group_by="Period", show_plan=1, show_last_year=1, check_native=1)
		rows, summary, _notes, ctx, groups = income_statement.build(f)
		self.assertEqual((str(ctx.from_date), str(ctx.to_date)), ("2026-08-01", "2026-09-30"))
		self.assertEqual([label for _key, label in groups], ["Aug 2026", "Sep 2026"])
		self.assertEqual(summary.actual_match, "Matched")
		sales = next(r for r in rows if r.line_code == "REV_LOCAL")
		self.assertEqual((sales.actual, sales.plan, sales.last_year), (90, 2000, 705))
		self.assertEqual((sales.g0_actual, sales.g1_actual), (0, 90))
		self.assertEqual((sales.g0_last_year, sales.g1_last_year), (5, 700))
		# fiscal quarters, cut at the range: September, then October
		quarters = income_statement.build(dict(f, from_month=3, month=4, periodicity="Quarterly"))[4]
		self.assertEqual([label for _key, label in quarters], ["Sep 2026", "Oct 2026"])
		whole, year = (
			[(r.line_code, r.actual, r.plan, r.last_year) for r in self.pl(**kw)[0]]
			for kw in (dict(view="Month Range", from_month=1), {})
		)
		self.assertEqual(whole, year)
		for wrong in (0, 4):
			with self.assertRaisesRegex(frappe.ValidationError, "From Fiscal Month"):
				income_statement.build(dict(f, from_month=wrong))

	def values(self, rows):
		"""Every amount of every row, to compare two runs."""
		return [{k: v for k, v in r.items() if k not in ("from_date", "to_date")} for r in rows]

	def test_date_range_filters(self):
		from financial_budget.financial_budget.report.advanced_profit_and_loss import (
			advanced_profit_and_loss as apl,
		)

		mapping()
		fx.budget([(acc("FB Sales"), 12000)])
		base = dict(fiscal_year=None, month=None, view=None)

		def by_dates(start, end, **kw):
			return self.pl(**base, from_date=start, to_date=end, **kw)

		# whole months by date give exactly the month filters of before
		for (start, end), legacy in (
			(("2026-07-01", "2027-06-30"), {}),  # full fiscal year
			(("2026-07-01", "2026-07-31"), dict(month=1, view="Month")),  # single month
			(("2026-08-01", "2026-09-30"), dict(month=3, view="Month Range", from_month=2)),  # months
		):
			rows, summary, _n, ctx = by_dates(start, end)
			self.assertEqual((str(ctx.from_date), str(ctx.to_date), ctx.fiscal_year), (start, end, fx.FY))
			self.assertEqual(self.values(rows), self.values(self.pl(**legacy)[0]), (start, end))
		# a partial month: the selected days only, never widened to the month
		rows, summary, _n, ctx = by_dates("2026-07-11", "2026-07-20")
		self.assertEqual(summary.actual_match, "Matched")  # = ERPNext's P&L for the same dates
		lines = {r.line_code: r for r in rows if r.row_kind != "detail"}
		self.assertAlmostEqual(lines["REV_LOCAL"].actual, 0)  # the sale of July 10 is outside
		self.assertAlmostEqual(lines["NET_PROFIT"].actual, 300 - 250 - 500)
		self.assertAlmostEqual(lines["REV_LOCAL"].plan, 1000 * 10 / 31, 6)  # budget days, as before
		self.assertEqual(summary.last_year_range, ["2025-07-11", "2025-07-20"])
		for d in (r for r in rows if r.row_kind == "detail"):  # drill-down on the same dates
			self.assertEqual((d.from_date, d.to_date), ("2026-07-11", "2026-07-20"))
		# a single day
		rows, summary, _n, _c = by_dates("2026-07-10", "2026-07-10")
		lines = {r.line_code: r for r in rows if r.row_kind != "detail"}
		self.assertEqual((lines["NET_PROFIT"].actual, summary.actual_match), (2000, "Matched"))
		self.assertAlmostEqual(lines["REV_LOCAL"].plan, 1000 / 31, 6)
		# Last Year: the same days of the same fiscal month a year earlier
		rows, summary, _n, _c = by_dates("2026-09-01", "2026-09-15")
		self.assertEqual(summary.last_year_range, ["2025-09-01", "2025-09-15"])
		self.assertAlmostEqual(next(r for r in rows if r.line_code == "REV_LOCAL").last_year, 700)
		# invalid ranges are refused with a clear message, never answered with other dates
		for (start, end), message in (
			(("2026-08-01", "2026-07-31"), "is after"),
			(("2026-06-15", "2026-07-15"), "covers several fiscal years"),  # fiscal-year boundary
			(("2099-01-01", "2099-01-31"), "no fiscal year covering"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, message):
				by_dates(start, end)
		with self.assertRaisesRegex(frappe.ValidationError, "To Date"):
			self.pl(**base, from_date="2026-07-01")
		# saved reports and links with the month filters of before open on the same dates
		self.assertEqual(
			apl.legacy_filters(
				frappe.as_json(
					dict(
						fiscal_year=fx.FY,
						month=3,
						view="Month Range",
						from_month=2,
						group_by="Period",
						periodicity="Quarterly",
					)
				)
			),
			dict(
				from_date="2026-08-01",
				to_date="2026-09-30",
				group_by="Combined",
				periodicity="Quarterly",
				fiscal_year="",
				month="",
				view="",
				from_month="",
			),
		)
		converted = apl.legacy_filters(frappe.as_json(dict(fiscal_year=fx.FY, group_by="Cost Center")))
		self.assertEqual(  # the defaults of before: YTD up to month 12; no Period view, no time columns
			(converted["from_date"], converted["to_date"], converted["periodicity"]),
			("2026-07-01", "2027-06-30", "Total Period"),
		)
		self.assertNotIn("group_by", converted)
		self.assertEqual(apl.fiscal_year_dates(fx.COMPANY, "2026-11-05"), ["2026-07-01", "2027-06-30"])

	def test_periodicity_is_independent_of_columns_by(self):
		from frappe.utils import formatdate

		mapping()
		fx.budget([(acc("FB Sales"), 12000), (acc("FB Rent"), 2400)])
		base = dict(fiscal_year=None, month=None, view=None, show_ratios=1, show_detail=0)

		def run(start, end, **kw):
			rows, summary, _n, _c, groups = income_statement.build(
				dict(company=fx.COMPANY, from_date=start, to_date=end, show_plan=1, show_last_year=1,
					check_native=1, **base, **kw)
			)  # fmt: skip
			lines = {r.line_code: r for r in rows if r.row_kind not in ("detail", "disclosure")}
			return frappe._dict(lines=lines, labels=[label for _k, label in groups], summary=summary)

		def added(r, code, measure, indexes=None):
			idx = range(len(r.labels)) if indexes is None else indexes
			return sum(flt(r.lines[code].get(f"g{i}_{measure}")) for i in idx)

		def reconcile(r, total):  # additive amounts: the periods add up to the total, nothing twice
			for code in ("REV_LOCAL", "OPEX_ADMIN", "NET_PROFIT"):
				for m in ("actual", "plan", "last_year"):
					self.assertAlmostEqual(added(r, code, m), flt(total.lines[code].get(m)), 6, (code, m))
					self.assertAlmostEqual(flt(r.lines[code].get(m)), flt(total.lines[code].get(m)), 6)

		start, end = "2026-07-11", "2026-09-15"  # partial first and last month
		total = run(start, end)
		self.assertEqual(total.labels, [])  # Combined + Total Period: one result
		monthly = run(start, end, periodicity="Monthly")
		cut = (f"{formatdate('2026-07-11')} - {formatdate('2026-07-31')}",
			f"{formatdate('2026-09-01')} - {formatdate('2026-09-15')}")  # fmt: skip
		self.assertEqual(monthly.labels, [cut[0], "Aug 2026", cut[1]])
		reconcile(monthly, total)
		self.assertAlmostEqual(monthly.lines["REV_LOCAL"].g0_plan, 1000 * 21 / 31, 6)  # its own days
		self.assertEqual(monthly.lines["REV_LOCAL"].g0_actual, 0)  # July 10 is before the dates
		self.assertEqual(run(start, end, group_by="Period").labels, monthly.labels)  # Period of before
		year = run("2026-07-01", "2027-06-30")
		quarterly = run("2026-07-01", "2027-06-30", periodicity="Quarterly")
		self.assertEqual(
			quarterly.labels,
			["Jul 2026 - Sep 2026", "Oct 2026 - Dec 2026", "Jan 2027 - Mar 2027", "Apr 2027 - Jun 2027"],
		)
		reconcile(quarterly, year)
		by_month = run("2026-07-01", "2027-06-30", periodicity="Monthly")
		reconcile(by_month, year)
		for code in ("REV_LOCAL", "NET_PROFIT"):  # a quarter = its three months
			for m in ("actual", "plan"):
				self.assertAlmostEqual(
					flt(quarterly.lines[code].get(f"g0_{m}")), added(by_month, code, m, range(3)), 6
				)
		yearly = run("2026-07-01", "2027-06-30", periodicity="Yearly")
		self.assertEqual(yearly.labels, ["Jul 2026 - Jun 2027"])
		reconcile(yearly, year)
		# a ratio of a period comes from that period's own totals, never a sum of percentages
		definition = st.for_mapping(get_mapping_doc(fx.COMPANY))
		checked = 0
		for r in (quarterly, by_month):
			for row in definition.rows:
				line, den = r.lines.get(row.line_code), row.denominator_line
				if not den or row.line_type == st.RATIO or not line:
					continue
				for i in range(len(r.labels)):
					den_actual = flt(r.lines[den].get(f"g{i}_actual"))
					if abs(den_actual) > 0.005 and line.get(f"g{i}_actual") is not None:
						got = line[f"g{i}_actual_pct"]
						self.assertAlmostEqual(got, line[f"g{i}_actual"] / den_actual * 100, 6)
						checked += 1
		self.assertTrue(checked)
		# Cost Center + Monthly: each cost center with its periods, in the cost center order
		by_cc = run(start, end, group_by="Cost Center")
		cc_monthly = run(start, end, group_by="Cost Center", periodicity="Monthly")
		self.assertEqual(
			cc_monthly.labels,
			[f"{cc} · {p}" for cc in by_cc.labels for p in (cut[0], "Aug 2026", cut[1])],
		)
		reconcile(cc_monthly, total)
		for i, cc in enumerate(by_cc.labels):  # a cost center's months = its Total Period column
			parts = [j for j, label in enumerate(cc_monthly.labels) if label.startswith(f"{cc} · ")]
			for code in ("REV_LOCAL", "OPEX_ADMIN", "NET_PROFIT"):
				for m in ("actual", "plan", "last_year"):
					self.assertAlmostEqual(
						added(cc_monthly, code, m, parts), flt(by_cc.lines[code].get(f"g{i}_{m}")), 6
					)
		# the month filters of before keep Periodicity for the Period view only
		legacy = income_statement.build(
			dict(company=fx.COMPANY, fiscal_year=fx.FY, month=3, view="YTD", group_by="Cost Center",
				periodicity="Monthly")
		)[4]  # fmt: skip
		self.assertTrue(legacy and all(" · " not in label for _k, label in legacy))

	def test_report_columns_leave_out_technical_fields(self):
		from financial_budget.financial_budget.report.advanced_profit_and_loss import (
			advanced_profit_and_loss as apl,
		)
		from financial_budget.tests.export_compat import _export_query

		mapping()
		fx.budget([(acc("FB Sales"), 12000)])
		labels = {"Favourable?", "Plan Status", "Amount Type", "Allocated From", "Allocation %",
			"Source Line", "Source Actual", "Source Plan", "Source Last Year", "Control", "Account",
			"Cost Center", "Company", "Mapping Rule", "Shadowed Rules", "Line Code"}  # fmt: skip
		self.assertEqual(len(apl.TECHNICAL_FIELDS), 16)
		f = dict(company=fx.COMPANY, from_date="2026-07-01", to_date="2026-12-31", show_plan=1,
			show_last_year=1, show_ratios=1, show_detail=1, check_native=1,
			allocation_view="After Temporary Allocation")  # fmt: skip
		for kw in ({}, {"group_by": "Cost Center", "periodicity": "Monthly"}, {"show_detail": 0}):
			columns, data = apl.execute(dict(f, **kw))[:2]
			fields = {c["fieldname"] for c in columns}
			self.assertFalse(fields & set(apl.TECHNICAL_FIELDS), kw)
			self.assertFalse({c["label"] for c in columns} & labels, kw)
			self.assertTrue({"line", "actual", "plan", "variance", "last_year", "actual_pct"} <= fields)
		# Show Details: the rows still carry what drill-down needs, as row data
		columns, data = apl.execute(f)[:2]
		details = [r for r in data if r.get("row_kind") == "detail"]
		self.assertTrue(details)
		for d in details:
			self.assertTrue(d.account and d.company == fx.COMPANY and d.line_code)
			self.assertEqual((d.from_date, d.to_date), ("2026-07-01", "2026-12-31"))
		self.assertTrue(any(d.cost_center for d in details))
		# standard exports carry the report columns only
		for file_format in ("Excel", "CSV"):
			params = frappe._dict(report_name="Advanced Profit and Loss", file_format_type=file_format,
				filters=f, visible_idx=[], include_indentation=0)  # fmt: skip
			_name, ext, content = _export_query(params, {}, populate_response=False)
			if ext == "xlsx":
				from io import BytesIO

				from openpyxl import load_workbook

				header = [c.value for c in load_workbook(BytesIO(content)).active[1]]
			else:
				text = content.decode() if isinstance(content, bytes) else content
				header = next(iter(__import__("csv").reader(text.splitlines())))
			self.assertEqual(header, [c["label"] for c in columns], file_format)
			self.assertFalse(set(header) & labels, file_format)

	def test_advanced_pl_parent_budget_with_split_destination_is_unallocated(self):
		mapping()
		fx.budget(
			[(acc("FB Salaries"), 1200)], cost_center=OPS
		)  # Ops A -> COGS, Ops B -> Admin: no unique line
		rows, summary, _n, _c = self.pl()
		lines = {r.line_code: r for r in rows if r.row_kind != "detail"}
		self.assertAlmostEqual(lines["UNCL_EXPENSE"].plan, 1200)
		self.assertIsNone(lines["COGS_MFG"].plan)
		self.assertIn("Unallocated Plan (no unique line)", summary.plan_flags)

	def test_advanced_pl_negative_budget_needs_review(self):
		mapping()
		fx.budget([(acc("FB Services"), -500)], validate=False)
		_rows, summary, _n, _c = self.pl()
		self.assertIn(acc("FB Services"), summary.sign_review_accounts)

	# ---- Advanced Balance Sheet --------------------------------------------------------------
	def test_advanced_bs_balances_and_profit_check(self):
		mapping()
		rows, summary, _notes = balance_sheet.build(
			dict(company=fx.COMPANY, date="2027-06-30", show_plan=1, show_last_year=0)
		)
		lines = {r.line_code: r for r in rows if r.row_kind != "detail"}
		self.assertAlmostEqual(summary.balance_difference, 0)
		self.assertAlmostEqual(summary.profit_check.difference, 0)
		self.assertAlmostEqual(lines["BS_CASH"].actual, 700 + 1000 + 2000 + 300 - 250 - 500 - 1000)
		self.assertAlmostEqual(lines["BS_FIXED"].actual, 3000)
		self.assertAlmostEqual(lines["BS_LOANS"].actual, 2000)
		self.assertAlmostEqual(lines["BS_YEAR_PROFIT"].actual, 1550)
		self.assertAlmostEqual(lines["BS_UNCLOSED_PROFIT"].actual, 700)  # previous year, no closing voucher
		self.assertAlmostEqual(
			lines["BS_CASH"].actual + lines["BS_FIXED"].actual, lines["BS_TOTAL_ASSETS"].actual
		)
		self.assertEqual(summary.plan_coverage, "No Plan")  # no Budgeted Balance Sheet: never interpolated
		fx.assert_tree(
			self, balance_sheet.build(dict(company=fx.COMPANY, date="2027-06-30", show_detail=1))[0]
		)
		from financial_budget.financial_budget.report.advanced_balance_sheet import advanced_balance_sheet

		cols = {c["fieldname"] for c in advanced_balance_sheet.get_columns({})}
		self.assertFalse({"plan", "variance", "plan_status", "last_year"} & cols)
		real = frappe.has_permission
		with patch.object(
			frappe,
			"has_permission",
			lambda doctype, *a, **kw: doctype != "Budgeted Balance Sheet" and real(doctype, *a, **kw),
		):
			_rows, hidden, notes = balance_sheet.build(dict(company=fx.COMPANY, date="2027-06-30", show_plan=1))
		self.assertEqual(hidden.plan_coverage, "Not requested")
		self.assertTrue(any("Budgeted Balance Sheet" in m for m in notes))

	def test_advanced_bs_monthly_columns(self):
		from financial_budget.financial_budget.report.advanced_balance_sheet import advanced_balance_sheet

		mapping()
		equipment, loan = acc("FB Equipment"), acc("FB Loan")
		fx.journal("2026-09-10", [(loan, 2000, 0), (equipment, 0, 2000)])
		f = dict(company=fx.COMPANY, date="2026-09-15", from_date="2026-07-20", show_detail=1, show_plan=1)
		columns, rows, _message, _chart, _summary = advanced_balance_sheet.execute(f)
		self.assertEqual([c["label"] for c in columns[:3]], ["Line", "Jul 2026", "Aug 2026"])
		for i, end in enumerate(("2026-07-31", "2026-08-31")):  # each column is the report at that date
			alone = {(r.line_code, r.get("account")): r.get("actual")
				for r in balance_sheet.build(dict(company=fx.COMPANY, date=end, show_detail=1))[0]}
			shown = {(r.line_code, r.get("account")): r.get(f"m{i}") for r in rows}
			self.assertEqual({k: v for k, v in alone.items() if v}, {k: v for k, v in shown.items() if v})
		gone = next(r for r in rows if r.get("account") == loan)  # repaid: only an earlier month has it
		self.assertEqual((gone.m0, gone.m1, gone.actual), (None, 2000, 0))
		fx.assert_tree(self, rows)
		self.assertEqual(len(advanced_balance_sheet.execute(dict(f, from_date=None))[0]), len(columns) - 2)
		with self.assertRaisesRegex(frappe.ValidationError, "after the Balance Date"):
			advanced_balance_sheet.execute(dict(f, from_date="2026-10-01"))

	# ---- permissions -------------------------------------------------------------------------
	def test_restricted_user(self):
		mapping()
		user = "fb-restricted@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(
				doctype="User",
				email=user,
				first_name="FB Restricted",
				send_welcome_email=0,
				roles=[{"role": "Accounts User"}],
			).insert(ignore_permissions=True)
		for doctype, value in (("Company", fx.COMPANY), ("Cost Center", OPS_A)):
			frappe.get_doc(doctype="User Permission", user=user, allow=doctype, for_value=value).insert(
				ignore_permissions=True
			)
		frappe.set_user(user)
		try:
			with self.assertRaises(frappe.PermissionError):
				balance_sheet.build(dict(company=fx.COMPANY, date="2027-06-30"))
			rows, _s, _n, _c = self.pl(show_last_year=0)
			details = [r for r in rows if r.row_kind == "detail"]
			self.assertTrue(details)
			self.assertEqual({r.cost_center for r in details}, {OPS_A})  # nothing of Ops B leaks
		finally:
			frappe.set_user("Administrator")

	def test_report_entry_points(self):
		from financial_budget.financial_budget.report.advanced_balance_sheet import (
			advanced_balance_sheet as abs_report,
		)
		from financial_budget.financial_budget.report.advanced_profit_and_loss import (
			advanced_profit_and_loss as apl,
		)
		from financial_budget.financial_budget.report.financial_statement_policy_impact import (
			financial_statement_policy_impact as impact,
		)

		mapping()
		fx.budget([(acc("FB Sales"), 12000)])
		_columns, data, message, _chart, summary = apl.execute(
			frappe._dict(company=fx.COMPANY, fiscal_year=fx.FY, month=6)
		)
		self.assertTrue(data and message and summary)
		_columns, data, _message, _chart, summary = abs_report.execute(
			frappe._dict(company=fx.COMPANY, date="2027-06-30", show_last_year=1)
		)
		self.assertTrue(data and summary)
		self.assertTrue(impact.execute(frappe._dict(company=fx.COMPANY, fiscal_year=fx.FY))[1])
