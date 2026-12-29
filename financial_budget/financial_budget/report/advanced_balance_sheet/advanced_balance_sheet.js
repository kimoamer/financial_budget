// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.query_reports["Advanced Balance Sheet"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1,
			default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "date", label: __("Balance Date"), fieldtype: "Date", reqd: 1, default: frappe.datetime.month_end() },
		{ fieldname: "from_date", label: __("Monthly Columns From"), fieldtype: "Date",
			description: __("Adds the balance at the end of each month before the Balance Date") },
		{ fieldname: "finance_book", label: __("Finance Book"), fieldtype: "Link", options: "Finance Book" },
		{ fieldname: "include_default_book_entries", label: __("Include Default FB Entries"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_plan", label: __("Show Plan"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_last_year", label: __("Show Last Year (same date)"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_detail", label: __("Show Accounts"), fieldtype: "Check", default: 0 },
	],
	formatter(value, row, column, data, default_formatter) {
		let out = default_formatter(value, row, column, data);
		if (data && data.bold) out = `<b>${out}</b>`;
		if (data && column.fieldname === "actual" && data.row_kind === "detail" && data.account) {
			const f = frappe.query_report.get_filter_values();
			const args = { company: f.company, account: [data.account], to_date: f.date, from_date: f.date,
				categorize_by: "Categorize by Voucher (Consolidated)" };
			const route = JSON.stringify(args).replace(/&/g, "&amp;").replace(/'/g, "&#39;")
				.replace(/</g, "&lt;").replace(/>/g, "&gt;");
			out = `<a href="#" onclick='frappe.set_route("query-report", "General Ledger", ${route}); return false;'>${out}</a>`;
		}
		return out;
	},
};

// {% include "financial_budget/financial_budget/report/statement_grid.js" %}
frappe.setup_budget_statement?.(frappe.query_reports["Advanced Balance Sheet"]);
