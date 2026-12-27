import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, formatdate, getdate, now_datetime

from financial_budget import __version__
from financial_budget.financial_budget import classification, planning, revenue_plan
from financial_budget.financial_budget.advanced_statements import readers

LINE = "Plan Line Item"
BATCH = 5000
IDENTITY = ("company", "fiscal_year", "plan_type", "scenario")
LEAF_ONLY = ("Monthly Amount", "Total Amount", "Quantity and Rate")


class PlanVersion(Document):
	"""A draft is calculated again on every save. Submitting approves it; after that a new version is made."""

	def before_insert(self):
		if not self.flags.copied_from:  # a copy made by the browser has the rows but not their details
			revenue_plan.strip(self)
		# the lock keeps two people from taking the same number
		frappe.db.get_value("Company", self.company, "name", for_update=True)
		same = {f: self.get(f) for f in IDENTITY}
		last = frappe.db.get_value("Plan Version", same, "max(revision)", for_update=True)
		self.revision = cint(last) + 1

	def validate(self):
		check_whole_ledger()
		self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
		before = self.get_doc_before_save()
		if before and any(self.get(f) != before.get(f) for f in IDENTITY):
			frappe.throw(
				_("Company, year, type and scenario name this plan. Make another plan to change them.")
			)
		if source := self.flags.pop("copied_from", None):
			revenue_plan.copy_details(source, self)
		else:
			revenue_plan.protect(self, before)
		self.check_dates()
		self.check_rows()
		self.stamp_requests(before)
		# shortcut: calculated inside the request, move to a background job if a company needs over a minute
		plan = planning.Plan(self).run()
		fingerprint = plan.fingerprint()
		self.lines = plan.lines if not before or fingerprint != before.fingerprint else None
		self.fingerprint = fingerprint
		self.problems, self.gaps = "\n".join(plan.problems), "\n".join(plan.gaps)
		self.gaps_key = planning.digest(plan.gap_keys)
		if not self.gaps or not before or before.gaps_key != self.gaps_key:
			self.gaps_accepted = 0  # only points already seen can be accepted
		self.total_income, self.total_expense = plan.total("Income"), plan.total("Expense")
		self.profit = self.total_income - self.total_expense
		self.system_profit = plan.total("Income", adjusted=False) - plan.total("Expense", adjusted=False)
		self.keep_classification(before, plan)
		self.versions = f"frappe {frappe.__version__}, erpnext {frappe.get_attr('erpnext.__version__')}, financial_budget {__version__}"
		if self._action == "submit":
			self.check_approval(before, plan, fingerprint)
			return
		self.status = "Blocked" if plan.problems else "Calculated"
		if self.flags.pop("send_for_review", None):
			plan.problems += revenue_plan.check_source(self)
			self.check_ready(plan)
			self.status = "Under Review"

	def keep_classification(self, before, plan):
		"""The statement of today for this plan, whatever the browser sent. It is written beside the document, so that
		the history of the form, which every reader gets, has no copy of it."""
		found = classification.take(self, plan.lines)
		self.kept = classification.pack(found)
		self.classification_snapshot = before.classification_snapshot if before else None
		self.classification_digest = planning.digest(self.kept)
		if self._action != "submit" or not before:
			return
		if not before.classification_snapshot:
			frappe.throw(
				_(
					"The plan was sent for review before its statement lines were kept with it. Send it for review again."
				)
			)
		if changes := classification.differences(json.loads(before.classification_snapshot), found):
			frappe.throw(
				_(
					"The financial statement changed since the plan was sent for review: {0}. Send it for review again."
				).format("; ".join(changes)),
				title=_("The plan is out of date"),
			)

	def check_dates(self):
		year = frappe.get_cached_doc("Fiscal Year", self.fiscal_year)
		companies = {row.company for row in year.companies}
		if companies and self.company not in companies:
			frappe.throw(_("Fiscal Year {0} is not assigned to company {1}").format(year.name, self.company))
		cutoff = getdate(self.cutoff_date)
		closed_year = planning.fiscal_year_of(self.company, cutoff)
		if not closed_year or cutoff not in {end for _start, end in planning.months_of(closed_year)}:
			frappe.throw(
				_("Last Closed Month must be the last day of a month in a fiscal year of {0}").format(
					self.company
				)
			)
		if cutoff >= getdate():
			frappe.throw(_("Last Closed Month must be over"))
		if cutoff >= getdate(year.year_end_date):
			frappe.throw(_("Every month of {0} is closed, so nothing is left to plan").format(year.name))

		if not self.reference_from or not self.reference_to:
			self.set_reference(year, closed_year, cutoff)
		start, end = getdate(self.reference_from), getdate(self.reference_to)
		reference = planning.fiscal_year_of(self.company, start)
		months = planning.months_of(reference) if reference else []
		if start > end or start not in {s for s, _e in months} or end not in {e for _s, e in months}:
			frappe.throw(_("The reference must be whole months of one fiscal year"))
		if end > cutoff:
			frappe.throw(
				_("The reference months must be closed: choose months up to {0}").format(formatdate(cutoff))
			)
		if self.method == "Same Months":
			available = [s.month for s, e in months if start <= s and e <= end]
			wanted = [s for s, e in planning.months_of(year) if e > cutoff]
			missing = [formatdate(s, "MMMM") for s in wanted if available.count(s.month) != 1]
			if missing:
				frappe.throw(
					_(
						"The reference has no single closed month for: {0}. Choose other months, or Monthly Average."
					).format(", ".join(dict.fromkeys(missing)))
				)

	def set_reference(self, year, closed_year, cutoff):
		"""The year before the plan for Same Months; the year's own closed months for an average."""
		if self.method == "Same Months":
			reference = planning.fiscal_year_of(self.company, add_days(year.year_start_date, -1))
			if not reference:
				frappe.throw(
					_("{0} has no fiscal year before {1}. Choose the reference months.").format(
						self.company, year.name
					)
				)
			self.reference_from, self.reference_to = reference.year_start_date, reference.year_end_date
		else:
			self.reference_from, self.reference_to = closed_year.year_start_date, cutoff

	def check_rows(self):
		for row in (*self.exclusions, *self.rules, *self.adjustments):
			where = _("{0}, row {1}").format(_(row.doctype), row.idx)
			for doctype, value in (("Account", row.account), ("Cost Center", row.get("cost_center"))):
				if not value:
					continue
				company, is_group = frappe.get_cached_value(doctype, value, ["company", "is_group"])
				if company != self.company:
					frappe.throw(_("{0}: {1} does not belong to {2}").format(where, value, self.company))
				if is_group and self.needs_leaf(row):
					frappe.throw(_("{0}: {1} is a group; choose one under it").format(where, value))
			if (
				row.account
				and frappe.get_cached_value("Account", row.account, "root_type") not in planning.ROOTS
			):
				frappe.throw(_("{0}: {1} is not an income or expense account").format(where, row.account))
			if self.needs_leaf(row) and not (row.account and row.cost_center):
				frappe.throw(_("{0}: choose an account and a cost center").format(where))
			if (
				row.doctype == "Plan Adjustment"
				and not row.account
				and row.adjustment_type in ("Target Amount", "Change by Amount")
			):
				frappe.throw(
					_(
						"{0}: choose an account or a group of accounts; income and expense do not add up"
					).format(where)
				)
			self.check_period(row, where)
		documents = {}
		for row in self.exclusions:
			taken = documents.setdefault((row.voucher_type, row.voucher_no), set())
			if row.account in taken or None in taken or (taken and not row.account):
				frappe.throw(_("{0} is left out twice").format(row.voucher_no))
			taken.add(row.account or None)
		keys = [row.source_key for row in self.rules if row.source_key]
		if len(keys) != len(set(keys)):
			frappe.throw(_("Two assumptions have the same key"))

	@staticmethod
	def needs_leaf(row):
		return (row.get("method") or row.get("adjustment_type")) in LEAF_ONLY

	def check_period(self, row, where):
		months = planning.months_of(frappe.get_cached_doc("Fiscal Year", self.fiscal_year))
		start, end = row.get("from_date"), row.get("to_date")
		if start and getdate(start) not in {s for s, _e in months}:
			frappe.throw(
				_("{0}: From Month must be the first day of a month of {1}").format(where, self.fiscal_year)
			)
		if end and getdate(end) not in {e for _s, e in months}:
			frappe.throw(
				_("{0}: To Month must be the last day of a month of {1}").format(where, self.fiscal_year)
			)
		if start and end and getdate(start) > getdate(end):
			frappe.throw(_("{0}: From Month is after To Month").format(where))

	def stamp_requests(self, before):
		"""Who asked for each adjustment is set here, whatever the browser sent."""
		if not before and self.parent_version:
			before = frappe.get_doc("Plan Version", self.parent_version)

		def content(row):  # the browser sends 100 for 100.0, and an empty text for no date
			texts = ("adjustment_type", "account", "cost_center", "from_date", "to_date", "reason")
			return (
				*(str(row.get(f) or "") for f in texts),
				*(flt(row.get(f), 6) for f in ("value", "quantity", "rate")),
			)

		known = {}
		for row in before.adjustments if before else []:
			known.setdefault(content(row), []).append(row)
		for row in self.adjustments:
			same = known.get(content(row))
			if same:
				old = same.pop(0)
				row.requested_by, row.requested_on = old.requested_by, old.requested_on
			else:
				row.requested_by, row.requested_on = frappe.session.user, now_datetime()

	def check_ready(self, plan):
		if plan.problems:
			frappe.throw("<br>".join(plan.problems), title=_("Not ready for approval"))
		if plan.gaps and not (self.gaps_accepted and self.gaps_reason):
			frappe.throw(
				"<br>".join([*plan.gaps, _("Accept these points with a reason, or resolve them.")]),
				title=_("Points to confirm"),
			)

	def check_approval(self, before, plan, fingerprint):
		if not before or before.status != "Under Review":
			frappe.throw(_("Send the plan for review first"))
		prepared = {self.owner, before.modified_by, *(row.requested_by for row in self.adjustments)}
		if frappe.session.user in prepared and cint(
			frappe.get_cached_doc("Financial Budget Settings").separate_plan_approver
		):
			frappe.throw(
				_(
					"You prepared this plan or asked for a change in it, so someone else must approve it. The setting Separate Plan Approver controls this."
				),
				title=_("Another approver is needed"),
			)
		plan.problems += revenue_plan.check_source(self)
		self.check_ready(plan)
		if fingerprint != before.fingerprint or self.detail_fingerprint != before.detail_fingerprint:
			frappe.throw(
				_(
					"The ledger or the plan changed since it was sent for review. Calculate it again and review the new figures."
				),
				title=_("The plan is out of date"),
			)
		self.status, self.approved_by, self.approved_on = "Approved", frappe.session.user, now_datetime()

	def on_update(self):
		if self.docstatus == 0 and self.lines is not None:
			self.write_lines()
		frappe.db.set_value(
			self.doctype, self.name, classification.SNAPSHOT, self.kept, update_modified=False
		)

	def write_lines(self):
		frappe.db.delete(LINE, {"plan_version": self.name})
		if not self.lines:
			return
		user, now, values = frappe.session.user, frappe.utils.now(), list(self.lines[0])
		columns = ["name", "owner", "creation", "modified", "modified_by", "company", "plan_version", *values]
		one = f"({', '.join(['%s'] * len(columns))})"
		for start in range(0, len(self.lines), BATCH):  # frappe.db.bulk_insert takes twice as long here
			rows = [
				(
					f"{self.name}-{i}",
					user,
					now,
					now,
					user,
					self.company,
					self.name,
					*(line[f] for f in values),
				)
				for i, line in enumerate(self.lines[start : start + BATCH], start + 1)
			]
			frappe.db.sql(
				f"insert into `tab{LINE}` (`{'`, `'.join(columns)}`) values {', '.join([one] * len(rows))}",
				[value for row in rows for value in row],
			)

	def before_cancel(self):
		planning.wait_for_turn(
			self.company, "Plan Release", "Cash Plan"
		)  # one may be using this plan right now

	def on_cancel(self):
		self.db_set("status", "Cancelled")

	def on_trash(self):
		for doctype in (LINE, revenue_plan.DETAIL, revenue_plan.REQUEST):
			frappe.db.delete(doctype, {"plan_version": self.name})

	@frappe.whitelist()
	def send_for_review(self):
		self.check_permission("write")
		self.flags.send_for_review = True
		self.save()

	@frappe.whitelist()
	def new_version(self):
		"""A draft with the same choices. This version stays as it is, for comparison."""
		frappe.has_permission("Plan Version", "create", throw=True)
		self.check_permission("read")
		doc = frappe.copy_doc(self)
		doc.parent_version, doc.docstatus = self.name, 0
		if self.get("revenue_months"):  # the same amounts and details, checked against the source at review
			doc.update({f: self.get(f) for f in revenue_plan.OWNED})
			doc.flags.copied_from = self.name
		return doc.insert().name

	@frappe.whitelist()
	def compare_baselines(self):
		self.check_permission("read")
		return planning.compare_baselines(self.company, self.cutoff_date)


def restricted():
	"""A plan shows figures of the whole company, so it is closed to a user limited to a part of the ledger.
	The report Plan Comparison shows them their own part."""
	return bool(readers.restricted_scope(doctypes=("GL Entry",)))


def check_whole_ledger():
	if restricted() or not frappe.has_permission("GL Entry", "read"):
		frappe.throw(
			_(
				"A plan is calculated from the whole ledger of the company, and your access is limited to a part of it."
			),
			frappe.PermissionError,
		)


def has_permission(doc, ptype=None, user=None):
	if (user or frappe.session.user) == frappe.session.user and restricted():
		return False


def get_permission_query_conditions(user=None):
	return "1=0" if restricted() else ""
