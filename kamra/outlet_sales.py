# Copyright (c) 2026, HeyKoala and contributors
# For license information, please see license.txt
"""Restaurant bills paid at the till, for the books.

A bill charged to a room or to a company is on a folio, whose invoice and tax
the books read already. A bill paid at the outlet is on none: this lists those,
and what the till gave back on them, with the tax kept on the bill when it was
paid. Both count on the day the P&L counts them (kamra.books): a bill on the
day it was opened, a refund on the day it was made."""

from __future__ import annotations

import frappe
from frappe.utils import flt, getdate


def paid_bills(property: str, start, end) -> list[dict]:
	"""One row per paid bill and per refund (negative) from `start` to `end`.
	`net` is before tax, a service charge included; `untaxed` is the part of it
	that carries no tax (a service charge the outlet does not tax)."""
	from kamra.ledger import calc_digits
	digits = calc_digits(property)
	outlets = {o.name: o for o in frappe.get_all(
		"POS Outlet", filters={"property": property}, fields=["name", "outlet_name", "gst_rate"])}
	out = []

	def add(ref, at, bill, amount, tax, levy, sign=1):
		outlet = outlets.get(bill.outlet) or frappe._dict()
		net = flt(amount) - flt(tax)
		untaxed = flt(levy) if not bill.levy_taxable else 0.0
		out.append({
			"ref": ref, "date": str(at)[:10], "who": bill.customer_name or "",
			"item": outlet.outlet_name or bill.outlet, "charge_type": "Food & Beverage",
			"net": round(sign * net, digits), "tax": round(sign * flt(tax), digits),
			"untaxed": round(sign * untaxed, digits), "rounding": 0.0,
			"rate": _rate(bill, outlet, net - untaxed, flt(tax))})

	fields = ["name", "creation", "outlet", "customer_name", "levy_taxable", "levy_amount",
	          "menu_tax_percent", "prices_include_tax", "paid_amount", "paid_tax"]
	day = ["between", [f"{getdate(start)} 00:00:00", f"{getdate(end)} 23:59:59.999999"]]
	for b in frappe.get_all("POS Order", fields=fields, limit_page_length=0, filters={
			"property": property, "status": "Delivered", "paid": 1, "nc": 0,
			"posted_to_folio": 0, "paid_amount": [">", 0], "creation": day}):
		add(b.name, b.creation, b, b.paid_amount, b.paid_tax, b.levy_amount)

	from kamra.pos_refunds import refunds_between
	refunds = refunds_between(start, end, property=property)
	bills = {b.name: b for b in frappe.get_all(
		"POS Order", filters={"name": ["in", [r.pos_order for r in refunds] or [""]]},
		fields=fields, limit_page_length=0)}
	for r in refunds:
		bill = bills.get(r.pos_order) or frappe._dict(outlet=r.outlet, levy_taxable=1)
		add(r.name, r.creation, bill, r.amount, r.tax_amount, r.levy_amount, sign=-1)
	return sorted(out, key=lambda r: (r["date"], r["ref"]))


def tax(property: str, start, end) -> float:
	"""Tax on the bills paid at the till, less the tax given back."""
	return sum(r["tax"] for r in paid_bills(property, start, end))


def _rate(bill, outlet, base: float, tax: float) -> float:
	"""The rate a bill was sold at. A bill whose menu prices include the tax
	keeps it; another is read from its own figures, as the outlet's rate may have
	changed since: today's where it gives this tax to within the rounding."""
	if not tax or base <= 0:
		return 0.0
	if bill.prices_include_tax and flt(bill.menu_tax_percent):
		return flt(bill.menu_tax_percent)
	today = 5.0 if outlet.gst_rate is None else flt(outlet.gst_rate)
	return today if abs(base * today / 100 - tax) <= max(0.02, base * 0.0005) \
		else round(tax / base * 100, 1)
