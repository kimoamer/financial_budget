"""Advanced P&L: template lines from detailed actual (account + cost center), plan and last year.

The lines, formulas and ratios come from the company's Financial Statement Template (statement_template);
the engine itself has no fixed line.

Every amount is a profit contribution until display: actual = credit - debit, plan = signed budget.
The same current mapping is applied to Actual, Plan and Last Year.
"""

import frappe
from frappe import _
from frappe.utils import add_days, add_years, cint, date_diff, flt, formatdate, getdate

from financial_budget.financial_budget.advanced_statements import readers, scope
from financial_budget.financial_budget.advanced_statements import reporting_view as rv
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta
from financial_budget.financial_budget.advanced_statements.mapping import (
	CONFLICT,
	MAPPED,
	Mapping,
	get_mapping_doc,
)
from financial_budget.financial_budget.advanced_statements.sign_policy import (
	SOURCES,
	Resolver,
	company_modes,
	signed_plan,
)
from financial_budget.financial_budget.budget_periods import allocate, fiscal_year_months
from financial_budget.financial_budget.budget_reader import (
	COVERED_BY_PARENT,
	get_budget_rows,
	get_fiscal_years,
)

TOLERANCE = 0.005
MONTH_RANGE = "Month Range"  # from_month to month
PLANNED, PARTIAL, NO_PLAN = "Planned", "Partial Plan", "No Plan"


def first_month(month_index, view, from_month=None):
	"""The fiscal month (1-based) the amounts start in, for a report up to `month_index`."""
	if view != MONTH_RANGE:
		return 1 if view == "YTD" else month_index
	from_month = cint(from_month)
	if not 1 <= from_month <= month_index:
		frappe.throw(_("From Fiscal Month must be between 1 and {0}").format(month_index))
	return from_month


def period_range(fiscal_year, month_index, first=1):
	"""(from, to, months) of fiscal months `first` to `month_index` (1-based)."""
	fy = frappe.get_cached_doc("Fiscal Year", fiscal_year)
	months = fiscal_year_months(fy.year_start_date, fy.year_end_date)
	if not 1 <= month_index <= len(months):
		frappe.throw(_("Fiscal year {0} has {1} months").format(fiscal_year, len(months)))
	return months[first - 1][0], months[month_index - 1][1], months


def report_dates(f, company):
	"""(from_date, to_date, fiscal months, fiscal year) of the report.

	From Date and To Date are inclusive and never widened to whole months; they must lie in one fiscal
	year of `company`. Without them, the filters of before: Fiscal Year, Up to Fiscal Month and YTD /
	Month / Month Range, as whole fiscal months (saved reports, links, Group Statement)."""
	if not f.get("from_date"):
		if not f.get("fiscal_year"):
			frappe.throw(_("Select From Date and To Date."))
		month_index = int(f.get("month") or 1)
		first = first_month(month_index, f.get("view") or "YTD", f.get("from_month"))
		return (*period_range(f.fiscal_year, month_index, first), f.fiscal_year)
	if not f.get("to_date"):
		frappe.throw(_("Select To Date."))
	from_date, to_date = getdate(f.from_date), getdate(f.to_date)
	if from_date > to_date:
		frappe.throw(_("From Date {0} is after To Date {1}.").format(from_date, to_date))
	years = get_fiscal_years(company, from_date, to_date)
	if len(years) > 1:
		frappe.throw(
			_(
				"{0} to {1} covers several fiscal years ({2}); the report compares Plan and Last Year within one fiscal year. Run each fiscal year on its own."
			).format(from_date, to_date, ", ".join(y.name for y in years)),
			title=_("Several fiscal years"),
		)
	if not years or not getdate(years[0].year_start_date) <= from_date <= to_date <= getdate(
		years[0].year_end_date
	):
		frappe.throw(_("{0} has no fiscal year covering {1} to {2}.").format(company, from_date, to_date))
	fy = years[0]
	return from_date, to_date, fiscal_year_months(fy.year_start_date, fy.year_end_date), fy.name


PERIOD = "Period"  # Columns By of before: now Combined with a Periodicity
DIMENSIONS = ("Combined", "Company", "Business Unit", "Cost Center", PERIOD, rv.CONFIGURED)
TOTAL_PERIOD = "Total Period"
PERIODICITY = {TOTAL_PERIOD: None, "Monthly": 1, "Quarterly": 3, "Yearly": 12}


def build(filters):
	"""(rows, summary, notes, ctx, groups). groups: [(key, label)] of the column breakdown, [] = Combined."""
	f = frappe._dict(filters)
	limited = readers.restricted_scope(allowed=("Company", "Cost Center"))
	if limited:
		frappe.throw(
			_(
				"The Advanced P&L can only be limited by Company and Cost Center; your access is also limited by {0}."
			).format(", ".join(_(d) for d in limited)),
			frappe.PermissionError,
		)
	view_mode = f.get("reporting_view")
	published = as_published(f) if f.get("plan_release") else None
	kept = published and published.mapping  # None too for a release from before its statement was kept
	if view_mode:  # Default View / Full Scope: the scope comes from the mapping or the whole company
		f = rv.effective_filters(
			f, kept.doc if kept else get_mapping_doc(f.company) if f.get("company") else None
		)
	if published:
		f.allocation_view = ta.ORIGINAL
	slices = scope.resolve(f)
	if published and [s.company for s in slices] != [published.company]:
		frappe.throw(_("{0} is a release of {1} only").format(f.plan_release, published.company))
	view_notes = rv.narrow(slices, f)
	for s in slices:  # GL is read directly (and by ERPNext's P&L for the check): company-level access
		reason = readers.source_restriction("GL Entry", s.company, handled=("Cost Center",))
		if reason:
			frappe.throw(_("{0}: {1}.").format(s.company, reason), frappe.PermissionError)
	currency = slices[0].currency
	if f.get("presentation_currency") and f.presentation_currency != currency:
		frappe.throw(_("Advanced P&L is in company currency only (v1)."))
	dimension = f.get("group_by") or "Combined"
	if dimension not in DIMENSIONS:
		frappe.throw(_("Unknown view {0}").format(dimension))
	periodicity = f.get("periodicity") or TOTAL_PERIOD
	if dimension == PERIOD:
		dimension, periodicity = "Combined", periodicity if periodicity != TOTAL_PERIOD else "Monthly"
	elif not f.get("from_date"):  # month filters of before: Periodicity applied to the Period view only
		periodicity = TOTAL_PERIOD
	periodic = periodicity != TOTAL_PERIOD
	# a column per group and period; Combined has the periods alone
	timed = periodic and dimension != "Combined"
	from_date, to_date, months, fiscal_year = report_dates(f, slices[0].company)
	one_month = _month_of(from_date, months) == _month_of(to_date, months)
	notes = [n for s in slices for n in s.notes] + view_notes
	labels = {}  # group key -> (sort key, text)
	columns = rv.for_report(slices, dimension, labels, notes, kept.doc if kept else None)
	fy_differs = len(slices) > 1 and scope.check_fiscal_years(
		slices, fiscal_year, "Month" if one_month else "Range", from_date, notes
	)
	src_filters = frappe._dict(
		finance_book=f.get("finance_book"),
		include_default_book_entries=f.get("include_default_book_entries"),
	)
	buckets = _buckets(months, from_date, to_date, periodicity)
	ly_of = _ly_dates(slices[0].company, fiscal_year, months, to_date, fy_differs, notes)
	ly_range = (ly_of(from_date), ly_of(to_date, True)) if ly_of else None
	ranges = {"actual": [(b.from_date, b.to_date) for b in buckets]}
	ranges["ly"] = [(ly_of(a), ly_of(b, True)) for a, b in ranges["actual"]] if ly_of else []
	definition = kept.definition if kept else _definition(slices)

	def in_period(key, bucket):
		"""Column of group `key` in period `bucket`: groups in their order, each with its periods."""
		out = (key, bucket)
		if out not in labels:
			order, text = labels[key]
			labels[out] = ((order, bucket), f"{text} · {buckets[bucket].label}")
		return out

	books = Books(definition)  # group key -> Book; None = the combined total
	for key in list(labels):  # configured columns are shown even without amounts, in their order
		for b in range(len(buckets)) if timed else (None,):
			books.book(in_period(key, b) if timed else key)
	ctx_mapping, ctx_sign, checks, windows = [], [], [], {}
	signed_by = set()  # what decided the sign of the budgets that were read
	review_accounts, plan_flags, reference_flags = set(), {}, {}
	show_plan = f.get("show_plan")
	if show_plan:  # Budget is read directly: every company of the scope must be fully readable
		reasons = [
			r for s in slices if (r := readers.source_restriction("Budget", s.company, ("Cost Center",)))
		]
		if reasons:
			show_plan = None
			notes.append(_("Plan is hidden: {0}.").format("; ".join(sorted(set(reasons)))))
	released = _released_rows(f, ranges["actual"], notes) if published and show_plan else None
	for order, s in enumerate(slices):
		mapping = kept or Mapping(s.company, definition=definition)
		resolver = Resolver(s.company, mode="Deterministic", mapping=mapping)
		ctx_mapping.append((s.company, mapping.hash or _("no mapping")))
		ctx_sign.append((s.company, company_modes(s.company).sign))
		base = _grouper(
			PERIOD if periodic and dimension == "Combined" else dimension,
			s,
			order,
			len(slices) > 1,
			int(f.get("cc_level") or 0),
			labels,
			buckets,
			columns,
		)
		group = (lambda cc, b, base=base: in_period(base(cc, b), b)) if timed else base

		# temporary allocation (reporting only): shares are made before the scope is applied, so a
		# selected target gets its share of a shared cost center, never all of it
		read = [(from_date, to_date), *([ly_range] if ly_range else [])]
		a = ta.prepare(s, f.get("allocation_view"), notes, mapping, read)
		posted = readers.pl_actuals(s.company, from_date, to_date, src_filters, by_date=periodic or bool(a))
		source = {}
		if a:
			actual, source = ta.allocate_rows(posted, a, periodic, "actual")
			actual = _in_scope(actual, s)
		else:
			actual = _in_scope(posted, s)
		ly, ly_posted = None, {}
		if ly_range:
			ly = ly_posted = readers.pl_actuals(
				s.company, *ly_range, src_filters, by_date=periodic or bool(a)
			)
			if a:
				ly, ly_source = ta.allocate_rows(ly, a, periodic, "ly")
				source.update({("ly", *k): v for k, v in ly_source.items()})
			ly = _in_scope(ly, s)

		def bucket_of(key, field):
			return _bucket(key[2], ranges[field]) if periodic else 0

		def via(key, field):  # (source cost center, %, source amount) of an allocated share
			if not a or not key[-1]:
				return None
			return (*key[-1], source.get(key if field == "actual" else ("ly", *key)))

		by_account = {}
		for key, amount in actual.items():
			by_account[key[0]] = by_account.get(key[0], 0.0) + amount
			_put(
				books,
				group(key[1], bucket_of(key, "actual")),
				mapping,
				key[0],
				key[1],
				"actual",
				amount,
				s,
				via=via(key, "actual"),
			)
		for key, amount in (ly or {}).items():
			_put(
				books,
				group(key[1], bucket_of(key, "ly")),
				mapping,
				key[0],
				key[1],
				"ly",
				amount,
				s,
				via=via(key, "ly"),
			)
		if show_plan:
			plan, flags, plan_source = (
				_released_plan(s, released)
				if published
				else _plan(s, ranges["actual"], mapping, resolver, notes, by_account, a)
			)
			for key, amount in plan.items():
				account, cc, code, unallocated, bucket, share = key
				# a share is classified like in _plan: on its source under the Source basis
				res = mapping.resolve_share(account, cc, share[0] if share else None)
				if code != res.code:  # a published amount keeps the line of its release
					res = frappe._dict(res, code=code, status=res.status if published else "Unallocated Plan")
				_put(
					books,
					group(cc, bucket),
					mapping,
					account,
					cc,
					"plan",
					amount,
					s,
					res,
					unallocated,
					via=(*share, plan_source[key]) if share else None,
				)
			plan_flags.update(flags)
			if not published:
				signed_by |= {
					resolver.describe(mapping.accounts[name])["source"] for name in {k[0] for k in plan}
				}
			review_accounts |= {k[0] for k, flag in flags.items() if flag == "Needs Sign Review"}
		reference = s.get("reference") if columns else None
		if reference:  # Default View: reference columns from the entries as posted, never in the Total
			reference_flags.update(
				_reference(
					books,
					s,
					reference,
					lambda cc, b: in_period(columns.column(cc), b) if timed else columns.column(cc),
					mapping,
					resolver,
					posted,
					ly_posted,
					show_plan,
					ranges["actual"],
					bucket_of,
					released,
				)
			)
		if a:
			notes.extend(ta.note(a, s, currency))
			windows[s.company] = a
		if f.get("check_native"):  # the GL as posted: shares are not entries ERPNext could show
			checks.append(_native_check(s, from_date, to_date, src_filters, _in_scope(posted, s)))

	for key, _b in [k for k in books if k is not None] if timed else ():  # a group shows all its periods
		for b in range(len(buckets)):
			books.book(in_period(key, b))
	books.book(None)
	trees = {s.company: s.tree for s in slices}

	def flag_in(flags):
		def plan_flag(d):
			"""Flag of the detail's own (account, cost center), else of its nearest budgeted ancestor in
			the scope (held there as Unallocated Plan), else the account's budget outside the scope."""
			if d.get("allocated_from"):  # a share has a plan status only from a budget share
				return flags.get((d.account, d.cost_center, d.allocated_from))
			cc, nodes = d.cost_center, trees[d.company].nodes
			while cc:
				if (d.account, cc) in flags:
					return flags[(d.account, cc)]
				cc = nodes[cc].parent_cost_center if cc in nodes else None
			return flags.get((d.account, OUTSIDE))

		return plan_flag

	for key in columns.reference if columns else ():
		for b in range(len(buckets)) if timed else (None,):
			books.book(in_period(key, b) if timed else key).reference = True
	for book in books.values():
		flags = reference_flags if book.reference else plan_flags
		_line_plan_status(book.lines, book.details, flag_in(flags) if show_plan else None)
		_totals(book.lines, definition)
		_check_net(book, definition)
	total = books[None]
	margins_open = total.unclassified["actual"] > TOLERANCE or total.unclassified["plan"] > TOLERANCE
	groups = (
		[]
		if dimension == "Combined" and not periodic
		else sorted((k for k in books if k is not None), key=lambda k: labels[k][0])
	)
	rows = _rows(books, groups, f, margins_open, bool(show_plan), ly_range is not None, definition)
	for r in rows:
		if r.row_kind == "detail":
			r.from_date, r.to_date = str(from_date), str(to_date)
			w = None if r.get("reference") else windows.get(r.company)  # reference: entries as posted
			if windows:
				r.amount_type = (
					_("Reference")
					if r.get("reference")
					else _("Allocated")
					if r.get("allocated_from")
					else _("Retained")
					if w and r.cost_center in w.rules
					else _("Direct")
				)
			if w and r.get("allocated_from"):  # the source entries that were split: inside the dates
				r.from_date = str(max(getdate(from_date), w.from_date))
				r.to_date = str(min(getdate(to_date), w.to_date))
			elif w and r.cost_center in w.rules and not ta.targets_of(w, r.account, r.cost_center):
				r.status = "; ".join(x for x in (r.status, _("Retained: outside the allocation scope")) if x)
			elif w and w.actual and r.cost_center in w.rules:  # a source keeps its entries outside them
				kept = ta.retained_ranges(from_date, to_date, w)
				if len(kept) == 1:
					r.from_date, r.to_date = (str(d) for d in kept[0])
				else:  # one General Ledger link cannot leave out the allocated middle (or show nothing)
					r.status = "; ".join(
						x
						for x in (
							r.status,
							_(
								"Drill-down also lists the entries of {0} to {1}, which are allocated to the targets"
							).format(max(getdate(from_date), w.from_date), min(getdate(to_date), w.to_date)),
						)
						if x
					)
	ctx = frappe._dict(
		company=slices[0].company if len(slices) == 1 else ", ".join(s.company for s in slices),
		companies=[s.company for s in slices],
		currency=currency,
		scope=scope.summary(slices),
		combined=len(slices) > 1,
		from_date=from_date,
		to_date=to_date,
		view=periodicity,
		group_by=dimension,
		fiscal_year=fiscal_year,
		mapping_hash=_per_company(ctx_mapping),
		sign_mode=ctx_sign,
		signed_by=[source for source in SOURCES if source in signed_by],
		plan_shown=bool(show_plan),
		plan_release=f.plan_release if published else None,
		allocated=bool(windows),
		allocation_difference=sum(abs(ta.difference(w, k)) for w in windows.values() for k in ta.FIELDS),
		template=f"{definition.name} ({_('version')} {definition.version}, {definition.hash})",
		reporting_view=view_mode,
		allocation_view=f.get("allocation_view") or ta.ORIGINAL,
		total_scope=_("Full Company") if all(s.cost_centers is None for s in slices) else _("Selected Scope"),
		column_labels=[labels[g][1] for g in groups],
	)
	if published:
		ctx.classification_basis = (
			_("As Published by {0}").format(f.plan_release)
			if kept
			else _("Legacy Unverified: {0} is shown with today's classification").format(f.plan_release)
		)
		notes.insert(0, ctx.classification_basis)
		later = sorted({d.account for d in total.details.values() if kept and kept.is_later(d.account)})
		places = sorted(
			{
				d.cost_center
				for d in total.details.values()
				if kept and d.cost_center and d.cost_center not in kept.cost_centers
			}
		)
		if later or places:
			notes.append(
				_("Made after the plan was approved, so unclassified in this view: {0}").format(
					", ".join(later + places)
				)
			)
	if view_mode or columns or published:  # what the columns and the total cover, also in the export
		rows.insert(0, rv.disclosure_row(ctx))
	check = _merge_checks(checks)
	coverage = set(plan_flags.values()) | {d.plan_status for d in total.details.values() if d.plan_status}
	if show_plan:
		planned = {d.company for d in total.details.values() if d.plan is not None}
		for s in slices:
			if s.company not in planned:
				notes.append(
					_("Plan: no budget for {0} in this scope; the plan total is incomplete.").format(
						s.company
					)
				)
	summary = _summary(
		ctx, check, total.unclassified, review_accounts, show_plan, coverage, margins_open, ly_range
	)
	return rows, summary, notes, ctx, [(g, labels[g][1]) for g in groups]


class Books(dict):
	def __init__(self, definition):
		super().__init__()
		self.definition = definition

	def book(self, key):
		if key not in self:
			self[key] = Book(self.definition)
		return self[key]


class Book:
	"""Template lines and account/cost center details of one column group."""

	def __init__(self, definition):
		self.lines = {code: _blank() for code in definition.amount_codes}
		self.details = {}
		self.reference = False  # a reference column: original amounts, outside the total
		self.unclassified = {"actual": 0.0, "plan": 0.0, "ly": 0.0, "conflict": 0.0}


def _put(
	books,
	group_key,
	mapping,
	account,
	cc,
	field,
	amount,
	s,
	res=None,
	unallocated=False,
	via=None,
	total=True,
):
	"""Add one amount to its group and to the combined total: every amount is counted once in each.
	via: (source cost center, percentage, source amount) of a temporary allocation share, which keeps
	its own detail row so it is never shown as an entry posted on `cc`. total False: a reference
	column's amount, kept in its own group only."""
	res = res or mapping.resolve_share(account, cc, via[0] if via else None)
	for key in {None, group_key} if total else {group_key}:
		book = books.book(key)
		line = book.lines[res.code]
		line[field] = flt(line[field]) + amount
		d = book.details.setdefault(
			(res.code, account, cc) + ((via[0],) if via else ()),
			_blank(
				account=account, cost_center=cc, company=s.company, status=res.status, **mapping.describe(res)
			),
		)
		d[field] = flt(d[field]) + amount
		if via:
			d.allocated_from, d.allocation_pct = via[0], via[1]
			d.source_line = mapping.definition.label(mapping.resolve(account, via[0]).code)
			d[f"source_{field}"] = flt(d.get(f"source_{field}")) + flt(via[2])
		if unallocated:
			line["unallocated_plan"] = flt(line.get("unallocated_plan")) + amount
		if res.status != MAPPED and abs(amount) > TOLERANCE:
			book.unclassified[field] += abs(amount)
			if res.status == CONFLICT:
				book.unclassified["conflict"] += abs(amount)


def _reference(
	books,
	s,
	members,
	column,
	mapping,
	resolver,
	posted,
	ly_posted,
	show_plan,
	ranges,
	bucket_of,
	released=None,
):
	"""Reference columns: a copy of their members' own amounts as posted and budgeted, before any
	temporary allocation, in their own groups only (column(cost center, period) -> group key). The
	regular scope, totals, plan flags and checks are computed without it. Returns their plan flags."""
	by_account = {}
	for field, rows in (("actual", posted), ("ly", ly_posted)):
		for key, amount in rows.items():
			account, cc = key[0], key[1]
			if cc not in members:
				continue
			if field == "actual":
				by_account[account] = by_account.get(account, 0.0) + amount
			_put(
				books, column(cc, bucket_of(key, field)), mapping, account, cc, field, amount, s, total=False
			)
	if not show_plan:
		return {}
	part = scope.Slice(s, cost_centers=set(members), unassigned=False)
	plan, flags, _source = (
		_released_plan(part, released)
		if released is not None
		else _plan(part, ranges, mapping, resolver, [], by_account)
	)
	for (account, cc, code, unallocated, bucket, _share), amount in plan.items():
		res = mapping.resolve(account, cc)
		if code != res.code:
			res = frappe._dict(res, code=code, status="Unallocated Plan")
		_put(
			books, column(cc, bucket), mapping, account, cc, "plan", amount, s, res, unallocated, total=False
		)
	return flags


def _in_scope(actual, s):
	return {k: v for k, v in actual.items() if s.includes(k[1])}


def _grouper(dimension, s, order, multi, level, labels, buckets, columns=None):
	"""group(cost_center, bucket) -> column key; labels[key] = (sort key, text)."""
	tree = s.tree
	if columns:  # Configured Columns: a member goes to its column, anything else as Cost Center
		other = _grouper("Cost Center", s, order, multi, 0, labels, buckets)
		return lambda cc, bucket: columns.key(cc) or other(cc, bucket)

	def group(cc, bucket):
		if dimension == "Combined":
			return None
		if dimension == "Period":
			key = ("period", bucket)
			labels.setdefault(key, ((bucket,), buckets[bucket].label))
			return key
		if dimension == "Company":
			key = (s.company,)
			labels.setdefault(key, ((order,), s.company))
			return key
		if not cc:
			key = (s.company, scope.UNASSIGNED)
			text = _("Unassigned Cost Center") + (f" ({s.company})" if multi else "")
			labels.setdefault(key, ((order, 1, 10**12), text))
			return key
		depth = 1 if dimension == "Business Unit" else level
		node = tree.at_level(cc, depth) if depth else cc
		if node is None or (node == cc and tree.nodes[cc].is_group and not depth):
			# posted on a parent above the selected level: shown on its own, never spread to children
			key = (s.company, cc, "direct")
			labels.setdefault(key, ((order, 0, tree.nodes[cc].lft), _("{0} (direct)").format(cc)))
			return key
		key = (s.company, node)
		labels.setdefault(key, ((order, 0, tree.nodes[node].lft), node))
		return key

	return group


def _buckets(months, from_date, to_date, periodicity):
	"""Time columns: fiscal months grouped by `periodicity` (Total Period: one), cut at the report
	dates, so a partial first or last period holds only its own days."""
	if periodicity not in PERIODICITY:
		frappe.throw(_("Unknown periodicity {0}").format(periodicity))
	size = PERIODICITY[periodicity]
	out = []
	for i, (start, end) in enumerate(months):
		lo, hi = max(getdate(start), from_date), min(getdate(end), to_date)
		if lo > hi:
			continue
		n = i // size if size else 0
		if out and out[-1].n == n:
			out[-1].to_date = hi
			out[-1].months.append(i)
		else:
			out.append(frappe._dict(n=n, from_date=lo, to_date=hi, months=[i]))
	for b in out:
		whole = b.from_date == getdate(months[b.months[0]][0]) and b.to_date == getdate(
			months[b.months[-1]][1]
		)
		if whole:
			b.label = b.from_date.strftime("%b %Y") + (
				f" - {b.to_date.strftime('%b %Y')}" if len(b.months) > 1 else ""
			)
		else:  # a cut period says its dates
			b.label = formatdate(b.from_date) + (
				f" - {formatdate(b.to_date)}" if b.to_date != b.from_date else ""
			)
	return out


def _bucket(posting_date, ranges):
	"""Index of the period [(from, to)] holding `posting_date` (current or last year)."""
	day = getdate(posting_date)
	return next((i for i, (lo, hi) in enumerate(ranges) if getdate(lo) <= day <= getdate(hi)), 0)


def _month_of(day, months):
	"""Index of the fiscal month holding `day`."""
	day = getdate(day)
	return next(i for i, (start, end) in enumerate(months) if getdate(start) <= day <= getdate(end))


def _ly_dates(company, fiscal_year, months, to_date, fy_differs, notes):
	"""ly_of(day, end=False): the Last Year date of a report date, or None when not comparable.

	The same day of the same fiscal month of the previous fiscal year; a month end stays a month end,
	so whole months compare with whole months and a cut period with the same days a year earlier."""
	if fy_differs:  # one month only (several are refused): the same calendar dates a year earlier
		return lambda day, end=False: add_years(day, -1)
	prev = readers.previous_fiscal_year(company, fiscal_year)
	if not prev:
		notes.append(_("Last Year: no previous fiscal year for {0}.").format(company))
		return None
	prev_months = fiscal_year_months(prev.year_start_date, prev.year_end_date)
	if _month_of(to_date, months) >= len(prev_months):
		notes.append(
			_("Last Year: the previous fiscal year has only {0} months; not comparable.").format(
				len(prev_months)
			)
		)
		return None
	if len(prev_months) != len(months):
		notes.append(
			_(
				"Last Year: fiscal years have different lengths ({0} vs {1} months); compared by fiscal month."
			).format(len(prev_months), len(months))
		)

	def ly_of(day, end=False):
		i = _month_of(day, months)
		start, stop = (getdate(d) for d in months[i])
		ly_start, ly_stop = (getdate(d) for d in prev_months[i])
		if end and getdate(day) == stop:
			return ly_stop
		return min(add_days(ly_start, date_diff(day, start)), ly_stop)

	return ly_of


def as_published(f):
	"""The release of the filter with the statement it was published with. The whole plan is read, so the reader must be
	one who may see it; a release whose copy or limits are not what was written is refused."""
	from financial_budget.api.classification_v1 import CONFLICT, read_classification

	if not f.get("company"):
		frappe.throw(_("Select a company for the Plan Release."))
	if f.get("allocation_view") == ta.ALLOCATED:
		frappe.throw(_("A plan is published before any temporary allocation. Choose Original Cost Centers."))
	found = read_classification(f.company, f.plan_release)
	if found.status == CONFLICT:
		frappe.throw(
			_("The statement lines kept with {0} are not the ones it was released with").format(
				found.plan_version
			)
		)
	return found


def _released_rows(f, ranges, notes):
	"""The amounts of the release as they were approved, for each range, from the plan and not from the Budgets in
	force."""
	from financial_budget.api.epm_v1 import read_released_plan

	out = []
	for start, end in ranges:
		found = read_released_plan(
			f.company,
			start,
			end,
			f.plan_release,
			finance_book=f.get("finance_book") or None,
			include_default_book_entries=bool(f.get("include_default_book_entries")),
		)
		if found["status"] in ("CONFLICT", "PARTIAL"):
			reasons = [issue["message"] for issue in found["issues"] if issue["severity"] == "ERROR"]
			frappe.throw("<br>".join(reasons), title=_("There is no plan to compare with"))
		notes += [issue["message"] for issue in found["issues"] if issue["message"] not in notes]
		out.append([row for row in found["rows"] if row["layer"] == "POSTING"])
	return out


def _released_plan(s, released):
	"""The same in the shape of _plan, for the cost centers of the slice."""
	out, flags = {}, {}
	for i, rows in enumerate(released):
		for row in rows:
			center = row["original_cost_center"]
			if not s.includes(center):
				continue
			key = (row["account"], center, row["statement_line"], False, i, ())
			out[key] = out.get(key, 0.0) + flt(row["signed_base_amount"])
			_flag(flags, (row["account"], center or OUTSIDE), PLANNED)
	return out, flags, {}


def _definition(slices):
	"""The P&L template every company of the report uses. Rows are joined by line code, so companies
	on different templates (or versions of one) are refused, never merged by code or label. A company
	without a mapping has no rules: its amounts go to the unclassified lines of that template."""
	used = {}
	for s in slices:
		doc = get_mapping_doc(s.company)
		if doc:
			d = st.for_mapping(doc)
			used.setdefault(d.identity, (d, []))[1].append(s.company)
	if len(used) > 1:
		frappe.throw(
			_(
				"Companies use different statement templates and cannot be combined: {0}. Run each company on its own."
			).format(
				"; ".join(f"{d.name} ({_('version')} {d.version}): {', '.join(c)}" for d, c in used.values())
			),
			title=_("Incompatible templates"),
		)
	return next(iter(used.values()))[0] if used else st.legacy()


def _check_net(book, definition):
	"""The final line must equal every amount read (income - expenses): a template can never leave out
	or double an amount. Validation makes this hold; the statement is refused if it ever does not."""
	for field in ("actual", "plan", "ly"):
		read = sum(flt(d[field]) for d in book.details.values())
		shown = flt(book.lines[definition.net][field])
		if abs(shown - read) > TOLERANCE:
			frappe.throw(
				_(
					"{0} ({1}) is {2} but income minus expenses is {3}: template {4} is not reconciled, so the statement is not shown."
				).format(definition.label(definition.net), _(field), shown, read, definition.name),
				title=_("Net result not reconciled"),
			)


def _per_company(pairs):
	values = {v for _c, v in pairs}
	return pairs[0][1] if len(values) == 1 else ", ".join(f"{c}: {v}" for c, v in pairs)


def _merge_checks(checks):
	if not checks or any(c is None for c in checks):  # one company not comparable: no verdict
		return None
	nets = [c.native_net for c in checks]
	return frappe._dict(
		ok=all(c.ok for c in checks),
		mismatches=sorted(m for c in checks for m in c.mismatches),
		native_net=None if any(n is None for n in nets) else sum(nets),
		detail_net=sum(c.detail_net for c in checks),
	)


def _blank(**kw):
	return frappe._dict(actual=0.0, plan=None, ly=0.0, **kw)


SEVERITY = ("Needs Sign Review", COVERED_BY_PARENT, "Unallocated Plan (no unique line)", PLANNED)


OUTSIDE = "__outside_scope__"  # key of a budget held on an ancestor outside the scope


def _flag(flags, key, value):
	current = flags.get(key)
	if current is None or SEVERITY.index(value) < SEVERITY.index(current):
		flags[key] = value


def _plan(s, ranges, mapping, resolver, notes, actual_by_account, a=None):
	"""{(account, cc, line code, is_unallocated, range index, share): signed plan}, flags per
	(account, budget cc) and {key: signed source amount} of the shares: plan coverage is decided per
	cost center, never per account. share = (source cc, %) of a temporary allocation share, else ().

	Budgets are read for the slice's cost centers only (and the user's permitted ones): a budget on a
	parent outside the selection is reported as covered by the parent, never spread to the children."""
	company = s.company
	members = s.cost_centers
	allowed = readers.restricted_cost_centers(company)
	if allowed is not None:
		members = allowed if members is None else members & allowed
	read = members
	if a and a.budget and members is not None:  # a source of an in-scope target is read for its share
		read = members | {
			src
			for src, parts in a.rules.items()
			if any(t in members for targets in parts.values() for t, _pct in targets)
		}
	rows, reader_notes = get_budget_rows(
		company,
		"Cost Center",
		ranges[0][0],
		ranges[-1][1],
		scope=sorted(read) if read is not None else None,
		overlap="Normalized",
	)
	notes.extend(reader_notes)
	out, flags, source = {}, {}, {}
	cc_groups = {n for n, r in s.tree.nodes.items() if r.is_group}
	for r in rows:
		acc = mapping.accounts.get(r.account)
		if not acc or acc.root_type not in ("Income", "Expense"):
			continue
		at = (r.account, r.dimension or OUTSIDE)
		# a source read only for the shares of in-scope targets
		only_shares = members is not None and r.dimension and r.dimension not in members
		if r.status == COVERED_BY_PARENT:
			if not only_shares:
				_flag(flags, at, COVERED_BY_PARENT)
			continue
		_explicit, conflict = mapping.explicit_sign(r.account)
		info = resolver.describe(acc)
		contra = info["deterministic"]
		negative_actual = (
			info["source"] == "Root Type"
			and flt(actual_by_account.get(r.account)) * (1 if acc.root_type == "Income" else -1) < -TOLERANCE
		)
		# unresolved candidate: the accountant sets an explicit Plan Sign Policy; never inferred
		review = conflict or flt(r.budget_amount) < 0 or negative_actual
		receivers = set() if a else {at}  # flag keys of the cost centers this plan is reported on
		code = mapping.resolve(r.account, r.dimension).code
		unallocated = False
		if r.dimension in cc_groups:
			if mapping.has_split_below(r.account, r.dimension):
				code = mapping.unclassified[acc.root_type]
				_flag(flags, at, "Unallocated Plan (no unique line)")
			unallocated = True
		for i, (start, end) in enumerate(ranges):
			if not a:
				key = (r.account, r.dimension, code, unallocated, i, ())
				out[key] = out.get(key, 0.0) + signed_plan(allocate(r.segments, start, end), acc, contra)
				continue
			parts = ta.budget_parts(
				r.segments, start, end, r.account, r.dimension, a, signed_plan(1, acc, contra)
			)
			inside = signed_plan(sum(amount for _cc, amount, share in parts if share), acc, contra)
			for cc, amount, share in parts:
				if members is not None and cc not in members:
					continue  # the share of a target outside the scope, or a source read only for its shares
				res_code = mapping.resolve_share(r.account, cc, share[0]).code if share else code
				key = (r.account, cc, res_code, unallocated, i, share or ())
				out[key] = out.get(key, 0.0) + signed_plan(amount, acc, contra)
				# a share is flagged on its own (account, target, source): never by the source's budget
				receivers.add((r.account, cc, share[0]) if share else at)
				if share:
					source[key] = source.get(key, 0.0) + inside
		for k in receivers:
			if review:
				_flag(flags, k, "Needs Sign Review")
			_flag(flags, k, PLANNED)
	return out, flags, source


def _line_plan_status(lines, details, plan_flag):
	if plan_flag is None:
		for line in lines.values():
			line.plan_status = None
		return
	for (code, *_key), d in details.items():
		line = lines[code]
		flag = plan_flag(d)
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
			other = got - {PLANNED}
			# a plan for some cost centers and none for others is a partial plan, not "No Plan"
			line.plan_status = PARTIAL if len(other) > 1 or other == {NO_PLAN} else next(iter(other))
		else:
			line.plan_status = PLANNED


def _totals(lines, definition):
	for code, parts in definition.totals:  # dependency order: a total after the totals it adds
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


GROUP_MEASURES = (
	"actual",
	"plan",
	"variance",
	"variance_pct",
	"last_year",
	"growth_pct",
	"plan_pct",
	"actual_pct",
)


def _measures(item, display, has_plan, has_ly, base=None):
	"""Shown values of one line or detail: plan, actual, variance, growth and, with `base`, its ratio."""
	actual = display * flt(item.actual)
	ly = display * flt(item.ly) if has_ly else None
	plan = None if item.plan is None or not has_plan else display * flt(item.plan)
	diff, pct, fav = _variance(actual, plan, display)
	out = frappe._dict(
		plan=plan,
		actual=actual,
		variance=diff if has_plan else None,
		variance_pct=pct if has_plan else None,
		favourable=(_("Favourable") if fav else _("Unfavourable")) if fav is not None and has_plan else None,
		last_year=ly,
		growth_pct=(actual - ly) / abs(ly) * 100 if has_ly and abs(flt(ly)) > TOLERANCE else None,
	)
	if base is not None:  # ratios from this group's own totals, never an average of percentages
		out.actual_pct = _pct(actual, base.actual)
		out.plan_pct = _pct(plan, base.plan) if plan is not None and base.plan is not None else None
		out.ly_pct = _pct(ly, base.ly) if has_ly else None
	return out


def _shown(book, definition, code):
	"""Shown actual, plan and last year of a line (display sign applied)."""
	line, display = book.lines[code], definition.by_code[code].display
	return frappe._dict(
		actual=display * flt(line.actual),
		plan=None if line.plan is None else display * flt(line.plan),
		ly=display * flt(line.ly),
	)


def _with_groups(row, books, groups, pick, display, has_plan, has_ly, base_of=None):
	for i, g in enumerate(groups):
		item = pick(books[g])
		if item is None:
			continue
		base = base_of(books[g]) if base_of else None
		m = _measures(item, display, has_plan, has_ly, base)
		for k in GROUP_MEASURES:
			if m.get(k) is not None:
				row[f"g{i}_{k}"] = m[k]
	return row


def _ratio_row(r, books, groups, definition, has_plan, has_ly):
	"""A Ratio line: numerator / denominator of this group's totals, never a sum of percentages."""

	def values(book):
		num = _shown(book, definition, r.numerator_line)
		den = _shown(book, definition, r.denominator_line)
		plan = has_plan and num.plan is not None and den.plan is not None
		return frappe._dict(
			actual_pct=_pct(num.actual, den.actual),
			plan_pct=_pct(num.plan, den.plan) if plan else None,
			ly_pct=_pct(num.ly, den.ly) if has_ly else None,
		)

	row = frappe._dict(
		line=definition.label(r.line_code),
		line_code=r.line_code,
		row_kind=r.kind,
		indent=r.indent,
		bold=1 if r.highlight else 0,
		ratio_base=_(r.ratio_label)
		if r.ratio_label
		else f"{definition.label(r.numerator_line)} / {definition.label(r.denominator_line)}",
		**values(books[None]),
	)
	for i, g in enumerate(groups):
		own = values(books[g])
		for measure in ("plan_pct", "actual_pct"):
			if own[measure] is not None:  # no plan, or a base of zero: no percentage, which is not 0%
				row[f"g{i}_{measure}"] = own[measure]
	return row


def _rows(books, groups, f, margins_open, has_plan, has_ly, definition):
	total = books[None]
	# drill-down: the details of the total, then those of the reference columns on rows of their own
	# (an allocation source can have both), with nothing in the Total columns
	details = [(key, d, True) for key, d in total.details.items()]
	details += [(*x, False) for g in groups if books[g].reference for x in books[g].details.items()]
	out = []
	for r in definition.rows:
		code, kind, display = r.line_code, r.kind, r.display
		if r.line_type == st.HEADING:  # presentation only: a heading never carries an amount
			out.append(
				frappe._dict(
					line=definition.label(code),
					line_code=code,
					row_kind=kind,
					indent=r.indent,
					bold=1 if r.highlight else 0,
				)
			)
			continue
		if r.line_type == st.RATIO:
			out.append(_ratio_row(r, books, groups, definition, has_plan, has_ly))
			continue
		line = total.lines[code]
		den = r.denominator_line

		def base_of(book, den=den):
			return _shown(book, definition, den) if den else None

		m = _measures(line, display, has_plan, has_ly, base_of(total))
		row = frappe._dict(
			line=definition.label(code),
			line_code=code,
			row_kind=kind,
			indent=r.indent,  # a total sums the lines it names, never the rows indented under it
			bold=1 if r.highlight else 0,
			plan_status=line.get("plan_status") if has_plan else None,
			status=_("Not verified: unclassified amounts")
			if code in definition.margins and margins_open
			else None,
			**m,
		)
		if den:
			row.ratio_base = (
				_(r.ratio_label) if r.ratio_label else _("% of {0}").format(definition.label(den))
			)
		if (r.line_type == st.SYSTEM or r.hide_if_zero) and not any(
			abs(flt(b.lines[code].get(k) or 0)) > TOLERANCE
			for b in books.values()
			for k in ("actual", "plan", "ly")
		):
			continue
		if not r.detail_only:  # a Detail Only line still counts in its formulas and shows its details
			out.append(
				_with_groups(
					row,
					books,
					groups,
					lambda b, c=code: b.lines[c],
					display,
					has_plan,
					has_ly,
					base_of if den else None,
				)
			)
		if line.get("unallocated_plan") and not r.detail_only:
			disclosure = frappe._dict(
				line=_("of which Unallocated Plan (parent cost center budget)"),
				line_code=code,
				row_kind="disclosure",
				indent=r.indent + 1,
				plan=display * flt(line.unallocated_plan),
				status=_("Included above"),
			)
			for i, g in enumerate(groups):
				if books[g].lines[code].get("unallocated_plan"):
					disclosure[f"g{i}_plan"] = display * flt(books[g].lines[code].unallocated_plan)
			out.append(disclosure)
		if f.get("show_detail") and kind != "total":
			for key, d, in_total in sorted(details, key=lambda x: (x[0][1], x[0][2] or "", x[0][3:])):
				if key[0] != code:
					continue
				share = (
					_(" (allocated {0}% from {1})").format(flt(d.allocation_pct), d.allocated_from)
					if d.get("allocated_from")
					else ""
				)
				detail = frappe._dict(
					line=d.account + (f" / {d.cost_center}" if d.cost_center else "") + share,
					line_code=code,
					row_kind="detail",
					indent=r.indent + 1,
					account=d.account,
					cost_center=d.cost_center,
					company=d.company,
					plan_status=d.get("plan_status"),
					status=(d.status if d.status != MAPPED else None)
					if in_total
					else _("Reference column: not in the Total"),
					mapping_rule=d.mapping_rule,
					shadowed_rules=d.shadowed_rules,
					**(_measures(d, display, has_plan, has_ly) if in_total else {}),
				)
				if not in_total:
					detail.reference = 1
				if d.get("allocated_from"):  # drill-down of a share: its source and the amount split
					detail.update(
						allocated_from=d.allocated_from,
						allocation_pct=d.allocation_pct,
						source_line=d.source_line,
						source_actual=display * flt(d.get("source_actual")),
						source_plan=display * flt(d.get("source_plan"))
						if has_plan and d.plan is not None
						else None,
						source_last_year=display * flt(d.get("source_ly")) if has_ly else None,
					)

				def pick(b, key=key, in_total=in_total):
					return b.details.get(key) if b.reference != in_total else None

				out.append(_with_groups(detail, books, groups, pick, display, has_plan, has_ly))
	return out


def _pct(num, den):
	return flt(num) / den * 100 if abs(flt(den)) > TOLERANCE else None


def _native_check(s, from_date, to_date, src_filters, actual):
	"""Compare with ERPNext's P&L for the same company and cost centers. ERPNext cannot select
	entries without a cost center together with some cost centers: those are left out of both sides."""
	src = frappe._dict(src_filters)
	if s.cost_centers is not None:
		# ERPNext adds every child of a listed cost center, and reads an empty list as no filter:
		# compare only when the scope is exactly a set of whole subtrees, else do not run it at all
		src.cost_center = s.tree.native_nodes(s.cost_centers)
		covered = set().union(*(s.tree.subtree(n) for n in src.cost_center)) if src.cost_center else set()
		if not src.cost_center or covered != s.cost_centers:
			return None
	native = readers.native_pl(s.company, from_date, to_date, src)
	mine = {}
	for (account, cc, *_d), amount in actual.items():
		if s.cost_centers is not None and not cc:
			continue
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


def _summary(ctx, check, unclassified, review_accounts, show_plan, plan_flags, margins_open, ly_range):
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
	if not show_plan:
		out.plan_coverage = "Not requested"
	else:
		flags = set(plan_flags)
		out.plan_coverage = "Complete" if flags <= {PLANNED} else "Incomplete"
		out.plan_flags = sorted(flags - {PLANNED})
		out.sign_review_accounts = sorted(review_accounts)
	out.last_year_range = [str(d) for d in ly_range] if ly_range else None
	return out
