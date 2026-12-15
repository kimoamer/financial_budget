"""Dry run: a mapping workbook to a P&L template, mapping rules and temporary allocation rules.

Reads the workbook and the site; writes CSV files only. Nothing is created in ERPNext.

Sheet layout (as the university's "Maping" sheet): column A the ERPNext name, column B its category;
the allocation targets in row 2 and their percentages (fractions) in the same columns of each source
row. Account rows come first; the cost center rows start at the row naming the company. The category
to line code translation and the reclassification notes are configuration (a JSON file), never code.

	bench --site <test site> execute \
		financial_budget.financial_budget.advanced_statements.workbook_preview.run \
		--kwargs "{'path': '/path/book.xlsx', 'config': 'university_v1.json', 'out_dir': '/path/out'}"
"""

import csv
import json
import os
import re
from fractions import Fraction

import frappe
from frappe.model.meta import get_field_precision
from frappe.utils import cint

from financial_budget.financial_budget.advanced_statements import statement_template as st

# most serious first: a row is Ready only when nothing below Ready applies
STATUS = (
	"Blocked",
	"Ambiguous",
	"Duplicate",
	"No rule",
	"Needs sign approval",
	"Unverified",
	"Ready (review)",
	"Ready",
)
CONTRA_WORDS = ("scholarship", "discount", "rebate", "return", "waiver", "منح", "خصم", "مردود")
HERE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "statement_templates")
NUMBER = re.compile(r"^(\d+(?:-\d+)?) - ")


def _number(name):
	m = NUMBER.match(name or "")
	return m.group(1) if m else None


def _title(name):
	"""'1011 - Pharmacy - HUS' -> 'pharmacy'."""
	parts = [p.strip() for p in (name or "").split(" - ")]
	return " - ".join(parts[1:-1] if len(parts) > 2 else parts).lower()


def read_lines(path):
	with open(path, encoding="utf-8") as f:
		return [dict(r) for r in csv.DictReader(f)]


def read_sheet(path, sheet):
	import openpyxl

	ws = openpyxl.load_workbook(path, read_only=True, data_only=True)[sheet]
	rows = []
	for i, row in enumerate(ws.iter_rows(values_only=True), 1):
		vals = list(row) + [None] * 8
		rows.append(
			frappe._dict(row=i, name=(str(vals[0]).strip() if vals[0] else ""), category=vals[1], cells=vals)
		)
	return rows


def worst(*statuses):
	return min(statuses, key=STATUS.index)


def contra_reasons(account, line):
	"""Why the plan of `account` may be a contra amount (a planned deduction). Never decided here."""
	out = []
	if (
		line
		and line.get("display_sign") == "Reversed"
		and "Income" in st.roots_of(line.get("allowed_account_roots"))
	):
		out.append(f"{line['line_code']} is a deduction on the revenue side")
	words = [w for w in CONTRA_WORDS if w in account.lower()]
	if words:
		out.append("the account name suggests a deduction (" + ", ".join(words) + ")")
	return out


def run(path, config, company=None, out_dir=None, sheet="Maping", pct_columns=(3, 4, 5, 6, 7)):
	config = json.load(open(config if os.path.isabs(config) else os.path.join(HERE, config)))
	lines = read_lines(os.path.join(HERE, config["lines"]))
	template_problems = st.problems(st.PL, lines)
	codes = {r["line_code"]: r for r in lines}
	rows = read_sheet(path, sheet)
	targets = [str(rows[1].cells[c] or "").strip() for c in pct_columns]

	def pcts(r):
		vals = [r.cells[c] for c in pct_columns]
		return vals if all(isinstance(v, int | float) for v in vals) else None

	first_pct = next(i for i, r in enumerate(rows) if i > 1 and pcts(r))
	split = max(i for i in range(first_pct) if rows[i].name and not _number(rows[i].name))
	company_row = rows[split].name
	erp = _erpnext(company)

	# 1. mapping rules: account -> line code of its category
	rules, seen_names, numbers = [], {}, {}
	for r in rows[2:split]:
		if not _number(r.name):
			continue
		category = (r.category or "").strip() if isinstance(r.category, str) else r.category
		notes, status = [], "Ready"
		code = config["categories"].get(r.category) if r.category else None
		approved = config.get("sign_policies", {}).get(r.name)
		if r.name in seen_names:
			notes.append(f"duplicate of sheet row {seen_names[r.name]}")
			status = "Duplicate"
		seen_names.setdefault(r.name, r.row)
		numbers.setdefault(_number(r.name), set()).add(r.name)
		if not category:
			notes.append(
				"no category in the sheet: no rule (its accounts fall to Unclassified unless a parent rule covers them)"
			)
			status = "No rule"
		elif not code:
			notes.append(f"category {category!r} has no line in the template configuration")
			status = "Blocked"
		if r.name in config.get("review", {}):
			notes.append("review: " + config["review"][r.name])
			status = worst(status, "Ready (review)")
		erp_status, erp_note = (
			erp.account(r.name, codes[code].get("allowed_account_roots")) if code in codes else ("Ready", "")
		)
		status = worst(status, erp_status)
		reasons = contra_reasons(r.name, codes.get(code)) if code else []
		if approved:
			notes.append(f"Plan Sign Policy {approved}: approved in the configuration")
		elif reasons:
			notes.append(
				"possible contra account (" + "; ".join(reasons) + "): the accountant sets Plan Sign Policy "
				"Natural or Contra; it is not inferred from the category"
			)
			status = worst(status, "Needs sign approval")
		rules.append(
			dict(
				sheet_row=r.row,
				account=r.name,
				category=category,
				report_line=code or "",
				line_label=codes[code]["line_label"] if code else "",
				plan_sign_policy=approved or "",
				status=status,
				erpnext_check=erp_note,
				notes="; ".join(notes),
			)
		)
	for number, names in numbers.items():
		if len(names) > 1:
			for rule in rules:
				if rule["account"] in names:
					rule["notes"] = "; ".join(
						x
						for x in (rule["notes"], f"account number {number} is used by {len(names)} names")
						if x
					)
					rule["status"] = worst(rule["status"], "Ambiguous")

	# 2. temporary allocation: sources with percentages to the target columns
	ccs = [r for r in rows[split + 1 :] if _number(r.name)]
	direct = [r for r in ccs if not pcts(r)]
	target_cc, target_notes = {}, {}
	for t in targets:
		exact = [r.name for r in ccs if _title(r.name) == t.lower()]
		similar = [r.name for r in ccs if t.lower() in _title(r.name)]
		found = exact or similar
		plain = [n for n in found if n in {r.name for r in direct}]
		target_cc[t] = (plain or found or [None])[0]
		if len(found) != 1 or len(similar) > 1:
			found = similar if len(similar) > 1 else found
			target_notes[t] = f"{len(found)} cost centers match {t!r}: {', '.join(found) or '-'}" + (
				f"; {target_cc[t]} chosen (exact name, no percentages of its own): to confirm"
				if found
				else ""
			)
	if frappe.db.exists("DocType", "Financial Statement Allocation Rule"):
		precision = get_field_precision(
			frappe.get_meta("Financial Statement Allocation Rule").get_field("allocation_percentage")
		)
	else:  # a copy of the university site without this app: the system float precision
		precision = cint(frappe.db.get_default("float_precision")) or 3
	target_check = {
		t: erp.cost_center(target_cc[t], "target")
		if target_cc[t]
		else ("Blocked", "ERROR: no cost center matches the column")
		for t in targets
	}
	numbers_cc = {}
	for r in ccs:
		numbers_cc.setdefault(_number(r.name), set()).add(r.name)
	alloc, seen_cc = [], {}
	for r in ccs:
		values = pcts(r)
		if not values:
			continue
		notes, status = [], "Ready"
		if r.name in seen_cc:
			notes.append(f"duplicate of sheet row {seen_cc[r.name]}: one rule set only")
			status = "Duplicate"
		seen_cc.setdefault(r.name, r.row)
		number = _number(r.name)
		if len(numbers_cc[number]) > 1:
			notes.append(
				f"cost center number {number} is used by {len(numbers_cc[number])} names: {', '.join(sorted(numbers_cc[number]))}"
			)
			status = worst(status, "Ambiguous")
		if _probably_group(number, numbers_cc):
			notes.append(
				"probably a group cost center (others are numbered under it): sources must be leaves"
			)
			status = worst(status, "Blocked")
		erp_status, erp_note = erp.cost_center(r.name, "source")
		status = worst(status, erp_status)
		exact = [Fraction(str(v)) * 100 for v in values]
		stored = [round(float(x), precision) for x in exact]
		if abs(sum(stored) - 100) > 10**-precision / 2:
			notes.append(f"percentages total {sum(stored)} at the field precision ({precision} decimals)")
			status = "Blocked"
		for t, x, s in zip(targets, exact, stored, strict=True):
			t_status, t_note = target_check[t]
			if t in target_notes:  # several cost centers carry the column's name: a person confirms
				t_status = worst(t_status, "Ambiguous")
			alloc.append(
				dict(
					sheet_row=r.row,
					source_cost_center=r.name,
					target_cost_center=target_cc[t] or f"? {t}",
					original_percentage=float(x),
					allocation_percentage=s,
					status=worst(status, t_status),
					erpnext_source=erp_note,
					erpnext_target=t_note,
					notes="; ".join(notes + ([target_notes[t]] if t in target_notes else [])),
				)
			)

	summary = dict(
		workbook_sheet=sheet,
		company_row=company_row,
		erpnext=erp.status,
		template=config["template_name"],
		template_lines=len(lines),
		template_problems=template_problems,
		mapping_rules=_count(rules),
		allocation_sources=len({a["source_cost_center"] for a in alloc}),
		allocation_rules=_count(alloc),
		targets={t: target_cc[t] for t in targets},
		target_checks={t: target_check[t][1] for t in targets},
		target_notes=target_notes,
		cost_centers_without_percentages=[r.name for r in direct],
		percentage_precision=precision,
	)
	if out_dir:
		os.makedirs(out_dir, exist_ok=True)
		_write(os.path.join(out_dir, "mapping_rules_preview.csv"), rules)
		_write(os.path.join(out_dir, "allocation_rules_preview.csv"), alloc)
		with open(os.path.join(out_dir, "summary.json"), "w") as f:
			json.dump(summary, f, indent=1, ensure_ascii=False)
	print(json.dumps(summary, indent=1, ensure_ascii=False))
	return summary


def _probably_group(number, numbers):
	"""1000, 5100, 9000 with 1010, 5101, 9011 in the sheet. ERPNext decides; this only warns."""
	if not number or "-" in number:
		return bool(number)
	stem = number.rstrip("0")
	if len(number) - len(stem) < 2:
		return False
	return any(
		n and n != number and "-" not in n and len(n) == len(number) and n.startswith(stem) for n in numbers
	)


def _count(items):
	out = {}
	for i in items:
		out[i["status"]] = out.get(i["status"], 0) + 1
	return out


def _write(path, items):
	with open(path, "w", newline="", encoding="utf-8") as f:
		if not items:
			return
		w = csv.DictWriter(f, fieldnames=list(items[0]))
		w.writeheader()
		w.writerows(items)


class _erpnext:
	"""Link checks against the site's company, when it exists there; read only."""

	def __init__(self, company):
		self.company = company if company and frappe.db.exists("Company", company) else None
		self.status = (
			f"checked against {self.company}"
			if self.company
			else "not checked: the company is not on this site; run on a copy of the university site"
		)

	# each check returns (status, note); without the company nothing is Ready, only Unverified
	def account(self, name, roots):
		if not self.company:
			return "Unverified", "not checked"
		a = frappe.db.get_value("Account", name, ["company", "root_type", "is_group", "disabled"], as_dict=1)
		if not a:
			return "Blocked", "ERROR: no such account"
		if a.company != self.company:
			return "Blocked", f"ERROR: account of {a.company}"
		if a.root_type not in st.roots_of(roots):
			return "Blocked", f"ERROR: a {a.root_type} account cannot go to this line"
		if a.disabled:
			return "Blocked", "ERROR: disabled account"
		return "Ready", "ok (group: covers its children)" if a.is_group else "ok"

	def cost_center(self, name, role):
		"""role: source or target of a temporary allocation; both must be enabled leaves of the company."""
		if not self.company:
			return "Unverified", "not checked"
		c = frappe.db.get_value("Cost Center", name, ["company", "is_group", "disabled"], as_dict=1)
		if not c:
			return "Blocked", f"ERROR: no such cost center ({role})"
		if c.company != self.company:
			return "Blocked", f"ERROR: cost center of {c.company} ({role})"
		if c.is_group:
			return "Blocked", f"ERROR: group cost center ({role} must be a leaf)"
		if c.disabled:
			return "Blocked", f"ERROR: disabled cost center ({role})"
		return "Ready", "ok"
