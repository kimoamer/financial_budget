app_name = "financial_budget"
app_title = "Financial Budget"
app_publisher = "kimoamer"
app_description = "Budgets, variances and planned statements inside the standard ERPNext financial reports"
app_email = "farisamer2040@gmail.com"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "financial_budget",
# 		"logo": "/assets/financial_budget/logo.png",
# 		"title": "Financial Budget",
# 		"route": "/financial_budget",
# 		"has_permission": "financial_budget.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/financial_budget/css/financial_budget.css"
# app_include_js = "/assets/financial_budget/js/financial_budget.js"

# include js, css files in header of web template
# web_include_css = "/assets/financial_budget/css/financial_budget.css"
# web_include_js = "/assets/financial_budget/js/financial_budget.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "financial_budget/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "financial_budget/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "financial_budget.utils.jinja_methods",
# 	"filters": "financial_budget.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "financial_budget.install.before_install"
# figures of the whole company: a user limited to a customer, an item or another part of the ledger gets none of them
_ACCESS = "financial_budget.financial_budget.access."
_MATCHING = "financial_budget.financial_budget.doctype.intercompany_matching.intercompany_matching."
_WHOLE_COMPANY = (
	"Plan Version",
	"Plan Release",
	"Plan Line Item",
	"Revenue Plan Detail",
	"Revenue Plan Request",
	"Cash Plan",
	"Budgeted Balance Sheet",
)
_TABLES = (
	"Plan Exclusion",
	"Plan Rule",
	"Plan Adjustment",
	"Plan Release Target",
	"Cash Plan Item",
	"Cash Plan Month",
	"Cash Plan Line",
	"Budgeted Balance Sheet Account",
	"Budgeted Balance Sheet Period",
)
has_permission = {
	**dict.fromkeys(_WHOLE_COMPANY, _ACCESS + "has_permission"),
	"Prepared Report": _ACCESS + "prepared_report_permission",
	"Intercompany Matching": _MATCHING + "has_permission",
}
override_doctype_class = {
	"Sales Invoice Item": "financial_budget.overrides.sales_invoice_item.InvoiceItemWithParentAccess",
}

permission_query_conditions = {
	**dict.fromkeys(_WHOLE_COMPANY + _TABLES, _ACCESS + "query_conditions"),
	"Sales Invoice Item": _ACCESS + "invoice_item_conditions",
	"Intercompany Matching": _MATCHING + "get_permission_query_conditions",
}

after_install = "financial_budget.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "financial_budget.uninstall.before_uninstall"
# after_uninstall = "financial_budget.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "financial_budget.utils.before_app_install"
# after_app_install = "financial_budget.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "financial_budget.utils.before_app_uninstall"
# after_app_uninstall = "financial_budget.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "financial_budget.notifications.get_notification_config"

# Awesome Bar
# -----------
# Extra search results: list of dicts with label, description, route, index.
# route: ["List", "ToDo"], "/desk/docs/some/page", or "https://example.com"
# awesomebar_search = ["financial_budget.search.awesomebar_results"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	# a prepared statement is not published when its mapping changed while it ran
	"Prepared Report": {
		"validate": "financial_budget.financial_budget.advanced_statements.statement_template.guard_prepared_report"
	},
	# a result prepared under the access of before is not shown again
	"User Permission": dict.fromkeys(("after_insert", "on_update", "on_trash"), _ACCESS + "limits_changed"),
	"Customer Group": {"after_rename": "financial_budget.financial_budget.revenue_plan.group_renamed"},
	# configured reporting columns expand on the cost center tree
	"Cost Center": {
		event: "financial_budget.financial_budget.advanced_statements.reporting_view.cost_center_changed"
		for event in ("after_insert", "on_update", "on_trash", "after_rename")
	},
}

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"financial_budget.tasks.all"
# 	],
# 	"daily": [
# 		"financial_budget.tasks.daily"
# 	],
# 	"hourly": [
# 		"financial_budget.tasks.hourly"
# 	],
# 	"weekly": [
# 		"financial_budget.tasks.weekly"
# 	],
# 	"monthly": [
# 		"financial_budget.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "financial_budget.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "financial_budget.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "financial_budget.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["financial_budget.utils.before_request"]
# after_request = ["financial_budget.utils.after_request"]

# Job Events
# ----------
# before_job = ["financial_budget.utils.before_job"]
# after_job = ["financial_budget.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"financial_budget.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []


scheduler_events = {
	# drafts after a month is closed, for companies with a Planning Schedule
	"daily": ["financial_budget.financial_budget.doctype.planning_schedule.planning_schedule.run_daily"]
}

# with its owner: for a name alone Frappe asks api.github.com whose it is, and an install without that address stops
required_apps = ["frappe/erpnext"]

# Python wrappers around the three standard ERPNext financial reports.
# The wrapper itself re-checks per call that this app is installed on the
# current site and enabled (modules are shared by all sites of a worker).
before_request = ["financial_budget.patches.financial_reports.apply"]
before_job = ["financial_budget.patches.financial_reports.apply"]

# Appends the budget filters to the three standard report scripts only,
# and freezes the header row and Line column of the Advanced Profit and Loss Excel export.
override_whitelisted_methods = {
	"frappe.desk.query_report.get_script": "financial_budget.overrides.query_report.get_script",
	"frappe.desk.query_report.export_query": "financial_budget.overrides.query_report.export_query",
	"frappe.desk.query_report.run": "financial_budget.overrides.query_report.run",
}

after_install = "financial_budget.install.after_install"
before_uninstall = "financial_budget.patches.financial_reports.before_uninstall"
