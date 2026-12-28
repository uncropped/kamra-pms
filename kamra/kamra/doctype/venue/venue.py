# Copyright (c) 2026, HeyKoala and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class Venue(Document):
	def validate(self):
		if self.property:
			from kamra.localization import catalogue_tax_rate
			self.gst_rate = catalogue_tax_rate(self.property, "Conference room", self.gst_rate)
