# Copyright (c) 2026, HeyKoala and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class GroupBooking(Document):
	def before_insert(self):
		# the company's agreed prices, unless the group has rates of its own
		if not self.get("contract") and not self.flags.no_contract \
				and not any(float(b.block_rate or 0) > 0 for b in self.blocks):
			from kamra.group_contracts import contract_for
			self.contract = contract_for(
				self.property, self.company, self.check_in_date, self.check_out_date)
		# a block always has a release date: unpicked rooms go back on sale
		# at the cutoff (kamra.group_blocks), 7 days before arrival unless
		# the group negotiated otherwise; at arrival on a rate table
		if not self.cutoff_date and self.check_in_date:
			from kamra.group_blocks import default_cutoff
			self.cutoff_date = default_cutoff(self.check_in_date, self.get("contract"))

	def validate(self):
		from kamra.group_contracts import check_group
		check_group(self)
		# the block rate is billed (Reservation.agreed_rate), so setting or
		# changing it is a rate decision on every write path, REST included
		before = self.get_doc_before_save()
		old = {b.room_type: float(b.block_rate or 0) for b in (before.blocks if before else [])}
		if any(float(b.block_rate or 0) != old.get(b.room_type, 0) for b in self.blocks):
			from kamra.api import _can_set_rate
			if not _can_set_rate():
				import frappe
				frappe.throw(frappe._("Only a Revenue Manager or Hotel Admin can change a group rate."),
				             frappe.PermissionError)
