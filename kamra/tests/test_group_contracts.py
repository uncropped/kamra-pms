"""Group rate tables: a tour operator's fixed prices per period, weekday and
room use, with free places and agreed meals. All names and prices invented."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from kamra import group_contracts as gc
from kamra.api import (
	amend_stay,
	create_booking,
	create_group_with_rooming_list,
	group_detail,
	group_price_preview,
	group_quotation,
	pickup_group_room,
	save_group_blocks,
)

WEEK = "sun,mon,tue,wed,thu"


class GroupContractsTestCase(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")  # nosemgrep: frappe-setuser -- test fixture
		frappe.local.lang = "en"
		self.property = frappe.get_doc({"doctype": "Property",
			"property_name": "TEST TABLE " + frappe.generate_hash(length=8),
			"country": "Switzerland", "currency": "CHF",
			"rates_include_tax": 1}).insert(ignore_permissions=True).name
		self.room_type = frappe.get_doc({"doctype": "Room Type", "property": self.property,
			"room_type_code": "STD", "room_type_name": "Standard", "base_price": 1000,
			"adults_capacity": 4}).insert(ignore_permissions=True).name
		for n in range(101, 131):
			frappe.get_doc({"doctype": "Room", "property": self.property,
				"room_type": self.room_type, "room_number": str(n)}).insert(ignore_permissions=True)
		self.bb, self.hb = (self.plan(*p) for p in (("CP", 18), ("MAP", 60)))
		self.company = self.make_company()
		# the first Wednesday far enough ahead: Wed, Thu, Fri, Sat
		start = getdate(add_days(nowdate(), 30))
		self.wed = str(add_days(start, (2 - start.weekday()) % 7))
		self.thu, self.fri, self.sat = (str(add_days(self.wed, i)) for i in (1, 2, 3))
		self.table = self.make_table()

	def plan(self, code, price):
		found = frappe.db.get_value("Meal Plan", {"property": self.property, "code": code})
		if found:
			frappe.db.set_value("Meal Plan", found, "price_per_adult", price)
			return found
		return frappe.get_doc({"doctype": "Meal Plan", "property": self.property, "code": code,
			"label": code, "price_per_adult": price}).insert(ignore_permissions=True).name

	def make_company(self):
		return frappe.get_doc({"doctype": "Corporate Account",
			"company_name": "Test Tours " + frappe.generate_hash(length=6),
			"credit_allowed": 1}).insert(ignore_permissions=True).name

	def make_table(self, **kw):
		return frappe.get_doc({"doctype": "Group Contract", "property": self.property,
			"contract_name": "Tours", "company": self.company,
			"included_meal_plan": self.bb, "free_place_every": 4,
			"rates": [
				{"start_date": add_days(self.wed, -5), "end_date": add_days(self.wed, 20),
				 "days_of_week": WEEK, "double": 111, "single": 77, "triple": 155,
				 "double_for_one": 88},
				{"start_date": add_days(self.wed, -5), "end_date": add_days(self.wed, 20),
				 "days_of_week": "fri,sat", "double": 122, "single": 80}],
			"meals": [{"label": "3 courses", "meal_plan": self.hb, "price_per_adult": 21,
			           "price_per_child": 9}], **kw}).insert(ignore_permissions=True).name

	def group(self, guests, nights=1, start=None, blocked=None, **kw):
		start = start or self.wed
		return create_group_with_rooming_list(
			self.property, "Tour A", start, str(add_days(start, nights)),
			[{"room_type": self.room_type, "rooms_blocked": blocked or len(guests)}],
			guests=[{"room_type": self.room_type, "guest_name": f"Guest {i}", **g}
			        for i, g in enumerate(guests)], company=kw.pop("company", self.company), **kw)

	def rooms(self, out):
		self.assertEqual(out["skipped"], [])
		return [frappe.get_doc("Reservation", n) for n in out["created"]]

	def total(self, res):
		return round(float(res.amount_after_tax), 2)

	# -- prices -----------------------------------------------------------

	def test_each_room_costs_what_the_table_says(self):
		rooms = self.rooms(self.group(
			[{"adults": 2}, {"adults": 1}, {"adults": 3}, {"adults": 1, "use": "Double for one"}],
			contract=self.make_table(company=None, free_place_every=0)))
		self.assertEqual([self.total(r) for r in rooms], [111, 77, 155, 88])
		self.assertEqual({r.meal_plan for r in rooms}, {self.bb})  # included, no charge

	def test_the_company_table_is_taken_and_weekends_differ(self):
		room, = self.rooms(self.group([{"adults": 2}], nights=3))
		self.assertEqual(room.group_contract, self.table)
		self.assertEqual(self.total(room), 111 + 111 + 122)

	def test_no_private_price_rule_touches_it(self):
		frappe.get_doc({"doctype": "Season", "property": self.property, "season_name": "Peak",
			"start_date": self.wed, "end_date": self.sat, "modifier_type": "Percent",
			"modifier_value": 50, "minimum_nights": 5}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Hurdle Rate", "property": self.property,
			"occupancy_from": 0, "premium_pct": 30, "min_rate": 900}).insert(ignore_permissions=True)
		frappe.db.set_value("Property", self.property, "minimum_nights", 3)
		room, = self.rooms(self.group([{"adults": 2}]))
		self.assertEqual(self.total(room), 111)

	def test_the_companys_rate_plan_is_not_stacked(self):
		plan = frappe.get_doc({"doctype": "Rate Plan", "property": self.property,
			"rate_plan_name": "Corp", "code": "CORP", "modifier_type": "Percent",
			"modifier_value": -10}).insert(ignore_permissions=True).name
		frappe.db.set_value("Corporate Account", self.company, "negotiated_rate_plan", plan)
		room, = self.rooms(self.group([{"adults": 2}]))
		self.assertEqual(self.total(room), 111)
		self.assertFalse(room.rate_plan)

	def test_a_night_without_a_price_is_refused_whole(self):
		before = frappe.db.count("Group Booking", {"property": self.property})
		far = str(add_days(self.wed, 20))
		with self.assertRaises(frappe.ValidationError):
			self.group([{"adults": 2}], nights=3, start=far)
		self.assertEqual(frappe.db.count("Group Booking", {"property": self.property}), before)
		# a room use without a price (triple at the weekend) is named, not guessed
		out = self.group([{"adults": 3}], start=self.fri)
		self.assertEqual(out["created"], [])
		self.assertIn("Triple", out["skipped"][0]["reason"])

	def test_booking_without_the_table_takes_the_normal_price(self):
		room, = self.rooms(self.group([{"adults": 2}], contract=""))
		self.assertFalse(room.group_contract)
		self.assertEqual(self.total(room), 1000)

	def test_a_company_guest_outside_a_group_pays_the_private_price(self):
		out = create_booking(self.property, self.room_type, self.wed, self.thu, "Solo",
		                     company=self.company)
		self.assertEqual(self.total(frappe.get_doc("Reservation", out["reservation"])), 1000)

	# -- meals and free places -------------------------------------------

	def test_the_agreed_meal_replaces_the_plans_price(self):
		room, = self.rooms(self.group([{"adults": 2}], nights=2, contract_meal="3 courses"))
		self.assertEqual(room.meal_plan, self.hb)
		self.assertEqual(self.total(room), 2 * (111 + 2 * 21))

	def test_free_singles_follow_the_paying_guests(self):
		# one free per 4 paying: 2 doubles + 1 single = 5 guests -> 1 free
		out = self.group([{"adults": 2}, {"adults": 2}, {"adults": 1}], contract_meal="3 courses")
		self.assertEqual(out["free_places"]["given"], 1)
		self.assertEqual([self.total(r) for r in self.rooms(out)], [153, 153, 0])
		# 4 guests: only 3 would be left paying -> none
		out = self.group([{"adults": 2}, {"adults": 1}, {"adults": 1}])
		self.assertEqual(out["free_places"]["given"], 0)

	def test_free_places_can_be_matched_again(self):
		out = self.group([{"adults": 2}, {"adults": 1}], blocked=3)
		pickup_group_room(out["group_booking"], self.room_type, "Late", adults=2)
		d = group_detail(out["group_booking"])["group"]["free_places"]
		self.assertEqual((d["earned"], d["given"]), (1, 0))
		self.assertEqual(gc.set_free_places(out["group_booking"])["given"], 1)
		single = frappe.get_doc("Reservation", out["created"][1])
		self.assertEqual(self.total(single), 0)
		gc.set_room_use(single.name, "")
		self.assertEqual(self.total(single.reload()), 77)

	def test_a_free_room_with_two_guests_is_charged(self):
		out = self.group([{"adults": 2}, {"adults": 2}, {"adults": 1}])
		res = frappe.get_doc("Reservation", out["created"][2])
		self.assertEqual(self.total(res), 0)
		res.adults = 2
		res.save()
		self.assertEqual(self.total(res), 111)

	# -- the booking keeps its price --------------------------------------

	def test_a_changed_table_leaves_booked_rooms_alone(self):
		room, = self.rooms(self.group([{"adults": 2}]))
		table = frappe.get_doc("Group Contract", self.table)
		table.rates[0].double = 199
		table.save()
		room.reload()
		room.special_requests = "Quiet"
		room.save()
		self.assertEqual(self.total(room), 111)
		amend_stay(room.name, self.wed, self.fri, confirm_price=1)
		self.assertEqual(self.total(room.reload()), 398)  # new dates: today's table

	def test_the_bill_has_the_agreed_and_the_free_nights(self):
		from kamra.folio import post_room_night
		out = self.group([{"adults": 2}, {"adults": 2}, {"adults": 1}], contract_meal="3 courses")
		for name, room, meal in zip(out["created"], (111, 111, 0), (42, 42, 0), strict=True):
			post_room_night(frappe.get_doc("Reservation", name), self.wed)
			post_room_night(frappe.get_doc("Reservation", name), self.wed)  # never twice
			rows = frappe.get_all("Folio Charge", filters={"reservation": name},
			                      fields=["charge_type", "total"])
			got = {t: round(sum(r.total for r in rows if r.charge_type == t), 2)
			       for t in ("Room", "Meal Plan")}
			self.assertEqual(got, {"Room": room, "Meal Plan": meal})
			self.assertEqual(sum(1 for r in rows if r.charge_type == "Room"), 1)

	# -- screens ----------------------------------------------------------

	def test_preview_quotation_and_group_agree(self):
		blocks = [{"room_type": self.room_type, "rooms_blocked": 3}]
		p = group_price_preview(self.property, self.wed, self.fri, blocks,
		                        contract=self.table, contract_meal="3 courses")
		self.assertAlmostEqual(p["rows"][0]["total"], 3 * 2 * 111, places=1)
		self.assertAlmostEqual(p["meal"]["total"], 3 * 2 * 42, places=1)
		self.assertAlmostEqual(p["total"], 3 * 2 * 153, places=1)
		out = self.group([], nights=2, blocked=3, quotation_only=1, contract_meal="3 courses")
		self.assertAlmostEqual(group_quotation(out["group_booking"])["prices"]["total"],
		                       p["total"], places=1)
		self.assertEqual(group_detail(out["group_booking"])["group"]["contract"], self.table)

	def test_a_group_can_be_put_on_a_table_later(self):
		out = self.group([{"adults": 2}, {"adults": 1}], contract="")
		done = gc.set_group_contract(out["group_booking"], self.table, "3 courses")
		self.assertEqual(len(done["changed"]), 2)
		self.assertEqual([self.total(r) for r in self.rooms(out)], [153, 98])

	def test_table_and_group_rate_exclude_each_other(self):
		out = self.group([{"adults": 2}])
		with self.assertRaises(frappe.ValidationError):
			save_group_blocks(out["group_booking"], [
				{"room_type": self.room_type, "rooms_blocked": 1, "block_rate": 90}])

	# -- the table itself -------------------------------------------------

	def test_two_prices_for_one_night_are_refused(self):
		doc = frappe.get_doc("Group Contract", self.table)
		doc.append("rates", {"start_date": self.sat, "end_date": self.sat, "double": 5})
		self.assertRaises(frappe.ValidationError, doc.save)

	def test_a_used_table_cannot_be_deleted(self):
		self.group([{"adults": 2}])
		self.assertRaises(frappe.ValidationError, gc.delete_group_contract, self.table)

	def test_save_and_read_back(self):
		data = next(c for c in gc.group_contracts(self.property)["contracts"] if c["name"] == self.table)
		data["rates"][0]["double"] = 113
		saved = gc.save_group_contract(self.property, frappe.as_json(data), self.table)
		self.assertEqual(saved["rates"][0]["double"], 113)
		self.assertEqual(len(saved["rates"]), 2)

	def test_who_may_change_prices(self):
		def user(role):
			email = f"{frappe.generate_hash(length=8)}@example.com"
			frappe.get_doc({"doctype": "User", "email": email, "first_name": role,
				"send_welcome_email": 0, "roles": [{"role": role}]}).insert(ignore_permissions=True)
			return email
		out = self.group([{"adults": 2}, {"adults": 1}])
		desk, revenue = user("Front Desk"), user("Revenue Manager")
		data = gc.group_contracts(self.property)["contracts"][0]
		frappe.set_user(desk)  # nosemgrep: frappe-setuser -- test fixture
		self.assertTrue(gc.group_contracts(self.property)["contracts"])
		with self.assertRaises(frappe.PermissionError):
			gc.save_group_contract(self.property, data, self.table)
		with self.assertRaises(frappe.PermissionError):
			gc.set_room_use(out["created"][1], "Free")  # none earned
		frappe.set_user(revenue)  # nosemgrep: frappe-setuser -- test fixture
		gc.save_group_contract(self.property, data, self.table)
		gc.set_room_use(out["created"][1], "Free")
		frappe.set_user("Administrator")  # nosemgrep: frappe-setuser -- test fixture
