"""Monthly profit and loss plan of a Plan Version: closed months from the ledger, later months from a
closed reference period, the assumptions, then management's adjustments. Reads only; writes nothing.

Amounts are in the natural sign of the account's section: income is credit less debit, expense is debit
less credit. A deduction inside its section (sales returns, a recovery) is therefore negative.
"""

import hashlib
import itertools
import json

import frappe
from frappe import _
from frappe.utils import add_days, add_months, flt, fmt_money, formatdate, getdate

from financial_budget.financial_budget.advanced_statements.readers import pl_actuals
from financial_budget.financial_budget.advanced_statements.scope import CostCenterTree
from financial_budget.financial_budget.budget_periods import fiscal_year_months
from financial_budget.financial_budget.budget_reader import get_account_tree, get_fiscal_years
from financial_budget.financial_budget.budget_variance import precision

ROOTS = ("Income", "Expense")
EFFECTS = ("baseline", "excluded", "quantity_effect", "price_effect", "rule_effect")
HOLDOUT = 3  # closed months the baselines are tested on


def spread(total, weights, digits):
	"""`total` divided by `weights`, in order, adding up exactly: running totals are rounded, not the parts."""
	whole, out, seen, given = sum(weights), [], 0.0, 0.0
	for weight in weights:
		seen += weight
		upto = flt(total * seen / whole, digits)
		out.append(flt(upto - given, digits))
		given = upto
	return out


def digest(value):
	return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def wait_for_turn(company, *doctypes):
	"""One approval at a time for each company. This request may have read the books before the one it waited for
	was finished, and the database keeps showing it that picture. Then it stops, and is started again. Rows locked
	by others are left out: they wait for this one."""
	frappe.db.get_value("Company", company, "name", for_update=True)
	for doctype in doctypes:
		seen, now = (
			set(
				frappe.db.get_values(
					doctype,
					{"company": company, "docstatus": (">", 0)},
					["name", "docstatus", "status"],
					**latest,
				)
			)
			for latest in ({}, {"for_update": True, "skip_locked": True})
		)
		if seen != now:
			frappe.throw(
				_("{0} changed while this was waiting: {1}. Reload and try again").format(
					_(doctype), ", ".join(sorted({row[0] for row in seen ^ now}))
				),
				title=_("Someone else finished first"),
			)


def fiscal_year_of(company, date):
	"""The company's own fiscal year of a date, before one that is open to every company."""
	years = get_fiscal_years(company, date, date)
	return next((y for y in years if y.company == company), years[-1] if years else None)


def months_of(year):
	return fiscal_year_months(year.year_start_date, year.year_end_date)


def natural(accounts, amounts):
	"""Profit contributions (credit less debit) to the natural sign of each account."""
	return {k: v if accounts[k[0]].root_type == "Income" else -v for k, v in amounts.items()}


def by_month(amounts, months):
	"""{(account, cost center, date): amount} to {(account, cost center): {month number: amount}}."""
	out = {}
	for (account, center, date), amount in amounts.items():
		i = next((i for i, (start, end) in enumerate(months) if start <= getdate(date) <= end), None)
		if i is not None:
			cells = out.setdefault((account, center), {})
			cells[i] = cells.get(i, 0.0) + amount
	return out


def books_closed(company, date):
	if (frozen := frappe.db.get_single_value("Accounts Settings", "acc_frozen_upto")) and getdate(
		frozen
	) >= date:
		return True
	return bool(
		frappe.db.exists(
			"Period Closing Voucher", {"company": company, "period_end_date": (">=", date), "docstatus": 1}
		)
		or frappe.db.exists(
			"Accounting Period", {"company": company, "start_date": ("<=", date), "end_date": (">=", date)}
		)
	)


class Plan:
	"""One calculation: `lines`, `problems` that block approval and `gaps` someone must confirm."""

	def __init__(self, doc):
		self.doc, self.company, self.digits = doc, doc.company, precision()
		self.accounts = get_account_tree(doc.company, ROOTS)
		self.centers = CostCenterTree(doc.company).nodes
		self.months = months_of(frappe.get_cached_doc("Fiscal Year", doc.fiscal_year))
		self.cutoff = getdate(doc.cutoff_date)
		self.open = [i for i, (_start, end) in enumerate(self.months) if end > self.cutoff]
		self.cells, self.problems, self.gaps, self.gap_keys = {}, [], [], []
		self.covering = {}  # (account, cost center): the assumptions that cover it
		self.disabled = set(
			frappe.get_all("Account", filters={"company": doc.company, "disabled": 1}, pluck="name")
		)

	def run(self):
		self.read_closed_months()
		self.read_baseline()
		self.apply_rules()
		for row in self.doc.adjustments:
			self.adjust(row)
		self.check_closing()
		self.check_parent()
		if self.doc.get("revenue_months"):
			from financial_budget.financial_budget import admin_shares, factory_shares, revenue_plan

			revenue_plan.check(self)
			admin_shares.check(self)
			factory_shares.check(self)
		self.lines = [
			cell for _key, cell in sorted(self.cells.items(), key=lambda x: (x[0][0], x[0][1] or "", x[0][2]))
		]
		return self

	# reading

	def actuals(self, months):
		rows = pl_actuals(self.company, months[0][0], months[-1][1], by_date=True)
		return by_month(natural(self.accounts, rows), months)

	def read_closed_months(self):
		closed = self.months[: len(self.months) - len(self.open)]
		self.actual = self.actuals(closed) if closed else {}
		for (account, center), amounts in self.actual.items():
			for i, amount in amounts.items():
				if flt(amount, self.digits):
					self.cell(
						account, center, i, kind="Actual", source=_("Ledger"), amount=flt(amount, self.digits)
					)

	def read_baseline(self):
		"""{(account, cost center): {month number of the plan: [amount, one-time part]}}"""
		start, end = getdate(self.doc.reference_from), getdate(self.doc.reference_to)
		months = [m for m in months_of(fiscal_year_of(self.company, start)) if start <= m[0] and m[1] <= end]
		self.reference, found, one_time = months, self.actuals(months), self.read_exclusions(months)
		with_entries = {i for amounts in found.values() for i in amounts}
		missing = [months[i] for i in range(len(months)) if i not in with_entries]
		if missing:
			self.gap(
				["months", *(str(s) for s, _e in missing)],
				_("No profit and loss entries in these reference months: {0}").format(
					", ".join(formatdate(s, "MMM YYYY") for s, _e in missing)
				),
			)
		self.baseline = {}
		for key in found.keys() | one_time.keys():
			parts = [found.get(key, {}), one_time.get(key, {})]
			if self.doc.method == "Same Months":
				source = {m[0].month: i for i, m in enumerate(months)}
				values = {
					i: [flt(p.get(source[self.months[i][0].month], 0.0), self.digits) for p in parts]
					for i in self.open
				}
			else:
				per_month = [sum(p.values()) / len(months) for p in parts]
				split = [spread(v * len(self.open), [1] * len(self.open), self.digits) for v in per_month]
				values = {i: [split[0][n], split[1][n]] for n, i in enumerate(self.open)}
			self.baseline[key] = {i: v for i, v in values.items() if v[0] or v[1]}

	def read_exclusions(self, months):
		"""What the one-time documents added to the reference months, with the sign that removes it."""
		out = {}
		for row in self.doc.exclusions:
			found = frappe.db.sql(
				"""select account, cost_center, posting_date, sum(credit - debit) amount from `tabGL Entry`
				where company = %(company)s and is_cancelled = 0 and voucher_type = %(type)s and voucher_no = %(no)s
					and posting_date between %(start)s and %(end)s and ifnull(finance_book, '') = ''
					and account in %(accounts)s group by account, cost_center, posting_date""",
				{
					"company": self.company,
					"type": row.voucher_type,
					"no": row.voucher_no,
					"start": months[0][0],
					"end": months[-1][1],
					"accounts": [row.account] if row.account else list(self.accounts),
				},
				as_dict=True,
			)
			row.profit_effect = sum(flt(r.amount) for r in found)
			if not found:
				self.problem(
					row,
					_("{0} has no profit and loss entries in the reference months").format(row.voucher_no),
				)
			amounts = {(r.account, r.cost_center or None, r.posting_date): -flt(r.amount) for r in found}
			for key, values in by_month(natural(self.accounts, amounts), months).items():
				cells = out.setdefault(key, {})
				for i, amount in values.items():
					cells[i] = cells.get(i, 0.0) + amount
		return out

	# assumptions

	def apply_rules(self):
		fixed = {}
		for row in self.doc.rules:
			if row.method != "Growth":
				fixed[row.idx] = self.fixed_values(row)
		keys = {(a, c, i) for (a, c), values in self.baseline.items() for i in values}
		for row in self.doc.rules:
			if row.method != "Growth":
				keys |= {(row.account, row.cost_center, i) for i in self.rows_months(row)}
		unusable = {}
		for account, center, i in sorted(keys, key=lambda k: (k[0], k[1] or "", k[2])):
			base, one_time = self.baseline.get((account, center), {}).get(i, (0.0, 0.0))
			row = self.rule_for(account, center, i)
			effects = {"baseline": base, "excluded": one_time}
			start = flt(base + one_time, self.digits)
			extra, source = {}, _("Baseline")
			if row and row.method == "Growth":
				more, dearer = flt(row.quantity_change) / 100, flt(row.price_change) / 100
				effects["quantity_effect"] = flt(start * more, self.digits)
				effects["price_effect"] = flt(
					flt(start * (1 + more) * (1 + dearer), self.digits) - start - effects["quantity_effect"],
					self.digits,
				)
				source = row.source
			elif row:
				amount, extra = fixed[row.idx].get(i, (0.0, {}))
				effects["rule_effect"], source = flt(amount - start, self.digits), row.source
			amount = flt(sum(effects.values()), self.digits)
			if not (amount or base or one_time):
				continue
			for node in (self.accounts[account], self.centers.get(center)):
				if node and (node.get("disabled") or node.is_group or node.name in self.disabled):
					unusable[node.name] = unusable.get(node.name, 0.0) + amount
			self.cell(
				account, center, i, source=source, **effects, **extra, system_amount=amount, amount=amount
			)
		for name, amount in sorted(unusable.items()):
			self.gap(
				["unusable", name, str(flt(amount, self.digits))],
				_("{0} is disabled or is now a group, and the plan gives it {1}").format(
					name, self.money(amount)
				),
			)
		self.check_new_amounts()

	def check_new_amounts(self):
		"""Accounts used this year that the plan leaves empty for the rest of it."""
		planned = {(account, center) for account, center, i in self.cells if i in self.open}
		for key, amounts in sorted(self.actual.items(), key=lambda x: (x[0][0], x[0][1] or "")):
			total = flt(sum(amounts.values()), self.digits)
			if abs(total) >= 1 and key not in planned:  # less is rounding
				self.gap(
					["unplanned", *key, str(total)],
					_("{0}, {1}: {2} in the closed months and nothing planned after them").format(
						key[0], key[1] or _("no cost center"), self.money(total)
					),
				)

	def rows_months(self, row):
		start, end = getdate(row.from_date or self.months[0][0]), getdate(row.to_date or self.months[-1][1])
		return [i for i in self.open if start <= self.months[i][0] and self.months[i][1] <= end]

	def fixed_values(self, row):
		"""{month number: (amount, quantities)} of a row that replaces the baseline."""
		months = self.rows_months(row)
		if not months:
			self.problem(row, _("no open month in its period"))
			return {}
		if row.method == "Monthly Amount":
			return {i: (flt(row.amount, self.digits), {}) for i in months}
		weights = [1.0] * len(months)
		if row.monthly_distribution:
			shares = dict(
				frappe.get_all(
					"Monthly Distribution Percentage",
					filters={"parent": row.monthly_distribution},
					fields=["month", "percentage_allocation"],
					as_list=True,
				)
			)
			weights = [flt(shares.get(self.months[i][0].strftime("%B"))) for i in months]
			if not sum(weights):
				self.problem(row, _("{0} gives nothing to the open months").format(row.monthly_distribution))
				return {}
		if row.method == "Total Amount":
			return {
				i: (v, {}) for i, v in zip(months, spread(flt(row.amount), weights, self.digits), strict=True)
			}
		amounts = spread(flt(row.quantity) * flt(row.rate), weights, self.digits)
		quantities = spread(flt(row.quantity), weights, 6)
		return {
			i: (amount, {"system_quantity": q, "system_rate": row.rate, "quantity": q, "rate": row.rate})
			for i, amount, q in zip(months, amounts, quantities, strict=True)
		}

	def rule_for(self, account, center, i):
		"""The one row narrower than every other row that covers this amount."""
		if (account, center) not in self.covering:
			self.covering[(account, center)] = [
				(r, set(self.rows_months(r))) for r in self.doc.rules if self.covers(r, account, center)
			]
		rows = [r for r, months in self.covering[(account, center)] if i in months]
		if len(rows) < 2:
			return rows[0] if rows else None
		for row in rows:
			others = [o for o in rows if o is not row]
			if all(
				self.covers(o, row.account, row.cost_center) and not self.same_scope(o, row) for o in others
			):
				return row
		self.add_problem(
			_("Assumptions {0} both cover {1}, {2} and neither is more specific").format(
				", ".join(str(r.idx) for r in rows), account, center or _("no cost center")
			)
		)
		return None

	@staticmethod
	def same_scope(a, b):
		return (a.account or None, a.cost_center or None) == (b.account or None, b.cost_center or None)

	def covers(self, row, account, center):
		return self.inside(self.accounts, account, row.account) and self.inside(
			self.centers, center, row.cost_center
		)

	@staticmethod
	def inside(tree, name, ancestor):
		if not ancestor or name == ancestor:
			return True
		me, above = tree.get(name), tree.get(ancestor)
		return bool(me and above and above.lft <= me.lft and me.rgt <= above.rgt)

	# management adjustments

	def adjust(self, row):
		months = self.rows_months(row)
		start, end = getdate(row.from_date or self.months[0][0]), getdate(row.to_date or self.months[-1][1])
		scope = [
			cell
			for (account, center, i), cell in self.cells.items()
			if start <= self.months[i][0] and self.months[i][1] <= end and self.covers(row, account, center)
		]
		free = [c for c in scope if c["kind"] == "Plan" and not c["locked"]]
		row.before = row.after = flt(sum(c["amount"] for c in scope), self.digits)
		row.fixed = flt(row.before - sum(c["amount"] for c in free), self.digits)
		if not months:
			return self.problem(row, _("no open month in its period"))
		if row.adjustment_type == "Lock":
			if not free:
				return self.problem(row, _("nothing to lock"))
			for cell in free:
				cell["locked"] = 1
			return
		if not free and self.is_leaf(row):
			taken = {i for a, c, i in self.cells if (a, c) == (row.account, row.cost_center)}
			free = [
				self.cell(row.account, row.cost_center, i, source=_("Management"))
				for i in months
				if i not in taken
			]
		if not free:
			return self.problem(row, _("no open amount in its scope"))
		if row.adjustment_type == "Quantity and Rate":
			self.set_quantity(row, scope, free)
		else:
			self.set_amount(row, free)
		for cell in free:
			cell["adjustment"] = flt(cell["amount"] - cell["system_amount"], self.digits)
		row.after = flt(row.fixed + sum(c["amount"] for c in free), self.digits)

	def set_amount(self, row, free):
		weights = [c["amount"] for c in free]
		now = sum(weights)
		if row.adjustment_type == "Change by Percent":
			wanted = now * (1 + flt(row.value) / 100)
		elif row.adjustment_type == "Change by Amount":
			wanted = now + flt(row.value)
		else:
			wanted = flt(row.value) - row.fixed
		if not flt(now, self.digits):
			if row.adjustment_type == "Change by Percent" or not self.is_leaf(row):
				return self.problem(
					row,
					_(
						"the open amounts add up to zero, so there is nothing to divide by. Choose one account and one cost center, or add an assumption first"
					),
				)
			weights = [1.0] * len(free)
		elif flt(wanted, self.digits) * now < 0:
			return self.problem(
				row,
				_("closed and locked amounts are {0}, which passes the target by {1}").format(
					self.money(row.fixed), self.money(abs(wanted))
				),
			)
		for cell, amount in zip(free, spread(wanted, weights, self.digits), strict=True):
			if cell["quantity"]:
				cell["rate"] = amount / cell["quantity"]
			cell["amount"] = amount

	def set_quantity(self, row, scope, free):
		taken = sum(flt(c["quantity"]) for c in scope if c["locked"])
		wanted = flt(row.quantity) - taken
		if wanted < 0:
			return self.problem(
				row, _("the locked quantity is {0}, more than the quantity asked for").format(taken)
			)
		weights = [flt(c["quantity"]) for c in free]
		if not sum(weights):
			weights = [1.0] * len(free)
		quantities, amounts = spread(wanted, weights, 6), spread(wanted * flt(row.rate), weights, self.digits)
		for cell, quantity, amount in zip(free, quantities, amounts, strict=True):
			cell.update(quantity=quantity, rate=row.rate, amount=amount)

	def is_leaf(self, row):
		account, center = self.accounts.get(row.account), self.centers.get(row.cost_center)
		return bool(account and center and not account.is_group and not center.is_group)

	# checks and results

	def check_closing(self):
		if not books_closed(self.company, self.cutoff):
			self.gap(
				["open books", str(self.cutoff)],
				_("The books are not closed up to {0}, so these figures can still change").format(
					formatdate(self.cutoff)
				),
			)

	def check_parent(self):
		"""Months that were already closed in the version this one was made from."""
		if not self.doc.parent_version:
			return
		before = {
			(r.account, r.cost_center, getdate(r.from_date)): flt(r.amount)
			for r in frappe.get_all(
				"Plan Line Item",
				filters={"plan_version": self.doc.parent_version, "kind": "Actual"},
				fields=["account", "cost_center", "from_date", "amount"],
				limit=0,
			)
		}
		upto = getdate(frappe.db.get_value("Plan Version", self.doc.parent_version, "cutoff_date"))
		now = {
			(account, center, self.months[i][0]): cell["amount"]
			for (account, center, i), cell in self.cells.items()
			if cell["kind"] == "Actual" and self.months[i][1] <= upto
		}
		changes = {
			k: flt(now.get(k, 0.0) - before.get(k, 0.0), self.digits) for k in before.keys() | now.keys()
		}
		changes = {k: v for k, v in changes.items() if v}
		if changes:
			accounts = sorted({account for account, _center, _start in changes})
			self.gap(
				["parent", *sorted([*map(str, k), str(v)] for k, v in changes.items())],
				_("Closed months differ from {0} by {1} in all, without signs: {2}").format(
					self.doc.parent_version,
					self.money(sum(map(abs, changes.values()))),
					", ".join(accounts[:10]),
				),
			)

	def cell(self, account, center, i, **values):
		start, end = self.months[i]
		cell = dict.fromkeys(
			(
				*EFFECTS,
				"system_amount",
				"adjustment",
				"amount",
				"system_quantity",
				"system_rate",
				"quantity",
				"rate",
			),
			0.0,
		)
		cell.update(account=account, cost_center=center, from_date=start, to_date=end, kind="Plan", locked=0)
		cell.update(values)
		self.cells[(account, center, i)] = cell
		return cell

	def total(self, root, adjusted=True):
		return flt(
			sum(
				c["amount"] - (0 if adjusted else c["adjustment"])
				for c in self.lines
				if self.accounts[c["account"]].root_type == root
			),
			self.digits,
		)

	def fingerprint(self):
		"""Changes when any figure or point to confirm changes, and not with the reader's language."""
		rows = [[str(v) for f, v in line.items() if f != "source"] for line in self.lines]
		return digest([rows, self.gap_keys])

	def problem(self, row, text):
		where = {
			"Plan Rule": _("Assumption {0}"),
			"Plan Adjustment": _("Adjustment {0}"),
			"Plan Exclusion": _("One-time amount {0}"),
		}[row.doctype].format(row.idx)
		self.add_problem(f"{where}: {text}")

	def add_problem(self, text):
		if text not in self.problems:
			self.problems.append(text)

	def gap(self, key, text):
		self.gap_keys.append(key)
		self.gaps.append(text)

	def money(self, amount):
		return fmt_money(amount, self.digits)


def compare_baselines(company, cutoff):
	"""How far each baseline would have been from the last closed months, had it not seen them.

	They are estimated from the same months a year earlier and from the average of the twelve months before
	them. The error adds up the differences of every account and cost center without their signs; None when
	a month has no entries to estimate from or to compare with."""
	last = next(s for s, e in months_of(fiscal_year_of(company, cutoff)) if e == getdate(cutoff))
	starts = [getdate(add_months(last, -k)) for k in reversed(range(-1, 12 + HOLDOUT))]
	months = [(start, getdate(add_days(after, -1))) for start, after in itertools.pairwise(starts)]
	rows = pl_actuals(company, months[0][0], months[-1][1], by_date=True)
	found = by_month(natural(get_account_tree(company, ROOTS), rows), months)
	with_entries = {i for amounts in found.values() for i in amounts}
	before, hidden = [i for i in range(12) if i in with_entries], range(12, 12 + HOLDOUT)
	error = {"Same Months": 0.0, "Monthly Average": 0.0}
	for amounts in found.values():
		average = sum(amounts.get(i, 0.0) for i in before) / len(before) if before else 0.0
		for i in hidden:
			error["Same Months"] += abs(amounts.get(i, 0.0) - amounts.get(i - 12, 0.0))
			error["Monthly Average"] += abs(amounts.get(i, 0.0) - average)
	if not {i - 12 for i in hidden} | set(hidden) <= with_entries:
		error["Same Months"] = None
	if not before or not set(hidden) <= with_entries:
		error["Monthly Average"] = None
	return {
		"from_date": months[12][0],
		"to_date": months[-1][1],
		"size": sum(abs(amounts.get(i, 0.0)) for amounts in found.values() for i in hidden),
		"error": error,
	}
