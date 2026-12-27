"""What the Temporary Allocation splits of a company's actual amounts, for an app that divides the same ledger. A contract
of its own, called on the server only. It says what is covered and changes nothing."""

import frappe
from frappe.utils import getdate

from financial_budget.financial_budget.advanced_statements import mapping, temporary_allocation

SCHEMA = "financial_budget.temporary_allocation.v1"


def read_rules(company, from_date, to_date, lock=False):
	"""None when nothing of the period is split, else {schema_version, reference, covers}.

	covers(account, cost center, posting date) gives [(target, percentage)], or None for what stays where it was posted.
	reference is the text of the rules, the same while they are the same. lock: the rules as committed now, not as this
	transaction first saw them, and nobody changes them until it ends. Whoever locks takes the lock of the Company first."""
	doc = mapping.get_mapping_doc(company, lock=lock)
	if not temporary_allocation.enabled(doc) or not doc.allocate_actual:
		return None
	start, end = getdate(doc.allocation_from_date), getdate(doc.allocation_to_date)
	if start > getdate(to_date) or end < getdate(from_date):
		return None
	state = temporary_allocation.state_of(doc)

	def covers(account, cost_center, posting_date):
		if cost_center not in state.rules or not start <= getdate(posting_date) <= end:
			return None
		return temporary_allocation.targets_of(state, account, cost_center)

	return frappe._dict(
		schema_version=SCHEMA,
		company=company,
		reference=frappe.as_json(
			{"mapping": doc.name, "rules": temporary_allocation.config(doc)}, indent=None
		),
		covers=covers,
	)
