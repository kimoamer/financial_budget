"""Shares of the factory's cost that did not go into stock, between the items of a plan. For analysis only.

Revenue Budget plans a factory cost whole (FACTORY_EXPENSE), meets the part loaded on goods with a credit (ABSORPTION)
and says what is left of it (RETAINED). What is left is a cost of the period and of no item. Here a person says which
items it was for, from a file prepared elsewhere, and which part is kept on purpose.

The rows of the source stay as they came. What is decided here is kept beside them in a layer of its own, tied to
the row it explains, and takes its place only in the answer after allocation (`divided`). No amount of the plan, no
Budget and no monthly share changes.

A selling cost can have a RETAINED row too. It is not read here: only one whose posting is a factory cost."""

import csv
import io

import frappe
from frappe import _
from frappe.utils import cstr, flt, formatdate, getdate

from financial_budget.financial_budget import admin_shares, planning, revenue_plan
from financial_budget.financial_budget.budget_variance import precision
from financial_budget.financial_budget.revenue_plan import DETAIL, FACTORY, POSTING, SHARE_FIELDS

COLUMNS = ("plan_version", "source_key", "period_start", "source_revision", "item_code")
OPTIONAL = ("amount", "percent", "basis", "customer", "sales_channel", "sales_row_id", "reason")
EXPENSE, CREDIT, LEFT = "FACTORY_EXPENSE", "ABSORPTION", "RETAINED"  # events of the source
MADE = ("PRODUCTION", "OPENING_STOCK", "CLOSING_STOCK")  # events that name an item of the month's cost plan
KEPT, OPEN = "RETAINED", "UNALLOCATED"  # coverage: on purpose, and not decided yet
SHOWN = 50


# the costs


class Cost:
	"""One factory cost of a month: its postings, and the row of the source that says what is left of it."""

	def __init__(self, posting, credits, others, retained, digits):
		self.posting, self.digits, self.shares = posting, digits, []
		self.row = retained[0] if retained else None
		self.key = self.row.source_key if self.row else posting.source_key
		self.month = cstr(posting.period_start)
		# as the account shows them, a cost being positive
		self.whole = -flt(posting.signed_base_amount, digits)
		self.loaded = flt(sum(flt(r.signed_base_amount) for r in credits), digits)
		self.elsewhere = -flt(sum(flt(r.signed_base_amount) for r in others), digits)
		self.error = self.why_not(retained)
		self.left = None if self.error else flt(self.net, digits)
		self.revision = "{}-{}".format(
			posting.revision or "0",
			revenue_plan.rows_fingerprint([posting, *credits, *others, *retained])[:12],
		)

	@property
	def net(self):
		return flt(self.whole - self.loaded - self.elsewhere, self.digits)

	def why_not(self, retained):
		"""Why nobody can say what is left. The amount is never worked out in the place of the source."""
		if len(retained) > 1 or any(cstr(r.period_start) != self.month for r in retained):
			return _("{0}: the source says more than once what is left of it").format(self.key)
		if not retained:
			if not self.net:
				return None
			return _(
				"{0}: {1} are left after what was loaded on goods, and the source has no row that says so"
			).format(self.key, self.money(self.net))
		said = -flt(self.row.signed_base_amount, self.digits)
		if flt(said - self.net, self.digits):
			return _(
				"{0}: the source says that {1} are left, and its postings leave {2} ({3} less {4} loaded on goods)"
			).format(
				self.key, *map(self.money, (said, self.net, self.whole, flt(self.loaded + self.elsewhere)))
			)

	def money(self, amount):
		return frappe.utils.fmt_money(amount, self.digits)

	def total(self, kept):
		rows = (r for r in self.shares if (r.coverage == KEPT) == kept)
		return -flt(sum(flt(r.signed_base_amount) for r in rows), self.digits) + 0.0

	def about(self):
		shared, kept = self.total(False), self.total(True)
		stale = self.shares and {r.revision for r in self.shares} != {self.revision}
		return {
			"source_key": self.key,
			"month": self.month,
			"source_doctype": self.posting.source_doctype,
			"source_name": self.posting.source_name,
			"revision": self.revision,
			"component": (self.row or self.posting).component,
			"account": self.posting.account,
			"cost_center": self.posting.original_cost_center,
			"statement_line": self.posting.statement_line,
			"whole": self.whole,
			"loaded": self.loaded,
			"left": self.left,
			"shared": shared,
			"kept": kept,
			"reason": next((r.reason for r in self.shares if r.coverage == KEPT), None),
			"open": None if self.left is None else flt(self.left - shared - kept, self.digits),
			"stale": bool(stale),
			"error": self.error or None,
		}


def costs(rows, shares=(), digits=None):
	"""[Cost] of the factory postings among the stored rows, each with the shares that were given of it."""
	digits = precision() if digits is None else digits
	postings = {r.source_key: r for r in rows if r.layer == POSTING and r.event == EXPENSE}
	below = {}
	for r in rows:
		if r.root_key not in postings or r.source_key == r.root_key or r.signed_base_amount is None:
			continue
		kind = (
			"credits"
			if r.layer == POSTING
			else ("retained" if r.event == LEFT else "others")
			if r.layer == "ATTRIBUTION"
			else None
		)
		below.setdefault(r.root_key, {}).setdefault(kind, []).append(r)
	out = []
	for key, posting in postings.items():
		mine = below.get(key, {})
		out.append(Cost(posting, *(mine.get(kind, []) for kind in ("credits", "others", "retained")), digits))
	by_key = {cost.key: cost for cost in out}
	for share in shares:
		if share.parent_key in by_key:
			by_key[share.parent_key].shares.append(share)
	return sorted(out, key=lambda cost: (cost.month, cost.posting.account or "", cost.key))


def of_plan(plan_version):
	"""([Cost], the shares whose cost is not in the plan any more)"""
	shares = revenue_plan.factory_details(plan_version)
	found = costs(revenue_plan.details(plan_version), shares)
	known = {cost.key for cost in found}
	return found, [r for r in shares if r.parent_key not in known]


def without_cost(shares):
	"""Shares whose cost left the plan, told as the costs are."""
	digits, by = precision(), {}
	for r in shares:
		by.setdefault((r.parent_key, cstr(r.period_start)), []).append(r)
	return [
		{
			"source_key": key,
			"month": month,
			"source_doctype": rows[0].source_doctype,
			"source_name": rows[0].source_name,
			"revision": rows[0].revision,
			"component": rows[0].component,
			"account": rows[0].account,
			"cost_center": rows[0].original_cost_center,
			"statement_line": rows[0].statement_line,
			**dict.fromkeys(("whole", "loaded", "left", "open", "reason")),
			"shared": -flt(sum(r.signed_base_amount for r in rows if r.coverage != KEPT), digits),
			"kept": -flt(sum(r.signed_base_amount for r in rows if r.coverage == KEPT), digits),
			"stale": True,
			"error": _("{0}: this cost is not in the plan any more, and it has shares. Remove them").format(
				key
			),
		}
		for (key, month), rows in sorted(by.items())
	]


# the file


class File:
	"""The rows of a file, checked against the plan. Nothing is written."""

	def __init__(self, doc, content):
		self.doc, self.digits = doc, precision()
		self.errors, self.given, self.rows = [], {}, []
		self.costs = {cost.key: cost for cost in of_plan(doc.name)[0]}
		self.sales, self.made = {}, {}
		for r in revenue_plan.details(doc.name, event=("in", ["SALES_GROSS", "COGS", *MADE])):
			month = cstr(r.period_start)
			if r.layer == POSTING:
				self.sales.setdefault(month, []).append(r)
			elif r.layer == "DRIVER":
				self.made.setdefault(month, set()).add(r.item_code)
		for line, row in admin_shares.rows_of(content, COLUMNS, OPTIONAL, self.error):
			self.check_row(line, row)
		if not self.given and not self.errors:
			self.error(0, _("The file has no rows"))
		if not self.errors:
			for key, rows in self.given.items():
				self.divide(self.costs[key], rows)

	def error(self, line, text):
		self.errors.append(_("Line {0}: {1}").format(line, text) if line else text)

	def check_row(self, line, row):
		before = len(self.errors)
		if row.plan_version != self.doc.name:
			self.error(line, _("it is for the plan {0}").format(row.plan_version))
		cost = self.costs.get(row.source_key)
		if not cost or not (cost.row or cost.error):
			return self.error(
				line,
				_("no factory cost of the plan has something left under the key {0}").format(row.source_key),
			)
		if cost.error:
			return self.error(line, cost.error)
		if row.period_start != cost.month:
			self.error(
				line,
				_("this cost is of the month {0}, and the file says {1}").format(
					cost.month, row.period_start or "-"
				),
			)
		if row.source_revision != cost.revision:
			self.error(
				line,
				_(
					"it was prepared for the revision {0} of the source, and the plan has {1}. Take a new file"
				).format(row.source_revision or "-", cost.revision),
			)
		self.check_who(line, row, cost.month)
		self.check_amount(line, row, cost)
		row.who = (row.item_code, row.customer, row.sales_channel, row.sales_row_id)
		rows = self.given.setdefault(cost.key, [])
		if any(r.who == row.who for r in rows):
			self.error(
				line,
				_("{0} is there twice for one cost").format(
					", ".join(filter(None, row.who)) or _("the part that is kept")
				),
			)
		if len(self.errors) == before:
			rows.append(row)

	def check_who(self, line, row, month):
		if not row.item_code:
			if not row.reason:
				self.error(line, _("a part that is kept, and that no item carries, needs a reason"))
			if row.customer or row.sales_channel or row.sales_row_id:
				self.error(line, _("a part without an item cannot name a customer or a channel"))
			return
		if admin_shares.sales_of(self.sales.get(month, ()), row):
			return
		if row.item_code in self.made.get(month, ()) and not (
			row.customer or row.sales_channel or row.sales_row_id
		):
			return  # made this month and not sold in it
		self.error(
			line,
			_("the revenue plan of the month has no {0}").format(
				", ".join(filter(None, (row.item_code, row.customer, row.sales_channel, row.sales_row_id)))
			),
		)

	def check_amount(self, line, row, cost):
		if bool(row.amount) == bool(row.percent):
			return self.error(line, _("write either an amount or a percentage"))
		try:
			number = float(row.amount or row.percent)
		except ValueError:
			number = float("nan")
		if not abs(number) < 1e15:
			return self.error(line, _("this is not a number: {0}").format(row.amount or row.percent))
		if not number:
			return self.error(line, _("a share of zero says nothing. Leave the line out"))
		if row.percent:
			if not row.basis:
				self.error(line, _("a percentage needs its basis: what it was calculated from"))
			if not 0 < number <= 100:
				self.error(line, _("the percentage must be between 0 and 100: {0}").format(row.percent))
			row.share = number
			return
		if flt(number, self.digits) != number:
			self.error(line, _("the amount must be to the cent, such as 1250.50: {0}").format(row.amount))
		if number * cost.left < 0:
			self.error(
				line,
				_("the amount must have the sign of what is left, {0}: {1}").format(
					cost.money(cost.left), row.amount
				),
			)
		row.number = number

	def divide(self, cost, rows):
		"""The amounts of the rows. Percentages are of what is left, and their cents add up to their sum."""
		shares = {i: r.share for i, r in enumerate(rows) if r.share}
		if shares:
			whole = flt(cost.left * flt(sum(shares.values()), 6) / 100, self.digits)
			for i, amount in revenue_plan.apportion(whole, shares, self.digits).items():
				rows[i].number = amount
		given = flt(sum(r.number for r in rows), self.digits)
		if flt(cost.left - given, self.digits) * cost.left < 0:
			return self.error(
				0,
				_("{0}, {1}: {2} are left of this cost, and the file gives {3}").format(
					cost.key,
					formatdate(cost.month, "MMM YYYY"),
					cost.money(cost.left),
					cost.money(given),
				),
			)
		self.rows += [self.detail(cost, r) for r in rows if flt(r.number, self.digits)]

	def detail(self, cost, row):
		who, item, proven = admin_shares.identity(self.sales.get(cost.month, ()), row)
		if row.item_code and not item.item_group:
			item = frappe.db.get_value("Item", row.item_code, ["item_group", "brand"], as_dict=True)
		out = frappe._dict(cost.row)  # what it is, where it was posted and its line of the statement
		out.update(
			source_key="|".join(("FB", cost.key, *(cstr(v) for v in row.who)))
			if row.item_code
			else f"FB|{cost.key}|{KEPT}",
			parent_key=cost.key,
			root_key=cost.posting.source_key,
			allocation_ref=cost.key,
			layer=FACTORY,
			signed_base_amount=-row.number,
			source_amount=-row.number,
			source_currency=self.doc.currency,
			exchange_rate=1,
			qty=0,
			uom=None,
			revision=cost.revision,
			item_code=row.item_code or None,
			item_group=item.item_group,
			brand=item.brand,
			product_cost_center=item.product_cost_center,
			receiving_cost_center=item.product_cost_center or cost.posting.original_cost_center,
			customer=row.customer or who.customer,
			customer_group=who.customer_group,
			territory=who.territory,
			sales_person=None,
			sales_channel=row.sales_channel or (who.sales_channel if proven else None),
			sales_row_id=who.sales_row_id if proven else None,
			coverage=KEPT if not row.item_code else "COMPLETE" if who else "NO_CUSTOMER",
			reason=row.reason or None,
			share_percent=row.share or 0,
			share_basis=row.basis or None,
		)
		return out

	def result(self):
		"""What each cost would have, and what each share is now and would be."""
		out = []
		for key in self.given:
			cost, before = self.costs[key], {}
			for r in cost.shares:
				before[r.source_key] = r
			after = {r.source_key: r for r in self.rows if r.parent_key == key}
			cost.shares = list(after.values())
			for name in [*after, *(k for k in before if k not in after)]:
				old, new = before.get(name), after.get(name)
				r = new or old
				was, now = (-flt(x.signed_base_amount) if x else 0.0 for x in (old, new))
				out.append(
					{
						"source_key": key,
						**{
							f: r.get(f) or None
							for f in (
								"item_code",
								"customer",
								"sales_channel",
								"coverage",
								"reason",
								"share_basis",
							)
						},
						"share_percent": flt(r.get("share_percent")) or None,
						"cost_center": r.receiving_cost_center,
						"before": was,
						"amount": now,
						"change": flt(now - was, self.digits),
					}
				)
		return {
			"errors": self.errors[:SHOWN],
			"more": max(len(self.errors) - SHOWN, 0),
			"currency": self.doc.currency,
			"costs": [self.costs[key].about() for key in self.given] if not self.errors else [],
			"rows": out if not self.errors else [],
		}


def seen(doc, content):
	"""What a person looked at: this plan, its source, the shares it had and the file."""
	return planning.digest([doc.name, doc.detail_fingerprint, doc.factory_fingerprint or "", content])


def open_draft(plan_version, lock=False):
	doc = revenue_plan.draft(plan_version, lock)
	revenue_plan.check_draft(doc)
	if not doc.revenue_months:
		frappe.throw(_("Apply the approved revenue plan first: it has the costs of the factory"))
	return doc


@frappe.whitelist()
def costs_of(plan_version):
	"""The factory's costs in the plan with what was loaded, left, given and kept of each, and a file to fill."""
	doc = open_draft(plan_version)
	found, gone = of_plan(doc.name)
	out = io.StringIO()
	writer = csv.writer(out)
	writer.writerow([*COLUMNS, *OPTIONAL])
	for cost in found:
		if cost.left:
			writer.writerow([doc.name, cost.key, cost.month, cost.revision, *[""] * (1 + len(OPTIONAL))])
	return {
		"currency": doc.currency,
		"costs": [*(cost.about() for cost in found), *without_cost(gone)],
		"content": out.getvalue(),
	}


@frappe.whitelist()
def preview_attribution(plan_version, content):
	doc = open_draft(plan_version)
	return dict(File(doc, content).result(), fingerprint=seen(doc, content))


@frappe.whitelist(methods=["POST"])
def attribute_costs(plan_version, content, fingerprint, request_id=None):
	"""Write the previewed shares in the place of those that the same costs had. The other costs keep theirs."""
	doc = revenue_plan.draft(plan_version, lock=True)
	digest = planning.digest([plan_version, content, fingerprint])
	key = revenue_plan.request_key(request_id, frappe.generate_hash())
	if done := revenue_plan.answered(key, digest):
		return done
	doc = open_draft(plan_version, lock=True)
	if seen(doc, content) != fingerprint:
		frappe.throw(
			_("The source, the shares of this plan or the file changed after the preview. Preview it again."),
			title=_("The preview is out of date"),
		)
	found = File(doc, content)
	if found.errors:
		frappe.throw("<br>".join(found.errors[:SHOWN]), title=_("Nothing was written"))
	for source_key in found.given:
		take_out(doc, source_key)
	revenue_plan.write_details(doc, found.rows, SHARE_FIELDS)
	revenue_plan.save(doc)
	months = sorted({found.costs[k].month for k in found.given})
	result = {"costs": len(found.given), "rows": len(found.rows)}
	return revenue_plan.answer(key, digest, doc, "Factory Shares", months[0], months[-1], result)


@frappe.whitelist(methods=["POST"])
def remove_attribution(plan_version, source_key):
	"""Take the shares of one cost out of a draft, also when the cost itself is not in it any more."""
	doc = open_draft(plan_version, lock=True)
	take_out(doc, source_key)
	revenue_plan.save(doc)


def take_out(doc, source_key):
	names = [
		revenue_plan.detail_name(doc.name, r.source_key)
		for r in revenue_plan.factory_details(doc.name)
		if r.parent_key == source_key
	]
	if names:
		frappe.db.delete(DETAIL, {"name": ("in", names)})


# the plan and its release


def check(plan):
	"""The shares must still be those of a cost the plan has, and someone accepts what nobody decided."""
	doc = plan.doc
	found, gone = of_plan(doc.name)
	for one in without_cost(gone):
		plan.add_problem(one["error"])
	unfinished = []
	for cost in found:
		if not cost.shares:
			continue
		one = cost.about()
		if one["error"]:
			plan.add_problem(one["error"])
		elif one["stale"] or one["open"] * cost.left < 0:
			plan.add_problem(
				_(
					"{0}, {1}: the source changed after its factory cost was shared. Share it again, or remove the shares"
				).format(cost.key, formatdate(cost.month, "MMM YYYY"))
			)
		elif one["open"]:
			unfinished.append(one)
	if unfinished:
		plan.gap(
			["factory", *([one["source_key"], one["open"]] for one in unfinished)],
			_(
				"A part of these factory costs is neither given to an item nor kept with a reason, so no item has its whole cost: {0}"
			).format("; ".join(f"{one['source_key']} ({plan.money(one['open'])})" for one in unfinished)),
		)
	if doc.parent_version and doc.docstatus == 0 and not any(cost.shares for cost in found):
		left = {cost.key for cost in found if cost.left}
		theirs = {r.parent_key for r in revenue_plan.factory_details(doc.parent_version)}
		if left & theirs:
			plan.gap(
				["factory of", doc.parent_version],
				_(
					"The shares of the factory's costs in {0} were not taken to this version. Share them here, or leave these costs without an item"
				).format(doc.parent_version),
			)


def decisions(plan_version):
	"""What was decided of each cost that has shares, for the copy that is kept with an approved plan."""
	fields = ("source_key", "month", "source_name", "revision", "account", "cost_center", "statement_line")
	amounts = ("whole", "loaded", "left", "shared", "kept", "open", "reason")
	return [
		dict(
			{f: one[f] for f in (*fields, *amounts)},
			basis=sorted({r.share_basis for r in cost.shares if r.share_basis}),
		)
		for cost in of_plan(plan_version)[0]
		if cost.shares
		for one in [cost.about()]
	]


def divided(rows, plan_version, fingerprint, digits):
	"""(rows, conflict, [unfinished]): the rows of a released plan with the shares in the place of the row they explain.

	The whole of what was left is never beside its parts. What nobody decided stays, and says so."""
	shares = revenue_plan.factory_details(plan_version)
	if revenue_plan.shares_fingerprint(shares) != (fingerprint or None):
		return [], True, []
	if not shares:
		return rows, False, []
	found = {c.key: c for c in costs(revenue_plan.details(plan_version), shares, digits) if c.shares}
	if {r.parent_key for r in shares} - set(found):
		return [], True, []
	out, open_ones = [], []
	months = {cstr(r["period_start"]) for r in rows}
	for row in rows:
		cost = found.get(row["source_key"])
		if not cost:
			out.append(row)
			continue
		one = cost.about()
		if one["error"] or one["stale"] or one["open"] * cost.left < 0:
			return [], True, []
		out += [
			dict({f: r.get(f) for f in row}, layer="ATTRIBUTION", period_start=cost.month)
			for r in cost.shares
		]
		if one["open"]:
			open_ones.append(one)
			out.append(
				dict(
					row,
					source_key=f"{row['source_key']}|{OPEN}",
					signed_base_amount=-one["open"],
					source_amount=-one["open"],
					coverage=OPEN,
				)
			)
	return out, False, [one for one in open_ones if one["month"] in months]
