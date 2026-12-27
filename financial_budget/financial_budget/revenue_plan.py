"""The approved plan of the app Revenue Budget in a draft Plan Version: preview it, apply it, and keep it true.

Revenue Budget is optional and answers through one function, epm.v1's read_approved_plan. Its rows are kept as
Revenue Plan Detail. Only POSTING rows make the plan: they are added up by account, cost center and month, and
each sum becomes one Monthly Amount assumption that this module owns. The other rows explain those sums.

Rows carry the effect on profit: income is positive and cost is negative. The planning engine works with the
natural sign of the account, so an expense is turned over once, here (`to_natural`).

Three questions are kept apart: what the source plans (`summary`), where each amount goes (`route`), and whether
the result may be applied (errors) or approved (`holds`).
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, fmt_money, formatdate, getdate, now, now_datetime

from financial_budget.financial_budget import access, planning
from financial_budget.financial_budget.advanced_statements.mapping import Mapping
from financial_budget.financial_budget.advanced_statements.readers import restricted_scope
from financial_budget.financial_budget.budget_variance import precision

READER = "revenue_budget.api.epm_v1.read_approved_plan"
SCHEMA = "epm.v1"
ORIGIN = "Revenue Budget"
DETAIL, REQUEST, RULES = "Revenue Plan Detail", "Revenue Plan Request", "Revenue Budget Mapping"
POSTING, ADMIN = "POSTING", "ADMIN_ANALYTIC"
FACTORY = "FACTORY_ANALYTIC"  # what this app says of a factory cost; factory_shares writes it
EVENTS = {  # postings that come without an account, or with one that finance may replace, as the mapping calls them
	"SALES_GROSS": "Gross Sales",
	"LINE_DISCOUNT": "Line Discount",
	"SALES_RETURN": "Sales Return",
	"COMMERCIAL_DISCOUNT": "Commercial Discount",
	"COGS": "Cost of Goods Sold",
	"ABSORPTION": "Factory Cost Absorbed",
}
SALES = ("SALES_GROSS", "LINE_DISCOUNT", "SALES_RETURN", "COMMERCIAL_DISCOUNT")
PRICED = SALES[:3]  # with the currency of their sale; the other amounts are in that of the company
SUMMARY = {  # the lines of the source's own statement, from its postings alone
	"gross_sales": ("SALES_GROSS",),
	"line_discount": ("LINE_DISCOUNT",),
	"returns": ("SALES_RETURN",),
	"commercial_discount": ("COMMERCIAL_DISCOUNT",),
	"net_sales": SALES,
	"cogs": ("COGS",),
	"factory": ("FACTORY_EXPENSE", "ABSORPTION"),
	"selling": ("SELLING_EXPENSE",),
}
HOME = "LOCAL"  # the channel of the exchange contract whose sales the income account of an item is for
COMPLETE, PENDING = "COMPLETE", "ACCOUNT_PENDING"
SETTLED = (COMPLETE, "RETAINED", "UNIDENTIFIED")  # what a row may say about itself in a plan that is applied
NO_COST, UNSURE_COST = ("NO_COST_PLAN",), ("NO_COST_PLAN", "COST_PLAN_STALE", "ITEM_WITHOUT_COST")
HOLDS = ("DRAFT_BUDGETS_PENDING",)  # a draft may take the plan, and is not approved before this is settled
ANSWERED_HERE = ("MISSING_INCOME_ACCOUNT",)  # the source leaves it to the mapping, which refuses it by itself
ZERO = "CONFIRMED_ZERO"
# fields of the Plan Version that only this module writes
OWNED = (
	"revenue_from",
	"revenue_to",
	"revenue_rows",
	"revenue_applied_by",
	"revenue_applied_on",
	"revenue_months",
	"detail_fingerprint",
	"factory_fingerprint",
)
KEYS = ("source_key", "parent_key", "root_key", "allocation_ref")
TEXTS = (
	"layer",
	"event",
	"component",
	"account",
	"original_cost_center",
	"receiving_cost_center",
	"product_cost_center",
	"statement_line",
	"sales_channel",
	"item_code",
	"item_group",
	"brand",
	"customer",
	"customer_group",
	"territory",
	"sales_person",
	"uom",
	"source_currency",
	"source_doctype",
	"source_name",
	"source_row_id",
	"revision",
	"sales_row_id",
	"mapping_rule",
	"coverage",
)
NUMBERS = ("signed_base_amount", "qty", "source_amount", "exchange_rate")
NOTES = (
	"statement_rule",
	"reason",
)  # not in the fingerprint: written for a reader, in the language of whoever applied the plan
FIELDS = ("period_start", *KEYS, *TEXTS, *NUMBERS, *NOTES)
SHARE_FIELDS = (*FIELDS, "share_percent", "share_basis")
BATCH = 2000
ERROR, WARNING = "ERROR", "WARNING"


def to_natural(amount, account):
	return amount if account.root_type == "Income" else -amount


def rows_fingerprint(rows):
	"""The same for the same rows in any order, and in any language."""
	return planning.digest(
		sorted(
			[
				cstr(r.get("period_start")),
				*(cstr(r.get(f)) for f in (*KEYS, *TEXTS)),
				*(f"{flt(r.get(f), 6) + 0.0:.6f}" for f in NUMBERS),
			]
			for r in rows
		)
	)


def apportion(amount, weights, digits):
	"""`amount` over {key: weight}, adding up exactly: each part is cut to the cent and the cents left go to
	the largest fractions, then by key."""
	whole, scale = sum(weights.values()), 10**digits
	if not whole:
		return {}
	units = round(flt(amount, digits) * scale)
	exact = {key: units * weight / whole for key, weight in weights.items()}
	parts = {key: int(value) for key, value in exact.items()}
	left, step = units - sum(parts.values()), 1 if units >= 0 else -1
	for key in sorted(parts, key=lambda k: (-round(abs(exact[k] - parts[k]), 6), str(k)))[: abs(left)]:
		parts[key] += step
	return {key: flt(value / scale, digits) for key, value in parts.items()}


# reading the source


def source_reader():
	"""The function of Revenue Budget, or None when the app is not on this site or is too old for it."""
	if "revenue_budget" not in frappe.get_installed_apps():
		return None
	try:
		return frappe.get_attr(READER)
	except (ImportError, AttributeError):
		return None


def read_source(company, start, end, manifest=None):
	"""The answer of Revenue Budget. With a manifest, the documents it names must still be the approved ones."""
	reader = source_reader()
	if not reader:
		frappe.throw(
			_(
				"The app Revenue Budget is not installed here, or its version has no approved plan to read. Plans entered by hand work without it."
			),
			title=_("Revenue Budget is not available"),
		)
	envelope = frappe._dict(reader(company, start, end, manifest=manifest))
	if envelope.schema_version != SCHEMA:
		frappe.throw(
			_("Revenue Budget answered in the format {0}, and this app reads {1}").format(
				envelope.schema_version, SCHEMA
			)
		)
	envelope.rows = [
		dict(r, component=r.get("statement_line"), sales_channel=channel(r.get("sales_channel")))
		for r in envelope.rows or []
	]
	envelope.issues = [frappe._dict(i) for i in envelope.issues or []]
	return envelope


def channel(value):
	"""One spelling of the channel in this app, whatever a source or a file writes."""
	return cstr(value).strip().upper() or None


class Router:
	"""Sends an amount without an account to the account and cost center of the rule that covers it best.

	Order: the highest priority; the narrowest item (the item, then the deepest group); the narrowest customer;
	a rule that names the channel; one that names the currency of the sale. Equal rules with one destination agree; with
	two destinations they conflict. A rule for another currency does not cover the sale, and no wider rule takes its place."""

	def __init__(self, company):
		self.rules = frappe.get_all(
			RULES, filters={"company": company, "enabled": 1}, fields=["*"], order_by="name", limit=0
		)
		self.trees = {
			doctype: {n.name: n for n in frappe.get_all(doctype, fields=["name", "lft", "rgt"], limit=0)}
			for doctype in ("Item Group", "Customer Group")
		}
		self.known = {}

	def rank(self, rule, row, start, end):
		"""None when the rule does not cover the row. The smallest rank wins."""
		if EVENTS.get(row["event"]) != rule.event:
			return None
		if (rule.from_date and getdate(rule.from_date) > start) or (
			rule.to_date and getdate(rule.to_date) < end
		):
			return None
		if rule.sales_channel and rule.sales_channel != row.get("sales_channel"):
			return None
		item = self.narrow(
			rule.item_code, rule.match_item_group, "Item Group", row.get("item_code"), row.get("item_group")
		)
		customer = self.narrow(
			rule.customer,
			rule.match_customer_group,
			"Customer Group",
			row.get("customer"),
			row.get("customer_group"),
		)
		if item is None or customer is None:
			return None
		return (
			-rule.priority,
			item,
			customer,
			0 if rule.sales_channel else 1,
			0 if rule.source_currency else 1,
		)

	def narrow(self, one, group, doctype, value, value_group):
		if one:
			return (0, 0) if one == value else None
		if not group:
			return (2, 0)
		outer, inner = self.trees[doctype].get(group), self.trees[doctype].get(value_group)
		if outer and inner and outer.lft <= inner.lft and inner.rgt <= outer.rgt:
			return (1, outer.rgt - outer.lft)

	def resolve(self, row, start, end):
		"""{rule, passed_over, conflict, currency, unsure}: the rule for the row, the ones that cover it less closely,
		the equal ones when they disagree, the closer one that is for another currency, and whether equal rules disagree
		on taking the place of an account that came with the row."""
		key = (
			start,
			end,
			*(
				row.get(f)
				for f in (
					"event",
					"sales_channel",
					"item_code",
					"item_group",
					"customer",
					"customer_group",
					"source_currency",
				)
			),
		)
		if key not in self.known:
			ranked = [(rank, r) for r in self.rules if (rank := self.rank(r, row, start, end)) is not None]
			others = [
				(rank, r)
				for rank, r in ranked
				if r.source_currency and r.source_currency != row.get("source_currency")
			]
			ranked = [found for found in ranked if found not in others]
			best = min((rank for rank, _r in ranked), default=None)
			top = [r for rank, r in ranked if rank == best]
			agree = len({(r.account, r.center_source, r.cost_center) for r in top}) == 1
			self.known[key] = frappe._dict(
				rule=top[0] if agree else None,
				conflict=[] if agree or not top else [r.name for r in top],
				passed_over=[r.name for rank, r in ranked if rank != best],
				currency=next(
					(
						r
						for rank, r in sorted(others, key=lambda o: (o[0], o[1].name))
						if best is None or rank[:-1] < best[:-1]
					),
					None,
				),
				unsure=len({cint(r.replaces_item_account) for r in top}) > 1,
			)
		return self.known[key]

	def proves(self, row, account, start, end):
		"""Whether a rule of the gross sales says that this account is for the channel of the row."""
		gross = dict(row, event="SALES_GROSS")
		return any(
			r.account == account and r.sales_channel and self.rank(r, gross, start, end) is not None
			for r in self.rules
		)


class Source:
	"""Whole months of the approved plan, with a place in the ledger for every posting."""

	def __init__(self, company, months, manifest=None):
		self.company, self.months, self.digits = company, months, precision()
		self.envelope = read_source(company, months[0][0], months[-1][1], manifest)
		self.router, self.mapping = Router(company), Mapping(company)
		self.issues, self.holds, self.pending, self.places = [], [], {}, {}
		self.ends = {start: end for start, end in months}
		self.read_issues()
		self.check_envelope()
		self.rows = self.place(self.envelope.rows)
		self.check_layers()

	def issue(self, severity, message, code=None, month=None):
		entry = {"severity": severity, "message": message, "code": code, "month": cstr(month or "")}
		if entry not in self.issues:
			self.issues.append(entry)

	def read_issues(self):
		self.doubts = {}  # sales row: why its account is in doubt. A rule may settle it.
		for found in self.envelope.issues:
			if found.code == "CHANNEL_ACCOUNT_CONFLICT":
				self.doubts[found.ref] = found.message
			elif found.code not in ANSWERED_HERE:
				self.issue(found.severity, found.message, found.code, found.period_start)
			if found.code in HOLDS:
				self.holds.append(self.issues[-1])
		if self.envelope.status != COMPLETE and not self.errors():
			self.issue(
				ERROR, _("Revenue Budget says that its plan is {0}").format(self.envelope.status), "STATUS"
			)

	def errors(self):
		return [i for i in self.issues if i["severity"] == ERROR]

	def check_envelope(self):
		found, currency = self.envelope, frappe.get_cached_value("Company", self.company, "default_currency")
		if found.currency != currency or found.precision != self.digits:
			self.issue(
				ERROR,
				_(
					"Revenue Budget plans in {0} with {1} decimals, and this company's books are in {2} with {3}"
				).format(found.currency, found.precision, currency, self.digits),
			)
		strange = {cstr(r["period_start"]) for r in found.rows} - {cstr(s) for s in self.ends}
		if strange:
			self.issue(ERROR, _("Rows outside the months asked for: {0}").format(", ".join(sorted(strange))))
		keys = [r["source_key"] for r in found.rows]
		if len(keys) != len(set(keys)):
			self.issue(ERROR, _("Revenue Budget sent one row twice"))

	def summary(self):
		"""What the source plans in each month, before any account is chosen. None: the source does not know it."""
		out = []
		for start, _end in self.months:
			rows = [r for r in self.envelope.rows if cstr(r["period_start"]) == cstr(start)]
			codes = {i["code"] for i in self.errors() if i["month"] in ("", cstr(start))}
			month = {
				"month": cstr(start),
				"qty": flt(sum(flt(r["qty"]) for r in rows if r["event"] == "SALES_QTY"), 6),
			}
			posted = [r for r in rows if r["layer"] == POSTING]
			for line, events in SUMMARY.items():
				amount = flt(
					sum(r["signed_base_amount"] for r in posted if r["event"] in events), self.digits
				)
				month[line] = amount if events[0] in SALES or not codes.intersection(NO_COST) else None
			whole = flt(sum(r["signed_base_amount"] for r in posted), self.digits)
			month["before_admin"] = whole if posted and not codes.intersection(UNSURE_COST) else None
			out.append(month)
		return out

	def place(self, rows):
		"""Rows with the account and cost center of their posting."""
		self.find_shared_accounts(rows)
		below = {}
		for row in rows:
			if row["layer"] != POSTING:
				below.setdefault(row["root_key"], []).append(row)
		out = []
		for row in (r for r in rows if r["layer"] == POSTING):
			mine = below.pop(row["source_key"], [])
			for posting, under in self.route(row, mine) if row["event"] in EVENTS else [(row, mine)]:
				if posting["coverage"] not in (*SETTLED, PENDING):
					self.issue(
						ERROR,
						_("Revenue Budget says that {0} is {1}").format(
							posting["source_key"], posting["coverage"]
						),
						"COVERAGE",
						posting["period_start"],
					)
				self.check_place(posting)
				line = self.statement_line(posting)
				out.append(dict(posting, **line))
				same = {f: posting.get(f) for f in ("account", "original_cost_center", "mapping_rule")}
				out += [dict(r, **same, **line) for r in under]
		for left in below.values():  # stock and its quantities, and shares whose posting is missing
			for row in left:
				if row["layer"] != "DRIVER":
					self.issue(ERROR, _("A share has no posting: {0}").format(row["source_key"]))
				out.append(dict(row, statement_line=None))
		return out

	def find_shared_accounts(self, rows):
		"""Accounts that came with the sales of more than one channel, and no rule speaks about them."""
		found = {}
		for row in rows:
			if row["event"] == "SALES_GROSS" and row.get("account"):
				found.setdefault(row["account"], set()).add(row["sales_channel"])
		self.shared = {account for account, channels in found.items() if len(channels) > 1}

	def route(self, row, below):
		"""[(posting, rows below it)]: the posting where the mapping sends it.

		The cost of goods sold comes added up by item. Its sales say which channel and customer it was for, so when
		the rules send them to different places it is divided as those shares are, and never by one of them."""
		start = getdate(row["period_start"])
		leaves = [r for r in below if r["layer"] == "ATTRIBUTION"] if row["event"] == "COGS" else []
		if not leaves:
			return [self.settle(row, self.destination(row, start), below)]
		if flt(sum(r["signed_base_amount"] for r in leaves) - row["signed_base_amount"], self.digits):
			self.issue(
				ERROR,
				_("The sales of {0} do not explain its cost, so it cannot be sent anywhere").format(
					row["item_code"]
				),
				"DIVISION",
				start,
			)
			return [self.settle(row, None, below)]
		groups = {}
		for leaf in leaves:
			sale = dict(
				leaf, event=row["event"], account=None, original_cost_center=leaf["product_cost_center"]
			)
			place = self.destination(sale, start)
			groups.setdefault(place and (place.account, place.center), (place, []))[1].append(leaf)
		if None in groups:
			return [self.settle(row, None, below)]
		if len(groups) == 1:
			return [self.settle(row, next(iter(groups.values()))[0], below)]
		out = []
		for (account, center), (place, mine) in sorted(
			groups.items(), key=lambda g: (g[0][0], g[0][1] or "")
		):
			key = f"{row['source_key']}|TO|{account}|{center or ''}"
			names = {r["source_key"] for r in mine}
			under = [dict(r, parent_key=key, root_key=key) for r in mine]
			under += [dict(r, root_key=key) for r in below if r["parent_key"] in names]
			amount = flt(sum(r["signed_base_amount"] for r in mine), self.digits)
			part = dict(row, source_key=key, root_key=key, signed_base_amount=amount, source_amount=amount)
			out.append(self.settle(part, place, under))
		return out

	def settle(self, row, place, below):
		if place:
			row = dict(
				row,
				account=place.account,
				original_cost_center=place.center,
				mapping_rule=place.rule and f"{place.rule.name} v{place.rule.revision}",
				coverage=COMPLETE if row["coverage"] == PENDING else row["coverage"],
			)
			return row, below
		key = tuple(
			row.get(f)
			for f in ("event", "component", "item_code", "sales_channel", "account", "original_cost_center")
		)
		self.pending[key] = flt(self.pending.get(key, 0.0) + row["signed_base_amount"], self.digits)
		return dict(row, account=None, coverage=PENDING), below

	def pending_amounts(self):
		names = ("event", "component", "item_code", "sales_channel", "account", "cost_center")
		return [
			dict(zip(names, key, strict=True), label=EVENTS[key[0]], amount=amount)
			for key, amount in sorted(self.pending.items(), key=str)
		]

	def destination(self, row, start):
		"""The account and cost center of an amount, or None after saying why there is no single answer."""
		found, given = self.router.resolve(row, start, self.ends.get(start, start)), row.get("account")
		label, rule = _(EVENTS[row["event"]]), found.rule
		what = ", ".join(
			cstr(row[f])
			for f in ("item_code", "item_group", "customer", "sales_channel", "component")
			if row.get(f)
		)
		if found.currency:
			return self.refuse(
				"CURRENCY",
				start,
				_(
					"{0} ({1}) is planned in {2}, and rule {3}, which covers it best, is for {4} only. Correct the sale or its customer, or make a rule for {2}"
				).format(
					label,
					what,
					row.get("source_currency"),
					found.currency.name,
					found.currency.source_currency,
				),
			)
		if found.conflict:
			return self.refuse(
				"MAPPING",
				start,
				_("Rules {0} send {1} ({2}) to different places and none is closer").format(
					", ".join(found.conflict), label, what
				),
			)
		if given and (why := self.account_in_doubt(row, given, found, what, start)):
			return self.refuse("ACCOUNT_CONFLICT", start, why)
		if not rule and not given:
			return self.refuse("MAPPING", start, _("No rule says where {0} goes ({1})").format(label, what))
		self.check_currency(row, rule, rule.account if rule else given, start, what)
		fixed = rule and rule.center_source == "This Rule"
		return frappe._dict(
			account=rule.account if rule else given,
			center=rule.cost_center if fixed else row.get("original_cost_center"),
			rule=rule,
		)

	def refuse(self, code, start, message):
		self.issue(ERROR, message, code, start)

	def check_currency(self, row, rule, account, start, what):
		"""The amount is in the money of the company already and is not converted again. What can be missing is the rate it
		was made with, and a rule that says that the account is for sales in this currency."""
		currency = row.get("source_currency")
		if row["event"] not in PRICED or not currency or currency == self.envelope.currency:
			return
		if flt(row.get("exchange_rate")) <= 0:
			self.issue(
				ERROR,
				_("{0} is planned in {1} without an exchange rate").format(what, currency),
				"EXCHANGE_RATE",
				start,
			)
		if not (rule and rule.source_currency):
			self.issue(
				WARNING,
				_(
					"Sales in {0} go to {1}, and no rule says that this account is for {0}. Name the currency in the rule to have it checked"
				).format(currency, account),
				"CURRENCY_UNPROVEN",
				start,
			)

	def account_in_doubt(self, row, given, found, what, start):
		"""Why the account that came with a sale may not be used as it is. A rule for its channel settles it."""
		rule = found.rule
		if rule and found.unsure and rule.account != given:
			return _(
				"The account {0} came with {1}. Of the equal rules that send it to {2}, some replace the account and some do not. Keep one of them"
			).format(given, what, rule.account)
		if rule and rule.replaces_item_account:
			return None
		if rule and rule.account != given:
			return _(
				"The account {0} came with {1}, and rule {2} says {3}. Correct the item's account, or let the rule replace it"
			).format(given, what, rule.name, rule.account)
		if rule and rule.sales_channel:
			return None
		if row.get("sales_row_id") in self.doubts:
			return self.doubts[row["sales_row_id"]]
		if given in self.shared:
			return _(
				"The account {0} came with the sales of more than one channel. Make a rule of Gross Sales for each channel"
			).format(given)
		others = {
			r.sales_channel
			for r in self.router.rules
			if r.event == EVENTS["SALES_GROSS"] and r.account == given and r.sales_channel
		}
		if not rule and others and row["sales_channel"] not in others:
			return _("The account {0} came with {1}, and the rules keep it for {2}").format(
				given, what, ", ".join(sorted(others))
			)
		if row["sales_channel"] not in (None, HOME) and not self.router.proves(
			row, given, start, self.ends.get(start, start)
		):
			return _(
				"The account {0} came with {1} from the item, whose account is for local sales. Make a rule of Gross Sales for {2}. It may name the same account"
			).format(given, what, row["sales_channel"])

	def check_place(self, row):
		"""The destination must be an open account and cost center of this company that can take entries."""
		if not row.get("account"):
			if row["event"] not in EVENTS:
				self.issue(ERROR, _("{0} came without an account").format(row["source_key"]), "DESTINATION")
			return  # the others were refused for want of a rule
		for doctype, name in (("Account", row["account"]), ("Cost Center", row.get("original_cost_center"))):
			if (doctype, name) not in self.places:
				self.places[(doctype, name)] = self.why_not(doctype, name)
			if why := self.places[(doctype, name)]:
				self.issue(ERROR, why, "DESTINATION", row["period_start"])

	def why_not(self, doctype, name):
		if not name:
			return _(
				"An amount has no cost center. Set the selling cost center of the item, or name one in the rule"
			)
		fields = ["company", "is_group", "disabled", *(["root_type"] if doctype == "Account" else [])]
		found = frappe.db.get_value(doctype, name, fields, as_dict=True)
		if not found:
			return _("{0} {1} does not exist").format(_(doctype), name)
		if found.company != self.company:
			return _("{0} does not belong to {1}").format(name, self.company)
		if found.is_group or found.disabled:
			return _("{0} is a group or is disabled").format(name)
		if doctype == "Account" and found.root_type not in planning.ROOTS:
			return _("{0} is not an income or expense account").format(name)

	def statement_line(self, row):
		if not row.get("account"):
			return {}
		found = self.mapping.resolve(row["account"], row.get("original_cost_center"))
		rule = self.mapping.describe(found)["mapping_rule"]
		if found.status != "Mapped" and self.mapping.doc:
			self.issue(
				ERROR,
				_("The financial statement has no single line for {0}, {1}: {2}").format(
					row["account"], row.get("original_cost_center"), rule
				),
				"STATEMENT_LINE",
			)
		return {"statement_line": found.code, "statement_rule": rule}

	def check_layers(self):
		"""Shares of a posting never pass it, and the components of a posting are the posting."""
		totals = {}
		for row in self.rows:
			if row["signed_base_amount"] is not None and row["layer"] != POSTING:
				key = (row["root_key"], row["layer"])
				totals[key] = totals.get(key, 0.0) + row["signed_base_amount"]
		for row in self.rows:
			if row["layer"] != POSTING:
				continue
			whole = row["signed_base_amount"]
			parts, shares = (totals.get((row["source_key"], x)) for x in ("COMPONENT", "ATTRIBUTION"))
			left = flt(whole - (shares or 0.0), self.digits)
			if (parts is not None and flt(whole - parts, self.digits)) or left * whole < 0:
				self.issue(ERROR, _("The shares of {0} do not agree with it").format(row["source_key"]))
		from financial_budget.financial_budget import factory_shares  # it reads this module

		for cost in factory_shares.costs([frappe._dict(r) for r in self.rows], digits=self.digits):
			if cost.row and cost.error:
				self.issue(ERROR, cost.error, "FACTORY_LEFT", cost.month)

	def month_record(self, start, rows):
		"""What is kept about an applied month: its documents, the costing policy, and a fingerprint of its rows."""
		rows = [r for r in rows if cstr(r["period_start"]) == cstr(start)]
		entries = (self.envelope.manifest or {}).get("months") or []
		entry = next((m for m in entries if cstr(m["period_start"]) == cstr(start)), None)
		return {"manifest": entry, "policy": self.envelope.policy_id, "rows": rows_fingerprint(rows)}


def documents(record):
	"""[(document, revision)] behind an applied month."""
	entry = record.get("manifest") or {}
	found = [*(entry.get("sales") or []), *(entry.get("commercial") or []), entry.get("cost")]
	return [(e["name"], cstr(e["revision"])) for e in found if e]


# preview and apply


class Preview:
	"""What applying whole months would change in a draft. Reads only."""

	def __init__(self, doc, from_month=None, to_month=None):
		self.doc, self.digits = doc, precision()
		self.current = planning.Plan(doc).run()
		self.months = self.whole_months(from_month, to_month)
		self.source = Source(doc.company, self.months)
		self.issues, self.notes = list(self.source.issues), []
		self.numbers = {start: i for i, (start, _end) in enumerate(self.current.months)}
		self.owned = {
			k: v for k, v in owned_cells(doc).items() if k[2] in {start for start, _end in self.months}
		}
		self.rows = self.source.rows
		self.cells = self.add_up()
		self.keep_zeros()
		self.check_ownership()
		if (years := self.source.envelope.fiscal_year) != [doc.fiscal_year]:
			self.stop(
				_("Revenue Budget has these months in the fiscal year {0}, and this plan is for {1}").format(
					", ".join(years), doc.fiscal_year
				)
			)
		self.records = {cstr(s): self.source.month_record(s, self.rows) for s, _e in self.months}
		self.blocked = any(i["severity"] == ERROR for i in self.issues)
		self.fingerprint = planning.digest(
			[doc.name, self.records, self.current.fingerprint(), rows_fingerprint(self.rows)]
		)

	def stop(self, message, code=None):
		self.source.issue(ERROR, message, code)
		self.issues = list(self.source.issues)

	def whole_months(self, from_month, to_month):
		plan = self.current
		start = getdate(from_month or plan.months[plan.open[0]][0])
		end = getdate(to_month or plan.months[plan.open[-1]][1])
		months = [
			plan.months[i] for i in plan.open if start <= plan.months[i][0] and plan.months[i][1] <= end
		]
		if not months or months[0][0] != start or months[-1][1] != end:
			frappe.throw(
				_("Choose whole months of {0} after the last closed month, {1}").format(
					self.doc.fiscal_year, formatdate(self.doc.cutoff_date)
				)
			)
		return months

	def add_up(self):
		cells = {}
		for row in self.rows:
			if row["layer"] == POSTING and row.get("account"):
				key = (row["account"], row.get("original_cost_center"), getdate(row["period_start"]))
				cells.setdefault(key, []).append(row)
		return cells

	def keep_zeros(self):
		"""A cell planned at zero by the source must not go back to last year's amount.

		Revenue Budget holds all the sales of a month and their cost, so every other cost center of those
		accounts is zero in it. A cell this link wrote before and the source no longer has is zero too. For the other costs,
		last year's amounts on other cost centers stay and are listed."""
		sales = {
			r["account"]
			for r in self.rows
			if r["layer"] == POSTING and r["event"] in (*SALES, "COGS") and r.get("account")
		} | {r.account for r in self.source.router.rules if r.event != EVENTS["ABSORPTION"]}
		others = {account for account, _center, _start in self.cells} - sales
		wanted = {key for key in self.owned if key not in self.cells and self.baseline(key)}
		for account, center in self.current.baseline:
			for start, _end in self.months:
				key = (account, center, start)
				if key in self.cells or key in wanted or not self.baseline(key):
					continue
				if account in sales:
					wanted.add(key)
				elif account in others:
					self.notes.append(
						_(
							"{0}, {1}, {2}: last year's {3} stays in the plan beside the amounts of the source"
						).format(
							account,
							center or _("no cost center"),
							formatdate(start, "MMM YYYY"),
							self.money(self.baseline(key)),
						)
					)
		for account, center, start in sorted(wanted, key=lambda k: (k[0], k[1] or "", k[2])):
			if not center:
				self.stop(
					_(
						"Last year has {0} without a cost center on {1}. Leave it out of the baseline first"
					).format(self.money(self.baseline((account, center, start))), account)
				)
				continue
			key = "|".join(("FB", self.doc.company, ZERO, account, center, cstr(start)))
			row = dict.fromkeys(FIELDS)
			row.update(
				source_key=key,
				root_key=key,
				layer=POSTING,
				event=ZERO,
				period_start=cstr(start),
				account=account,
				original_cost_center=center,
				signed_base_amount=0.0,
				coverage=ZERO,
				reason=_("Not in the approved plan, which covers the whole month"),
				**self.source.statement_line({"account": account, "original_cost_center": center}),
			)
			self.rows.append(row)
			self.cells[(account, center, start)] = [row]

	def baseline(self, key):
		account, center, start = key
		return flt(
			sum(self.current.baseline.get((account, center), {}).get(self.numbers[start], ())), self.digits
		)

	def money(self, amount):
		return fmt_money(amount, self.digits, self.doc.currency)

	def check_ownership(self):
		"""One amount has one source: rows typed by hand or adjustments on the same cells stop the link."""
		plan = self.current
		for row in (*self.doc.rules, *self.doc.adjustments):
			if row.get("origin") == ORIGIN or row.get("adjustment_type") == "Lock":
				continue
			months = {plan.months[i][0] for i in plan.rows_months(row)}
			taken = sorted(
				{(a, c) for a, c, start in self.cells if start in months and plan.covers(row, a, c)}, key=str
			)
			if not taken:
				continue
			where = f"{_(row.doctype)} {row.idx}"
			example = ", ".join(cstr(x) for x in taken[0])
			if row.get("method") == "Growth" and not any(
				(row.account or None, row.cost_center or None) == cell for cell in taken
			):
				self.notes.append(
					_("{0} no longer changes {1} amounts that the source plans, such as {2}").format(
						where, len(taken), example
					)
				)
				continue
			self.stop(
				_("{0} plans the same amounts as the source: {1}. Remove it, or shorten its months").format(
					where, example
				),
				"OWNERSHIP",
			)

	def natural_total(self, key):
		account = self.current.accounts.get(key[0])
		total = flt(sum(flt(r["signed_base_amount"]) for r in self.cells[key]), self.digits)
		return to_natural(total, account) if account else total

	def table(self):
		"""One line for each account, cost center and month: what the plan has, what the source gives."""
		out = []
		for key in sorted(self.cells.keys() | self.owned.keys(), key=lambda k: (k[2], k[0], k[1] or "")):
			account, center, start = key
			cell = self.current.cells.get((account, center, self.numbers[start])) or {}
			rows = self.cells.get(key, [])
			source = self.natural_total(key) if rows else 0.0
			out.append(
				{
					"month": cstr(start),
					"account": account,
					"cost_center": center,
					"statement_line": rows[0].get("statement_line") if rows else None,
					"baseline": self.baseline(key),
					"adjustment": flt(cell.get("adjustment")),
					"current": flt(cell.get("amount")),
					"applied_before": self.owned.get(key),
					"source": source,
					"change": flt(source - flt(cell.get("amount")), self.digits),
					"sources": len([r for r in rows if r["event"] != ZERO]),
					"state": _("Confirmed zero")
					if rows and rows[0]["event"] == ZERO
					else ""
					if rows
					else _("Removed"),
					"rows": [
						{
							f: r.get(f)
							for f in (
								"event",
								"source_doctype",
								"source_name",
								"revision",
								"item_code",
								"customer",
								"sales_channel",
								"qty",
								"signed_base_amount",
								"mapping_rule",
								"coverage",
								"reason",
							)
						}
						for r in rows
					],
				}
			)
		return out

	def result(self):
		envelope = self.source.envelope
		return {
			"plan_version": self.doc.name,
			"from_month": cstr(self.months[0][0]),
			"to_month": cstr(self.months[-1][1]),
			"currency": self.doc.currency,
			"status": envelope.status,
			"summary": self.source.summary(),
			"pending": self.source.pending_amounts(),
			"holds": self.source.holds,
			"blocked": self.blocked,
			"fingerprint": self.fingerprint,
			"issues": self.issues,
			"notes": self.notes,
			"months": [
				{"month": month, "sources": documents(record)} for month, record in self.records.items()
			],
			"cells": self.table(),
			"rows": len(self.rows),
			"income": self.total("Income"),
			"expense": self.total("Expense"),
		}

	def total(self, root):
		accounts = self.current.accounts
		return flt(
			sum(
				self.natural_total(k)
				for k in self.cells
				if k[0] in accounts and accounts[k[0]].root_type == root
			),
			self.digits,
		)


def check_whole_access():
	"""A plan has every item, customer and cost center of the company. A user limited to some of them gets
	nothing here: a smaller plan would look complete."""
	frappe.has_permission(DETAIL, "read", throw=True)
	access.refuse(
		restricted_scope(doctypes=(DETAIL, "GL Entry")),
		_("The plan covers the whole company, and your access is limited by {0}"),
	)


def draft(plan_version, lock=False):
	check_whole_access()
	if lock:  # one change of a plan at a time; the later one then reads what the earlier one wrote
		frappe.db.get_value("Plan Version", plan_version, "name", for_update=True)
		frappe.flags.setdefault("locked_plans", set()).add(plan_version)
	doc = frappe.get_doc("Plan Version", plan_version, for_update=lock)
	doc.check_permission("write")
	return doc


def check_draft(doc):
	if doc.docstatus != 0:
		frappe.throw(_("{0} is approved. Make a new version to change it.").format(doc.name))
	if doc.plan_type != "Budget":
		frappe.throw(_("Only a plan of the type Budget takes the approved revenue plan"))


@frappe.whitelist()
def preview(plan_version, from_month=None, to_month=None):
	doc = draft(plan_version)
	check_draft(doc)
	return Preview(doc, from_month, to_month).result()


@frappe.whitelist(methods=["POST"])
def apply_approved_plan(plan_version, from_month, to_month, fingerprint, request_id=None):
	"""Write the previewed months in the draft. Everything is read again under a lock, and must still be what
	the user saw. The same request twice gives the first answer and writes nothing."""
	doc = draft(plan_version, lock=True)
	content = planning.digest([plan_version, cstr(getdate(from_month)), cstr(getdate(to_month)), fingerprint])
	key = request_key(request_id, content)
	if done := answered(key, content):
		return done
	check_draft(doc)
	found = Preview(doc, from_month, to_month)
	if found.fingerprint != fingerprint:
		frappe.throw(
			_("The source, its mapping or this plan changed after the preview. Preview it again."),
			title=_("The preview is out of date"),
		)
	if found.blocked:
		frappe.throw(
			"<br>".join(i["message"] for i in found.issues if i["severity"] == ERROR),
			title=_("The revenue plan cannot be applied"),
		)
	months = {start for start, _end in found.months}
	frappe.db.delete(
		DETAIL,
		{
			"plan_version": doc.name,
			"period_start": ("in", list(months)),
			"layer": ("not in", [ADMIN, FACTORY]),
		},
	)
	write_details(doc, found.rows)
	records = {**applied(doc), **found.records}
	set_rules(doc, found, months)
	doc.update(
		{
			"revenue_months": json.dumps(records, sort_keys=True),
			"revenue_from": min(records),
			"revenue_to": max(months_ends(doc)[getdate(m)] for m in records),
			"revenue_applied_by": frappe.session.user,
			"revenue_applied_on": now_datetime(),
		}
	)
	save(doc)
	return answer(
		key,
		content,
		doc,
		"Apply",
		found.months[0][0],
		found.months[-1][1],
		{
			"cells": len(found.cells),
			"rows": len(found.rows),
			"income": found.total("Income"),
			"expense": found.total("Expense"),
		},
	)


def months_ends(doc):
	return dict(planning.months_of(frappe.get_cached_doc("Fiscal Year", doc.fiscal_year)))


def set_rules(doc, found, months):
	kept = [r for r in doc.rules if r.origin != ORIGIN or getdate(r.from_date) not in months]
	ends = dict(found.months)
	doc.set("rules", kept)
	for key in sorted(found.cells, key=lambda k: (k[2], k[0], k[1])):
		account, center, start = key
		doc.append(
			"rules",
			{
				"account": account,
				"cost_center": center,
				"method": "Monthly Amount",
				"source": ORIGIN,
				"origin": ORIGIN,
				"from_date": start,
				"to_date": ends[start],
				"amount": found.natural_total(key),
			},
		)
	for i, row in enumerate(doc.rules, 1):
		row.idx = i


def save(doc):
	"""Save through the plan's own checks, which refuse these fields and rows from anyone else."""
	doc.detail_fingerprint = stored_fingerprint(doc)
	doc.factory_fingerprint = shares_fingerprint(factory_details(doc.name))
	doc.revenue_rows = frappe.db.count(DETAIL, {"plan_version": doc.name})
	doc.flags.revenue_plan = True
	doc.save()
	doc.flags.revenue_plan = False


@frappe.whitelist(methods=["POST"])
def remove(plan_version):
	"""Take the source's amounts and details out of a draft. The rest of the plan stays."""
	doc = draft(plan_version, lock=True)
	check_draft(doc)
	frappe.db.delete(DETAIL, {"plan_version": doc.name})
	strip(doc)
	for i, row in enumerate(doc.rules, 1):
		row.idx = i
	doc.flags.revenue_plan = True
	doc.save()


def strip(doc):
	doc.set("rules", [r for r in doc.rules if r.origin != ORIGIN])
	doc.update(dict.fromkeys(OWNED))


# one request, one answer


def request_key(request_id, content):
	return cstr(request_id)[:100] or content


def answered(key, content):
	"""The answer given before to this request. Read with a lock, so it sees what another session just wrote."""
	before = frappe.db.get_value(REQUEST, key, ["content", "result"], as_dict=True, for_update=True)
	if not before:
		return None
	if before.content != content:
		frappe.throw(_("This request was already used for something else. Preview again."))
	return dict(json.loads(before.result), repeated=True)


def answer(key, content, doc, action, start, end, result):
	frappe.get_doc(
		doctype=REQUEST,
		name=key,
		plan_version=doc.name,
		action=action,
		from_month=start,
		to_month=end,
		content=content,
		result=json.dumps(result),
	).db_insert()
	return result


# details


def applied(doc):
	return json.loads(doc.get("revenue_months") or "{}")


def write_details(doc, rows, fields=FIELDS):
	"""Written in bulk: no person or import tool may write these rows, and the name keeps a source key single."""
	if not rows:
		return
	user, time = frappe.session.user, now()
	columns = ["name", "owner", "creation", "modified", "modified_by", "plan_version", "company", *fields]
	one = f"({', '.join(['%s'] * len(columns))})"
	numbers = {*NUMBERS, "share_percent"}
	for start in range(0, len(rows), BATCH):
		part = rows[start : start + BATCH]
		values = [
			value
			for r in part
			for value in (
				detail_name(doc.name, r["source_key"]),
				user,
				time,
				time,
				user,
				doc.name,
				doc.company,
				*(flt(r.get(f)) if f in numbers else r.get(f) or None for f in fields),
			)
		]
		frappe.db.sql(
			f"insert into `tab{DETAIL}` (`{'`, `'.join(columns)}`) values {', '.join([one] * len(part))}",
			values,
		)


def detail_name(plan, source_key):
	return f"{plan}-{planning.digest(source_key)[:24]}"


def details(plan_version, **filters):
	"""The rows of the source, and the shares of administration. Those of a factory cost are read by themselves."""
	filters.setdefault("layer", ("!=", FACTORY))
	return stored_rows(plan_version, FIELDS, "name asc", **filters)


def factory_details(plan_version):
	return stored_rows(plan_version, SHARE_FIELDS, "period_start asc, name asc", layer=FACTORY)


def stored_rows(plan_version, fields, order_by, **filters):
	return list(
		frappe.db.get_values(
			DETAIL,
			{"plan_version": plan_version, **filters},
			list(fields),
			as_dict=True,
			order_by=order_by,
			for_update=is_locked(plan_version),
		)
	)


def is_locked(plan_version):
	"""Whether this request holds the plan. It may have waited for another one, and an ordinary read would still show it
	the rows from before that one wrote."""
	return plan_version in (frappe.flags.locked_plans or ())


def shares_fingerprint(rows):
	"""What was decided here about the factory's costs, apart from what the source said. None when nothing was."""
	if not rows:
		return None
	notes = sorted(
		[r.source_key, cstr(r.reason), cstr(r.share_basis), f"{flt(r.share_percent, 6):.6f}"] for r in rows
	)
	return planning.digest([rows_fingerprint(rows), notes])


def stored_fingerprint(doc):
	"""Of the source. The shares of a factory cost have their own, so one can change without the other."""
	return planning.digest([applied(doc), rows_fingerprint(details(doc.name))])


def copy_details(source, doc):
	"""The details of a version made from another one, under their own names. What was decided about the factory's costs
	was decided for that version, and is not taken along."""
	write_details(doc, details(source))
	doc.factory_fingerprint = None


def posted(plan_version):
	"""{(account, cost center, month): effect on profit} of the postings."""
	return {
		(r.account, r.original_cost_center, getdate(r.period_start)): flt(r.amount)
		for r in frappe.db.sql(
			f"""select account, original_cost_center, period_start, sum(signed_base_amount) amount
			from `tab{DETAIL}` where plan_version = %s and layer = %s
			group by account, original_cost_center, period_start
			{"lock in share mode" if is_locked(plan_version) else ""}""",
			(plan_version, POSTING),
			as_dict=True,
		)
	}


def posted_cells(plan_version):
	return {(account, center) for account, center, _start in posted(plan_version)}


def owned_cells(doc):
	return {
		(r.account, r.cost_center, getdate(r.from_date)): flt(r.amount)
		for r in doc.rules
		if r.origin == ORIGIN
	}


# checks of the Plan Version


def protect(doc, before):
	"""Refuse a change of what this module owns, whoever sends it."""
	if doc.flags.revenue_plan:
		return
	for field in OWNED:
		doc.set(field, before.get(field) if before else None)
	if owned_cells(doc) != (owned_cells(before) if before else {}) or any(
		r.origin == ORIGIN and (r.method != "Monthly Amount" or not r.to_date) for r in doc.rules
	):
		frappe.throw(
			_(
				"Assumptions applied from the Revenue Budget are changed only by applying it again, or by removing it."
			),
			title=_("These amounts have another source"),
		)


def check(plan):
	"""Add to a calculated plan what is wrong with the amounts of the source, and what someone must confirm."""
	doc = plan.doc
	months, cells = applied(doc), posted(doc.name)
	starts = {start: i for i, (start, _end) in enumerate(plan.months)}
	owned = owned_cells(doc)
	wrong = []
	for key in sorted(cells.keys() | owned.keys(), key=str):
		account, center, start = key
		cell = plan.cells.get((account, center, starts.get(start)))
		expected = flt(to_natural(cells.get(key, 0.0), plan.accounts[account]), plan.digits)
		if (
			key not in cells
			or key not in owned
			or flt(owned[key] - expected, plan.digits)
			or flt((cell["amount"] if cell else 0.0) - expected, plan.digits)
		):
			wrong.append(f"{account}, {center}, {formatdate(start, 'MMM YYYY')}")
	if wrong:
		plan.add_problem(
			_(
				"The plan differs from the approved Revenue Budget it was given. Look for an adjustment on: {0}"
			).format("; ".join(wrong[:10]))
		)
	missing = [i for i in plan.open if cstr(plan.months[i][0]) not in months]
	sold = {(a, c) for a, c, _start in cells if plan.accounts[a].root_type == "Income"}
	empty = [i for i in missing if not any(planned(plan, account, center, i) for account, center in sold)]
	if sold and empty:
		plan.add_problem(
			_(
				"These months have no sales in the plan: {0}. Apply the Revenue Budget for them, or enter their sales as assumptions, zero included"
			).format(", ".join(formatdate(plan.months[i][0], "MMM YYYY") for i in empty))
		)
	if missing:
		starts_missing = [plan.months[i][0] for i in missing]
		plan.gap(
			["revenue months", *map(str, starts_missing)],
			_(
				"These months are not from the Revenue Budget; they keep the baseline and the other assumptions: {0}"
			).format(", ".join(formatdate(m, "MMM YYYY") for m in starts_missing)),
		)
	accounts = {account for account, _center, _start in cells}
	beside = sorted(
		{
			(account, cstr(center))
			for (account, center, i), cell in plan.cells.items()
			if account in accounts
			and cstr(plan.months[i][0]) in months
			and (account, center, plan.months[i][0]) not in cells
			and cell["kind"] == "Plan"
			and cell["baseline"]
			and cell["amount"]
		}
	)
	if beside:
		plan.gap(
			["revenue beside", *map(list, beside)],
			_(
				"Last year's amounts stay in the plan beside those of the Revenue Budget, on the same accounts: {0}"
			).format("; ".join(f"{a}, {c or _('no cost center')}" for a, c in beside[:10])),
		)


def planned(plan, account, center, i):
	"""Whether the month has an amount in this cell, or an assumption that says what it is. A zero nobody wrote
	is a month that was forgotten."""
	cell = plan.cells.get((account, center, i))
	return bool(cell and cell["amount"]) or any(
		r.origin != ORIGIN
		and r.method != "Growth"
		and i in plan.rows_months(r)
		and plan.covers(r, account, center)
		for r in plan.doc.rules
	)


def routing_rules(plan_version):
	"""[rule and its version, event, account, cost center] of the postings that a Revenue Budget Mapping placed."""
	return sorted(
		{
			(r.mapping_rule, r.event, cstr(r.account), cstr(r.original_cost_center))
			for r in details(plan_version, layer=POSTING)
			if r.mapping_rule
		}
	)


def group_renamed(doc, method, old, new, merge=False):
	"""The group of a customer is kept as text (access.KEPT_AS_TEXT). It follows a new name, as the links beside it do."""
	frappe.db.set_value(DETAIL, {"customer_group": old}, "customer_group", new, update_modified=False)


def check_source(doc):
	"""What changed in the source, its mapping or the stored details since they were applied. A list of texts;
	reading fails here as it does in a preview, so a plan whose source cannot be read is not approved."""
	months = applied(doc)
	if not months:
		return []
	if shares_fingerprint(factory_details(doc.name)) != (doc.factory_fingerprint or None):
		return [_("The shares of the factory's costs changed after they were written")]
	if stored_fingerprint(doc) != doc.detail_fingerprint:
		return [_("The details of the revenue plan changed after they were applied")]
	ends, changed, reasons, runs = months_ends(doc), [], [], []
	for start in sorted(map(getdate, months)):
		if runs and frappe.utils.add_days(runs[-1][-1][1], 1) == start:
			runs[-1].append((start, ends[start]))
		else:
			runs.append([(start, ends[start])])
	try:
		for run in runs:
			entries = [months[cstr(start)]["manifest"] for start, _end in run]
			source = Source(doc.company, run, {"schema_version": SCHEMA, "months": entries})
			errors = [i["message"] for i in source.errors()]
			reasons += [i["message"] for i in source.holds]
			kept = [r for r in details(doc.name, event=ZERO) if getdate(r.period_start) in dict(run)]
			for start, _end in run:
				if errors or source.month_record(start, [*source.rows, *kept]) != months[cstr(start)]:
					changed.append(formatdate(start, "MMM YYYY"))
			reasons += errors[:3]
	except frappe.PermissionError:
		frappe.clear_messages()
		return [_("You may not read the whole revenue plan of this company, so you cannot confirm this one")]
	except frappe.ValidationError as error:
		frappe.clear_messages()
		return [cstr(error)]
	if changed:
		reasons.insert(
			0,
			_(
				"The Revenue Budget or its mapping changed after it was applied: {0}. Preview and apply it again."
			).format(", ".join(changed)),
		)
	return reasons
