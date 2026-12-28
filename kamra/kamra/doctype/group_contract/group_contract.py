# Copyright (c) 2026, HeyKoala and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate

from kamra.group_contracts import DAYS, PRICES, row_days


class GroupContract(Document):
	def validate(self):
		if cint(self.free_place_every) < 0:
			frappe.throw(_("Free places cannot be negative."))
		self.check_rates()
		self.check_meals()

	def check_rates(self):
		for r in self.rates:
			if getdate(r.end_date) < getdate(r.start_date):
				frappe.throw(_("Row {0}: the last night is before the first night.").format(r.idx))
			days = row_days(r.days_of_week)
			if (r.days_of_week or "").strip() and not days:
				frappe.throw(_("Row {0}: the days must be from {1}.").format(r.idx, ", ".join(DAYS)))
			r.days_of_week = ",".join(d for d in DAYS if d in days) if days and len(days) < 7 else ""
			if any(flt(r.get(f)) < 0 for f in PRICES):
				frappe.throw(_("Row {0}: a price cannot be negative.").format(r.idx))
			if not any(flt(r.get(f)) for f in PRICES):
				frappe.throw(_("Row {0}: enter at least one price.").format(r.idx))
		# one night, one price: two rows for the same night would leave the
		# price to the order of the rows
		for i, a in enumerate(self.rates):
			for b in self.rates[i + 1:]:
				if getdate(a.start_date) <= getdate(b.end_date) \
						and getdate(b.start_date) <= getdate(a.end_date) \
						and self._share_a_night(a, b):
					frappe.throw(_("Rows {0} and {1} both price the same nights.").format(a.idx, b.idx))

	@staticmethod
	def _share_a_night(a, b) -> bool:
		from frappe.utils import add_days
		both = (row_days(a.days_of_week) or set(DAYS)) & (row_days(b.days_of_week) or set(DAYS))
		first = max(getdate(a.start_date), getdate(b.start_date))
		last = min(getdate(a.end_date), getdate(b.end_date))
		return any(DAYS[getdate(add_days(first, i)).weekday()] in both
		           for i in range(min((last - first).days + 1, 7)))

	def check_meals(self):
		seen = set()
		for m in self.meals:
			m.label = (m.label or "").strip()
			if m.label.lower() in seen:
				frappe.throw(_("The meal {0} is listed twice.").format(m.label))
			seen.add(m.label.lower())
			if flt(m.price_per_adult) < 0 or flt(m.price_per_child) < 0:
				frappe.throw(_("{0}: a price cannot be negative.").format(m.label))
		for plan in {m.meal_plan for m in self.meals} | {self.included_meal_plan}:
			if plan and frappe.db.get_value("Meal Plan", plan, "property") != self.property:
				frappe.throw(_("{0} is not a meal plan of this property.").format(plan))

	def on_trash(self):
		used = frappe.db.count("Group Booking", {"contract": self.name}) \
			or frappe.db.count("Reservation", {"group_contract": self.name})
		if used:
			frappe.throw(_("Groups are booked on this rate table. Disable it instead."))
