// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

const FST = "financial_budget.financial_budget.doctype.financial_statement_template.financial_statement_template";

frappe.ui.form.on("Financial Statement Template", {
	refresh(frm) {
		if (frm.is_new()) return;
		const draft = frm.doc.status === "Draft";
		// a published version keeps its identity and lines; only Status (and the description) change
		frm.toggle_enable(["template_name", "statement_type", "version", "lines"], draft);
		frm.add_custom_button(__("Validate Template"), () =>
			frappe.call(`${FST}.validate_template`, { name: frm.doc.name }).then(({ message }) =>
				message.length
					? frappe.msgprint({ title: __("To fix before activation"), message: message.join("<br>"), indicator: "orange" })
					: frappe.show_alert({ message: __("No problems"), indicator: "green" })
			)
		);
		frm.add_custom_button(__("Preview Statement"), () =>
			frappe.call(`${FST}.preview`, { name: frm.doc.name }).then(({ message }) =>
				frappe.msgprint({ title: __("Preview: {0}", [frm.doc.name]), message, wide: true })
			)
		);
		if (draft) {
			frm.add_custom_button(__("Activate Template"), () =>
				frappe.confirm(__("Once active, the lines of this version are fixed. Activate?"), () =>
					frappe.call(`${FST}.activate`, { name: frm.doc.name }).then(() => frm.reload_doc())
				)
			);
			frm.add_custom_button(__("Import Statement Lines"), () => import_dialog(frm));
		}
		frm.add_custom_button(__("Duplicate as New Version"), () => {
			const d = new frappe.ui.Dialog({
				title: __("New version of {0}", [frm.doc.name]),
				fields: [
					{ fieldname: "template_name", fieldtype: "Data", label: __("Template Name"), reqd: 1 },
					{ fieldname: "version", fieldtype: "Data", label: __("Version"), reqd: 1 },
				],
				primary_action(v) {
					frappe.call(`${FST}.new_version`, { name: frm.doc.name, ...v }).then(({ message }) => {
						d.hide();
						frappe.set_route("Form", "Financial Statement Template", message);
					});
				},
			});
			d.show();
		});
	},
});

function import_dialog(frm) {
	const d = new frappe.ui.Dialog({
		title: __("Import Statement Lines"),
		fields: [
			{
				fieldname: "text",
				fieldtype: "Code",
				label: __("CSV"),
				reqd: 1,
				description: __("First row: line_code,line_label,arabic_label,line_type,system_role,parent_line,allowed_account_roots,display_sign,formula,numerator_line,denominator_line,ratio_label,indent,hide_if_zero,highlight,detail_only (any subset; line_code required)."),
			},
			{ fieldname: "replace", fieldtype: "Check", label: __("Replace the current lines") },
		],
		primary_action(v) {
			frappe.call(`${FST}.import_lines`, { name: frm.doc.name, ...v }).then(({ message }) => {
				d.hide();
				frappe.show_alert({ message: __("{0} lines imported", [message]), indicator: "green" });
				frm.reload_doc();
			});
		},
	});
	d.show();
}
