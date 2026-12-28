"""Operator allotments: rooms kept for a tour operator every night and given
back by themselves on the agreed day. All names and prices invented."""

from unittest.mock import patch

import frappe
from frappe.utils import add_days, getdate, nowdate

from kamra import allotments
from kamra import group_contracts as gc
from kamra.api import (
	available_rooms,
	create_booking,
	group_amend_dates,
	group_detail,
	pickup_group_room,
	rooms_to_sell,
)
from kamra.channel_manager import ari_snapshot
from kamra.group_blocks import block_hold, block_hold_by_night
from kamra.tests.test_group_contracts import GroupContractFixture


class AllotmentsTestCase(GroupContractFixture):
	"""30 standard rooms and 3 suites; 28 rooms a night kept for the company,
	released 20 days before, groups of 5 rooms or more."""

	def setUp(self):
		super().setUp()
		self.suite = frappe.get_doc({"doctype": "Room Type", "property": self.property,
			"room_type_code": "SUI", "room_type_name": "Suite", "base_price": 3000,
			"adults_capacity": 2}).insert(ignore_permissions=True).name
		for n in range(201, 204):
			frappe.get_doc({"doctype": "Room", "property": self.property,
				"room_type": self.suite, "room_number": str(n)}).insert(ignore_permissions=True)
		self.allot(rooms=28)

	def allot(self, **kw):
		doc = frappe.get_doc("Group Contract", self.table)
		doc.set("allotments", [{"start_date": self.wed, "end_date": add_days(self.wed, 15),
			"release_days": 20, "min_rooms": 5, **kw}])
		doc.save()

	def left(self, night=None, contract=None):
		night = night or self.wed
		out = rooms_to_sell(self.property, night, str(add_days(night, 1)), contract=contract)
		return out[self.room_type]["free"], out[self.suite]["free"]

	def on(self, day):
		return patch("kamra.allotments.nowdate", return_value=str(day))

	def test_rooms_are_kept_from_sale_the_best_ones_last(self):
		self.assertEqual(self.left(), (2, 3))
		self.assertEqual(self.left(str(add_days(self.wed, -1))), (30, 3))  # before the period
		self.allot(rooms=31)
		self.assertEqual(self.left(), (0, 2))
		with self.assertRaises(frappe.ValidationError):
			create_booking(self.property, self.room_type, self.wed, self.thu, "Private")
		create_booking(self.property, self.suite, self.wed, self.thu, "Private")
		self.assertEqual(self.left(), (0, 1))  # still 31 kept

	def test_every_way_to_sell_sees_the_same(self):
		self.assertEqual(len(available_rooms(self.property, self.room_type, self.wed, self.thu)), 2)
		self.assertEqual(block_hold(self.property, self.room_type, self.wed, self.thu), 28)
		row, = ari_snapshot(self.property, None, 2, start=str(add_days(self.wed, -1)), with_rates=False,
			mappings=[frappe._dict(room_type=self.room_type, external_room_id="x", external_rate_id="y")])
		self.assertEqual([d["available"] for d in row["days"]], [30, 2])

	def test_released_on_the_day_without_anyone_doing_anything(self):
		with self.on(add_days(self.wed, -20)):
			self.assertEqual(self.left(), (2, 3))
		with self.on(add_days(self.wed, -19)):
			self.assertEqual(self.left(), (30, 3))
			self.assertEqual(self.left(self.thu), (2, 3))  # night by night

	def test_the_operators_group_takes_its_rooms(self):
		self.assertEqual(self.left(contract=self.table), (30, 3))
		out = self.group([{"adults": 2}] * 3, blocked=20)
		# 20 of 28 taken (3 named, 17 blocked): 8 more kept, 10 free
		self.assertEqual(self.left(), (2, 3))
		pickup_group_room(out["group_booking"], self.room_type, "Late")
		self.assertEqual(self.left(), (2, 3))

	def test_too_few_rooms_left_for_another_group_are_sold(self):
		self.group([{"adults": 2}], blocked=24)
		self.assertEqual(self.left(), (6, 3))  # 4 left of 28, under 5
		self.assertEqual(self.left(self.thu), (2, 3))

	def test_a_firm_group_is_not_released_with_the_allotment(self):
		out = self.group([], blocked=20)
		d = group_detail(out["group_booking"])["group"]
		self.assertEqual(d["cutoff_date"], self.wed)
		with self.on(add_days(self.wed, -10)):
			self.assertEqual(self.left()[0], 10)
		group_amend_dates(out["group_booking"], self.thu, self.fri)
		self.assertEqual(group_detail(out["group_booking"])["group"]["cutoff_date"], self.thu)

	def test_weekdays_and_a_disabled_table(self):
		self.allot(rooms=28, days_of_week="fri,sat")
		self.assertEqual([self.left(n)[0] for n in (self.wed, self.thu, self.fri)], [30, 30, 2])
		frappe.get_doc("Group Contract", self.table).db_set("disabled", 1)
		self.assertEqual(self.left(self.fri)[0], 30)

	def test_a_booked_stay_can_still_change(self):
		out = create_booking(self.property, self.room_type, self.wed, self.thu, "Private")
		create_booking(self.property, self.room_type, self.wed, self.thu, "Private 2")
		self.assertEqual(self.left()[0], 0)
		res = frappe.get_doc("Reservation", out["reservation"])
		res.special_requests = "Quiet"
		res.save()
		res.check_out_date = self.fri
		res.save()
		self.assertEqual(self.left(self.thu)[0], 1)

	def test_a_long_range_equals_night_by_night(self):
		self.group([{"adults": 2}], blocked=24, nights=2)
		nights = [str(add_days(self.wed, i)) for i in range(-2, 18)]
		whole = block_hold_by_night(self.property, self.room_type, nights)
		self.assertEqual(whole, {n: block_hold(self.property, self.room_type, n, add_days(n, 1))
		                         for n in nights})

	def test_the_channels_are_told_once_a_day(self):
		frappe.db.set_value("Group Contract", self.table, "allotment_checked_on", None)
		start = getdate(add_days(self.wed, -20))
		with patch("kamra.channel_manager.enqueue_property_push") as push:
			def mine():
				return [r["nights"] for r in allotments.release_due() if r["contract"] == self.table]
			with self.on(start):
				self.assertEqual(mine(), [])
			with self.on(add_days(start, 1)):
				self.assertEqual(mine(), [[self.wed]])
				self.assertEqual(mine(), [])
			with self.on(add_days(start, 4)):  # after days switched off
				self.assertEqual(mine(), [[str(add_days(self.wed, i)) for i in (1, 2, 3)]])
			self.assertTrue(push.called)
		self.assertTrue(frappe.db.exists("Agent Action Log", {
			"action_type": "allotment_release", "reference_name": self.table}))

	def test_bad_rows_are_refused_and_good_ones_read_back(self):
		for bad in ({"rooms": 0}, {"rooms": 3, "end_date": add_days(self.wed, -3)}):
			self.assertRaises(frappe.ValidationError, self.allot, **bad)
		doc = frappe.get_doc("Group Contract", self.table)
		doc.append("allotments", {"start_date": self.fri, "end_date": self.fri, "rooms": 1})
		self.assertRaises(frappe.ValidationError, doc.save)
		data = next(c for c in gc.group_contracts(self.property)["contracts"] if c["name"] == self.table)
		saved = gc.save_group_contract(self.property, frappe.as_json(data), self.table)
		self.assertEqual(saved["allotments"], data["allotments"])
		self.assertEqual(saved["allotments"][0]["held_from"], self.wed)

