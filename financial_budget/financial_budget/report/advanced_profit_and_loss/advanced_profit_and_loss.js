// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

frappe.query_reports["Advanced Profit and Loss"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1,
			default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "fiscal_year", label: __("Fiscal Year"), fieldtype: "Link", options: "Fiscal Year", reqd: 1,
			default: frappe.defaults.get_user_default("fiscal_year") },
		{ fieldname: "month", label: __("Up to Fiscal Month"), fieldtype: "Int", default: 12, reqd: 1,
			description: __("1 = first month of the fiscal year") },
		{ fieldname: "view", label: __("Period"), fieldtype: "Select", options: "YTD\nMonth", default: "YTD", reqd: 1 },
		{ fieldname: "group_by", label: __("Columns By"), fieldtype: "Select", default: "Combined",
			options: [
				{ value: "Combined", label: __("Combined") }, { value: "Company", label: __("Company") },
				{ value: "Business Unit", label: __("Business Unit") }, { value: "Cost Center", label: __("Cost Center") },
				{ value: "Period", label: __("Period") },
			] },
		{ fieldname: "cc_level", label: __("Cost Center Level"), fieldtype: "Int", default: 0,
			description: __("0 = each cost center as posted; 1 = business units; 2 = one level below"),
			depends_on: "eval:doc.group_by == 'Cost Center'" },
		{ fieldname: "periodicity", label: __("Periodicity"), fieldtype: "Select", default: "Monthly",
			options: [{ value: "Monthly", label: __("Monthly") }, { value: "Quarterly", label: __("Quarterly") },
				{ value: "Yearly", label: __("Yearly") }],
			depends_on: "eval:doc.group_by == 'Period'" },
		{ fieldname: "scope", label: __("Reporting Scope"), fieldtype: "Small Text", hidden: 1 },
		{ fieldname: "cost_center", label: __("Cost Center"), fieldtype: "MultiSelectList",
			get_data: (txt) => frappe.db.get_link_options("Cost Center", txt, { company: frappe.query_report.get_filter_value("company") }) },
		{ fieldname: "finance_book", label: __("Finance Book"), fieldtype: "Link", options: "Finance Book" },
		{ fieldname: "include_default_book_entries", label: __("Include Default FB Entries"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_plan", label: __("Show Plan"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_last_year", label: __("Show Last Year"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_ratios", label: __("Show Ratios"), fieldtype: "Check", default: 1 },
		{ fieldname: "show_detail", label: __("Show Accounts / Cost Centers"), fieldtype: "Check", default: 0 },
		{ fieldname: "check_native", label: __("Check against ERPNext P&L"), fieldtype: "Check", default: 1 },
		{ fieldname: "allocation_view", label: __("Allocation View"), fieldtype: "Select", default: "Original Cost Centers",
			options: [{ value: "Original Cost Centers", label: __("Original Cost Centers") },
				{ value: "After Temporary Allocation", label: __("After Temporary Allocation") }],
			hidden: 1 },
	],
	onload(report) {
		// the Allocation View filter is offered only where a temporary allocation is configured
		frappe.db.count("Financial Statement Mapping", { filters: { enable_temporary_allocation: 1 } })
			.then((n) => n && report.get_filter("allocation_view").toggle(true))
			.catch(() => null);
		report.page.add_inner_button(__("Reporting Scope"), () => financial_budget_scope_dialog(report));
		report.page.add_inner_button(__("Clear Scope"), () => report.set_filter_value("scope", ""));
	},
	formatter(value, row, column, data, default_formatter) {
		let out = default_formatter(value, row, column, data);
		if (!data) return out;
		if (data.row_kind === "total") out = `<b>${out}</b>`;
		if (column.fieldname === "favourable" && value) {
			out = `<span class="indicator-pill ${value === __("Favourable") ? "green" : "red"}">${out}</span>`;
		}
		if (column.fieldname === "actual" && data.row_kind === "detail" && data.account) {
			const f = frappe.query_report.get_filter_values();
			const args = { company: data.company || f.company, account: [data.account], from_date: data.from_date, to_date: data.to_date,
				// an allocated share opens the entries posted on its source cost center
				cost_center: (data.allocated_from || data.cost_center) ? [data.allocated_from || data.cost_center] : undefined,
				categorize_by: "Categorize by Voucher (Consolidated)",
				finance_book: f.finance_book || undefined, include_default_book_entries: f.include_default_book_entries ? 1 : 0 };
			out = `<a href="#" onclick='frappe.set_route("query-report", "General Ledger", ${JSON.stringify(args)}); return false;'>${out}</a>`;
		}
		return out;
	},
};

// Scope selector: companies and their cost center trees. A checked node includes its whole subtree;
// unchecking inside a checked company is an exclusion. The server re-checks every choice.
function financial_budget_scope_dialog(report) {
	frappe.call("financial_budget.financial_budget.advanced_statements.scope.get_scope_tree").then(({ message }) => {
		const nodes = {}; // id -> {id, label, kind, company, value, parent, children}
		const add = (id, label, kind, company, value, parent) => {
			nodes[id] = { id, label, kind, company, value, parent, children: [] };
			if (parent && nodes[parent]) nodes[parent].children.push(id);
		};
		const roots = [];
		for (const c of message.companies) {
			const parent = c.parent_company && nodes["co:" + c.parent_company] ? "co:" + c.parent_company : null;
			add("co:" + c.name, `${c.name} (${c.default_currency})`, "company", c.name, c.name, parent);
			if (!parent) roots.push("co:" + c.name);
		}
		for (const cc of message.cost_centers) {
			const up = nodes["cc:" + cc.parent_cost_center] ? "cc:" + cc.parent_cost_center : "co:" + cc.company;
			add("cc:" + cc.name, cc.name, "cc", cc.company, cc.name, up);
		}
		for (const c of message.companies) {
			add("un:" + c.name, __("Unassigned Cost Center"), "unassigned", c.name, null, "co:" + c.name);
		}
		const state = {}; // id -> true/false
		const descendants = (id) => nodes[id].children.flatMap((k) => [k, ...descendants(k)]);
		const set = (id, on) => [id, ...descendants(id)].forEach((k) => (state[k] = on));

		// restore the current choice
		const current = JSON.parse(report.get_filter_value("scope") || "null");
		const entries = current || (report.get_filter_value("company") ? [{
			company: report.get_filter_value("company"),
			cost_centers: (report.get_filter_value("cost_center") || []).length ? report.get_filter_value("cost_center") : undefined,
		}] : []);
		for (const e of entries) {
			if (!nodes["co:" + e.company]) continue;
			if (!e.cost_centers) set("co:" + e.company, true);
			else {
				e.cost_centers.forEach((cc) => nodes["cc:" + cc] && set("cc:" + cc, true));
				if (e.unassigned) state["un:" + e.company] = true;
			}
		}

		const own = (id) => [id, ...descendants(id)].filter((k) => nodes[k].company === nodes[id].company);
		const mark = (id) => {
			const ids = own(id).filter((k) => k !== id);
			const on = ids.filter((k) => state[k]).length;
			if (nodes[id].kind === "unassigned" || !ids.length) return state[id] ? "all" : "none";
			return state[id] && on === ids.length ? "all" : on || state[id] ? "some" : "none";
		};
		const render = () => {
			const html = (id) => {
				const n = nodes[id], m = mark(id);
				const kids = n.children.map(html).join("");
				return `<li style="list-style:none"><label style="font-weight:${n.kind === "company" ? 600 : 400}">
					<input type="checkbox" data-id="${frappe.utils.escape_html(id)}" ${m === "all" ? "checked" : ""}
						data-some="${m === "some" ? 1 : 0}"> ${frappe.utils.escape_html(n.label)}</label>
					${kids ? `<ul style="padding-left:18px">${kids}</ul>` : ""}</li>`;
			};
			const $tree = dialog.fields_dict.tree.$wrapper;
			$tree.html(`<ul style="padding-left:0;max-height:420px;overflow:auto">${roots.map(html).join("")}</ul>`);
			$tree.find("input[data-some=1]").prop("indeterminate", true);
			$tree.find("input").on("change", (ev) => {
				const id = ev.target.dataset.id;
				set(id, ev.target.checked);
				// an exclusion: the parents are no longer whole
				for (let p = nodes[id].parent; !ev.target.checked && p; p = nodes[p].parent) state[p] = false;
				render();
			});
			const sel = serialize();
			dialog.fields_dict.summary.$wrapper.html(sel.length
				? sel.map((e) => `<div><b>${frappe.utils.escape_html(e.company)}</b>: ${frappe.utils.escape_html(
					e.cost_centers ? e.cost_centers.join(", ") + (e.unassigned ? " + " + __("Unassigned Cost Center") : "")
						: __("Entire company"))}</div>`).join("")
				: `<div class="text-muted">${__("Nothing selected")}</div>`);
		};
		const serialize = () => {
			const out = [];
			for (const id of Object.keys(nodes).filter((k) => nodes[k].kind === "company")) {
				if (mark(id) === "all") { out.push({ company: nodes[id].company }); continue; }
				const whole = (k) => nodes[k].kind === "cc" && mark(k) === "all";
				const picked = own(id).filter((k) => whole(k) && !whole(nodes[k].parent));
				const unassigned = !!state["un:" + nodes[id].company];
				if (picked.length || unassigned) {
					out.push({ company: nodes[id].company, cost_centers: picked.map((k) => nodes[k].value), unassigned: unassigned ? 1 : 0 });
				}
			}
			return out;
		};
		const dialog = new frappe.ui.Dialog({
			title: __("Reporting Scope"),
			size: "large",
			fields: [
				{ fieldname: "help", fieldtype: "HTML", options: `<p class="text-muted">${__(
					"A checked company or cost center includes everything below it; uncheck a branch to exclude it. Companies are combined, not consolidated, and must share one currency.")}</p>` },
				{ fieldname: "tree", fieldtype: "HTML" },
				{ fieldname: "summary_head", fieldtype: "Section Break", label: __("Selection") },
				{ fieldname: "summary", fieldtype: "HTML" },
			],
			primary_action_label: __("Apply"),
			primary_action() {
				const sel = serialize();
				if (!sel.length) { frappe.msgprint(__("Select at least one company or cost center.")); return; }
				dialog.hide();
				report.set_filter_value("scope", JSON.stringify(sel));
			},
			secondary_action_label: __("Clear"),
			secondary_action() { Object.keys(nodes).forEach((k) => (state[k] = false)); render(); },
		});
		dialog.$wrapper.find(".modal-footer").prepend(
			$(`<button class="btn btn-default btn-sm">${__("Select All")}</button>`).on("click", () => {
				roots.forEach((r) => set(r, true)); render();
			}));
		dialog.show();
		render();
	});
}
