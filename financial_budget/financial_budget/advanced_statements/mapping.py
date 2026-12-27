"""Financial Statement Mapping: account (+ optional cost center) to a template line.

Precedence is lexicographic, never a weighted score and never row order:
1. account specificity: exact leaf, then the deepest matching account group;
2. within it, cost center specificity: deepest matching cost center, then a rule without one;
3. equal top rules with the same line and sign collapse into one; different ones are a Conflict.
No rule: the root's Unclassified line ("Unmapped"). A missing cost center never matches a CC rule.
"""

import hashlib
import json

import frappe
from frappe import _

from financial_budget.financial_budget.advanced_statements import (
	balance_template,
	reporting_view,
	statement_template,
	templates,
	temporary_allocation,
)

MAPPED, UNMAPPED, CONFLICT = "Mapped", "Unmapped", "Conflict"
TARGET, SOURCE = "Target", "Source"  # Allocation Mapping Basis
NO_RULE_WIDTH = 10**12  # a rule without cost center ranks after every cost center rule


def get_mapping_doc(company, lock=False):
	"""lock: as committed now, not as this transaction first saw it, and kept so until it ends."""
	name = frappe.db.get_value("Financial Statement Mapping", {"company": company}, for_update=lock)
	return frappe.get_doc("Financial Statement Mapping", name, for_update=lock) if name else None


def config_hash(doc):
	if not doc:
		return None
	payload = {
		"template": doc.template,
		"sign": doc.sign_policy_mode,
		"overlap": doc.overlap_policy_mode,
		"rules": sorted(
			(r.account, r.cost_center or "", r.report_line, r.sign_policy or "") for r in doc.get("rules", [])
		),
	}
	if doc.get("pl_template"):  # only when selected: a mapping on the built-in v1 keeps its hash
		definition = statement_template.for_mapping(doc)
		payload["pl_template"] = [definition.name, definition.version, definition.hash]
	if doc.get("bs_template"):  # likewise
		balance = balance_template.for_mapping(doc)
		payload["bs_template"] = [balance.name, balance.version, balance.hash]
	if doc.get("allocation_mapping_basis") == SOURCE:  # only when not the default Target
		payload["allocation_mapping_basis"] = SOURCE
	allocation = temporary_allocation.config(doc)
	if allocation:  # only when enabled: every other mapping keeps its hash
		payload["allocation"] = allocation
	view = reporting_view.config(doc)
	if view:  # only when enabled, likewise
		payload["reporting_view"] = view
	return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


class Resolution(frappe._dict):
	pass


class Mapping:
	def __init__(self, company, doc=None, rules=None, definition=None):
		self.company = company
		self.doc = doc if doc is not None else get_mapping_doc(company)
		# P&L structure: the mapping's template (or the one shared by a combined report)
		self.definition = definition or statement_template.for_mapping(self.doc)
		self.balance = balance_template.for_mapping(self.doc)
		self.unclassified = {**self.balance.unclassified, **self.definition.unclassified}
		if doc is None:  # read for a report: a prepared result is checked against it before publishing
			statement_template.record_configuration(company, self.doc.config_hash if self.doc else None)
		self.accounts = {
			a.name: a
			for a in frappe.get_all(
				"Account",
				filters={"company": company},
				fields=[
					"name",
					"lft",
					"rgt",
					"root_type",
					"is_group",
					"parent_account",
					"balance_must_be",
					"disabled",
					"account_name",
					"account_number",
					"account_type",
					"report_type",
				],
			)
		}
		self.cost_centers = {
			c.name: c
			for c in frappe.get_all(
				"Cost Center", filters={"company": company}, fields=["name", "lft", "rgt"]
			)
		}
		source = rules if rules is not None else (self.doc.get("rules", []) if self.doc else [])
		self.rules = [
			frappe._dict(
				idx=r.get("idx") or i + 1,
				account=r.get("account"),
				cost_center=r.get("cost_center") or None,
				report_line=r.get("report_line"),
				sign_policy=r.get("sign_policy") or None,
			)
			for i, r in enumerate(source)
		]
		self.hash = config_hash(self.doc)
		self._cache = {}
		# Allocation Mapping Basis: which cost center classifies a temporary allocation share
		self.source_basis = bool(self.doc and self.doc.get("allocation_mapping_basis") == SOURCE)

	def _width(self, tree, name):
		node = tree.get(name)
		return (node.rgt - node.lft) if node else None

	def _covers(self, tree, outer, inner):
		a, b = tree.get(outer), tree.get(inner)
		return bool(a and b and a.lft <= b.lft and b.rgt <= a.rgt)

	def candidates(self, account, cost_center=None):
		"""Matching rules with their rank (lower is more specific)."""
		out = []
		for r in self.rules:
			if not self._covers(self.accounts, r.account, account):
				continue
			if r.cost_center:
				if not cost_center or not self._covers(self.cost_centers, r.cost_center, cost_center):
					continue
				cc_rank = self._width(self.cost_centers, r.cost_center)
			else:
				cc_rank = NO_RULE_WIDTH
			out.append(((self._width(self.accounts, r.account), cc_rank), r))
		return sorted(out, key=lambda x: (x[0], x[1].idx))

	def resolve(self, account, cost_center=None):
		key = (account, cost_center)
		if key in self._cache:
			return self._cache[key]
		acc = self.accounts.get(account)
		root = acc.root_type if acc else None
		ranked = self.candidates(account, cost_center)
		res = Resolution(account=account, cost_center=cost_center, root_type=root, rule=None, shadowed=[])
		if not ranked:
			res.update(code=self.unclassified.get(root), status=UNMAPPED)
		else:
			top = [r for rank, r in ranked if rank == ranked[0][0]]
			res.shadowed = [r.idx for rank, r in ranked if rank != ranked[0][0]]
			targets = {r.report_line for r in top}
			if len(targets) > 1:
				res.update(code=self.unclassified.get(root), status=CONFLICT, conflict=[r.idx for r in top])
			else:
				res.update(code=top[0].report_line, status=MAPPED, rule=top[0].idx)
		self._cache[key] = res
		return res

	def resolve_share(self, account, cost_center, source=None):
		"""Resolution of an amount on `cost_center`. A temporary allocation share from `source` is
		classified on the source's rules under the Source basis; it still belongs to `cost_center`."""
		return self.resolve(account, source if source and self.source_basis else cost_center)

	def describe(self, res):
		"""Preview fields for a resolution: the winning rule and the rules it shadows."""
		if res.status == CONFLICT:
			rule = _("Conflict: rows {0}").format(", ".join(str(i) for i in res.conflict))
		elif res.rule:
			rule = _("Row {0}").format(res.rule)
		else:
			rule = _("No rule")
		return {"mapping_rule": rule, "shadowed_rules": ", ".join(str(i) for i in res.shadowed) or None}

	def explicit_sign(self, account):
		"""(policy | None, conflict) from the most specific account rule that sets a sign, ignoring CC."""
		ranked = [
			(self._width(self.accounts, r.account), r)
			for r in self.rules
			if r.sign_policy and self._covers(self.accounts, r.account, account)
		]
		if not ranked:
			return None, False
		best = min(w for w, _r in ranked)
		policies = {r.sign_policy for w, r in ranked if w == best}
		return (policies.pop(), False) if len(policies) == 1 else (None, True)

	def has_split_below(self, account, cost_center):
		"""Codes a budget on `cost_center` could reach through rules on its descendant cost centers.

		Used for parent budgets: if descendants of the budget's cost center map the account to other
		lines than the parent itself does, the parent plan has no unique destination."""
		own = self.resolve(account, cost_center).code
		codes = set()
		for r in self.rules:
			if (
				r.cost_center
				and r.cost_center != cost_center
				and self._covers(self.cost_centers, cost_center, r.cost_center)
				and self._covers(self.accounts, r.account, account)
			):
				codes.add(self.resolve(account, r.cost_center).code)
		return {c for c in codes if c != own}


def line_codes(definition, balance=None):
	"""Codes a rule may target with their allowed roots: the Mapped lines of the P&L template and those
	of the Balance Sheet template (the built-in one when none is given)."""
	return {**(balance or balance_template.built_in()).mappable, **definition.mappable}


def line_label(definition, code, balance=None):
	if code in definition.by_code:
		return definition.label(code)
	return (balance or balance_template.built_in()).label(code)


def compatibility(doc, definition, balance=None):
	"""How the rules of `doc` fit `definition`: compatible, missing line, invalid account root.
	Nothing is changed: rules that do not fit must be remapped by the user."""
	balance = balance or balance_template.for_mapping(doc)
	codes = line_codes(definition, balance)
	accounts = dict(
		frappe.get_all("Account", filters={"company": doc.company}, fields=["name", "root_type"], as_list=1)
	)
	out = frappe._dict(compatible=[], missing=[], invalid_root=[])
	for row in doc.get("rules", []):
		item = frappe._dict(
			idx=row.idx, account=row.account, cost_center=row.cost_center, report_line=row.report_line
		)
		if row.account not in accounts:
			continue  # reported as an account of another company
		if row.report_line not in codes:
			out.missing.append(item)
		elif accounts.get(row.account) not in codes[row.report_line]:
			out.invalid_root.append(frappe._dict(item, root_type=accounts.get(row.account)))
		else:
			out.compatible.append(item)
	return out


def validate_rules(doc):
	"""Server-side checks for the mapping document (company, root, CC, sign consistency)."""
	mapping = Mapping(doc.company, doc=doc)
	definition, balance = mapping.definition, mapping.balance
	shared = sorted(set(definition.by_code) & set(balance.by_code))
	if shared:
		frappe.throw(
			_("Both templates use the line codes {0}. Choose templates whose codes differ.").format(
				", ".join(shared)
			)
		)
	codes = line_codes(definition, balance)
	fit = compatibility(doc, definition, balance)
	if fit.missing or fit.invalid_root:  # every row that does not fit, never only the first
		frappe.throw(
			"<br>".join(
				[
					_(
						"These rules do not fit P&L template {0} and Balance Sheet template {1}; remap them:"
					).format(definition.name, balance.name)
				]
				+ [
					_("Row {0}: {1} → {2} is not a line of the template").format(
						r.idx, r.account, r.report_line
					)
					for r in fit.missing
				]
				+ [
					_("Row {0}: a {1} account cannot be shown in {2} (allowed: {3})").format(
						r.idx,
						_(r.root_type or "?"),
						line_label(definition, r.report_line, balance),
						", ".join(_(x) for x in codes[r.report_line]),
					)
					for r in fit.invalid_root
				]
			),
			title=_("Rules to remap"),
		)
	seen = {}
	for row in doc.get("rules", []):
		acc = mapping.accounts.get(row.account)
		if not acc:
			frappe.throw(
				_("Row {0}: Account {1} does not belong to company {2}").format(
					row.idx, row.account, doc.company
				)
			)
		is_pl = row.report_line in definition.mappable
		if row.cost_center:
			if not is_pl:
				frappe.throw(
					_(
						"Row {0}: Cost Center rules are only for P&L lines; the balance sheet is company-level"
					).format(row.idx)
				)
			if row.cost_center not in mapping.cost_centers:
				frappe.throw(
					_("Row {0}: Cost Center {1} does not belong to company {2}").format(
						row.idx, row.cost_center, doc.company
					)
				)
		if row.sign_policy and not is_pl:
			frappe.throw(_("Row {0}: Plan Sign Policy only applies to P&L accounts").format(row.idx))
		row.line_label = line_label(definition, row.report_line, balance)
		key = (row.account, row.cost_center or "")
		if key in seen and seen[key].report_line != row.report_line:
			frappe.throw(
				_("Row {0}: {1} {2} is already mapped to {3} in row {4}").format(
					row.idx,
					row.account,
					row.cost_center or "",
					line_label(definition, seen[key].report_line, balance),
					seen[key].idx,
				)
			)
		seen[key] = row
	# one sign per account: rules on the same account (any cost center) must agree
	signs = {}
	for row in doc.get("rules", []):
		if row.sign_policy:
			if signs.setdefault(row.account, row.sign_policy) != row.sign_policy:
				frappe.throw(
					_("Account {0} has contradictory Plan Sign Policies; the sign is account-level").format(
						row.account
					)
				)
