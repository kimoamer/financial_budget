"""Parent company with subsidiaries on the disposable UAT site: flexible scope over a real group.

	bench --site afs-test.local execute financial_budget.tests.uat_group.build    # commits, idempotent
	bench --site afs-test.local execute financial_budget.tests.uat_group.verify   # reads only

AFS Holding (group company, posts its own salary) owns AFS North and AFS South. Each subsidiary has
Operations (group) > Plant 1, Plant 2 and Admin. Hand figures, FY AMC 2026-2027, YTD November:

	North  Plant 1  100,000 sales - 40,000 cogs =  60,000   last year 50,000 (Plant 1)
	       Plant 2   60,000 sales - 25,000 cogs =  35,000
	       Admin    -12,000 salary                          net  83,000
	South  Plant 1   80,000 sales - 50,000 cogs =  30,000   last year 20,000 (Plant 2)
	       Plant 2   30,000 sales - 10,000 cogs =  20,000
	       Admin     -9,000 rent                            net  41,000
	Holding Main     -5,000 salary                          net  -5,000
	Group: 119,000; revenue 270,000; cost of sales 125,000.

The restricted user may read AFS North and AFS South only, and only the cost centers Plant 1 - AFN
and Admin - AFSO: 60,000 - 9,000 = 51,000, never a company total or Plant 2.
"""

import json

import frappe
from frappe.utils import flt

from financial_budget.tests import uat_manufacturing as u
from financial_budget.tests import uat_verify as v

FY, LY = "AMC 2026-2027", "AMC 2025-2026"
HOLDING, NORTH, SOUTH = "AFS Holding", "AFS North", "AFS South"
ABBR = {HOLDING: "AHG", NORTH: "AFN", SOUTH: "AFSO"}
PARTIAL = "uat.group.partial@example.com"
PARTIAL_CCS = ("Plant 1 - AFN", "Admin - AFSO")
RULES = [
	("Sales", None, "REV_LOCAL", None),
	("Cost of Goods Sold", None, "COGS_RAW", None),
	("Salary", None, "OPEX_ADMIN", None),
	("Office Rent", None, "OPEX_ADMIN", None),
	("Cash", None, "BS_CASH", None),
	("Capital Stock", None, "BS_CAPITAL", None),
	("Retained Earnings", None, "BS_RETAINED", None),
]
# (company, date, debit account, credit account, amount, cost center)
POSTINGS = [
	(NORTH, "2025-07-05", "Cash", "Capital Stock", 500_000, None),
	(NORTH, "2025-10-15", "Cash", "Sales", 50_000, "Plant 1"),
	(NORTH, "2026-07-15", "Cash", "Sales", 100_000, "Plant 1"),
	(NORTH, "2026-08-15", "Cash", "Sales", 60_000, "Plant 2"),
	(NORTH, "2026-09-15", "Cost of Goods Sold", "Cash", 40_000, "Plant 1"),
	(NORTH, "2026-10-15", "Cost of Goods Sold", "Cash", 25_000, "Plant 2"),
	(NORTH, "2026-11-10", "Salary", "Cash", 12_000, "Admin"),
	(SOUTH, "2025-07-05", "Cash", "Capital Stock", 300_000, None),
	(SOUTH, "2025-11-20", "Cash", "Sales", 20_000, "Plant 2"),
	(SOUTH, "2026-07-20", "Cash", "Sales", 80_000, "Plant 1"),
	(SOUTH, "2026-08-20", "Cash", "Sales", 30_000, "Plant 2"),
	(SOUTH, "2026-09-20", "Cost of Goods Sold", "Cash", 50_000, "Plant 1"),
	(SOUTH, "2026-10-20", "Cost of Goods Sold", "Cash", 10_000, "Plant 2"),
	(SOUTH, "2026-11-20", "Office Rent", "Cash", 9_000, "Admin"),
	(HOLDING, "2025-07-05", "Cash", "Capital Stock", 100_000, None),
	(HOLDING, "2026-09-30", "Salary", "Cash", 5_000, "Main"),
]
PL = dict(fiscal_year=FY, month=5, view="YTD", show_plan=0, show_last_year=1)


def acc(company, name):
	return f"{name} - {ABBR[company]}"


def scope(*entries):
	return json.dumps([dict(company=c, **({"cost_centers": list(ccs), "unassigned": 0} if ccs else {})) for c, ccs in entries])


def build():
	assert frappe.local.site == u.SITE
	if frappe.db.exists("Company", NORTH):
		print("group already built")
		return
	for company in (HOLDING, NORTH, SOUTH):
		frappe.get_doc(
			doctype="Company",
			company_name=company,
			abbr=ABBR[company],
			default_currency="EGP",
			country="Egypt",
			is_group=int(company == HOLDING),
			parent_company=None if company == HOLDING else HOLDING,
			create_chart_of_accounts_based_on="Standard Template",
			chart_of_accounts="Standard",
		).insert()
		for name in (LY, FY):
			fy = frappe.get_doc("Fiscal Year", name)
			fy.append("companies", {"company": company})
			fy.save()
		if company != HOLDING:
			root = frappe.db.get_value(
				"Cost Center", {"company": company, "is_group": 1, "parent_cost_center": ("is", "not set")}
			)
			for name, parent, group in (
				("Operations", root, 1),
				("Plant 1", acc(company, "Operations"), 0),
				("Plant 2", acc(company, "Operations"), 0),
				("Admin", root, 0),
			):
				frappe.get_doc(
					doctype="Cost Center", cost_center_name=name, parent_cost_center=parent, company=company, is_group=group
				).insert()
		u.mapping(company, ABBR[company], RULES, "Deterministic", "Normalized", "UAT group: reviewed.")
	for company, date, debit, credit, amount, center in POSTINGS:
		u.insert(
			dict(
				doctype="Journal Entry",
				company=company,
				posting_date=date,
				user_remark="UAT group",
				accounts=[
					dict(
						account=acc(company, account),
						cost_center=acc(company, center) if center and account not in ("Cash", "Capital Stock") else None,
						debit_in_account_currency=amount if account == debit else 0,
						credit_in_account_currency=amount if account == credit else 0,
					)
					for account in (debit, credit)
				],
			)
		)
	setup_user()
	frappe.db.commit()
	print("group built")


def setup_user():
	if not frappe.db.exists("User", PARTIAL):
		frappe.get_doc(
			doctype="User", email=PARTIAL, first_name="UAT Group Partial", send_welcome_email=0, roles=[{"role": "Accounts User"}]
		).insert(ignore_permissions=True)
	for allow, value in [("Company", NORTH), ("Company", SOUTH)] + [("Cost Center", c) for c in PARTIAL_CCS]:
		if not frappe.db.exists("User Permission", {"user": PARTIAL, "allow": allow, "for_value": value}):
			frappe.get_doc(
				doctype="User Permission", user=PARTIAL, allow=allow, for_value=value, apply_to_all_doctypes=1
			).insert(ignore_permissions=True)


# ---- verification -----------------------------------------------------------------------------
def gl(company, centers=None, ly=False):
	"""Independent P&L figure from the GL: credit - debit, closing vouchers excluded."""
	start, end = ("2025-07-01", "2025-11-30") if ly else ("2026-07-01", "2026-11-30")
	cond, args = "", [company, start, end]
	if centers is not None:
		cond = " and g.cost_center in %s"
		args.append(tuple(centers) or ("",))
	return flt(
		frappe.db.sql(
			f"""select sum(g.credit - g.debit) from `tabGL Entry` g join tabAccount a on a.name = g.account
			where g.company=%s and g.posting_date between %s and %s and g.is_cancelled=0
			and a.report_type='Profit and Loss' and g.voucher_type != 'Period Closing Voucher'{cond}""",
			args,
		)[0][0]
	)


def report(filters, user="Administrator"):
	from frappe.desk.query_report import run

	frappe.set_user(user)
	try:
		return "ok", run("Advanced Profit and Loss", filters=dict(PL, **filters), ignore_prepared_report=True)
	except frappe.PermissionError as e:
		return "denied", str(e)[:160]
	except frappe.ValidationError as e:
		return "refused", str(e)[:160]
	finally:
		frappe.set_user("Administrator")
		frappe.clear_messages()


def line(result, code, field="actual"):
	row = next((r for r in result["result"] if r.get("line_code") == code and r.get("row_kind") != "detail"), None)
	return flt(row.get(field)) if row else None


def numbers(result):
	return {round(flt(x), 2) for r in result["result"] for k, x in r.items() if isinstance(x, (int, float))}


def verify():
	assert frappe.local.site == u.SITE
	v.RESULTS.clear()
	case = "Group"
	whole = scope((HOLDING, None), (NORTH, None), (SOUTH, None))
	expected_whole = gl(HOLDING) + gl(NORTH) + gl(SOUTH)
	v.check(case, "GL: group net (hand 119,000)", 119_000, expected_whole)

	_, r = report(dict(scope=whole, group_by="Company"))
	v.check(case, "whole group: net", expected_whole, line(r, "NET_PROFIT"))
	v.check(case, "whole group: revenue", 270_000, line(r, "REV_LOCAL"))
	v.check(case, "whole group: cost of sales", 125_000, line(r, "COGS_RAW"))
	v.check(case, "whole group: last year", gl(NORTH, ly=True) + gl(SOUTH, ly=True), line(r, "NET_PROFIT", "last_year"))
	columns = [line(r, "NET_PROFIT", f"g{i}_actual") for i in range(3)]
	v.check(case, "whole group by company: columns", sorted([-5_000, 83_000, 41_000]), sorted(columns))
	v.check(case, "whole group by company: total = sum of columns", sum(columns), line(r, "NET_PROFIT"))
	singles = sum(line(report(dict(company=c))[1], "NET_PROFIT") for c in (HOLDING, NORTH, SOUTH))
	v.check(case, "whole group = sum of single-company runs", singles, line(r, "NET_PROFIT"))

	_, r = report(dict(scope=scope((HOLDING, None), (NORTH, None))))
	v.check(case, "South excluded", gl(HOLDING) + gl(NORTH), line(r, "NET_PROFIT"))

	north_wo_p2 = [acc(NORTH, "Plant 1"), acc(NORTH, "Admin")]
	_, r = report(dict(scope=scope((HOLDING, None), (NORTH, north_wo_p2), (SOUTH, None)), group_by="Cost Center"))
	v.check(case, "North Plant 2 excluded", gl(HOLDING) + gl(NORTH, north_wo_p2) + gl(SOUTH), line(r, "NET_PROFIT"))
	v.check(case, "North Plant 2 excluded (hand 84,000)", 84_000, line(r, "NET_PROFIT"))
	v.check(case, "North Plant 2 figure absent", False, 35_000 in numbers(r))

	both = [acc(NORTH, "Operations"), acc(NORTH, "Plant 1")]
	state, r = report(dict(scope=scope((NORTH, both))))
	v.check(case, "parent + child selected: counted once", gl(NORTH, [acc(NORTH, "Plant 1"), acc(NORTH, "Plant 2")]), line(r, "NET_PROFIT"))
	v.check(case, "parent + child selected: note", True, "counted once" in (r.get("message") or ""))

	_, r = report(dict(scope=whole, group_by="Business Unit"))
	bu = [line(r, "NET_PROFIT", f"g{i}_actual") for i in range(5)]
	v.check(case, "by business unit: 5 columns (Main, 2x Operations, 2x Admin)", sorted([-5_000, 95_000, -12_000, 50_000, -9_000]), sorted(bu))
	v.check(case, "by business unit: total = sum of columns", sum(bu), line(r, "NET_PROFIT"))

	# ---- restricted user: North and South only, cost centers Plant 1 - AFN and Admin - AFSO
	case = "Group partial user"
	allowed = gl(NORTH, [PARTIAL_CCS[0]]) + gl(SOUTH, [PARTIAL_CCS[1]])
	v.check(case, "GL: allowed part (hand 51,000)", 51_000, allowed)
	v.check(case, "whole group (Holding not allowed)", "denied", report(dict(scope=whole), PARTIAL)[0])
	v.check(case, "single company Holding", "denied", report(dict(company=HOLDING), PARTIAL)[0])
	state, r = report(dict(scope=scope((NORTH, None), (SOUTH, None)), group_by="Company", show_detail=1), PARTIAL)
	v.check(case, "North + South: runs", "ok", state)
	if state == "ok":
		v.check(case, "North + South: net is the allowed part only", allowed, line(r, "NET_PROFIT"))
		v.check(case, "North + South: last year only Plant 1 - AFN", gl(NORTH, [PARTIAL_CCS[0]], ly=True), line(r, "NET_PROFIT", "last_year"))
		leaked = numbers(r) & {83_000, 41_000, 35_000, 20_000, 119_000, 124_000, 270_000, 125_000}
		v.check(case, "no company total, Plant 2 or group figure in the result", set(), leaked)
		details = [d for d in r["result"] if d.get("row_kind") == "detail"]
		v.check(case, "detail rows present, each with its cost center", True, bool(details) and all(d.get("cost_center") for d in details))
		v.check(case, "detail rows sum to the allowed net", allowed, sum(flt(d.get("actual")) * (1 if d.get("line_code", "").startswith("REV") else -1) for d in details))
		v.check(case, "detail rows: no cost center outside the allowed set", True, all(d.get("cost_center") in PARTIAL_CCS for d in details))
	v.check(case, "North Plant 2 asked explicitly", "denied", report(dict(scope=scope((NORTH, [acc(NORTH, "Plant 2")]))), PARTIAL)[0])
	state, r = report(dict(scope=scope((NORTH, None), (SOUTH, None)), group_by="Business Unit"), PARTIAL)
	v.check(case, "by business unit: total still the allowed part", allowed, line(r, "NET_PROFIT") if state == "ok" else state)

	# Prepared Report: what the background job runs, as the owner
	from frappe.core.doctype.prepared_report.prepared_report import make_prepared_report
	from frappe.desk.query_report import generate_report_result

	filters = dict(PL, scope=scope((NORTH, None), (SOUTH, None)))
	frappe.set_user(PARTIAL)
	try:
		doc = frappe.get_doc("Prepared Report", make_prepared_report("Advanced Profit and Loss", filters)["name"])
		out = generate_report_result(report=frappe.get_doc("Report", "Advanced Profit and Loss"), filters=doc.filters, user=doc.owner)
		v.check(case, "Prepared Report as the user: allowed part only", allowed, line(out, "NET_PROFIT"))
		doc = frappe.get_doc("Prepared Report", make_prepared_report("Advanced Profit and Loss", dict(PL, scope=whole))["name"])
		try:
			generate_report_result(report=frappe.get_doc("Report", "Advanced Profit and Loss"), filters=doc.filters, user=doc.owner)
			v.check(case, "Prepared Report as the user: whole group", "denied", "ok")
		except frappe.PermissionError:
			v.check(case, "Prepared Report as the user: whole group", "denied", "denied")
	finally:
		frappe.set_user("Administrator")
		frappe.clear_messages()
	frappe.db.rollback()  # reading only; drops the Prepared Report rows made above

	for res in v.RESULTS:
		print(f"{ {True: 'PASS', False: 'FAIL', None: 'INFO'}[res['ok']] } | {res['case']} | {res['check']} | expected {res['expected']} | actual {res['actual']}")
	print(f"\n{sum(1 for x in v.RESULTS if x['ok'])} passed, {sum(1 for x in v.RESULTS if x['ok'] is False)} failed")
