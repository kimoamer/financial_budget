"""End-to-end UAT verification on the disposable site afs-test.local.

Every expected figure below was worked out by hand from the documents in uat_manufacturing.py
(see docs/TEST_RESULTS.md for the working). None is read from the code under test. Each case is
also compared with ERPNext's own reports (Profit and Loss, Balance Sheet, Trial Balance) and with
the General Ledger directly.

	bench --site afs-test.local execute financial_budget.tests.uat_verify.run
"""

import json
import time

import frappe
from frappe.utils import flt, getdate

from financial_budget.tests import uat_manufacturing as u

COMPANY, FY = u.COMPANY, "AMC 2026-2027"
RESULTS, TIMINGS = [], {}

# ---- hand-computed expectations -------------------------------------------------------------
# P&L, FY 2026-27 YTD to November (fiscal month 5); costs shown positive, FX gain shown negative
PL_YTD_NOV = dict(
	REV_EXPORT=96_000,
	REV_LOCAL=114_000,
	REV_TOTAL=210_000,
	REV_DISCOUNT=10_800,
	REV_NET=199_200,
	COGS_RAW=70_000,
	COGS_MFG=28_000,
	GP=101_200,
	OI=0,
	OPEX_SELL=18_000,
	OPEX_ADMIN=35_050,
	EBITDA=48_150,
	DEP=10_000,
	INT=6_000,
	FX=-6_000,
	PBT=38_150,
	TAX=8_000,
	NET_PROFIT=30_150,
)
# plan: annual budgets x 5/12, overlap Normalized: parent Production counted, child Line A not added
PLAN_YTD_NOV = dict(
	REV_LOCAL=500_000, COGS_MFG=200_000, OPEX_SELL=100_000, OPEX_ADMIN=150_000, NET_PROFIT=50_000
)
LY_YTD_NOV = dict(
	REV_LOCAL=300_000, OPEX_ADMIN=60_000, NET_PROFIT=240_000
)  # Jul-Nov 2025, before its closing
PL_MONTH_NOV = dict(REV_LOCAL=6_000, DEP=2_000, FX=-2_000, TAX=8_000, NET_PROFIT=-2_000)
LY_MONTH_NOV = dict(OPEX_ADMIN=60_000, NET_PROFIT=-60_000)
# Line A: salaries 30,000 less the 12,000 overhead absorbed into stock (ERPNext credits it to the
# Stock Entry's cost center, Line A; first expectation of 30,000 corrected after reading the GL), depreciation 10,000
PL_LINE_A_YTD = dict(COGS_MFG=18_000, DEP=10_000, NET_PROFIT=-28_000)
GROSS_MARGIN_PCT = 101_200 / 199_200 * 100

# Balance sheets (natural sign)
BS = {
	# unclosed prior year profit (Jan-Jun 2026), current year profit
	"2026-11-30": dict(
		BS_FIXED=110_000,
		BS_INVENTORY=51_000,
		BS_RECEIVABLE=6_000,
		BS_CASH=1_763_150,
		BS_TOTAL_ASSETS=1_930_150,
		BS_PAYABLE=0,
		BS_LOANS=450_000,
		BS_CAPITAL=1_000_000,
		BS_RETAINED=390_000,
		BS_UNCLOSED_PROFIT=60_000,
		BS_YEAR_PROFIT=30_150,
		BS_TOTAL_FINANCE=1_930_150,
		BS_DIFFERENCE=0,
	),
	# year end of a partly closed year: Jul-Dec 2025 closed into retained earnings, Jan-Jun 2026 open
	"2026-06-30": dict(
		BS_CASH=1_350_000,
		BS_RECEIVABLE=100_000,
		BS_TOTAL_ASSETS=1_450_000,
		BS_CAPITAL=1_000_000,
		BS_RETAINED=390_000,
		BS_UNCLOSED_PROFIT=0,
		BS_YEAR_PROFIT=60_000,
		BS_TOTAL_FINANCE=1_450_000,
		BS_DIFFERENCE=0,
	),
	# the closing date of the partial closing itself: nothing left in the year
	"2025-12-31": dict(
		BS_CASH=1_390_000,
		BS_TOTAL_ASSETS=1_390_000,
		BS_CAPITAL=1_000_000,
		BS_RETAINED=390_000,
		BS_UNCLOSED_PROFIT=0,
		BS_YEAR_PROFIT=0,
		BS_DIFFERENCE=0,
	),
	# a fully closed year at its end
	"2025-06-30": dict(
		BS_CASH=1_150_000,
		BS_TOTAL_ASSETS=1_150_000,
		BS_CAPITAL=1_000_000,
		BS_RETAINED=150_000,
		BS_UNCLOSED_PROFIT=0,
		BS_YEAR_PROFIT=0,
		BS_DIFFERENCE=0,
	),
}

# Direct cash flow Jul 1 - Nov 30 2026
CASH_JUL_NOV = dict(
	operating=87_150,
	investing=-120_000,
	financing=444_000,
	fx=2_000,
	opening=1_350_000,
	closing=1_763_150,
	plan_collections=300_000,
	actual_collections=293_000,
	plan_capex=-100_000,
	actual_capex=-120_000,
)

# Last Year of the same window, Jul 1 - Nov 30 2025 (later closed by the partial PCV; cash unaffected):
# receipt of the 300,000 invoice on 2025-09-15, rent 60,000 paid 2025-11-01
CASH_LY = dict(
	collections=300_000, operating_costs=-60_000, net=240_000, opening=1_150_000, closing=1_390_000
)

LEGACY_PL = dict(REV_LOCAL=50_000, REV_DISCOUNT=5_000, NET_PROFIT=45_000)


# ---- helpers --------------------------------------------------------------------------------
def check(case, name, expected, actual, tol=0.01):
	if isinstance(expected, (int, float)) and not isinstance(expected, bool):
		ok = actual is not None and abs(flt(expected) - flt(actual)) <= tol
	else:
		ok = expected == actual
	RESULTS.append(dict(case=case, check=name, expected=expected, actual=actual, ok=bool(ok)))
	return ok


def timed(label, fn, *args):
	start = time.perf_counter()
	out = fn(*args)
	TIMINGS[label] = round(time.perf_counter() - start, 3)
	return out


def adv_pl(**kw):
	from financial_budget.financial_budget.report.advanced_profit_and_loss import (
		advanced_profit_and_loss as r,
	)

	f = dict(
		company=COMPANY, fiscal_year=FY, month=5, view="YTD", show_plan=1, show_last_year=1, check_native=1
	)
	f.update(kw)
	return r.execute(f)


def adv_bs(date, **kw):
	from financial_budget.financial_budget.report.advanced_balance_sheet import advanced_balance_sheet as r

	return r.execute(dict(company=kw.pop("company", COMPANY), date=date, show_plan=1, show_last_year=1, **kw))


def lines(result):
	return {
		r["line_code"]: r
		for r in result[1]
		if r.get("line_code") and r.get("row_kind") not in ("detail", "disclosure")
	}


def summary_value(result, label):
	for s in result[4] or []:
		if s.get("label") == label:
			return s.get("value")


def gl(sql, **params):
	return frappe.db.sql(sql, dict(company=COMPANY, **params))[0][0] or 0


def pl_from_gl(from_date, to_date, cost_center=None, company=COMPANY):
	"""Profit (credit - debit) on Profit and Loss accounts, period closing entries excluded."""
	cc = " AND g.cost_center = %(cc)s" if cost_center else ""
	return flt(
		frappe.db.sql(
			f"""SELECT SUM(g.credit - g.debit) FROM `tabGL Entry` g JOIN tabAccount a ON a.name = g.account
		WHERE g.company=%(company)s AND g.is_cancelled=0 AND a.report_type='Profit and Loss'
		  AND g.voucher_type != 'Period Closing Voucher' AND g.posting_date BETWEEN %(f)s AND %(t)s{cc}""",
			dict(company=company, f=from_date, t=to_date, cc=cost_center),
		)[0][0]
	)


# ---- cases ----------------------------------------------------------------------------------
def pl_cases():
	res = timed("Advanced P&L YTD (plan, LY, native check)", adv_pl)
	got = lines(res)
	for code, value in PL_YTD_NOV.items():
		check("P&L FY26-27 YTD Nov", f"{code} actual", value, got[code]["actual"])
	for code, value in PLAN_YTD_NOV.items():
		check("P&L FY26-27 YTD Nov", f"{code} plan", value, got[code]["plan"])
	check(
		"P&L FY26-27 YTD Nov",
		"NET_PROFIT variance (actual - plan)",
		30_150 - 50_000,
		got["NET_PROFIT"]["variance"],
	)
	for code, value in LY_YTD_NOV.items():
		check("P&L FY26-27 YTD Nov", f"{code} last year", value, got[code]["last_year"])
	gm = (
		next((r for r in res[1] if r.get("row_kind") == "ratio" and r.get("ratio_of") == "GP"), None)
		or got["GP"]
	)
	check("P&L FY26-27 YTD Nov", "Gross margin % (actual)", GROSS_MARGIN_PCT, gm.get("actual_pct"))
	check(
		"P&L FY26-27 YTD Nov",
		"NET_PROFIT = General Ledger",
		pl_from_gl("2026-07-01", "2026-11-30"),
		got["NET_PROFIT"]["actual"],
	)
	check(
		"P&L FY26-27 YTD Nov",
		"NET_PROFIT = ERPNext Profit and Loss",
		native_pl("2026-07-01", "2026-11-30"),
		got["NET_PROFIT"]["actual"],
	)
	check(
		"P&L FY26-27 YTD Nov",
		"no balancing plug / unclassified",
		0,
		sum(abs(flt(got[c]["actual"])) for c in ("UNCL_INCOME", "UNCL_EXPENSE") if c in got),
	)
	RESULTS.append(
		dict(
			case="P&L FY26-27 YTD Nov",
			check="ERPNext P&L with Presentation Currency = EGP (observation)",
			expected=30_150,
			actual=native_pl("2026-07-01", "2026-11-30", presentation_currency=u.CURRENCY),
			ok=None,
		)
	)

	got = lines(adv_pl(view="Monthly"))
	for code, value in PL_MONTH_NOV.items():
		check("P&L November (monthly)", f"{code} actual", value, got[code]["actual"])
	for code, value in LY_MONTH_NOV.items():
		check("P&L November (monthly)", f"{code} last year", value, got[code]["last_year"])
	check(
		"P&L November (monthly)",
		"NET_PROFIT = General Ledger",
		pl_from_gl("2026-11-01", "2026-11-30"),
		got["NET_PROFIT"]["actual"],
	)

	res = adv_pl(cost_center=u.cc("Line A"))
	got = lines(res)
	for code, value in PL_LINE_A_YTD.items():
		check("P&L cost center Line A", f"{code} actual", value, got[code]["actual"])
	check(
		"P&L cost center Line A",
		"NET_PROFIT = General Ledger",
		pl_from_gl("2026-07-01", "2026-11-30", u.cc("Line A")),
		got["NET_PROFIT"]["actual"],
	)
	check(
		"P&L cost center Line A",
		"COGS_MFG plan not added (child of a budgeted parent)",
		True,
		not flt(got["COGS_MFG"].get("plan"))
		and "Parent" in str(got["COGS_MFG"].get("plan_status") or res[2] or ""),
	)

	from financial_budget.financial_budget.budget_reader import COUNTED, get_budget_rows

	scope = [u.cc("Line A")]
	legacy, _n = get_budget_rows(COMPANY, "Cost Center", "2026-07-01", "2026-11-30", scope, overlap="Legacy")
	normalized, _n = get_budget_rows(
		COMPANY, "Cost Center", "2026-07-01", "2026-11-30", scope, overlap="Normalized"
	)
	check(
		"Overlap policy, scope Line A",
		"Legacy counts the child budget",
		[(u.a("Salary"), COUNTED)],
		[(r.account, r.status) for r in legacy],
	)
	check(
		"Overlap policy, scope Line A",
		"Normalized keeps it for review only",
		[(u.a("Salary"), "Parent Budget / Allocation Not Confirmed")],
		sorted({(r.account, r.status) for r in normalized}),
	)

	# drill-down: detail rows reconcile to their line
	res = adv_pl(show_detail=1)
	detail = [r for r in res[1] if r.get("row_kind") == "detail"]
	by_line = {}
	for r in detail:
		by_line[r.get("line_code")] = by_line.get(r.get("line_code"), 0) + flt(r.get("actual"))
	for code in ("OPEX_ADMIN", "COGS_MFG", "OPEX_SELL"):
		check("P&L drill-down", f"{code} detail rows sum to the line", PL_YTD_NOV[code], by_line.get(code))
	check(
		"P&L drill-down",
		"every detail row names its mapping rule",
		True,
		all(r.get("mapping_rule") for r in detail),
	)


def native_pl(from_date, to_date, company=COMPANY, **kw):
	from erpnext.accounts.report.profit_and_loss_statement import profit_and_loss_statement as r

	f = frappe._dict(
		company=company,
		filter_based_on="Date Range",
		period_start_date=getdate(from_date),
		period_end_date=getdate(to_date),
		periodicity="Yearly",
		accumulated_values=0,
		include_default_book_entries=1,
		**kw,
	)
	data = r.execute(f)[1]
	row = next(
		x for x in data if x and "Profit for the year" in str(x.get("account_name") or x.get("account") or "")
	)
	return flt(row.get("total"))


def native_bs(date):
	from erpnext.accounts.report.balance_sheet import balance_sheet as r

	fy = frappe.db.get_value(
		"Fiscal Year",
		{"year_start_date": ("<=", date), "year_end_date": (">=", date), "name": ("like", "AMC%")},
	)
	f = frappe._dict(
		company=COMPANY,
		filter_based_on="Date Range",
		period_start_date=frappe.db.get_value("Fiscal Year", fy, "year_start_date"),
		period_end_date=getdate(date),
		periodicity="Yearly",
		accumulated_values=1,
		include_default_book_entries=1,
	)
	columns, data = r.execute(f)[:2]
	key = [c["fieldname"] for c in columns if c.get("fieldtype") == "Currency"][-1]
	rows = {
		str(x.get("account_name") or x.get("account") or "").strip("'"): flt(x.get(key)) for x in data if x
	}
	return rows


def trial_balance(from_date, to_date):
	from erpnext.accounts.report.trial_balance import trial_balance as r

	fy = frappe.db.get_value(
		"Fiscal Year",
		{"year_start_date": ("<=", to_date), "year_end_date": (">=", to_date), "name": ("like", "AMC%")},
	)
	data = r.execute(
		frappe._dict(
			company=COMPANY,
			fiscal_year=fy,
			from_date=getdate(from_date),
			to_date=getdate(to_date),
			include_default_book_entries=1,
			show_net_values=1,
			show_unclosed_fy_pl_balances=1,
		)
	)[1]
	return {x.get("account"): x for x in data if x and x.get("account")}


def bs_cases():
	for date, expected in BS.items():
		res = timed(f"Advanced BS {date}", adv_bs, date)
		got = lines(res)
		case = f"Balance Sheet {date}"
		for code, value in expected.items():
			check(case, code, value, got[code]["actual"])
		total_assets = gl(
			"""SELECT SUM(g.debit-g.credit) FROM `tabGL Entry` g JOIN tabAccount a ON a.name=g.account
			WHERE g.company=%(company)s AND g.is_cancelled=0 AND a.root_type='Asset' AND g.posting_date <= %(d)s""",
			d=date,
		)
		check(case, "Total assets = General Ledger", total_assets, got["BS_TOTAL_ASSETS"]["actual"])
		native = native_bs(date)
		asset_key = next((k for k in native if k.startswith("Total Asset")), None)
		check(
			case,
			"Total assets = ERPNext Balance Sheet",
			native.get(asset_key),
			got["BS_TOTAL_ASSETS"]["actual"],
		)
		profit_rows = [k for k in native if k.startswith(("Provisional Profit", "Unclosed Fiscal Years"))]
		native_profit = sum(native[k] for k in profit_rows)
		check(
			case,
			"Unclosed + year profit = ERPNext profit rows (" + " + ".join(profit_rows or ["none"]) + ")",
			native_profit,
			flt(got["BS_UNCLOSED_PROFIT"]["actual"]) + flt(got["BS_YEAR_PROFIT"]["actual"]),
		)
		check(case, "no difference row", 0, got["BS_DIFFERENCE"]["actual"])

	date = "2026-11-30"
	tb = trial_balance("2026-07-01", date)
	cash_tb = sum(
		flt(tb[u.a(x)]["closing_debit"]) - flt(tb[u.a(x)]["closing_credit"])
		for x in ("Bank EGP", "Bank USD", "Cash")
	)
	check(
		"Balance Sheet 2026-11-30",
		"Cash = Trial Balance closing (bank + cash accounts)",
		cash_tb,
		lines(adv_bs(date))["BS_CASH"]["actual"],
	)
	total = next((x for x in tb.values() if str(x.get("account")).strip("'") == "Total"), None)
	if total:
		check(
			"Trial Balance 2026-11-30",
			"closing debit = closing credit",
			flt(total.get("closing_debit")),
			flt(total.get("closing_credit")),
		)

	# BS detail rows sum to lines; detail rows carry the rule
	res = adv_bs(date, show_detail=1)
	detail = [r for r in res[1] if r.get("row_kind") == "detail"]
	sums = {}
	for r in detail:
		sums[r.get("line_code")] = sums.get(r.get("line_code"), 0) + flt(r.get("actual"))
	for code in ("BS_CASH", "BS_FIXED", "BS_INVENTORY"):
		check("BS drill-down", f"{code} detail rows sum to the line", BS[date][code], sums.get(code))


def cash_cases():
	from erpnext_cash_management.erpnext_cash_management.report.cash_flow_statement import (
		cash_flow_statement as r,
	)

	res = timed(
		"Cash Flow Statement, Financial view Jul-Nov",
		r.execute,
		{
			"company": COMPANY,
			"from_date": "2026-07-01",
			"to_date": "2026-11-30",
			"view": "Financial Statement",
			"show_last_year": 1,
		},
	)
	rows = res[1]

	def amount(label_part, field="actual_amount"):
		row = next((x for x in rows if label_part in str(x.get("statement_line") or "")), None)
		return None if row is None else flt(row.get(field))

	case = "Direct cash flow Jul-Nov 2026"
	check(case, "Net cash from operating", CASH_JUL_NOV["operating"], amount("Net Cash from Operating"))
	check(case, "Net cash from investing", CASH_JUL_NOV["investing"], amount("Net Cash from Investing"))
	check(case, "Net cash from financing", CASH_JUL_NOV["financing"], amount("Net Cash from Financing"))
	check(case, "Effect of exchange rate changes", CASH_JUL_NOV["fx"], amount("Effect of Exchange Rate"))
	check(case, "Opening cash", CASH_JUL_NOV["opening"], amount("Opening Cash"))
	check(case, "Closing cash", CASH_JUL_NOV["closing"], amount("Closing Cash"))
	check(
		case,
		"Collections plan",
		CASH_JUL_NOV["plan_collections"],
		amount("AMC Customer Collections", "revised_amount"),
	)
	check(case, "Collections actual", CASH_JUL_NOV["actual_collections"], amount("AMC Customer Collections"))
	check(
		case,
		"Machinery plan",
		CASH_JUL_NOV["plan_capex"],
		amount("AMC Machinery Purchases", "revised_amount"),
	)
	check(case, "Machinery actual", CASH_JUL_NOV["actual_capex"], amount("AMC Machinery Purchases"))
	check(case, "no Difference to the General Ledger row", None, amount("Difference to the General Ledger"))
	cash_gl = gl(
		"""SELECT SUM(debit-credit) FROM `tabGL Entry` WHERE company=%(company)s AND is_cancelled=0
		AND account IN %(acc)s AND posting_date BETWEEN '2026-07-01' AND '2026-11-30'""",
		acc=(u.a("Bank EGP"), u.a("Bank USD"), u.a("Cash")),
	)
	check(case, "Net change = General Ledger on cash accounts", cash_gl, amount("Net Change in Cash"))
	RESULTS.append(dict(case=case, check="message", expected="complete", actual=str(res[2])[:400], ok=None))

	case = "Direct cash flow Last Year Jul-Nov 2025"
	ly = "last_year_amount"
	check(case, "Collections last year", CASH_LY["collections"], amount("AMC Customer Collections", ly))
	check(case, "Operating costs last year", CASH_LY["operating_costs"], amount("AMC Operating Costs", ly))
	check(case, "Net change last year", CASH_LY["net"], amount("Net Change in Cash", ly))
	check(case, "Opening cash last year", CASH_LY["opening"], amount("Opening Cash", ly))
	check(case, "Closing cash last year", CASH_LY["closing"], amount("Closing Cash", ly))
	check(
		case,
		"Last year coverage complete",
		True,
		"Last Year 2025-07-01 to 2025-11-30: complete" in str(res[2]),
	)

	res = r.execute(
		{
			"company": COMPANY,
			"from_date": "2026-12-01",
			"to_date": "2026-12-10",
			"view": "Financial Statement",
		}
	)
	msg = str(res[2])
	check(
		"Direct cash flow Dec 1-10 2026",
		"net-zero receipt/payment voucher is reported",
		True,
		"Journal Entry" in msg and ("net" in msg.lower() or "zero" in msg.lower()),
	)
	check(
		"Direct cash flow Dec 1-10 2026",
		"the exception names its voucher (Classification Without Cash Effect, 5,000)",
		True,
		"Classification Without Cash Effect: Journal Entry" in msg and "(5000.0)" in msg,
	)
	check("Direct cash flow Dec 1-10 2026", "coverage Incomplete", "Incomplete", res[4][2]["value"])
	RESULTS.append(
		dict(
			case="Direct cash flow Dec 1-10 2026",
			check="message",
			expected="incomplete",
			actual=msg[:400],
			ok=None,
		)
	)


def legacy_company_cases():
	from financial_budget.financial_budget.advanced_statements.sign_policy import company_modes

	check(
		"Two companies", "AMC policy", ("Deterministic", "Normalized"), tuple(company_modes(COMPANY).values())
	)
	check(
		"Two companies",
		"Legacy company policy",
		("Legacy", "Legacy"),
		tuple(company_modes(u.LEGACY_COMPANY).values()),
	)
	got = lines(adv_pl(company=u.LEGACY_COMPANY, cost_center=None))
	for code, value in LEGACY_PL.items():
		check("Two companies", f"Legacy company {code}", value, got[code]["actual"])
	check(
		"Two companies",
		"Legacy company = its own GL",
		pl_from_gl("2026-07-01", "2026-11-30", company=u.LEGACY_COMPANY),
		got["NET_PROFIT"]["actual"],
	)
	check(
		"Two companies",
		"AMC unchanged by the other company",
		PL_YTD_NOV["NET_PROFIT"],
		lines(adv_pl())["NET_PROFIT"]["actual"],
	)


def coverage_cases():
	"""Every submitted document of the company reached the GL and every P&L/BS account is mapped."""
	vouchers = frappe.db.sql(
		"""SELECT voucher_type, COUNT(DISTINCT voucher_no) FROM `tabGL Entry`
		WHERE company=%s AND is_cancelled=0 GROUP BY voucher_type ORDER BY voucher_type""",
		COMPANY,
	)
	RESULTS.append(
		dict(case="Coverage", check="vouchers in GL by type", expected=None, actual=dict(vouchers), ok=None)
	)
	cancelled = frappe.db.sql(
		"""SELECT COUNT(DISTINCT voucher_no) FROM `tabGL Entry` WHERE company=%s AND is_cancelled=1""",
		COMPANY,
	)[0][0]
	check("Coverage", "cancelled documents excluded (count of cancelled vouchers > 0)", True, cancelled > 0)
	from financial_budget.financial_budget.advanced_statements.mapping import Mapping

	m = Mapping(COMPANY)
	accounts = frappe.db.sql(
		"""SELECT DISTINCT g.account, g.cost_center FROM `tabGL Entry` g WHERE g.company=%s AND g.is_cancelled=0""",
		COMPANY,
	)
	unmapped = [
		(acc, c)
		for acc, c in accounts
		if m.resolve(acc, c).code
		in ("UNCL_INCOME", "UNCL_EXPENSE", "BS_UNCL_ASSET", "BS_UNCL_LIABILITY", "BS_UNCL_EQUITY")
		and acc != u.a("Retained Earnings")
	]
	check("Coverage", "every posted account/cost center is mapped", [], unmapped)
	# offsetting movements: net-zero vouchers on cash accounts stay visible in December
	net_zero = frappe.db.sql(
		"""SELECT voucher_no FROM `tabGL Entry` WHERE company=%s AND is_cancelled=0 AND account=%s
		GROUP BY voucher_no HAVING SUM(debit)>0 AND SUM(credit)>0 AND ABS(SUM(debit-credit))<0.01""",
		(COMPANY, u.a("Bank EGP")),
		pluck=True,
	)
	check("Coverage", "net-zero cash vouchers in the data", 1, len(net_zero))


def run():
	assert frappe.local.site == u.SITE
	RESULTS.clear()
	TIMINGS.clear()
	for step in (pl_cases, bs_cases, cash_cases, legacy_company_cases, coverage_cases):
		try:
			step()
		except Exception as e:
			RESULTS.append(
				dict(
					case=step.__name__,
					check="raised",
					expected=None,
					actual=f"{type(e).__name__}: {e}",
					ok=False,
				)
			)
			frappe.log_error(title=f"UAT {step.__name__}")
			import traceback

			traceback.print_exc()
	frappe.db.rollback()  # reading only
	failed = [r for r in RESULTS if r["ok"] is False]
	path = frappe.get_site_path("private", "files", "amc_uat_results.json")
	with open(path, "w") as fh:
		json.dump(dict(results=RESULTS, timings=TIMINGS), fh, indent=1, default=str)
	for r in RESULTS:
		mark = {True: "PASS", False: "FAIL", None: "INFO"}[r["ok"]]
		print(f"{mark} | {r['case']} | {r['check']} | expected {r['expected']} | actual {r['actual']}")
	print(f"\n{sum(1 for r in RESULTS if r['ok'])} passed, {len(failed)} failed; timings {TIMINGS}; {path}")


# ---- permissions ------------------------------------------------------------------------------
USERS = {
	# Cash Viewer: the Cash Flow Statement's ref doctype (Cash Budget) gives Accounts Manager no report right
	"full": ("uat.amc.full@example.com", [("Company", COMPANY)], ["Accounts Manager", "Cash Viewer"]),
	"other_company": (
		"uat.alt.only@example.com",
		[("Company", u.LEGACY_COMPANY)],
		["Accounts Manager", "Cash Viewer"],
	),
	"sales_cc": (
		"uat.amc.sales@example.com",
		[("Company", COMPANY), ("Cost Center", None)],
		["Accounts Manager", "Cash Viewer"],
	),
	"no_role": ("uat.amc.norole@example.com", [("Company", COMPANY)], ["Sales User"]),
}
REPORTS = {
	"Advanced Profit and Loss": dict(
		company=COMPANY, fiscal_year=FY, month=5, view="YTD", show_plan=1, show_detail=1
	),
	"Advanced Balance Sheet": dict(company=COMPANY, date="2026-11-30", show_plan=1),
	"Financial Statement Policy Impact": dict(company=COMPANY, fiscal_year=FY),
	"Cash Flow Statement": dict(
		company=COMPANY, from_date="2026-07-01", to_date="2026-11-30", view="Financial Statement"
	),
}


def make_users():
	for email, perms, roles in USERS.values():
		if frappe.db.exists("User", email):
			frappe.get_doc("User", email).add_roles(*roles)
			continue
		frappe.get_doc(
			doctype="User",
			email=email,
			first_name=email.split("@")[0],
			send_welcome_email=0,
			roles=[{"role": r} for r in roles],
		).insert(ignore_permissions=True)
		for doctype, value in perms:
			frappe.get_doc(
				doctype="User Permission",
				user=email,
				allow=doctype,
				for_value=value or u.cc("Sales Dept"),
				apply_to_all_doctypes=1,
			).insert(ignore_permissions=True)
	frappe.db.commit()


def as_user(key, fn):
	frappe.set_user(USERS[key][0])
	try:
		return "ok", fn()
	except frappe.PermissionError as e:
		return "denied", str(e)[:160]
	except frappe.ValidationError as e:
		return "refused", str(e)[:160]
	finally:
		frappe.set_user("Administrator")
		frappe.clear_messages()


def run_report(name, **kw):
	from frappe.desk.query_report import run

	return run(name, filters=dict(REPORTS[name], **kw), ignore_prepared_report=True)


def export(name, **kw):
	from frappe.desk.query_report import export_query

	frappe.local.form_dict = frappe._dict(
		report_name=name,
		file_format_type="CSV",
		filters=json.dumps(dict(REPORTS[name], **kw)),
		visible_idx=json.dumps(list(range(500))),
		include_indentation=0,
		csv_delimiter=",",
		csv_quoting=2,
	)
	frappe.response.pop("filecontent", None)
	export_query()
	content = frappe.response.get("filecontent")
	return content.decode() if isinstance(content, bytes) else content


def prepared(name):
	"""What the Prepared Report job runs: generate_report_result as the owner (the job's save step is not
	exercised synchronously)."""
	from frappe.core.doctype.prepared_report.prepared_report import make_prepared_report
	from frappe.desk.query_report import generate_report_result

	doc = frappe.get_doc("Prepared Report", make_prepared_report(name, REPORTS[name])["name"])
	try:
		generate_report_result(report=frappe.get_doc("Report", name), filters=doc.filters, user=doc.owner)
		return "Completed", ""
	except Exception as e:
		return "Error", f"{type(e).__name__}: {e}"[:160]


def permissions():
	make_users()
	case = "Permissions"
	expect = {
		"full": {n: "ok" for n in REPORTS},
		"other_company": {n: "denied" for n in REPORTS},
		"sales_cc": {
			"Advanced Profit and Loss": "ok",
			"Advanced Balance Sheet": "denied",
			"Financial Statement Policy Impact": "denied",
			"Cash Flow Statement": "denied",
		},
		"no_role": {n: "denied" for n in REPORTS},
	}
	for key, per_report in expect.items():
		for name, want in per_report.items():
			got, detail = as_user(key, lambda name=name: run_report(name))
			check(case, f"{key}: {name} (run)", want, got)
			if got != want:
				RESULTS.append(
					dict(case=case, check=f"{key}: {name} detail", expected=None, actual=detail, ok=None)
				)

	# a user limited to Sales Dept sees only Sales Dept amounts, totals and detail alike
	state, result = as_user("sales_cc", lambda: run_report("Advanced Profit and Loss"))
	got = lines((None, result["result"]))
	check(
		case,
		"sales_cc: NET = GL of Sales Dept only",
		pl_from_gl("2026-07-01", "2026-11-30", u.cc("Sales Dept")),
		got["NET_PROFIT"]["actual"],
	)
	check(
		case,
		"sales_cc: detail rows only Sales Dept",
		{u.cc("Sales Dept")},
		{r.get("cost_center") for r in result["result"] if r.get("row_kind") == "detail"},
	)
	check(case, "sales_cc: plan only Sales Dept budgets (Local Sales)", 500_000, got["REV_LOCAL"]["plan"])
	check(
		case,
		"sales_cc: no plan from Production/Admin budgets",
		0,
		flt(got["COGS_MFG"].get("plan")) + flt(got["OPEX_ADMIN"].get("plan")),
	)
	state, result = as_user(
		"sales_cc", lambda: run_report("Advanced Profit and Loss", cost_center=u.cc("Admin"))
	)
	admin_rows = [
		r for r in (result.get("result") if isinstance(result, dict) else []) if r.get("row_kind") == "detail"
	]
	check(
		case,
		"sales_cc: filtering Admin shows no Admin amounts",
		(True, []),
		(state in ("ok", "denied", "refused"), admin_rows),
	)

	# export uses the same server checks
	state, content = as_user("full", lambda: export("Advanced Balance Sheet"))
	check(
		case,
		"full: export Advanced Balance Sheet",
		("ok", True),
		(state, "1930150" in (content or "").replace(",", "").replace(".00", "")),
	)
	check(
		case,
		"sales_cc: export Advanced Balance Sheet",
		"denied",
		as_user("sales_cc", lambda: export("Advanced Balance Sheet"))[0],
	)
	check(
		case,
		"other_company: export Advanced Profit and Loss",
		"denied",
		as_user("other_company", lambda: export("Advanced Profit and Loss"))[0],
	)
	state, content = as_user("sales_cc", lambda: export("Advanced Profit and Loss"))
	check(
		case,
		"sales_cc: export P&L has no company-wide net (30150)",
		("ok", False),
		(state, "30150" in (content or "").replace(",", "").replace(".00", "")),
	)
	state, detail = as_user("sales_cc", lambda: export("Cash Flow Statement"))
	check(case, "sales_cc: export Cash Flow Statement (Financial view)", "denied", state)
	RESULTS.append(
		dict(
			case=case,
			check="sales_cc: export Cash Flow Statement reason",
			expected=None,
			actual=detail,
			ok=None,
		)
	)

	# Prepared Report runs as its owner: same result as running it
	for key, name, want in (
		("full", "Advanced Balance Sheet", "Completed"),
		("sales_cc", "Advanced Balance Sheet", "Error"),
		("other_company", "Advanced Profit and Loss", "Error"),
		("sales_cc", "Cash Flow Statement", "Error"),
	):
		state, out = as_user(key, lambda name=name: prepared(name))
		check(case, f"{key}: Prepared Report {name}", ("ok", want), (state, out[0] if state == "ok" else out))
		RESULTS.append(
			dict(case=case, check=f"{key}: Prepared Report {name} reason", expected=None, actual=out, ok=None)
		)
	frappe.db.rollback()


def run_permissions():
	assert frappe.local.site == u.SITE
	RESULTS.clear()
	try:
		permissions()
	except Exception as e:
		import traceback

		traceback.print_exc()
		RESULTS.append(
			dict(
				case="Permissions", check="raised", expected=None, actual=f"{type(e).__name__}: {e}", ok=False
			)
		)
	for r in RESULTS:
		print(
			f"{ {True: 'PASS', False: 'FAIL', None: 'INFO'}[r['ok']] } | {r['check']} | expected {r['expected']} | actual {r['actual']}"
		)
	path = frappe.get_site_path("private", "files", "amc_uat_permissions.json")
	with open(path, "w") as fh:
		json.dump(RESULTS, fh, indent=1, default=str)
	print(
		f"\n{sum(1 for r in RESULTS if r['ok'])} passed, {sum(1 for r in RESULTS if r['ok'] is False)} failed"
	)
