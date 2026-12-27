"""Accounting export: hand closed invoices to the books. Kamra keeps the front
office; your ledger (Tally, Zoho, ERPNext, ...) keeps compliance. The tax
columns are shaped by the property's localization pack, so an India export
carries CGST/SGST and a VAT country carries a single Tax column - the core
never hardcodes it. This is the folio -> GL boundary, made downloadable and
entirely optional (IRN / live e-invoicing stays a per-country pack concern)."""

import frappe

from kamra.authz import require_perm


@frappe.whitelist()
@require_perm("Folio Ledger Entry", "export_books")
def export_invoices(property: str, from_date: str, to_date: str):
	"""Every closed invoice in the window as accounting rows: one voucher per
	invoice, taxable value, tax split (pack-shaped), party and identifiers.
	Visits and memberships paid at the recreation desk have no invoice: each
	is a row of its own under its receipt number, on the day it was paid."""
	from kamra.api import folio_invoice
	from kamra.localization import default_currency, pack_for

	prop = frappe.get_cached_doc("Property", property)
	ctx = pack_for(property).invoice_context(prop)
	components = [c for c, _ in ctx["split"]]  # ['cgst','sgst'] or ['tax']
	ratios = {c: float(r) for c, r in ctx["split"]}

	names = frappe.get_all(
		"Folio",
		filters={"property": property, "status": "Closed",
		         "invoice_number": ["is", "set"],
		         "closed_on": ["between",
		                       [from_date + " 00:00:00", to_date + " 23:59:59"]]},
		pluck="name", order_by="closed_on asc")

	rows = []
	for fn in names:
		inv = folio_invoice(fn)
		f = inv["folio"]
		bt = inv.get("bill_to")
		taxable = round(sum(float(s["taxable"]) for s in inv["gst_summary"]), 2)
		total_tax = round(sum(float(s["total_tax"]) for s in inv["gst_summary"]), 2)
		lines = _lines_by_code(inv, components, ratios)
		codes = [ln["service_code"] for ln in lines if ln["service_code"]]
		gl_codes = list(dict.fromkeys(ln["gl_code"] for ln in lines if ln["gl_code"]))
		row = {
			"invoice_number": f.get("invoice_number"),
			"date": str(f.get("closed_on"))[:10],
			"party": (bt["name"] if bt else f.get("guest_name")) or "Guest",
			"party_tax_id": (bt.get("gstin") if bt else "") or "",
			"place_of_supply": inv["property"].get("place_of_supply") or "",
			# every code the invoice carries (a stay with a dinner and a
			# laundry bag has three); `lines` splits the amounts by code
			"service_code": "; ".join(codes),
			# the GL account each line was posted with (#532); `lines`
			# splits the amounts by it
			"gl_code": "; ".join(gl_codes),
			"taxable": taxable,
			"total_tax": total_tax,
			"grand_total": round(float(f.get("grand_total") or 0), 2),
			"lines": lines,
		}
		for c in components:
			row[c] = round(total_tax * ratios[c], 2)
		rows.append(row)

	invoices = len(rows)
	receipts = _desk_receipts(property, prop, from_date, to_date, components, ratios)
	rows = sorted(rows + receipts, key=lambda r: r["date"])

	totals = {
		"invoices": invoices,
		"receipts": len(receipts),
		"taxable": round(sum(r["taxable"] for r in rows), 2),
		"total_tax": round(sum(r["total_tax"] for r in rows), 2),
		"grand_total": round(sum(r["grand_total"] for r in rows), 2),
	}
	return {
		"rows": rows,
		"components": components,           # tax column keys, in order
		"tax_label": ctx["tax_label"],      # "GST" / "Tax"
		"tax_id_label": ctx["tax_id_label"],  # "GSTIN" / "Tax ID"
		"currency": prop.get("currency") or default_currency(pack_for(property)),
		"totals": totals,
	}


def _desk_receipts(property, prop, from_date, to_date, components, ratios) -> list[dict]:
	from kamra.ledger import code_for_charge_type, gl_code_of
	from kamra.localization import pack_for, service_code_for
	from kamra.recreation import desk_sales
	out = []
	for s in desk_sales(property, from_date, to_date):
		service = service_code_for(pack_for(property), prop, s["charge_type"]) or ""
		gl = gl_code_of(code_for_charge_type(s["charge_type"])) or ""
		tax = {c: round(s["tax"] * ratios[c], 2) for c in components}
		line = {"service_code": service, "gl_code": gl, "rate": s["rate"], "taxable": s["net"],
		        "total_tax": s["tax"], **tax, "total": round(s["net"] + s["tax"], 2),
		        "description": s["item"]}
		out.append({
			"invoice_number": s["ref"], "date": s["date"], "party": s["who"] or "Guest",
			"party_tax_id": "", "place_of_supply": "", "service_code": service, "gl_code": gl,
			"taxable": s["net"], "total_tax": s["tax"],
			"grand_total": round(s["net"] + s["tax"] + s["rounding"], 2), "lines": [line], **tax})
	return out


def _lines_by_code(inv: dict, components: list, ratios: dict) -> list[dict]:
	"""The invoice's charges grouped by the service code (SAC/HSN), GL code
	and tax rate each line carries, as the country pack codes each line
	(localization.service_code_for). A ledger import wants one item line per
	code and rate, not the accommodation code on everything. A line the pack
	leaves uncoded (India: a discount or allowance is not a supply) keeps an
	empty code."""
	groups: dict[tuple, dict] = {}
	for ln in inv.get("lines") or []:
		code = ln.get("service_code") or ""
		gl = ln.get("gl_code") or ""
		rate = float(ln.get("gst_rate") or 0)
		g = groups.setdefault((code, gl, rate), {
			"service_code": code, "gl_code": gl, "rate": rate, "taxable": 0.0,
			"total_tax": 0.0, "heads": []})
		g["taxable"] += float(ln.get("amount") or 0)
		g["total_tax"] += float(ln.get("gst_amount") or 0)
		head = ln.get("charge_type") or "Other"
		if head not in g["heads"]:
			g["heads"].append(head)
	out = []
	for g in groups.values():
		g["taxable"] = round(g["taxable"], 2)
		g["total_tax"] = round(g["total_tax"], 2)
		for c in components:
			g[c] = round(g["total_tax"] * ratios[c], 2)
		g["total"] = round(g["taxable"] + g["total_tax"], 2)
		g["description"] = ", ".join(g.pop("heads"))
		out.append(g)
	return out
