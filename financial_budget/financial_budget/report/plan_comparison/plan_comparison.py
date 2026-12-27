"""Plan Comparison: a Plan Version against the ledger, against another version, by month, and how its
figures were built. The user sees the cost centers they may read, in the plan and in the ledger alike."""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, escape_html, flt, formatdate, getdate

from financial_budget.financial_budget import planning
from financial_budget.financial_budget.advanced_statements import readers
from financial_budget.financial_budget.advanced_statements.scope import CostCenterTree
from financial_budget.financial_budget.budget_reader import get_account_tree
from financial_budget.financial_budget.budget_variance import precision, rollup

LINE = "Plan Line Item"
BUILT = (
	("closed", "Closed Months"),
	("baseline", "Baseline"),
	("excluded", "One-Time Amounts"),
	("quantity_effect", "Quantity Effect"),
	("price_effect", "Price Effect"),
	("rule_effect", "Other Assumptions"),
	("system_amount", "Before Adjustments"),
	("adjustment", "Management Adjustment"),
	("amount", "Plan"),
)


def execute(filters=None):
	report = Report(frappe._dict(filters or {}))
	return report.columns(), report.rows(), report.message()


class Report:
	def __init__(self, filters):
		self.filters, self.view = filters, filters.view or "Plan and Actual"
		if not filters.plan_version:
			frappe.throw(_("Choose a plan version"))
		self.plan = self.version(filters.plan_version)
		self.company = self.plan.company
		self.other = None
		if self.view == "Compare Versions":
			if not filters.compare_with:
				frappe.throw(_("Choose the version to compare with"))
			self.other = self.version(filters.compare_with)
			if (self.other.company, self.other.fiscal_year) != (self.company, self.plan.fiscal_year):
				frappe.throw(_("Both versions must be of one company and one fiscal year"))
		self.by_center = filters.group_by == "Cost Centers"
		self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
		self.digits = precision()
		self.accounts = get_account_tree(self.company, planning.ROOTS)
		self.set_scope()
		self.set_period()
		self.fields = self.read()

	def version(self, name):
		row = frappe.db.get_value(
			"Plan Version",
			name,
			[
				"name",
				"company",
				"fiscal_year",
				"plan_type",
				"scenario",
				"revision",
				"status",
				"cutoff_date",
				"versions",
			],
			as_dict=True,
		)
		if not row:
			frappe.throw(_("Plan Version {0} does not exist").format(name))
		frappe.has_permission("Company", "read", doc=row.company, throw=True)
		return row

	def set_scope(self):
		"""None = the whole company; otherwise the cost centers this run may and should read."""
		other_limits = readers.restricted_scope(
			allowed=("Company", "Cost Center"), doctypes=("GL Entry", LINE)
		)
		if other_limits:
			frappe.throw(
				_("Your access is limited by {0}, which this report cannot apply to a plan.").format(
					", ".join(_(d) for d in other_limits)
				),
				frappe.PermissionError,
			)
		self.tree = CostCenterTree(self.company)
		allowed = readers.restricted_cost_centers(self.company, sources=("GL Entry", LINE))
		asked = self.filters.cost_center
		if isinstance(asked, str):
			asked = frappe.parse_json(asked) if asked.startswith("[") else [asked]
		self.centers = allowed
		if asked:
			unknown = [c for c in asked if c not in self.tree.nodes]
			if unknown:
				frappe.throw(_("Cost Center {0} does not belong to {1}.").format(unknown[0], self.company))
			chosen = set().union(*(self.tree.subtree(c) for c in asked))
			self.centers = chosen if allowed is None else chosen & allowed
		if self.centers is not None and not self.centers:
			frappe.throw(_("You do not have access to any of these cost centers."), frappe.PermissionError)

	def set_period(self):
		"""Whole months only: a plan has no days. Blank: from the start of the year to the last month over."""
		months = planning.months_of(frappe.get_cached_doc("Fiscal Year", self.plan.fiscal_year))
		over = [end for _start, end in months if end < getdate()]
		start = getdate(self.filters.from_date or months[0][0])
		end = getdate(
			self.filters.to_date or (over[-1] if over and self.view == "Plan and Actual" else months[-1][1])
		)
		self.months = [m for m in months if m[1] >= start and m[0] <= end]
		if not self.months:
			frappe.throw(_("Choose dates inside fiscal year {0}").format(self.plan.fiscal_year))
		self.start, self.end = self.months[0][0], self.months[-1][1]

	# reading: {field: {(account, cost center): amount}}

	def read(self):
		if self.view == "Months":
			lines = self.lines(self.plan, "from_date, sum(amount) amount", ", from_date")
			return {
				str(start): {(r.account, r.cost_center): r.amount for r in lines if r.from_date == start}
				for start, _end in self.months
			} | {"amount": self.lines_total(lines)}
		if self.view == "How the Plan Was Built":
			names = [f for f, _l in BUILT[1:]]
			lines = self.lines(
				self.plan,
				"sum(if(kind = 'Actual', amount, 0)) closed, " + ", ".join(f"sum({f}) {f}" for f in names),
			)
			return {f: {(r.account, r.cost_center): r[f] for r in lines} for f, _l in BUILT}
		plan = self.lines_total(self.lines(self.plan, "sum(amount) amount"))
		if self.view == "Compare Versions":
			return {"amount": plan, "other": self.lines_total(self.lines(self.other, "sum(amount) amount"))}
		earlier = (
			getdate(add_months(self.start, -12)),
			getdate(add_days(add_months(add_days(self.end, 1), -12), -1)),
		)
		return {
			"last_year": self.actual(*earlier),
			"amount": plan,
			"actual": self.actual(self.start, self.end),
		}

	def lines(self, version, fields, group=""):
		condition, values = "", {"version": version.name, "start": self.start, "end": self.end}
		if self.centers is not None:
			condition, values["centers"] = " and cost_center in %(centers)s", list(self.centers)
		return frappe.db.sql(
			f"""select account, cost_center, {fields} from `tab{LINE}`
			where plan_version = %(version)s and from_date >= %(start)s and to_date <= %(end)s{condition}
			group by account, cost_center{group}""",
			values,
			as_dict=True,
		)

	@staticmethod
	def lines_total(lines):
		out = {}
		for r in lines:
			out[(r.account, r.cost_center)] = out.get((r.account, r.cost_center), 0.0) + r.amount
		return out

	def actual(self, start, end):
		rows = planning.natural(self.accounts, readers.pl_actuals(self.company, start, end))
		return {k: v for k, v in rows.items() if self.centers is None or k[1] in self.centers}

	# rows

	def rows(self):
		return self.center_rows() if self.by_center else self.account_rows()

	def totals(self, key_of, tree):
		"""{field: {node: amount}}, groups included. A node without a figure in a field is absent, not zero."""
		out = {}
		for field, amounts in self.fields.items():
			leaves = {}
			for (account, center), amount in amounts.items():
				node, sign = key_of(account, center)
				cell = leaves.setdefault(node, {field: 0.0})
				cell[field] += sign * flt(amount)
			out[field] = {node: v[field] for node, v in rollup(tree, leaves, [field]).items()}
		return out

	def account_rows(self):
		totals = self.totals(lambda account, center: (account, 1), self.accounts)
		rows, depth = [], {}
		sums = {root: {} for root in planning.ROOTS}
		for root in planning.ROOTS:
			for name, account in self.accounts.items():
				if account.root_type != root:
					continue
				depth[name] = depth.get(account.parent_account, -1) + 1
				values = {f: t[name] for f, t in totals.items() if name in t}
				if not values:
					continue
				if not depth[name]:
					for f, v in values.items():
						sums[root][f] = sums[root].get(f, 0.0) + v
				rows.append(
					self.row(
						values,
						cost=root == "Expense",
						account=name,
						label=name,
						indent=depth[name],
						is_group=account.is_group,
					)
				)
			label = _("Total Income") if root == "Income" else _("Total Expense")
			rows.append(self.row(sums[root], cost=root == "Expense", label=label, bold=1, indent=0))
			rows.append({})
		profit = {
			f: sums["Income"].get(f, 0.0) - sums["Expense"].get(f, 0.0)
			for f in self.fields
			if f in sums["Income"] or f in sums["Expense"]
		}
		rows.append(self.row(profit, label=_("Profit"), bold=1, indent=0))
		return rows

	def center_rows(self):
		"""Profit of each cost center, groups included."""
		nodes = {
			name: frappe._dict(node, parent_account=node.parent_cost_center)
			for name, node in self.tree.nodes.items()
		}
		sign = {name: 1 if a.root_type == "Income" else -1 for name, a in self.accounts.items()}
		totals = self.totals(lambda account, center: (center or None, sign[account]), {**nodes})
		rows = []
		for name, node in nodes.items():
			values = {f: t[name] for f, t in totals.items() if name in t}
			if values:
				rows.append(
					self.row(values, cost_center=name, label=name, indent=node.depth, is_group=node.is_group)
				)
		unassigned = {f: t[None] for f, t in totals.items() if None in t}
		if unassigned:
			rows.append(self.row(unassigned, label=_("No Cost Center"), indent=0))
		whole = {
			f: sum(sign[a] * flt(v) for (a, _c), v in amounts.items())
			for f, amounts in self.fields.items()
			if amounts
		}
		return [*rows, {}, self.row(whole, label=_("Profit"), bold=1, indent=0)]

	def row(self, values, cost=False, **row):
		row.update({f: flt(v, self.digits) for f, v in values.items()}, currency=self.currency)
		if self.view in ("Plan and Actual", "Compare Versions"):
			new, old = ("actual", "amount") if self.view == "Plan and Actual" else ("amount", "other")
			if self.view == "Plan and Actual" and self.start > getdate():
				return row  # nothing to compare yet
			if old in values:
				difference = flt(flt(values.get(new)) - flt(values[old]), self.digits)
				row["difference"] = difference
				row["difference_pct"] = (
					flt(difference / abs(values[old]) * 100, 2) if flt(values[old], self.digits) else None
				)
				if difference:
					row["effect"] = _("Favourable") if (difference > 0) != cost else _("Unfavourable")
			else:
				row["effect"] = _("No Plan")
		return row

	# columns and header

	def columns(self):
		def money(field, label):
			return {
				"fieldname": field,
				"label": label,
				"fieldtype": "Currency",
				"options": "currency",
				"width": 170,
			}

		first = {
			"fieldname": "label",
			"label": _("Cost Center") if self.by_center else _("Account"),
			"fieldtype": "Data",
			"width": 300,
		}
		compared = [
			money("difference", _("Variance") if self.view == "Plan and Actual" else _("Difference")),
			{"fieldname": "difference_pct", "label": _("Variance %"), "fieldtype": "Percent", "width": 100},
			{"fieldname": "effect", "label": _("Effect"), "fieldtype": "Data", "width": 120},
		]
		if self.view == "Months":
			cutoff = getdate(self.plan.cutoff_date)
			return [
				first,
				*(
					money(str(s), formatdate(s, "MMM YYYY") + (" " + _("(Actual)") if e <= cutoff else ""))
					for s, e in self.months
				),
				money("amount", _("Total")),
			]
		if self.view == "How the Plan Was Built":
			return [first, *(money(f, _(label)) for f, label in BUILT)]
		if self.view == "Compare Versions":
			names = [f"{v.scenario} {v.revision}" for v in (self.plan, self.other)]
			return [first, money("other", names[1]), money("amount", names[0]), *compared]
		return [
			first,
			money("last_year", _("Last Year")),
			money("amount", _("Plan")),
			money("actual", _("Actual")),
			*compared,
		]

	def message(self):
		p = self.plan
		parts = [
			_("{0}, revision {1}, {2}. {3} to {4}. Months up to {5} are actual figures.").format(
				f"{p.name}: {p.scenario}",
				p.revision,
				_(p.status),
				formatdate(self.start),
				formatdate(self.end),
				formatdate(p.cutoff_date),
			)
		]
		if p.status != "Approved":
			parts.append(_("This version is not approved."))
		if self.view == "Plan and Actual" and self.start > getdate():
			parts.append(_("The period has not started, so there is nothing to compare yet."))
		elif self.view == "Plan and Actual" and self.end >= getdate():
			parts.append(_("The period is not over, so its actual figures are still growing."))
		if self.by_center:
			parts.append(_("Amounts are profit: income less expense."))
		if self.centers is not None:
			parts.append(_("Only the cost centers chosen or allowed to you are included."))
		if p.versions:
			parts.append(p.versions)
		return "<br>".join(escape_html(part) for part in parts)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_versions(doctype, txt, searchfield, start, page_len, filters):
	"""Versions for the filter. A user limited to a part of the ledger cannot open one, but may choose an
	approved one here: the report then shows them their part."""
	frappe.has_permission(LINE, "read", throw=True)
	if readers.restricted_scope(allowed=("Company", "Cost Center"), doctypes=("GL Entry", LINE)):
		return []  # the report refuses them
	limited = readers.restricted_scope(doctypes=("GL Entry",))
	return frappe.db.sql(
		f"""select name, concat_ws(' · ', company, fiscal_year, scenario, concat('#', revision), status)
		from `tabPlan Version`
		where company in %(companies)s {"and docstatus = 1" if limited else "and docstatus < 2"}
			and (name like %(txt)s or scenario like %(txt)s or fiscal_year like %(txt)s)
		order by modified desc limit %(page_len)s offset %(start)s""",
		{
			"companies": [filters["company"]]
			if filters.get("company") and frappe.has_permission("Company", "read", doc=filters["company"])
			else frappe.get_list("Company", pluck="name") or [""],
			"txt": f"%{txt}%",
			"start": int(start),
			"page_len": int(page_len),
		},
	)
