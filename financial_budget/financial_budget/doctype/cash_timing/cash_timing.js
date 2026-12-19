// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Cash Timing", {
	setup(frm) {
		const roots = ["in", ["Asset", "Liability", "Equity"]];
		const accounts = (filters) => () => ({ filters: { company: frm.doc.company, is_group: 0, ...filters } });
		frm.set_query("cash_account", accounts({ account_type: ["in", ["Cash", "Bank"]] }));
		frm.set_query("receivable_account", accounts({ account_type: "Receivable" }));
		frm.set_query("payable_account", accounts({ account_type: "Payable" }));
		frm.set_query("retained_account", accounts({ root_type: "Equity" }));
		frm.set_query("tax_account", accounts({ root_type: roots }));
		frm.set_query("balance_account", "rules", accounts({ root_type: roots }));
		frm.set_query("account", "rules", () => ({
			filters: { company: frm.doc.company, root_type: ["in", ["Income", "Expense"]] },
		}));
	},

	onload(frm) {
		if (!frappe.model.can_read("Liquidity Category")) return; // free text without Cash Management
		frappe.db.get_list("Liquidity Category", { filters: { enabled: 1 }, pluck: "name", limit: 0 }).then((names) => {
			for (const field of ["receivable_category", "payable_category", "tax_category"]) {
				frm.set_df_property(field, "options", names);
			}
			frm.fields_dict.rules.grid.update_docfield_property("category", "options", names);
		});
	},
});
