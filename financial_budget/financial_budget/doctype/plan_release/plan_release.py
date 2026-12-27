import frappe
from frappe import _
from frappe.utils import cint, flt

from financial_budget.financial_budget import classification, planning, release, revenue_plan
from financial_budget.financial_budget.doctype.plan_version.plan_version import check_whole_ledger

IN_REQUEST = 200  # more Budgets than this are written by a background job


class PlanRelease(release.Reviewed):
	"""Submitting replaces the limits of the company and year with those of the plan. Cancelling puts the
	limits of the release before it back."""

	def validate(self):
		check_whole_ledger()
		plan = frappe.get_doc("Plan Version", self.plan_version)
		self.company, self.fiscal_year, self.currency = plan.company, plan.fiscal_year, plan.currency
		if self._action == "submit":
			planning.wait_for_turn(self.company, "Plan Version", "Plan Release")
		self.previous_release = release.active_release(self.company, self.fiscal_year)
		limits = self.limits = release.Limits(plan, self.monthly_limits == "Every Month")
		self.check_plan(plan, limits)
		limits.check_other_budgets(
			release.own_budgets(self.previous_release) if self.previous_release else set()
		)
		self.check_rights(limits)
		self.set("targets", [release.target(group) for group in limits.groups.values()])
		self.budgets = len(self.targets)
		self.income, self.expense = (flt(sum(t.get(f) for t in self.targets)) for f in ("income", "expense"))
		self.left_out = sum(abs(m) for *_key, months in limits.left_out for m in months)
		self.review(limits)

	def check_plan(self, plan, limits):
		super().check_plan(plan, limits)
		limits.problems += revenue_plan.check_source(plan)
		if plan.plan_type != "Budget":
			limits.problems.append(
				_("{0} is a forecast, and a forecast does not change the limits").format(plan.name)
			)
		if plan.docstatus == 1:
			found = classification.problems(plan)
			if found is None:
				limits.gap(["classification", plan.name], classification.unverified(plan.name))
			limits.problems += found or []
		if self.previous_release and self.plan_version == frappe.db.get_value(
			"Plan Release", self.previous_release, "plan_version"
		):
			limits.gap(
				["again", self.previous_release],
				_("{0} already released this plan; its Budgets will be replaced").format(
					self.previous_release
				),
			)

	def check_rights(self, limits):
		"""The release writes with the user's own rights."""
		needed = [("Budget", "create"), ("Budget", "submit"), ("Monthly Distribution", "create")]
		if self.previous_release:
			needed.append(("Budget", "cancel"))
		for doctype, right in needed:
			if not frappe.has_permission(doctype, right):
				limits.problems.append(_("You need the right to {0} {1}").format(_(right), _(doctype)))

	def submit(self):
		self.run("submit", _("Release failed, and the limits did not change"))

	def cancel(self):
		self.run("cancel", _("Reversal failed, and the limits did not change"))

	def run(self, action, failed):
		if cint(self.budgets) > IN_REQUEST:
			frappe.msgprint(
				_(
					"{0} Budgets are being written in the background. A failure is noted in the comments here."
				).format(self.budgets)
			)
			self.queue_action(action, timeout=3600)
			return
		return self.noting_failure(action, failed)

	def on_submit(self):
		if self.previous_release:
			release.withdraw(self.previous_release)
			frappe.db.set_value("Plan Release", self.previous_release, "status", "Superseded")
		release.publish(self, self.limits)

	def before_cancel(self):
		planning.wait_for_turn(self.company, "Plan Release")
		if release.active_release(self.company, self.fiscal_year) != self.name:
			frappe.throw(_("Only the active release can be reversed"))

	def on_cancel(self):
		release.withdraw(self.name)
		self.db_set("status", "Reversed")
		if self.previous_release:
			before = frappe.get_doc("Plan Release", self.previous_release)
			plan, old = frappe.get_doc("Plan Version", before.plan_version), release.own_budgets(before.name)
			release.restore(before, release.Limits(plan, before.monthly_limits == "Every Month"))
			before.db_set("status", "Active")
			before.add_comment(
				"Info",
				_(
					"In force again after {0} was reversed. New Budgets replace the cancelled ones: {1}"
				).format(self.name, ", ".join(sorted(old))),
			)
