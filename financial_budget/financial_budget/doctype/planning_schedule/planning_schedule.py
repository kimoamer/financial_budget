import frappe
from frappe import _
from frappe.desk.form.assign_to import add as assign
from frappe.model.document import Document
from frappe.utils import add_days, add_months, get_first_day, getdate, now_datetime

from financial_budget.financial_budget import planning

COPIED = ("exclusions", "rules", "adjustments")


class PlanningSchedule(Document):
	def validate(self):
		if not frappe.db.get_value("User", self.assign_to, "enabled"):
			frappe.throw(_("{0} is not an enabled user").format(self.assign_to))


def run_daily():
	for name in frappe.get_all("Planning Schedule", pluck="name"):
		schedule = frappe.get_doc("Planning Schedule", name)
		frappe.db.savepoint("planning_schedule")
		try:
			made = make_drafts(schedule)
			result = _("Made {0}").format(", ".join(made)) if made else None
		except Exception as error:
			frappe.db.rollback(save_point="planning_schedule")
			frappe.clear_messages()
			frappe.log_error(f"Planning Schedule {name}")
			result = _("Failed: {0}").format(error)
		schedule.db_set("last_run", now_datetime(), update_modified=False)
		if result:
			schedule.db_set("last_result", result, update_modified=False)


def make_drafts(schedule, today=None):
	"""The drafts that are due. A draft already made for the same closed month is never made again."""
	today = getdate(today)
	closed = last_closed_month(schedule.company, today)
	if not closed:
		return []
	made = [
		schedule.forecast and forecast(schedule, closed),
		schedule.annual and next_year(schedule, closed, today),
	]
	for name in filter(None, made):
		assign({"doctype": "Plan Version", "name": name, "assign_to": [schedule.assign_to]})
	return [name for name in made if name]


def last_closed_month(company, today):
	"""The last month end before today up to which the books are closed, within the last twelve."""
	for back in range(12):
		end = getdate(add_days(get_first_day(add_months(today, -back)), -1))
		if planning.books_closed(company, end):
			return end


def forecast(schedule, closed):
	year = planning.fiscal_year_of(schedule.company, closed)
	if not year or closed >= getdate(year.year_end_date):
		return None  # nothing left to forecast in this year
	identity = {
		"company": schedule.company,
		"fiscal_year": year.name,
		"plan_type": "Forecast",
		"scenario": schedule.forecast_scenario,
	}
	if frappe.db.exists("Plan Version", {**identity, "cutoff_date": (">=", closed), "docstatus": ("<", 2)}):
		return None
	doc = frappe.get_doc(doctype="Plan Version", cutoff_date=closed, **identity)
	source = latest(identity) or latest({**identity, "plan_type": "Budget"}, scenario=None)
	if not source:
		doc.update(baseline(schedule.company, closed))
		return doc.insert().name
	doc.method, doc.parent_version = source.method, source.name
	for table in COPIED:
		for row in source.get(table):
			over = row.get("to_date") and getdate(row.to_date) <= closed
			if not over:  # a change of closed months has done its work
				doc.append(table, frappe.copy_doc(row).as_dict(no_default_fields=True))
	if source.method == "Same Months" or source.reference_to != source.cutoff_date:
		doc.reference_from, doc.reference_to = source.reference_from, source.reference_to
	return doc.insert().name  # an average of the year so far takes in the month just closed


def latest(identity, **change):
	filters = {k: v for k, v in {**identity, **change}.items() if v}
	name = frappe.get_all(
		"Plan Version",
		filters={**filters, "docstatus": 1},
		order_by="cutoff_date desc, revision desc",
		limit=1,
	) or frappe.get_all(
		"Plan Version",
		filters={**filters, "docstatus": 0},
		order_by="cutoff_date desc, revision desc",
		limit=1,
	)
	return frappe.get_doc("Plan Version", name[0].name) if name else None


def next_year(schedule, closed, today):
	this = planning.fiscal_year_of(schedule.company, today)
	year = this and planning.fiscal_year_of(schedule.company, add_days(this.year_end_date, 1))
	if not year or getdate(add_months(year.year_start_date, -schedule.annual_months)) > today:
		return None
	identity = {
		"company": schedule.company,
		"fiscal_year": year.name,
		"plan_type": "Budget",
		"scenario": schedule.annual_scenario,
	}
	if frappe.db.exists("Plan Version", {**identity, "docstatus": ("<", 2)}):
		return None
	doc = frappe.get_doc(doctype="Plan Version", cutoff_date=closed, **identity)
	return doc.update(baseline(schedule.company, closed)).insert().name


def baseline(company, closed):
	"""The baseline that came closer to the last closed months, with reference months it can use."""
	error = planning.compare_baselines(company, closed)["error"]
	year = planning.fiscal_year_of(company, closed)
	if getdate(year.year_end_date) > closed:  # not a whole year yet: the one before it
		whole = planning.fiscal_year_of(company, add_days(year.year_start_date, -1))
	else:
		whole = year
	same, average = error["Same Months"], error["Monthly Average"]
	if whole and same is not None and (average is None or same <= average):
		return {
			"method": "Same Months",
			"reference_from": whole.year_start_date,
			"reference_to": whole.year_end_date,
		}
	return {"method": "Monthly Average", "reference_from": year.year_start_date, "reference_to": closed}
