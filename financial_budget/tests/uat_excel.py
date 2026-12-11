"""Real Excel downloads over HTTP from a disposable UAT site, parsed with openpyxl.

Two steps, both on the disposable site only:

	bench --site afs-test.local execute financial_budget.tests.uat_excel.setup_users
	AFS_UAT_PASSWORD=... AFS_ADMIN_PASSWORD=... AFS_UAT_URL=http://127.0.0.1:8011 AFS_UAT_HOST=afs-test.local \\
		env/bin/python apps/financial_budget/financial_budget/tests/uat_excel.py <output dir>

The second step logs in as each UAT user (test passwords set by the tester, never stored here),
calls the same endpoint as the report's Export > Excel menu (frappe.desk.query_report.export_query),
saves the .xlsx files and checks: numbers are numeric cells, the period and filters are the ones
asked for, and every user gets only what the screen gives them.
"""

import io
import json
import os
import sys

COMPANY = "AFS Manufacturing Co"
TREASURY = "uat.amc.treasury@example.com"
GROUP = "uat.group.finance@example.com"  # Accounts User on AFS Manufacturing Co and AFS Scale Co
SCALE = "AFS Scale Co"


def setup_users():
	"""Adds a Treasury Manager (+ Accounts User) UAT user: the stock role that may export the Cash Flow Statement."""
	import frappe

	if not frappe.db.exists("User", TREASURY):
		frappe.get_doc(
			doctype="User",
			email=TREASURY,
			first_name="UAT Treasury",
			send_welcome_email=0,
			roles=[{"role": "Treasury Manager"}],
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", TREASURY)
	if "Accounts User" not in [r.role for r in user.roles]:
		user.append_roles("Accounts User")  # Treasury Manager alone cannot read Company
		user.save(ignore_permissions=True)
	if not frappe.db.exists("User Permission", {"user": TREASURY, "allow": "Company"}):
		frappe.get_doc(doctype="User Permission", user=TREASURY, allow="Company", for_value=COMPANY).insert(
			ignore_permissions=True
		)
	if not frappe.db.exists("User", GROUP):
		frappe.get_doc(
			doctype="User", email=GROUP, first_name="UAT Group Finance", send_welcome_email=0, roles=[{"role": "Accounts User"}]
		).insert(ignore_permissions=True)
	for company in (COMPANY, SCALE):
		if not frappe.db.exists("User Permission", {"user": GROUP, "allow": "Company", "for_value": company}):
			frappe.get_doc(doctype="User Permission", user=GROUP, allow="Company", for_value=company).insert(
				ignore_permissions=True
			)
	frappe.db.commit()


PL = dict(company=COMPANY, fiscal_year="AMC 2026-2027", month=5, view="YTD", show_plan=1, show_last_year=1)
PL_NOV = dict(PL, view="Month")
BS = dict(company=COMPANY, date="2026-11-30", show_plan=1, show_last_year=1)
CASH = dict(
	company=COMPANY, from_date="2026-07-01", to_date="2026-11-30", view="Financial Statement", show_last_year=1
)

SCOPE = json.dumps(
	[
		{"company": COMPANY},
		{"company": SCALE, "cost_centers": ["Business Unit A - ASC", "Business Unit B - ASC"], "unassigned": 0},
	]
)
COMBINED = dict(PL, group_by="Company", scope=SCOPE)
BY_BU = dict(PL, company=SCALE, group_by="Business Unit", show_plan=0)
PARTIAL = "uat.group.partial@example.com"  # see uat_group
GROUP_PL = dict(PL, company=None, show_plan=0, group_by="Company", scope=json.dumps([{"company": c} for c in ("AFS Holding", "AFS North", "AFS South")]))
PARTIAL_PL = dict(GROUP_PL, scope=json.dumps([{"company": "AFS North"}, {"company": "AFS South"}]))

# (user, report, filters, expectation) -- expectation: dict of label -> {column header: value}, or "denied"
CASES = [
	("uat.amc.full@example.com", "Advanced Profit and Loss", PL, {
		"Net Profit": {"Actual": 30150, "Plan": 50000, "Last Year Actual": 240000},
		"Local Sales": {"Actual": 114000, "Plan": 500000, "Last Year Actual": 300000},
		"Gross Profit": {"Actual": 101200},
	}),
	("uat.amc.full@example.com", "Advanced Profit and Loss", PL_NOV, {
		"Net Profit": {"Actual": -2000, "Last Year Actual": -60000},
		"Depreciation": {"Actual": 2000},
	}),
	("uat.amc.full@example.com", "Advanced Balance Sheet", BS, {
		"Total Assets": {"Actual": 1930150},
		"Cash on Hand and at Banks": {"Actual": 1763150},
		"Net Profit / Loss for the Year": {"Actual": 30150},
		"Unclosed Prior Years Profit / Loss": {"Actual": 60000},
	}),
	(TREASURY, "Cash Flow Statement", CASH, {
		"Net Cash from Operating Activities": {"Actual Cash Flow": 87150, "Last Year": 240000},
		"Closing Cash (General Ledger)": {"Actual Cash Flow": 1763150, "Last Year": 1390000},
		"AMC Customer Collections": {"Revised Plan": 300000, "Actual Cash Flow": 293000},
	}),
	("uat.amc.sales@example.com", "Advanced Profit and Loss", PL, {"Net Profit": {"Actual": -18000}}),
	("uat.amc.sales@example.com", "Advanced Balance Sheet", BS, "denied"),
	("uat.alt.only@example.com", "Advanced Profit and Loss", PL, "denied"),
	("uat.amc.norole@example.com", "Advanced Profit and Loss", PL, "denied"),
	("uat.amc.full@example.com", "Cash Flow Statement", CASH, "denied"),  # Cash Viewer: no export right
	# flexible scope: AMC whole + ASC BU A and BU B; independent figures from uat_performance's posting log
	(GROUP, "Advanced Profit and Loss", COMBINED, {
		"Net Profit": {f"{COMPANY}: Actual": 30150, f"{SCALE}: Actual": 1932300, "Total: Actual": 1962450},
	}),
	(GROUP, "Advanced Profit and Loss", BY_BU, {
		"Net Profit": {
			"Business Unit A - ASC: Actual": 763500,
			"Business Unit B - ASC: Actual": 1168800,
			"Business Unit C - ASC: Actual": 3016700,
			"Shared Services - ASC: Actual": -7582400,
			"Total: Actual": -2633400,
		},
	}),
	("uat.amc.full@example.com", "Advanced Profit and Loss", COMBINED, "denied"),  # no access to AFS Scale Co
	("uat.amc.sales@example.com", "Advanced Profit and Loss", dict(PL, group_by="Business Unit"), {
		"Net Profit": {"Total: Actual": -18000},
	}),
	# parent company group (uat_group.build): AFS Holding > AFS North, AFS South
	("Administrator", "Advanced Profit and Loss", GROUP_PL, {
		"Net Profit": {"AFS Holding: Actual": -5000, "AFS North: Actual": 83000, "AFS South: Actual": 41000, "Total: Actual": 119000},
		"Local Sales": {"Total: Actual": 270000},
	}),
	# North and South only, cost centers Plant 1 - AFN and Admin - AFSO
	(PARTIAL, "Advanced Profit and Loss", PARTIAL_PL, {
		"Net Profit": {"AFS North: Actual": 60000, "AFS South: Actual": -9000, "Total: Actual": 51000},
	}),
	(PARTIAL, "Advanced Profit and Loss", GROUP_PL, "denied"),  # AFS Holding not allowed
]
LEAKS = {  # user -> figures that must never be in the file
	"uat.amc.sales@example.com": {30150},
	PARTIAL: {83000, 41000, 35000, 20000, 119000, 270000, 125000},
}


def main(out_dir):
	import openpyxl
	import requests

	url, host, password = os.environ["AFS_UAT_URL"], os.environ["AFS_UAT_HOST"], os.environ["AFS_UAT_PASSWORD"]
	os.makedirs(out_dir, exist_ok=True)
	results = []
	sessions = {}
	for user, report, filters, expect in CASES:
		s = sessions.get(user)
		if s is None:
			s = sessions[user] = requests.Session()
			s.headers["Host"] = host
			r = s.post(f"{url}/api/method/login", data={"usr": user, "pwd": os.environ["AFS_ADMIN_PASSWORD"] if user == "Administrator" else password}, timeout=60)
			r.raise_for_status()
		r = s.post(
			f"{url}/api/method/frappe.desk.query_report.export_query",
			data={
				"report_name": report,
				"file_format_type": "Excel",
				"filters": json.dumps(filters),
				"applied_filters": json.dumps(filters),
				"include_filters": 1,
				"include_indentation": 0,
				"visible_idx": "[]",
			},
			timeout=120,
		)
		is_xlsx = r.status_code == 200 and r.content[:2] == b"PK"
		case = dict(user=user, report=report, filters=filters, status=r.status_code, xlsx=is_xlsx, checks=[])
		if expect == "denied":
			case["ok"] = not is_xlsx
			case["error"] = (r.json().get("exc_type") if r.headers.get("content-type", "").startswith("application/json") else None)
			results.append(case)
			continue
		if not is_xlsx:
			case.update(ok=False, error=r.text[:300])
			results.append(case)
			continue
		name = f"{user.split('@')[0]}_{report.replace(' ', '_')}_{filters.get('view', '')}{filters.get('group_by', '')}.xlsx".replace(" ", "_")
		with open(os.path.join(out_dir, name), "wb") as fh:
			fh.write(r.content)
		case["file"] = name
		ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
		rows = [list(row) for row in ws.iter_rows(values_only=True)]
		header_at = next(i for i, row in enumerate(rows) if row and row[0] in ("Line", "Statement Line"))
		header = rows[header_at]
		case["filters_in_file"] = [r for r in rows[:header_at] if any(r)]
		for label, wanted in expect.items():
			row = next((r for r in rows[header_at + 1 :] if r and str(r[0]).strip() == label), None)
			for column, value in wanted.items():
				cell = row[header.index(column)] if row and column in header else None
				ok = isinstance(cell, (int, float)) and abs(cell - value) < 0.01
				case["checks"].append(dict(line=label, column=column, expected=value, cell=cell, numeric=isinstance(cell, (int, float)), ok=ok))
		amounts = [c for r in rows[header_at + 1 :] for c in r[1:] if c not in (None, "")]
		case["text_that_looks_like_numbers"] = [c for c in amounts if isinstance(c, str) and c.replace(",", "").replace(".", "").replace("-", "").isdigit()]
		case["company_total_leaked"] = any(
			isinstance(c, (int, float)) and round(c, 2) in LEAKS.get(user, ()) for r in rows for c in r
		)
		case["ok"] = all(c["ok"] for c in case["checks"]) and not case["text_that_looks_like_numbers"] and not case["company_total_leaked"]
		results.append(case)
	with open(os.path.join(out_dir, "excel_results.json"), "w") as fh:
		json.dump(results, fh, indent=1, default=str)
	print(f"{sum(1 for c in results if c['ok'])} of {len(results)} export cases passed")
	for c in results:
		print(("PASS " if c["ok"] else "FAIL ") + c["user"], c["report"], c["filters"].get("view", ""), c["status"], c.get("error") or "")
	return results


if __name__ == "__main__":
	main(sys.argv[1])
