"""Levies by guest age arrive with the Swiss pack. A Swiss property in a town
the pack has a tariff for gets that tariff, unless it already charges a levy,
has bands of its own or has stays sold without one (it can load the tariff in
Settings, Finance). Every other property is left alone; a second run finds
the bands and does nothing."""

import frappe
from frappe.utils import flt, nowdate


def execute():
	for doctype in ("guest_age_category", "guest_levy_night", "property",
	                "stay_occupant", "reservation"):
		frappe.reload_doc("kamra", "doctype", doctype)
	from kamra.guest_levies import city_defaults
	from kamra.localization import switzerland
	for name in frappe.get_all("Property", filters={"country": "Switzerland"}, pluck="name"):
		doc = frappe.get_doc("Property", name)
		if doc.get("guest_age_categories") or flt(doc.room_levy_percent) or flt(doc.room_levy_amount) \
				or frappe.db.exists("Room Type", {"property": name, "room_levy_amount": [">", 0]}):
			continue
		if frappe.db.exists("Reservation", {
				"property": name, "check_out_date": [">=", nowdate()],
				"status": ["not in", ("Cancelled", "No Show", "Checked Out")]}):
			continue  # stays sold without the levy: the hotel decides when it starts
		values = {"city": doc.city}
		city_defaults(switzerland, values)
		if "guest_age_categories" not in values:
			continue
		for row in values.pop("guest_age_categories"):
			doc.append("guest_age_categories", row)
		doc.update(values)
		doc.flags.ignore_validate = True  # an old field elsewhere must not stop an upgrade
		doc.save(ignore_permissions=True)
