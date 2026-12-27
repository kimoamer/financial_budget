"""A released plan for the other apps, in the shape agreed as epm.v1. Called on the server only.

It reads what was frozen when the plan was approved and released, never the latest version of the source. Rows
carry the effect on profit. In the view ORIGINAL the POSTING rows are the plan and the others explain them. In
the view AFTER every posting that was divided is replaced by its shares and by what is left of it, once."""

import frappe
from frappe import _
from frappe.utils import cstr, date_diff, flt, formatdate, getdate

from financial_budget.financial_budget import classification, factory_shares, planning, release, revenue_plan
from financial_budget.financial_budget.advanced_statements.mapping import Mapping

SCHEMA = "epm.v1"
VIEWS = ("ORIGINAL", "AFTER")
ENVELOPE = (
	"schema_version",
	"company",
	"period_start",
	"period_end",
	"fiscal_year",
	"currency",
	"precision",
	"view",
	"finance_book",
	"include_default_book_entries",
	"release_id",
	"manifest",
	"policy_id",
	"mapping_revision",
	"fingerprint",
	"status",
	"rows",
	"issues",
)
ROW = tuple(f for f in revenue_plan.FIELDS if f not in ("mapping_rule", "statement_rule"))


def read_released_plan(
	company,
	period_start,
	period_end,
	release_id,
	*,
	view="ORIGINAL",
	finance_book=None,
	include_default_book_entries=True,
):
	"""status: COMPLETE, the release in force and its Budgets still hold it; ARCHIVED, a release that was
	replaced or reversed; CONFLICT, a limit changed after the release, and no rows; PARTIAL, part of what
	was asked cannot be given, and `issues` says which.

	The statement line of an amount is the one the plan was approved with. A release from before that was kept says so
	(CLASSIFICATION_UNVERIFIED): what was entered by hand in it is on the line of today's mapping.

	`manifest` names the plan and, for each month, the documents of Revenue Budget it was applied from. A reader
	that has other documents in front of it must not put these shares beside them.

	What was left of a factory cost comes from Revenue Budget as one RETAINED row, and stays so in ORIGINAL. In AFTER
	it is replaced by the shares this app was given: the same event with an item, the part that is kept with its reason
	(coverage RETAINED), and the part nobody decided (coverage UNALLOCATED, with the issue FACTORY_NOT_SHARED)."""
	if view not in VIEWS:
		frappe.throw(_("Unknown view {0}").format(view))
	doc = permitted_release(company, release_id)
	plan = frappe.get_doc("Plan Version", doc.plan_version)
	reader = Released(doc, plan, getdate(period_start), getdate(period_end))
	reader.check_book(finance_book, include_default_book_entries)
	reader.check_classification()
	reader.check_limits()
	if not reader.conflict:
		reader.read()
	rows = reader.rows if view == "ORIGINAL" else after(reader.divided(), reader.digits)
	envelope = dict.fromkeys(ENVELOPE)
	envelope.update(
		schema_version=SCHEMA,
		company=company,
		period_start=cstr(getdate(period_start)),
		period_end=cstr(getdate(period_end)),
		fiscal_year=doc.fiscal_year,
		currency=plan.currency,
		precision=reader.digits,
		view=view,
		finance_book=finance_book,
		include_default_book_entries=include_default_book_entries,
		release_id=doc.name,
		manifest=reader.manifest(),
		policy_id=reader.policy(),
		mapping_revision=reader.mapping.hash,
		status=reader.status(),
		rows=rows,
		issues=reader.issues,
	)
	envelope["fingerprint"] = planning.digest(
		[
			doc.name,
			doc.limits_fingerprint,
			doc.detail_fingerprint,
			view,
			revenue_plan.rows_fingerprint(rows),
			# in the answer it changes, and only when there is one: the others keep the fingerprint they had
			*([doc.factory_fingerprint] if doc.factory_fingerprint and view == "AFTER" else []),
		]
	)
	return envelope


def permitted_release(company, release_id):
	"""The release, for a user who may see the whole plan of the company, with its items and customers."""
	frappe.has_permission("Company", "read", company, throw=True)
	revenue_plan.check_whole_access()  # first, for its words say what limits the user
	doc = frappe.get_doc("Plan Release", release_id)
	doc.check_permission("read")
	if doc.company != company or doc.docstatus == 0:
		frappe.throw(_("{0} is not a release of {1}").format(release_id, company))
	return doc


class Released:
	def __init__(self, doc, plan, start, end):
		self.doc, self.plan, self.start, self.end = doc, plan, start, end
		self.limits = release.Limits(plan, doc.monthly_limits == "Every Month")
		self.digits = self.limits.digits
		self.kept = classification.published(plan) if classification.is_whole(plan, doc) else None
		self.mapping = self.kept or Mapping(doc.company)
		self.rows, self.issues, self.conflict = [], [], False
		year = self.limits.year
		if start > end or start < getdate(year.year_start_date) or end > getdate(year.year_end_date):
			frappe.throw(_("{0} is for {1}: ask for dates inside it").format(doc.name, doc.fiscal_year))
		self.months = [(s, e) for s, e in self.limits.months if s <= end and e >= start]
		self.whole = self.months[0][0] == start and self.months[-1][1] == end

	def issue(self, code, severity, message, month=None):
		self.issues.append(
			{
				"code": code,
				"severity": severity,
				"period_start": cstr(month or self.start),
				"message": message,
				"ref": self.doc.name,
			}
		)

	def manifest(self):
		months = revenue_plan.applied(self.plan)
		return {
			"schema_version": SCHEMA,
			"plan_version": self.plan.name,
			"plan_revision": self.plan.revision,
			"months": [months[m]["manifest"] for m in sorted(months)],
			"fingerprint": self.doc.detail_fingerprint,
			**({"factory": self.doc.factory_fingerprint} if self.doc.factory_fingerprint else {}),
		}

	def policy(self):
		"""How the source valued its stock. None when no month came from it."""
		return next(iter({m["policy"] for m in revenue_plan.applied(self.plan).values()}), None)

	def status(self):
		if self.conflict:
			return "CONFLICT"
		if any(i["severity"] == "ERROR" for i in self.issues):
			return "PARTIAL"
		return "COMPLETE" if self.doc.status == "Active" else "ARCHIVED"

	def check_book(self, finance_book, include_default):
		"""A Budget belongs to no finance book. The plan was made from entries without one and from those of
		the company's default book, so it stands beside those only."""
		default = frappe.get_cached_value("Company", self.doc.company, "default_finance_book")
		if (finance_book and finance_book != default) or (
			default and not include_default and not finance_book
		):
			self.issue(
				"FINANCE_BOOK",
				"ERROR",
				_(
					"The plan is for the entries of the default finance book, so it cannot be compared with this one"
				),
			)

	def check_classification(self):
		if not classification.is_whole(self.plan, self.doc):
			self.conflict = True
			self.issue(
				"CLASSIFICATION_CHANGED",
				"ERROR",
				_("The statement lines kept with {0} are not the ones it was released with").format(
					self.plan.name
				),
			)
		elif not self.kept:
			self.issue("CLASSIFICATION_UNVERIFIED", "WARNING", classification.unverified(self.doc.name))

	def check_limits(self):
		"""The Budgets in force must still be the ones that were read back when they were written."""
		if self.doc.status != "Active":
			return self.issue(
				"ARCHIVED",
				"WARNING",
				_("{0} is no longer in force ({1}). These are its figures when it was approved").format(
					self.doc.name, _(self.doc.status)
				),
			)
		if not self.doc.limits_fingerprint:
			return self.issue(
				"NOT_CHECKED",
				"WARNING",
				_("{0} was released before its limits were kept for comparison").format(self.doc.name),
			)
		held = release.read_back(self.doc, self.limits)
		if release.limits_fingerprint(held, self.digits) != self.doc.limits_fingerprint:
			self.conflict = True
			found = release.differences(self.limits, held)
			self.issue(
				"LIMITS_CHANGED",
				"ERROR",
				_("The Budgets of {0} changed after the release: {1}").format(
					self.doc.name,
					"; ".join(
						f"{d.account}, {d.cost_center}"
						+ (f", {formatdate(d.month, 'MMM YYYY')}" if d.month else "")
						for d in found[: release.SHOWN]
					)
					or _("a line was added or removed"),
				),
			)

	def read(self):
		lines = frappe.get_all(
			"Plan Line Item",
			filters={
				"plan_version": self.plan.name,
				"from_date": ("between", [self.months[0][0], self.months[-1][0]]),
			},
			fields=["account", "cost_center", "from_date", "to_date", "kind", "amount"],
			order_by="account, cost_center, from_date",
			limit=0,
		)
		details = revenue_plan.details(
			self.plan.name, period_start=("between", [self.months[0][0], self.months[-1][0]])
		)
		posted, shared = {}, {}
		for row in details:
			key = (row.account, row.original_cost_center, getdate(row.period_start))
			if row.layer == revenue_plan.POSTING:
				posted[key] = posted.get(key, 0.0) + flt(row.signed_base_amount)
			elif row.layer == revenue_plan.ADMIN:
				shared[key] = row.root_key
		if not self.whole:
			self.issue(
				"DAILY_SHARE",
				"WARNING",
				_("Parts of a month are taken by days, for each account and cost center without its details"),
			)
			posted, details = {}, []
		self.read_lines(lines, posted, shared)
		for row in details:
			self.rows.append(self.detail(row))
		self.check_details(lines, posted)
		self.check_mapping()
		if posted and not shared:
			self.issue(
				"ADMIN_NOT_SHARED", "WARNING", _("No administration cost was shared between the items")
			)

	def read_lines(self, lines, posted, shared):
		"""The part of the plan that did not come from the Revenue Budget, one row for each cell."""
		closed = set()
		for line in lines:
			start = getdate(line.from_date)
			key = (line.account, line.cost_center, start)
			if key in posted:
				continue
			account = self.limits.accounts[line.account]
			amount = flt(line.amount) if account.root_type == "Income" else -flt(line.amount)
			source = shared.get(key) or f"FB|{self.plan.name}|{line.account}|{line.cost_center or ''}|{start}"
			reason = None
			if not self.whole:
				first, last = max(start, self.start), min(getdate(line.to_date), self.end)
				days, month = date_diff(last, first) + 1, date_diff(line.to_date, start) + 1
				amount, reason = (
					flt(amount * days / month, self.digits),
					_("{0} of {1} days").format(days, month),
				)
			row = dict.fromkeys(ROW)
			row.update(
				source_key=source,
				root_key=source,
				layer=revenue_plan.POSTING,
				event="CLOSED_ACTUAL"
				if line.kind == "Actual"
				else "ADMINISTRATION"
				if key in shared
				else "PLAN",
				source_doctype="Plan Version",
				source_name=self.plan.name,
				revision=cstr(self.plan.revision),
				period_start=cstr(start),
				account=line.account,
				original_cost_center=line.cost_center,
				signed_base_amount=amount,
				source_amount=amount,
				source_currency=self.plan.currency,
				exchange_rate=1.0,
				statement_line=self.mapping.resolve(line.account, line.cost_center).code,
				coverage="CLOSED_MONTH"
				if line.kind == "Actual"
				else "COMPLETE"
				if self.whole
				else "DAILY_SHARE",
				reason=reason,
			)
			if line.kind == "Actual":
				closed.add(start)
			self.rows.append(row)
		if closed:
			self.issue(
				"CLOSED_MONTHS",
				"WARNING",
				_(
					"These months were closed when the plan was made, so they hold actual figures and not a plan: {0}"
				).format(", ".join(formatdate(m, "MMM YYYY") for m in sorted(closed))),
			)

	def detail(self, row):
		out = {f: row.get(f) for f in ROW}
		out["period_start"] = cstr(row.period_start)
		if row.layer == revenue_plan.ADMIN:  # a share like the others, of a cost that this app holds
			out["layer"] = "ATTRIBUTION"
		if row.layer == "DRIVER":  # a quantity or a value of stock, never added to money
			out["signed_base_amount"] = None
		return out

	def divided(self):
		"""The rows for the view after allocation, with the shares this app was given of the factory's costs."""
		rows = self.shares_on_lines()
		if self.conflict or not self.whole:
			return rows
		rows, changed, unfinished = factory_shares.divided(
			rows, self.plan.name, self.doc.factory_fingerprint, self.digits
		)
		if changed:
			self.conflict = True
			self.issue(
				"FACTORY_SHARES_CHANGED",
				"ERROR",
				_("The shares of the factory's costs in {0} are not the ones it was released with").format(
					self.plan.name
				),
			)
		for one in unfinished:
			self.issue(
				"FACTORY_NOT_SHARED",
				"WARNING",
				_(
					"{0}: {1} of this factory cost is neither given to an item nor kept with a reason, so the plan of an item does not have its whole cost"
				).format(one["source_key"], frappe.utils.fmt_money(one["open"], self.digits)),
				one["month"],
			)
		return rows

	def shares_on_lines(self):
		"""The rows, with each share of an administration cost on the statement line of its own posting.

		Such a share is kept with its cost and without a line: the plan says the line of the cost only when it is read.
		Whoever receives a share has no say in it. A share is joined to its posting by its root key, and a key that
		does not lead to the one posting of the same month, account and cost center is a conflict: such a share would
		go to another line, or be left out, and the figures would still look whole."""
		postings, out, lost = {}, [], set()
		for row in self.rows:
			if row["layer"] == revenue_plan.POSTING:
				postings.setdefault(row["source_key"], []).append(row)
		for row in self.rows:
			if row["layer"] == "ATTRIBUTION" and row["event"] == "ADMINISTRATION":
				found = postings.get(row["root_key"], [])
				line = found[0]["statement_line"] if len(found) == 1 else None
				if (
					len(found) != 1
					or any(row[f] != found[0][f] for f in ("period_start", "account", "original_cost_center"))
					or row["statement_line"] not in (None, "", line)
				):
					lost.add((row["account"], row["original_cost_center"], row["period_start"]))
				row = dict(row, statement_line=row["statement_line"] or line)
			out.append(row)
		if not lost:
			return out
		self.conflict, self.rows = True, []
		names = [f"{a}, {c}, {formatdate(m, 'MMM YYYY')}" for a, c, m in sorted(lost, key=str)]
		self.issue(
			"SHARES_DETACHED",
			"ERROR",
			_("The shares of these administration costs do not lead to their own cost in {0}: {1}").format(
				self.plan.name,
				"; ".join(names[: release.SHOWN]) + (" …" if len(names) > release.SHOWN else ""),
			),
		)
		return []

	def check_details(self, lines, posted):
		"""The details and the plan lines are written together; a difference means one was changed behind them."""
		planned = {(line.account, line.cost_center, getdate(line.from_date)): line.amount for line in lines}
		for key, amount in posted.items():
			natural = revenue_plan.to_natural(amount, self.limits.accounts[key[0]])
			if flt(natural - flt(planned.get(key)), self.digits):
				self.conflict = True
		if self.conflict:
			self.rows = []
			self.issue(
				"DETAILS_CHANGED",
				"ERROR",
				_("The details of {0} are not the plan any more").format(self.plan.name),
			)

	def check_mapping(self):
		today = Mapping(self.doc.company) if self.kept else self.mapping
		moved = {
			row["account"]
			for row in self.rows
			if row["layer"] == revenue_plan.POSTING
			and today.resolve(row["account"], row["original_cost_center"]).code != row["statement_line"]
		}
		if moved:
			self.issue(
				"STATEMENT_LINES_MOVED",
				"WARNING",
				_(
					"The financial statement now puts these accounts elsewhere; the plan keeps its own lines: {0}"
				).format(release.listed(moved)),
			)


def after(rows, digits):
	"""Every posting once: divided ones as their shares and what is left, the others as they are. Quantities stay.

	Factory cost that went into stock is met by its own credit, so what is left of it is not waiting for anyone."""
	shares, absorbed, out = {}, {}, []
	for row in rows:
		if row["layer"] == "ATTRIBUTION":
			shares.setdefault(row["root_key"], []).append(row)
		elif row["event"] == "ABSORPTION":
			absorbed[row["root_key"]] = absorbed.get(row["root_key"], 0.0) + row["signed_base_amount"]
	for row in rows:
		if row["layer"] == "DRIVER":
			out.append(row)
		if row["layer"] != revenue_plan.POSTING:
			continue
		mine = shares.get(row["source_key"], [])
		stocked = -absorbed.get(row["source_key"], 0.0) if row["event"] != "ABSORPTION" else 0.0
		if not mine and not stocked:
			out.append(
				dict(row, receiving_cost_center=row["receiving_cost_center"] or row["original_cost_center"])
			)
			continue
		out += mine
		left = flt(row["signed_base_amount"] - sum(s["signed_base_amount"] for s in mine) - stocked, digits)
		for name, amount in (("ABSORBED", stocked), ("UNALLOCATED", left)):
			if amount:
				out.append(
					dict(
						row,
						source_key=f"{row['source_key']}|{name}",
						parent_key=row["source_key"],
						signed_base_amount=amount,
						source_amount=amount,
						qty=None,
						receiving_cost_center=row["original_cost_center"],
						coverage=name,
					)
				)
	return out
