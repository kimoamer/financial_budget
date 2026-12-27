import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, get_first_day, get_last_day, getdate

from financial_budget.financial_budget import planning

MATCH = (
	"company",
	"enabled",
	"priority",
	"from_date",
	"to_date",
	"event",
	"sales_channel",
	"source_currency",
	"match_item_group",
	"item_code",
	"match_customer_group",
	"customer",
	"account",
	"replaces_item_account",
	"center_source",
	"cost_center",
)
# what the source does not know about an amount cannot be asked for in a rule
UNKNOWN = {
	"Factory Cost Absorbed": (
		"match_item_group",
		"item_code",
		"match_customer_group",
		"customer",
		"sales_channel",
		"source_currency",
	),
	"Commercial Discount": ("source_currency",),
	"Cost of Goods Sold": ("source_currency",),
}


def asks(rule):
	"""What the rule asks for. ERPNext writes the new group of a customer into a rule for that customer, which does not look at it."""
	return [None if f == "match_customer_group" and rule.customer else rule.get(f) or None for f in MATCH]


class RevenueBudgetMapping(Document):
	"""Where one kind of amount of the approved revenue plan goes: account and cost center.

	The groups are named match_*, because Frappe fills a new link called customer_group or item_group with the
	site's default, which would narrow the rule without anyone choosing it."""

	def validate(self):
		self.sales_channel = (self.sales_channel or "").strip().upper()
		if self.event != "Gross Sales":
			self.replaces_item_account = 0
		if self.center_source == "Product":
			self.cost_center = None
		if self.item_code:
			self.match_item_group = None
		if self.customer:
			self.match_customer_group = None
		self.check_months()
		for field in UNKNOWN.get(self.event, ()):
			if self.get(field):
				frappe.throw(
					_("{0} does not come with a {1}, so a rule for it cannot name one").format(
						_(self.event), _(self.meta.get_label(field))
					)
				)
		self.check_destination()
		if self.enabled:
			self.check_twins()
		before = self.get_doc_before_save()
		if not before or asks(self) != asks(before):
			self.revision = cint(before and before.revision) + 1

	def check_months(self):
		"""The plan has whole months, so a rule cannot start or end inside one."""
		if self.from_date and getdate(self.from_date) != get_first_day(self.from_date):
			frappe.throw(_("From Month must be the first day of a month"))
		if self.to_date and getdate(self.to_date) != get_last_day(self.to_date):
			frappe.throw(_("To Month must be the last day of a month"))
		if self.from_date and self.to_date and getdate(self.from_date) > getdate(self.to_date):
			frappe.throw(_("From Month is after To Month"))

	def check_destination(self):
		if self.center_source == "This Rule" and not self.cost_center:
			frappe.throw(_("Choose a cost center, or take it from the product"))
		for doctype, name in (("Account", self.account), ("Cost Center", self.cost_center)):
			if not name:
				continue
			found = frappe.db.get_value(doctype, name, ["company", "is_group", "disabled"], as_dict=True)
			if found.company != self.company:
				frappe.throw(_("{0} does not belong to {1}").format(name, self.company))
			if found.is_group or found.disabled:
				frappe.throw(_("{0} is a group or is disabled").format(name))
		if frappe.db.get_value("Account", self.account, "root_type") not in planning.ROOTS:
			frappe.throw(_("{0} is not an income or expense account").format(self.account))

	def check_twins(self):
		"""A rule for exactly the same amounts and months, with another destination, could never be chosen."""
		same = {
			f: self.get(f) or ("is", "not set")
			for f in (
				"event",
				"sales_channel",
				"source_currency",
				"match_item_group",
				"item_code",
				"match_customer_group",
				"customer",
			)
			if not (f == "match_customer_group" and self.customer)
		}
		others = frappe.get_all(
			self.doctype,
			filters={
				**same,
				"company": self.company,
				"enabled": 1,
				"priority": cint(self.priority),
				"name": ("!=", self.name or ""),
			},
			fields=[
				"name",
				"from_date",
				"to_date",
				"account",
				"center_source",
				"cost_center",
				"replaces_item_account",
			],
		)
		for other in others:
			apart = (self.to_date and other.from_date and getdate(self.to_date) < other.from_date) or (
				other.to_date and self.from_date and other.to_date < getdate(self.from_date)
			)
			place, theirs = (
				(r.account, r.center_source, r.cost_center or None, cint(r.replaces_item_account))
				for r in (self, other)
			)
			if not apart and place != theirs:
				frappe.throw(
					_(
						"{0} covers the same amounts and sends them elsewhere. Change it, or give one a higher priority"
					).format(other.name)
				)
