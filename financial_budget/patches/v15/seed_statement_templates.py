"""Seed the Manufacturing v1 statement template and select it on existing mappings.

Idempotent: an existing template is never changed, a mapping that already has a P&L Template keeps
it, and nothing else on a mapping changes (its rules, allocation and policies stay as they are).
Completed prepared reports are marked outdated only when a mapping was changed."""

import frappe

from financial_budget.financial_budget.advanced_statements import statement_template as st
from financial_budget.financial_budget.advanced_statements.mapping import config_hash


def execute():
	template = st.seed_manufacturing()
	if template.config_hash != st.legacy().hash:  # a template of that name that is not v1: leave it
		print(f"Financial Statement Template {st.LEGACY} differs from the built-in v1; mappings not changed.")
		return
	names = frappe.get_all(
		"Financial Statement Mapping", filters={"pl_template": ("is", "not set")}, pluck="name"
	)
	for name in names:
		doc = frappe.get_doc("Financial Statement Mapping", name)
		doc.pl_template = st.LEGACY
		# stored without a save: the rules are already valid for v1 and nothing else changes
		doc.db_set({"pl_template": st.LEGACY, "config_hash": config_hash(doc)}, update_modified=False)
		# its configuration hash changed: its prepared results are not offered again
		st.expire_prepared_reports("Outdated: P&L template selected by migration", company=doc.company)
