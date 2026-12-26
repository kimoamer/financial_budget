// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Revenue Budget Mapping", {
	setup(frm) {
		const open = { company: () => frm.doc.company };
		frm.set_query("account", () => ({
			filters: { company: open.company(), is_group: 0, disabled: 0, root_type: ["in", ["Income", "Expense"]] },
		}));
		frm.set_query("cost_center", () => ({ filters: { company: open.company(), is_group: 0, disabled: 0 } }));
	},
	event(frm) {
		const unknown = {
			"Commercial Discount": ["match_item_group", "item_code", "sales_channel"],
			"Cost of Goods Sold": ["match_customer_group", "customer", "sales_channel"],
		};
		for (const field of unknown[frm.doc.event] || []) frm.set_value(field, null);
	},
});
