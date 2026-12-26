"""Two users at the same moment, on two database connections: applying a plan, and releasing it.
A script and not a unit test, because it commits. Only on a test site, from the folder `sites`:

	../env/bin/python ../apps/financial_budget/financial_budget/tests/uat_plan_race.py <site>
"""

import multiprocessing
import sys
import time

import frappe

from financial_budget.financial_budget import revenue_plan
from financial_budget.tests import revenue_source as t

MONTHS = (t.JAN, "2027-02-28")
fork = multiprocessing.get_context("fork")


def connect():
	frappe.init(site=sys.argv[1], sites_path=".")
	frappe.connect()
	frappe.set_user("Administrator")
	frappe.flags.mute_messages = True
	source = t.Source()
	revenue_plan.source_reader = lambda: source


def user(out, work, args, gate=None):
	connect()
	if gate:
		for doctype in ("Plan Version", "Plan Release", "Revenue Plan Request"):
			frappe.db.count(doctype)  # the database keeps showing this moment to the whole request
		gate.wait()
	try:
		said = work(*args)
		if gate:
			time.sleep(1)  # the other one is waiting now
		frappe.db.commit()
		out.put(("done", said))
	except Exception as error:
		frappe.db.rollback()
		out.put((type(error).__name__, str(error)[:200]))
	frappe.destroy()


def run(work, *calls):
	"""`work` once for each call, in a process of its own; all of them at the same moment."""
	out, gate = fork.Queue(), fork.Barrier(len(calls)) if len(calls) > 1 else None
	processes = [fork.Process(target=user, args=(out, work, args, gate)) for args in calls]
	for process in processes:
		process.start()
	answers = [out.get(timeout=90) for _ in processes]
	for process in processes:
		process.join()
	return answers


def alone(work, *args):
	((how, said),) = run(work, args)
	assert how == "done", said
	return said


def base():
	frappe.db.set_single_value("Financial Budget Settings", "separate_plan_approver", 0)
	if not frappe.db.exists("Revenue Budget Mapping", {"company": t.COMPANY}):
		t.setup()


def new_plan(scenario):
	name = t.plan(scenario=scenario).name
	return name, revenue_plan.preview(name, *MONTHS)["fingerprint"]


def apply(plan, fingerprint, request):
	return revenue_plan.apply_approved_plan(plan, *MONTHS, fingerprint, request_id=request)


def details(plan):
	return tuple(
		frappe.db.count(d, {"plan_version": plan}) for d in ("Revenue Plan Detail", "Revenue Plan Request")
	)


def new_release(scenario):
	doc = t.plan(scenario=scenario)
	t.apply(doc)
	return t.limits(t.approve(doc)).name


def submit(name):
	frappe.get_doc("Plan Release", name).submit()


def in_force():
	releases = frappe.get_all("Plan Release", {"company": t.COMPANY, "status": "Active"}, pluck="name")
	twice = frappe.db.sql(
		"""select b.cost_center, a.account from `tabBudget` b join `tabBudget Account` a on a.parent = b.name
		where b.company = %s and b.docstatus = 1 group by b.cost_center, a.account having count(*) > 1""",
		t.COMPANY,
	)
	return len(releases), len(twice)


def main():
	alone(base)
	stamp, failed = time.strftime("%H%M%S"), 0

	def check(title, answers, state, expected):
		nonlocal failed
		good = state == expected
		failed += not good
		print("OK  " if good else "FAIL", title, state, *(f"\n\t{how}: {said}" for how, said in answers))

	plan, seen = alone(new_plan, f"{stamp} one user")
	alone(apply, plan, seen, plan)
	once = alone(details, plan)  # what one user writes when nobody else is there
	plan, seen = alone(new_plan, f"{stamp} same")
	check("one request sent twice", run(apply, *[(plan, seen, plan)] * 2), alone(details, plan), once)
	plan, seen = alone(new_plan, f"{stamp} two")
	check(
		"two users apply one preview",
		run(apply, (plan, seen, f"{plan} a"), (plan, seen, f"{plan} b")),
		alone(details, plan),
		once,
	)
	first, second, third = (alone(new_release, f"{stamp} {name}") for name in "ABC")
	check("two plans released together", run(submit, (first,), (second,)), alone(in_force), (1, 0))
	check("one release submitted twice", run(submit, (third,), (third,)), alone(in_force), (1, 0))
	sys.exit(failed)


if __name__ == "__main__":
	main()
