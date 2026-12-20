// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Intercompany Matching", {
	refresh(frm) {
		frm.set_intro(""); // a save refreshes more than once
		frm.trigger("reporting_group");
		if (frm.is_new()) {
			frm.set_intro(__("Choose the group and the month, and save to compare both sides. Nothing is posted."), "blue");
			return;
		}
		const text = {
			Blocked: [__("This matching cannot be approved yet. See what to resolve below."), "orange"],
			Ready: [__("Submitting lets the Group Statement take these amounts off."), "blue"],
			Active: [__("The Group Statement of {0} takes these amounts off.", [frappe.datetime.str_to_user(frm.doc.to_date)]), "green"],
		}[frm.doc.status];
		if (text) frm.set_intro(...text);
		if (frm.doc.status === "Blocked") frm.page.clear_primary_action();
		if (frm.doc.docstatus === 0 && frm.is_dirty()) frm.page.set_primary_action(__("Save"), () => { frm.save(); });
		frm.add_custom_button(__("Group Statement"), () => {
			const { reporting_group, fiscal_year, month } = frm.doc;
			frappe.set_route("query-report", "Group Statement", { reporting_group, fiscal_year, month });
		});
	},

	reporting_group(frm) {
		if (!frm.doc.reporting_group) return;
		frappe.db.get_value("Reporting Group", frm.doc.reporting_group, ["pl_template", "bs_template"])
			.then((r) => frappe.xcall("financial_budget.financial_budget.doctype.reporting_group.reporting_group.line_options", r.message))
			.then((lines) => frm.fields_dict.entries.grid.update_docfield_property("group_line", "options", lines));
	},
});
