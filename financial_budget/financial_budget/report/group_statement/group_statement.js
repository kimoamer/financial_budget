// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.query_reports["Group Statement"] = {
	filters: [
		{ fieldname: "reporting_group", label: __("Reporting Group"), fieldtype: "Link", options: "Reporting Group", reqd: 1 },
		{ fieldname: "statement", label: __("Statement"), fieldtype: "Select", default: "Profit and Loss", reqd: 1,
			options: [{ value: "Profit and Loss", label: __("Profit and Loss") }, { value: "Balance Sheet", label: __("Balance Sheet") }] },
		{ fieldname: "fiscal_year", label: __("Fiscal Year"), fieldtype: "Link", options: "Fiscal Year", reqd: 1,
			default: frappe.defaults.get_user_default("fiscal_year") },
		{ fieldname: "month", label: __("Up to Fiscal Month"), fieldtype: "Int", default: 12, reqd: 1,
			description: __("1 = first month of the fiscal year") },
		{ fieldname: "companies", label: __("Companies"), fieldtype: "MultiSelectList",
			get_data: (txt) => frappe.db.get_link_options("Company", txt) },
		{ fieldname: "measure", label: __("Figures"), fieldtype: "Select", default: "Actual",
			options: [{ value: "Actual", label: __("Actual") }, { value: "Plan", label: __("Plan") }] },
		{ fieldname: "show_detail", label: __("Show Accounts"), fieldtype: "Check" },
	],

	formatter(value, row, column, data, format) {
		const text = format(value, row, column, data);
		return data?.bold ? `<b>${text}</b>` : text;
	},

	onload(report) {
		report.page.add_inner_button(__("Intercompany Matching"), () => {
			const { reporting_group, fiscal_year, month } = report.get_values();
			frappe.set_route("List", "Intercompany Matching", { reporting_group, fiscal_year, month });
		});
	},
};
