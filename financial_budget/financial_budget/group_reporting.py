"""Statements of several companies under the lines and the currency of a Reporting Group.

Each company is calculated by the same engines as its own Advanced P&L and Advanced Balance Sheet, then its lines
are read through the group's dictionary and translated: income and expense at the average of the month-end rates,
balances at the closing rate. Amounts between companies are found in the ledger and eliminated only as far as both
sides agree, and only from an approved Intercompany Matching. This is a management view: no minority interest, no
goodwill, and equity is not kept at historical rates, so it is never called consolidated.

P&L amounts here are profit contributions (income positive). Balance sheet amounts have the sign of their group line.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, fmt_money, formatdate

from financial_budget.financial_budget import planning
from financial_budget.financial_budget.advanced_statements import (
	balance_sheet,
	income_statement,
	readers,
	scope,
)
from financial_budget.financial_budget.advanced_statements import balance_template as bt
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements.mapping import Mapping
from financial_budget.financial_budget.budget_variance import precision

TRADE, BALANCE, INVESTMENT = "Income and Expense", "Balances", "Investment and Capital"
PL_ROOTS = ("Income", "Expense")


class Group:
	"""A Reporting Group at the end of a fiscal month: its lines, its companies and their rates."""

	def __init__(self, doc, fiscal_year, month, companies=None):
		self.doc, self.currency, self.digits = doc, doc.currency, precision()
		self.definition = st.load(doc.pl_template) if doc.pl_template else st.legacy()
		self.balance = bt.load(doc.bs_template) if doc.bs_template else bt.built_in()
		self.fiscal_year, self.month = fiscal_year, cint(month)
		self.start, self.end, months = income_statement.period_range(fiscal_year, self.month, "YTD")
		self.month_ends = [end for _start, end in months[: self.month]]
		names = [r.company for r in doc.companies]
		self.hidden = [c for c in names if not frappe.has_permission("Company", "read", doc=c)]
		allowed = [c for c in names if c not in self.hidden]
		self.companies = [c for c in allowed if not companies or c in companies]
		if not self.companies:
			frappe.throw(_("You do not have access to a company of this group"), frappe.PermissionError)
		self.complete = len(self.companies) == len(names)
		scope.check_fiscal_years(
			[frappe._dict(company=c) for c in self.companies], fiscal_year, "YTD", self.start, []
		)
		self.dictionary = {(r.company, r.line_code): r.group_line for r in doc.lines}
		self.mappings, self.missing, self.rates = {}, set(), {}
		for company in self.companies:
			currency = frappe.get_cached_value("Company", company, "default_currency")
			monthly = [exchange_rate(currency, self.currency, end) for end in self.month_ends]
			self.rates[company] = frappe._dict(
				currency=currency,
				closing=monthly[-1][0],
				closing_date=monthly[-1][1],
				average=sum(rate for rate, _date in monthly) / len(monthly),
			)

	def mapping(self, company):
		if company not in self.mappings:
			self.mappings[company] = Mapping(company)
		return self.mappings[company]

	def line(self, company, code, root):
		"""The group line of a company's line. One that is not in the dictionary is shown as unclassified."""
		mapping = self.mapping(company)
		group, own = (
			(self.definition, mapping.definition) if root in PL_ROOTS else (self.balance, mapping.balance)
		)
		if code == own.unclassified[root]:
			return group.unclassified[root]
		target = self.dictionary.get((company, code))
		if not target and (own.name, own.hash) == (group.name, group.hash):
			target = code
		if target not in group.mappable or root not in group.mappable[target]:
			self.missing.add((company, code))
			return group.unclassified[root]
		return target

	def side(self, code, root):
		"""1 when a balance in the natural sign of its account adds to a group line, -1 when it is taken off."""
		return -1 if (root == "Asset") == (code in self.balance.credit_side) else 1

	def exchange(self, company, root, amount):
		rate = self.rates[company]
		return amount * (rate.average if root in PL_ROOTS else rate.closing)

	# the companies' own statements

	def profit_and_loss(self, company, measure="actual"):
		"""{(group line, account): amount}"""
		rows = income_statement.build(
			{
				"company": company,
				"fiscal_year": self.fiscal_year,
				"month": self.month,
				"view": "YTD",
				"show_detail": 1,
				"show_plan": int(measure == "plan"),
			}
		)[0]
		return self.read(company, rows, measure, self.mapping(company).definition)

	def balance_sheet(self, company, measure="actual"):
		rows = balance_sheet.build(
			{"company": company, "date": self.end, "show_detail": 1, "show_plan": int(measure == "plan")}
		)[0]
		own, rate = self.mapping(company).balance, self.rates[company]
		out = self.read(company, rows, measure, own)
		for role in (bt.YEAR_PROFIT, bt.UNCLOSED_PROFIT):
			row = next((r for r in rows if r.line_code == own.role[role]), {})
			out[(self.balance.role[role], None)] = flt(row.get(measure)) * rate.closing
		if rate.average != rate.closing:
			# the profit is the one of the P&L, and what the two rates make of it has a line of its own
			line, profit = (
				self.balance.role[bt.YEAR_PROFIT],
				flt(out[(self.balance.role[bt.YEAR_PROFIT], None)]),
			)
			out[(line, None)] = profit / rate.closing * rate.average
			out[(self.doc.translation_line, None)] = profit - out[(line, None)]
		return out

	def read(self, company, rows, measure, own):
		out, accounts = {}, self.mapping(company).accounts
		for row in rows:
			if row.get("row_kind") != "detail" or not flt(row.get(measure)):
				continue
			root, amount = accounts[row.account].root_type, flt(row.get(measure))
			code = self.line(company, row.line_code, root)
			if root in PL_ROOTS:
				amount *= own.by_code[row.line_code].display
			elif (row.line_code in own.credit_side) != (code in self.balance.credit_side):
				amount = -amount
			key = (code, row.account)
			out[key] = out.get(key, 0.0) + self.exchange(company, root, amount)
		return out

	# amounts between the companies

	def between(self):
		"""{(kind, giving company, taking company, company whose books these are): {(line, root): amount}}

		The giving company sells, lends or owns; the taking one buys, owes or is owned. Amounts are positive when
		they have the natural sign of their account."""
		members = {r.company for r in self.doc.companies}
		listed = {r.account: r for r in self.doc.accounts}
		out = {}
		for company in self.companies:
			for row in self.entries(company, members, listed):
				other = row.other
				if other == company or other not in self.companies:
					continue
				account = self.mapping(company).accounts[row.account]
				root = account.root_type
				amount = flt(row.debit_less_credit) * (1 if root in ("Asset", "Expense") else -1)
				giving = root in ("Asset", "Income")
				if root in PL_ROOTS:
					kind = TRADE
				else:
					kind = listed[row.account].kind if row.account in listed else BALANCE
				key = (kind, *((company, other) if giving else (other, company)), company)
				code = self.line(
					company, self.mapping(company).resolve(row.account, row.cost_center).code, root
				)
				lines = out.setdefault(key, {})
				lines[(code, root)] = lines.get((code, root), 0.0) + self.exchange(company, root, amount)
		return out

	def entries(self, company, members, listed):
		partner = """(select 'Customer' party_type, name party, represents_company other from `tabCustomer`
			where represents_company in %(members)s union all
			select 'Supplier', name, represents_company from `tabSupplier` where represents_company in %(members)s)"""
		values = {
			"company": company,
			"members": tuple(members),
			"listed": tuple(a for a, r in listed.items() if r.company == company) or ("",),
			"start": self.start,
			"end": self.end,
		}
		common = """gl.company = %(company)s and gl.is_cancelled = 0 and ifnull(gl.finance_book, '') = ''
			and gl.posting_date <= %(end)s"""
		rows = frappe.db.sql(
			f"""select gl.account, null cost_center, p.other, sum(gl.debit - gl.credit) debit_less_credit
			from `tabGL Entry` gl join `tabAccount` a on a.name = gl.account
			join {partner} p on p.party_type = gl.party_type and p.party = gl.party
			where {common} and a.root_type not in ('Income', 'Expense') and gl.account not in %(listed)s
			group by gl.account, p.other""",
			values,
			as_dict=True,
		)
		for doctype, field, root in (
			("Sales Invoice", "customer", "Income"),
			("Purchase Invoice", "supplier", "Expense"),
		):
			rows += frappe.db.sql(
				f"""select gl.account, gl.cost_center, p.other, sum(gl.debit - gl.credit) debit_less_credit
				from `tab{doctype}` v join {partner} p on p.party_type = '{field.title()}' and p.party = v.{field}
				join `tabGL Entry` gl on gl.voucher_type = '{doctype}' and gl.voucher_no = v.name
				join `tabAccount` a on a.name = gl.account
				where {common} and gl.posting_date >= %(start)s and v.company = %(company)s
					and a.root_type = '{root}' and gl.account not in %(listed)s
				group by gl.account, gl.cost_center, p.other""",
				values,
				as_dict=True,
			)
		for row in frappe.db.sql(
			f"""select gl.account, gl.cost_center, sum(gl.debit - gl.credit) debit_less_credit
			from `tabGL Entry` gl join `tabAccount` a on a.name = gl.account
			where {common} and gl.account in %(listed)s and (a.root_type not in ('Income', 'Expense')
				or (gl.posting_date >= %(start)s and gl.voucher_type != 'Period Closing Voucher'))
			group by gl.account, gl.cost_center""",
			values,
			as_dict=True,
		):
			rows.append(frappe._dict(row, other=listed[row.account].counterpart))
		return rows

	def match(self):
		"""(pairs, lines): what each side shows with the other, and the part both agree on, taken off both."""
		found = self.between()
		pairs, lines = [], []
		for kind, giving, taking in sorted({key[:3] for key in found}):
			sides = [found.get((kind, giving, taking, company), {}) for company in (giving, taking)]
			amounts = [flt(sum(side.values()), self.digits) for side in sides]
			if not any(amounts):
				continue
			agreed = 0.0
			if amounts[0] * amounts[1] > 0:
				agreed = min(amounts, key=abs)
			pairs.append(
				{
					"kind": kind,
					"company": giving,
					"counterpart": taking,
					"amount": amounts[0],
					"counterpart_amount": amounts[1],
					"eliminated": agreed,
					"difference": flt(amounts[0] - amounts[1], self.digits),
				}
			)
			for company, other, side in ((giving, taking, sides[0]), (taking, giving, sides[1])):
				keys = sorted(k for k, v in side.items() if flt(v, self.digits))
				if not agreed or not keys:
					continue
				for (code, root), part in zip(
					keys, planning.spread(agreed, [side[k] for k in keys], self.digits), strict=True
				):
					if kind == TRADE:
						amount = -part if root == "Income" else part
					else:
						amount = -part * self.side(code, root)
					lines.append(
						{"company": company, "counterpart": other, "group_line": code, "amount": amount}
					)
		return pairs, lines

	def money(self, amount):
		return fmt_money(amount, self.digits, self.currency)


def exchange_rate(source, target, date):
	"""(rate, its date) from Currency Exchange, the latest up to `date`. Never asked from an outside service."""
	if source == target:
		return 1.0, date
	found = []
	for a, b in ((source, target), (target, source)):
		row = frappe.get_all(
			"Currency Exchange",
			filters={"from_currency": a, "to_currency": b, "date": ("<=", date)},
			fields=["exchange_rate", "date"],
			order_by="date desc",
			limit=1,
		)
		if row and flt(row[0].exchange_rate):
			rate = flt(row[0].exchange_rate)
			found.append((row[0].date, a == source, rate if a == source else 1 / rate))
	if not found:
		frappe.throw(
			_("No Currency Exchange from {0} to {1} up to {2}").format(source, target, formatdate(date)),
			title=_("Exchange rate missing"),
		)
	day, _direct, rate = max(found)
	return rate, day


def check_access():
	limited = readers.restricted_scope(allowed=("Company",))
	if limited:
		frappe.throw(
			_("Group figures cover whole companies; your access is limited by {0}").format(
				", ".join(_(d) for d in limited)
			),
			frappe.PermissionError,
		)
	frappe.has_permission("GL Entry", "read", throw=True)


def approved_matching(group):
	return frappe.db.get_value(
		"Intercompany Matching",
		{"reporting_group": group.doc.name, "to_date": group.end, "docstatus": 1},
	)


def totals(lines, group, statement):
	"""Adds the totals to {line: amount}."""
	if statement == "Balance Sheet":
		cells = {
			r.line_code: frappe._dict(actual=flt(lines.get(r.line_code)), ly=0.0) for r in group.balance.rows
		}
		balance_sheet._totals(cells, group.balance)
	else:
		cells = {
			code: frappe._dict(actual=flt(lines.get(code)), ly=0.0, plan=None)
			for code in group.definition.amount_codes
		}
		income_statement._totals(cells, group.definition)
	return {code: cell.actual for code, cell in cells.items()}
