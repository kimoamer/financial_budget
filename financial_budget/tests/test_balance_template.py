"""Balance Sheet templates: the built-in structure as a template gives the same report (F01), a company's own
line shows for that company only, and a structure that could lose or double an amount is refused (F02)."""

import frappe
from frappe.tests.utils import FrappeTestCase

from financial_budget.financial_budget.advanced_statements import balance_sheet, templates
from financial_budget.financial_budget.advanced_statements import balance_template as bt
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements.mapping import config_hash
from financial_budget.financial_budget.doctype.financial_statement_mapping.financial_statement_mapping import (
	template_lines,
)
from financial_budget.tests import fixtures as fx
from financial_budget.tests.fixtures import acc
from financial_budget.tests.test_advanced_statements import OPS_A, mapping

TPL = "Financial Statement Template"
FILTERS = dict(company=fx.COMPANY, date="2027-06-30", show_detail=1, show_plan=1, show_last_year=1)


def replace(lines, code, **values):
	return [frappe._dict(line, **(values if line.line_code == code else {})) for line in lines]


def line(code, label, kind="Mapped", **values):
	return frappe._dict(line_code=code, line_label=label, line_type=kind, display_sign="Natural", **values)


class TestBalanceTemplate(fx.BudgetTestCase, FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.setup_company()
		fx.set_settings(enabled=1, enable_profit_and_loss=1, enable_balance_sheet=1)
		bt.seed()
		frappe.get_doc(
			doctype="Account",
			account_name="FB Scholarships",  # named by the shared mapping fixture
			parent_account=acc("FB Operating Income"),
			company=fx.COMPANY,
			is_group=0,
		).insert()
		cash = acc("FB Cash")
		fx.journal("2026-07-01", [(cash, 500, 0), (acc("FB Capital"), 0, 500)])
		fx.journal("2026-07-02", [(acc("FB Equipment"), 700, 0), (acc("FB Loan"), 0, 700)])
		fx.journal("2025-09-01", [(cash, 90, 0), (acc("FB Sales"), 0, 90, {"cost_center": OPS_A})])

	def report(self, **more):
		return balance_sheet.build({**FILTERS, **more})

	def template(self, name, lines):
		return (
			frappe.get_doc(
				doctype=TPL,
				template_name=name,
				statement_type=st.BS,
				version="1",
				status="Active",
				lines=lines,
			)
			.insert()
			.name
		)

	def own_lines(self):
		"""The built-in structure with a company's own line for loans, under its own heading and total."""
		lines = []
		for row in bt.built_in_lines():
			if row.line_code == "BS_TOTAL_LONGTERM_LIAB":
				lines.append(line("BS_FUNDING", "Campus Funding", "Heading"))
				lines.append(
					line(
						"BS_CAMPUS_LOAN",
						"Campus Loan",
						arabic_label="قرض الحرم",
						allowed_account_roots="Liability",
						parent_line="BS_FUNDING",
						indent=1,
					)
				)
				row.formula += " + BS_CAMPUS_LOAN"
			lines.append(row)
		return lines

	# ---- F01 ---------------------------------------------------------------------------------
	def test_the_built_in_structure_is_the_fixed_one(self):
		definition = bt.built_in()
		self.assertEqual([r.line_code for r in definition.rows], [r[0] for r in templates.BS_ROWS])
		self.assertEqual([r.kind for r in definition.rows], [r[2] for r in templates.BS_ROWS])
		self.assertEqual(
			dict((code, tuple(parts)) for code, parts in definition.totals), dict(templates.BS_TOTALS)
		)
		system = {definition.role[bt.YEAR_PROFIT], definition.role[bt.UNCLOSED_PROFIT]}
		self.assertEqual(definition.credit_side - system, templates.BS_CREDIT_SIDE)
		self.assertEqual(definition.hash, frappe.db.get_value(TPL, bt.BUILT_IN, "config_hash"))

	def test_selecting_the_equal_template_changes_no_figure(self):
		doc = mapping()
		before_hash, (before, old, _n) = doc.config_hash, self.report()
		doc.bs_template = bt.BUILT_IN
		doc.save()
		after, new, _n = self.report()
		self.assertEqual(before, after)  # every row: label, order, level, amount, detail and rule
		self.assertEqual({k for k in old if old[k] != new[k]}, {"mapping_hash"})
		self.assertNotEqual(doc.config_hash, before_hash)
		doc.bs_template = None
		self.assertEqual(config_hash(doc), before_hash)  # a mapping without one keeps its old hash
		lines = {r.line_code: r.actual for r in before if r.row_kind != "detail"}
		self.assertEqual(
			(lines["BS_TOTAL_ASSETS"], lines["BS_LOANS"], lines["BS_CAPITAL"], lines["BS_UNCLOSED_PROFIT"]),
			(1290, 700, 500, 90),
		)

	# ---- F02 ---------------------------------------------------------------------------------
	def test_a_line_of_its_own(self):
		name = self.template("Campus Balance (test)", self.own_lines())
		doc = mapping()
		doc.bs_template = name
		next(r for r in doc.rules if r.account == acc("FB Loan")).report_line = "BS_CAMPUS_LOAN"
		doc.save()
		rows, summary, _n = self.report()
		shown = {r.line_code: r for r in rows if r.row_kind != "detail"}
		self.assertEqual((shown["BS_CAMPUS_LOAN"].line, shown["BS_CAMPUS_LOAN"].actual), ("Campus Loan", 700))
		self.assertEqual((shown["BS_FUNDING"].row_kind, shown["BS_FUNDING"].get("actual")), ("heading", None))
		self.assertEqual((shown["BS_LOANS"].actual, shown["BS_TOTAL_LONGTERM_LIAB"].actual), (0, 700))
		self.assertEqual((summary.balance_difference, summary.classification), (0, "Complete"))
		self.assertEqual([r.indent for r in rows if r.get("account") == acc("FB Loan")], [2])
		frappe.local.lang = "ar"
		self.addCleanup(setattr, frappe.local, "lang", "en")
		self.assertIn("قرض الحرم", [r.line for r in self.report()[0]])
		# another company, without this template, is not offered the line
		self.assertNotIn("BS_CAMPUS_LOAN", [o["value"] for o in template_lines()])
		self.assertIn("BS_CAMPUS_LOAN", [o["value"] for o in template_lines(bs_template=name)])

	def test_an_account_without_a_line_stays_in_the_total(self):
		doc = mapping()
		doc.bs_template = self.template("Campus Balance (test)", self.own_lines())
		doc.rules = [r for r in doc.rules if r.account != acc("FB Equipment")]
		doc.save()
		rows, summary, _n = self.report(show_detail=0)
		shown = {r.line_code: r.actual for r in rows}
		self.assertEqual((shown["BS_UNCL_ASSET"], shown["BS_TOTAL_ASSETS"]), (700, 1290))
		self.assertEqual((summary.classification, summary.balance_difference), ("Incomplete", 0))

	def test_rules_that_do_not_fit_are_refused(self):
		doc = mapping()
		next(r for r in doc.rules if r.account == acc("FB Loan")).report_line = "BS_CAMPUS_LOAN"
		self.assertRaisesRegex(frappe.ValidationError, "not a line of the template", doc.save)
		doc.reload()
		next(r for r in doc.rules if r.account == acc("FB Loan")).report_line = "BS_YEAR_PROFIT"
		self.assertRaisesRegex(frappe.ValidationError, "not a line of the template", doc.save)
		doc.reload()
		doc.bs_template = st.seed_manufacturing().name  # a Profit and Loss template
		self.assertRaisesRegex(frappe.ValidationError, "Active Balance Sheet template", doc.save)

	def test_structures_that_could_lose_an_amount_are_refused(self):
		lines = bt.built_in_lines()
		self.assertEqual(st.problems(st.BS, lines), [])
		total = {r.line_code: r.formula for r in lines if r.formula}
		cases = [
			("Circular formulas", replace(lines, "BS_TOTAL_CURRENT", formula="BS_CASH + BS_TOTAL_ASSETS")),
			("neither", [*lines, line("BS_NEW", "New", allowed_account_roots="Asset")]),
			("both", replace(lines, "BS_TOTAL_FINANCE", formula=total["BS_TOTAL_FINANCE"] + " + BS_CASH")),
			(
				"counted more than once",
				replace(lines, "BS_TOTAL_ASSETS", formula=total["BS_TOTAL_ASSETS"] + " + BS_CASH"),
			),
			("exactly one Profit for the Year", replace(lines, "BS_YEAR_PROFIT", system_role=None)),
			("does not fit a Mapped line", replace(lines, "BS_CAPITAL", system_role=bt.YEAR_PROFIT)),
			(
				"belongs to no total",
				replace(lines, "BS_TOTAL_ASSETS", formula="BS_TOTAL_NONCURRENT + BS_DIFFERENCE"),
			),
			("cannot be shown in a Balance Sheet", replace(lines, "BS_CASH", allowed_account_roots="Income")),
			("starts with BS_", [*lines, line("CASH_2", "Cash 2", allowed_account_roots="Asset")]),
			("duplicate Line Code", [*lines, dict(lines[0])]),
			("ratios", replace(lines, "BS_CASH", denominator_line="BS_TOTAL_ASSETS")),
		]
		for expected, bad in cases:
			found = st.problems(st.BS, bad)
			self.assertTrue(any(expected in p for p in found), f"{expected}: {found}")
