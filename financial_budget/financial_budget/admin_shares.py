"""Shares of an administration cost between the items of the revenue plan. For analysis only.

The cost itself is one assumption of the plan, with a key. A file gives its share of each item in a month, and
they must add up to it. They are kept as details of the layer ADMIN_ANALYTIC, which never reach a Budget.

What is shared is the amount of an account and a cost center in a month, and it is shared once, whatever number of
assumptions name that account and cost center."""

import csv
import io

import frappe
from frappe import _
from frappe.utils import cstr, flt, formatdate, getdate

from financial_budget.financial_budget import planning, revenue_plan
from financial_budget.financial_budget.budget_variance import precision
from financial_budget.financial_budget.revenue_plan import ADMIN, DETAIL, FIELDS, ORIGIN, POSTING

COLUMNS = (
	"plan_version",
	"admin_source_key",
	"period_start",
	"rb_revision",
	"share_id",
	"item_code",
	"amount",
)
OPTIONAL = ("customer", "sales_channel", "reason", "sales_row_id")
SHOWN = 50


def root_key(source_key, start):
	return f"FB|{source_key}|{cstr(start)}"


class File:
	"""The rows of a file, checked against the plan. Nothing is written."""

	def __init__(self, plan, content):
		self.plan, self.doc, self.digits = plan, plan.doc, precision()
		self.errors, self.rows, self.roots = [], [], {}
		self.assets = {r.source_key: r for r in self.doc.rules if r.source_key and r.origin != ORIGIN}
		self.sales = {}
		for r in revenue_plan.details(self.doc.name, layer=POSTING, event=("in", ["SALES_GROSS", "COGS"])):
			self.sales.setdefault(cstr(r.period_start), []).append(r)
		self.replaced = []  # (key, month) of shares whose place the file takes, beside its own
		self.read(content)
		self.check_once()
		self.check_totals()

	def error(self, line, text):
		self.errors.append(_("Line {0}: {1}").format(line, text) if line else text)

	def read(self, content):
		reader = csv.DictReader(io.StringIO(cstr(content).lstrip("\ufeff")))
		names = [cstr(n).strip() for n in reader.fieldnames or []]
		if set(COLUMNS) - set(names) or set(names) - {*COLUMNS, *OPTIONAL} or len(names) != len(set(names)):
			return self.error(
				0,
				_("The first row must have these columns: {0}. Optional: {1}").format(
					", ".join(COLUMNS), ", ".join(OPTIONAL)
				),
			)
		reader.fieldnames, seen = names, set()
		for raw in reader:
			line = reader.line_num
			if None in raw or None in raw.values():
				self.error(line, _("it does not have the columns of the first row"))
				continue
			row = frappe._dict({k: v.strip() for k, v in raw.items()})
			row.sales_channel = revenue_plan.channel(row.sales_channel)
			if not any(row.values()):
				continue
			before = len(self.errors)
			amount = self.check_row(line, row)
			if (row.admin_source_key, row.share_id) in seen or not row.share_id:
				self.error(
					line, _("share_id must be there, once for each cost: {0}").format(row.share_id or "-")
				)
			seen.add((row.admin_source_key, row.share_id))
			if len(self.errors) == before:
				self.add(row, amount)
		if not self.rows and not self.errors:
			self.error(0, _("The file has no rows"))

	def check_row(self, line, row):
		if row.plan_version != self.doc.name:
			self.error(line, _("it is for the plan {0}").format(row.plan_version))
		asset = self.assets.get(row.admin_source_key)
		if not asset or not (asset.account and asset.cost_center):
			self.error(
				line,
				_("no assumption with an account and a cost center has the key {0}").format(
					row.admin_source_key
				),
			)
		try:
			start = getdate(row.period_start)
		except Exception:
			start = None
		month = cstr(start)
		if month not in self.sales:
			self.error(line, _("the revenue plan of {0} was not applied").format(row.period_start))
			return
		row.period_start = month
		if asset and self.number(asset, start) is None:
			self.error(line, _("{0} has no amount in {1}").format(row.admin_source_key, row.period_start))
		wanted = cost_version(self.doc, month)
		if row.rb_revision != wanted:
			self.error(
				line, _("it was prepared for {0}, and the plan has {1}").format(row.rb_revision, wanted)
			)
		if row.item_code:
			known = [
				r
				for r in self.sales[month]
				if r.item_code == row.item_code
				and (not row.customer or r.customer == row.customer)
				and (not row.sales_channel or r.sales_channel == row.sales_channel)
				and (not row.sales_row_id or r.sales_row_id == row.sales_row_id)
			]
			if not known:
				self.error(
					line,
					_("the revenue plan of the month has no {0}").format(
						", ".join(
							filter(None, (row.item_code, row.customer, row.sales_channel, row.sales_row_id))
						)
					),
				)
		elif not row.reason:
			self.error(line, _("a part that no item carries needs a reason"))
		elif row.customer or row.sales_channel or row.sales_row_id:
			self.error(line, _("a part without an item cannot name a customer or a channel"))
		try:
			amount = float(row.amount)
		except ValueError:
			amount = -1.0
		if not 0 <= amount < 1e15 or flt(amount, self.digits) != amount:
			self.error(
				line,
				_("the amount must be a positive number to the cent, such as 1250.50: {0}").format(
					row.amount
				),
			)
			return
		return amount

	def number(self, asset, start):
		"""The amount of the cost in the month, as the plan has it after every assumption and adjustment."""
		i = next((i for i, (first, _end) in enumerate(self.plan.months) if first == start), None)
		cell = self.plan.cells.get((asset.account, asset.cost_center, i))
		return cell and cell["amount"]

	def add(self, row, amount):
		asset = self.assets[row.admin_source_key]
		key = root_key(row.admin_source_key, row.period_start)
		self.roots.setdefault((row.admin_source_key, row.period_start), []).append(amount)
		sold = (
			[
				r
				for r in self.sales[row.period_start]
				if r.item_code == row.item_code
				and r.event == "SALES_GROSS"
				and (not row.sales_channel or r.sales_channel == row.sales_channel)
				and (not row.sales_row_id or r.sales_row_id == row.sales_row_id)
			]
			if row.item_code
			else []
		)
		# the customer comes from the file, or from the sale it names; one item with one customer proves nothing
		mine = (
			[r for r in sold if r.customer == row.customer]
			if row.customer
			else sold
			if row.sales_row_id
			else []
		)
		# what the item is comes from its sales: the cost of goods sold does not say its product center
		own = [r for r in self.sales[row.period_start] if r.item_code == row.item_code]
		item = next(iter(mine or sorted(own, key=lambda r: r.event != "SALES_GROSS")), frappe._dict())
		who = mine[0] if mine else frappe._dict()
		out = dict.fromkeys(FIELDS)
		out.update(
			source_key=f"{key}|{row.share_id}",
			parent_key=key,
			root_key=key,
			allocation_ref=row.admin_source_key,
			layer=ADMIN,
			event="ADMINISTRATION",
			period_start=row.period_start,
			account=asset.account,
			original_cost_center=asset.cost_center,
			signed_base_amount=-amount,
			source_amount=-amount,
			source_currency=self.doc.currency,
			exchange_rate=1,
			source_row_id=row.share_id,
			revision=row.rb_revision,
			item_code=row.item_code,
			item_group=item.item_group,
			brand=item.brand,
			product_cost_center=item.product_cost_center,
			receiving_cost_center=item.product_cost_center,
			customer=row.customer or who.customer,
			customer_group=who.customer_group,
			territory=who.territory,
			sales_channel=row.sales_channel or (who.sales_channel if len(mine) == 1 else None),
			sales_row_id=who.sales_row_id if len(mine) == 1 else None,
			reason=row.reason,
			coverage="NOT_ATTRIBUTED" if not row.item_code else "COMPLETE" if mine else "NO_CUSTOMER",
		)
		self.rows.append(out)

	def check_once(self):
		"""One cost is one account, cost center and month. Shares of it under another key are refused, in the file or in
		the plan, unless the amount of the month is the file's to share: its own assumption, or nobody's any more."""
		if self.errors:
			return
		kept, places = {}, {}
		for key, month in stored(self.doc.name):
			asset = self.assets.get(key)
			if asset:
				kept.setdefault((asset.account, asset.cost_center, month), set()).add(key)
			else:
				kept.setdefault((*stored_place(self.doc.name, key, month), month), set()).add(key)
		for key, month in self.roots:
			asset = self.assets[key]
			places.setdefault((asset.account, asset.cost_center, month), []).append(key)
		for (account, center, month), keys in sorted(places.items()):
			mine = owner(self.plan, account, center, month)
			others = kept.get((account, center, month), set()) - set(keys)
			if len(keys) == 1:
				given_up = {k for k in others if mine == keys[0] or k not in self.assets}
				self.replaced += [(k, month) for k in sorted(given_up)]
				others -= given_up
			if len(keys) > 1 or others:
				self.error(0, twice(account, center, month, {*keys, *others}))

	def check_totals(self):
		if self.errors:
			return
		for (key, month), amounts in sorted(self.roots.items()):
			whole, given = self.number(self.assets[key], getdate(month)), flt(sum(amounts), self.digits)
			if flt(whole - given, self.digits):
				self.error(
					0,
					_("{0}, {1}: the shares are {2} and the plan has {3}").format(
						key, formatdate(month, "MMM YYYY"), self.plan.money(given), self.plan.money(whole)
					),
				)

	def result(self):
		return {
			"errors": self.errors[:SHOWN],
			"more": max(len(self.errors) - SHOWN, 0),
			"rows": len(self.rows),
			"totals": [
				{"key": key, "month": month, "shares": len(amounts), "amount": flt(sum(amounts), self.digits)}
				for (key, month), amounts in sorted(self.roots.items())
			],
		}


def stored(plan_version):
	"""[(key, month)] of the shares the plan has."""
	rows = frappe.get_all(
		DETAIL,
		filters={"plan_version": plan_version, "layer": ADMIN},
		fields=["allocation_ref", "period_start"],
		group_by="allocation_ref, period_start",
		limit=0,
	)
	return [(r.allocation_ref, cstr(r.period_start)) for r in rows]


def stored_place(plan_version, key, month):
	return frappe.db.get_value(
		DETAIL,
		{"plan_version": plan_version, "layer": ADMIN, "allocation_ref": key, "period_start": month},
		["account", "original_cost_center"],
	)


def owner(plan, account, center, month):
	"""The key of the assumption that says the amount of the month, if one with a key does."""
	i = next((i for i, (start, _end) in enumerate(plan.months) if cstr(start) == cstr(month)), None)
	row = None if i is None else plan.rule_for(account, center, i)
	return row.source_key if row and row.origin != ORIGIN else None


def twice(account, center, month, keys):
	return _("{0}, {1}, {2}: one cost is shared once, and here it is under {3}").format(
		account, center, formatdate(month, "MMM YYYY"), ", ".join(sorted(keys))
	)


def cost_version(doc, month):
	"""The cost plan the month was applied with: its items are the ones the shares may name."""
	entry = revenue_plan.applied(doc).get(month, {}).get("manifest") or {}
	return (entry.get("cost") or {}).get("name")


def open_draft(plan_version, lock=False):
	doc = revenue_plan.draft(plan_version, lock)
	revenue_plan.check_draft(doc)
	if not doc.revenue_months:
		frappe.throw(_("Apply the approved revenue plan first: the shares name its items"))
	return doc


@frappe.whitelist()
def preview_shares(plan_version, content):
	return File(planning.Plan(open_draft(plan_version)).run(), content).result()


@frappe.whitelist(methods=["POST"])
def import_shares(plan_version, content, request_id=None):
	"""Replace the shares of each cost and month in the file. The amount of the cost does not change."""
	doc = open_draft(plan_version, lock=True)
	digest = planning.digest([plan_version, content])
	# the same file may be wanted again after another one, so only a request that says so is the same request
	key = revenue_plan.request_key(request_id, frappe.generate_hash())
	if done := revenue_plan.answered(key, digest):
		return done
	found = File(planning.Plan(doc).run(), content)
	if found.errors:
		frappe.throw("<br>".join(found.errors[:SHOWN]), title=_("Nothing was imported"))
	for source_key, month in [*found.roots, *found.replaced]:
		frappe.db.delete(
			DETAIL,
			{"plan_version": doc.name, "layer": ADMIN, "allocation_ref": source_key, "period_start": month},
		)
	revenue_plan.write_details(doc, found.rows)
	revenue_plan.save(doc)
	months = sorted(month for _key, month in found.roots)
	return revenue_plan.answer(
		key, digest, doc, "Administration Shares", months[0], months[-1], found.result()
	)


@frappe.whitelist()
def shares_by_net_sales(plan_version, source_key):
	"""A file to review: the cost of each applied month over its sales rows, by net sales. A month whose amount is
	that of another assumption with a key is left to the file of that one."""
	doc = open_draft(plan_version)
	plan = planning.Plan(doc).run()
	asset = next((r for r in doc.rules if r.source_key == source_key and r.origin != ORIGIN), None)
	if not asset:
		frappe.throw(_("No assumption has the key {0}").format(source_key))
	out = io.StringIO()
	writer = csv.writer(out)
	writer.writerow([*COLUMNS, *OPTIONAL])
	starts = {cstr(start): i for i, (start, _end) in enumerate(plan.months)}
	for month in sorted(revenue_plan.applied(doc)):
		cell = plan.cells.get((asset.account, asset.cost_center, starts[month]))
		if not cell or not cell["amount"]:
			continue
		if owner(plan, asset.account, asset.cost_center, month) not in (None, source_key):
			continue
		net, who = {}, {}
		for r in revenue_plan.details(
			doc.name, period_start=month, layer=POSTING, event=("in", list(revenue_plan.SALES))
		):
			net[r.sales_row_id] = net.get(r.sales_row_id, 0.0) + flt(r.signed_base_amount)
			who[r.sales_row_id] = r
		# to the cent on the sales rows themselves, so that every way of adding them up agrees
		parts = revenue_plan.apportion(cell["amount"], {k: v for k, v in net.items() if v > 0}, plan.digits)
		order = sorted(parts, key=lambda k: (who[k].item_code, who[k].customer or "", str(k)))
		for n, key in enumerate(order, 1):
			r = who[key]
			writer.writerow(
				[
					doc.name,
					source_key,
					month,
					cost_version(doc, month),
					f"{source_key}-{month[:7]}-{n}",
					r.item_code,
					f"{parts[key]:.{plan.digits}f}",
					r.customer,
					r.sales_channel,
					"",
					key,
				]
			)
	return out.getvalue()


def check(plan):
	"""The shares must still be those of the cost, and name the items of the version that was applied."""
	doc = plan.doc
	assets = {r.source_key: r for r in doc.rules if r.source_key and r.origin != ORIGIN}
	starts = {start: i for i, (start, _end) in enumerate(plan.months)}
	rows = frappe.get_all(
		DETAIL,
		filters={"plan_version": doc.name, "layer": ADMIN},
		fields=[
			"allocation_ref",
			"period_start",
			"account",
			"original_cost_center",
			"revision",
			"sum(signed_base_amount) as amount",
		],
		group_by="allocation_ref, period_start, account, original_cost_center, revision",
		limit=0,
	)
	places = {}
	for row in rows:
		places.setdefault((row.account, row.original_cost_center, row.period_start), set()).add(
			row.allocation_ref
		)
	for (account, center, month), keys in sorted(places.items()):
		if len(keys) > 1:
			plan.add_problem(
				_("{0}. Import the shares of one of them again").format(twice(account, center, month, keys))
			)
	for row in rows:
		asset, month = assets.get(row.allocation_ref), getdate(row.period_start)
		cell = asset and plan.cells.get((asset.account, asset.cost_center, starts.get(month)))
		same_place = asset and (asset.account, asset.cost_center) == (row.account, row.original_cost_center)
		if not cell or not same_place or flt(cell["amount"] + row.amount, plan.digits):
			plan.add_problem(
				_("The shares of {0} in {1} are {2}, and the plan has {3}. Import them again").format(
					row.allocation_ref,
					formatdate(month, "MMM YYYY"),
					plan.money(-flt(row.amount)),
					plan.money(cell["amount"] if cell and same_place else 0),
				)
			)
		elif row.revision != cost_version(doc, cstr(month)):
			plan.add_problem(
				_(
					"The shares of {0} in {1} were prepared for {2}, which is not the cost plan applied. Import them again"
				).format(row.allocation_ref, formatdate(month, "MMM YYYY"), row.revision)
			)
