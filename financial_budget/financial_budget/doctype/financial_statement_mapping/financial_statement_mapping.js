// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Financial Statement Mapping", {
	setup(frm) {
		// offer only the mapping company's accounts and cost centers in the rules
		frm.set_query("account", "rules", () => ({ filters: { company: frm.doc.company } }));
		frm.set_query("cost_center", "rules", () => ({ filters: { company: frm.doc.company } }));
		// temporary allocation: leaf, enabled cost centers of the mapping company
		for (const field of ["source_cost_center", "target_cost_center"]) {
			frm.set_query(field, "allocation_rules", () => ({
				filters: { company: frm.doc.company, is_group: 0, disabled: 0 },
			}));
		}
	},
});
