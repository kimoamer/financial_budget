"""Regression tests for the optional compact statement headers and the native report columns."""

from itertools import product
from unittest import TestCase
from unittest.mock import patch

import frappe

from financial_budget.financial_budget.report.advanced_balance_sheet import advanced_balance_sheet as bs
from financial_budget.financial_budget.report.advanced_profit_and_loss import advanced_profit_and_loss as pl


def by_field(columns):
	return {c["fieldname"]: c for c in columns}


class TestCompactStatements(TestCase):
	def setUp(self):
		for report in (pl, bs):
			translate = patch.object(report, "_", str)
			translate.start()
			self.addCleanup(translate.stop)

	def test_timed_group_keeps_the_whole_name_and_scope(self):
		name = "R&D · مصر: Direct"
		month = "15-10-2026 - 31-10-2026"
		groups = [((("Company", "CC"), 0), f"{name} · {month}")]
		cols = by_field(pl.get_columns(groups, {"show_plan": 1, "show_ratios": 1}, "Selected Scope"))
		self.assertEqual(cols["g0_actual"]["header_group"], [name, month])
		self.assertEqual(cols["g0_actual"]["statement_leaf"], "Actual")
		self.assertEqual(cols["g0_actual"]["label"], f"{name} · {month}: Actual")
		self.assertEqual(cols["actual"]["header_group"], ["Total (Selected Scope)", "Total Period"])
		self.assertEqual(cols["plan_pct"]["header_group"], ["Total (Selected Scope)", "Ratio"])
		self.assertEqual(cols["variance"]["label"], "Total (Selected Scope): Variance (Actual - Plan)")

	def test_configured_and_period_only_labels_stay_intact(self):
		for key, label in [(("column", "A"), "Unit · East: A"), (("period", 0), "Oct 2026")]:
			cols = by_field(pl.get_columns([(key, label)]))
			self.assertEqual(cols["g0_actual"]["header_group"], [label])
			self.assertEqual(list(cols), ["line", "g0_actual", "actual"])
		self.assertNotIn("header_group", by_field(pl.get_columns())["actual"])

	def test_university_plan_and_reference_columns_keep_their_export_order(self):
		groups = [
			(("column", "PHARMACY"), "Pharmacy"),
			(("column", "RESEARCH"), "Research (reference, not in Total)"),
		]
		flags = dict(show_plan=1, show_last_year=1, show_ratios=1)
		cols = by_field(pl.get_columns(groups, flags, "Selected Scope"))
		# The university report has Plan % for the total only.
		measures = ("last_year", "plan", "actual", "variance", "variance_pct", "growth_pct", "actual_pct")
		self.assertEqual(
			list(cols),
			[
				"line",
				*(f"g{i}_{field}" for i in range(2) for field in measures),
				*measures[:-1],
				"ratio_base",
				"plan_pct",
				"actual_pct",
				"ly_pct",
			],
		)
		self.assertEqual(cols["g1_plan"]["header_group"], [groups[1][1]])
		self.assertEqual(cols["g1_plan"]["label"], groups[1][1] + ": Plan")
		self.assertEqual(cols["plan"]["label"], "Total (Selected Scope): Plan")

	def test_filter_combinations_keep_technical_fields_out_of_native_exports(self):
		for plan, ly, ratios in product((False, True), repeat=3):
			flags = dict(show_plan=plan, show_last_year=ly, show_ratios=ratios)
			cols = by_field(pl.get_columns([(("A",), "A")], {k: 1 for k, v in flags.items() if v}))
			self.assertTrue(cols["line"]["sticky"])
			self.assertTrue(set(cols).isdisjoint(pl.TECHNICAL_FIELDS))
			self.assertEqual("g0_variance_pct" in cols, plan)
			self.assertEqual("growth_pct" in cols, ly)
			self.assertEqual("g0_actual_pct" in cols, ratios)
			self.assertEqual("ly_pct" in cols, ly and ratios)
			self.assertEqual("plan_pct" in cols, plan and ratios)
			self.assertEqual(cols["actual"]["options"], "currency")

	def test_variance_uses_engine_verdict_and_thousands_preserve_percentages(self):
		rows = [
			{"row_kind": "total", "variance": 5000, "variance_pct": 25, "favourable": "Unfavourable"},
			{"row_kind": "detail", "variance": 5000, "variance_pct": None, "favourable": "Favourable"},
		]
		with (
			patch.object(pl, "income_statement") as engine,
			patch.object(pl, "_message", return_value=""),
			patch.object(pl, "_report_summary", return_value=[]),
			patch.object(frappe, "has_permission", return_value=True),
		):
			engine.build.return_value = rows, frappe._dict(currency="EGP"), [], None, [(("A",), "A")]
			cols, data = pl.execute(dict(company="A", from_date="2026-10-01", show_plan=1, in_thousands=1))[:2]
		self.assertIn("EGP '000", cols[0]["label"])
		self.assertEqual((data[0]["variance"], data[0]["variance_pct"]), (5, 25))
		self.assertEqual(data[0]["statement_aggregate"], "'Total'")
		self.assertEqual(data[0]["cell_states"]["variance_pct"]["state"], "bad")
		self.assertEqual(data[1]["cell_states"], {"variance": {"state": "good", "reason": "Favourable"}})

	def test_balance_date_and_month_ends_across_years(self):
		filters = frappe._dict(from_date="2026-12-10", date="2027-02-28", show_last_year=1)
		months = bs.month_ends(filters)
		cols = by_field(bs.get_columns(filters, months))
		self.assertEqual([str(d) for d in months], ["2026-12-31", "2027-01-31"])
		for i, end in enumerate(months):
			col = cols[f"m{i}"]
			self.assertEqual(col["header_group"], [f"Month End · {end.year}"])
			self.assertEqual(col["statement_leaf"], bs.formatdate(end, "MMM"))
			self.assertEqual(col["label"], bs.formatdate(end, "MMM YYYY"))
		self.assertEqual(cols["actual"]["header_group"], ["Balance Date · " + bs.formatdate(filters.date)])
		self.assertEqual(cols["last_year"]["header_group"], cols["actual"]["header_group"])
		self.assertTrue({"plan", "plan_status", "variance"}.isdisjoint(cols))
		self.assertEqual(cols["account"]["options"], "Account")
