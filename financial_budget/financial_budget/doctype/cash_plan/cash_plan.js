// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Cash Plan", {
	setup(frm) {
		frm.set_query("plan_version", () => ({ filters: { docstatus: ["<", 2] } }));
		frm.set_query("account", "items", () => ({
			filters: {
				company: frm.doc.company,
				is_group: 0,
				root_type: ["in", ["Asset", "Liability", "Equity"]],
				account_type: ["not in", ["Cash", "Bank"]],
			},
		}));
		frm.set_df_property("to_treasury", "hidden", !frappe.boot.versions?.erpnext_cash_management);
	},

	onload(frm) {
		if (!frappe.model.can_read("Liquidity Category")) return; // free text without Cash Management
		frappe.db.get_list("Liquidity Category", { filters: { enabled: 1 }, pluck: "name", limit: 0 }).then((names) => {
			frm.fields_dict.items.grid.update_docfield_property("category", "options", names);
		});
	},

	plan_version(frm) {
		if (!frm.doc.plan_version) return frm.set_value("company", null);
		return frappe.db.get_value("Plan Version", frm.doc.plan_version, ["company", "currency"])
			.then((r) => frm.set_value(r.message));
	},

	refresh(frm) {
		frm.set_intro(""); // a save refreshes more than once
		if (frm.is_new()) {
			frm.set_intro(__("Choose a plan and save to see its cash by month. Nothing changes until you submit."), "blue");
			return;
		}
		const text = {
			Blocked: [__("These figures cannot be put in force yet. See what to resolve below."), "orange"],
			Ready: [frm.doc.previous_plan
				? __("Submitting replaces the figures of {0} with these.", [frm.doc.previous_plan])
				: __("Submitting puts these figures in the plan column of the balance sheet and cash flow."), "blue"],
			Active: [__("These figures are in force. Cancelling this cash plan puts the ones before it back."), "green"],
		}[frm.doc.status];
		if (text) frm.set_intro(...text);
		if (frm.doc.status === "Blocked") frm.page.clear_primary_action();
		if (frm.doc.docstatus === 0 && frm.is_dirty()) frm.page.set_primary_action(__("Save"), () => { frm.save(); });
		if (frm.doc.cash_budget) {
			frm.add_custom_button(__("Cash Budget"), () => frappe.set_route("Form", "Cash Budget", frm.doc.cash_budget));
		}
	},
});
