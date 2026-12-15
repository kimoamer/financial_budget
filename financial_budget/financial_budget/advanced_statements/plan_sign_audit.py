"""Read-only plan sign audit of P&L accounts, for example contra-revenue scholarships.

	bench --site SITE execute \\
		financial_budget.financial_budget.advanced_statements.plan_sign_audit.run \\
		--kwargs '{"company": "...", "fiscal_year": "...", "like": "%Scholarship%"}'

Nothing is written: budgets, mapping and accounts are only read. For each matched account (and its
descendants) it shows what decides the sign of its plan in the Advanced Profit and Loss (Plan Sign
Policy of the mapping rule > Balance Must Be > root type), the budgets as entered with their
parent/child overlap status, the report's actual and plan, and which of the possible causes applies:
  1 budget input sign, 2 mapping sign policy, 3 contra-revenue treatment, 4 sign normalization,
  5 parent/child budget overlap.
"""

import frappe
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta
from financial_budget.financial_budget.advanced_statements.mapping import Mapping
from financial_budget.financial_budget.advanced_statements.sign_policy import DETERMINISTIC, Resolver
from financial_budget.financial_budget.budget_reader import COVERED_BY_PARENT, get_budget_rows

TOLERANCE = 0.005


def run(company, fiscal_year, like="%Scholarship%", accounts=None, month=12, view="YTD"):
	from financial_budget.financial_budget.report.advanced_profit_and_loss.advanced_profit_and_loss import (
		execute,
	)

	frappe.has_permission("Company", "read", doc=company, throw=True)
	m = Mapping(company)
	resolver = Resolver(company, mode=DETERMINISTIC, mapping=m)
	matched = {a for a in accounts or [] if a in m.accounts}
	if like:
		pattern = like.strip("%").lower()
		matched |= {a.name for a in m.accounts.values() if pattern in f"{a.name} {a.account_name}".lower()}
	names = sorted(
		{a.name for a in m.accounts.values() for top in matched if m._covers(m.accounts, top, a.name)},
		key=lambda n: m.accounts[n].lft,
	)
	if not names:
		return {"company": company, "accounts": [], "note": "No account matched."}

	fy = frappe.db.get_value("Fiscal Year", fiscal_year, ["year_start_date", "year_end_date"], as_dict=True)
	raw = frappe.db.sql(
		"""select b.name as budget, b.docstatus, b.cost_center, ba.account, ba.budget_amount
		from `tabBudget` b join `tabBudget Account` ba on ba.parent = b.name
		where b.company = %s and b.fiscal_year = %s and b.budget_against = 'Cost Center'
			and ba.account in %s order by ba.account, b.cost_center""",
		(company, fiscal_year, tuple(names)),
		as_dict=True,
	)
	normalized, _notes = get_budget_rows(
		company,
		"Cost Center",
		fy.year_start_date,
		fy.year_end_date,
		scope=sorted(m.cost_centers),
		overlap="Normalized",
	)
	status = {(r.budget, r.account): r.status for r in normalized if r.budget}

	f = frappe._dict(company=company, fiscal_year=fiscal_year, month=month, view=view, group_by="Combined",
		show_plan=1, show_last_year=1, show_detail=1, allocation_view=ta.ORIGINAL)  # fmt: skip
	_cols, rows, *_ = execute(f)
	definition = m.definition
	details = [r for r in rows if r.get("row_kind") == "detail" and r.get("account") in names]

	out = []
	for name in names:
		a = m.accounts[name]
		res = m.resolve(name)
		policy, conflict = m.explicit_sign(name)
		line = definition.by_code.get(res.code)
		display = line.display if line else 1
		mine = [d for d in details if d["account"] == name]
		# the report shows display * profit contribution: income +, expense -
		actual = sum(flt(d.get("actual")) for d in mine) * display
		sign = resolver.describe(a, actual)
		budgets = [
			{
				"budget": b.budget,
				"docstatus": b.docstatus,
				"cost_center": b.cost_center,
				"amount_as_entered": flt(b.budget_amount),
				"overlap_status": status.get((b.budget, name)) if b.docstatus == 1 else "Not submitted",
			}
			for b in raw
			if b.account == name
		]
		out.append(
			{
				"account": name,
				"is_group": a.is_group,
				"root_type": a.root_type,
				"parent_account": a.parent_account,
				"balance_must_be": a.balance_must_be or None,
				"report_line": res.code,
				"mapping_rule_row": res.rule,
				"plan_sign_policy": policy,
				"plan_sign_policy_conflict": conflict,
				"plan_sign": {
					"advanced_report": "Contra" if sign["deterministic"] else "Natural",
					"decided_by": sign["source"],
					"legacy_reports": "Contra" if sign["legacy"] else "Natural",
				},
				"actual_profit_contribution": actual,
				"budgets": budgets,
				"report_details": [
					{k: d.get(k) for k in ("cost_center", "actual", "plan", "plan_status")} for d in mine
				],
				"causes": causes(a, policy, conflict, sign, actual, budgets),
			}
		)
	codes = {x["report_line"] for x in out}
	lines = [
		{
			"line": r.get("line_code"),
			"plan": r.get("plan"),
			"actual": r.get("actual"),
			"plan_status": r.get("plan_status"),
			"display_sign": definition.by_code[r["line_code"]].display_sign,
			"formula": definition.by_code[r["line_code"]].formula,
		}
		for r in rows
		if r.get("row_kind") != "detail"
		and r.get("line_code") in definition.by_code
		and (
			r["line_code"] in codes
			or codes & set((definition.by_code[r["line_code"]].formula or "").replace("+", " ").split())
		)
	]
	return {
		"company": company,
		"fiscal_year": fiscal_year,
		"template": definition.name,
		"lines": lines,
		"accounts": out,
	}


def causes(account, policy, conflict, sign, actual, budgets):
	natural = "Credit" if account.root_type == "Income" else "Debit"
	found = []
	submitted = [b for b in budgets if b["docstatus"] == 1]
	if any(b["amount_as_entered"] < 0 for b in submitted):
		found.append(
			"1 Budget input sign: a submitted budget is entered negative; ERPNext budgets are positive"
			" amounts and the sign comes from the account and its Plan Sign Policy."
		)
	if conflict:
		found.append(
			"2 Mapping sign policy: equally specific mapping rules set different Plan Sign Policies."
		)
	elif policy == "Natural" and actual < -TOLERANCE:
		found.append(
			"2 Mapping sign policy: the Plan Sign Policy is Natural, but the account carries a"
			f" {'debit' if natural == 'Credit' else 'credit'} (deducting) actual."
		)
	if not sign["deterministic"] and sign["source"] == "Root Type" and actual < -TOLERANCE:
		found.append(
			"3 Contra treatment not configured: no Plan Sign Policy and no Balance Must Be, so its"
			f" positive budget is read as {account.root_type.lower()} by root type while its actual is a"
			" deduction. Set Plan Sign Policy = Contra on the mapping rule of this account."
		)
	if sign["legacy"] != sign["deterministic"]:
		found.append(
			"4 Sign normalization: the legacy policy (standard reports with budget columns) reads"
			f" this plan as {'Contra' if sign['legacy'] else 'Natural'}, the Advanced P&L as"
			f" {'Contra' if sign['deterministic'] else 'Natural'}."
		)
	if any(b["overlap_status"] == COVERED_BY_PARENT for b in submitted):
		found.append(
			"5 Parent/child budget overlap: a budget of this account is already budgeted on a parent"
			" cost center and is not added (Normalized policy)."
		)
	if account.is_group and submitted:
		found.append("5 Parent/child budget overlap: a group account carries a budget.")
	return found or ["No sign issue found for this account."]


def partial_plans(company, fiscal_year, month=12, view="YTD"):
	"""Why lines show Partial Plan: per line, the plan status of its own (account, cost center) details;
	a total is Partial when any of its parts is not Planned.

		bench --site SITE execute \\
			financial_budget.financial_budget.advanced_statements.plan_sign_audit.partial_plans \\
			--kwargs '{"company": "...", "fiscal_year": "..."}'
	"""
	from financial_budget.financial_budget.report.advanced_profit_and_loss.advanced_profit_and_loss import (
		execute,
	)

	frappe.has_permission("Company", "read", doc=company, throw=True)
	f = frappe._dict(company=company, fiscal_year=fiscal_year, month=month, view=view, group_by="Combined",
		show_plan=1, show_detail=1, allocation_view=ta.ORIGINAL)  # fmt: skip
	rows = execute(f)[1]
	definition = Mapping(company).definition
	out, line = {}, None
	for r in rows:
		if r.get("row_kind") == "disclosure":
			continue
		if r.get("row_kind") != "detail":
			line = r.get("line_code")
			if r.get("plan_status") not in (None, "Planned"):
				d = definition.by_code.get(line)
				out[line] = {
					"plan_status": r.get("plan_status"),
					"formula": d.formula if d else None,
					"details": {},
				}
		elif line in out:
			key = r.get("plan_status") or "Planned"
			out[line]["details"].setdefault(key, []).append(
				{k: r.get(k) for k in ("account", "cost_center", "actual", "plan")}
			)
	return out
