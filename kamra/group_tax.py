# Copyright (c) 2026, HeyKoala and contributors
# For license information, please see license.txt

"""City tax a tour pays at the hotel.

Tour operators' contracts leave the city tax out of their invoice: the guests
owe it on the spot, and the tour guide pays it for everyone, usually in cash.
A company with `city_tax_on_site` never gets the room levy on its bill. For a
group the levy of every room goes on one bill of its own, a second Group folio
marked `city_tax_bill` and made out to the group; for a single stay it stays on
the guest's bill.
"""

import frappe
from frappe import _
from frappe.utils import flt

from kamra.authz import require_perm

LIVE = ("Confirmed", "Checked In", "Checked Out")


def on_site(company: str | None) -> bool:
	return bool(company and frappe.db.get_value("Corporate Account", company, "city_tax_on_site"))


def is_tax_bill(folio) -> bool:
	flag = folio.get("city_tax_bill")
	if flag is None and folio.get("name"):
		flag = frappe.db.get_value("Folio", folio.get("name"), "city_tax_bill")
	return bool(flag)


def open_bill(group_booking: str) -> str:
	"""Open (or return) the group's city tax bill."""
	from kamra.folio import open_group_folio
	return open_group_folio(group_booking, city_tax=True)


def _booked_levy(res) -> float:
	"""The room levy of the whole stay, as it was quoted."""
	snap = frappe.parse_json(res.quote_snapshot or "{}") or {}
	return sum(flt(x.get("amount")) + flt(x.get("tax_amount"))
	           for x in snap.get("line_items") or [] if x.get("component") == "room_levy")


def state(group_booking: str, company: str | None) -> dict | None:
	"""What the tour pays in city tax: {folio, status, expected, paid, due,
	guests, rooms}. None when its company pays it with the rooms and no bill
	was ever opened. `expected` counts the nights still to come of the rooms
	with a guest; `due` is what the guide still has to pay for all of it."""
	bills = frappe.get_all(
		"Folio", filters={"group_booking": group_booking, "folio_type": "Group", "city_tax_bill": 1},
		fields=["name", "status", "balance", "payments_total", "property"], order_by="creation asc")
	if not bills and not on_site(company):
		return None
	rooms = frappe.get_all(
		"Reservation", filters={"group_booking": group_booking, "status": ("in", LIVE)},
		fields=["name", "status", "adults", "property", "quote_snapshot"])
	names = [b.name for b in bills] or [""]
	posted: dict = {}
	for r in frappe.db.sql(
			"""SELECT reservation, SUM(total) AS total FROM `tabFolio Charge`
			   WHERE parent IN %s GROUP BY reservation""", (names,), as_dict=True):
		posted[r.reservation] = flt(r.total)
	expected = sum(posted.values())
	for r in rooms:
		if r.status != "Checked Out":  # its nights are not all on the bill yet
			expected += max(0.0, _booked_levy(r) - posted.get(r.name, 0.0))
	from kamra.ledger import calc_digits
	digits = calc_digits(rooms[0].property if rooms else bills[0].property) if rooms or bills else 2
	paid = sum(flt(b.payments_total) for b in bills)
	last = bills[-1] if bills else None
	return {"folio": last and last.name, "status": last and last.status,
	        "expected": round(expected, digits), "paid": round(paid, digits),
	        "due": round(expected - paid, digits),
	        "guests": sum(int(r.adults or 0) for r in rooms), "rooms": len(rooms)}


def close_if_settled(group_booking: str) -> str | None:
	"""Close and number the bill once it is paid and nobody of the group is
	still to stay. Returns the invoice number."""
	bill = frappe.db.get_value(
		"Folio", {"group_booking": group_booking, "folio_type": "Group", "city_tax_bill": 1,
		          "status": "Open"}, ["name", "balance", "property", "charges_total"], as_dict=True)
	if not bill or not flt(bill.charges_total) or frappe.db.exists("Reservation", {
			"group_booking": group_booking, "status": ("in", ("Confirmed", "Checked In"))}):
		return None
	from kamra.ledger import payable_balance, settle_tolerance
	if abs(payable_balance(bill.property, bill.balance)) > settle_tolerance(bill.property):
		return None
	from kamra.folio import close_folio
	return close_folio(bill.name)


@frappe.whitelist(methods=["POST"])
@require_perm("Group Booking", "bill_group", scope={"group_booking": "Group Booking"})
def collect_city_tax(group_booking: str, mode: str, amount: float | None = None,
                     reference: str | None = None, pin: str | None = None,
                     card_network: str | None = None, card_last4: str | None = None,
                     idempotency_key: str | None = None):
	"""Take the tour's city tax on its own bill, at arrival or later. `amount`
	defaults to all that is still to pay, nights to come included."""
	from kamra.api import add_folio_payment
	now = state(group_booking, frappe.db.get_value("Group Booking", group_booking, "company"))
	if not now:
		frappe.throw(_("This group's city tax is on the group bill."))
	pay = flt(amount) or now["due"]
	if pay <= 0:
		frappe.throw(_("There is no city tax left to pay."))
	folio = open_bill(group_booking)
	owed = flt(frappe.db.get_value("Folio", folio, "balance"))
	add_folio_payment(folio, mode, pay, kind="Payment" if owed >= pay else "Advance",
	                  reference=reference, pin=pin, card_network=card_network,
	                  card_last4=card_last4, idempotency_key=idempotency_key)
	return {"folio": folio, "paid": pay, "invoice_number": close_if_settled(group_booking)}
