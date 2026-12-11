"""Advanced P&L: template lines from detailed actual (account + cost center), plan and last year.

Every amount is a profit contribution until display: actual = credit - debit, plan = signed budget.
The same current mapping is applied to Actual, Plan and Last Year.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from financial_budget.financial_budget.advanced_statements import readers, templates
from financial_budget.financial_budget.advanced_statements.mapping import CONFLICT, MAPPED, Mapping
from financial_budget.financial_budget.advanced_statements.sign_policy import Resolver, signed_plan
from financial_budget.financial_budget.budget_periods import allocate, fiscal_year_months
from financial_budget.financial_budget.budget_reader import COVERED_BY_PARENT, get_budget_rows

TOLERANCE = 0.005
PLANNED, PARTIAL, NO_PLAN = "Planned", "Partial Plan", "No Plan"


def period_range(fiscal_year, month_index, view):
	"""(from, to, months) of fiscal month `month_index` (1-based): that month, or YTD to it."""
	fy = frappe.get_cached_doc("Fiscal Year", fiscal_year)
	months = fiscal_year_months(fy.year_start_date, fy.year_end_date)
	if not 1 <= month_index <= len(months):
		frappe.throw(_("Fiscal year {0} has {1} months").format(fiscal_year, len(months)))
	start = months[0][0] if view == "YTD" else months[month_index - 1][0]
	return start, months[month_index - 1][1], months


def build(filters):
	f = frappe._dict(filters)
	company = f.company
	limited = readers.restricted_scope(allowed=("Company", "Cost Center"))
	if limited:
		frappe.throw(
			_(
				"The Advanced P&L can only be limited by Company and Cost Center; your access is also limited by {0}."
			).format(", ".join(_(d) for d in limited)),
			frappe.PermissionError,
		)
	if f.get("presentation_currency") and f.presentation_currency != frappe.get_cached_value(
		"Company", company, "default_currency"
	):
		frappe.throw(_("Advanced P&L is in company currency only (v1)."))
	month_index = int(f.get("month") or 1)
	view = f.get("view") or "YTD"
	from_date, to_date, months = period_range(f.fiscal_year, month_index, view)
	mapping = Mapping(company)
	resolver = Resolver(company, mode="Deterministic", mapping=mapping)
	src_filters = frappe._dict(
		cost_center=f.get("cost_center"),
		finance_book=f.get("finance_book"),
		include_default_book_entries=f.get("include_default_book_entries"),
	)
	notes, ctx = (
		[],
		frappe._dict(
			company=company,
			from_date=from_date,
			to_date=to_date,
			view=view,
			fiscal_year=f.fiscal_year,
			mapping_hash=mapping.hash or _("no mapping"),
			sign_mode=resolver.mode,
		),
	)

	actual = readers.pl_actuals(company, from_date, to_date, src_filters)

	ly = None
	ly_range = None
	if f.get("show_last_year"):
		prev = readers.previous_fiscal_year(company, f.fiscal_year)
		if not prev:
			notes.append(_("Last Year: no previous fiscal year for {0}.").format(company))
		else:
			prev_months = fiscal_year_months(prev.year_start_date, prev.year_end_date)
			if month_index > len(prev_months):
				notes.append(
					_("Last Year: the previous fiscal year has only {0} months; not comparable.").format(
						len(prev_months)
					)
				)
			else:
				if len(prev_months) != len(months):
					notes.append(
						_(
							"Last Year: fiscal years have different lengths ({0} vs {1} months); compared by fiscal month."
						).format(len(prev_months), len(months))
					)
				ly_range = (
					prev_months[0][0] if view == "YTD" else prev_months[month_index - 1][0],
					prev_months[month_index - 1][1],
				)
				ly = readers.pl_actuals(company, ly_range[0], ly_range[1], src_filters)

	plan, plan_flags = None, {}
	if f.get("show_plan", 1):
		by_account = {}
		for (account, _cc), amount in actual.items():
			by_account[account] = by_account.get(account, 0.0) + amount
		plan, plan_flags = _plan(company, from_date, to_date, f, mapping, resolver, notes, by_account)

	lines = {code: _blank() for code, *_r in templates.PL_ROWS}
	details = {}
	unclassified = {"actual": 0.0, "plan": 0.0, "ly": 0.0, "conflict": 0.0}
	review_accounts = set()

	def put(key_account, cc, field, amount, res=None):
		res = res or mapping.resolve(key_account, cc)
		line = lines[res.code]
		line[field] = flt(line[field]) + amount
		d = details.setdefault(
			(res.code, key_account, cc),
			_blank(account=key_account, cost_center=cc, status=res.status, **mapping.describe(res)),
		)
		d[field] = flt(d[field]) + amount
		if res.status != MAPPED and abs(amount) > TOLERANCE:
			unclassified[field] += abs(amount)
			if res.status == CONFLICT:
				unclassified["conflict"] += abs(amount)

	for (account, cc), amount in actual.items():
		put(account, cc, "actual", amount)
	for (account, cc), amount in (ly or {}).items():
		put(account, cc, "ly", amount)
	if plan is not None:
		for (account, cc, code, unallocated), amount in plan.items():
			res = mapping.resolve(account, cc)
			if code != res.code:
				res = frappe._dict(res, code=code, status="Unallocated Plan")
			put(account, cc, "plan", amount, res)
			if unallocated:
				lines[code]["unallocated_plan"] = flt(lines[code].get("unallocated_plan")) + amount
		review_accounts = {a for a, flag in plan_flags.items() if flag == "Needs Sign Review"}

	_line_plan_status(lines, details, plan, plan_flags, mapping)
	_totals(lines)
	margins_open = unclassified["actual"] > TOLERANCE or unclassified["plan"] > TOLERANCE

	check = None
	if f.get("check_native", 1):
		check = _native_check(company, from_date, to_date, src_filters, actual)

	rows = _rows(lines, details, f, margins_open, plan is not None, ly is not None)
	for r in rows:
		if r.row_kind == "detail":
			r.from_date, r.to_date = str(from_date), str(to_date)
	summary = _summary(ctx, check, unclassified, review_accounts, plan, plan_flags, margins_open, ly_range)
	return rows, summary, notes, ctx


def _blank(**kw):
	return frappe._dict(actual=0.0, plan=None, ly=0.0, **kw)


SEVERITY = ("Needs Sign Review", COVERED_BY_PARENT, "Unallocated Plan (no unique line)", PLANNED)


def _flag(flags, account, value):
	current = flags.get(account)
	if current is None or SEVERITY.index(value) < SEVERITY.index(current):
		flags[account] = value


def _plan(company, from_date, to_date, f, mapping, resolver, notes, actual_by_account):
	"""{(account, budget cc, line code, is_unallocated): signed plan} and per-account flags."""
	scope = None
	if f.get("cost_center"):
		from erpnext.accounts.report.financial_statements import get_cost_centers_with_children

		scope = set(get_cost_centers_with_children(f.cost_center))
	allowed = readers.restricted_cost_centers(company)
	if allowed is not None:
		scope = allowed if scope is None else scope & allowed
	rows, reader_notes = get_budget_rows(
		company,
		"Cost Center",
		from_date,
		to_date,
		scope=sorted(scope) if scope is not None else None,
		overlap="Normalized",
	)
	notes.extend(reader_notes)
	out, flags = {}, {}
	cc_groups = set(frappe.get_all("Cost Center", filters={"company": company, "is_group": 1}, pluck="name"))
	for r in rows:
		acc = mapping.accounts.get(r.account)
		if not acc or acc.root_type not in ("Income", "Expense"):
			continue
		if r.status == COVERED_BY_PARENT:
			_flag(flags, r.account, COVERED_BY_PARENT)
			continue
		amount = allocate(r.segments, from_date, to_date)
		_explicit, conflict = mapping.explicit_sign(r.account)
		info = resolver.describe(acc)
		contra = info["deterministic"]
		negative_actual = (
			info["source"] == "Root Type"
			and flt(actual_by_account.get(r.account)) * (1 if acc.root_type == "Income" else -1) < -TOLERANCE
		)
		if conflict or flt(r.budget_amount) < 0 or negative_actual:
			# unresolved candidate: the accountant sets an explicit Plan Sign Policy; never inferred
			_flag(flags, r.account, "Needs Sign Review")
		value = signed_plan(amount, acc, contra)
		code = mapping.resolve(r.account, r.dimension).code
		unallocated = False
		if r.dimension in cc_groups:
			split = mapping.has_split_below(r.account, r.dimension)
			if split:
				code = templates.UNCLASSIFIED[acc.root_type]
				_flag(flags, r.account, "Unallocated Plan (no unique line)")
			unallocated = True
		key = (r.account, r.dimension, code, unallocated)
		out[key] = out.get(key, 0.0) + value
		_flag(flags, r.account, PLANNED)
	return out, flags


def _line_plan_status(lines, details, plan, flags, mapping):
	if plan is None:
		for line in lines.values():
			line.plan_status = None
		return
	for (code, account, _cc), d in details.items():
		line = lines[code]
		flag = flags.get(account)
		if flag is None and (abs(flt(d.actual)) > TOLERANCE or abs(flt(d.ly)) > TOLERANCE):
			flag = NO_PLAN
		d.plan_status = flag
		if flag:
			line.setdefault("flags", set()).add(flag)
	for line in lines.values():
		got = line.get("flags") or set()
		if line.plan is None:
			line.plan_status = (COVERED_BY_PARENT if COVERED_BY_PARENT in got else NO_PLAN) if got else None
		elif got - {PLANNED}:
			line.plan_status = sorted(got - {PLANNED})[0] if len(got - {PLANNED}) == 1 else PARTIAL
		else:
			line.plan_status = PLANNED


def _totals(lines):
	for code, parts in templates.PL_TOTALS.items():
		t = lines[code]
		for field in ("actual", "ly", "plan"):
			values = [lines[p][field] for p in parts]
			if field == "plan":
				known = [v for v in values if v is not None]
				t[field] = sum(known) if known else None
				t.plan_status = (
					PLANNED
					if known and all(lines[p].get("plan_status") in (PLANNED, None) for p in parts)
					else (PARTIAL if known else NO_PLAN)
				)
				for p in parts:
					lines[p].setdefault("plan_status", None)
			else:
				t[field] = sum(flt(v) for v in values)


def _variance(actual, plan, display):
	if plan is None:
		return None, None, None
	diff = flt(actual) - flt(plan)
	pct = diff / abs(flt(plan)) * 100 if abs(flt(plan)) > TOLERANCE else None
	favourable = None
	if abs(diff) > TOLERANCE:
		# shown values: for a cost line (display -1) a larger shown actual is unfavourable
		favourable = (diff > 0) if display > 0 else (diff < 0)
	return diff, pct, favourable


def _rows(lines, details, f, margins_open, has_plan, has_ly):
	ratio = {num: (text, den) for text, num, den in templates.PL_RATIOS}
	out = []
	for code, label_text, kind, display, _roots in templates.PL_ROWS:
		line = lines[code]
		actual, ly = display * flt(line.actual), display * flt(line.ly)
		plan = None if line.plan is None else display * flt(line.plan)
		diff, pct, fav = _variance(actual, plan, display)
		row = frappe._dict(
			line=_(label_text),
			line_code=code,
			row_kind=kind,
			indent=0 if kind == "total" else 1,
			bold=1 if kind == "total" else 0,
			plan=plan if has_plan else None,
			actual=actual,
			variance=diff if has_plan else None,
			variance_pct=pct if has_plan else None,
			favourable=(_("Favourable") if fav else _("Unfavourable"))
			if fav is not None and has_plan
			else None,
			last_year=ly if has_ly else None,
			plan_status=line.get("plan_status") if has_plan else None,
			status=_("Not verified: unclassified amounts")
			if code in templates.PL_MARGINS and margins_open
			else None,
		)
		if code in ratio:
			text, den = ratio[code]
			dline = lines[den]
			row.ratio_base = _(text)
			row.actual_pct = _pct(display * flt(line.actual), flt(dline.actual))
			row.plan_pct = (
				_pct(display * flt(line.plan), flt(dline.plan))
				if line.plan is not None and dline.plan is not None
				else None
			)
			row.ly_pct = _pct(display * flt(line.ly), flt(dline.ly)) if has_ly else None
		if kind == "unclassified" and not any(
			abs(flt(line.get(k) or 0)) > TOLERANCE for k in ("actual", "plan", "ly")
		):
			continue
		out.append(row)
		if line.get("unallocated_plan"):
			out.append(
				frappe._dict(
					line=_("of which Unallocated Plan (parent cost center budget)"),
					line_code=code,
					row_kind="disclosure",
					indent=2,
					plan=display * flt(line.unallocated_plan),
					status=_("Included above"),
				)
			)
		if f.get("show_detail") and kind != "total":
			for (dcode, account, cc), d in sorted(details.items(), key=lambda x: (x[0][1], x[0][2] or "")):
				if dcode != code:
					continue
				dplan = None if d.plan is None else display * flt(d.plan)
				dact = display * flt(d.actual)
				ddiff, dpct, dfav = _variance(dact, dplan, display)
				out.append(
					frappe._dict(
						line=account + (f" / {cc}" if cc else ""),
						line_code=code,
						row_kind="detail",
						indent=2,
						account=account,
						cost_center=cc,
						plan=dplan,
						actual=dact,
						variance=ddiff,
						variance_pct=dpct,
						favourable=(_("Favourable") if dfav else _("Unfavourable"))
						if dfav is not None
						else None,
						last_year=display * flt(d.ly) if has_ly else None,
						plan_status=d.get("plan_status"),
						status=d.status if d.status != MAPPED else None,
						mapping_rule=d.mapping_rule,
						shadowed_rules=d.shadowed_rules,
					)
				)
	return out


def _pct(num, den):
	return flt(num) / den * 100 if abs(flt(den)) > TOLERANCE else None


def _native_check(company, from_date, to_date, src_filters, actual):
	native = readers.native_pl(company, from_date, to_date, src_filters)
	mine = {}
	for (account, _cc), amount in actual.items():
		mine[account] = mine.get(account, 0.0) + amount
	if native is None:
		ok = all(abs(v) <= TOLERANCE for v in mine.values())
		return frappe._dict(
			ok=ok, mismatches=[] if ok else list(mine), native_net=0.0, detail_net=sum(mine.values())
		)
	mismatches = [
		a
		for a in set(native.leaves) | set(mine)
		if abs(flt(native.leaves.get(a)) - flt(mine.get(a))) > TOLERANCE
	]
	detail_net = sum(mine.values())
	ok = not mismatches and (native.net is None or abs(flt(native.net) - detail_net) <= TOLERANCE)
	return frappe._dict(ok=ok, mismatches=sorted(mismatches), native_net=native.net, detail_net=detail_net)


def _summary(ctx, check, unclassified, review_accounts, plan, plan_flags, margins_open, ly_range):
	out = frappe._dict(ctx)
	if check:
		out.actual_match = "Matched" if check.ok else "Mismatch"
		out.native_net = check.native_net
		out.detail_net = check.detail_net
		out.mismatched_accounts = check.mismatches[:20]
	out.classification = "Complete" if not margins_open else "Incomplete"
	out.unclassified_actual = unclassified["actual"]
	out.unclassified_plan = unclassified["plan"]
	out.conflict_amount = unclassified["conflict"]
	if plan is None:
		out.plan_coverage = "Not requested"
	else:
		flags = set(plan_flags.values())
		out.plan_coverage = "Complete" if flags <= {PLANNED} else "Incomplete"
		out.plan_flags = sorted(flags - {PLANNED})
		out.sign_review_accounts = sorted(review_accounts)
	out.last_year_range = [str(d) for d in ly_range] if ly_range else None
	return out
