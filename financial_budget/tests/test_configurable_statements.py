"""Configurability of the Advanced P&L through documents only, on generated fictional companies.

CF Alpha (CFA), July fiscal year 2026-2027. Cost centers: Hub (shared), Wing {East, West}, Annex,
Vault, Lab. CF Beta (CFB), calendar fiscal year 2027 only: Kiosk One, Kiosk Two, Depot.
One template, CF Shared Service (test), is used by both: Fees + Side fees (Detail Only) = Revenue;
Staff + Upkeep (Detail Only) + Rent (labelled "Staff" too) = Costs; Result; Margin = Result / Revenue.

Alpha GL (Journal Entries, rolled back):
  2026-08-10 Sales 10,000 @ East, 4,000 @ West, 700 @ Annex; Service 1,000 @ East;
             Salary -3,000 @ East, -90 @ Vault; Office Rent -500 @ West;
             Marketing -2,000 @ Hub, -300 @ East, -200 @ West; Telephone -100 @ Lab (no rule)
  2026-09-01 Marketing +250 @ Hub (a reversal)          2027-01-15 Marketing -1,001 @ Hub
  2025-08-10 Marketing -1,200 @ Hub; Sales 9,000 @ East (last year)
  Budgets: Marketing 2,400 @ Hub; Sales 30,000 @ East
  Rules: Marketing is Staff, but Upkeep on Hub and Rent on West; Cash and Debtors on the balance sheet.
  Temporary allocation 2026-07-01..2026-12-31: Hub -> East 33.33 %, West 66.67 %.
Beta GL 2027-03-10: Sales 900 @ Kiosk One; Salary -100 @ Kiosk Two; Marketing -50 @ Depot.
  Rules: Sales Fees, Salary Upkeep, Marketing Staff.

Hand figures, Alpha Jul-Dec 2026, whole company: Revenue 15,700 (Fees 14,700 + Side 1,000);
Costs 5,840: Salary 3,090 + Office Rent 500 + Marketing 2,250 (Hub's 2,000 - 250 = 1,750 is split);
Source basis: Staff 3,390, Upkeep 1,750, Rent 700; Target basis: Hub's 1,750 goes to Staff on East
and Rent on West, Upkeep 0. Telephone 100 unclassified. Result 15,700 - 5,840 - 100 = 9,760 either way.
Default View (East, West, Lab, Hub; Annex and Vault are reference columns): Result 9,760 - 700 + 90 = 9,150.
"""

import csv
import os
import tempfile
from unittest.mock import patch

import frappe
from frappe.core.doctype.data_import.importer import Importer
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from financial_budget.financial_budget.advanced_statements import import_guard, income_statement
from financial_budget.financial_budget.advanced_statements import mapping as mapping_module
from financial_budget.financial_budget.advanced_statements import reporting_view as rv
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements import temporary_allocation as ta
from financial_budget.financial_budget.doctype.financial_statement_template.financial_statement_template import (
	import_lines,
	new_version,
)
from financial_budget.financial_budget.report.advanced_profit_and_loss import advanced_profit_and_loss as apl
from financial_budget.tests import fixtures as fx
from financial_budget.tests import test_flexible_scope as fs

ALPHA, BETA = "CF Alpha", "CF Beta"
fs.ABBR.update({ALPHA: "CFA", BETA: "CFB"})
fs.TREE[ALPHA] = [
	("Hub", None, 0),
	("Wing", None, 1),
	("East", "Wing", 0),
	("West", "Wing", 0),
	("Annex", None, 0),
	("Vault", None, 0),
	("Lab", None, 0),
]
fs.TREE[BETA] = [("Kiosk One", None, 0), ("Kiosk Two", None, 0), ("Depot", None, 0)]
BETA_FY = "CF Calendar 2027"
MAP, TPL = "Financial Statement Mapping", "Financial Statement Template"
TEMPLATE = "CF Shared Service (test)"
LINES = """line_code,line_label,line_type,system_role,allowed_account_roots,display_sign,formula,numerator_line,denominator_line,ratio_label,highlight,detail_only
FEES,Fees,Mapped,,Income,Natural,,,REVENUE,% of revenue,0,0
SIDE,Ω side fees,Mapped,,Income,Natural,,,,,0,1
REVENUE,Revenue,Total,,,Natural,FEES + SIDE,,,,1,0
STAFF,Staff,Mapped,,Expense,Reversed,,,REVENUE,% of revenue,0,0
UPKEEP,Upkeep,Mapped,,Expense,Reversed,,,,,0,1
RENT,Staff,Mapped,,Expense,Reversed,,,,,0,0
COSTS,Costs,Total,,,Reversed,STAFF + UPKEEP + RENT,,,,1,0
UNCL_IN,Unclassified Income,System,Unclassified Income,,Natural,,,,,0,0
UNCL_EX,Unclassified Expense,System,Unclassified Expense,,Reversed,,,,,0,0
RESULT,Result,Total,Net Result,,Natural,REVENUE + COSTS + UNCL_IN + UNCL_EX,,,,1,0
MARGIN,Margin,Ratio,,,,,RESULT,REVENUE,Result % of revenue,0,0
"""
ALPHA_RULES = [
	("Sales", None, "FEES"),
	("Service", None, "SIDE"),
	("Salary", None, "STAFF"),
	("Office Rent", None, "RENT"),
	("Marketing Expenses", None, "STAFF"),
	("Marketing Expenses", "Hub", "UPKEEP"),
	("Marketing Expenses", "West", "RENT"),
	("Cash", None, "BS_CASH"),
	("Debtors", None, "BS_DEBTORS"),
]
BETA_RULES = [
	("Sales", None, "FEES"),
	("Salary", None, "UPKEEP"),
	("Marketing Expenses", None, "STAFF"),
	("Cash", None, "BS_CASH"),
]
# (code, label, cost center, include by default, reference only): two references between regulars
COLUMNS = [
	("C_EAST", "East side", "East", 1, 0),
	("C_ANNEX", "Annex", "Annex", 0, 1),
	("C_WEST", "West side", "West", 1, 0),
	("C_VAULT", "Vault", "Vault", 0, 1),
	("C_LAB", "Lab", "Lab", 1, 0),
	("C_HUB", "Hub", "Hub", 1, 0),
]
USER = "cf-config-restricted@example.com"
n = fs.n


def a(name):
	return n(name, ALPHA)


def h(doctype, field, table):
	"""Data Import header of a child field: its label and the label of its table."""
	label = "ID" if field == "name" else frappe.get_meta(doctype).get_label(field)
	return f"{label} ({frappe.get_meta(table).get_label(TABLE[doctype])})"


TABLE = {"Financial Statement Mapping Rule": "rules"}
RULE = "Financial Statement Mapping Rule"


def make_mapping(company, rules):
	doc = frappe.get_doc(
		doctype=MAP,
		company=company,
		template="Manufacturing v1",
		pl_template=TEMPLATE,
		sign_policy_mode="Deterministic",
		overlap_policy_mode="Normalized",
		policy_review_note="impact reviewed",
		rules=[
			{"account": n(acc, company), "cost_center": n(cc, company) if cc else None, "report_line": line}
			for acc, cc, line in rules
		],
	)
	doc.insert()
	return doc


class TestConfigurableStatements(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.set_settings(enabled=1, enable_profit_and_loss=1)
		fs.setup_company(ALPHA)
		fx._fiscal_years(ALPHA)
		fs.setup_company(BETA)
		if not frappe.db.exists("Fiscal Year", BETA_FY):  # a calendar year, unrelated to Alpha's
			frappe.get_doc(
				doctype="Fiscal Year",
				year=BETA_FY,
				year_start_date="2027-01-01",
				year_end_date="2027-12-31",
				companies=[{"company": BETA}],
			).insert()
		fs.post(
			ALPHA,
			"2026-08-10",
			[
				("Sales", "East", 10000),
				("Sales", "West", 4000),
				("Sales", "Annex", 700),
				("Service", "East", 1000),
				("Salary", "East", -3000),
				("Salary", "Vault", -90),
				("Office Rent", "West", -500),
				("Marketing Expenses", "Hub", -2000),
				("Marketing Expenses", "East", -300),
				("Marketing Expenses", "West", -200),
				("Telephone Expenses", "Lab", -100),
			],
		)
		fs.post(ALPHA, "2026-09-01", [("Marketing Expenses", "Hub", 250)])
		fs.post(ALPHA, "2027-01-15", [("Marketing Expenses", "Hub", -1001)])
		fs.post(ALPHA, "2025-08-10", [("Marketing Expenses", "Hub", -1200), ("Sales", "East", 9000)])
		fs.post(
			BETA,
			"2027-03-10",
			[
				("Sales", "Kiosk One", 900),
				("Salary", "Kiosk Two", -100),
				("Marketing Expenses", "Depot", -50),
			],
		)
		fx.budget([(a("Marketing Expenses"), 2400)], cost_center=a("Hub"), company=ALPHA)
		fx.budget([(a("Sales"), 30000)], cost_center=a("East"), company=ALPHA)
		st.seed_manufacturing()
		frappe.get_doc(doctype=TPL, template_name=TEMPLATE, statement_type=st.PL, version="1").insert()
		import_lines(TEMPLATE, LINES)
		doc = frappe.get_doc(TPL, TEMPLATE)
		doc.status = "Active"
		doc.save()
		make_mapping(ALPHA, ALPHA_RULES)
		make_mapping(BETA, BETA_RULES)

	def setUp(self):
		frappe.db.savepoint("cf_cfg")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.flags.in_import = False
		frappe.db.rollback(save_point="cf_cfg")

	# helpers
	def configure(self, basis=None, columns=COLUMNS, targets=(("East", 33.33), ("West", 66.67)), **kw):
		doc = frappe.get_doc(MAP, ALPHA)
		doc.update(
			dict(
				enable_temporary_allocation=1 if targets else 0,
				allocation_from_date="2026-07-01",
				allocation_to_date="2026-12-31",
				allocate_actual=1,
				allocate_budget=1,
				allocation_mapping_basis=basis,
				enable_default_reporting_view=1 if columns else 0,
				default_allocation_view=ta.ALLOCATED,
				include_unassigned=0,
				**kw,
			)
		)
		doc.set(
			"allocation_rules",
			[
				{"source_cost_center": a("Hub"), "target_cost_center": a(t), "allocation_percentage": pct}
				for t, pct in targets or ()
			],
		)
		doc.set(
			"reporting_columns",
			[
				dict(
					column_code=code,
					column_label=label,
					cost_center=a(cc),
					include_descendants=1,
					include_by_default=default,
					reference_only=ref,
				)
				for code, label, cc, default, ref in columns or ()
			],
		)
		doc.save()
		return doc

	def pl(self, company=ALPHA, view=None, entries=None, month=6, **kw):
		f = dict(
			company=company,
			fiscal_year=fx.FY if company == ALPHA else BETA_FY,
			month=month if company == ALPHA else 3,
			view="YTD",
			show_plan=1,
			show_last_year=1 if company == ALPHA else 0,
			show_ratios=1,
			show_detail=1,
			check_native=1,
			group_by="Cost Center",
			allocation_view=ta.ALLOCATED,
		)
		if view:
			f.update(reporting_view=view, group_by=rv.CONFIGURED)
			f.pop("allocation_view")
		else:
			f["scope"] = frappe.as_json(entries or [{"company": company}])
		f.update(kw)
		rows, summary, notes, _ctx, groups = income_statement.build(f)
		labels = [label for _k, label in groups]
		main = [r for r in rows if r.row_kind not in ("detail", "disclosure")]
		lines = {r.line_code: r for r in main}

		def at(label, code="RESULT", measure="actual"):
			return flt(lines[code].get(f"g{labels.index(label)}_{measure}"))

		return frappe._dict(
			rows=rows, main=main, lines=lines, codes=[r.line_code for r in main], summary=summary,
			notes=" ".join(notes), labels=labels, at=at, details=[r for r in rows if r.row_kind == "detail"],
		)  # fmt: skip

	def booked(self, r, code, cost_center=None):
		"""A line's amount from its drill-down, for a Detail Only line too (not a summary row)."""
		return sum(
			flt(d.actual)
			for d in r.details
			if d.line_code == code
			and d.cost_center == (cost_center or d.cost_center)
			and d.actual is not None
		)

	def regular(self, r):
		"""Every value of the report except the reference columns and their drill-down."""
		ref = [i for i, label in enumerate(r.labels) if "(reference" in label]
		return [
			{k: v for k, v in row.items() if not any(k.startswith(f"g{i}_") for i in ref)}
			for row in r.rows
			if row.status != "Reference column: not in the Total"
		]

	def restricted(self, *cost_centers, company=ALPHA):
		if not frappe.db.exists("User", USER):
			frappe.get_doc(doctype="User", email=USER, first_name="CF Config", send_welcome_email=0).insert()
		frappe.get_doc("User", USER).add_roles("Accounts User", "Accounts Manager")
		for cc in cost_centers:
			frappe.get_doc(
				doctype="User Permission",
				user=USER,
				allow="Cost Center",
				for_value=n(cc, company),
				apply_to_all_doctypes=1,
			).insert()
		frappe.set_user(USER)

	# 1. field contract
	def test_field_contract_and_import_headers(self):
		for doctype, field, fieldtype, default, label in (
			("Financial Statement Template Line", "detail_only", "Check", "0", "Detail Only"),
			(MAP, "allocation_mapping_basis", "Select", "Target", "Allocation Mapping Basis"),
			("Financial Statement Column", "reference_only", "Check", "0", "Reference Only"),
		):
			df = frappe.get_meta(doctype).get_field(field)
			self.assertEqual((df.fieldtype, df.default, df.label), (fieldtype, default, label))
		self.assertEqual(frappe.get_meta(MAP).get_field("allocation_mapping_basis").options, "Target\nSource")
		for doctype in (MAP, TPL):
			meta = frappe.get_meta(doctype)
			self.assertTrue(meta.allow_import)
			self.assertEqual({p.role for p in meta.permissions if p.get("import")}, {"System Manager"})
		header = [
			"ID",
			"Allocation Mapping Basis",
			"Column Code (Reporting Columns)",
			"Cost Center (Reporting Columns)",
			"Reference Only (Reporting Columns)",
		]
		columns = self.importer(
			MAP, [header, [ALPHA, "Source", "C_X", a("Annex"), 1]]
		).import_file.header.columns
		self.assertEqual(
			[(c.df.parent if c.df.parent != MAP else "", c.df.fieldname) for c in columns],
			[
				("", "company"),  # ID is the mapping's company
				("", "allocation_mapping_basis"),
				("Financial Statement Column", "column_code"),
				("Financial Statement Column", "cost_center"),
				("Financial Statement Column", "reference_only"),
			],
		)
		self.assertFalse([c for c in columns if c.skip_import])
		header = ["Template Name", "Line Code (Statement Lines)", "Detail Only (Statement Lines)"]
		columns = self.importer(TPL, [header, ["x", "A", 1]], "Insert New Records").import_file.header.columns
		self.assertEqual(columns[-1].df.fieldname, "detail_only")
		self.assertFalse([c for c in columns if c.skip_import])

	def test_hashes_are_kept_at_defaults_and_change_with_the_settings(self):
		doc = frappe.get_doc(TPL, TEMPLATE)
		plain = [{f: line.get(f) for f in st.FIELDS} for line in doc.lines]
		for line in plain:
			line["detail_only"] = 0
		absent = [{f: v for f, v in line.items() if f != "detail_only"} for line in plain]
		self.assertEqual(st.definition_hash(st.PL, plain), st.definition_hash(st.PL, absent))
		marked = [dict(line, detail_only=1) if line["line_code"] == "FEES" else line for line in plain]
		self.assertNotEqual(st.definition_hash(st.PL, plain), st.definition_hash(st.PL, marked))
		self.assertEqual(st.legacy().hash, frappe.db.get_value(TPL, st.LEGACY, "config_hash"))
		target = self.configure().config_hash
		self.assertEqual(target, self.configure(basis="Target").config_hash)  # the default
		self.assertNotEqual(target, self.configure(basis="Source").config_hash)
		without = self.configure(columns=[(c, lbl, cc, 1, 0) for c, lbl, cc, _d, _r in COLUMNS if not _r])
		doc = frappe.get_doc(MAP, ALPHA)
		before = mapping_module.config_hash(doc)
		for row in doc.reporting_columns:
			row.reference_only = 0
		self.assertEqual(mapping_module.config_hash(doc), before, without.name)

	# 2. unrelated companies, one shared template
	def test_one_template_two_unrelated_companies(self):
		alpha, beta = self.pl(), self.pl(BETA)
		self.assertAlmostEqual(beta.lines["REVENUE"].actual, 900)
		self.assertAlmostEqual(beta.lines["COSTS"].actual, 150)  # Salary is Upkeep in Beta only
		self.assertAlmostEqual(beta.lines["RESULT"].actual, 750)
		self.assertAlmostEqual(alpha.lines["RESULT"].actual, 9760)
		self.assertEqual(beta.labels, [n(cc, BETA) for cc in ("Kiosk One", "Kiosk Two", "Depot")])
		beta_hash = frappe.db.get_value(MAP, BETA, "config_hash")
		published = frappe.db.get_value(TPL, TEMPLATE, "config_hash")
		v2 = frappe.get_doc(TPL, new_version(TEMPLATE, "CF Shared Service v2 (test)", "2"))
		for line in v2.lines:
			if line.line_code == "FEES":
				line.line_label = "Course fees"
		v2.status = "Active"
		v2.save()
		doc = frappe.get_doc(MAP, ALPHA)
		doc.pl_template = v2.name
		doc.save()
		self.assertEqual(self.pl().lines["FEES"].line, "Course fees")
		self.assertEqual(self.pl(BETA).lines["FEES"].line, "Fees")  # the other company is unchanged
		self.assertEqual(frappe.db.get_value(MAP, BETA, "config_hash"), beta_hash)
		self.assertEqual(frappe.db.get_value(TPL, TEMPLATE, "config_hash"), published)
		shared = frappe.get_doc(TPL, TEMPLATE)
		shared.lines[0].detail_only = 1
		with self.assertRaisesRegex(frappe.ValidationError, "Create a new version"):
			shared.save()  # a published template is never changed for one company
		self.restricted("Kiosk One", company=BETA)
		with self.assertRaises(frappe.PermissionError):
			self.pl()  # Alpha is not visible to a user limited to a Beta cost center

	# 3. Source vs Target basis
	def test_source_basis_changes_the_classification_only(self):
		self.configure(columns=None)
		target = self.pl()
		self.configure(basis="Source", columns=None)
		source = self.pl()
		east, west, hub = a("East"), a("West"), a("Hub")
		self.assertAlmostEqual(self.booked(target, "UPKEEP"), 0)
		self.assertAlmostEqual(self.booked(source, "UPKEEP"), 1750)  # Hub's rule, shown on the targets
		moved = (target.lines["STAFF"].actual - source.lines["STAFF"].actual) + (
			target.lines["RENT"].actual - source.lines["RENT"].actual
		)
		self.assertAlmostEqual(moved, 1750, 2)  # East's share by East's rule, West's by West's
		for label in (east, west):
			self.assertAlmostEqual(target.at(label), source.at(label), 2)  # destination totals
			self.assertAlmostEqual(target.at(label, "COSTS"), source.at(label, "COSTS"), 2)
		east_share, west_share = self.booked(source, "UPKEEP", east), self.booked(source, "UPKEEP", west)
		self.assertAlmostEqual(east_share + west_share, 1750, 2)  # rounding kept
		self.assertGreater(west_share, east_share)
		for measure in ("actual", "plan", "last_year"):
			self.assertAlmostEqual(target.lines["RESULT"][measure], source.lines["RESULT"][measure], 2)
		shares = [d for d in source.details if d.allocated_from == hub]
		self.assertEqual({d.cost_center for d in shares}, {east, west})
		self.assertEqual({d.line_code for d in shares}, {"UPKEEP"})
		self.assertFalse([d for d in source.details if d.status == "Unallocated Plan"])
		self.assertIn("Allocation Mapping Basis: Source", source.notes)
		# direct postings keep their own rules; after the window Hub keeps its amount as posted
		direct = {(d.cost_center, d.line_code) for d in source.details if not d.allocated_from}
		self.assertIn((east, "STAFF"), direct)
		self.assertIn((west, "RENT"), direct)
		later = self.pl(month=8)
		self.assertAlmostEqual(self.booked(later, "UPKEEP", hub), 1001)
		# a partial scope: East alone gets the same share, classified by the basis
		part = self.pl(entries=[fs.entry(ALPHA, ["East"])])
		self.assertAlmostEqual(part.lines["RESULT"].actual, source.at(east), 2)
		self.assertAlmostEqual(self.booked(part, "UPKEEP"), east_share, 2)
		# the other company is untouched
		self.assertAlmostEqual(self.pl(BETA).lines["RESULT"].actual, 750)

	# 4. documents only
	def test_columns_codes_targets_and_weights_through_documents(self):
		self.configure(columns=None, targets=(("East", 20), ("West", 30), ("Lab", 50)))
		r = self.pl()
		self.assertAlmostEqual(r.at(a("Lab"), "STAFF"), 875)  # half of Hub's 1,750
		self.assertAlmostEqual(r.lines["RESULT"].actual, 9760)
		renamed = [
			("K1", "Primo", "West", 1, 0),
			("REF_A", "Ref A", "Annex", 0, 1),
			("K2", "Secondo", "East", 1, 0),
		]
		self.configure(columns=renamed)
		r = self.pl(view=rv.DEFAULT)
		self.assertEqual(r.labels, ["Primo", "Ref A (reference, not in Total)", "Secondo"])
		self.assertAlmostEqual(r.at("Ref A (reference, not in Total)", "FEES"), 700)
		self.assertAlmostEqual(r.lines["FEES"].actual, 14000)  # East and West only
		self.configure(columns=[c for c in COLUMNS if not c[4]])  # a configuration without references
		r = self.pl(view=rv.DEFAULT)
		self.assertFalse([label for label in r.labels if "reference" in label])
		with self.assertRaisesRegex(frappe.ValidationError, "clear Include by Default"):
			self.configure(columns=[*COLUMNS[:1], ("C_BAD", "Bad", "Annex", 1, 1)])
		with self.assertRaisesRegex(frappe.ValidationError, "never a target"):
			self.configure(columns=[*COLUMNS[:1], ("C_WESTREF", "West ref", "West", 0, 1)])
		with self.assertRaisesRegex(frappe.ValidationError, "must agree"):
			self.configure(columns=[*COLUMNS, ("C_ANNEX", "Annex", "Vault", 0, 0)])

	# 5. reference columns
	def test_reference_amounts_never_change_the_regular_figures(self):
		self.configure()
		before = self.pl(view=rv.DEFAULT)
		ref = "Annex (reference, not in Total)"
		self.assertEqual(
			before.labels,
			["East side", ref, "West side", "Vault (reference, not in Total)", "Lab", "Hub"],
		)
		self.assertAlmostEqual(before.at(ref, "FEES"), 700)
		self.assertAlmostEqual(before.at("Vault (reference, not in Total)", "STAFF"), 90)
		self.assertAlmostEqual(before.lines["RESULT"].actual, 9150)  # references outside the Total
		margin = before.lines["MARGIN"].get(f"g{before.labels.index(ref)}_actual_pct")
		self.assertAlmostEqual(margin, 100)  # its own numerator and denominator
		refs = [d for d in before.details if d.status == "Reference column: not in the Total"]
		self.assertEqual({d.cost_center for d in refs}, {a("Annex"), a("Vault")})
		self.assertTrue(all(d.actual is None for d in refs))
		fs.post(ALPHA, "2026-10-01", [("Sales", "Annex", 5000), ("Salary", "Vault", -40)])
		after = self.pl(view=rv.DEFAULT)
		self.assertAlmostEqual(after.at(ref, "FEES"), 5700)
		self.assertEqual(self.regular(before), self.regular(after))
		full = self.pl(view=rv.FULL)  # Full Scope: every column inside the company Total, as before
		self.assertAlmostEqual(full.lines["RESULT"].actual, 9760 + 5000 - 40)
		self.assertFalse([label for label in full.labels if "reference" in label])

	def test_reference_columns_follow_permissions(self):
		self.configure()
		self.restricted("East", "West", "Lab", "Hub", "Annex")
		r = self.pl(view=rv.DEFAULT)
		self.assertIn("Annex (reference, not in Total)", r.labels)
		self.assertNotIn("Vault (reference, not in Total)", r.labels)
		self.assertNotIn(a("Vault"), str(r.rows) + r.notes)
		frappe.set_user("Administrator")
		frappe.delete_doc(
			"User Permission", frappe.db.get_value("User Permission", {"user": USER, "for_value": a("Annex")})
		)
		frappe.set_user(USER)
		r = self.pl(view=rv.DEFAULT)
		self.assertFalse([label for label in r.labels if "reference" in label])  # never widened
		self.assertNotIn(a("Annex"), str(r.rows) + r.notes)

	def test_queries_do_not_grow_with_entries(self):
		self.configure()

		def queries():
			count = 0
			real = frappe.db.sql

			def counting(*args, **kw):
				nonlocal count
				count += 1
				return real(*args, **kw)

			with patch.object(frappe.db, "sql", counting):
				self.pl(view=rv.DEFAULT)
			return count

		queries()  # warm the caches
		before = queries()
		accounts = ("Sales", "Service", "Salary", "Office Rent", "Marketing Expenses", "Telephone Expenses")
		for cc in (
			"Annex",
			"Vault",
			"East",
			"Lab",
		):  # more account / cost center cells, regular and reference
			fs.post(ALPHA, "2026-11-05", [(acc, cc, (-1) ** i * (10 + i)) for i, acc in enumerate(accounts)])
		self.assertEqual(queries(), before)

	def test_reference_columns_in_export(self):
		from io import BytesIO

		from openpyxl import load_workbook

		from financial_budget.tests.export_compat import _export_query

		self.configure()
		params = frappe._dict(
			report_name="Advanced Profit and Loss",
			file_format_type="Excel",
			filters=dict(company=ALPHA, fiscal_year=fx.FY, month=6, view="YTD", show_plan=1,
				group_by=rv.CONFIGURED, reporting_view=rv.DEFAULT),
			visible_idx=[],
			include_indentation=0,
		)  # fmt: skip
		content = _export_query(params, {}, populate_response=False)[2]
		cells = [c.value for row in load_workbook(BytesIO(content)).active.iter_rows() for c in row]
		self.assertIn("Annex (reference, not in Total): Actual", cells)
		self.assertNotIn("Ω side fees", cells)  # Detail Only: not a summary row of the export

	def test_the_plan_percentage_of_each_activity(self):
		"""D-15. Half a year of the plan. East sells 15,000 with 3,000 of staff: 80% is left. West sells 3,000 with 900 of
		rent: 70%. Their parent has 14,100 of 18,000, 78.33% and not the average of 75%. The Hub has a plan of cost and
		none of revenue, the Lab has no plan."""
		for account, amount, place in (
			("Salary", 6000, "East"),
			("Sales", 6000, "West"),
			("Office Rent", 1800, "West"),
			("Sales", 2400, "Annex"),
			("Salary", 600, "Annex"),
		):
			fx.budget([(a(account), amount)], cost_center=a(place), company=ALPHA)
		self.configure(targets=None)
		annex = "Annex (reference, not in Total)"
		r = self.pl(view=rv.DEFAULT, allocation_view=ta.ORIGINAL)

		def shown(label, code, measure="plan_pct"):
			value = r.lines[code].get(f"g{r.labels.index(label)}_{measure}")
			return None if value is None else flt(value, 4)

		self.assertEqual(
			{label: shown(label, "MARGIN") for label in r.labels if "Vault" not in label},
			{"East side": 80, "West side": 70, annex: 75, "Hub": None, "Lab": None},
		)
		self.assertEqual((shown("East side", "STAFF"), shown(annex, "STAFF")), (20, 25))
		self.assertEqual((shown("East side", "FEES"), shown("Hub", "FEES")), (100, None))
		# the amounts of the total make its percentage, never the percentages of its columns
		self.assertAlmostEqual(r.lines["MARGIN"].plan_pct, 12900 / 18000 * 100)
		self.assertAlmostEqual(shown("East side", "MARGIN", "actual_pct"), flt(7700 / 11000 * 100, 4))
		self.assertIsNone(shown("Lab", "MARGIN", "actual_pct"))
		for switches, there in (((1, 1), True), ((1, 0), False), ((0, 1), False)):
			filters = frappe._dict(zip(("show_plan", "show_ratios"), switches, strict=True))
			fields = [c["fieldname"] for c in apl.get_columns([("x", "X")], filters)]
			self.assertEqual("g0_plan_pct" in fields, there)
		r = self.pl(view=rv.DEFAULT, allocation_view=ta.ORIGINAL, show_plan=0)
		self.assertIsNone(shown("East side", "MARGIN"))
		# one column for the parent: its two children and what is on itself
		self.configure(targets=None, columns=[("C_WING", "Wing", "Wing", 1, 0), *COLUMNS[4:]])
		r = self.pl(view=rv.DEFAULT, allocation_view=ta.ORIGINAL)
		self.assertEqual((shown("Wing", "MARGIN"), shown("Wing", "STAFF")), (78.3333, 16.6667))
		self.assertAlmostEqual(r.lines["MARGIN"].plan_pct, 12900 / 18000 * 100)

	def test_the_plan_percentage_in_both_languages(self):
		from io import BytesIO

		from frappe.desk.query_report import export_query
		from openpyxl import load_workbook

		self.configure()
		filters = dict(company=ALPHA, fiscal_year=fx.FY, month=6, view="YTD", show_plan=1, show_ratios=1,
			group_by=rv.CONFIGURED, reporting_view=rv.DEFAULT)  # fmt: skip
		for name in ("lang", "form_dict", "response"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name))
		for language, words in (("en", "Plan %"), ("ar", "الخطة %")):
			frappe.local.lang = language
			frappe.local.response = frappe._dict(docs=[])
			frappe.local.form_dict = frappe._dict(
				report_name="Advanced Profit and Loss",
				file_format_type="Excel",
				filters=frappe.as_json(filters),
				visible_idx="[]",
			)
			export_query()
			sheet = load_workbook(BytesIO(frappe.response["filecontent"])).active
			rows = [[c.value for c in row] for row in sheet.iter_rows()]
			head = next(row for row in rows if f"East side: {words}" in row)
			self.assertEqual(sum(1 for c in head if str(c).endswith(f": {words}")), len(COLUMNS))
			self.assertIn(words, head)  # of the total

	def test_the_message_says_which_sign_policy_was_used(self):
		"""D-17. The setting of the company is for other reports. What this one used is said with where it came from."""
		self.configure(targets=None)
		filters = dict(
			company=ALPHA, fiscal_year=fx.FY, month=6, view="YTD", show_plan=1, group_by="Combined"
		)
		filters.update(scope=frappe.as_json([{"company": ALPHA}]))

		def message(**more):
			return apl.execute({**filters, **more})[2]

		for mode in ("Legacy", "Deterministic"):
			frappe.db.set_value(MAP, ALPHA, "sign_policy_mode", mode)
			text = message()
			self.assertIn(
				"Signs of the plan: Deterministic, which this report always uses, by Root Type.", text
			)
			self.assertIn(f"set to {mode} for this company", text)
		frappe.db.set_value("Account", a("Marketing Expenses"), "balance_must_be", "Debit")
		self.assertIn("by Balance Must Be, Root Type.", message())
		doc = frappe.get_doc(MAP, ALPHA)
		next(r for r in doc.rules if r.report_line == "FEES").sign_policy = "Natural"
		doc.save()
		self.assertIn("by Plan Sign Policy, Balance Must Be.", message())
		text = message(show_plan=0)
		self.assertNotIn("Signs of the plan", text)

	# 6. Detail Only
	def test_detail_only_lines(self):
		r = self.pl(BETA)
		self.assertNotIn("UPKEEP", r.codes)
		self.assertAlmostEqual(r.lines["COSTS"].actual, 150)  # counted once, through Costs
		self.assertAlmostEqual(r.lines["RESULT"].actual, 750)
		self.assertIn("UPKEEP", {d.line_code for d in r.details})  # its drill-down stays
		alpha = self.pl()
		self.assertNotIn("SIDE", alpha.codes)
		self.assertAlmostEqual(alpha.lines["REVENUE"].actual, 15700)
		self.assertEqual([alpha.lines["STAFF"].line, alpha.lines["RENT"].line], ["Staff", "Staff"])
		self.assertAlmostEqual(alpha.lines["UNCL_EX"].actual, 100)  # an unmapped amount stays visible
		self.assertAlmostEqual(alpha.lines["MARGIN"].actual_pct, 9760 / 15700 * 100, 4)
		kiosk = self.pl(BETA, entries=[fs.entry(BETA, ["Kiosk Two"])])
		self.assertIsNone(kiosk.lines["MARGIN"].actual_pct)  # no revenue: no ratio, never a division by zero
		bad = st.problems(
			st.PL,
			[dict(line, detail_only=1) if line["line_code"] == "COSTS" else line for line in self.lines()],
		)
		self.assertTrue([p for p in bad if "only a Mapped line can be Detail Only" in p])
		twice = [
			dict(line, formula=line["formula"] + " + UPKEEP") if line["line_code"] == "RESULT" else line
			for line in self.lines()
		]
		self.assertTrue(st.problems(st.PL, twice))  # a Detail Only component is still counted once

	def lines(self):
		return [dict(r) for r in csv.DictReader(LINES.splitlines())]

	# 7. native Data Import
	def importer(self, doctype, rows, import_type="Update Existing Records"):
		path = os.path.join(tempfile.mkdtemp(), "import.csv")
		with open(path, "w", newline="", encoding="utf-8") as f:
			csv.writer(f).writerows(rows)
		with open(path, "rb") as f:
			file = frappe.get_doc(
				doctype="File",
				file_name=f"cf-{frappe.generate_hash(length=6)}.csv",
				content=f.read(),
				is_private=1,
			).insert()
		os.remove(path)
		self.addCleanup(
			lambda: os.path.exists(p := file.get_full_path()) and os.remove(p)
		)  # rolled back, not on disk
		di = frappe.get_doc(
			doctype="Data Import",
			reference_doctype=doctype,
			import_type=import_type,
			import_file=file.file_url,
		).insert()
		return Importer(doctype, data_import=di)

	def run_import(self, doctype, rows, import_type="Update Existing Records"):
		"""The native importer; its per-record commit and rollback stay inside this test's savepoint."""
		importer = self.importer(doctype, rows, import_type)
		frappe.db.savepoint("cf_import")
		real = frappe.db.rollback
		with (
			patch.object(frappe.db, "commit", lambda *a, **k: None),
			patch.object(frappe.db, "rollback", lambda *a, **k: real(save_point="cf_import")),
		):
			log = importer.import_data()
		return importer, log

	def rules_of(self, company=ALPHA):
		return [(r.name, r.account, r.cost_center, r.report_line) for r in frappe.get_doc(MAP, company).rules]

	def test_import_of_pl_rules_keeps_the_balance_sheet_rules(self):
		saved = self.rules_of()
		bs = [r for r in saved if r[3].startswith("BS_")]
		acc, rcc, line = (h(RULE, f, MAP) for f in ("account", "cost_center", "report_line"))
		header = ["ID", "Allocation Mapping Basis", acc, rcc, line,
			"Column Code (Reporting Columns)", "Column Label (Reporting Columns)", "Cost Center (Reporting Columns)",
			"Include by Default (Reporting Columns)", "Reference Only (Reporting Columns)"]  # fmt: skip
		rows = [
			header,
			[ALPHA, "Source", a("Sales"), "", "FEES", "C_EAST", "East side", a("East"), 1, 0],
			["", "", a("Salary"), "", "UPKEEP", "C_ANNEX", "Annex", a("Annex"), 0, 1],
			["", "", a("Marketing Expenses"), "", "STAFF", "", "", "", "", ""],  # unequal child lengths
		]
		_imp, log = self.run_import(MAP, rows)
		self.assertTrue(all(entry.success for entry in log), log)
		doc = frappe.get_doc(MAP, ALPHA)
		self.assertEqual(doc.allocation_mapping_basis, "Source")
		self.assertEqual(len(doc.reporting_columns), 2)  # no blank rows
		self.assertEqual([r.reference_only for r in doc.reporting_columns], [0, 1])
		now = self.rules_of()
		self.assertEqual([r for r in now if r[3].startswith("BS_")], bs)  # same IDs and values, once
		self.assertEqual(
			sorted((r[1], r[3]) for r in now if not r[3].startswith("BS_")),
			sorted([(a("Sales"), "FEES"), (a("Salary"), "UPKEEP"), (a("Marketing Expenses"), "STAFF")]),
		)
		self.assertEqual(frappe.get_doc(MAP, BETA).rules[0].report_line, "FEES")  # the other company
		again = self.run_import(MAP, rows)[1]  # a retry never duplicates nor erases
		self.assertTrue(all(entry.success for entry in again))
		self.assertEqual(len(self.rules_of()), len(now))
		self.assertEqual([r for r in self.rules_of() if r[3].startswith("BS_")], bs)

	def test_import_refuses_invalid_rows_and_changes_nothing(self):
		saved, saved_hash = self.rules_of(), frappe.db.get_value(MAP, ALPHA, "config_hash")
		header = ["ID", h(RULE, "account", MAP), h(RULE, "report_line", MAP)]
		for rows in (
			[header, [ALPHA, a("Sales"), "NO_SUCH_LINE"]],  # not a line of the template
			[header, [ALPHA, n("Sales", BETA), "FEES"]],  # another company's account
			[header, [ALPHA, a("Sales"), "FEES"], ["", a("Sales"), "STAFF"]],  # conflicting rules
			[header, ["CF Nowhere", a("Sales"), "FEES"]],  # an update never creates a mapping
		):
			log = self.run_import(MAP, rows)[1]
			self.assertFalse([entry for entry in log or () if entry.success], rows)  # None: refused up front
			self.assertEqual(self.rules_of(), saved)
			self.assertEqual(frappe.db.get_value(MAP, ALPHA, "config_hash"), saved_hash)
		self.assertFalse(frappe.db.exists(MAP, "CF Nowhere"))
		beta_row = frappe.get_doc(MAP, BETA).rules[0].name
		log = self.run_import(
			MAP,
			[
				["ID", h(RULE, "name", MAP), *header[1:]],
				[ALPHA, beta_row, a("Sales"), "FEES"],
			],
		)[1]
		self.assertFalse([entry for entry in log if entry.success])  # another company's row is never moved
		self.assertEqual(frappe.get_doc(MAP, BETA).rules[0].name, beta_row)

	def test_import_permission_and_template_versions(self):
		self.restricted("East")
		self.assertFalse(frappe.has_permission(MAP, "import"))
		self.assertFalse(frappe.has_permission(TPL, "import"))
		frappe.set_user("Administrator")
		header = ["Template Name", "Statement Type", "Version", "Line Code (Statement Lines)", "Line Label (Statement Lines)",
			"Line Type (Statement Lines)", "System Role (Statement Lines)", "Allowed Account Roots (Statement Lines)",
			"Display Sign (Statement Lines)", "Formula (Statement Lines)", "Detail Only (Statement Lines)"]  # fmt: skip
		lines = [
			["CF Imported (test)", st.PL, "3", "FEES", "Fees", "Mapped", "", "Income", "Natural", "", 0],
			["", "", "", "SIDE", "Side", "Mapped", "", "Income", "Natural", "", 1],
			["", "", "", "UNCL_IN", "UI", "System", "Unclassified Income", "", "Natural", "", 0],
			["", "", "", "UNCL_EX", "UE", "System", "Unclassified Expense", "", "Reversed", "", 0],
			[
				"",
				"",
				"",
				"RESULT",
				"R",
				"Total",
				"Net Result",
				"",
				"Natural",
				"FEES + SIDE + UNCL_IN + UNCL_EX",
				0,
			],
		]
		log = self.run_import(TPL, [header, *lines], "Insert New Records")[1]
		self.assertTrue(all(entry.success for entry in log), log)
		doc = frappe.get_doc(TPL, "CF Imported (test)")
		self.assertEqual((doc.status, [line.detail_only for line in doc.lines]), ("Draft", [0, 1, 0, 0, 0]))
		published = frappe.db.get_value(TPL, TEMPLATE, "config_hash")
		log = self.run_import(TPL, [header, [TEMPLATE, *lines[0][1:]]], "Insert New Records")[1]
		self.assertFalse([entry for entry in log if entry.success])  # a retry never replaces it
		self.assertEqual(frappe.db.get_value(TPL, TEMPLATE, "config_hash"), published)

	def test_preview_changes_nothing(self):
		saved = self.rules_of()
		header = ["ID", "Enable Default Reporting View", h(RULE, "account", MAP), h(RULE, "report_line", MAP), "Column Code (Reporting Columns)",
			"Column Label (Reporting Columns)", "Cost Center (Reporting Columns)", "Include by Default (Reporting Columns)"]  # fmt: skip
		importer = self.importer(
			MAP,
			[
				header,
				[ALPHA, 1, a("Sales"), "FEES", "C_EAST", "East", a("East"), 1],
				["", "", a("Salary"), "UPKEEP", "", "", "", ""],
			],
		)
		out = import_guard.preview(importer.data_import.name)
		self.assertEqual(len(out), 1)
		result = out[0]
		self.assertFalse(result.errors)
		self.assertEqual(len(result.tables["rules"].added), 2)
		self.assertEqual({r["report_line"] for r in result.kept}, {"BS_CASH", "BS_DEBTORS"})
		self.assertEqual(len(result.tables["rules"].removed), len(saved) - 2)
		self.assertIn(a("West"), result.outside_scope)  # activity no column holds
		self.assertNotIn(a("East"), result.outside_scope)
		self.assertEqual(self.rules_of(), saved)
		bad = self.importer(
			MAP, [["ID", h(RULE, "account", MAP), h(RULE, "report_line", MAP)], [ALPHA, a("Sales"), "NOPE"]]
		)
		self.assertTrue(import_guard.preview(bad.data_import.name)[0].errors)
		self.restricted("East")
		with self.assertRaises(frappe.PermissionError):
			import_guard.preview(importer.data_import.name)
