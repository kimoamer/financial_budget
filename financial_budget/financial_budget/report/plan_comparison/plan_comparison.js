// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

(() => {
	const version = (fieldname, label, extra = {}) => ({
		fieldname, label, fieldtype: "Link", options: "Plan Version",
		get_query: () => ({
			query: "financial_budget.financial_budget.report.plan_comparison.plan_comparison.get_versions",
			filters: { company: frappe.query_report.get_filter_value("company") },
		}),
		...extra,
	});
	const choice = (values) => values.map((value) => ({ value, label: __(value) }));

	frappe.query_reports["Plan Comparison"] = {
		filters: [
			{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1,
				default: frappe.defaults.get_user_default("Company") },
			version("plan_version", __("Plan Version"), { reqd: 1 }),
			{ fieldname: "view", label: __("View"), fieldtype: "Select", reqd: 1, default: "Plan and Actual",
				options: choice(["Plan and Actual", "How the Plan Was Built", "Months", "Compare Versions"]) },
			version("compare_with", __("Compare With"), { depends_on: "eval:doc.view=='Compare Versions'" }),
			{ fieldname: "group_by", label: __("Group By"), fieldtype: "Select", default: "Accounts",
				options: choice(["Accounts", "Cost Centers"]) },
			{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date" },
			{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date" },
			{ fieldname: "cost_center", label: __("Cost Center"), fieldtype: "MultiSelectList",
				get_data: (txt) => frappe.db.get_link_options("Cost Center", txt, {
					company: frappe.query_report.get_filter_value("company") }) },
		],
		tree: true,
		name_field: "label",
		initial_depth: 3,
		formatter(value, row, column, data, default_formatter) {
			const missing = ["Currency", "Percent"].includes(column.fieldtype) && data && !data[column.fieldname] && data[column.fieldname] !== 0;
			value = missing ? "" : default_formatter(value, row, column, data);
			if (!data) return value;
			if (column.fieldname === "effect" && data.difference) {
				const good = data.effect === __("Favourable");
				return `<span class="${good ? "text-success" : "text-danger"}">${value}</span>`;
			}
			return data.bold ? `<b>${value}</b>` : value;
		},
	};
})();
