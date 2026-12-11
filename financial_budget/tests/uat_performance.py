"""Volume test data and timings on a disposable site (afs-test.local only).

	bench --site afs-test.local execute financial_budget.tests.uat_performance.build --kwargs "{'vouchers': 2000}"
	bench --site afs-test.local execute financial_budget.tests.uat_performance.measure

"AFS Scale Co" gets a Business Unit cost-center tree and `vouchers` submitted Journal Entries spread over
Jul 2025 - Nov 2026 (normal posting, cash classification included). The generator logs what it posted
per account / cost center / month, so totals can be checked without the report code. This is a synthetic
volume test on a laptop-class bench: it says how the reports scale, not how production will perform.
"""

import json
import random
import time
from collections import defaultdict

import frappe
from frappe.utils import add_days, flt, getdate

SITE = "afs-test.local"
COMPANY = "AFS Scale Co"
ABBR = "ASC"
FYS = ("AMC 2025-2026", "AMC 2026-2027")
LOG_FILE = "asc_volume_log.json"

TREE = {
	"Business Unit A": ("BU A Sales", "BU A Production", "BU A Operations"),
	"Business Unit B": ("BU B Sales", "BU B Production", "BU B Operations"),
	"Business Unit C": (),
	"Shared Services": ("SS Administration", "SS Finance", "SS HR", "SS IT"),
}
INCOME = ("ASC Product Sales", "ASC Export Sales")
EXPENSE = ("ASC Salaries", "ASC Raw Materials", "ASC Rent", "ASC Utilities", "ASC Marketing")
SALES_CCS = ("BU A Sales", "BU B Sales", "Business Unit C")
COST_CCS = (
	"BU A Production",
	"BU A Operations",
	"BU B Production",
	"BU B Operations",
	"Business Unit C",
	"SS Administration",
	"SS Finance",
	"SS HR",
	"SS IT",
)


def a(name):
	return f"{name} - {ABBR}"


def masters():
	assert frappe.local.site == SITE
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc(
			doctype="Company",
			company_name=COMPANY,
			abbr=ABBR,
			default_currency="EGP",
			country="Egypt",
			create_chart_of_accounts_based_on="Standard Template",
			chart_of_accounts="Standard",
		).insert()
	for name in FYS:
		fy = frappe.get_doc("Fiscal Year", name)
		if COMPANY not in [c.company for c in fy.companies]:
			fy.append("companies", {"company": COMPANY})
			fy.save()
	root = frappe.db.get_value(
		"Cost Center", {"company": COMPANY, "is_group": 1, "parent_cost_center": ""}
	) or a(COMPANY)
	for group, children in TREE.items():
		if not frappe.db.exists("Cost Center", a(group)):
			frappe.get_doc(
				doctype="Cost Center",
				cost_center_name=group,
				parent_cost_center=root,
				company=COMPANY,
				is_group=1 if children else 0,
			).insert()
		for child in children:
			if not frappe.db.exists("Cost Center", a(child)):
				frappe.get_doc(
					doctype="Cost Center",
					cost_center_name=child,
					parent_cost_center=a(group),
					company=COMPANY,
				).insert()
	for name, parent in [(n, "Direct Income") for n in INCOME] + [(n, "Indirect Expenses") for n in EXPENSE]:
		if not frappe.db.exists("Account", a(name)):
			frappe.get_doc(
				doctype="Account", account_name=name, parent_account=a(parent), company=COMPANY
			).insert()
	if not frappe.db.exists("Account", a("ASC Bank")):
		frappe.get_doc(
			doctype="Account",
			account_name="ASC Bank",
			parent_account=a("Bank Accounts"),
			company=COMPANY,
			account_type="Bank",
		).insert()
	if "erpnext_cash_management" in frappe.get_installed_apps():
		for source_account, cat in ((INCOME, "AMC Customer Collections"), (EXPENSE, "AMC Operating Costs")):
			for account in source_account:
				title = f"ASC {account}"
				if frappe.db.exists("Liquidity Mapping Rule", {"rule_title": title}):
					continue
				frappe.get_doc(
					doctype="Liquidity Mapping Rule",
					rule_title=title,
					source_doctype="Journal Entry",
					company=COMPANY,
					liquidity_category=cat,
					priority=10,
					enabled=1,
					filters=[
						{
							"filter_field": "account",
							"filter_operator": "=",
							"filter_value": a(account),
							"child_table": "accounts",
							"child_match_mode": "Any Row",
						}
					],
				).insert()
	frappe.db.commit()


def build(vouchers=2000, seed=7):
	"""Resumable: the same seed regenerates the same vouchers; those already posted are skipped."""
	masters()
	done = set(
		frappe.get_all(
			"Journal Entry",
			filters={"company": COMPANY, "docstatus": 1, "user_remark": ("like", "volume %")},
			pluck="user_remark",
		)
	)
	rnd = random.Random(seed)
	start, days = getdate("2025-07-01"), (getdate("2026-11-30") - getdate("2025-07-01")).days + 1
	posted = defaultdict(float)  # (account, cost center, yyyy-mm) -> profit contribution
	started = time.perf_counter()
	for i in range(vouchers):
		day = add_days(start, rnd.randrange(days))
		income = rnd.choice(INCOME)
		sales_cc = rnd.choice(SALES_CCS)
		revenue = rnd.randrange(50, 500) * 100
		costs = [(rnd.choice(EXPENSE), rnd.choice(COST_CCS), rnd.randrange(10, 200) * 100) for _ in range(3)]
		bank = revenue - sum(x[2] for x in costs)
		rows = [
			{"account": a(income), "credit_in_account_currency": revenue, "cost_center": a(sales_cc)},
			*[
				{"account": a(acc), "debit_in_account_currency": amt, "cost_center": a(c)}
				for acc, c, amt in costs
			],
		]
		if bank:  # an exact zero needs no bank line (ERPNext refuses an all-zero row)
			rows.append(
				{
					"account": a("ASC Bank"),
					"debit_in_account_currency": max(bank, 0),
					"credit_in_account_currency": max(-bank, 0),
					"cost_center": a("Business Unit C"),
				}
			)
		if f"volume {i}" not in done:
			doc = frappe.get_doc(
				doctype="Journal Entry",
				company=COMPANY,
				posting_date=day,
				voucher_type="Journal Entry",
				user_remark=f"volume {i}",
				accounts=rows,
			)
			doc.insert()
			doc.submit()
		month = str(day)[:7]
		posted[(income, sales_cc, month)] += revenue
		for acc, c, amt in costs:
			posted[(acc, c, month)] -= amt
		if i % 200 == 199:
			frappe.db.commit()
	frappe.db.commit()
	log = dict(
		vouchers=vouchers,
		seconds=round(time.perf_counter() - started, 1),
		posted=[[k[0], k[1], k[2], v] for k, v in sorted(posted.items())],
	)
	with open(frappe.get_site_path("private", "files", LOG_FILE), "w") as fh:
		json.dump(log, fh)
	print(f"posted {vouchers} vouchers in {log['seconds']} s")


def plans_and_mapping():
	"""Budgets on the Business Units and a mapping; idempotent."""
	if not frappe.db.exists("Financial Statement Mapping", {"company": COMPANY}):
		rules = [
			(a("ASC Product Sales"), None, "REV_LOCAL"),
			(a("ASC Export Sales"), None, "REV_EXPORT"),
			(a("ASC Raw Materials"), None, "COGS_RAW"),
			(a("ASC Salaries"), a("Business Unit A"), "COGS_MFG"),
			(a("ASC Salaries"), a("Business Unit B"), "COGS_MFG"),
			(a("ASC Salaries"), None, "OPEX_ADMIN"),
			(a("ASC Rent"), None, "OPEX_ADMIN"),
			(a("ASC Utilities"), None, "OPEX_ADMIN"),
			(a("ASC Marketing"), None, "OPEX_SELL"),
		]
		frappe.get_doc(
			doctype="Financial Statement Mapping",
			company=COMPANY,
			template="Manufacturing v1",
			sign_policy_mode="Deterministic",
			overlap_policy_mode="Normalized",
			policy_review_note="synthetic volume company",
			rules=[{"account": x, "cost_center": c, "report_line": line} for x, c, line in rules],
		).insert()
	if not frappe.db.exists("Budget", {"company": COMPANY, "docstatus": 1}):
		for center, lines in (
			("Business Unit A", [("ASC Salaries", 3_000_000), ("ASC Raw Materials", 2_000_000)]),
			("Business Unit B", [("ASC Salaries", 3_000_000)]),
			("BU A Sales", [("ASC Product Sales", 9_000_000)]),
			("SS Administration", [("ASC Rent", 500_000)]),
		):
			doc = frappe.get_doc(
				doctype="Budget",
				company=COMPANY,
				budget_against="Cost Center",
				cost_center=a(center),
				fiscal_year="AMC 2026-2027",
				applicable_on_booking_actual_expenses=0,
				accounts=[{"account": a(x), "budget_amount": amt} for x, amt in lines],
			)
			doc.insert()
			doc.submit()
	frappe.db.commit()


class _Counter:
	def __init__(self):
		self.n = 0

	def __enter__(self):
		self.orig = frappe.db.sql

		def counting(*args, **kwargs):
			self.n += 1
			return self.orig(*args, **kwargs)

		frappe.db.sql = counting
		return self

	def __exit__(self, *exc):
		frappe.db.sql = self.orig


def _time(fn, runs=3):
	best, queries = None, None
	for _ in range(runs):
		frappe.clear_cache()  # cold caches each run: a fair upper bound
		with _Counter() as c:
			t = time.perf_counter()
			fn()
			elapsed = time.perf_counter() - t
		best = elapsed if best is None else min(best, elapsed)
		queries = c.n
	return round(best, 3), queries


def measure(label="current"):
	from erpnext.accounts.report.balance_sheet import balance_sheet as native_bs
	from erpnext.accounts.report.profit_and_loss_statement import profit_and_loss_statement as native_pl

	from financial_budget.financial_budget.report.advanced_balance_sheet import advanced_balance_sheet as abs_
	from financial_budget.financial_budget.report.advanced_profit_and_loss import (
		advanced_profit_and_loss as apl,
	)

	plans_and_mapping()
	gl_rows = frappe.db.count("GL Entry", {"company": COMPANY, "is_cancelled": 0})
	pl = dict(company=COMPANY, fiscal_year="AMC 2026-2027", month=5, show_plan=1, show_last_year=1)
	native = frappe._dict(
		company=COMPANY,
		filter_based_on="Date Range",
		period_start_date=getdate("2026-07-01"),
		period_end_date=getdate("2026-11-30"),
		periodicity="Monthly",
		accumulated_values=0,
	)
	cases = {
		"ERPNext Profit and Loss (5 months)": lambda: native_pl.execute(frappe._dict(native)),
		"Advanced P&L YTD (plan, LY, native check)": lambda: apl.execute(dict(pl, view="YTD")),
		"Advanced P&L Month": lambda: apl.execute(dict(pl, view="Month")),
		"Advanced P&L YTD with detail rows": lambda: apl.execute(dict(pl, view="YTD", show_detail=1)),
		"Advanced P&L YTD, cost center Business Unit A": lambda: apl.execute(
			dict(pl, view="YTD", cost_center=[a("Business Unit A")])
		),
		# flexible scope: one read per company, every column from the same rows
		"Advanced P&L by Business Unit (4 columns)": lambda: apl.execute(
			dict(pl, view="YTD", group_by="Business Unit")
		),
		"Advanced P&L by Cost Center (as posted)": lambda: apl.execute(
			dict(pl, view="YTD", group_by="Cost Center")
		),
		"Advanced P&L by Period, monthly": lambda: apl.execute(dict(pl, view="YTD", group_by="Period")),
		"Advanced P&L Combined: ASC BU A + BU B and AMC": lambda: apl.execute(
			dict(
				pl,
				view="YTD",
				group_by="Company",
				scope=frappe.as_json(
					[
						{"company": COMPANY, "cost_centers": [a("Business Unit A"), a("Business Unit B")]},
						{"company": "AFS Manufacturing Co"},
					]
				),
			)
		),
		"For comparison: the report run once per business unit (4 runs)": lambda: [
			apl.execute(dict(pl, view="YTD", cost_center=[a(bu)]))
			for bu in ("Business Unit A", "Business Unit B", "Business Unit C", "Shared Services")
		],
		"ERPNext Balance Sheet": lambda: native_bs.execute(frappe._dict(native, periodicity="Yearly")),
		"Advanced Balance Sheet (LY)": lambda: abs_.execute(
			dict(company=COMPANY, date="2026-11-30", show_last_year=1)
		),
	}
	if "erpnext_cash_management" in frappe.get_installed_apps():
		from erpnext_cash_management.erpnext_cash_management.report.cash_flow_statement import (
			cash_flow_statement as cfs,
		)

		cash = dict(company=COMPANY, from_date="2026-07-01", to_date="2026-11-30", view="Financial Statement")
		cases["Cash Flow Statement, Financial view"] = lambda: cfs.execute(dict(cash))
		cases["Cash Flow Statement, Financial view with LY"] = lambda: cfs.execute(
			dict(cash, show_last_year=1)
		)
		cases["Cash Flow Statement, Budget Control view"] = lambda: cfs.execute(
			dict(company=COMPANY, from_date="2026-07-01", to_date="2026-11-30")
		)
	out = dict(
		label=label,
		gl_rows=gl_rows,
		vouchers=frappe.db.count("Journal Entry", {"company": COMPANY, "docstatus": 1}),
		cost_centers=frappe.db.count("Cost Center", {"company": COMPANY}),
		results={},
	)
	for name, fn in cases.items():
		seconds, queries = _time(fn)
		out["results"][name] = dict(seconds=seconds, queries=queries)
		print(f"{name}: {seconds} s, {queries} queries")
	frappe.db.rollback()
	path = frappe.get_site_path("private", "files", f"asc_performance_{label}.json")
	with open(path, "w") as fh:
		json.dump(out, fh, indent=1)
	print(f"GL rows {gl_rows}; written {path}")
	return out


def check_totals():
	"""Advanced P&L net per Business Unit and for the company = the generator's own log = GL."""
	from financial_budget.financial_budget.advanced_statements import income_statement

	with open(frappe.get_site_path("private", "files", LOG_FILE)) as fh:
		posted = json.load(fh)["posted"]
	months = {f"2026-{m:02d}" for m in range(7, 12)}
	units = {g: {g, *kids} for g, kids in TREE.items()}
	ok = True
	for unit, members in [("(company)", None), *units.items()]:
		expected = sum(v for acc, c, m, v in posted if m in months and (members is None or c in members))
		f = dict(
			company=COMPANY, fiscal_year="AMC 2026-2027", month=5, view="YTD", show_plan=0, show_last_year=0
		)
		if members is not None:
			f["cost_center"] = [a(unit)]
		_rows, summary, _n, _c, _g = income_statement.build(f)
		got = summary.detail_net
		ok &= abs(flt(got) - expected) < 0.01
		print(
			f"{unit}: log {expected} report {got} {'OK' if abs(flt(got) - expected) < 0.01 else 'MISMATCH'}"
		)
	# the same figures as columns of one By Business Unit run
	f = dict(company=COMPANY, fiscal_year="AMC 2026-2027", month=5, view="YTD", show_plan=0, show_last_year=0)
	rows, _s, _n, _c, groups = income_statement.build(dict(f, group_by="Business Unit"))
	net = next(r for r in rows if r.line_code == "NET_PROFIT")
	for i, (_key, label) in enumerate(groups):
		unit = label.rsplit(" - ", 1)[0]
		expected = sum(v for acc, c, m, v in posted if m in months and c in units[unit])
		got = flt(net.get(f"g{i}_actual"))
		ok &= abs(got - expected) < 0.01
		print(
			f"column {unit}: log {expected} report {got} {'OK' if abs(got - expected) < 0.01 else 'MISMATCH'}"
		)
	return ok
