"""One plan-sign resolver for every consumer (budget P&L, advanced P&L, BBS planned profit).

ERPNext budgets are entered as positive amounts. A contra account (a deduction inside its root:
scholarships or discounts under Income, recoveries under Expense) gets its budget negated in
natural-report terms.

Legacy (default for every company until it is reviewed and activated): Balance Must Be decides,
otherwise a negative actual in the range does. Kept unchanged so existing reports and approved
plans do not move silently.
Deterministic (company activation): explicit Plan Sign Policy > Balance Must Be > root type.
The actual never decides.
"""

from frappe.utils import flt

LEGACY, DETERMINISTIC = "Legacy", "Deterministic"
EXPLICIT, BALANCE, ROOT, CONFLICT = "Plan Sign Policy", "Balance Must Be", "Root Type", "Conflict"
SOURCES = (EXPLICIT, BALANCE, ROOT, CONFLICT)  # what decided a sign, the strongest first


def natural_side(root_type):
	return "Credit" if root_type == "Income" else "Debit"


def legacy_contra(account, actual):
	if account.balance_must_be:
		return account.balance_must_be != natural_side(account.root_type)
	return flt(actual) < 0


def deterministic_contra(account, explicit=None):
	"""(is_contra, source)."""
	if explicit in ("Natural", "Contra"):
		return explicit == "Contra", EXPLICIT
	if account.balance_must_be:
		return account.balance_must_be != natural_side(account.root_type), BALANCE
	return False, ROOT


def company_modes(company):
	import frappe

	row = frappe.db.get_value(
		"Financial Statement Mapping",
		{"company": company},
		["sign_policy_mode", "overlap_policy_mode"],
		as_dict=True,
	)
	return frappe._dict(
		sign=(row and row.sign_policy_mode) or LEGACY, overlap=(row and row.overlap_policy_mode) or "Legacy"
	)


class Resolver:
	"""contra(account, actual) for one company, in its activated mode (or a forced one)."""

	def __init__(self, company, mode=None, mapping=None):
		self.company = company
		self.mode = mode or company_modes(company).sign
		self._mapping = mapping

	@property
	def mapping(self):
		if self._mapping is None:
			from financial_budget.financial_budget.advanced_statements.mapping import Mapping

			self._mapping = Mapping(self.company)
		return self._mapping

	def explicit(self, account_name):
		if self.mode != DETERMINISTIC and self._mapping is None:
			return None, False
		return self.mapping.explicit_sign(account_name)

	def contra(self, account, actual=None):
		if self.mode == LEGACY:
			return legacy_contra(account, actual)
		policy, _conflict = self.explicit(account.name)
		return deterministic_contra(account, policy)[0]

	def describe(self, account, actual=None):
		"""Both behaviours side by side, for previews and review flags."""
		policy, conflict = self.mapping.explicit_sign(account.name)
		new, source = deterministic_contra(account, policy)
		old = legacy_contra(account, actual)
		review = conflict or (old != new and source == ROOT)
		return {
			"legacy": old,
			"deterministic": new,
			"source": CONFLICT if conflict else source,
			"needs_review": review,
		}


def signed_plan(amount, account, contra):
	"""Budget amount as profit contribution: income +, expense -, contra reversed."""
	sign = 1 if account.root_type == "Income" else -1
	return (-sign if contra else sign) * flt(amount)
