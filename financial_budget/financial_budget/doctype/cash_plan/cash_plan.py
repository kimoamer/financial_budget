import frappe
from frappe import _
from frappe.utils import flt, getdate

from financial_budget.financial_budget import cash_plan as engine
from financial_budget.financial_budget import release
from financial_budget.financial_budget.doctype.plan_version.plan_version import check_whole_ledger

SHEET, ADJUSTMENT = "Budgeted Balance Sheet", "Cash Flow Planning Adjustment"
BUDGET, REVISION = "Cash Budget", "Cash Budget Revision"  # of Cash Management, when it is installed
DIRECTION = {engine.RECEIPT: "Inflow", engine.PAYMENT: "Outflow"}


class CashPlan(release.Reviewed):
	"""Submitting puts the planned balance sheet, and the Cash Budget if chosen, in place of those of the plan
	before. Cancelling puts those back."""

	def validate(self):
		check_whole_ledger()
		plan = frappe.get_doc("Plan Version", self.plan_version)
		for field in ("company", "fiscal_year", "scenario", "cutoff_date", "currency"):
			self.set(field, plan.get(field))
		if not frappe.db.exists("Cash Timing", self.company):
			frappe.throw(_("Set up Cash Timing for {0} first").format(self.company))
		for row in self.get("items"):
			engine.check_account(self.company, _("Row {0}").format(row.idx), row.account)
			if frappe.get_cached_value("Account", row.account, "account_type") in engine.CASH_TYPES:
				frappe.throw(_("Row {0}: choose what the money changes, not a cash account").format(row.idx))
		if self._action == "submit":
			# two plans of one company wait for each other
			frappe.db.get_value("Company", self.company, "name", for_update=True)
		self.previous_plan = self.active_plan()
		self.previous = frappe.get_doc("Cash Plan", self.previous_plan) if self.previous_plan else None
		result = self.result = engine.CashPlan(self, plan, frappe.get_doc("Cash Timing", self.company)).run()
		self.set("months", result.rows)
		self.set("lines", result.lines())
		self.lowest_cash = min(row["closing"] for row in result.rows)
		self.closing_cash = result.rows[-1]["closing"]
		self.after_year = flt(result.after_year, result.digits)
		self.check_plan(plan, result)
		self.check_sheet(result)
		self.cash_budget = self.cash_budget_revision = None
		if self.to_treasury:
			self.check_treasury(result)
		elif self.previous and self.previous.cash_budget:
			result.problems.append(
				_("{0} set the Cash Budget {1}. Choose to set it here too, or it would stay as it is").format(
					self.previous_plan, self.previous.cash_budget
				)
			)
		before, key = self.get_doc_before_save(), result.fingerprint()
		if self._action == "submit" and before and before.fingerprint != key:
			frappe.throw(_("The figures changed since the last save. Save, review them, then submit"))
		self.fingerprint = key
		self.review(result)

	def active_plan(self):
		return frappe.db.get_value(
			"Cash Plan",
			{
				**{f: self.get(f) for f in ("company", "fiscal_year", "scenario")},
				"status": "Active",
				"docstatus": 1,
			},
		)

	def check_plan(self, plan, result):
		super().check_plan(plan, result)
		if plan.plan_type != "Budget":
			result.problems.append(
				_("{0} is a forecast. Its cash is shown here, and it does not replace the budget").format(
					plan.name
				)
			)

	def check_sheet(self, result):
		other = frappe.db.get_value(
			SHEET,
			{
				**{f: self.get(f) for f in ("company", "fiscal_year", "scenario")},
				"docstatus": 1,
				"name": ("!=", self.previous.balance_sheet if self.previous else ""),
			},
		)
		if other:
			result.problems.append(
				_("{0} is in force and was not made by a Cash Plan. Cancel it first").format(other)
			)
		# entered by hand, they would count the same movements a second time
		by_hand = frappe.get_all(
			ADJUSTMENT,
			filters={
				"company": self.company,
				"scenario": self.scenario,
				"docstatus": 1,
				"posting_date": ("between", [result.months[0][0], result.months[-1][1]]),
				"budgeted_balance_sheet": ("is", "not set"),
			},
			pluck="name",
		)
		if by_hand:
			result.problems.append(
				_(
					"Cash Flow Planning Adjustments entered by hand would count twice. Cancel them first: {0}"
				).format(release.listed(by_hand))
			)
		self.check_rights(result, SHEET, ADJUSTMENT)

	def check_rights(self, result, *doctypes):
		for doctype in doctypes:
			for right in ("create", "submit", *(["cancel"] if self.previous else [])):
				if not frappe.has_permission(doctype, right):
					result.problems.append(_("You need the right to {0} {1}").format(_(right), _(doctype)))

	# the Cash Budget of Cash Management

	def check_treasury(self, result):
		if not frappe.db.exists("DocType", BUDGET):
			frappe.throw(_("The Cash Budget needs the app ERPNext Cash Management on this site"))
		self.check_rights(result, BUDGET, REVISION)
		if self.scenario not in frappe.get_meta(BUDGET).get_options("scenario").split("\n"):
			result.problems.append(_("The Cash Budget has no scenario {0}").format(self.scenario))
		used = {(line["category"], DIRECTION[line["direction"]]) for line in result.lines()}
		known = {
			c.name: c
			for c in frappe.get_all(
				"Liquidity Category",
				filters={"name": ("in", [c for c, _d in used] or [""])},
				fields=["name", "direction", "enabled"],
			)
		}
		wrong = [
			c for c, d in sorted(used) if c not in known or not known[c].enabled or known[c].direction != d
		]
		if wrong:
			result.problems.append(
				_("Not an enabled Liquidity Category of the same direction: {0}").format(
					release.listed(wrong)
				)
			)
		start, end = result.months[result.open[0]][0], result.months[-1][1]
		mine = self.previous.cash_budget if self.previous else None
		for budget in frappe.get_all(
			BUDGET,
			filters={
				"company": self.company,
				"scenario": self.scenario,
				"docstatus": 1,
				"start_date": ("<=", end),
				"end_date": (">=", start),
			},
			fields=["name", "start_date", "control_mode"],
		):
			if budget.name != mine:
				result.problems.append(
					_("{0} covers these months and was not made by a Cash Plan. Cancel it first").format(
						budget.name
					)
				)
			elif getdate(budget.start_date) > start:
				result.problems.append(_("{0} starts after the first open month").format(budget.name))
			else:
				self.cash_budget, self.control_mode = budget.name, budget.control_mode

	def write_treasury(self):
		"""A first plan makes a Cash Budget. A later one revises it, which keeps what was already spent from it."""
		result, planned = self.result, {}
		for line in result.lines():
			key = (getdate(line["to_date"]), line["category"])
			planned[key] = planned.get(key, 0.0) + line["amount"]
		start_of = {end: start for start, end in result.months}
		first = result.months[result.open[0]][0]
		if not self.cash_budget:
			direction = {line["category"]: DIRECTION[line["direction"]] for line in result.lines()}
			budget = frappe.get_doc(
				doctype=BUDGET,
				company=self.company,
				fiscal_year=self.fiscal_year,
				start_date=first,
				end_date=result.months[-1][1],
				period="Monthly",
				budget_type="Full",
				currency=self.currency,
				dimension_basis="None",
				scenario=self.scenario,
				control_mode=self.control_mode,
				budget_lines=[
					{
						"period_start_date": start_of[end],
						"period_end_date": end,
						"liquidity_category": category,
						"direction": direction[category],
						"planned_amount": amount,
					}
					for (end, category), amount in planned.items()
				],
			).insert()
			budget.submit()
			self.db_set("cash_budget", budget.name)
		else:
			budget = frappe.get_doc(BUDGET, self.cash_budget)
			now = {}
			for row in budget.budget_lines:
				if getdate(row.period_start_date) >= first:
					key = (getdate(row.period_end_date), row.liquidity_category)
					now[key] = now.get(key, 0.0) + flt(row.revised_amount)
			details = [
				{
					"period_start_date": start_of[key[0]],
					"period_end_date": key[0],
					"liquidity_category": key[1],
					"change_amount": flt(planned.get(key, 0.0) - now.get(key, 0.0), result.digits),
				}
				for key in sorted(planned.keys() | now.keys())
			]
			details = [d for d in details if d["change_amount"]]
			if not details:
				return
			revision = frappe.get_doc(
				doctype=REVISION,
				cash_budget=budget.name,
				company=self.company,
				currency=self.currency,
				requested_by=frappe.session.user,
				reason=_("Cash Plan {0}").format(self.name),
				details=details,
			).insert()
			revision.submit()
			self.db_set("cash_budget_revision", revision.name)
			budget.reload()
		held = {}
		for row in budget.budget_lines:
			if getdate(row.period_start_date) >= first:
				key = (getdate(row.period_end_date), row.liquidity_category)
				held[key] = held.get(key, 0.0) + flt(row.revised_amount)
		wrong = [
			k
			for k in held.keys() | planned.keys()
			if flt(held.get(k, 0.0) - planned.get(k, 0.0), result.digits)
		]
		if wrong:
			frappe.throw(
				_("The Cash Budget does not hold the plan: {0}").format(
					release.listed([c for _e, c in wrong])
				)
			)

	def withdraw_treasury(self):
		if self.cash_budget_revision:
			self.cancel_made(REVISION, self.cash_budget_revision)
		elif self.cash_budget and not (
			self.previous_plan
			and frappe.db.get_value("Cash Plan", self.previous_plan, "cash_budget") == self.cash_budget
		):
			self.cancel_made(BUDGET, self.cash_budget)

	# the planned balance sheet

	def write_sheet(self):
		accounts, periods = self.result.sheet()
		sheet = frappe.get_doc(
			doctype=SHEET,
			company=self.company,
			fiscal_year=self.fiscal_year,
			scenario=self.scenario,
			planning_frequency="Monthly",
			profit_loss_source="Manual",
			notes=_("Cash Plan {0}").format(self.name),
			accounts=accounts,
			periods=periods,
		).insert()
		sheet.submit()
		self.db_set("balance_sheet", sheet.name)
		for (end, section), amount in self.result.adjustments().items():
			frappe.get_doc(
				doctype=ADJUSTMENT,
				company=self.company,
				scenario=self.scenario,
				posting_date=end,
				section=section,
				amount=amount,
				description=_("Cash Plan {0}").format(self.name),
				budgeted_balance_sheet=sheet.name,
			).insert().submit()

	def withdraw_sheet(self):
		for name in self.adjustments(1):
			frappe.get_doc(ADJUSTMENT, name).cancel()
		self.cancel_made(SHEET, self.balance_sheet)

	def restore_sheet(self):
		"""The same figures again, as new documents: what was cancelled stays on record."""
		old = self.adjustments(2)
		sheet = self.submit_again(SHEET, self.balance_sheet)
		for name in old:
			self.submit_again(ADJUSTMENT, name, budgeted_balance_sheet=sheet.name)
		self.db_set("balance_sheet", sheet.name)

	def adjustments(self, docstatus):
		return frappe.get_all(
			ADJUSTMENT,
			filters={"budgeted_balance_sheet": self.balance_sheet, "docstatus": docstatus},
			pluck="name",
		)

	@staticmethod
	def submit_again(doctype, name, **values):
		doc = frappe.copy_doc(frappe.get_doc(doctype, name))
		doc.update({"docstatus": 0, **values})
		doc.insert().submit()
		return doc

	@staticmethod
	def cancel_made(doctype, name):
		doc = frappe.get_doc(doctype, name)
		if doc.docstatus == 1:
			doc.flags.ignore_links = doctype == SHEET  # only the cash plan itself points to it
			doc.cancel()

	# submit and cancel

	def submit(self):
		return self.noting_failure("submit", _("The cash plan failed, and nothing changed"))

	def cancel(self):
		return self.noting_failure("cancel", _("Reversal failed, and nothing changed"))

	def on_submit(self):
		if self.previous:
			self.previous.withdraw_sheet()
			self.previous.db_set("status", "Superseded")
		self.write_sheet()
		if self.to_treasury:
			self.write_treasury()

	def before_cancel(self):
		frappe.db.get_value("Company", self.company, "name", for_update=True)
		if self.active_plan() != self.name:
			frappe.throw(_("Only the active cash plan can be reversed"))

	def on_cancel(self):
		self.withdraw_treasury()
		self.withdraw_sheet()
		self.db_set("status", "Reversed")
		if self.previous_plan:
			before = frappe.get_doc("Cash Plan", self.previous_plan)
			before.restore_sheet()
			before.db_set("status", "Active")
