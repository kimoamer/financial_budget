import frappe


def after_install():
	# persist the Single's defaults so every worker reads the same explicit values
	frappe.get_single("Financial Budget Settings").save(ignore_permissions=True)
	# patches are not run on a new site: seed the built-in statement template here too
	from financial_budget.financial_budget.advanced_statements.statement_template import seed_manufacturing

	seed_manufacturing()
