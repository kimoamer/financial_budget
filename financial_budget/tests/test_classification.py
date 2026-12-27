"""The statement a plan was approved with: its template, rules, lines and columns are kept with the plan, and a release
is read with them whatever the mapping says later.

Two releases, one for each template, and a mapping that is changed after the first of them. The lines expected are the
ones of the rules written here."""

import json

import frappe
from frappe.utils import flt

from financial_budget.api.epm_v1 import read_released_plan
from financial_budget.financial_budget import classification, revenue_plan
from financial_budget.financial_budget.advanced_statements import income_statement
from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements.mapping import Mapping
from financial_budget.financial_budget.doctype.financial_statement_template.financial_statement_template import (
	activate,
	new_version,
)
from financial_budget.financial_budget.report.advanced_profit_and_loss import advanced_profit_and_loss as apl
from financial_budget.tests import revenue_source as rs
from financial_budget.tests.fixtures import journal
from financial_budget.tests.revenue_source import COMPANY, JAN, acc, apply, approve, center, limits, plan
from financial_budget.tests.test_planning import user
from financial_budget.tests.test_revenue_plan import RevenueCase, ledgers

MAPPING, SECOND = "Financial Statement Mapping", "FSP Statement 2"
LINES = {
	"4101": "REV_LOCAL",
	"4102": "REV_DISCOUNT",
	"5101": "COGS_RAW",
	"5201": "OPEX_SELL",
	"5202": "OPEX_SELL",
	**dict.fromkeys(("5111", "5112", "5113", "5199"), "COGS_MFG"),
}
COSTS = {"A01": 1000, "P01": 400}  # of account 5301, entered by hand
PLACES = {"A01": "OPEX_ADMIN", "P01": "COGS_MFG"}


def column(code, place, **values):
	return dict(
		dict(column_code=code, column_label=code.title(), cost_center=center(place), include_by_default=1),
		**values,
	)


class ClassificationCase(RevenueCase):
	def setUp(self):
		super().setUp()
		self.mapping = frappe.get_doc(
			doctype=MAPPING,
			company=COMPANY,
			rules=[
				*({"account": acc(number), "report_line": line} for number, line in LINES.items()),
				*(
					{"account": acc("5301"), "cost_center": center(place), "report_line": line}
					for place, line in PLACES.items()
				),
			],
			enable_default_reporting_view=1,
			default_allocation_view="Original Cost Centers",
			reporting_columns=[column("SALES", "S01"), column("SALES", "A01"), column("FACTORY", "P01")],
		).insert()

	def draft(self, **values):
		doc = plan(
			**values,
			rules=[
				{
					"account": acc("5301"),
					"cost_center": center(place),
					"method": "Monthly Amount",
					"amount": amount,
					"source": "Contract",
					"source_key": f"ADM-{place}",
					"from_date": JAN,
					"to_date": "2027-12-31",
				}
				for place, amount in COSTS.items()
			],
		)
		apply(doc)
		return doc

	def released(self, doc=None):
		self.plan = doc or approve(self.draft())
		new = limits(self.plan)
		new.submit()
		return new

	def read(self, release, view="ORIGINAL"):
		return read_released_plan(COMPANY, JAN, "2027-02-28", release.name, view=view)

	def lines(self, release):
		"""{cost center of the amounts entered by hand: statement line}."""
		return {
			row["original_cost_center"].split(" ")[0]: row["statement_line"]
			for row in self.read(release)["rows"]
			if row["account"] == acc("5301") and row["layer"] == "POSTING"
		}

	def move(self, place="A01", line="OPEX_SELL"):
		"""Another line for the cost entered by hand, as someone changes the mapping."""
		self.mapping.reload()
		for row in self.mapping.rules:
			if row.account == acc("5301") and row.cost_center == center(place):
				row.report_line = line
		self.mapping.save()

	def second_plan(self, first):
		doc = frappe.get_doc("Plan Version", frappe.get_doc("Plan Version", first.plan_version).new_version())
		apply(doc)
		return approve(doc)

	def second_template(self):
		new_version(st.LEGACY, SECOND, "2")
		doc = frappe.get_doc("Financial Statement Template", SECOND)
		for row in doc.lines:
			if row.line_code == "OPEX_ADMIN":
				row.line_label = "Head Office"
		doc.save()
		activate(SECOND)
		return SECOND

	def statement(self, **values):
		return income_statement.build(
			dict(
				dict(
					company=COMPANY,
					from_date=JAN,
					to_date="2027-02-28",
					group_by="Configured Columns",
					reporting_view="Default View",
					allocation_view="Original Cost Centers",
					include_default_book_entries=1,
					show_plan=1,
				),
				**values,
			)
		)


class TestSnapshot(ClassificationCase):
	def test_what_is_kept_with_an_approved_plan(self):
		doc = self.draft()
		self.assertTrue(doc.classification_digest)
		approve(doc).reload()
		kept = json.loads(doc.classification_snapshot)
		self.assertEqual(
			(kept["format"], kept["company"], kept["mapping"]["hash"]),
			(1, COMPANY, frappe.db.get_value(MAPPING, self.mapping.name, "config_hash")),
		)
		template = kept["template"]
		self.assertEqual((template["name"], template["version"]), (st.LEGACY, "1"))
		self.assertEqual(st.definition_hash(st.PL, template["lines"]), template["hash"])
		self.assertEqual(len(template["lines"]), len(st.legacy_lines()))
		cells = {(a, c): line for a, c, line, _status in kept["cells"]}
		self.assertEqual(cells[acc("5301"), center("A01")], "OPEX_ADMIN")
		self.assertEqual(cells[acc("5301"), center("P01")], "COGS_MFG")
		self.assertEqual(cells[acc("4101"), center("S01")], "REV_LOCAL")
		self.assertEqual(
			{c["code"]: c["members"] for c in kept["columns"]},
			{"SALES": [center("A01"), center("S01")], "FACTORY": [center("P01")]},
		)
		self.assertEqual(kept["details"], {"plan": doc.fingerprint, "revenue": doc.detail_fingerprint})
		# amounts and customers are where they were, and only their fingerprints are here
		text = doc.classification_snapshot
		for private in (*rs.CUSTOMERS, *rs.ITEMS, "30000", "19600"):
			self.assertNotIn(private, text)

	def test_which_rules_decided(self):
		"""The row of the mapping behind each amount entered by hand, and the rule and version that placed the others. A
		rule of another account that is written above does not shift the rows."""
		self.mapping.reload()
		rules = [r.as_dict() for r in self.mapping.rules]
		cash = frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Asset", "is_group": 0})
		self.mapping.set(
			"rules",
			[
				{"account": cash, "report_line": "BS_CASH"},
				*({f: r[f] for f in ("account", "cost_center", "report_line", "sign_policy")} for r in rules),
			],
		)
		self.mapping.save()
		first = self.released()
		plan = frappe.get_doc("Plan Version", first.plan_version)
		kept = json.loads(plan.classification_snapshot)
		rows = {r.idx: r for r in self.mapping.rules}
		decided = {(a, c): row for a, c, row in kept["decided_by"]}
		self.assertEqual(len(decided), len(kept["cells"]))
		for place, line in PLACES.items():
			rule = rows[decided[acc("5301"), center(place)]]
			self.assertEqual((rule.account, rule.report_line), (acc("5301"), line))
		published, today = classification.published(plan), Mapping(COMPANY)
		for (account, place), row in decided.items():
			found = published.resolve(account, place)
			self.assertEqual((found.rule, found.code), (row, today.resolve(account, place).code))
		self.assertTrue(kept["routed_by"])
		for name, event, account, _center in kept["routed_by"]:
			rule = frappe.get_doc("Revenue Budget Mapping", name.rsplit(" v", 1)[0])
			self.assertEqual(name, f"{rule.name} v{rule.revision}")
			self.assertEqual((revenue_plan.EVENTS[event], account), (rule.event, rule.account))
		# a copy from before the rows were kept is read by the order it has, and compared with today's without a change
		older = {k: v for k, v in kept.items() if k not in ("rule_rows", "decided_by", "routed_by")}
		read = classification.Published(older)
		self.assertEqual([r.idx for r in read.rules], list(range(1, len(older["rules"]) + 1)))
		self.assertEqual(read.resolve(acc("5301"), center("A01")).code, "OPEX_ADMIN")
		lines = frappe.get_all("Plan Line Item", {"plan_version": plan.name}, ["account", "cost_center"])
		self.assertEqual(classification.differences(older, classification.take(plan, lines)), [])

	def test_columns_hold_the_centers_under_a_group(self):
		top = frappe.db.get_value(
			"Cost Center", {"company": COMPANY, "is_group": 1, "parent_cost_center": ("is", "not set")}
		)
		group = frappe.get_doc(
			doctype="Cost Center", cost_center_name="G01", company=COMPANY, parent_cost_center=top, is_group=1
		).insert()
		for name in ("G02", "G03"):
			frappe.get_doc(
				doctype="Cost Center", cost_center_name=name, company=COMPANY, parent_cost_center=group.name
			).insert()
		self.mapping.append("reporting_columns", column("GROUP", "G01", include_descendants=1))
		self.mapping.save()
		doc = approve(self.draft())
		doc.reload()
		found = {c["code"]: c["members"] for c in json.loads(doc.classification_snapshot)["columns"]}
		self.assertEqual(found["GROUP"], [center("G01"), center("G02"), center("G03")])

	def test_the_browser_cannot_write_it(self):
		doc = self.draft()
		digest = doc.classification_digest
		doc.update({"classification_snapshot": '{"format": 1}', "classification_digest": "x"})
		doc.save()
		doc.reload()
		self.assertEqual(doc.classification_digest, digest)
		self.assertNotEqual(doc.classification_snapshot, '{"format": 1}')
		approve(doc).reload()
		doc.classification_snapshot = "{}"
		self.assertRaises(frappe.UpdateAfterSubmitError, doc.save)

	def test_who_may_read_it(self):
		doc = approve(self.draft())
		manager = user("fsp-manager@example.com", "Accounts Manager")
		frappe.set_user(manager)
		try:
			seen = frappe.get_doc("Plan Version", doc.name)
			seen.apply_fieldlevel_read_permissions()
			self.assertFalse(seen.get("classification_snapshot"))
			self.assertTrue(seen.classification_digest)
			for fields in (["classification_snapshot"], ["name", "classification_snapshot"]):
				found = frappe.get_list("Plan Version", {"name": doc.name}, fields)
				self.assertFalse(found and found[0].get("classification_snapshot"))
		finally:
			frappe.set_user("Administrator")
		# and it is not copied to the history of the form, which every reader of the form gets
		history = frappe.get_all(
			"Version", {"ref_doctype": "Plan Version", "docname": doc.name}, pluck="data"
		)
		self.assertNotIn("classification_snapshot", " ".join(history))

	def test_a_new_version_takes_its_own(self):
		first = approve(self.draft())
		first.reload()
		self.move()
		second = frappe.get_doc("Plan Version", first.new_version())
		self.assertNotEqual(second.classification_digest, first.classification_digest)
		first.reload()
		cells = {(a, c): line for a, c, line, _s in json.loads(first.classification_snapshot)["cells"]}
		self.assertEqual(cells[acc("5301"), center("A01")], "OPEX_ADMIN")


class TestChangeBeforeRelease(ClassificationCase):
	def test_a_change_after_the_review_stops_the_approval(self):
		doc = rs.accept(self.draft())
		doc.send_for_review()
		self.move()
		self.assertRefused(acc("5301"), doc.submit)
		doc.reload()
		doc.send_for_review()  # the new lines are reviewed
		doc.submit()
		self.assertEqual(doc.status, "Approved")

	def test_a_change_after_the_approval_stops_the_release(self):
		doc = approve(self.draft())
		self.move()
		new = frappe.get_doc(doctype="Plan Release", plan_version=doc.name).insert()
		self.assertEqual(new.status, "Blocked")
		self.assertIn(f"{acc('5301')}, {center('A01')}", new.problems)
		self.assertRefused("OPEX_ADMIN", new.submit)
		self.move(line="OPEX_ADMIN")  # as it was approved
		self.released(doc)

	def test_each_thing_that_changes_the_meaning(self):
		doc = approve(self.draft())

		def problems():
			return frappe.get_doc(doctype="Plan Release", plan_version=doc.name).insert().problems or ""

		self.assertEqual(problems(), "")
		changes = {
			"template": {"pl_template": self.second_template()},
			"policy": {"sign_policy_mode": "Deterministic", "policy_review_note": "Reviewed"},
			"columns": {
				"reporting_columns": [
					column("SALES", "S01"),
					column("FACTORY", "P01"),
					column("OFFICE", "A01"),
				]
			},
			"rule": {
				"rules": [
					*(r.as_dict() for r in self.mapping.rules),
					{"account": acc("5301"), "cost_center": center("S02"), "report_line": "OPEX_SELL"},
				]
			},
		}
		for name, values in changes.items():
			with self.subTest(name):
				frappe.db.savepoint("one_change")
				self.mapping.reload()
				self.mapping.update(values)
				self.mapping.save()
				self.assertTrue(problems())
				frappe.db.rollback(save_point="one_change")
				frappe.clear_document_cache(MAPPING, self.mapping.name)

	def test_what_does_not_change_the_meaning(self):
		"""An account, a cost center and their own rule that did not exist when the plan was approved."""
		doc = approve(self.draft())
		top = frappe.db.get_value(
			"Cost Center", {"company": COMPANY, "is_group": 1, "parent_cost_center": ("is", "not set")}
		)
		frappe.get_doc(
			doctype="Cost Center", cost_center_name="N01", company=COMPANY, parent_cost_center=top
		).insert()
		parent = frappe.db.get_value("Account", acc("5301"), "parent_account")
		account = frappe.get_doc(
			doctype="Account", account_name="Later", company=COMPANY, parent_account=parent
		).insert()
		self.mapping.reload()
		self.mapping.append("rules", {"account": account.name, "report_line": "OPEX_ADMIN"})
		self.mapping.save()
		self.assertEqual(self.released(doc).status, "Active")


class TestReadAsPublished(ClassificationCase):
	def test_two_releases_two_templates(self):
		"""D03: the first release is read as it was published, before and after the second one and its reversal."""
		before = ledgers()
		first = self.released()
		published = {view: self.read(first, view) for view in ("ORIGINAL", "AFTER")}
		self.assertEqual(self.lines(first), PLACES)
		held = frappe.db.get_value("Plan Release", first.name, "limits_fingerprint")

		self.mapping.reload()
		self.mapping.update(
			{
				"pl_template": self.second_template(),
				"reporting_columns": [column("OFFICE", "A01"), column("SALES", "S01")],
			}
		)
		self.mapping.save()
		self.move()
		frappe.db.set_value("Item", "FSP-A", "item_group", rs.ITEMS["FSP-B"])
		second = self.released(self.second_plan(first))
		self.assertEqual(self.lines(second), {"A01": "OPEX_SELL", "P01": "COGS_MFG"})
		found = self.read(first)
		self.assertEqual(found["status"], "ARCHIVED")
		self.assertEqual(found["rows"], published["ORIGINAL"]["rows"])
		self.assertEqual(found["mapping_revision"], published["ORIGINAL"]["mapping_revision"])

		second.reload()
		second.cancel()
		first.reload()
		self.assertEqual((first.status, first.limits_fingerprint), ("Active", held))
		for view, answer in published.items():
			again = self.read(first, view)
			self.assertEqual((again["status"], again["fingerprint"]), ("COMPLETE", answer["fingerprint"]))
			self.assertEqual(again["rows"], answer["rows"])
		self.assertEqual(ledgers(), before)

	def test_a_moved_line_is_told(self):
		first = self.released()
		self.assertEqual(self.read(first)["issues"][-1]["code"], "ADMIN_NOT_SHARED")
		self.move()
		issues = {i["code"]: i["message"] for i in self.read(first)["issues"]}
		self.assertIn(acc("5301"), issues["STATEMENT_LINES_MOVED"])
		self.assertEqual(self.lines(first), PLACES)

	def test_a_release_from_before_is_marked(self):
		first = self.released()
		frappe.db.set_value(
			"Plan Version",
			first.plan_version,
			{"classification_snapshot": None, "classification_digest": None},
		)
		frappe.db.set_value("Plan Release", first.name, "classification_digest", None)
		found = self.read(first)
		self.assertEqual(found["status"], "COMPLETE")
		unverified = [i for i in found["issues"] if i["code"] == "CLASSIFICATION_UNVERIFIED"]
		self.assertEqual([i["severity"] for i in unverified], ["WARNING"])
		self.assertIn("Legacy Unverified", unverified[0]["message"])
		self.move()
		self.assertEqual(self.lines(first)["A01"], "OPEX_SELL")  # as such a release was always read

	def test_a_plan_approved_before_is_released_with_a_reason(self):
		doc = approve(self.draft())
		frappe.db.set_value(
			"Plan Version", doc.name, {"classification_snapshot": None, "classification_digest": None}
		)
		new = frappe.get_doc(doctype="Plan Release", plan_version=doc.name).insert()
		self.assertEqual(new.status, "Ready")
		self.assertIn("Legacy Unverified", new.gaps)
		rs.accept(new).submit()
		self.assertFalse(new.classification_digest)

	def test_a_snapshot_that_was_changed_is_a_conflict(self):
		first = self.released()
		text = frappe.db.get_value("Plan Version", first.plan_version, "classification_snapshot")
		for doctype, name, values in (
			(
				"Plan Version",
				first.plan_version,
				{"classification_snapshot": text.replace("OPEX_ADMIN", "OPEX_SELL")},
			),
			("Plan Version", first.plan_version, {"classification_snapshot": None}),
			("Plan Release", first.name, {"classification_digest": "0"}),
		):
			frappe.db.savepoint("one_change")
			frappe.db.set_value(doctype, name, values)
			found = self.read(first)
			self.assertEqual((found["status"], found["rows"]), ("CONFLICT", []))
			self.assertIn("CLASSIFICATION_CHANGED", {i["code"] for i in found["issues"]})
			frappe.db.rollback(save_point="one_change")
		self.assertEqual(self.read(first)["status"], "COMPLETE")


class TestClassificationForOthers(ClassificationCase):
	"""What another app needs to put its actual amounts on the lines of the release."""

	def classification(self, release):
		from financial_budget.api.classification_v1 import read_classification

		return read_classification(COMPANY, release.name)

	def test_the_lines_of_actual_amounts(self):
		first = self.released()
		self.move()
		found = self.classification(first)
		self.assertEqual(
			(found.schema_version, found.release_id, found.status),
			("epm.classification.v1", first.name, "VERIFIED"),
		)
		self.assertEqual(found.mapping.resolve(acc("5301"), center("A01")).code, "OPEX_ADMIN")
		self.assertEqual(found.mapping.definition.identity, st.legacy().identity)
		# a cell without a plan has the line of the rules of that day
		self.assertEqual(found.mapping.resolve(acc("4101"), center("S02")).code, "REV_LOCAL")

	def test_what_was_made_later_has_no_line(self):
		first = self.released()
		top = frappe.db.get_value(
			"Cost Center", {"company": COMPANY, "is_group": 1, "parent_cost_center": ("is", "not set")}
		)
		place = frappe.get_doc(
			doctype="Cost Center", cost_center_name="N01", company=COMPANY, parent_cost_center=top
		).insert()
		parent = frappe.db.get_value("Account", acc("5301"), "parent_account")
		account = frappe.get_doc(
			doctype="Account", account_name="Later", company=COMPANY, parent_account=parent
		).insert()
		found = self.classification(first).mapping
		for key in ((acc("4101"), place.name), (account.name, center("A01"))):
			self.assertEqual(found.resolve(*key).status, "Unmapped")
		self.assertEqual(found.resolve(acc("4101"), place.name).code, "UNCL_INCOME")
		self.assertEqual(found.resolve(account.name, center("A01")).code, "UNCL_EXPENSE")

	def test_a_release_from_before_and_a_reader_without_rights(self):
		first = self.released()
		frappe.db.set_value(
			"Plan Version",
			first.plan_version,
			{"classification_snapshot": None, "classification_digest": None},
		)
		frappe.db.set_value("Plan Release", first.name, "classification_digest", None)
		found = self.classification(first)
		self.assertEqual((found.status, found.mapping), ("LEGACY_UNVERIFIED", None))
		frappe.set_user(user("fsp-other@example.com", "Sales User"))
		self.assertRaises(frappe.PermissionError, self.classification, first)


class TestStatementAsPublished(ClassificationCase):
	def setUp(self):
		super().setUp()
		cash = frappe.db.get_value("Account", {"company": COMPANY, "account_type": "Cash", "is_group": 0})
		for account, place, debit, credit in (
			("4101", "S01", 0, 500),
			("5301", "A01", 300, 0),
			("5301", "P01", 200, 0),
		):
			journal(
				"2027-01-10",
				[(acc(account), debit, credit, {"cost_center": center(place)}), (cash, credit, debit)],
				company=COMPANY,
			)

	def figures(self, result):
		rows, _summary, _notes, ctx, groups = result
		names = [label for _key, label in groups]
		return (
			names,
			{
				r.line_code: (flt(r.plan), flt(r.actual))
				for r in rows
				if r.get("line_code") and r.row_kind != "detail"
			},
			ctx,
		)

	def test_the_statement_of_a_release(self):
		first = self.released()
		names, before, _ctx = self.figures(self.statement(plan_release=first.name))
		self.assertEqual(names, ["Sales", "Factory"])
		self.assertEqual(before["OPEX_ADMIN"], (2000, 300))
		self.mapping.reload()
		self.mapping.update(
			{
				"pl_template": self.second_template(),
				"reporting_columns": [column("OFFICE", "A01"), column("SALES", "S01")],
			}
		)
		self.mapping.save()
		self.move()
		names, after, ctx = self.figures(self.statement(plan_release=first.name))
		self.assertEqual((names, after), (["Sales", "Factory"], before))
		self.assertIn(first.name, ctx.classification_basis)
		names, today, ctx = self.figures(self.statement())
		self.assertEqual(names, ["Office", "Sales"])
		self.assertEqual(today["OPEX_ADMIN"], (0, 0))
		self.assertFalse(ctx.get("classification_basis"))

	def test_the_message_and_the_percentages_of_a_release(self):
		"""A released plan keeps its own signs, whatever the company's sign policy says today (D-17). Each column has its
		percentage of the plan: Sales has a base, the factory has none (D-15)."""
		first = self.released()
		page = frappe._dict(
			company=COMPANY, from_date=JAN, to_date="2027-02-28", group_by="Configured Columns", show_plan=1,
			reporting_view="Default View", allocation_view="Original Cost Centers", show_ratios=1,
			include_default_book_entries=1,
		)  # fmt: skip
		for mode in ("Legacy", "Deterministic"):
			frappe.db.set_value(MAPPING, self.mapping.name, "sign_policy_mode", mode)
			columns, rows, message, *_more = apl.execute(frappe._dict(page, plan_release=first.name))
			self.assertIn(f"Signs of the plan: the ones approved with {first.name}.", message)
			self.assertNotIn("Deterministic", message)
			self.assertIn("Deterministic, which this report always uses", apl.execute(page)[2])
		names = {c["label"]: c["fieldname"] for c in columns}
		lines = {
			r.line_code: r for r in rows if r.get("line_code") and r.row_kind not in ("detail", "disclosure")
		}
		profit = lines["NET_PROFIT"]
		sales = lines["REV_NET"][names["Sales: Plan"]]
		self.assertAlmostEqual(profit[names["Sales: Plan %"]], profit[names["Sales: Plan"]] / sales * 100)
		self.assertAlmostEqual(profit.plan_pct, profit.plan / lines["REV_NET"].plan * 100)
		self.assertIsNone(profit.get(names["Factory: Plan %"]))
		self.assertTrue(profit[names["Factory: Plan"]])

	def test_a_month_planned_at_zero(self):
		"""No plan, a plan of nothing and a base of nothing are three things. February has a plan of cost and one of
		zero sales: its percentage is not there, and 0% is shown only for an amount of zero over sales."""
		pct, measures = income_statement._pct, income_statement._measures
		self.assertEqual((pct(0, 100), pct(100, 0), pct(0, 0)), (0, None, None))
		item, base = frappe._dict(actual=0, plan=0.0, ly=0), frappe._dict(actual=0, plan=200.0, ly=0)
		self.assertEqual(measures(item, 1, True, False, base).plan_pct, 0)
		self.assertIsNone(measures(frappe._dict(item, plan=None), 1, True, False, base).plan_pct)
		self.assertIsNone(
			measures(frappe._dict(item, plan=5.0), 1, True, False, frappe._dict(base, plan=0.0)).plan_pct
		)
		self.assertIsNone(measures(item, 1, True, False, frappe._dict(base, plan=None)).plan_pct)

	def test_a_reference_column(self):
		"""Shown beside the Total and never in it, from the release as the other columns are."""
		self.mapping.append(
			"reporting_columns", column("NOTE", "S02", include_by_default=0, reference_only=1)
		)
		for row in self.mapping.reporting_columns:
			if row.cost_center == center("P01"):
				row.update({"include_by_default": 0, "reference_only": 1})
		self.mapping.save()
		first = self.released()
		names, before, _ctx = self.figures(self.statement(plan_release=first.name))
		self.assertEqual((len(names), before["COGS_MFG"]), (3, (0, 0)))  # P01 alone has factory cost
		rows = self.statement(plan_release=first.name)[0]
		factory = next(r for r in rows if r.get("line_code") == "COGS_MFG" and r.row_kind != "detail")
		self.assertEqual(flt(factory.g1_plan), 1600)  # 2 x (10,400 - 10,000 loaded + 400)
		doc = self.second_plan(first)
		self.released(doc)
		self.assertEqual(self.figures(self.statement(plan_release=first.name))[1], before)

	def test_a_release_that_was_replaced(self):
		first = self.released()
		shown = self.figures(self.statement(plan_release=first.name))[1]
		doc = frappe.get_doc("Plan Version", frappe.get_doc("Plan Version", first.plan_version).new_version())
		self.source.rows[0]["signed_base_amount"] = 9500
		apply(doc)
		self.released(approve(doc))
		self.assertEqual(self.figures(self.statement(plan_release=first.name))[1], shown)
		self.assertEqual(self.figures(self.statement())[1]["REV_LOCAL"][0], shown["REV_LOCAL"][0] + 500)

	def test_one_from_before_says_so(self):
		first = self.released()
		frappe.db.set_value(
			"Plan Version",
			first.plan_version,
			{"classification_snapshot": None, "classification_digest": None},
		)
		frappe.db.set_value("Plan Release", first.name, "classification_digest", None)
		ctx = self.figures(self.statement(plan_release=first.name))[2]
		self.assertIn("Legacy Unverified", ctx.classification_basis)

	def test_what_cannot_be_asked(self):
		first = self.released()
		self.assertRefused(
			"is not a release of",
			self.statement,
			plan_release=first.name,
			company="FB Test Co",
			reporting_view=None,
			group_by="Combined",
		)
		reader = user("fsp-part@example.com", "Accounts Manager")
		frappe.get_doc(
			doctype="User Permission", user=reader, allow="Cost Center", for_value=center("S01")
		).insert()
		frappe.set_user(reader)
		self.assertRaises(frappe.PermissionError, self.statement, plan_release=first.name)

	def test_part_of_a_month_and_months_apart(self):
		first = self.released()
		_names, figures, _ctx = self.figures(self.statement(plan_release=first.name, to_date="2027-01-15"))
		self.assertEqual(figures["OPEX_ADMIN"][0], 483.87)  # 15 of 31 days of 1,000
		names, figures, _ctx = self.figures(
			self.statement(
				plan_release=first.name,
				periodicity="Monthly",
				group_by="Combined",
				reporting_view="Full Scope",
			)
		)
		self.assertEqual((len(names), figures["OPEX_ADMIN"][0]), (2, 2000))
