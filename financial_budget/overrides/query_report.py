"""Scoped overrides of frappe.desk.query_report.get_script, run and export_query.

Each delegates to the previous implementation (another app's override or Frappe's own, so
permission checks stay intact). get_script appends the budget filter script for the three
standard financial reports only; run and export_query do not give a limited user the prepared result
that another user has of a report of this app; export_query freezes the header row and the Line column of
the Advanced Profit and Loss Excel file only. Every other report is returned untouched.
"""

import json
import os
from io import BytesIO

import frappe
from frappe import _

from financial_budget.financial_budget import access

METHOD = "frappe.desk.query_report.get_script"
OURS = "financial_budget.overrides.query_report.get_script"
TARGETS = ("Profit and Loss Statement", "Balance Sheet", "Cash Flow")
EXPORT = "frappe.desk.query_report.export_query"
OURS_EXPORT = "financial_budget.overrides.query_report.export_query"
RUN = "frappe.desk.query_report.run"
OURS_RUN = "financial_budget.overrides.query_report.run"
FROZEN = "Advanced Profit and Loss"  # and the Custom Reports saved from it
_JS_PATH = os.path.join(os.path.dirname(__file__), "..", "public", "js", "financial_report_budget.js")


def previous_method(method=METHOD, ours=OURS):
	"""The override registered before ours, else Frappe's original."""
	chain = frappe.get_hooks("override_whitelisted_methods", {}).get(method, [])
	if ours in chain:
		before = chain[: chain.index(ours)]
		if before:
			return frappe.get_attr(before[-1])
	from frappe.desk import query_report

	return getattr(query_report, method.rsplit(".", 1)[1])


def conflicts():
	"""Overrides registered after ours win and hide the budget filters."""
	chain = frappe.get_hooks("override_whitelisted_methods", {}).get(METHOD, [])
	return chain[chain.index(OURS) + 1 :] if OURS in chain else []


@frappe.whitelist()
def get_script(report_name: str):
	result = previous_method()(report_name)
	if report_name not in TARGETS or not isinstance(result, dict) or not result.get("script"):
		return result

	from financial_budget.financial_budget.report_integration import get_settings, is_enabled

	if not is_enabled(report_name):
		return result

	settings = get_settings()
	config = {
		"comparison": settings.default_comparison_mode or "Per Period",
		"show_variance_pct": int(settings.show_variance_pct_by_default or 0),
	}
	with open(_JS_PATH) as f:
		js = f.read()
	result = dict(result)
	result["script"] += (
		f"\n\n{js}\nfinancial_budget.setup_report({json.dumps(report_name)}, {json.dumps(config)});"
		"\n//# sourceURL=financial_report_budget.js"
	)
	return result


@frappe.whitelist()
@frappe.read_only()
def run(report_name, filters=None, **more):
	access.check_prepared(report_name, filters)
	return frappe.call(previous_method(RUN, OURS_RUN), report_name=report_name, filters=filters, **more)


@frappe.whitelist()
def export_query():
	report = frappe.form_dict.get("report_name")
	access.check_prepared(report, frappe.form_dict.get("filters"))
	result = previous_method(EXPORT, OURS_EXPORT)()
	response = frappe.response
	if (
		response.get("type") == "binary"
		and str(response.get("filename", "")).endswith(".xlsx")
		and FROZEN in (report, frappe.db.get_value("Report", report, "reference_report"))
	):
		response["filecontent"] = freeze_line_column(response["filecontent"])
	return result


def freeze_line_column(content):
	"""Freeze the column header row and the Line column. The header follows the optional filter rows,
	so it is found by its Line label (with or without the unit). Values and layout are unchanged."""
	import openpyxl

	book = openpyxl.load_workbook(BytesIO(content))
	sheet = book.active
	line = _("Line")
	for row in range(1, min(sheet.max_row, 100) + 1):
		if str(sheet.cell(row, 1).value or "").startswith(line):
			sheet.freeze_panes = sheet.cell(row + 1, 2)
			out = BytesIO()
			book.save(out)
			return out.getvalue()
	return content
