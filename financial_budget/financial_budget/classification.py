"""The financial statement a plan was approved with: template, rules, lines, signs and reporting columns.

A mapping is changed over the years, and a plan that was published must not move with it. So a Plan Version keeps
what the mapping said when it was approved, a release is stopped when that changed in between, and whoever reads
the release reads it with this copy. It says where amounts go, by which rule, and what was decided of the factory's
costs that no item had: the lines of the plan and the details of the Revenue Budget are named by their fingerprints."""

import json

import frappe
from frappe import _
from frappe.utils import cint, cstr

from financial_budget.financial_budget import factory_shares, planning, revenue_plan
from financial_budget.financial_budget.advanced_statements import (
	reporting_view,
	statement_template,
	temporary_allocation,
)
from financial_budget.financial_budget.advanced_statements.mapping import (
	UNMAPPED,
	Mapping,
	Resolution,
	get_mapping_doc,
)

FORMAT = 1
SNAPSHOT, DIGEST = "classification_snapshot", "classification_digest"  # fields of the Plan Version
VERIFIED, UNVERIFIED = "VERIFIED", "LEGACY_UNVERIFIED"
POLICIES = ("sign_policy_mode", "overlap_policy_mode", "allocation_mapping_basis")
ACCOUNT = ("name", "lft", "rgt", "root_type", "is_group", "balance_must_be")
CENTER = ("name", "lft", "rgt")
SHOWN = 10


# taking it


def take(plan, lines):
	"""What the mapping of the company says today, for a plan with these lines."""
	doc = get_mapping_doc(plan.company)
	mapping = Mapping(plan.company, doc=doc)
	definition = mapping.definition
	accounts = {name: a for name, a in mapping.accounts.items() if a.root_type in statement_template.PL_ROOTS}
	cells = sorted(
		{(line["account"], line["cost_center"]) for line in lines}, key=lambda c: (c[0], c[1] or "")
	)
	rules = [r for r in mapping.rules if r.account in accounts]
	policies = {month: entry.get("policy") for month, entry in revenue_plan.applied(plan).items()}
	return {
		"format": FORMAT,
		"company": plan.company,
		"template": {
			"name": definition.name,
			"version": definition.version,
			"hash": definition.hash,
			"lines": [{f: row.get(f) for f in statement_template.FIELDS} for row in definition.rows],
		},
		"mapping": {
			"name": doc.name if doc else None,
			"hash": mapping.hash,
			"allocation": temporary_allocation.config(doc),
			**{field: doc.get(field) if doc else None for field in POLICIES},
		},
		"rules": [[r.account, r.cost_center, r.report_line, r.sign_policy] for r in rules],
		"rule_rows": [
			r.idx for r in rules
		],  # their rows in the mapping, which has rules of other accounts too
		"accounts": [[a[f] for f in ACCOUNT] for a in in_order(accounts)],
		"cost_centers": [[c[f] for f in CENTER] for c in in_order(mapping.cost_centers)],
		"columns": columns(doc),
		"include_unassigned": cint(doc.include_unassigned) if doc else 0,
		"cells": [[a, c, found.code, found.status] for a, c in cells for found in [mapping.resolve(a, c)]],
		"decided_by": [[a, c, mapping.resolve(a, c).rule] for a, c in cells],
		"routed_by": revenue_plan.routing_rules(plan.name) if policies else [],
		"details": {"plan": plan.fingerprint, "revenue": plan.detail_fingerprint},
		# whom the factory's costs that stayed out of the stock were given to, and how the source valued its stock
		"factory": [
			dict(decision, policy=policies.get(decision["month"]))
			for decision in (factory_shares.decisions(plan.name) if plan.get("factory_fingerprint") else [])
		],
		"factory_fingerprint": plan.get("factory_fingerprint") or None,
		"policies": policies,
	}


def in_order(tree):
	return sorted(tree.values(), key=lambda node: node.lft)


def columns(doc):
	"""The reporting columns with every cost center in them, or None when the company shows none."""
	if not reporting_view.enabled(doc):
		return None
	found = reporting_view.Columns(doc)
	out = []
	for code in found.order:
		label, arabic, default, reference = found.info[code]
		out.append(
			{
				"code": code,
				"label": label,
				"arabic_label": arabic,
				"default": default,
				"reference": reference,
				"members": sorted(found.members[code]),
			}
		)
	return out


def pack(snapshot):
	return json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# comparing


def differences(old, new):
	"""What changed in the meaning of the plan, as texts. An account or a cost center that did not exist then, and a
	rule that names one, change nothing of what was approved."""
	accounts = {a[0] for a in old["accounts"]}
	centers = {c[0] for c in old["cost_centers"]}

	def rules(snapshot):
		return {tuple(r) for r in snapshot["rules"] if r[0] in accounts and (not r[1] or r[1] in centers)}

	def shown(snapshot):
		if snapshot["columns"] is None:
			return None
		return [
			dict(column, members=[m for m in column["members"] if m in centers])
			for column in snapshot["columns"]
		]

	out = []
	template = [new["template"][f] for f in ("name", "version", "hash")]
	if [old["template"][f] for f in ("name", "version", "hash")] != template:
		out.append(
			_("the statement template was {0}, version {1}, and is {2}, version {3}").format(
				old["template"]["name"], old["template"]["version"], template[0], template[1]
			)
		)
	if any(old["mapping"][f] != new["mapping"][f] for f in (*POLICIES, "allocation")):
		out.append(_("the policies of the Financial Statement Mapping"))
	lines = {(a, c): line for a, c, line, _status in new["cells"]}
	moved = [
		f"{a}, {c or _('no cost center')}: {line} → {lines[a, c]}"
		for a, c, line, _status in old["cells"]
		if (a, c) in lines and lines[a, c] != line
	]
	other = {r[0] for r in rules(old) ^ rules(new)}
	if moved:
		out.append(_("the lines of these amounts: {0}").format(listed(moved)))
	elif other:
		out.append(_("the rules of these accounts: {0}").format(listed(sorted(other))))
	if shown(old) != shown(new) or old["include_unassigned"] != new["include_unassigned"]:
		out.append(_("the reporting columns"))
	if old.get("factory_fingerprint") != new.get("factory_fingerprint"):
		out.append(_("the shares of the factory's costs"))
	return out


def listed(names):
	return "; ".join(names[:SHOWN]) + (" …" if len(names) > SHOWN else "")


def problems(plan):
	"""Why an approved plan cannot be released with the statement of today. None when it was approved before its
	statement was kept, so that nothing can be said."""
	if not is_whole(plan):
		return [_("The statement lines kept with {0} were changed").format(plan.name)]
	if not plan.get(SNAPSHOT):
		return None
	lines = frappe.get_all("Plan Line Item", {"plan_version": plan.name}, ["account", "cost_center"], limit=0)
	found = differences(json.loads(plan.get(SNAPSHOT)), take(plan, lines))
	return found and [
		_(
			"The financial statement changed after the plan was approved: {0}. Make a new version and review it, or put the mapping back"
		).format("; ".join(found))
	]


# reading it back


def is_whole(plan, release=None):
	"""Whether the copy is the one that was written, and the one the release was made from."""
	text, digest = plan.get(SNAPSHOT), plan.get(DIGEST)
	if release and cstr(release.get(DIGEST)) != cstr(digest):
		return False
	return planning.digest(text) == digest if text else not digest


class Published(Mapping):
	"""The mapping as it was. It answers as the one of today does, from the copy and not from the company."""

	def __init__(self, snapshot):
		self.company, self.hash = snapshot["company"], snapshot["mapping"]["hash"]
		template = snapshot["template"]
		self.definition = statement_template.Definition(
			template["name"], template["version"], [frappe._dict(line) for line in template["lines"]]
		)
		self.unclassified = dict(self.definition.unclassified)
		self.accounts = {a[0]: frappe._dict(zip(ACCOUNT, a, strict=True)) for a in snapshot["accounts"]}
		self.cost_centers = {
			c[0]: frappe._dict(zip(CENTER, c, strict=True)) for c in snapshot["cost_centers"]
		}
		rows = snapshot.get("rule_rows") or range(1, len(snapshot["rules"]) + 1)
		self.rules = [
			frappe._dict(idx=i, account=account, cost_center=center, report_line=line, sign_policy=sign)
			for i, (account, center, line, sign) in zip(rows, snapshot["rules"], strict=True)
		]
		self.source_basis = snapshot["mapping"]["allocation_mapping_basis"] == "Source"
		self.doc = frappe._dict(
			company=self.company,
			enable_default_reporting_view=int(snapshot["columns"] is not None),
			include_unassigned=snapshot["include_unassigned"],
			default_allocation_view=temporary_allocation.ORIGINAL,
			published_columns=snapshot["columns"],
		)
		self._cache = {}

	def is_later(self, account, cost_center=None):
		"""Made after the plan was approved, so nobody said then where it goes."""
		return account not in self.accounts or bool(cost_center and cost_center not in self.cost_centers)

	def resolve(self, account, cost_center=None):
		if not self.is_later(account, cost_center):
			return super().resolve(account, cost_center)
		root = frappe.get_cached_value("Account", account, "root_type")
		return Resolution(
			account=account,
			cost_center=cost_center,
			root_type=root,
			code=self.unclassified.get(root),
			status=UNMAPPED,
			rule=None,
			shadowed=[],
			later=True,
		)

	def describe(self, res):
		if res.get("later"):
			return {"mapping_rule": _("Made after the plan was approved"), "shadowed_rules": None}
		return super().describe(res)


def published(plan):
	"""The mapping the plan was approved with, or None for a plan from before it was kept."""
	text = plan.get(SNAPSHOT)
	return Published(json.loads(text)) if text else None


def unverified(name):
	return _(
		"{0} was approved before its statement lines were kept (Legacy Unverified): amounts entered by hand are on the lines of today's mapping, which may not be the ones that were published"
	).format(name)
