// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.query_reports["Advanced Profit and Loss"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1,
			default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "fiscal_year", label: __("Fiscal Year"), fieldtype: "Link", options: "Fiscal Year", reqd: 1,
			default: frappe.defaults.get_user_default("fiscal_year") },
		{ fieldname: "month", label: __("Up to Fiscal Month"), fieldtype: "Int", default: 12, reqd: 1,
			description: __("1 = first month of the fiscal year") },
		{ fieldname: "view", label: __("View"), fieldtype: "Select", options: "YTD\nMonth", default: "YTD", reqd: 1 },
		{ fieldname: "cost_center", label: __("Cost Center"), fieldtype: "MultiSelectList",
			get_data: (txt) => frappe.db.get_link_options("Cost Center", txt, { company: frappe.query_report.get_filter_value("company") }) },
		{ fieldname: "finance_book", label: __("Finance Book"), fieldtype: "Link", options: "Finance Book" },
		{ fieldname: "include_default_book_entries", label: __("Include Default FB Entries"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_plan", label: __("Show Plan"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_last_year", label: __("Show Last Year"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_detail", label: __("Show Accounts / Cost Centers"), fieldtype: "Check", default: 0 },
		{ fieldname: "check_native", label: __("Check against ERPNext P&L"), fieldtype: "Check", default: 1 },
	],
	formatter(value, row, column, data, default_formatter) {
		let out = default_formatter(value, row, column, data);
		if (!data) return out;
		if (data.row_kind === "total") out = `<b>${out}</b>`;
		if (column.fieldname === "favourable" && value) {
			out = `<span class="indicator-pill ${value === __("Favourable") ? "green" : "red"}">${out}</span>`;
		}
		if (column.fieldname === "actual" && data.row_kind === "detail" && data.account) {
			const f = frappe.query_report.get_filter_values();
			const args = { company: f.company, account: [data.account], from_date: data.from_date, to_date: data.to_date,
				cost_center: data.cost_center ? [data.cost_center] : undefined, categorize_by: "Categorize by Voucher (Consolidated)" };
			out = `<a href="#" onclick='frappe.set_route("query-report", "General Ledger", ${JSON.stringify(args)}); return false;'>${out}</a>`;
		}
		return out;
	},
};
