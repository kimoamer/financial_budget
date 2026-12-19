import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from financial_budget.financial_budget import planning, release
from financial_budget.financial_budget.doctype.plan_version.plan_version import check_whole_ledger

IN_REQUEST = 200  # more Budgets than this are written by a background job


class PlanRelease(Document):
	"""Submitting replaces the limits of the company and year with those of the plan. Cancelling puts the
	limits of the release before it back."""

	def validate(self):
		check_whole_ledger()
		plan = frappe.get_doc("Plan Version", self.plan_version)
		self.company, self.fiscal_year, self.currency = plan.company, plan.fiscal_year, plan.currency
		if self._action == "submit":
			# two releases of one company wait for each other
			frappe.db.get_value("Company", self.company, "name", for_update=True)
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
		self.problems, self.gaps = "\n".join(limits.problems), "\n".join(limits.gaps)
		before, key = self.get_doc_before_save(), planning.digest(limits.gap_keys)
		if not self.gaps or not before or before.gaps_key != key:
			self.gaps_accepted = 0  # only points already seen can be accepted
		self.gaps_key = key
		self.status = "Blocked" if self.problems else "Ready"
		if self._action == "submit":
			self.check_ready()
			self.status = "Active"

	def check_plan(self, plan, limits):
		if plan.docstatus != 1:
			limits.problems.append(_("{0} is not approved").format(plan.name))
		if plan.plan_type != "Budget":
			limits.problems.append(
				_("{0} is a forecast, and a forecast does not change the limits").format(plan.name)
			)
		identity = {f: plan.get(f) for f in ("company", "fiscal_year", "plan_type", "scenario")}
		newer = frappe.db.get_value(
			"Plan Version", {**identity, "docstatus": 1, "revision": (">", plan.revision)}
		)
		if newer:
			limits.problems.append(_("{0} is newer than this plan and approved").format(newer))
		if self.previous_release and self.plan_version == frappe.db.get_value(
			"Plan Release", self.previous_release, "plan_version"
		):
			limits.gap(
				["again", self.previous_release],
				_("{0} already released this plan; its Budgets will be replaced").format(
					self.previous_release
				),
			)
		if plan.docstatus == 1 and planning.Plan(plan).run().fingerprint() != plan.fingerprint:
			limits.problems.append(
				_("The closed months changed after the plan was approved. Make a new version and review it")
			)

	def check_rights(self, limits):
		"""The release writes with the user's own rights."""
		needed = [("Budget", "create"), ("Budget", "submit"), ("Monthly Distribution", "create")]
		if self.previous_release:
			needed.append(("Budget", "cancel"))
		for doctype, right in needed:
			if not frappe.has_permission(doctype, right):
				limits.problems.append(_("You need the right to {0} {1}").format(_(right), _(doctype)))

	def check_ready(self):
		if self.problems:
			frappe.throw(self.problems.replace("\n", "<br>"), title=_("Not ready for release"))
		if self.gaps and not (self.gaps_accepted and self.gaps_reason):
			frappe.throw(
				"<br>".join(
					[*self.gaps.split("\n"), _("Accept these points with a reason, or resolve them.")]
				),
				title=_("Points to confirm"),
			)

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
		try:
			return getattr(self, f"_{action}")()
		except Exception as error:
			self.note_failure(f"{failed}: {error}")
			raise

	def note_failure(self, text):
		"""Kept after the request takes everything else back."""
		name = self.name

		def note():
			if frappe.db.exists("Plan Release", name):
				frappe.get_doc("Plan Release", name).add_comment("Comment", text)
				frappe.db.commit()

		frappe.db.after_rollback.add(note)

	def on_submit(self):
		if self.previous_release:
			release.withdraw(self.previous_release)
			frappe.db.set_value("Plan Release", self.previous_release, "status", "Superseded")
		release.publish(self, self.limits)

	def before_cancel(self):
		# the lock keeps a release of the same company from starting in between
		frappe.db.get_value("Company", self.company, "name", for_update=True)
		if release.active_release(self.company, self.fiscal_year) != self.name:
			frappe.throw(_("Only the active release can be reversed"))

	def on_cancel(self):
		release.withdraw(self.name)
		self.db_set("status", "Reversed")
		if self.previous_release:
			before = frappe.get_doc("Plan Release", self.previous_release)
			plan = frappe.get_doc("Plan Version", before.plan_version)
			release.publish(before, release.Limits(plan, before.monthly_limits == "Every Month"))
			before.db_set("status", "Active")
