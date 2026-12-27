// Copyright (c) 2026, kimoamer and contributors
// For license information, please see license.txt

const REVENUE = "financial_budget.financial_budget.revenue_plan";
const SHARES = "financial_budget.financial_budget.admin_shares";
const FACTORY = "financial_budget.financial_budget.factory_shares";

const text = (value) => frappe.utils.escape_html(String(value ?? ""));
const money = (value) => `<span dir="ltr">${format_number(value, null, 2)}</span>`; // one currency, named once above; the sign stays before the number
const month = (value) => `${__(moment(value).locale("en").format("MMMM"))} ${moment(value).locale("en").format("YYYY")}`;
const table = (head, body) => `<div class="table-responsive"><table class="table table-bordered table-sm">
	<thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`;

// What the source gives beside what the plan has. Each amount opens the rows behind it.
// Three questions, in this order: what the source plans, what still has no place, and what would be written.
const SUMMARY = {
	qty: __("Net Quantity"), gross_sales: __("Gross Sales"), line_discount: __("Line Discount"), returns: __("Returns"),
	commercial_discount: __("Commercial Discount"), net_sales: __("Net Sales"), cogs: __("Cost of Goods Sold"),
	factory: __("Factory Cost Not in Stock"), selling: __("Selling Expenses"), before_admin: __("Profit Before Administration"),
};

const EVENT = { // the postings behind an amount, in the words of the mapping
	SALES_GROSS: __("Gross Sales"), LINE_DISCOUNT: __("Line Discount"), SALES_RETURN: __("Sales Return", null, "Revenue Budget Mapping"),
	COMMERCIAL_DISCOUNT: __("Commercial Discount"), COGS: __("Cost of Goods Sold"), ABSORPTION: __("Factory Cost Absorbed"),
	FACTORY_EXPENSE: __("Factory Expenses"), SELLING_EXPENSE: __("Selling Expenses"), CONFIRMED_ZERO: __("No sales this month"),
};

function preview_html(found) {
	const list = (rows, color) => rows.length
		? `<ul class="${color}">${rows.map((r) => `<li>${text(r)}</li>`).join("")}</ul>` : "";
	const issues = (severity) => found.issues.filter((i) => i.severity === severity).map((i) => i.message);

	const [state, color] = found.blocked ? [__("Cannot be applied yet: resolve the points in red"), "red"]
		: found.holds.length ? [__("Can be applied to this draft. It cannot be approved before the held points are settled"), "orange"]
			: [__("Every amount has a place. The preview can be applied"), "green"];
	const summary = Object.entries(SUMMARY).filter(([line]) => found.summary.some((m) => m[line])
		|| ["net_sales", "cogs", "selling", "before_admin"].includes(line)).map(([line, label]) => {
		const strong = ["net_sales", "before_admin"].includes(line) ? "font-weight-bold" : "";
		return `<tr class="${strong}"><td>${label}</td>${found.summary.map((m) => `<td class="text-right">${
			m[line] === null ? `<span class="text-muted">${__("Not available")}</span>`
				: line === "qty" ? format_number(m[line]) : money(m[line])}</td>`).join("")}</tr>`;
	}).join("");
	const sources = found.months.map((m) => `<li><b>${month(m.month)}</b>: ${
		m.sources.map(([name, revision]) => `${text(name)} (${__("version")} ${text(revision)})`).join(", ") || __("no source")}</li>`);
	const pending = found.pending.map((p) => `<tr><td>${text(__(p.label))}</td><td>${text(p.item_code || p.component)}</td>
		<td>${text(p.sales_channel)}</td><td>${text(p.account)}</td><td>${text(p.cost_center)}</td><td class="text-right">${money(p.amount)}</td></tr>`).join("");
	const cells = found.cells.map((c) => {
		const rows = c.rows.map((r) => `<tr><td>${text(EVENT[r.event] || r.event)}</td><td>${text(r.source_name)}</td><td>${text(r.item_code)}</td>
			<td>${text(r.customer)}</td><td>${text(r.sales_channel)}</td>
			<td class="text-right">${money(r.signed_base_amount)}</td><td>${text(r.mapping_rule)}</td></tr>`).join("");
		const detail = rows && `<details><summary>${__("{0} rows", [c.sources])}</summary>${table(
			[__("Event"), __("Source"), __("Item"), __("Customer"), __("Channel"), __("Effect on Profit"), __("Rule")], rows)}</details>`;
		return `<tr><td>${month(c.month)}</td><td>${text(c.account)}<br><span class="text-muted">${text(c.cost_center)}</span></td>
			<td>${text(c.statement_line)}</td><td class="text-right">${money(c.baseline)}</td><td class="text-right">${money(c.current)}</td>
			<td class="text-right"><b>${money(c.source)}</b></td><td class="text-right">${money(c.change)}</td><td>${text(c.state)}${detail}</td></tr>`;
	}).join("");
	return `<p><span class="indicator-pill ${color}">${state}</span> <span class="text-muted">${__("Currency")}: ${text(found.currency)}</span></p>
		${list(issues("ERROR"), "text-danger")}${list([...issues("WARNING"), ...found.notes], "text-muted")}
		<h5>${__("What the Source Plans")}</h5>${table(["", ...found.summary.map((m) => month(m.month))], summary)}
		<ul class="text-muted">${sources.join("")}</ul>
		${pending && `<h5>${__("Amounts Without an Account")}</h5>${table(
			[__("Amount", null, "Plan Line Item"), __("Item or Cost"), __("Channel"), __("Account That Came With It"), __("Cost Center"), __("Effect on Profit")], pending)}`}
		<h5>${__("What Would Be Written")}</h5><p>${__("Income {0}, expense {1}", [money(found.income), money(found.expense)])}</p>
		${table([__("Month"), __("Account and Cost Center"), __("Statement Line"), __("Baseline"), __("Plan Now"), __("From the Source"),
			__("Change"), __("Rows")], cells)}`;
}

// The factory's costs: what the source posted, loaded on goods and left, and what was given of it here.
function costs_html({ costs, currency }) {
	const known = (value) => (value === null ? `<span class="text-muted">${__("Not available")}</span>` : money(value));
	const rows = costs.map((c) => `<tr><td>${month(c.month)}</td>
		<td>${text(c.source_name)}<br><span class="text-muted">${text(c.revision)}</span></td>
		<td>${text(c.account)}<br><span class="text-muted">${text(c.cost_center)}</span></td><td>${text(c.statement_line)}</td>
		${["whole", "loaded", "left", "shared", "kept", "open"].map((f) => `<td class="text-right">${known(c[f])}</td>`).join("")}
		<td>${c.error || c.stale ? `<span class="text-danger">${text(c.error || __("The source changed after this cost was shared"))}</span>` : text(c.reason)}
			${c.shared || c.kept || c.stale ? `<a data-remove="${text(c.source_key)}">${__("Remove the Shares")}</a>` : ""}</td></tr>`).join("");
	return `<p class="text-muted">${__("Currency")}: ${text(currency)}</p>${table([__("Month"), __("Source and Revision"),
		__("Account and Cost Center"), __("Statement Line"), __("Factory Cost"), __("Loaded on Goods"), __("Left of It"), __("Given to Items"),
		__("Kept on Purpose"), __("Not Decided"), __("Notes")], rows)}`;
}

function shares_html(found) {
	if (found.errors.length) {
		const more = found.more ? `<li>${__("and {0} more", [found.more])}</li>` : "";
		return `<ul class="text-danger">${found.errors.map((e) => `<li>${text(e)}</li>`).join("")}${more}</ul>`;
	}
	const rows = found.rows.map((r) => `<tr><td>${r.item_code ? text(r.item_code) : __("Kept on Purpose")}</td><td>${text(r.customer)}</td>
		<td>${text(r.sales_channel)}</td><td>${text(r.cost_center)}</td><td class="text-right">${money(r.before)}</td>
		<td class="text-right"><b>${money(r.amount)}</b></td><td class="text-right">${money(r.change)}</td>
		<td>${text([r.share_percent && `${r.share_percent}%`, r.share_basis, r.reason].filter(Boolean).join(", "))}</td></tr>`).join("");
	const open = found.costs.some((c) => c.open)
		? `<p class="text-warning">${__("A part is neither given nor kept with a reason. The profit of the items will show as not available until it is.")}</p>` : "";
	return `<h5>${__("What Would Change")}</h5>${costs_html(found)}${open}${table([__("Item"), __("Customer"), __("Channel"), __("Cost Center"),
		__("Now"), __("After"), __("Change"), __("Basis or Reason")], rows)}`;
}

// An approved plan is called by its name: for the page's copy of it Frappe asks the right to submit, which who
// prepared the plan does not have. The method checks what it needs itself.
const call_plan = (frm, method) => frm.doc.docstatus === 0
	? frm.call({ method, doc: frm.doc, freeze: true })
	: frappe.call({ method: "run_doc_method", args: { dt: frm.doctype, dn: frm.docname, method }, freeze: true });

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

		if (frm.doc.plan_type === "Budget") frm.events.revenue_buttons(frm);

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
				call_plan(frm, "new_version")
					.then(({ message }) => frappe.set_route("Form", "Plan Version", message));
			});
		}
	},

	revenue_buttons(frm) {
		const group = __("Revenue Budget");
		if (frm.doc.revenue_months) {
			frm.add_custom_button(__("Source Details"), () =>
				frappe.set_route("List", "Revenue Plan Detail", "Report", { plan_version: frm.doc.name }), group);
		}
		if (frm.doc.docstatus !== 0 || frm.is_dirty() || !frm.perm[0].write) return;
		frm.add_custom_button(__("Preview Revenue Budget"), () => frm.events.choose_months(frm), group);
		if (!frm.doc.revenue_months) return;
		frm.add_custom_button(__("Share Administration Costs"), () => frm.events.share_costs(frm), group);
		frm.add_custom_button(__("Attribute Factory Period Costs"), () => frm.events.attribute_costs(frm), group);
		frm.add_custom_button(__("Remove the Revenue Budget"), () => {
			frappe.confirm(__("The amounts that came from the Revenue Budget leave this draft. Continue?"), () => {
				frappe.call({ method: `${REVENUE}.remove`, type: "POST", args: { plan_version: frm.doc.name }, freeze: true })
					.then(() => frm.reload_doc());
			});
		}, group);
	},

	choose_months(frm) {
		const next = frappe.datetime.add_days(frm.doc.cutoff_date, 1);
		frappe.db.get_value("Fiscal Year", frm.doc.fiscal_year, ["year_start_date", "year_end_date"]).then(({ message }) => {
			const first = next > message.year_start_date ? next : message.year_start_date;
			frappe.prompt([
				{ fieldname: "from_month", fieldtype: "Date", label: __("From Month"), reqd: 1, default: frm.doc.revenue_from || first },
				{ fieldname: "to_month", fieldtype: "Date", label: __("To Month"), reqd: 1,
					default: frm.doc.revenue_to || moment(first).endOf("month").format("YYYY-MM-DD"),
					description: __("Whole months. Nothing is written before you apply the preview.") },
			], (values) => frm.events.preview_revenue(frm, values), __("Preview Revenue Budget"), __("Preview"));
		});
	},

	preview_revenue(frm, { from_month, to_month }) {
		const args = { plan_version: frm.doc.name, from_month, to_month };
		frappe.call({ method: `${REVENUE}.preview`, type: "GET", args, freeze: true }).then(({ message: found }) => {
			const request_id = frappe.utils.get_random(20); // pressing twice, or a lost answer, applies once
			const dialog = new frappe.ui.Dialog({
				title: __("Approved Revenue Budget"),
				size: "extra-large",
				fields: [{ fieldname: "body", fieldtype: "HTML" }],
				primary_action_label: __("Apply Approved Plan"),
				primary_action() {
					dialog.disable_primary_action();
					frappe.call({
						method: `${REVENUE}.apply_approved_plan`, type: "POST", freeze: true,
						args: { ...args, fingerprint: found.fingerprint, request_id },
					}).then(({ message }) => {
						dialog.hide();
						frappe.show_alert({ message: __("{0} amounts written from {1} source rows", [message.cells, message.rows]), indicator: "green" });
						frm.reload_doc();
					}, () => dialog.enable_primary_action());
				},
			});
			if (found.blocked) dialog.get_primary_btn().hide();
			dialog.fields_dict.body.$wrapper.html(preview_html(found));
			dialog.show();
		});
	},

	share_costs(frm) {
		const keys = frm.doc.rules.filter((r) => r.source_key && !r.origin).map((r) => r.source_key);
		if (!keys.length) {
			frappe.msgprint(__("Give the administration cost a Key in the assumptions, then save."));
			return;
		}
		const call = (method, args, type) =>
			frappe.call({ method: `${SHARES}.${method}`, type, args: { plan_version: frm.doc.name, ...args }, freeze: true });
		const dialog = new frappe.ui.Dialog({
			title: __("Share Administration Costs"),
			size: "large",
			fields: [
				{ fieldname: "source_key", fieldtype: "Select", label: __("Cost"), options: keys, default: keys[0] },
				{ fieldname: "fill", fieldtype: "Button", label: __("Fill by Net Sales"),
					click: () => call("shares_by_net_sales", { source_key: dialog.get_value("source_key") }, "GET")
						.then(({ message }) => dialog.set_value("content", message)) },
				{ fieldname: "content", fieldtype: "Code", label: __("CSV File Content"), reqd: 1,
					description: __("Columns: {0}", ["plan_version, admin_source_key, period_start, rb_revision, share_id, item_code, amount, sales_row_id"])
						+ "<br>" + __("The shares explain the cost. The budget does not change.") },
				{ fieldname: "result", fieldtype: "HTML" },
			],
			primary_action_label: __("Check and Import"),
			primary_action({ content }) {
				call("preview_shares", { content }, "POST").then(({ message: found }) => {
					if (found.errors.length) {
						const more = found.more ? `<li>${__("and {0} more", [found.more])}</li>` : "";
						dialog.fields_dict.result.$wrapper.html(
							`<ul class="text-danger">${found.errors.map((e) => `<li>${frappe.utils.escape_html(e)}</li>`).join("")}${more}</ul>`);
						return;
					}
					return call("import_shares", { content, request_id: frappe.utils.get_random(20) }, "POST").then(() => {
						dialog.hide();
						frm.reload_doc();
					});
				});
			},
		});
		dialog.show();
	},

	attribute_costs(frm) {
		const call = (method, args, type) => frappe.call({
			method: `${FACTORY}.${method}`, type, freeze: true, args: { plan_version: frm.doc.name, ...args },
		}).then(({ message }) => message);
		call("costs_of", {}, "GET").then((found) => {
			if (!found.costs.length) {
				frappe.msgprint(__("The applied revenue plan has no factory cost."));
				return;
			}
			let seen = {}; // the last preview, good for the text it was made of
			const request_id = frappe.utils.get_random(20); // pressing twice, or a lost answer, writes once
			const dialog = new frappe.ui.Dialog({
				title: __("Attribute Factory Period Costs"),
				size: "extra-large",
				fields: [
					{ fieldname: "costs", fieldtype: "HTML" },
					{ fieldname: "content", fieldtype: "Code", label: __("CSV File Content"), reqd: 1, default: found.content,
						description: __("One line for each item: its amount, or a percentage of what is left with its basis. A line without an item is the part that is kept, with its reason.")
							+ "<br>" + __("The shares explain the cost. The budget does not change.") },
					{ fieldname: "result", fieldtype: "HTML" },
				],
				primary_action_label: __("Preview"),
				primary_action({ content }) {
					if (seen.content !== content) {
						call("preview_attribution", { content }, "POST").then((preview) => {
							seen = preview.errors.length ? {} : { content, fingerprint: preview.fingerprint };
							dialog.fields_dict.result.$wrapper.html(shares_html(preview));
							dialog.get_primary_btn().text(seen.content ? __("Write the Shares") : __("Preview"));
						});
						return;
					}
					dialog.disable_primary_action();
					call("attribute_costs", { ...seen, request_id }, "POST").then(({ rows }) => {
						dialog.hide();
						frappe.show_alert({ message: __("{0} shares written", [rows]), indicator: "green" });
						frm.reload_doc();
					}, () => dialog.enable_primary_action());
				},
			});
			dialog.fields_dict.content.df.change = () => { // the preview below is not of this text any more
				if (seen.content && dialog.get_value("content") !== seen.content) dialog.get_primary_btn().text(__("Preview"));
			};
			dialog.fields_dict.costs.$wrapper.html(costs_html(found)).on("click", "[data-remove]", (event) => {
				const source_key = event.currentTarget.dataset.remove;
				frappe.confirm(__("The shares of this cost leave the draft. Continue?"), () =>
					call("remove_attribution", { source_key }, "POST").then(() => {
						dialog.hide();
						frm.reload_doc();
					}));
			});
			dialog.show();
		});
	},

	method: (frm) => frm.events.clear_reference(frm),
	cutoff_date: (frm) => frm.events.clear_reference(frm),
	fiscal_year: (frm) => frm.events.clear_reference(frm),
	clear_reference(frm) {
		frm.set_value({ reference_from: null, reference_to: null });
	},

	test_baselines(frm) {
		call_plan(frm, "compare_baselines").then(({ message }) => {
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
