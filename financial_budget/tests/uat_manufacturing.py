"""End-to-end UAT company built only from submitted ERPNext documents (never direct GL rows).

Run once on the disposable test site; it commits, so the reports can also be opened in the UI:

    bench --site afs-test.local execute financial_budget.tests.uat_manufacturing.build

Fiscal years run July-June. FY 2024-2025 is closed by a Period Closing Voucher, FY 2025-2026 is
closed only to 2025-12-31 (partial closing), FY 2026-2027 is open. The amounts are chosen so the
expected statements can be worked out by hand (see uat_expected.py), independent of the code tested.
"""

import json

import frappe
from frappe.utils import flt

SITE = "afs-test.local"
COMPANY = "AFS Manufacturing Co"
ABBR = "AMC"
CURRENCY = "EGP"
FYS = (
	("AMC 2024-2025", "2024-07-01", "2025-06-30"),
	("AMC 2025-2026", "2025-07-01", "2026-06-30"),
	("AMC 2026-2027", "2026-07-01", "2027-06-30"),
)
LOG = {}


def a(name):
	return f"{name} - {ABBR}"


def cc(name):
	return f"{name} - {ABBR}"


def note(key, value):
	LOG.setdefault(key, []).append(value)


def insert(doc, submit=True):
	doc = frappe.get_doc(doc) if isinstance(doc, dict) else doc
	doc.insert()
	if submit:
		doc.submit()
	return doc


# ---------------------------------------------------------------------------------------------
# masters
# ---------------------------------------------------------------------------------------------
def masters():
	frappe.get_doc(
		doctype="Company",
		company_name=COMPANY,
		abbr=ABBR,
		default_currency=CURRENCY,
		country="Egypt",
		create_chart_of_accounts_based_on="Standard Template",
		chart_of_accounts="Standard",
	).insert()
	for name, start, end in FYS:
		insert(
			dict(
				doctype="Fiscal Year",
				year=name,
				year_start_date=start,
				year_end_date=end,
				companies=[{"company": COMPANY}],
			),
			submit=False,
		)
	for c in ("USD",):
		frappe.db.set_value("Currency", c, "enabled", 1)
	for date, rate in (("2026-09-10", 48), ("2026-10-10", 50), ("2026-11-30", 51)):
		insert(
			dict(
				doctype="Currency Exchange",
				date=date,
				from_currency="USD",
				to_currency=CURRENCY,
				exchange_rate=rate,
				for_buying=1,
				for_selling=1,
			),
			submit=False,
		)

	def account(name, parent, account_type=None, currency=None, is_group=0, must_be=None):
		insert(
			dict(
				doctype="Account",
				account_name=name,
				parent_account=a(parent),
				company=COMPANY,
				is_group=is_group,
				account_type=account_type,
				account_currency=currency,
				balance_must_be=must_be,
			),
			submit=False,
		)

	account("Export Sales", "Direct Income", "Income Account")
	account("Local Sales", "Direct Income", "Income Account")
	account("Sales Discounts", "Direct Income")
	account("Interest Expense", "Indirect Expenses", "Expense Account")
	account("Income Tax Expense", "Indirect Expenses", "Tax")
	account("Bank Charges", "Indirect Expenses", "Expense Account")
	account("Bank Loan", "Loans (Liabilities)")
	account("Bank EGP", "Bank Accounts", "Bank")
	account("Bank USD", "Bank Accounts", "Bank", currency="USD")
	account("Debtors USD", "Accounts Receivable", "Receivable", currency="USD")
	account("Cheques Under Collection", "Current Assets")

	root = frappe.db.get_value(
		"Cost Center", {"company": COMPANY, "is_group": 1, "parent_cost_center": ("is", "not set")}
	)
	for name, parent, group in (
		("Production", root, 1),
		("Line A", cc("Production"), 0),
		("Packaging", cc("Production"), 0),
		("Admin", root, 0),
		("Sales Dept", root, 0),
	):
		insert(
			dict(
				doctype="Cost Center",
				cost_center_name=name,
				parent_cost_center=parent,
				company=COMPANY,
				is_group=group,
			),
			submit=False,
		)

	company = frappe.get_doc("Company", COMPANY)
	company.update(
		{
			"round_off_cost_center": cc("Main"),
			"default_discount_account": a("Sales Discounts"),
			"exchange_gain_loss_account": a("Exchange Gain/Loss"),
			"unrealized_exchange_gain_loss_account": a("Exchange Gain/Loss"),
			"accumulated_depreciation_account": a("Accumulated Depreciation"),
			"depreciation_expense_account": a("Depreciation"),
			"depreciation_cost_center": cc("Line A"),
		}
	)
	company.save()
	frappe.db.set_single_value("Selling Settings", "enable_discount_accounting", 1)

	for name, currency, selling, buying in (
		("AMC Selling", CURRENCY, 1, 0),
		("AMC Buying", CURRENCY, 0, 1),
		("AMC Export", "USD", 1, 0),
	):
		insert(
			dict(
				doctype="Price List",
				price_list_name=name,
				currency=currency,
				selling=selling,
				buying=buying,
				enabled=1,
			),
			submit=False,
		)
	for bank in ("AMC Bank",):
		if not frappe.db.exists("Bank", bank):
			insert(dict(doctype="Bank", bank_name=bank), submit=False)
	for name, gl in (("AMC EGP", a("Bank EGP")), ("AMC USD", a("Bank USD"))):
		insert(
			dict(
				doctype="Bank Account",
				account_name=name,
				bank="AMC Bank",
				account=gl,
				company=COMPANY,
				is_company_account=1,
			),
			submit=False,
		)

	group = frappe.db.get_value("Customer Group", {"is_group": 0}) or "All Customer Groups"
	territory = frappe.db.get_value("Territory", {"is_group": 0}) or "All Territories"
	insert(
		dict(
			doctype="Customer", customer_name="AMC Local Customer", customer_group=group, territory=territory
		),
		submit=False,
	)
	insert(
		dict(
			doctype="Customer",
			customer_name="AMC Export Customer",
			customer_group=group,
			territory=territory,
			default_currency="USD",
			accounts=[{"company": COMPANY, "account": a("Debtors USD")}],
		),
		submit=False,
	)
	sgroup = frappe.db.get_value("Supplier Group", {"is_group": 0}) or "All Supplier Groups"
	for s in ("AMC Material Supplier", "AMC Machinery Supplier", "AMC Utility Supplier"):
		insert(dict(doctype="Supplier", supplier_name=s, supplier_group=sgroup), submit=False)

	insert(
		dict(
			doctype="Asset Category",
			asset_category_name="AMC Machinery",
			accounts=[
				{
					"company_name": COMPANY,
					"fixed_asset_account": a("Plants and Machineries"),
					"accumulated_depreciation_account": a("Accumulated Depreciation"),
					"depreciation_expense_account": a("Depreciation"),
				}
			],
		),
		submit=False,
	)
	igroup = frappe.db.get_value("Item Group", {"is_group": 0}) or "All Item Groups"
	for code, stock, rate, extra in (
		("AMC-RM", 1, 10, {}),
		("AMC-PK", 1, 2, {}),
		("AMC-FG", 1, 0, {}),
		("AMC-SVC", 0, 0, {}),
		("AMC-MACH", 0, 0, {"is_fixed_asset": 1, "asset_category": "AMC Machinery", "auto_create_assets": 0}),
	):
		insert(
			dict(
				doctype="Item",
				item_code=code,
				item_name=code,
				item_group=igroup,
				stock_uom="Nos",
				is_stock_item=stock,
				valuation_rate=rate,
				include_item_in_manufacturing=1 if code in ("AMC-RM", "AMC-PK") else 0,
				item_defaults=[
					{
						"company": COMPANY,
						"default_warehouse": a("Stores"),
						"income_account": a("Local Sales"),
						"selling_cost_center": cc("Sales Dept"),
						"buying_cost_center": cc("Line A"),
					}
				],
				**extra,
			),
			submit=False,
		)
	bom = insert(
		dict(
			doctype="BOM",
			item="AMC-FG",
			company=COMPANY,
			quantity=1,
			currency=CURRENCY,
			rm_cost_as_per="Valuation Rate",
			items=[
				{"item_code": "AMC-RM", "qty": 2, "rate": 10},
				{"item_code": "AMC-PK", "qty": 1, "rate": 2},
			],
		)
	)
	note("bom", bom.name)
	cash_classification_rules()


def category(name, direction, ctype, section=None):
	insert(
		dict(
			doctype="Liquidity Category",
			category_name=name,
			direction=direction,
			category_type=ctype,
			cash_flow_statement_section=section,
		),
		submit=False,
	)
	return name


def rule(source, cat, filters, priority=10):
	insert(
		dict(
			doctype="Liquidity Mapping Rule",
			rule_title=f"AMC {cat} {source}",
			source_doctype=source,
			company=COMPANY,
			liquidity_category=cat,
			priority=priority,
			enabled=1,
			filters=filters,
		),
		submit=False,
	)


def f(field, value, child=None, op="="):
	out = {"filter_field": field, "filter_operator": op, "filter_value": value}
	if child:
		out.update(child_table=child, child_match_mode="Any Row")
	return out


def cash_classification_rules():
	"""Every cash flow in the scenario gets one category; internal transfers need none."""
	collections = category("AMC Customer Collections", "Inflow", "Operating")
	refunds = category("AMC Customer Refunds", "Outflow", "Operating")
	suppliers = category("AMC Supplier Payments", "Outflow", "Operating")
	supplier_refunds = category("AMC Supplier Refunds", "Inflow", "Operating")
	capex = category("AMC Machinery Purchases", "Outflow", "Investing")
	operating_costs = category("AMC Operating Costs", "Outflow", "Operating")
	taxes = category("AMC Income Tax", "Outflow", "Operating")
	loan = category("AMC Bank Loan", "Inflow", "Financing")
	interest = category("AMC Interest", "Outflow", "Treasury", section="Financing")
	capital = category("AMC Capital", "Inflow", "Financing")

	rule("Payment Entry", collections, [f("payment_type", "Receive"), f("party_type", "Customer")])
	rule("Payment Entry", refunds, [f("payment_type", "Pay"), f("party_type", "Customer")])
	rule("Payment Entry", suppliers, [f("payment_type", "Pay"), f("party_type", "Supplier")])
	rule(
		"Payment Entry", capex, [f("payment_type", "Pay"), f("party", "AMC Machinery Supplier")], priority=20
	)
	rule("Payment Entry", supplier_refunds, [f("payment_type", "Receive"), f("party_type", "Supplier")])
	for acc in ("Salary", "Office Rent", "Marketing Expenses", "Bank Charges"):
		rule("Journal Entry", operating_costs, [f("account", a(acc), "accounts")])
	rule("Journal Entry", taxes, [f("account", a("Income Tax Expense"), "accounts")])
	rule("Journal Entry", loan, [f("account", a("Bank Loan"), "accounts")])
	rule("Journal Entry", interest, [f("account", a("Interest Expense"), "accounts")])
	rule("Journal Entry", capital, [f("account", a("Capital Stock"), "accounts")])
	rule("Journal Entry", collections, [f("account", a("Debtors"), "accounts")])


# ---------------------------------------------------------------------------------------------
# documents
# ---------------------------------------------------------------------------------------------
def je(date, lines, remark, **kw):
	"""lines: (account, debit, credit, cost_center, extra)"""
	rows = []
	for line in lines:
		account, debit, credit, center, *extra = line
		row = {
			"account": a(account),
			"debit_in_account_currency": debit,
			"credit_in_account_currency": credit,
			"cost_center": cc(center or "Main"),
		}
		if extra:
			row.update(extra[0])
		rows.append(row)
	voucher_type = kw.pop("voucher_type", "Journal Entry")
	if voucher_type == "Bank Entry":
		kw.setdefault("cheque_no", f"AMC-{date}-{len(LOG.get('je', [])) + 1}")
		kw.setdefault("cheque_date", date)
	doc = insert(
		dict(
			doctype="Journal Entry",
			company=COMPANY,
			posting_date=date,
			voucher_type=voucher_type,
			user_remark=remark,
			accounts=rows,
			**kw,
		)
	)
	note("je", (date, remark, doc.name))
	return doc


def sales_invoice(date, customer, items, submit=True, **kw):
	kw.setdefault("currency", CURRENCY)
	kw.setdefault("conversion_rate", 1)
	kw.setdefault("selling_price_list", "AMC Selling" if kw["currency"] == CURRENCY else "AMC Export")
	kw.setdefault("plc_conversion_rate", kw["conversion_rate"])
	doc = frappe.get_doc(
		dict(
			doctype="Sales Invoice",
			company=COMPANY,
			customer=customer,
			posting_date=date,
			set_posting_time=1,
			due_date=date,
			cost_center=cc("Sales Dept"),
			items=items,
			**kw,
		)
	)
	doc.insert()
	if submit:
		doc.submit()
	note("si", (date, customer, doc.name, doc.grand_total))
	return doc


def purchase_invoice(date, supplier, items, **kw):
	doc = insert(
		dict(
			doctype="Purchase Invoice",
			company=COMPANY,
			supplier=supplier,
			posting_date=date,
			set_posting_time=1,
			bill_date=date,
			due_date=date,
			items=items,
			currency=CURRENCY,
			conversion_rate=1,
			buying_price_list="AMC Buying",
			plc_conversion_rate=1,
			**kw,
		)
	)
	note("pi", (date, supplier, doc.name, doc.grand_total))
	return doc


def payment(date, payment_type, party_type, party, amount, bank="Bank EGP", references=None, **kw):
	from erpnext.accounts.party import get_party_account

	party_account = get_party_account(party_type, party, COMPANY)
	doc = frappe.get_doc(
		dict(
			doctype="Payment Entry",
			company=COMPANY,
			posting_date=date,
			payment_type=payment_type,
			party_type=party_type,
			party=party,
			mode_of_payment=kw.pop("mode_of_payment", None),
			paid_from=a(bank) if payment_type == "Pay" else party_account,
			paid_to=a(bank) if payment_type == "Receive" else party_account,
			paid_amount=amount,
			received_amount=amount,
			reference_no=kw.pop("reference_no", f"AMC-{date}"),
			reference_date=date,
			references=references or [],
			**kw,
		)
	)
	for ref in doc.references:
		if (
			not ref.exchange_rate
		):  # the invoice's booking rate, so the realized gain is (receipt rate - invoice rate)
			ref.exchange_rate = (
				frappe.db.get_value(ref.reference_doctype, ref.reference_name, "conversion_rate") or 1
			)
	doc.setup_party_account_field()
	doc.set_missing_values()
	doc.set_exchange_rate()
	for field in ("source_exchange_rate", "target_exchange_rate"):
		if kw.get(field):
			doc.set(field, kw[field])
	doc.paid_amount = amount
	doc.received_amount = kw.get("received_amount", amount)
	doc.set_amounts()
	doc.insert()
	if abs(flt(doc.difference_amount)) > 0.005:
		print(
			"PE difference",
			date,
			payment_type,
			party,
			doc.difference_amount,
			doc.source_exchange_rate,
			doc.target_exchange_rate,
			doc.base_paid_amount,
			doc.base_received_amount,
			[(r.reference_name, r.allocated_amount, r.exchange_rate) for r in doc.references],
		)
	doc.submit()
	note("pe", (date, payment_type, party, doc.name, amount))
	return doc


def fy2024_2025():
	je(
		"2024-07-01",
		[("Bank EGP", 1_000_000, 0, None), ("Capital Stock", 0, 1_000_000, None)],
		"Capital injection",
		voucher_type="Bank Entry",
	)
	si = sales_invoice(
		"2024-08-10",
		"AMC Local Customer",
		[{"item_code": "AMC-SVC", "qty": 1, "rate": 200_000, "income_account": a("Local Sales")}],
	)
	payment(
		"2024-09-01",
		"Receive",
		"Customer",
		"AMC Local Customer",
		200_000,
		references=[
			{"reference_doctype": "Sales Invoice", "reference_name": si.name, "allocated_amount": 200_000}
		],
	)
	je(
		"2024-10-01",
		[("Salary", 50_000, 0, "Admin"), ("Bank EGP", 0, 50_000, None)],
		"Admin salaries",
		voucher_type="Bank Entry",
	)


def close(period_start, period_end, fiscal_year):
	pcv = insert(
		dict(
			doctype="Period Closing Voucher",
			company=COMPANY,
			fiscal_year=fiscal_year,
			transaction_date=period_end,
			period_start_date=period_start,
			period_end_date=period_end,
			closing_account_head=a("Retained Earnings"),
			remarks=f"Closing {period_start} to {period_end}",
		)
	)
	note("pcv", (period_start, period_end, pcv.name))
	return pcv


def fy2025_2026_first_half():
	si = sales_invoice(
		"2025-08-15",
		"AMC Local Customer",
		[{"item_code": "AMC-SVC", "qty": 1, "rate": 300_000, "income_account": a("Local Sales")}],
	)
	payment(
		"2025-09-15",
		"Receive",
		"Customer",
		"AMC Local Customer",
		300_000,
		references=[
			{"reference_doctype": "Sales Invoice", "reference_name": si.name, "allocated_amount": 300_000}
		],
	)
	je(
		"2025-11-01",
		[("Office Rent", 60_000, 0, "Admin"), ("Bank EGP", 0, 60_000, None)],
		"Office rent",
		voucher_type="Bank Entry",
	)


def fy2025_2026_second_half():
	si = sales_invoice(
		"2026-02-01",
		"AMC Local Customer",
		[{"item_code": "AMC-SVC", "qty": 1, "rate": 100_000, "income_account": a("Local Sales")}],
	)
	note("open_receivable", si.name)
	je(
		"2026-03-01",
		[("Salary", 40_000, 0, "Admin"), ("Bank EGP", 0, 40_000, None)],
		"Admin salaries",
		voucher_type="Bank Entry",
	)


def fy2026_2027():
	je(
		"2026-07-02",
		[("Bank EGP", 500_000, 0, None), ("Bank Loan", 0, 500_000, None)],
		"Loan drawdown",
		voucher_type="Bank Entry",
	)

	# machinery: invoice, payment, asset with monthly straight-line depreciation
	mach = purchase_invoice(
		"2026-07-01",
		"AMC Machinery Supplier",
		[{"item_code": "AMC-MACH", "qty": 1, "rate": 120_000, "cost_center": cc("Line A")}],
	)
	payment(
		"2026-07-08",
		"Pay",
		"Supplier",
		"AMC Machinery Supplier",
		120_000,
		references=[
			{
				"reference_doctype": "Purchase Invoice",
				"reference_name": mach.name,
				"allocated_amount": 120_000,
			}
		],
	)
	asset = frappe.get_doc(
		dict(
			doctype="Asset",
			company=COMPANY,
			item_code="AMC-MACH",
			asset_name="AMC Machine 1",
			asset_category="AMC Machinery",
			location=_location(),
			purchase_invoice=mach.name,
			purchase_date="2026-07-01",
			available_for_use_date="2026-07-01",
			gross_purchase_amount=120_000,
			purchase_amount=120_000,
			asset_quantity=1,
			cost_center=cc("Line A"),
			calculate_depreciation=1,
			finance_books=[
				{
					"depreciation_method": "Straight Line",
					"total_number_of_depreciations": 60,
					"frequency_of_depreciation": 1,
					"depreciation_start_date": "2026-07-31",
					"expected_value_after_useful_life": 0,
				}
			],
		)
	)
	asset.insert()
	asset.submit()
	note("asset", asset.name)

	# materials with a supplier advance, then manufacture
	adv = payment("2026-07-03", "Pay", "Supplier", "AMC Material Supplier", 20_000)
	pi = frappe.get_doc(
		dict(
			doctype="Purchase Invoice",
			company=COMPANY,
			supplier="AMC Material Supplier",
			posting_date="2026-07-05",
			currency=CURRENCY,
			conversion_rate=1,
			buying_price_list="AMC Buying",
			plc_conversion_rate=1,
			set_posting_time=1,
			bill_date="2026-07-05",
			due_date="2026-07-05",
			update_stock=1,
			set_warehouse=a("Stores"),
			items=[
				{"item_code": "AMC-RM", "qty": 10_000, "rate": 10, "cost_center": cc("Line A")},
				{"item_code": "AMC-PK", "qty": 5_000, "rate": 2, "cost_center": cc("Packaging")},
			],
			allocate_advances_automatically=1,
		)
	)
	note("supplier_advance", adv.name)
	pi.insert()
	pi.submit()
	note("pi", ("2026-07-05", "AMC Material Supplier", pi.name, pi.grand_total))
	payment(
		"2026-07-20",
		"Pay",
		"Supplier",
		"AMC Material Supplier",
		90_000,
		references=[
			{"reference_doctype": "Purchase Invoice", "reference_name": pi.name, "allocated_amount": 90_000}
		],
	)

	je(
		"2026-07-10",
		[
			("Salary", 30_000, 0, "Line A"),
			("Salary", 10_000, 0, "Packaging"),
			("Salary", 20_000, 0, "Admin"),
			("Salary", 15_000, 0, "Sales Dept"),
			("Bank EGP", 0, 75_000, None),
		],
		"July salaries, one account over four cost centers",
		voucher_type="Bank Entry",
	)

	from erpnext.stock.doctype.stock_entry.stock_entry import StockEntry

	se = frappe.get_doc(
		dict(
			doctype="Stock Entry",
			company=COMPANY,
			stock_entry_type="Manufacture",
			purpose="Manufacture",
			posting_date="2026-07-15",
			posting_time="10:00:00",
			set_posting_time=1,
			from_bom=1,
			bom_no=LOG["bom"][0],
			fg_completed_qty=4_000,
			use_multi_level_bom=0,
			from_warehouse=a("Stores"),
			to_warehouse=a("Finished Goods"),
			additional_costs=[
				{
					"expense_account": a("Expenses Included In Valuation"),
					"description": "Absorbed production overhead",
					"amount": 12_000,
				}
			],
		)
	)
	se.get_items()
	se.insert()
	se.submit()
	note("stock_entry", se.name)

	# local sale with discount, customer advance, return and refund
	cadv = payment("2026-07-25", "Receive", "Customer", "AMC Local Customer", 30_000)
	si = sales_invoice(
		"2026-08-01",
		"AMC Local Customer",
		[
			{
				"item_code": "AMC-FG",
				"qty": 2_000,
				"price_list_rate": 60,
				"discount_percentage": 10,
				"rate": 54,
				"income_account": a("Local Sales"),
				"discount_account": a("Sales Discounts"),
				"warehouse": a("Finished Goods"),
			}
		],
		submit=False,
		update_stock=1,
		allocate_advances_automatically=1,
	)
	note("customer_advance", cadv.name)
	si.submit()
	payment(
		"2026-08-20",
		"Receive",
		"Customer",
		"AMC Local Customer",
		78_000,
		references=[
			{"reference_doctype": "Sales Invoice", "reference_name": si.name, "allocated_amount": 78_000}
		],
	)
	ret = sales_invoice(
		"2026-08-25",
		"AMC Local Customer",
		[
			{
				"item_code": "AMC-FG",
				"qty": -200,
				"price_list_rate": 60,
				"discount_percentage": 10,
				"rate": 54,
				"income_account": a("Local Sales"),
				"discount_account": a("Sales Discounts"),
				"warehouse": a("Finished Goods"),
			}
		],
		submit=False,
		update_stock=1,
		is_return=1,
		return_against=si.name,
	)
	ret.submit()
	payment(
		"2026-09-01",
		"Pay",
		"Customer",
		"AMC Local Customer",
		10_800,
		references=[
			{"reference_doctype": "Sales Invoice", "reference_name": ret.name, "allocated_amount": -10_800}
		],
	)

	# export sale in USD at 48, collected at 50 into the USD bank
	exp = sales_invoice(
		"2026-09-10",
		"AMC Export Customer",
		[
			{
				"item_code": "AMC-FG",
				"qty": 1_000,
				"rate": 2,
				"income_account": a("Export Sales"),
				"warehouse": a("Finished Goods"),
			}
		],
		submit=False,
		update_stock=1,
		currency="USD",
		conversion_rate=48,
		debit_to=a("Debtors USD"),
	)
	exp.submit()
	payment(
		"2026-10-10",
		"Receive",
		"Customer",
		"AMC Export Customer",
		2_000,
		bank="Bank USD",
		source_exchange_rate=50,
		target_exchange_rate=50,
		references=[
			{"reference_doctype": "Sales Invoice", "reference_name": exp.name, "allocated_amount": 2_000}
		],
	)

	# transfers: pure, and one carrying a bank charge
	pe = frappe.get_doc(
		dict(
			doctype="Payment Entry",
			company=COMPANY,
			posting_date="2026-09-15",
			payment_type="Internal Transfer",
			paid_from=a("Bank EGP"),
			paid_to=a("Cash"),
			paid_amount=20_000,
			received_amount=20_000,
			reference_no="AMC-TR-1",
			reference_date="2026-09-15",
		)
	)
	pe.insert()
	pe.submit()
	note("pe", ("2026-09-15", "Internal Transfer", None, pe.name, 20_000))
	je(
		"2026-09-16",
		[("Cash", 10_000, 0, None), ("Bank Charges", 50, 0, "Admin"), ("Bank EGP", 0, 10_050, None)],
		"Transfer to cash with bank charge",
		voucher_type="Bank Entry",
	)

	# purchase return and supplier refund
	dn = purchase_invoice(
		"2026-10-01",
		"AMC Material Supplier",
		[{"item_code": "AMC-PK", "qty": -500, "rate": 2, "cost_center": cc("Packaging")}],
		is_return=1,
		return_against=pi.name,
		update_stock=1,
		set_warehouse=a("Stores"),
	)
	payment(
		"2026-10-05",
		"Receive",
		"Supplier",
		"AMC Material Supplier",
		1_000,
		references=[
			{"reference_doctype": "Purchase Invoice", "reference_name": dn.name, "allocated_amount": -1_000}
		],
	)

	# utility bill settled without cash against the customer (non-cash settlement)
	ub = purchase_invoice(
		"2026-10-15",
		"AMC Utility Supplier",
		[
			{
				"item_code": "AMC-SVC",
				"qty": 1,
				"rate": 15_000,
				"expense_account": a("Utility Expenses"),
				"cost_center": cc("Admin"),
			}
		],
	)
	je(
		"2026-10-20",
		[
			(
				"Creditors",
				15_000,
				0,
				None,
				{
					"party_type": "Supplier",
					"party": "AMC Utility Supplier",
					"reference_type": "Purchase Invoice",
					"reference_name": ub.name,
				},
			),
			(
				"Debtors",
				0,
				15_000,
				None,
				{
					"party_type": "Customer",
					"party": "AMC Local Customer",
					"reference_type": "Sales Invoice",
					"reference_name": LOG["open_receivable"][0],
				},
			),
		],
		"Contra settlement",
		voucher_type="Contra Entry",
	)

	je(
		"2026-10-31",
		[("Interest Expense", 6_000, 0, "Admin"), ("Bank EGP", 0, 6_000, None)],
		"Loan interest",
		voucher_type="Bank Entry",
	)
	je(
		"2026-11-02",
		[("Bank Loan", 50_000, 0, None), ("Bank EGP", 0, 50_000, None)],
		"Loan repayment",
		voucher_type="Bank Entry",
	)
	cheque_from_customer()
	je(
		"2026-11-15",
		[("Income Tax Expense", 8_000, 0, "Admin"), ("Bank EGP", 0, 8_000, None)],
		"Income tax",
		voucher_type="Bank Entry",
	)

	# cancel and amend
	draft = sales_invoice(
		"2026-11-05",
		"AMC Local Customer",
		[{"item_code": "AMC-SVC", "qty": 1, "rate": 5_000, "income_account": a("Local Sales")}],
	)
	draft.cancel()
	amended = frappe.copy_doc(draft)
	amended.amended_from = draft.name
	amended.items[0].rate = 6_000
	amended.insert()
	amended.submit()
	note("amended", (draft.name, amended.name))

	depreciation("2026-11-30")
	revaluation("2026-11-30")

	# back-dated entry into an earlier month of the open year, posted last
	je(
		"2026-08-31",
		[("Marketing Expenses", 3_000, 0, "Sales Dept"), ("Bank EGP", 0, 3_000, None)],
		"Back-dated marketing",
		voucher_type="Bank Entry",
	)


def cheque_from_customer():
	"""Standard ERPNext cheque receipt: Payment Entry by cheque with its number and date, cleared."""
	from erpnext.accounts.party import get_party_account

	if not frappe.db.exists("Mode of Payment", "Cheque"):
		insert(dict(doctype="Mode of Payment", mode_of_payment="Cheque", type="Bank"), submit=False)
	outstanding = frappe.get_all(
		"Sales Invoice",
		filters={
			"company": COMPANY,
			"customer": "AMC Local Customer",
			"docstatus": 1,
			"outstanding_amount": (">", 0),
			"posting_date": "2026-02-01",
		},
		fields=["name", "outstanding_amount"],
	)
	refs = [
		{
			"reference_doctype": "Sales Invoice",
			"reference_name": r.name,
			"allocated_amount": r.outstanding_amount,
		}
		for r in outstanding
	]
	pe = payment(
		"2026-11-10",
		"Receive",
		"Customer",
		"AMC Local Customer",
		85_000,
		mode_of_payment="Cheque",
		reference_no="CHQ-778812",
		references=refs,
	)
	frappe.db.set_value("Payment Entry", pe.name, "clearance_date", "2026-11-25")
	note("cheque", pe.name)


def depreciation(date):
	from erpnext.assets.doctype.asset.depreciation import make_depreciation_entry

	asset = LOG["asset"][0]
	schedule = frappe.get_all(
		"Asset Depreciation Schedule", filters={"asset": asset, "docstatus": 1}, pluck="name"
	)
	for name in schedule:
		rows = frappe.get_all(
			"Depreciation Schedule",
			filters={"parent": name, "schedule_date": ("<=", date), "journal_entry": ("is", "not set")},
			fields=["schedule_date", "depreciation_amount"],
			order_by="schedule_date",
		)
		for r in rows:
			note("depreciation", (str(r.schedule_date), flt(r.depreciation_amount)))
		make_depreciation_entry(name, date)


def revaluation(date):
	"""Standard Exchange Rate Revaluation of the USD bank at 51; its journal is submitted as created."""
	err = frappe.get_doc(
		dict(
			doctype="Exchange Rate Revaluation",
			company=COMPANY,
			posting_date=date,
			rounding_loss_allowance=0.05,
		)
	)
	rows = [r for r in err.get_accounts_data() if r.get("account") == a("Bank USD")]
	for r in rows:
		r["new_exchange_rate"] = 51
		r["new_balance_in_base_currency"] = flt(r["balance_in_account_currency"]) * 51
		r["gain_loss"] = r["new_balance_in_base_currency"] - flt(r["balance_in_base_currency"])
	err.set("accounts", rows)
	err.insert()
	err.submit()
	note("revaluation", err.name)
	for name in (err.make_jv_entries() or {}).values():
		if name:
			jv = frappe.get_doc("Journal Entry", name)
			jv.submit()
			note("revaluation", jv.name)


def december_exceptions():
	"""After 2026-11-30: offsetting receipt and payment in one voucher, and a late opening entry."""
	je(
		"2026-12-05",
		[
			("Bank EGP", 5_000, 0, None),
			("Local Sales", 0, 5_000, "Sales Dept"),
			("Marketing Expenses", 5_000, 0, "Sales Dept"),
			("Bank EGP", 0, 5_000, None),
		],
		"Receipt and payment netting to zero",
		voucher_type="Bank Entry",
	)
	# ERPNext v15 refuses opening entries once a Period Closing Voucher exists: record the refusal
	expect_refusal(
		"late opening entry",
		lambda: je(
			"2026-12-03",
			[("Cash", 700, 0, None), ("Temporary Opening", 0, 700, None)],
			"Opening cash entered late",
			is_opening="Yes",
		),
	)
	# and posting into a closed period
	expect_refusal(
		"posting into the closed half-year",
		lambda: je(
			"2025-10-15",
			[("Marketing Expenses", 1_000, 0, "Sales Dept"), ("Bank EGP", 0, 1_000, None)],
			"Back-dated into closed period",
			voucher_type="Bank Entry",
		),
	)


def expect_refusal(label, action):
	frappe.db.savepoint("amc_refusal")
	try:
		action()
	except frappe.ValidationError as e:
		frappe.db.rollback(save_point="amc_refusal")
		frappe.clear_messages()
		note("refused", (label, frappe.utils.strip_html(str(e))[:200]))
		return
	raise AssertionError(f"ERPNext accepted {label}")


def _location():
	if not frappe.db.exists("Location", "AMC Plant"):
		insert(dict(doctype="Location", location_name="AMC Plant"), submit=False)
	return "AMC Plant"


def build():
	assert frappe.local.site == SITE, "UAT data is built only on the disposable test site"
	if frappe.db.exists("Company", COMPANY):
		frappe.throw(f"{COMPANY} already exists")
	frappe.flags.mute_emails = True
	steps = [
		masters,
		fy2024_2025,
		lambda: close("2024-07-01", "2025-06-30", "AMC 2024-2025"),
		fy2025_2026_first_half,
		lambda: close("2025-07-01", "2025-12-31", "AMC 2025-2026"),
		fy2025_2026_second_half,
		fy2026_2027,
		december_exceptions,
	]
	try:
		for step in steps:
			step()
	except Exception:
		frappe.db.rollback()
		raise
	frappe.db.commit()
	path = frappe.get_site_path("private", "files", "amc_uat_log.json")
	with open(path, "w") as fh:
		json.dump(LOG, fh, indent=1, default=str)
	print("built", COMPANY, "log", path)


def correct_usd_receipt():
	"""The first build left the invoice rate off the USD receipt's reference row (98,000 gain). Cancel it
	(ERPNext cancels its exchange journal)
	and post it again at 50, as an accountant would. Kept as the cancel-and-correct UAT case."""
	assert frappe.local.site == SITE
	wrong = frappe.get_all(
		"Payment Entry Reference",
		filters={
			"parenttype": "Payment Entry",
			"docstatus": 1,
			"exchange_rate": 1,
			"reference_doctype": "Sales Invoice",
			"reference_name": (
				"in",
				frappe.get_all(
					"Sales Invoice", filters={"company": COMPANY, "currency": "USD"}, pluck="name"
				),
			),
		},
		pluck="parent",
	)
	for name in wrong:
		frappe.get_doc("Payment Entry", name).cancel()
	invoice = frappe.get_all(
		"Sales Invoice",
		filters={"company": COMPANY, "customer": "AMC Export Customer", "docstatus": 1},
		pluck="name",
	)[0]
	pe = payment(
		"2026-10-10",
		"Receive",
		"Customer",
		"AMC Export Customer",
		2_000,
		bank="Bank USD",
		source_exchange_rate=50,
		target_exchange_rate=50,
		references=[
			{"reference_doctype": "Sales Invoice", "reference_name": invoice, "allocated_amount": 2_000}
		],
	)
	frappe.db.commit()
	print("cancelled", wrong, "posted", pe.name, pe.base_paid_amount, pe.base_received_amount)


# ---------------------------------------------------------------------------------------------
# plans, mapping and a second company on the Legacy policy
# ---------------------------------------------------------------------------------------------
LEGACY_COMPANY, LEGACY_ABBR = "AFS Legacy Trading", "ALT"


def mapping(company, abbr, rules, sign, overlap, note_text):
	return insert(
		dict(
			doctype="Financial Statement Mapping",
			company=company,
			template="Manufacturing v1",
			sign_policy_mode=sign,
			overlap_policy_mode=overlap,
			policy_review_note=note_text,
			rules=[
				{
					"account": f"{acc} - {abbr}",
					"cost_center": f"{c} - {abbr}" if c else None,
					"report_line": line,
					"sign_policy": s,
				}
				for acc, c, line, s in rules
			],
		),
		submit=False,
	)


AMC_RULES = [
	("Export Sales", None, "REV_EXPORT", None),
	("Local Sales", None, "REV_LOCAL", None),
	("Sales Discounts", None, "REV_DISCOUNT", "Contra"),
	("Cost of Goods Sold", None, "COGS_RAW", None),
	("Expenses Included In Valuation", None, "COGS_MFG", None),
	("Salary", "Production", "COGS_MFG", None),
	("Salary", "Sales Dept", "OPEX_SELL", None),
	("Marketing Expenses", None, "OPEX_SELL", None),
	("Indirect Expenses", None, "OPEX_ADMIN", None),
	("Depreciation", None, "DEP", None),
	("Interest Expense", None, "INT", None),
	("Exchange Gain/Loss", None, "FX", None),
	("Income Tax Expense", None, "TAX", None),
	("Fixed Assets", None, "BS_FIXED", None),
	("Stock Assets", None, "BS_INVENTORY", None),
	("Accounts Receivable", None, "BS_RECEIVABLE", None),
	("Bank Accounts", None, "BS_CASH", None),
	("Cash In Hand", None, "BS_CASH", None),
	("Accounts Payable", None, "BS_PAYABLE", None),
	("Loans (Liabilities)", None, "BS_LOANS", None),
	("Capital Stock", None, "BS_CAPITAL", None),
	("Retained Earnings", None, "BS_RETAINED", None),
]


def plans():
	"""Idempotent: budgets (parent Production and child Line A overlap), an approved cash budget, mappings."""
	assert frappe.local.site == SITE
	fy = "AMC 2026-2027"
	if not frappe.db.exists("Budget", {"company": COMPANY, "docstatus": 1}):
		for center, lines in (
			("Production", [("Salary", 480_000)]),
			("Line A", [("Salary", 360_000)]),
			("Admin", [("Salary", 240_000), ("Utility Expenses", 120_000)]),
			("Sales Dept", [("Local Sales", 1_200_000), ("Marketing Expenses", 60_000), ("Salary", 180_000)]),
		):
			doc = frappe.get_doc(
				dict(
					doctype="Budget",
					company=COMPANY,
					budget_against="Cost Center",
					cost_center=cc(center),
					fiscal_year=fy,
					applicable_on_booking_actual_expenses=0,
					accounts=[{"account": a(x), "budget_amount": amt} for x, amt in lines],
				)
			)
			doc.insert()
			doc.submit()
			note("budget", (center, doc.name))
	if not frappe.db.exists("Cash Budget", {"company": COMPANY, "docstatus": 1}):
		cb = insert(
			dict(
				doctype="Cash Budget",
				company=COMPANY,
				fiscal_year=fy,
				start_date="2026-07-01",
				end_date="2026-11-30",
				period="Monthly",
				budget_type="Full",
				scenario="Base",
				currency=CURRENCY,
				budget_lines=[
					{
						"period_start_date": "2026-07-01",
						"period_end_date": "2026-11-30",
						"liquidity_category": "AMC Customer Collections",
						"direction": "Inflow",
						"planned_amount": 300_000,
					},
					{
						"period_start_date": "2026-07-01",
						"period_end_date": "2026-11-30",
						"liquidity_category": "AMC Machinery Purchases",
						"direction": "Outflow",
						"planned_amount": 100_000,
					},
				],
			)
		)
		note("cash_budget", (cb.name, frappe.db.get_value("Cash Budget", cb.name, "status")))
	if not frappe.db.exists("Financial Statement Mapping", {"company": COMPANY}):
		mapping(
			COMPANY,
			ABBR,
			AMC_RULES,
			"Deterministic",
			"Normalized",
			"UAT: Before/After reviewed in Financial Statement Policy Impact; parent Production budget kept, Line A flagged.",
		)
	legacy_company()
	frappe.db.commit()
	print("plans ready", LOG.get("budget"), LOG.get("cash_budget"))


def legacy_company():
	"""A second company that stays on the Legacy policy, to prove no leakage between companies."""
	if frappe.db.exists("Company", LEGACY_COMPANY):
		return
	insert(
		dict(
			doctype="Company",
			company_name=LEGACY_COMPANY,
			abbr=LEGACY_ABBR,
			default_currency=CURRENCY,
			country="Egypt",
			create_chart_of_accounts_based_on="Standard Template",
			chart_of_accounts="Standard",
		),
		submit=False,
	)
	for name in ("AMC 2025-2026", "AMC 2026-2027"):
		fy = frappe.get_doc("Fiscal Year", name)
		fy.append("companies", {"company": LEGACY_COMPANY})
		fy.save()
	for parent, name in (("Direct Income", "Sales Discounts"), ("Direct Income", "Local Sales")):
		insert(
			dict(
				doctype="Account",
				account_name=name,
				parent_account=f"{parent} - {LEGACY_ABBR}",
				company=LEGACY_COMPANY,
			),
			submit=False,
		)
	main = f"Main - {LEGACY_ABBR}"
	cash = f"Cash - {LEGACY_ABBR}"
	for date, rows in (
		("2026-08-01", [(cash, 50_000, 0), (f"Local Sales - {LEGACY_ABBR}", 0, 50_000)]),
		("2026-08-02", [(f"Sales Discounts - {LEGACY_ABBR}", 5_000, 0), (cash, 0, 5_000)]),
	):
		insert(
			dict(
				doctype="Journal Entry",
				company=LEGACY_COMPANY,
				posting_date=date,
				user_remark="Legacy company UAT",
				accounts=[
					{
						"account": acc,
						"debit_in_account_currency": dr,
						"credit_in_account_currency": cr,
						"cost_center": main if acc.startswith(("Local", "Sales")) else None,
					}
					for acc, dr, cr in rows
				],
			)
		)
	mapping(
		LEGACY_COMPANY,
		LEGACY_ABBR,
		[
			("Local Sales", None, "REV_LOCAL", None),
			("Sales Discounts", None, "REV_DISCOUNT", None),
			("Cash In Hand", None, "BS_CASH", None),
		],
		"Legacy",
		"Legacy",
		None,
	)
