"""Fixed v1 statement templates (manufacturing). Codes are stable; labels are display only.

A mapping rule may only target a "line" row. Totals and formulas are computed here, never mapped.

P&L amounts are carried as profit contribution (credit - debit for actual, signed plan for budget).
A line shown as a deduction/cost (display = -1) is displayed positive when it reduces profit and is
subtracted exactly once in the formulas below.
"""

from frappe import _

# (code, label, kind, display, allowed root types)
#   kind: line | total | unclassified
#   display: +1 shown as profit contribution, -1 shown as a deduction/cost
PL_ROWS = (
	("REV_EXPORT", "Export Sales", "line", 1, ("Income",)),
	("REV_LOCAL", "Local Sales", "line", 1, ("Income",)),
	("REV_TOTAL", "Total Revenue", "total", 1, ()),
	("REV_DISCOUNT", "Discounts", "line", -1, ("Income", "Expense")),
	("REV_NET", "Net Revenue", "total", 1, ()),
	("COGS_RAW", "Raw & Packing Material Cost", "line", -1, ("Expense",)),
	("COGS_MFG", "Manufacturing Overheads", "line", -1, ("Expense",)),
	("GP", "Gross Profit", "total", 1, ()),
	("OI", "Operating Other Income", "line", 1, ("Income",)),
	("OPEX_SELL", "Selling & Marketing", "line", -1, ("Expense",)),
	("OPEX_ADMIN", "General & Administration", "line", -1, ("Expense",)),
	("EBITDA", "EBITDA", "total", 1, ()),
	("DEP", "Depreciation", "line", -1, ("Expense",)),
	("INT", "Interest", "line", -1, ("Income", "Expense")),
	("FX", "Currency Difference", "line", -1, ("Income", "Expense")),
	("UNCL_INCOME", "Unclassified Income", "unclassified", 1, ("Income",)),
	("UNCL_EXPENSE", "Unclassified Expense", "unclassified", -1, ("Expense",)),
	("PBT", "Profit Before Tax", "total", 1, ()),
	("TAX", "Income Tax", "line", -1, ("Expense",)),
	("NET_PROFIT", "Net Profit", "total", 1, ()),
)

# total = sum of the profit contribution of these codes (contributions already carry their sign)
PL_TOTALS = {
	"REV_TOTAL": ("REV_EXPORT", "REV_LOCAL"),
	"REV_NET": ("REV_TOTAL", "REV_DISCOUNT"),
	"GP": ("REV_NET", "COGS_RAW", "COGS_MFG"),
	"EBITDA": ("GP", "OI", "OPEX_SELL", "OPEX_ADMIN"),
	"PBT": ("EBITDA", "DEP", "INT", "FX", "UNCL_INCOME", "UNCL_EXPENSE"),
	"NET_PROFIT": ("PBT", "TAX"),
}
# subtotals that an unclassified amount could change: they are not verified while one exists
PL_MARGINS = ("REV_TOTAL", "REV_NET", "GP", "EBITDA")

# (label, numerator, denominator): computed from period totals, never summed over months
PL_RATIOS = (
	("% of Total Revenue", "REV_EXPORT", "REV_TOTAL"),
	("% of Total Revenue", "REV_LOCAL", "REV_TOTAL"),
	("% of Total Revenue", "REV_DISCOUNT", "REV_TOTAL"),
	("% of Net Revenue", "COGS_RAW", "REV_NET"),
	("% of Net Revenue", "COGS_MFG", "REV_NET"),
	("Gross Margin %", "GP", "REV_NET"),
	("% of Net Revenue", "OPEX_SELL", "REV_NET"),
	("EBITDA Margin %", "EBITDA", "REV_NET"),
	("Net Margin %", "NET_PROFIT", "REV_NET"),
)

# Balance sheet: amounts in natural sign of their root (assets debit, liabilities/equity credit).
BS_ROWS = (
	("BS_FIXED", "Fixed Assets (Net)", "line", 1, ("Asset",)),
	("BS_NONCURRENT_OTHER", "Other Non-current Assets", "line", 1, ("Asset",)),
	("BS_TOTAL_NONCURRENT", "Total Long-term Assets", "total", 1, ()),
	("BS_INVENTORY", "Inventory", "line", 1, ("Asset",)),
	("BS_RECEIVABLE", "Accounts and Notes Receivable (Net)", "line", 1, ("Asset",)),
	("BS_DEBTORS", "Debtors and Other Debit Balances", "line", 1, ("Asset",)),
	("BS_CASH", "Cash on Hand and at Banks", "line", 1, ("Asset",)),
	("BS_UNCL_ASSET", "Unclassified Assets", "unclassified", 1, ("Asset",)),
	("BS_TOTAL_CURRENT", "Total Current Assets", "total", 1, ()),
	("BS_TOTAL_ASSETS", "Total Assets", "total", 1, ()),
	("BS_PROVISIONS", "Provisions", "line", 1, ("Liability",)),
	("BS_PAYABLE", "Accounts and Notes Payable", "line", 1, ("Liability",)),
	("BS_CREDITORS", "Creditors and Other Credit Balances", "line", 1, ("Liability",)),
	("BS_RELATED", "Related Parties / Current Accounts", "line", 1, ("Asset", "Liability")),
	("BS_OVERDRAFT", "Bank Overdraft", "line", 1, ("Liability",)),
	("BS_UNCL_LIABILITY", "Unclassified Liabilities", "unclassified", 1, ("Liability",)),
	("BS_TOTAL_CURRENT_LIAB", "Total Current Liabilities", "total", 1, ()),
	("BS_CAPITAL", "Paid-in Capital", "line", 1, ("Equity",)),
	("BS_RETAINED", "Retained Earnings", "line", 1, ("Equity",)),
	("BS_UNCLOSED_PROFIT", "Unclosed Prior Years Profit / Loss", "system", 1, ()),
	("BS_YEAR_PROFIT", "Net Profit / Loss for the Year", "system", 1, ()),
	("BS_UNCL_EQUITY", "Unclassified Equity", "unclassified", 1, ("Equity",)),
	("BS_TOTAL_EQUITY", "Total Shareholders' Equity", "total", 1, ()),
	("BS_LOANS", "Long-term Loans", "line", 1, ("Liability",)),
	("BS_LEASING", "Leasing / Tamweel", "line", 1, ("Liability",)),
	("BS_DEFERRED_TAX", "Deferred Tax", "line", 1, ("Liability", "Asset")),
	("BS_TOTAL_LONGTERM_LIAB", "Total Long-term Liabilities", "total", 1, ()),
	("BS_TOTAL_FINANCE", "Total Equity and Liabilities", "total", 1, ()),
	("BS_DIFFERENCE", "Difference (Assets - Equity and Liabilities)", "total", 1, ()),
)

# Balance sheet totals: (code, +1/-1) pairs. An asset-side line mapped from a Liability root (or the
# reverse) keeps its natural sign inside its own root and is moved with the sign below.
BS_TOTALS = {
	"BS_TOTAL_NONCURRENT": (("BS_FIXED", 1), ("BS_NONCURRENT_OTHER", 1)),
	"BS_TOTAL_CURRENT": (
		("BS_INVENTORY", 1),
		("BS_RECEIVABLE", 1),
		("BS_DEBTORS", 1),
		("BS_CASH", 1),
		("BS_UNCL_ASSET", 1),
	),
	"BS_TOTAL_ASSETS": (("BS_TOTAL_NONCURRENT", 1), ("BS_TOTAL_CURRENT", 1)),
	"BS_TOTAL_CURRENT_LIAB": (
		("BS_PROVISIONS", 1),
		("BS_PAYABLE", 1),
		("BS_CREDITORS", 1),
		("BS_RELATED", 1),
		("BS_OVERDRAFT", 1),
		("BS_UNCL_LIABILITY", 1),
	),
	"BS_TOTAL_EQUITY": (
		("BS_CAPITAL", 1),
		("BS_RETAINED", 1),
		("BS_UNCLOSED_PROFIT", 1),
		("BS_YEAR_PROFIT", 1),
		("BS_UNCL_EQUITY", 1),
	),
	"BS_TOTAL_LONGTERM_LIAB": (("BS_LOANS", 1), ("BS_LEASING", 1), ("BS_DEFERRED_TAX", 1)),
	"BS_TOTAL_FINANCE": (("BS_TOTAL_CURRENT_LIAB", 1), ("BS_TOTAL_EQUITY", 1), ("BS_TOTAL_LONGTERM_LIAB", 1)),
	"BS_DIFFERENCE": (("BS_TOTAL_ASSETS", 1), ("BS_TOTAL_FINANCE", -1)),
}
# Liability/Equity side lines: a mapped Asset-root account is a credit-side reduction (and vice versa).
BS_CREDIT_SIDE = {
	code
	for code in (
		"BS_PROVISIONS",
		"BS_PAYABLE",
		"BS_CREDITORS",
		"BS_RELATED",
		"BS_OVERDRAFT",
		"BS_UNCL_LIABILITY",
		"BS_CAPITAL",
		"BS_RETAINED",
		"BS_UNCL_EQUITY",
		"BS_LOANS",
		"BS_LEASING",
		"BS_DEFERRED_TAX",
	)
}

UNCLASSIFIED = {
	"Income": "UNCL_INCOME",
	"Expense": "UNCL_EXPENSE",
	"Asset": "BS_UNCL_ASSET",
	"Liability": "BS_UNCL_LIABILITY",
	"Equity": "BS_UNCL_EQUITY",
}

TEMPLATES = {"Manufacturing v1": {"pl": PL_ROWS, "bs": BS_ROWS}}


def rows(statement):
	return PL_ROWS if statement == "pl" else BS_ROWS


def line_codes():
	"""Codes a mapping rule may target, with their allowed root types."""
	return {code: roots for code, _l, kind, _d, roots in (*PL_ROWS, *BS_ROWS) if kind == "line"}


def label(code):
	for c, text, *_rest in (*PL_ROWS, *BS_ROWS):
		if c == code:
			return _(text)
	return code


def statement_of(code):
	return "pl" if any(c == code for c, *_r in PL_ROWS) else "bs"
