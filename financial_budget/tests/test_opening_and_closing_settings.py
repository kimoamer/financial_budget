"""ERPNext's opening and closing settings must not double profit or balances in the Advanced reports.

Accounts Settings flags, all four combinations:
- ignore_account_closing_balance: the native Balance Sheet reads Account Closing Balance rows up
  to the last Period Closing Voucher (0) or the whole GL (1);
- ignore_is_opening_check_for_reporting: opening entries count by their flag (0) or by date (1).

Hand-worked data (fiscal years 2025-07-01..2026-06-30 and 2026-07-01..2027-06-30):

FB Open Co (no closing voucher)
  2026-07-01 opening entry  Cash 1,000 / Capital 1,000
  2026-07-10                Cash   300 / Sales     300
  2026-08-05 opening entry  Cash   200 / Capital   200   (late opening, allowed without a PCV)
  2026-08-20                Rent    50 / Cash       50
  -> 31 Jul: cash 1,300, capital 1,000, year profit 300; 31 Aug: cash 1,450, capital 1,200, profit 250

FB Close Co (previous year closed by a Period Closing Voucher)
  2025-08-01  Cash 10,000 / Capital 10,000;  2025-09-01 Cash 3,000 / Sales 3,000;
  2025-10-01  Rent 1,000 / Cash 1,000;  PCV 2026-06-30 -> Retained Earnings 2,000
  2026-08-01  Cash 500 / Sales 500
  -> 31 Aug 2026: cash 12,500, capital 10,000, retained 2,000, year profit 500, unclosed 0
  -> 30 Jun 2026: cash 12,000, retained 2,000, year profit 0 (closed, not shown twice)
  -> P&L FY 2026-2027 YTD: 500; last year 2,000 (closing voucher excluded)
"""

import itertools

import frappe
from frappe.tests.utils import FrappeTestCase

from financial_budget.financial_budget.advanced_statements import balance_sheet, income_statement
from financial_budget.tests import fixtures as fx
from financial_budget.tests.test_advanced_statements import mapping

OPEN, CLOSE = "FB Open Co", "FB Close Co"
ABBR = {OPEN: "FOC", CLOSE: "FCC"}
FLAGS = ("ignore_account_closing_balance", "ignore_is_opening_check_for_reporting")


def a(name, company):
	return f"{name} - {ABBR[company]}"


def entry(company, date, lines, opening=False):
	je = frappe.get_doc(
		doctype="Journal Entry",
		company=company,
		posting_date=date,
		voucher_type="Opening Entry" if opening else "Journal Entry",
		is_opening="Yes" if opening else "No",
	)
	for account, debit, credit in lines:
		je.append(
			"accounts",
			{
				"account": a(account, company),
				"debit_in_account_currency": debit,
				"credit_in_account_currency": credit,
				"cost_center": fx.main_cc(company),
			},
		)
	je.insert()
	je.submit()


def set_flags(values):
	frappe.db.set_single_value("Accounts Settings", dict(zip(FLAGS, values, strict=True)))
	_clear_settings_cache()


def _clear_settings_cache():
	frappe.clear_document_cache("Accounts Settings", "Accounts Settings")
	if hasattr(frappe.db, "value_cache"):
		frappe.db.value_cache.clear()


class TestOpeningAndClosingSettings(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.set_settings(enabled=1, enable_profit_and_loss=1, enable_balance_sheet=1)
		for company in (OPEN, CLOSE):
			fx.setup_company(company, ABBR[company])
			mapping(
				"Deterministic",
				"Normalized",
				[
					(a("Cash", company), None, "BS_CASH", None),
					(a("Capital Stock", company), None, "BS_CAPITAL", None),
					(a("Retained Earnings", company), None, "BS_RETAINED", None),
					(a("Sales", company), None, "REV_LOCAL", None),
					(a("Office Rent", company), None, "OPEX_ADMIN", None),
				],
				company=company,
			)
		entry(OPEN, "2026-07-01", [("Cash", 1000, 0), ("Capital Stock", 0, 1000)], opening=True)
		entry(OPEN, "2026-07-10", [("Cash", 300, 0), ("Sales", 0, 300)])
		entry(OPEN, "2026-08-05", [("Cash", 200, 0), ("Capital Stock", 0, 200)], opening=True)
		entry(OPEN, "2026-08-20", [("Office Rent", 50, 0), ("Cash", 0, 50)])

		entry(CLOSE, "2025-08-01", [("Cash", 10000, 0), ("Capital Stock", 0, 10000)])
		entry(CLOSE, "2025-09-01", [("Cash", 3000, 0), ("Sales", 0, 3000)])
		entry(CLOSE, "2025-10-01", [("Office Rent", 1000, 0), ("Cash", 0, 1000)])
		# the legacy controller posts at once; the newer one queues a background job
		frappe.db.set_single_value("Accounts Settings", "use_legacy_controller_for_pcv", 1)
		_clear_settings_cache()
		frappe.get_doc(
			doctype="Period Closing Voucher",
			company=CLOSE,
			fiscal_year=fx.PREV_FY,
			transaction_date="2026-06-30",
			period_start_date="2025-07-01",
			period_end_date="2026-06-30",
			closing_account_head=a("Retained Earnings", CLOSE),
			remarks="Closing FB 2025-2026",
		).submit()
		entry(CLOSE, "2026-08-01", [("Cash", 500, 0), ("Sales", 0, 500)])
		cls.original = frappe.db.get_value("Accounts Settings", None, FLAGS)

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()  # rolls the data and the flags back
		_clear_settings_cache()

	def bs(self, company, date):
		rows, summary, _notes = balance_sheet.build(dict(company=company, date=date, show_last_year=0))
		self.assertAlmostEqual(summary.balance_difference, 0)
		self.assertAlmostEqual(summary.profit_check.difference, 0)
		return {r.line_code: r.actual for r in rows if r.row_kind != "detail"}

	def pl(self, company, month, show_last_year=0):
		_rows, summary, _n, _c, _g = income_statement.build(
			dict(
				company=company,
				fiscal_year=fx.FY,
				month=month,
				view="YTD",
				show_plan=0,
				show_last_year=show_last_year,
				check_native=1,
			)
		)
		self.assertEqual(summary.actual_match, "Matched")
		return {r.line_code: r for r in _rows if r.row_kind != "detail"}

	def test_closing_voucher_data_exists(self):
		self.assertTrue(frappe.db.count("Account Closing Balance", {"company": CLOSE}))
		self.assertTrue(
			frappe.db.count("GL Entry", {"company": OPEN, "is_opening": "Yes", "is_cancelled": 0})
		)

	def test_every_flag_combination_gives_the_hand_figures(self):
		for values in itertools.product((0, 1), repeat=2):
			with self.subTest(flags=dict(zip(FLAGS, values, strict=True))):
				set_flags(values)

				jul, aug = self.bs(OPEN, "2026-07-31"), self.bs(OPEN, "2026-08-31")
				self.assertAlmostEqual(jul["BS_CASH"], 1300)
				self.assertAlmostEqual(jul["BS_CAPITAL"], 1000)
				self.assertAlmostEqual(jul["BS_YEAR_PROFIT"], 300)
				self.assertAlmostEqual(aug["BS_CASH"], 1450)
				self.assertAlmostEqual(aug["BS_CAPITAL"], 1200)
				self.assertAlmostEqual(aug["BS_YEAR_PROFIT"], 250)
				self.assertAlmostEqual(aug["BS_UNCLOSED_PROFIT"], 0)
				self.assertAlmostEqual(self.pl(OPEN, 2)["NET_PROFIT"].actual, 250)

				now, closed = self.bs(CLOSE, "2026-08-31"), self.bs(CLOSE, "2026-06-30")
				self.assertAlmostEqual(now["BS_CASH"], 12500)
				self.assertAlmostEqual(now["BS_CAPITAL"], 10000)
				self.assertAlmostEqual(now["BS_RETAINED"], 2000)
				self.assertAlmostEqual(now["BS_YEAR_PROFIT"], 500)
				self.assertAlmostEqual(now["BS_UNCLOSED_PROFIT"], 0)
				self.assertAlmostEqual(now["BS_TOTAL_ASSETS"], now["BS_TOTAL_FINANCE"])
				self.assertAlmostEqual(closed["BS_CASH"], 12000)
				self.assertAlmostEqual(closed["BS_RETAINED"], 2000)
				self.assertAlmostEqual(closed["BS_YEAR_PROFIT"], 0)  # closed profit is not shown twice
				self.assertAlmostEqual(closed["BS_UNCLOSED_PROFIT"], 0)
				pl = self.pl(CLOSE, 12, show_last_year=1)
				self.assertAlmostEqual(pl["NET_PROFIT"].actual, 500)
				self.assertAlmostEqual(pl["NET_PROFIT"].last_year, 2000)  # closing voucher excluded
