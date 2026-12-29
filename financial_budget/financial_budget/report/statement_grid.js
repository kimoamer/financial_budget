// Copyright (c) 2026, kimoamer and contributors
// Included by just the two advanced statements. Smart Reports attaches itself
// after Frappe builds the table. No optional assets, RPCs or prototype changes.
frappe.setup_budget_statement ??= (() => {
	const tables = new WeakMap();
	const sessions = new WeakSet();
	let css;
	const styles = () => {
		if (!frappe.require) return Promise.resolve();
		return css ??= Promise.resolve().then(() =>
			frappe.require(["/assets/financial_budget/css/statement_grid.css"])
		).catch(() => { css = null; });
	};
	const smart = dt => {
		const grid = dt._smart_reports?.grid;
		return grid?.dt === dt && !dt.wrapper?.querySelector?.(".sr-why") ? grid : null;
	};

	function defaults(dt, grid, state) {
		const session = grid.session;
		if (!session || sessions.has(session) || state.pending === grid) return;
		state.pending = grid;
		// A change before the opening view loads prevents Smart from restoring it.
		Promise.resolve(session.loading).then(() => {
			if (tables.get(dt) !== state || smart(dt) !== grid || sessions.has(session)) return;
			sessions.add(session);
			if (session.saved || session.current || !grid.layout) return;
			if (!grid.layout.density) grid.set_density?.("compact");
			const first = dt.getColumns()[grid.first_col];
			if (first?.id === "line" && grid.own_freeze && !grid.layout.order?.length && !grid.layout.freeze) {
				grid.freeze?.(first.colIndex);
			}
		}).catch(() => {
			// The native settings remain usable if the optional view cannot load.
		});
	}

	function headers(dt, grid, report) {
		const paths = new Map();
		if (grid && dt.header.querySelector(".sr-groups .sr-group")) {
			for (const title of grid.titles || []) {
				for (const id of title.columns || []) {
					if (!paths.has(id)) paths.set(id, []);
					paths.get(id).push(title.label);
				}
			}
		}
		const source = new Map((grid?.view?.columns || report?.columns || []).map(c => [c.id || c.fieldname, c]));
		for (const column of dt.getColumns()) {
			const original = source.get(column.id) || column;
			if (!original.label) continue;
			const head = dt.header.querySelector(".dt-row-header .dt-cell--col-" + column.colIndex);
			head?.classList?.toggle("fb-total-head", Boolean(original.statement_total));
			head?.classList?.toggle("fb-actual-head", /(^|_)actual$/.test(column.id));
			const cell = dt.header.querySelector(".dt-row-header .dt-cell__content--header-" + column.colIndex);
			if (!cell) continue;
			cell.title = original.label;
			if (!original.statement_leaf) continue;
			// Restoring the original label matters for unmerged columns, saved
			// custom headers and the native table. Preserve sort/menu/scale nodes.
			const expected = original.header_group || [];
			const shown = paths.get(column.id) || [];
			const grouped = expected.length && expected.length === shown.length &&
				expected.every((part, index) => part === shown[index]);
			const label = grouped ? original.statement_leaf : original.label;
			const text = Array.from(cell.childNodes).find(n => n.nodeType === 3 && n.nodeValue.trim());
			if (!text) continue;
			if (text.nodeValue.trim() !== label) text.nodeValue = label;
			// Smart print and spreadsheet exports use the DataTable copy.
			if (column !== original) column.name = label;
		}
	}

	function presentation(dt, state, grid) {
		const root = dt.datatableWrapper;
		root.classList.toggle("fb-native", !grid);
		const line = dt.getColumns().find(c => c.id === "line");
		// v15 DataTable freezes from the left only. Use logical offsets in
		// Arabic, and on older versions that cannot freeze columns themselves.
		const native = !grid && !dt.columnmanager?._tm_freeze && line?.colIndex === 1;
		const legacy = native && (dt.options?.direction === "rtl" || !dt.style?.setStickyColumnStyle);
		root.classList.toggle("fb-native-freeze", legacy);
		if (!legacy) {
			state.release?.();
			if (native && !line.sticky && !state.initialized) {
				state.initialized = true;
				dt.setColumnSticky?.(line.colIndex, true);
			}
			return;
		}
		if (state.release || !dt.bodyScrollable) return;
		const serial = dt.header.querySelector(".dt-row-header .dt-cell--col-0");
		const update = () => {
			root.style.setProperty("--fb-shift", dt.bodyScrollable.scrollLeft + "px");
			if (serial) root.style.setProperty("--fb-number", serial.offsetWidth + "px");
		};
		dt.bodyScrollable.addEventListener("scroll", update, { passive: true });
		const resize = typeof ResizeObserver === "function" ? new ResizeObserver(update) : null;
		if (serial) resize?.observe(serial);
		state.release = () => {
			dt.bodyScrollable.removeEventListener("scroll", update);
			resize?.disconnect();
			state.release = null;
		};
		update();
	}

	function render(dt) {
		if (!dt?.header?.querySelector || !dt.datatableWrapper || !dt.getColumns) return;
		void styles();
		let state = tables.get(dt);
		if (!state) {
			state = {};
			tables.set(dt, state);
			dt.datatableWrapper.classList.add("fb-statement");
			state.refresh = () => {
				if (tables.get(dt) !== state) return;
				const grid = smart(dt);
				presentation(dt, state, grid);
				if (grid) defaults(dt, grid, state);
				try {
					headers(dt, grid, state.report);
				} catch {
					// If the optional title API changes, retain the full financial labels.
					headers(dt, null, state.report);
				}
			};
			const observer = typeof MutationObserver === "function" ? new MutationObserver(state.refresh) : null;
			observer?.observe(dt.header, { childList: true, subtree: true });
			if (dt.wrapper) observer?.observe(dt.wrapper, { childList: true });
			dt.on?.("onDestroy", () => {
				tables.delete(dt);
				observer?.disconnect();
				state.release?.();
			});
		}
		state.report = frappe.query_report;
		state.refresh();
	}

	return settings => {
		const load = settings.onload;
		settings.onload = function (report) {
			return Promise.all([load?.call(this, report), styles()]);
		};
		settings.tree = true;
		settings.name_field = "line";
		settings.initial_depth = 10;
		settings.get_datatable_options = options => ({ ...options, cellHeight: 30 });
		settings.after_datatable_render = render;
		const format = settings.formatter;
		settings.formatter = function (value, row, column, data, fallback, filter) {
			const html = format.call(this, value, row, column, data, fallback, filter);
			if (!data) return html;
			const kind = data.row_kind;
			const style = ["heading", "ratio", "total", "disclosure"].includes(kind) ? "fb-" + kind : "";
			const state = data.cell_states?.[column.fieldname]?.state;
			const tone = ["good", "bad"].includes(state) ? "fb-" + state : "";
			if (!style && !tone) return html;
			const tag = ["Currency", "Percent"].includes(column.fieldtype) ? "div" : "span";
			return "<" + tag + ' class="' + [style, tone].filter(Boolean).join(" ") + '">' +
				(html ?? "") + "</" + tag + ">";
		};
	};
})();
