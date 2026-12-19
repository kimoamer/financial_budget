// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Reporting Group", {
	setup(frm) {
		const template = (statement_type) => () => ({ filters: { statement_type, status: "Active" } });
		frm.set_query("pl_template", template("Profit and Loss"));
		frm.set_query("bs_template", template("Balance Sheet"));
		const members = () => ({ filters: { name: ["in", (frm.doc.companies || []).map((r) => r.company)] } });
		for (const table of ["lines", "accounts"]) frm.set_query("company", table, members);
		frm.set_query("counterpart", "accounts", members);
		frm.set_query("account", "accounts", (doc, cdt, cdn) => ({
			filters: { company: locals[cdt][cdn].company, is_group: 0 },
		}));
	},

	refresh(frm) {
		frm.trigger("line_options");
		if (frm.is_new()) return;
		frm.add_custom_button(__("List Missing Lines"), () =>
			frm.call("add_missing_lines").then((r) => {
				frappe.show_alert(r.message
					? __("{0} lines added. Choose the line of the group where it is empty.", [r.message])
					: __("Every line is listed or the same as in the group."));
				frm.reload_doc();
			})
		);
		frm.add_custom_button(__("Group Statement"), () =>
			frappe.set_route("query-report", "Group Statement", { reporting_group: frm.doc.name })
		);
	},

	pl_template: (frm) => frm.trigger("line_options"),
	bs_template: (frm) => frm.trigger("line_options"),

	line_options(frm) {
		const { pl_template, bs_template } = frm.doc;
		frappe.xcall("financial_budget.financial_budget.doctype.reporting_group.reporting_group.line_options", { pl_template, bs_template })
			.then((lines) => {
				frm.set_df_property("translation_line", "options", lines.filter((l) => l.equity));
				frm.fields_dict.lines.grid.update_docfield_property("group_line", "options", lines);
			});
	},
});
