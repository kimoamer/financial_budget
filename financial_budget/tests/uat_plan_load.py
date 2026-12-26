"""Many items for two customers and two months: preview, apply, review, release and read, with the time of each.
Nothing is kept. Only on a test site, from the folder `sites`:

	../env/bin/python ../apps/financial_budget/financial_budget/tests/uat_plan_load.py <site> [items]
"""

import sys
import time

import frappe

from financial_budget.api.epm_v1 import read_released_plan
from financial_budget.financial_budget import revenue_plan
from financial_budget.tests import revenue_source as t

MONTHS = (t.JAN, "2027-02-28")


def rows(count):
	groups, out = list(t.ITEMS.values()), []
	for i in range(count):
		code, t.ITEMS[f"FSP-L{i:04}"] = f"FSP-L{i:04}", groups[i % 2]
		t.make("Item", code, item_code=code, item_group=t.ITEMS[code], stock_uom="Nos", is_stock_item=0)
		for month in (t.JAN, t.FEB):
			item = {"item_code": code, "item_group": t.ITEMS[code]}
			for customer in t.CUSTOMERS:
				key = f"{code}-{customer}"
				out.append(t.sale(month, code, customer, 1000.0 + i))
				out.append(
					t.row(
						month, "LINE_DISCOUNT", key, -33.33, customer=customer, sales_channel="LOCAL", **item
					)
				)
			cost = -700.0 - i
			sold = t.row(month, "COGS", code, cost, **item)
			out.append(sold)
			for part, share in (("Raw", 0.5), ("Packing", 0.3), ("Wages", 0.2)):
				value = round(share * cost, 2)
				out.append(
					t.row(
						month,
						"COGS",
						f"{code}-{part}",
						value,
						"COMPONENT",
						sold["source_key"],
						component=part,
					)
				)
	return [*out, *(t.cost(m, "SELLING", "FREIGHT", -9000, "5201", "S01") for m in (t.JAN, t.FEB))]


def queries():
	return int(frappe.db.sql("show session status like 'Questions'")[0][1])


def timed(title, work, *args, **values):
	start, before = time.time(), queries()
	out = work(*args, **values)
	print(f"{title:24}{time.time() - start:7.2f} s{queries() - before:7} queries", flush=True)
	return out


def posted(answer):
	return round(sum(r["signed_base_amount"] for r in answer["rows"] if r["layer"] == "POSTING"), 2)


def main():
	frappe.init(site=sys.argv[1], sites_path=".")
	frappe.connect()
	frappe.set_user("Administrator")
	frappe.flags.mute_messages = True
	frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 0)
	if not frappe.db.exists("Revenue Budget Mapping", {"company": t.COMPANY}):
		t.setup()
	source = t.Source(rows(int(sys.argv[2]) if len(sys.argv) > 2 else 300))
	revenue_plan.source_reader = lambda: source
	print(len(source.rows), "source rows")
	doc = t.plan(scenario="Load")
	seen = timed("preview", revenue_plan.preview, doc.name, *MONTHS)
	assert not seen["blocked"], seen["issues"][:3]
	timed("apply", revenue_plan.apply_approved_plan, doc.name, *MONTHS, seen["fingerprint"])
	doc.reload()
	timed("review and approve", t.approve, doc)
	release = timed("prepare the limits", t.limits, doc)
	timed("release", release.submit)
	args = (t.COMPANY, *MONTHS, release.name)
	answer = timed("read", read_released_plan, *args)
	timed("read after allocation", read_released_plan, *args, view="AFTER")
	expected = round(sum(r["signed_base_amount"] for r in source.rows if r["layer"] == "POSTING"), 2)
	assert posted(answer) == expected, (posted(answer), expected)
	print(answer["status"], len(answer["rows"]), "rows,", expected)
	frappe.db.rollback()


if __name__ == "__main__":
	main()
