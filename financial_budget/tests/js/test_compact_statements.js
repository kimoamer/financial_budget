// Run with node --test financial_budget/tests/js/test_compact_statements.js
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const profit = "Advanced Profit and Loss";
const balance = "Advanced Balance Sheet";
const turn = () => new Promise(resolve => setImmediate(resolve));

function desk() {
	const assets = [], buttons = [], filters = { company: "Lotus", date: "2026-10-31", reporting_view: "Full Scope" };
	const report = {
		columns: [], get_filter_value: k => filters[k], get_filter_values: () => filters,
		page: { add_inner_button: label => buttons.push(label) },
	};
	const frappe = {
		query_reports: {}, query_report: report, require: paths => assets.push(...paths),
		db: { count: async () => 0 }, defaults: { get_user_default: () => "Lotus" },
		model: { can_read: () => true }, datetime: { month_end: () => filters.date, get_today: () => filters.date },
		meta: { get_field_precision: () => 2 }, form: { formatters: { _right: s => s } },
	};
	let refresh, disconnected = false;
	const context = vm.createContext({
		frappe, __: s => s, erpnext: { utils: { get_fiscal_year: () => ["2026", "2026-01-01", "2026-12-31"] } },
		flt: (n, p) => Number(n.toFixed(p)), format_number: (n, _, p) => n.toFixed(p),
		MutationObserver: class {
			constructor(callback) { refresh = callback; }
			observe() {}
			disconnect() { disconnected = true; }
		},
	});
	const read = file => fs.readFileSync(path.join(__dirname, "../../..", file), "utf8");
	for (const name of [profit, balance]) {
		const slug = name.toLowerCase().replaceAll(" ", "_");
		const script = read("financial_budget/financial_budget/report/" + slug + "/" + slug + ".js");
		vm.runInContext(script.replace(/{% include\s["'](.*)["']\s%}/g, (_, file) => read(file)), context);
	}
	return { settings: frappe.query_reports, report, buttons, assets, refresh: () => refresh(), closed: () => disconnected };
}

function table(app, name) {
	const isProfit = name === profit;
	const fieldname = isProfit ? "g0_actual" : "m0";
	const label = isProfit ? "Lotus · Oct 2026: Actual" : "Oct 2026";
	const leaf = isProfit ? "Actual" : "Oct";
	const groups = isProfit ? ["Lotus", "Oct 2026"] : ["Month End · 2026"];
	const source = app.report.columns = [
		{ fieldname: "line", label: "Line", sticky: true },
		{ fieldname, label, statement_leaf: leaf, header_group: groups },
	];
	const columns = [{ id: "_rowIndex" }, ...source.map((c, i) => ({ ...c, name: c.label, id: c.fieldname, colIndex: i + 1 }))];
	const classes = new Set(), events = {}, vars = {};
	const classList = { add: c => classes.add(c), toggle: (c, yes) => yes ? classes.add(c) : classes.delete(c) };
	const text = { nodeType: 3, nodeValue: label }, badge = { nodeType: 1 };
	const cell = { childNodes: [text, badge] };
	const grid = {
		session: { loading: Promise.resolve() }, view: app.report, layout: {}, first_col: 1, own_freeze: true,
		titles: groups.map(label => ({ label, columns: [fieldname] })),
		set_density(d) { this.layout.density = d; }, freeze(i) { this.layout.freeze = columns[i].id; },
	};
	const dt = {
		options: { direction: "rtl" }, getColumns: () => columns,
		datatableWrapper: { classList, style: { setProperty: (k, v) => { vars[k] = v; } } },
		header: { querySelector(q) {
			if (q.includes(".sr-group")) return dt._smart_reports?.grid;
			if (q.endsWith("header-2")) return cell;
			if (q.endsWith("col-0")) return { classList, offsetWidth: 38 };
		} },
		wrapper: { querySelector: () => null }, on: (k, fn) => { events[k] = fn; },
		bodyScrollable: {
			scrollLeft: -128, addEventListener: (k, fn) => { events[k] = fn; },
			removeEventListener: k => { delete events[k]; },
		},
	};
	grid.dt = dt;
	return { dt, grid, label, leaf, cell, text, badge, events, classes, vars, columns, source };
}

test("the university report keeps its plan and allocation filters without a release selector", () => {
	const { settings } = desk();
	const filters = settings[profit].filters;
	assert.equal(filters.find(f => f.fieldname === "show_plan").default, 1);
	assert.equal(filters.some(f => f.fieldname === "plan_release"), false);
	const allocation = filters.find(f => f.fieldname === "allocation_view");
	assert.equal(allocation.default, "Original Cost Centers");
	assert(allocation.options.some(o => o.value === "After Temporary Allocation"));
});

test("both reports share one stylesheet and keep the original date and scope buttons", async () => {
	const app = desk();
	for (const name of [profit, balance]) {
		const settings = app.settings[name];
		await settings.onload(app.report);
		assert.equal(settings.get_datatable_options({ treeView: true }).treeView, true);
		assert.equal(settings.get_datatable_options({}).cellHeight, 30);
	}
	assert.deepEqual(app.assets, ["/assets/financial_budget/css/statement_grid.css"]);
	assert(app.buttons.includes("Reporting Scope") && app.buttons.includes("Year to Date"));
});

for (const name of [profit, balance]) {
	test(name + " restores full titles after unmerge or Smart deactivation", async () => {
		const app = desk();
		const { dt, grid, label, leaf, text, cell, badge, events, classes, vars, columns, source } = table(app, name);
		app.settings[name].after_datatable_render(dt);
		assert(classes.has("fb-native-freeze"));
		assert.equal(vars["--fb-shift"], "-128px");
		assert.equal(text.nodeValue, label);
		dt._smart_reports = { grid };
		app.refresh();
		await turn();
		assert(!events.scroll && !classes.has("fb-native-freeze"));
		assert.deepEqual(grid.layout, { density: "compact", freeze: "line" });
		assert.equal(text.nodeValue, leaf);
		assert.equal(cell.title, label);
		assert.equal(cell.childNodes[1], badge);
		assert.equal(columns[2].name, leaf);
		assert.equal(source[1].label, label);
		const last = grid.titles.pop();
		grid.layout.density = "roomy";
		app.refresh();
		assert.equal(text.nodeValue, label);
		grid.titles.push(last);
		app.refresh();
		assert.equal(text.nodeValue, leaf);
		dt.wrapper.querySelector = q => q === ".sr-why";
		app.refresh();
		assert.equal(text.nodeValue, label);
		assert.equal(columns[2].name, label);
		assert(classes.has("fb-native-freeze"));
		assert.equal(grid.layout.density, "roomy");
		events.onDestroy();
		assert(!events.scroll && app.closed());
	});
}

test("wait for saved views and ignore detached grids", async () => {
	for (const action of ["saved", "current", "destroy"]) {
		const app = desk(), { dt, grid, events } = table(app, profit);
		let resolve;
		grid.session.loading = new Promise(r => { resolve = r; });
		dt._smart_reports = { grid };
		app.settings[profit].after_datatable_render(dt);
		await turn();
		assert.deepEqual(grid.layout, {});
		if (action === "destroy") events.onDestroy();
		else grid.session[action] = "My View";
		resolve();
		await turn();
		assert.deepEqual(grid.layout, {});
	}
});

test("reference and balance links retain their ledger scope and escape account names", () => {
	const { settings } = desk();
	const row = { row_kind: "detail", account: "O'Brien & Sons", reference: 1, allocated_from: "Plant", cost_center: "Shop",
		from_date: "2026-10-01", to_date: "2026-10-15" };
	for (const name of [profit, balance]) {
		const fieldname = name === profit ? "g0_actual" : "actual";
		const html = settings[name].formatter(15, 0, { fieldname, fieldtype: "Currency" }, row, String);
		assert.match(html, /General Ledger/);
		assert.match(html, /O&#39;Brien &amp; Sons/);
		assert(html.includes(name === profit ? '"cost_center":["Plant"]' : '"to_date":"2026-10-31"'));
	}
	const pct = { fieldname: "variance_pct", fieldtype: "Percent" };
	const total = { row_kind: "total", cell_states: { variance_pct: { state: "good" } } };
	assert.match(settings[profit].formatter(-12.5, 0, pct, total, String), /fb-total fb-good.*-12\.5%/);
});
