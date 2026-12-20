// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

const FSM = "financial_budget.financial_budget.doctype.financial_statement_mapping.financial_statement_mapping";

frappe.ui.form.on("Financial Statement Mapping", {
	setup(frm) {
		// offer only the mapping company's accounts and cost centers in the rules
		frm.set_query("account", "rules", () => ({ filters: { company: frm.doc.company } }));
		frm.set_query("cost_center", "rules", () => ({ filters: { company: frm.doc.company } }));
		frm.set_query("pl_template", () => ({ filters: { statement_type: "Profit and Loss", status: "Active" } }));
		frm.set_query("bs_template", () => ({ filters: { statement_type: "Balance Sheet", status: "Active" } }));
		// temporary allocation: leaf, enabled cost centers of the mapping company
		for (const field of ["source_cost_center", "target_cost_center"]) {
			frm.set_query(field, "allocation_rules", () => ({
				filters: { company: frm.doc.company, is_group: 0, disabled: 0 },
			}));
		}
	},
	refresh(frm) {
		load_lines(frm);
	},
	bs_template: (frm) => frm.events.pl_template(frm),
	pl_template(frm) {
		load_lines(frm);
		if (frm.is_new()) return;
		// preview only: rules are never deleted or remapped automatically; saving refuses misfits
		frappe.call(`${FSM}.template_compatibility`, {
			name: frm.doc.name, template: frm.doc.pl_template || null, bs_template: frm.doc.bs_template || null })
			.then(({ message: fit }) => {
				const list = (rows, why) => rows.map((r) => `<li>${__("Row {0}", [r.idx])}: ${frappe.utils.escape_html(r.account)} → ${r.report_line} ${why(r)}</li>`).join("");
				const bad = fit.missing.length + fit.invalid_root.length;
				frappe.msgprint({
					title: __("Template change: compatibility"),
					indicator: bad ? "orange" : "green",
					message: `<p>${__("Compatible P&L rules: {0}. Compatible Balance Sheet rules: {1}.", [fit.compatible.length, fit.balance_sheet.length])}</p>`
						+ (bad ? `<p>${__("Rules requiring remapping before saving:")}</p><ul>`
							+ list(fit.missing, () => __("(line not in the template)"))
							+ list(fit.invalid_root, (r) => __("({0} account not allowed)", [__(r.root_type || "?")])) + "</ul>" : ""),
				});
			});
	},
});

frappe.ui.form.on("Financial Statement Mapping Rule", {
	account: filter_lines,
	form_render: filter_lines,
});

frappe.ui.form.on("Financial Statement Allocation Rule", {
	allocation_scope(frm, cdt, cdn) {
		// the line belongs to Specific Report Lines only; the server refuses it on another scope
		const row = locals[cdt][cdn];
		if (row.allocation_scope !== "Specific Report Lines" && row.report_line) {
			frappe.model.set_value(cdt, cdn, "report_line", "");
		}
	},
});

function load_lines(frm) {
	frappe.call(`${FSM}.template_lines`, { template: frm.doc.pl_template || null, bs_template: frm.doc.bs_template || null }).then(({ message }) => {
		frm._report_lines = message;
		set_options(frm, message);
	});
}

function set_options(frm, lines) {
	const options = (list) => list.map((l) => ({ value: l.value, label: l.label }));
	frm.fields_dict.rules.grid.update_docfield_property("report_line", "options", options(lines));
	// an allocation scope names P&L lines only
	const pl = lines.filter((l) => l.roots.some((r) => ["Income", "Expense"].includes(r)));
	frm.fields_dict.allocation_rules.grid.update_docfield_property("report_line", "options", options(pl));
}

// only the lines that accept the row's account root, set on that row's own controls (the grid-wide
// list stays complete for the other rows); the server checks the root again on save
function filter_lines(frm, cdt, cdn) {
	const row = locals[cdt][cdn];
	if (!frm._report_lines) return;
	const apply = (root) => {
		const options = frm._report_lines
			.filter((l) => !root || l.roots.includes(root))
			.map((l) => ({ value: l.value, label: l.label }));
		const grid_row = frm.fields_dict.rules.grid.grid_rows_by_docname[cdn];
		for (const field of [grid_row?.grid_form?.fields_dict?.report_line, grid_row?.on_grid_fields_dict?.report_line]) {
			if (!field) continue;
			field.df = { ...field.df, options };
			field.set_data(options);
		}
	};
	if (!row.account) return apply(null);
	frappe.db.get_value("Account", row.account, "root_type").then(({ message }) => apply(message && message.root_type));
}
