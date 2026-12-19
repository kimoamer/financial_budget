// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Plan Release", {
	setup(frm) {
		frm.set_query("plan_version", () => ({ filters: { docstatus: 1, plan_type: "Budget" } }));
	},

	refresh(frm) {
		frm.set_intro(""); // a save refreshes more than once
		if (frm.is_new()) {
			frm.set_intro(__("Choose an approved plan and save. Nothing changes until you submit."), "blue");
			return;
		}
		const text = {
			Blocked: [__("This plan cannot be released yet. See what to resolve below."), "orange"],
			Ready: [frm.doc.previous_release
				? __("Submitting replaces the limits of {0} with these.", [frm.doc.previous_release])
				: __("Submitting puts these limits in force."), "blue"],
			Active: [__("These limits are in force. Cancelling this release puts the ones before it back."), "green"],
		}[frm.doc.status];
		if (text) frm.set_intro(...text);
		if (frm.doc.status === "Blocked") frm.page.clear_primary_action();
		if (frm.doc.docstatus === 0 && frm.is_dirty()) frm.page.set_primary_action(__("Save"), () => { frm.save(); });
	},
});
