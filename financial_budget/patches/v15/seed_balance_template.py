"""Add the built-in Balance Sheet structure as an Active template to copy from.

No mapping is changed: one without a Balance Sheet Template uses the same structure from the code."""

from financial_budget.financial_budget.advanced_statements import balance_template


def execute():
	balance_template.seed()
