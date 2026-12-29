"""Test exports with both shapes of the Frappe v15 query report API."""

from copy import deepcopy

import frappe
from frappe.desk import query_report


def _export_query(form_params, csv_params, *, populate_response=False):
	"""Return the unmodified core export, without leaking a test request into the next test."""
	if populate_response:
		raise ValueError("Use dispatch to exercise a real export response")
	direct = getattr(query_report, "_export_query", None)
	if callable(direct):
		return direct(deepcopy(form_params), dict(csv_params), populate_response=False)

	# Earlier v15 only exposes the public endpoint. Keep its permission check and serializers.
	form = frappe._dict(deepcopy(form_params))
	form.setdefault("visible_idx", [])
	form.setdefault("applied_filters", {})
	form.export_in_background = 0
	for key in ("delimiter", "quoting"):
		if key in csv_params:
			form["csv_" + key] = csv_params[key]
	old_form, old_response = frappe.local.form_dict, frappe.local.response
	try:
		frappe.local.form_dict = form
		frappe.local.response = frappe._dict(docs=[])
		query_report.export_query()
		response = frappe.local.response
		name, dot, extension = response["filename"].rpartition(".")
		if not dot:
			raise ValueError("Missing file extension in the export response")
		return name, extension, response["filecontent"]
	finally:
		frappe.local.form_dict = old_form
		frappe.local.response = old_response
