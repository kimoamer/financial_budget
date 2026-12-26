"""A company to plan for, and a stand-in for the app Revenue Budget that answers in the shape of epm.v1.

The stand-in proves what this app does with an answer. That the real app answers so is proved by
test_revenue_integration, on a site with both."""

import copy
import json
from datetime import timedelta

import frappe
from frappe.utils import cstr, flt, get_last_day, getdate

from financial_budget.financial_budget import revenue_plan
from financial_budget.tests import fixtures

COMPANY, ABBR, YEAR = "FB Sales Plan Co", "FSP", "2027"
JAN, FEB = "2027-01-01", "2027-02-01"
ACCOUNTS = {  # number: root, name, more
	"4101": ("Income", "Sales", {}),
	"4102": ("Income", "Discounts Given", {"balance_must_be": "Debit"}),
	"5101": ("Expense", "Goods Sold", {}),
	"5201": ("Expense", "Freight", {}),
	"5202": ("Expense", "Campaign", {}),
	"5111": ("Expense", "Wages", {}),
	"5112": ("Expense", "Power", {}),
	"5113": ("Expense", "Fixed Factory Cost", {}),
	"5199": ("Expense", "Loaded on Stock", {"balance_must_be": "Credit"}),
	"5301": ("Expense", "Administration", {}),
}
ITEMS = {"FSP-A": "FSP Herbs", "FSP-B": "FSP Teas"}
CUSTOMERS = ("FSP North", "FSP South")
NO_SALES = "No sales planned in this test"


def acc(number):
	return f"{number} - {ACCOUNTS[number][1]} - {ABBR}"


def center(name):
	return f"{name} - {ABBR}"


def make(doctype, name, **values):
	if not frappe.db.exists(doctype, name):
		frappe.get_doc(doctype=doctype, **values).insert()
	return name


def year(name):
	"""The calendar year, open to this company whatever other tests did to it."""
	dates = {"year_start_date": f"{name}-01-01", "year_end_date": f"{name}-12-31"}
	found = frappe.db.get_value("Fiscal Year", dates)
	doc = frappe.get_doc("Fiscal Year", found) if found else frappe.new_doc("Fiscal Year", year=name, **dates)
	if not found:
		doc.insert()
	if doc.companies and COMPANY not in {c.company for c in doc.companies}:
		doc.append("companies", {"company": COMPANY})
		doc.save()
	return doc.name


def setup():
	make(
		"Company",
		COMPANY,
		company_name=COMPANY,
		abbr=ABBR,
		default_currency="EGP",
		country="Egypt",
		create_chart_of_accounts_based_on="Standard Template",
		chart_of_accounts="Standard",
	)
	fixtures.setup_company()  # another company, with a fiscal year of its own
	for name in ("2026", YEAR):
		year(name)
	roots = dict(
		frappe.get_all(
			"Account",
			{"company": COMPANY, "parent_account": ("is", "not set")},
			["root_type", "name"],
			as_list=True,
		)
	)
	for number, (root, name, more) in ACCOUNTS.items():
		make(
			"Account",
			acc(number),
			account_name=name,
			account_number=number,
			company=COMPANY,
			parent_account=roots[root],
			**more,
		)
	top = frappe.db.get_value(
		"Cost Center", {"company": COMPANY, "is_group": 1, "parent_cost_center": ("is", "not set")}
	)
	for name in ("S01", "S02", "P01", "A01"):
		make("Cost Center", center(name), cost_center_name=name, company=COMPANY, parent_cost_center=top)
	group = frappe.db.get_value("Item Group", {"is_group": 1, "parent_item_group": ("in", ("", None))})
	for item, name in ITEMS.items():
		make("Item Group", name, item_group_name=name, parent_item_group=group)
		make("Item", item, item_code=item, item_group=name, stock_uom="Nos", is_stock_item=0)
	for name in CUSTOMERS:
		make(
			"Customer",
			name,
			customer_name=name,
			customer_group=frappe.db.get_value("Customer Group", {"is_group": 0}),
			territory=frappe.db.get_value("Territory", {"is_group": 0}),
		)
	rule("Gross Sales", "4101", "S01")
	rule("Line Discount", "4101", "S01")
	rule("Sales Return", "4101", "S01")
	rule("Cost of Goods Sold", "5101", "S01")
	rule("Factory Cost Absorbed", "5199", None)


def rule(event, account, place, **values):
	return frappe.get_doc(
		dict(
			doctype="Revenue Budget Mapping",
			company=COMPANY,
			event=event,
			account=acc(account),
			center_source="This Rule" if place else "Product",
			cost_center=place and center(place),
			**values,
		)
	).insert()


def row(month, event, key, amount, layer="POSTING", parent=None, **values):
	out = dict.fromkeys(
		f for f in revenue_plan.FIELDS if f not in ("mapping_rule", "statement_rule", "component")
	)
	source_key = f"RB|{key}|{event}|{layer}|{month}"
	out.update(
		source_key=source_key,
		root_key=parent or source_key,
		parent_key=parent,
		layer=layer,
		event=event,
		source_doctype="Customer",
		source_name=CUSTOMERS[0],
		source_row_id=key,
		revision=1,
		period_start=month,
		source_currency="EGP",
		source_amount=amount,
		exchange_rate=1.0,
		signed_base_amount=amount,
		coverage="COMPLETE",
	)
	for field in ("account", "original_cost_center"):
		if values.get(field):
			values[field] = (acc if field == "account" else center)(values[field])
	out.update(values)
	return out


def sale(month, item, customer, amount, **values):
	return row(
		month,
		"SALES_GROSS",
		f"{item}-{customer}",
		amount,
		item_code=item,
		item_group=ITEMS[item],
		customer=customer,
		**{"sales_channel": "Local", "coverage": "ACCOUNT_PENDING", **values},
		sales_row_id=f"{item}-{customer}",
		product_cost_center=center("S01"),
	)


def quantity(row):
	"""The quantity of a sale: a row of its own, which is never added to money."""
	key = row["source_key"].replace("SALES_GROSS|POSTING", "SALES_QTY|DRIVER")
	more = dict(
		source_key=key, parent_key=None, root_key=row["source_key"], layer="DRIVER", event="SALES_QTY"
	)
	return dict(
		row,
		**more,
		qty=row["signed_base_amount"] / 10,
		uom="Nos",
		source_amount=None,
		signed_base_amount=None,
	)


def cost(month, event, key, amount, account, place, **values):
	return row(month, event, key, amount, account=account, original_cost_center=place, **values)


def two_months():
	"""The two months of the specification's own sample: profit 6,800 and then 3,000."""
	out = []
	for month, sales, sold, freight in (
		(JAN, (9000, 6000, 6000, 9000), 19600, 1200),
		(FEB, (6000, 4000, 4000, 6000), 12800, 1800),
	):
		places = [(i, c) for i in ITEMS for c in CUSTOMERS]
		sold_rows = [
			sale(month, item, customer, amount)
			for (item, customer), amount in zip(places, sales, strict=True)
		]
		out += [*sold_rows, *map(quantity, sold_rows)]
		out.append(
			row(
				month,
				"COGS",
				"FSP-A",
				-sold,
				item_code="FSP-A",
				item_group="FSP Herbs",
				coverage="ACCOUNT_PENDING",
			)
		)
		shipping = cost(month, "SELLING_EXPENSE", "FREIGHT", -freight, "5201", "S01")
		out += [
			shipping,
			*(
				row(
					month,
					"SELLING_SHARE",
					f"FREIGHT-{c}",
					-freight / 2,
					"ATTRIBUTION",
					shipping["source_key"],
					item_code="FSP-A",
					customer=c,
					account="5201",
					original_cost_center="S01",
					receiving_cost_center=center("S01"),
				)
				for c in CUSTOMERS
			),
		]
		out.append(cost(month, "SELLING_EXPENSE", "CAMPAIGN", -2000, "5202", "S01"))
		out += [
			cost(month, "FACTORY_EXPENSE", k, -v, a, "P01")
			for k, v, a in (("WAGES", 5000, "5111"), ("POWER", 2000, "5112"), ("FIXED", 3400, "5113"))
		]
		out.append(
			row(
				month,
				"ABSORPTION",
				"LOADED",
				10000,
				original_cost_center="P01",
				statement_line="LABOR_ABSORBED",
				coverage="ACCOUNT_PENDING",
			)
		)
	return out


class Source:
	"""Answers for the months asked. Change `rows`, `issues` or `cost` to change the plan of the other app."""

	def __init__(self, rows=None):
		self.rows, self.issues, self.calls, self.cost = (
			two_months() if rows is None else rows,
			[],
			0,
			"ICP-R1",
		)

	def __call__(self, company, start, end, *, manifest=None):
		self.calls += 1
		rows = [
			copy.deepcopy(r)
			for r in self.rows
			if getdate(start) <= getdate(r["period_start"]) <= getdate(end)
		]
		months = sorted({cstr(r["period_start"]) for r in rows})
		found = [dict(i, ref=i.get("ref")) for i in self.issues if i["period_start"] in months]
		return {
			"schema_version": "epm.v1",
			"company": company,
			"period_start": cstr(start),
			"period_end": cstr(end),
			"fiscal_year": [year(YEAR)],
			"currency": "EGP",
			"precision": 2,
			"view": None,
			"policy_id": "TEST.POLICY.1",
			"manifest": {
				"schema_version": "epm.v1",
				"months": [
					{
						"period_start": m,
						"sales": [
							{"doctype": "Customer", "name": CUSTOMERS[0], "revision": 1, "series": "S"}
						],
						"commercial": [],
						"cost": {
							"doctype": "Item Cost Plan",
							"name": self.cost,
							"revision": 1,
							"fingerprint": "1",
						},
					}
					for m in months
				],
				"fingerprint": "1",
			},
			"status": "EMPTY"
			if not rows
			else "PARTIAL"
			if any(i["severity"] == "ERROR" for i in found)
			else "COMPLETE",
			"fingerprint": "1",
			"rows": rows,
			"issues": found,
		}


def plan(**values):
	"""A draft for 2027 made in 2026: no month of it is closed and the baseline is empty."""
	return frappe.get_doc(
		dict(
			dict(
				doctype="Plan Version",
				company=COMPANY,
				fiscal_year=year(YEAR),
				scenario="Base",
				method="Monthly Average",
				cutoff_date="2026-11-30",
				reference_from="2026-01-01",
				reference_to="2026-11-30",
			),
			**values,
		)
	).insert()


def apply(doc, start=JAN, end="2027-02-28", **values):
	seen = revenue_plan.preview(doc.name, start, end)
	answer = revenue_plan.apply_approved_plan(doc.name, start, end, seen["fingerprint"], **values)
	doc.reload()
	return seen, answer


def other_months(doc):
	"""Say in the plan that the months nobody planned have no sales. An empty month is a mistake until then."""
	if doc.doctype != "Plan Version" or "have no sales in the plan" not in (doc.problems or ""):
		return
	last = max(stored(doc))
	after = cstr(getdate(month_end(last)) + timedelta(days=1))
	places = {
		(r.account, r.cost_center)
		for r in doc.rules
		if r.origin and frappe.get_cached_value("Account", r.account, "root_type") == "Income"
	}
	for account, place in places:
		more = dict(account=account, cost_center=place, method="Monthly Amount", amount=0, source=NO_SALES)
		doc.append("rules", dict(more, from_date=after, to_date=f"{YEAR}-12-31"))
	doc.save()


def accept(doc):
	other_months(doc)
	if doc.gaps:
		doc.update({"gaps_accepted": 1, "gaps_reason": "Test"})
		doc.save()
	return doc


def approve(doc):
	accept(doc).send_for_review()
	doc.submit()
	return doc


def limits(doc):
	new = frappe.get_doc(doctype="Plan Release", plan_version=doc.name).insert()
	return accept(new)


def cells(doc, month=None):
	"""{(account number, cost center): amount} of the plan lines, natural sign."""
	return {
		(r.account.split(" ")[0], r.cost_center.split(" ")[0]): flt(r.amount, 2)
		for r in frappe.get_all(
			"Plan Line Item",
			{"plan_version": doc.name, "from_date": month or JAN},
			["account", "cost_center", "amount"],
		)
	}


def month_end(month):
	return cstr(get_last_day(month))


def stored(doc):
	return json.loads(doc.revenue_months or "{}")
