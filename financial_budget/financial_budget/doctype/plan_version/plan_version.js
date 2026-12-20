// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.ui.form.on("Plan Version", {
	setup(frm) {
		const accounts = () => ({ filters: { company: frm.doc.company, root_type: ["in", ["Income", "Expense"]] } });
		const centers = () => ({ filters: { company: frm.doc.company } });
		for (const table of ["rules", "adjustments", "exclusions"]) frm.set_query("account", table, accounts);
		for (const table of ["rules", "adjustments"]) frm.set_query("cost_center", table, centers);
		frm.set_query("voucher_type", "exclusions", () => ({ filters: { istable: 0, is_submittable: 1 } }));
		frm.set_query("voucher_no", "exclusions", () => ({ filters: { docstatus: 1, company: frm.doc.company } }));
	},

	refresh(frm) {
		frm.set_intro(""); // a save refreshes more than once
		if (frm.is_new()) {
			frm.set_intro(__("Choose the year and the last closed month, then save: the plan is calculated from the ledger."), "blue");
			return;
		}
		const { docstatus, status } = frm.doc;
		const text = {
			Blocked: [__("This plan cannot be approved yet. See what to resolve below."), "orange"],
			Calculated: [__("Every save calculates the plan again. Send it for review when it is ready."), "blue"],
			"Under Review": [__("Waiting for approval. Any change takes it back to the preparer."), "yellow"],
		}[status];
		if (docstatus === 0 && text) frm.set_intro(...text);

		const report = (view, more = {}) => frappe.set_route("query-report", "Plan Comparison", {
			company: frm.doc.company, plan_version: frm.doc.name, view, ...more });
		frm.add_custom_button(__("Plan and Actual"), () => report("Plan and Actual"), __("View"));
		frm.add_custom_button(__("How the Plan Was Built"), () => report("How the Plan Was Built"), __("View"));
		frm.add_custom_button(__("Months"), () => report("Months"), __("View"));
		if (frm.doc.parent_version) {
			frm.add_custom_button(__("Changes From {0}", [frm.doc.parent_version]), () =>
				report("Compare Versions", { compare_with: frm.doc.parent_version }), __("View"));
		}
		frm.add_custom_button(__("Test the Baselines"), () => frm.events.test_baselines(frm), __("View"));

		if (docstatus === 0 && status === "Calculated" && !frm.is_dirty() && frm.perm[0].write) {
			frm.add_custom_button(__("Send for Review"), () => {
				frm.call({ method: "send_for_review", doc: frm.doc, freeze: true }).then(() => frm.reload_doc());
			}).addClass("btn-primary");
		}
		// approving is for a reviewed plan only
		if (docstatus === 0 && status !== "Under Review") frm.page.clear_primary_action();
		if (docstatus === 0 && frm.is_dirty()) frm.page.set_primary_action(__("Save"), () => frm.save());
		if (docstatus === 1) {
			frappe.db.get_value("Plan Release", { plan_version: frm.doc.name, status: "Active" }, "name").then(({ message }) => {
				if (message?.name) frm.set_intro(__("The limits in force come from this plan: {0}.", [message.name]), "green");
				else if (frm.doc.plan_type === "Budget" && frappe.model.can_create("Plan Release")) {
					frm.add_custom_button(__("Release the Limits"), () => {
						frappe.new_doc("Plan Release", { plan_version: frm.doc.name });
					});
				}
			});
			frm.add_custom_button(__("New Version"), () => {
				frm.call({ method: "new_version", doc: frm.doc, freeze: true })
					.then(({ message }) => frappe.set_route("Form", "Plan Version", message));
			});
		}
	},

	method: (frm) => frm.events.clear_reference(frm),
	cutoff_date: (frm) => frm.events.clear_reference(frm),
	fiscal_year: (frm) => frm.events.clear_reference(frm),
	clear_reference(frm) {
		frm.set_value({ reference_from: null, reference_to: null });
	},

	test_baselines(frm) {
		frm.call({ method: "compare_baselines", doc: frm.doc, freeze: true }).then(({ message }) => {
			const rows = Object.entries(message.error).map(([method, error]) => {
				const amount = error === null ? __("Not enough closed months") : format_currency(error, frm.doc.currency);
				const share = error === null || !message.size ? "" : `${((error / message.size) * 100).toFixed(1)}%`;
				return `<tr><td>${__(method)}</td><td class="text-right">${amount}</td><td class="text-right">${share}</td></tr>`;
			});
			frappe.msgprint({
				title: __("Test the Baselines"),
				message: `<p>${__("Each baseline estimates {0} to {1} without seeing them. The lower the error, the closer it was.",
					[frappe.datetime.str_to_user(message.from_date), frappe.datetime.str_to_user(message.to_date)])}</p>
					<table class="table table-bordered"><thead><tr><th>${__("Baseline")}</th><th class="text-right">${__("Error")}</th>
					<th class="text-right">${__("Of the Amounts")}</th></tr></thead><tbody>${rows.join("")}</tbody></table>`,
			});
		});
	},
});
