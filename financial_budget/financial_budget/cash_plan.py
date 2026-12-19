"""Cash and balance sheet of a Plan Version: when its income and expense are received and paid.

Starts from the ledger balances at the last closed month. Every planned amount changes two accounts, so the
planned balance sheet balances by construction, and the check below would show a ledger that did not.
Balances here are debit less credit; `balances()` gives them in the natural sign of each account.
"""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money, formatdate, getdate

from financial_budget.financial_budget import planning
from financial_budget.financial_budget.budget_reader import get_account_tree
from financial_budget.financial_budget.budget_variance import precision
from financial_budget.financial_budget.cash_flow import CASH_TYPES, DERIVED_TYPES

BS_ROOTS = ("Asset", "Liability", "Equity")
RECEIPT, PAYMENT = "Cash In", "Cash Out"


def percentages(text, whole=True):
	"""'60, 40' as [60.0, 40.0]. Raises ValueError when they are not percentages adding up to 100."""
	parts = [float(p) for p in (text or "").replace("%", "").replace("،", ",").split(",") if p.strip()]
	total = flt(sum(parts), 6)
	if (not parts and whole) or any(p < 0 for p in parts) or total > 100 or (whole and total != 100):
		raise ValueError(text)
	return parts


def check_account(company, where, name, account_type=None):
	account = (
		frappe.get_cached_value(
			"Account", name, ["company", "root_type", "is_group", "account_type"], as_dict=True
		)
		if name
		else frappe.throw(_("{0}: choose a balance sheet account").format(where))
	)
	if (
		account.company != company
		or account.root_type not in BS_ROOTS
		or account.is_group
		or (account_type and account.account_type != account_type)
	):
		frappe.throw(
			_("{0}: {1} does not fit. Choose a balance sheet account of {2} that is not a group").format(
				where, name, company
			)
		)


def most_specific(rules, tree):
	"""{account: the rule of the account itself, or of the nearest group above it}"""
	by_account, out = {r.account: r for r in rules}, {}
	for name, node in tree.items():
		above = node
		while above and above.name not in by_account:
			above = tree.get(above.parent_account)
		if above:
			out[name] = by_account[above.name]
	return out


class CashPlan:
	"""`flows` of the open months, `balance` of every account at each month end, `problems` and points to confirm."""

	def __init__(self, doc, plan, timing):
		self.doc, self.plan, self.timing = doc, plan, timing
		self.company, self.digits = plan.company, precision()
		self.year = frappe.get_cached_doc("Fiscal Year", plan.fiscal_year)
		self.months = planning.months_of(self.year)
		self.cutoff = getdate(plan.cutoff_date)
		self.open = [i for i, (_start, end) in enumerate(self.months) if end > self.cutoff]
		if not self.open:
			frappe.throw(
				_("Every month of {0} is closed, so there is no cash left to plan").format(plan.name)
			)
		self.accounts = get_account_tree(self.company, (*planning.ROOTS, *BS_ROOTS))
		self.flows = {}  # (month number, direction, category, source): amount
		self.moves = {}  # (balance sheet account, month number): debit less credit
		self.after_year = 0.0
		self.problems, self.gaps, self.gap_keys = [], [], []

	def run(self):
		self.read_plan()
		if self.cutoff < getdate(self.year.year_start_date) and self.cutoff != getdate(
			frappe.utils.add_days(self.year.year_start_date, -1)
		):
			self.gap(
				["early", str(self.cutoff)],
				_(
					"The months between {0} and the start of the year are not in the plan, so the opening balances leave them out"
				).format(formatdate(self.cutoff)),
			)
		self.read_opening()
		self.plan_income_and_expense()
		self.plan_open_balances()
		self.plan_taxes()
		self.plan_items()
		self.close_months()
		return self

	# reading

	def read_plan(self):
		"""{(account, month number): natural amount}, and the profit to date at each month end."""
		position = {start: i for i, (start, _end) in enumerate(self.months)}
		self.amounts = {}
		for line in frappe.get_all(
			"Plan Line Item",
			filters={"plan_version": self.plan.name},
			fields=["account", "from_date", "amount"],
			limit=0,
		):
			key = (line.account, position[getdate(line.from_date)])
			self.amounts[key] = self.amounts.get(key, 0.0) + flt(line.amount)
		self.profit, so_far = [], 0.0
		for i in range(len(self.months)):
			so_far += sum(
				v if self.accounts[a].root_type == "Income" else -v
				for (a, m), v in self.amounts.items()
				if m == i
			)
			self.profit.append(flt(so_far, self.digits))

	def ledger(self, upto):
		"""{balance sheet account: debit less credit} at a date; None: profit of earlier years left in their accounts."""
		rows = frappe.db.sql(
			"""select gl.account, a.root_type, sum(gl.debit - gl.credit) amount
			from `tabGL Entry` gl join `tabAccount` a on a.name = gl.account
			where gl.company = %s and gl.is_cancelled = 0 and ifnull(gl.finance_book, '') = ''
				and gl.posting_date <= %s and (a.root_type in %s or gl.posting_date < %s)
			group by gl.account, a.root_type""",
			(self.company, upto, BS_ROOTS, self.year.year_start_date),
			as_dict=True,
		)
		out = {None: 0.0}
		for row in rows:
			key = row.account if row.root_type in BS_ROOTS else None
			out[key] = out.get(key, 0.0) + flt(row.amount)
		return out

	def read_opening(self):
		"""Balances at the start of the year, at each closed month end, and at the last closed month."""
		closed = [end for i, (_start, end) in enumerate(self.months) if i not in self.open]
		before = min(self.cutoff, getdate(frappe.utils.add_days(self.year.year_start_date, -1)))
		self.balance = [self.ledger(end) for end in closed]
		self.start = self.ledger(before)
		self.last = dict(self.balance[-1] if closed else self.start)
		earlier = flt(self.last.get(None), self.digits)
		holder = self.timing.retained_account
		for balances in (self.start, *self.balance, self.last):
			unclosed = balances.pop(None, 0.0)
			if holder and unclosed:
				balances[holder] = balances.get(holder, 0.0) + unclosed
		if earlier and not holder:
			self.problems.append(
				_(
					"Profit of earlier years, {0}, is not closed. Close it with a Period Closing Voucher, or choose an account for it in Cash Timing"
				).format(self.money(-earlier))
			)

	# planned changes

	def move(self, account, month, amount):
		key = (account, month)
		self.moves[key] = self.moves.get(key, 0.0) + amount

	def flow(self, month, direction, category, source, amount, against):
		"""Cash received or paid in a month, and the account it settles. Beyond the year the balance stays open."""
		signed = amount if direction == RECEIPT else -amount
		if month >= len(self.months):
			self.after_year += signed
			return
		key = (month, direction, category, source)
		self.flows[key] = self.flows.get(key, 0.0) + amount
		self.move(self.timing.cash_account, month, signed)
		self.move(against, month, -signed)

	def plan_income_and_expense(self):
		rules, self.tax = most_specific(self.timing.rules, self.accounts), {}
		missing = {}
		for (account, i), amount in sorted(self.amounts.items()):
			if i not in self.open or not flt(amount, self.digits):
				continue
			rule = rules.get(account)
			if not rule:
				missing[account] = missing.get(account, 0.0) + amount
				continue
			income = self.accounts[account].root_type == "Income"
			side = 1 if income else -1  # income raises what is owed to the company, expense what it owes
			if rule.treatment == "No Cash":
				self.move(rule.balance_account, i, side * amount)
				continue
			tax = flt(amount * flt(rule.tax_percent) / 100, self.digits)
			self.tax[i] = self.tax.get(i, 0.0) + side * tax
			party = self.timing.receivable_account if income else self.timing.payable_account
			self.move(party, i, side * (amount + tax))
			if tax:
				self.move(self.timing.tax_account, i, -side * tax)
			parts = percentages(rule.schedule)
			for later, part in enumerate(planning.spread(amount + tax, parts, self.digits)):
				if part:
					direction = RECEIPT if income else PAYMENT
					self.flow(i + later, direction, rule.category, "Plan", part, party)
		if missing:
			self.problems.append(
				_("Cash Timing has no row for: {0}").format(
					", ".join(f"{a} ({self.money(v)})" for a, v in sorted(missing.items())[:10])
				)
			)

	def plan_open_balances(self):
		"""Invoices still open at the last closed month, by the due date of each instalment."""
		for account_type, direction, overdue, category in (
			("Receivable", RECEIPT, self.timing.receivable_overdue, self.timing.receivable_category),
			("Payable", PAYMENT, self.timing.payable_overdue, self.timing.payable_category),
		):
			late, advances = {}, 0.0
			for account, due, amount in open_instalments(self.company, account_type, self.cutoff):
				month = next((i for i in self.open if due <= self.months[i][1]), len(self.months))
				if due <= self.cutoff:
					late[account] = late.get(account, 0.0) + amount
				elif amount:
					self.flow(month, direction, category, "Open Balances", flt(amount, self.digits), account)
			parts = percentages(overdue, whole=False)
			rest = 100 - sum(parts)
			for account, amount in sorted(late.items()):
				if amount < 0:
					advances -= late.pop(account)
				elif parts:
					for later, part in enumerate(planning.spread(amount, [*parts, rest], self.digits)[:-1]):
						if part:
							self.flow(
								self.open[0] + later, direction, category, "Open Balances", part, account
							)
			left = flt(sum(late.values()) * rest / 100, self.digits)
			if left:
				self.gap(
					["overdue", account_type, str(left)],
					(
						_("Overdue from customers and not expected this year: {0}")
						if direction == RECEIPT
						else _("Overdue to suppliers and not paid this year: {0}")
					).format(self.money(left)),
				)
			if flt(advances, self.digits):
				self.gap(
					["advances", account_type, str(flt(advances, self.digits))],
					(
						_(
							"Advances from customers not set against their invoices, so collection may be less: {0}"
						)
						if direction == RECEIPT
						else _(
							"Advances to suppliers not set against their invoices, so payment may be less: {0}"
						)
					).format(self.money(advances)),
				)

	def plan_taxes(self):
		"""Tax of a month is paid after `tax_months`. Tax to get back is taken off the following months."""
		account = self.timing.tax_account
		if not account:
			if any(flt(v, self.digits) for v in self.tax.values()):
				self.problems.append(_("Cash Timing has tax percentages but no Tax Account"))
			return
		due = {self.open[0]: -flt(self.last.get(account), self.digits)}  # owed at the last closed month
		for i, amount in self.tax.items():
			month = i + (self.timing.tax_months or 0)
			due[month] = due.get(month, 0.0) + amount
		credit = 0.0
		for month in range(self.open[0], max(due) + 1):
			amount = flt(due.get(month, 0.0) + credit, self.digits)
			credit = min(amount, 0.0)
			if amount > 0:
				self.flow(month, PAYMENT, self.timing.tax_category, "Taxes", amount, account)

	def plan_items(self):
		for row in self.doc.get("items"):
			month = next((i for i, (s, e) in enumerate(self.months) if s <= getdate(row.date) <= e), None)
			if month not in self.open:
				self.problems.append(
					_("Other receipts and payments, row {0}: the date is not in an open month").format(
						row.idx
					)
				)
				continue
			self.flow(month, row.direction, row.category, "Other", flt(row.amount), row.account)

	# results

	def close_months(self):
		now = dict(self.last)
		for i in self.open:
			for (account, month), amount in self.moves.items():
				if month == i:
					now[account] = now.get(account, 0.0) + amount
			self.balance.append({a: flt(v, self.digits) for a, v in now.items()})
		cash = {a for a, n in self.accounts.items() if n.account_type in CASH_TYPES and not n.is_group}
		cash.add(self.timing.cash_account)
		self.rows, opening = [], flt(sum(self.last.get(a, 0.0) for a in cash), self.digits)
		low = []
		for i in self.open:
			received, paid = (
				flt(sum(v for (m, d, *_k), v in self.flows.items() if m == i and d == way), self.digits)
				for way in (RECEIPT, PAYMENT)
			)
			closing = flt(opening + received - paid, self.digits)
			self.rows.append(
				{
					"to_date": self.months[i][1],
					"opening": opening,
					"receipts": received,
					"payments": paid,
					"closing": closing,
				}
			)
			least = flt(self.timing.minimum_cash)
			if closing < least:
				low.append((self.months[i][1], flt(least - closing, self.digits)))
			opening = closing
		if low:
			self.gap(
				["short", *([str(d), str(v)] for d, v in low)],
				_("Cash is short of the least to keep: {0}").format(
					", ".join(f"{formatdate(d, 'MMM YYYY')} {self.money(v)}" for d, v in low)
				),
			)
		below = sorted(
			a
			for a, n in self.accounts.items()
			if n.root_type == "Asset"
			and n.account_type not in (*CASH_TYPES, "Accumulated Depreciation")
			and flt(self.last.get(a), self.digits) >= 0
			and any(self.balance[i].get(a, 0.0) < 0 for i in self.open)
		)
		if below:
			self.gap(
				["below", *below],
				_("Goes below zero, so a purchase or another movement is missing: {0}").format(
					", ".join(below[:10])
				),
			)
		for i, balances in enumerate(self.balance):
			difference = flt(sum(balances.values()) - self.profit[i], self.digits)
			if difference and not any(self.problems):
				self.problems.append(
					_(
						"The balance sheet of {0} is out by {1}. The ledger changed since the plan, or does not balance"
					).format(formatdate(self.months[i][1], "MMM YYYY"), self.money(difference))
				)
				break

	def lines(self):
		return [
			{
				"to_date": self.months[i][1],
				"direction": d,
				"category": c,
				"source": s,
				"amount": flt(v, self.digits),
			}
			for (i, d, c, s), v in sorted(self.flows.items())
			if flt(v, self.digits)
		]

	def natural(self, account, amount):
		return amount if self.accounts[account].root_type == "Asset" else -amount

	def sheet(self):
		"""Rows and profit of the Budgeted Balance Sheet: every account that ever has a balance, at each month end."""
		names = sorted({a for b in (self.start, *self.balance) for a, v in b.items() if flt(v, self.digits)})
		rows, before = [], self.start
		for (_start, end), balances in zip(self.months, self.balance, strict=True):
			for account in names:
				opening, closing = (
					flt(self.natural(account, b.get(account, 0.0)), self.digits) for b in (before, balances)
				)
				rows.append(
					{
						"period_end_date": end,
						"account": account,
						"opening_planned_balance": opening,
						"planned_movement": flt(closing - opening, self.digits),
					}
				)
			before = balances
		return rows, [
			{"period_end_date": end, "planned_profit_loss": p}
			for (_s, end), p in zip(self.months, self.profit, strict=True)
		]

	def adjustments(self):
		"""{(month end, section): cash effect} of the balances no line of the Cash Flow report covers."""
		sections = {row.account: row.section for row in self.doc.get("items")}
		out, before = {}, self.start
		for i, balances in enumerate(self.balance):
			end = self.months[i][1]
			for account in before.keys() | balances.keys():
				account_type = self.accounts[account].account_type
				if account_type in CASH_TYPES or (
					account_type in DERIVED_TYPES and account_type != "Accumulated Depreciation"
				):
					continue
				key = (end, sections.get(account, "Operations"))
				out[key] = out.get(key, 0.0) + before.get(account, 0.0) - balances.get(account, 0.0)
			key = (end, "Operations")  # the report adds depreciation back from the expense account
			out[key] = out.get(key, 0.0) - sum(
				v
				for (a, m), v in self.amounts.items()
				if m == i and self.accounts[a].account_type == "Depreciation"
			)
			before = balances
		return {key: flt(v, self.digits) for key, v in sorted(out.items()) if flt(v, self.digits)}

	def fingerprint(self):
		flows = [[str(v) for v in line.values()] for line in self.lines()]
		sheet = [[str(v) for v in row.values()] for row in self.sheet()[0]]
		return planning.digest([flows, sheet, self.profit, self.gap_keys])

	def gap(self, key, text):
		self.gap_keys.append(key)
		self.gaps.append(text)

	def money(self, amount):
		return fmt_money(amount, self.digits)


def open_instalments(company, account_type, date):
	"""[(account, due date, amount)] of invoices and advances open at a date, in company currency.

	Payments settle the earliest instalment first, so what is left belongs to the last ones."""
	rows = frappe.db.sql(
		"""select account, against_voucher_type vtype, against_voucher_no vno, max(due_date) due, sum(amount) amount
		from `tabPayment Ledger Entry` where company = %s and account_type = %s and delinked = 0 and posting_date <= %s
		group by account, against_voucher_type, against_voucher_no having abs(sum(amount)) > 0.005""",
		(company, account_type, date),
		as_dict=True,
	)
	terms = {}
	for term in frappe.get_all(
		"Payment Schedule",
		filters={
			"parent": ("in", [r.vno for r in rows] or [""]),
			"parenttype": ("in", ["Sales Invoice", "Purchase Invoice"]),
		},
		fields=["parenttype", "parent", "due_date", "base_payment_amount"],
		order_by="due_date desc",
		limit=0,
	):
		terms.setdefault((term.parenttype, term.parent), []).append(term)
	out = []
	for row in rows:
		left = flt(row.amount)
		for term in terms.get((row.vtype, row.vno), [])[:-1] if left > 0 else []:
			part = min(left, flt(term.base_payment_amount))
			if part > 0:
				out.append((row.account, getdate(term.due_date), part))
				left -= part
		if flt(left, 6):
			first = terms.get((row.vtype, row.vno))
			due = first[-1].due_date if first and row.amount > 0 else row.due
			out.append((row.account, getdate(due or date), left))
	return out
