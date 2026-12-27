"""Release of an approved plan to ERPNext's Budget, the only place where its limits are enforced.

A Budget holds a yearly amount and the share of each month. Accounts of one cost center with the same shares go
in one Budget. What a Budget cannot hold (no cost center, months that cancel out, a negative expense limit) is
listed, never changed to fit. Everything is written in one database transaction: the old limits and the new
ones are never in force together, and a failure leaves the old ones as they were.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, fmt_money, formatdate, getdate

from financial_budget.financial_budget import planning, revenue_plan
from financial_budget.financial_budget.advanced_statements.scope import CostCenterTree
from financial_budget.financial_budget.advanced_statements.sign_policy import LEGACY, Resolver
from financial_budget.financial_budget.budget_periods import budget_segments
from financial_budget.financial_budget.budget_reader import COUNTED, get_account_tree, get_budget_rows
from financial_budget.financial_budget.budget_variance import precision

TOLERANCE = 0.0101  # one hundredth of the currency in a month, when two accounts share one distribution
SHOWN = 10  # names listed in a message
# what sales and production post by themselves: a limit here would refuse a delivery, not a purchase
FOLLOWING = ("Cost of Goods Sold", "Expenses Included In Valuation", "Stock Adjustment", "Round Off")


def cents(held, planned, digits):
	"""The difference after each amount is rounded to the currency, as the two are printed."""
	return flt(flt(held, digits) - flt(planned, digits), digits)


def listed(names):
	names = sorted(set(names))
	more = _(" and {0} more").format(len(names) - SHOWN) if len(names) > SHOWN else ""
	return ", ".join(names[:SHOWN]) + more


class Limits:
	"""The Budgets a plan becomes: `groups` of accounts, `left_out` amounts, `problems` and points to confirm.

	exact: a plan with amounts from the Revenue Budget. Its Budgets must hold every account, cost center and
	month to the cent, and an amount of that source that a Budget cannot hold stops the release."""

	def __init__(self, plan, monthly=True):
		self.plan, self.monthly, self.digits = plan, monthly, precision()
		self.exact = bool(plan.get("revenue_months"))
		self.sourced = revenue_plan.posted_cells(plan.name) if self.exact else set()
		self.accounts = get_account_tree(plan.company, planning.ROOTS)
		self.year = frappe.get_cached_doc("Fiscal Year", plan.fiscal_year)
		self.months = planning.months_of(self.year)
		self.names = [start.strftime("%B") for start, _end in self.months]
		self.resolver = Resolver(plan.company)
		self.groups, self.shapes, self.left_out, self.limits = {}, {}, [], {}
		self.contras = {}
		self.problems, self.gaps, self.gap_keys = [], [], []
		self.build()

	def build(self):
		cells, position = {}, {start: i for i, (start, _end) in enumerate(self.months)}
		for line in frappe.get_all(
			"Plan Line Item",
			filters={"plan_version": self.plan.name},
			fields=["account", "cost_center", "from_date", "amount"],
			limit=0,
		):
			months = cells.setdefault((line.account, line.cost_center), [0.0] * len(self.months))
			months[position[getdate(line.from_date)]] += flt(line.amount)
		unsure, zero, uneven, reasons = [], [], [], {}
		for (account, center), months in sorted(cells.items(), key=lambda x: (x[0][1] or "", x[0][0])):
			total, node = flt(sum(months), self.digits), self.accounts[account]
			contra = self.resolver.contra(node, total)
			if total <= -1 and self.resolver.mode == LEGACY and not node.balance_must_be:
				unsure.append(
					account
				)  # ERPNext limits are positive; the report decides the sign by the actual
			self.contras[(account, center)] = contra
			amount = -total if contra else total
			reason = self.why_not(node, center, amount, months)
			if reason:
				self.left_out.append((account, center, months))
				reasons.setdefault(reason, []).append(account)
				continue
			shape = self.shape(months, total) if total else None
			if not total:
				zero.append(account)
			elif not self.monthly and not self.fits(None, total, months):
				uneven.append(account)
			elif self.monthly and not self.fits(shape, total, months):
				self.left_out.append((account, center, months))
				reasons.setdefault(_("a Budget cannot hold these months"), []).append(account)
				continue
			self.limits[(account, center)] = (amount, shape, months)
			follows = node.account_type in FOLLOWING
			group = self.groups.setdefault(
				(center, shape, follows),
				frappe._dict(
					cost_center=center, shape=shape, follows=follows, accounts=[], income=0.0, expense=0.0
				),
			)
			group.accounts.append({"account": account, "budget_amount": amount})
			field = "income" if node.root_type == "Income" else "expense"
			group[field] = flt(group[field] + total, self.digits)
		if self.exact:
			lost = [a for a, c, _months in self.left_out if (a, c) in self.sourced]
			if lost:
				self.problems.append(
					_("A Budget cannot hold these amounts of the Revenue Budget as they are: {0}").format(
						listed(lost)
					)
				)
			if not self.monthly:
				self.problems.append(_("A plan with the Revenue Budget needs limits for every month"))
		for reason, names in reasons.items():
			self.gap(["left out", sorted(names)], _("Not released, {0}: {1}").format(reason, listed(names)))
		if zero:
			self.gap(
				["zero", sorted(zero)],
				_("Planned at zero, and ERPNext does not check a limit of zero: {0}").format(listed(zero)),
			)
		if unsure:
			self.gap(
				["sign", sorted(unsure)],
				_(
					"Deductions that the reports will add to the expenses or income instead of taking off, until the ledger has a figure for them. Set Balance Must Be on the account: {0}"
				).format(listed(unsure)),
			)
		if uneven:
			self.gap(
				["uneven", len(uneven)],
				_(
					"{0} limits differ between months. ERPNext will hold their total for the year and spread it evenly"
				).format(len(uneven)),
			)
		if not self.groups:
			self.problems.append(_("The plan has no amount to release"))

	def contra(self, account, center):
		"""Whether the limit of this account was written with the opposite sign."""
		return self.contras.get((account.name, center), False)

	def why_not(self, node, center, amount, months):
		if not center:
			return _("no cost center")
		if not flt(amount, self.digits) and any(flt(m, self.digits) for m in months):
			return _("the months cancel out")
		if amount < 0 and node.root_type == "Expense":
			return _("a negative limit would stop every expense")

	def shape(self, months, total):
		"""The months' shares as percentages, the same object for accounts whose months agree to a hundredth.
		None: equal months, which ERPNext gives a Budget without a distribution."""
		if not self.monthly or self.fits(None, total, months):
			return None
		shares = [0.0] * 12
		for (start, _end), amount in zip(self.months, months, strict=True):
			shares[start.month - 1] += amount / total * 100
		shares = tuple(flt(s, 9) for s in shares)
		alike = self.shapes.setdefault(tuple(flt(s, 2) for s in shares), [])
		for known in alike:
			if self.fits(known, total, months):
				return known
		alike.append(shares)
		return shares

	def fits(self, shape, total, months):
		return self.agree(self.held(shape, total), months)

	def agree(self, held, months):
		if self.exact:
			return not any(cents(a, b, self.digits) for a, b in zip(held, months, strict=True))
		return all(abs(a - b) <= TOLERANCE for a, b in zip(held, months, strict=True))

	def held(self, shape, total):
		"""The months of a limit as the reports and ERPNext read it."""
		shares = shape and {name: shape[m - 1] for m, name in self.month_names()}
		return [
			amount
			for _s, _e, amount in budget_segments(
				total, self.year.year_start_date, self.year.year_end_date, shares
			)
		]

	@staticmethod
	def month_names():
		return [(m, getdate(f"2000-{m:02d}-01").strftime("%B")) for m in range(1, 13)]

	def gap(self, key, text):
		self.gap_keys.append(key)
		self.gaps.append(text)

	def check_other_budgets(self, own):
		"""Limits someone entered by hand. The same one twice is refused by ERPNext; one above or below adds up."""
		rows = frappe.db.sql(
			"""select b.name, b.cost_center, ba.account from `tabBudget` b
			join `tabBudget Account` ba on ba.parent = b.name
			where b.company = %s and b.fiscal_year = %s and b.docstatus < 2 and b.budget_against = 'Cost Center'""",
			(self.plan.company, self.plan.fiscal_year),
			as_dict=True,
		)
		rows = [r for r in rows if r.name not in own]
		same = [r.name for r in rows if (r.account, r.cost_center) in self.limits]
		if same:
			self.problems.append(
				_(
					"These Budgets already limit the same accounts and cost centers. Cancel or delete them first: {0}"
				).format(listed(same))
			)
		nodes, centers = CostCenterTree(self.plan.company).nodes, {}
		for account, center in self.limits:
			centers.setdefault(account, []).append(nodes[center])
		near, above = [], []
		for row in rows:
			me = nodes.get(row.cost_center)
			for other in centers.get(row.account, []) if me else []:
				if other.name != me.name and (
					(me.lft <= other.lft and other.rgt <= me.rgt)
					or (other.lft <= me.lft and me.rgt <= other.rgt)
				):
					covers = me.lft <= other.lft and other.rgt <= me.rgt
					(above if self.exact and covers else near).append(row.name)
					break
		if above:  # the reports count only the upper one, so the released limit would disappear from them
			self.problems.append(
				_(
					"These Budgets on a cost center above limit the same accounts. Cancel them first: {0}"
				).format(listed(above))
			)
		if near:
			self.gap(
				["near", sorted(set(near))],
				_(
					"Budgets on a cost center above or below these, for the same accounts, stay in force: {0}"
				).format(listed(near)),
			)


class Reviewed(Document):
	"""A document that replaces what is in force: its problems stop it, and its points need a reason."""

	def review(self, result):
		self.problems, self.gaps = "\n".join(result.problems), "\n".join(result.gaps)
		before, key = self.get_doc_before_save(), planning.digest(result.gap_keys)
		if not self.gaps or not before or before.gaps_key != key:
			self.gaps_accepted = 0  # only points already seen can be accepted
		self.gaps_key = key
		self.status = "Blocked" if self.problems else "Ready"
		if self._action == "submit":
			self.check_ready()
			self.status = "Active"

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

	def check_plan(self, plan, result):
		if plan.docstatus != 1:
			result.problems.append(_("{0} is not approved").format(plan.name))
		identity = {f: plan.get(f) for f in ("company", "fiscal_year", "plan_type", "scenario")}
		newer = frappe.db.get_value(
			"Plan Version", {**identity, "docstatus": 1, "revision": (">", plan.revision)}
		)
		if newer:
			result.problems.append(_("{0} is newer than this plan and approved").format(newer))
		if plan.docstatus == 1 and planning.Plan(plan).run().fingerprint() != plan.fingerprint:
			result.problems.append(
				_("The closed months changed after the plan was approved. Make a new version and review it")
			)

	def noting_failure(self, action, failed):
		# before the rows of the document itself, so that two of them wait and do not block each other
		frappe.db.get_value("Company", self.company, "name", for_update=True)
		try:
			return getattr(self, f"_{action}")()
		except Exception as error:
			self.note_failure(f"{failed}: {error}")
			raise

	def note_failure(self, text):
		"""Kept after the request takes everything else back."""
		doctype, name = self.doctype, self.name

		def note():
			if frappe.db.exists(doctype, name):
				frappe.get_doc(doctype, name).add_comment("Comment", text)
				frappe.db.commit()

		frappe.db.after_rollback.add(note)


def active_release(company, fiscal_year):
	return frappe.db.get_value(
		"Plan Release", {"company": company, "fiscal_year": fiscal_year, "status": "Active", "docstatus": 1}
	)


def own_budgets(release):
	return set(frappe.get_all("Plan Release Target", filters={"parent": release}, pluck="budget")) - {None}


def withdraw(release):
	"""Cancel the Budgets of a release. They stay on record as cancelled documents."""
	for name in sorted(own_budgets(release)):
		budget = frappe.get_doc("Budget", name)
		if budget.docstatus == 1:
			budget.flags.ignore_links = True  # only the release itself points to it
			budget.cancel()


def publish(release, limits):
	"""Create and submit the Budgets of `release`, then read them back and compare every month with the plan."""
	distributions, monthly = {}, release.monthly_limits == "Every Month"
	actions = {
		"action_if_annual_budget_exceeded": release.annual_action,
		"action_if_accumulated_monthly_budget_exceeded": release.monthly_action if monthly else "Ignore",
	}
	if release.orders:
		for suffix in ("on_mr", "on_po"):
			actions.update(
				{
					f"{field}_{suffix}": actions[field]
					for field in list(actions)
					if not field.endswith(("_mr", "_po"))
				}
			)
	orders = int(bool(release.orders))
	rows = []
	for group in limits.groups.values():
		if group.shape and group.shape not in distributions:
			distributions[group.shape] = new_distribution(release, limits, group.shape)
		budget = frappe.get_doc(
			doctype="Budget",
			budget_against="Cost Center",
			company=release.company,
			cost_center=group.cost_center,
			fiscal_year=release.fiscal_year,
			monthly_distribution=distributions.get(group.shape),
			applicable_on_booking_actual_expenses=1,
			applicable_on_material_request=orders,
			applicable_on_purchase_order=orders,
			accounts=group.accounts,
			**(dict.fromkeys(actions, "Ignore") if group.follows else actions),
		)
		budget.insert().submit()
		rows.append(
			dict(
				target(group),
				docstatus=1,
				budget=budget.name,
				monthly_distribution=budget.monthly_distribution,
			)
		)
	release.set("targets", rows)
	release.update_child_table("targets")
	verify(release, limits)
	held = read_back(release, limits)
	if limits.exact:
		verify_exactly(limits, held)
	release.db_set(
		{
			"limits_fingerprint": limits_fingerprint(held, limits.digits),
			"detail_fingerprint": limits.plan.get("detail_fingerprint"),
			"factory_fingerprint": limits.plan.get("factory_fingerprint"),
			"classification_digest": limits.plan.get("classification_digest"),
		},
		update_modified=False,
	)


def restore(release, limits):
	"""Put the Budgets of an earlier release back as they were written, and prove it by reading them.

	They are copied, not calculated: the template, the sign policy or the mapping may have changed since, and
	today's settings are not what was approved. When the copies do not read as the release did, nothing is
	changed and the later release stays in force."""
	rows = []
	for old in release.targets:
		budget = frappe.copy_doc(frappe.get_doc("Budget", old.budget))
		budget.update({"docstatus": 0, "amended_from": None})
		for line in budget.accounts:
			line.docstatus = 0
		budget.insert().submit()
		rows.append(dict(old.as_dict(), name=None, docstatus=1, budget=budget.name))
	kept = release.limits_fingerprint
	release.set("targets", rows)
	release.update_child_table("targets")
	held = read_back(release, limits)
	if kept and limits_fingerprint(held, limits.digits) == kept:
		return
	if not kept and not differences(limits, held):  # released before its limits were kept
		return
	frappe.throw(
		_(
			"The limits of {0} cannot be put back as they were: its Budgets, their monthly shares or the sign of their accounts changed since. Nothing was reversed. Release a new version of the plan instead"
		).format(release.name),
		title=_("The earlier limits do not match"),
	)


def target(group):
	return {
		"cost_center": group.cost_center,
		"accounts": len(group.accounts),
		"income": group.income,
		"expense": group.expense,
	}


def new_distribution(release, limits, shape):
	used = frappe.db.count("Monthly Distribution", {"distribution_id": ("like", f"{release.name}-%")})
	doc = frappe.get_doc(
		doctype="Monthly Distribution",
		distribution_id=f"{release.name}-{used + 1}",
		fiscal_year=release.fiscal_year,  # without it ERPNext reads every month as zero
		percentages=[
			{"month": name, "percentage_allocation": shape[m - 1]} for m, name in limits.month_names()
		],
	)
	return doc.insert().name


def verify(release, limits):
	rows = frappe.db.sql(
		"""select ba.account, b.cost_center, ba.budget_amount, b.monthly_distribution
		from `tabBudget` b join `tabBudget Account` ba on ba.parent = b.name
		where b.docstatus = 1 and b.name in %s""",
		(tuple(own_budgets(release.name)),),
		as_dict=True,
	)
	shares = {}
	for row in frappe.get_all(
		"Monthly Distribution Percentage",
		filters={"parent": ("in", list({r.monthly_distribution for r in rows} - {None}) or [""])},
		fields=["parent", "month", "percentage_allocation"],
		limit=0,
	):
		shares.setdefault(row.parent, {})[row.month] = row.percentage_allocation
	stored = {(r.account, r.cost_center): r for r in rows}
	wrong = [f"{a}, {c}" for a, c in limits.limits.keys() ^ stored.keys()]
	for key in limits.limits.keys() & stored.keys():
		amount, _shape, months = limits.limits[key]
		row, sign = stored[key], -1 if flt(amount) * sum(months) < 0 else 1
		held = [
			sign * v
			for _s, _e, v in budget_segments(
				flt(row.budget_amount),
				limits.year.year_start_date,
				limits.year.year_end_date,
				shares.get(row.monthly_distribution),
			)
		]
		if flt(row.budget_amount - amount, limits.digits) or (
			limits.monthly and not limits.agree(held, months)
		):
			wrong.append(f"{key[0]}, {key[1]}")
	if wrong or len(rows) != len(stored):
		frappe.throw(
			_("The saved Budgets do not match the plan, so nothing was released: {0}").format(listed(wrong))
		)


def read_back(release, limits):
	"""{(account, cost center): [amount of each month]} of the release's Budgets, as the reports read them now:
	by cost center, and only what they count. Two lines for one account and cost center, or a month written
	twice in a distribution, are refused before they can hide each other."""
	own, year = own_budgets(release.name), limits.year
	twice = frappe.db.sql(
		"""select ba.account from `tabBudget Account` ba join `tabBudget` b on b.name = ba.parent
		where b.name in %(own)s and b.docstatus = 1 group by ba.account, b.cost_center having count(*) > 1
		union select mdp.month from `tabMonthly Distribution Percentage` mdp
		join (select distinct monthly_distribution from `tabBudget` where name in %(own)s) used
			on used.monthly_distribution = mdp.parent
		group by mdp.parent, mdp.month having count(*) > 1""",
		{"own": tuple(own) or ("",)},
	)
	if twice:
		frappe.throw(_("Written twice in the saved Budgets: {0}").format(listed([str(r[0]) for r in twice])))
	rows, _notes = get_budget_rows(
		release.company, "Cost Center", year.year_start_date, year.year_end_date, overlap="Legacy"
	)
	held = {}
	for row in rows:
		if row.status != COUNTED or row.budget not in own or row.fiscal_year != release.fiscal_year:
			continue
		account = limits.accounts[row.account]
		sign = -1 if limits.contra(account, row.dimension) else 1
		held[(row.account, row.dimension)] = [sign * amount for _s, _e, amount in row.segments]
	return held


def differences(limits, held):
	"""Every account, cost center and month whose saved limit is not the plan: planned, saved, difference."""
	out = []
	planned = {key: months for key, (_amount, _shape, months) in limits.limits.items()}
	nothing = [0.0] * len(limits.months)
	for key in sorted(planned.keys() | held.keys()):
		pairs = zip(limits.months, planned.get(key, nothing), held.get(key, nothing), strict=True)
		found = [
			frappe._dict(
				account=key[0],
				cost_center=key[1],
				month=start,
				planned=a,
				saved=b,
				difference=cents(b, a, limits.digits),
			)
			for (start, _end), a, b in pairs
			if cents(b, a, limits.digits)
		]
		if not found and (key not in planned or key not in held):  # a line that is missing or not in the plan
			found = [
				frappe._dict(account=key[0], cost_center=key[1], month=None, planned=0, saved=0, difference=0)
			]
		out += found
	return out


def verify_exactly(limits, held):
	wrong = differences(limits, held)
	if not wrong:
		return
	lines = [
		_("{0}, {1}, {2}: planned {3}, saved {4}, difference {5}").format(
			d.account,
			d.cost_center,
			formatdate(d.month, "MMM YYYY") if d.month else _("the whole year"),
			*(fmt_money(v, limits.digits) for v in (d.planned, d.saved, d.difference)),
		)
		for d in wrong[:SHOWN]
	]
	if len(wrong) > SHOWN:
		lines.append(_("and {0} more").format(len(wrong) - SHOWN))
	frappe.throw(
		"<br>".join([_("The saved Budgets are not the plan to the cent, so nothing was released:"), *lines]),
		title=_("The limits do not match"),
	)


def limits_fingerprint(held, digits):
	return planning.digest(
		[
			[*key, *(f"{flt(v, digits) + 0.0:.{digits}f}" for v in months)]
			for key, months in sorted(held.items())
		]
	)
