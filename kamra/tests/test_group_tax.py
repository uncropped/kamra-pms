"""City tax a tour pays at the hotel: never on the operator's bill, one bill
of its own for the whole group. All names and prices invented."""

import frappe
from frappe.utils import add_days, flt

from kamra import api
from kamra import group_tax as gt
from kamra.checkout import group_bill_position, settlement_position
from kamra.folio import post_remaining_nights
from kamra.group_contracts import post_extras
from kamra.ledger import company_payer_of
from kamra.tests.test_group_contracts import GroupContractFixture

TAX = 4.7


class GroupTaxTestCase(GroupContractFixture):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Property", self.property, {
			"room_levy_label": "Kurtaxe", "room_levy_basis": "Per person per night",
			"room_levy_amount": TAX, "room_levy_taxable": 0})
		frappe.clear_document_cache("Property", self.property)
		frappe.db.set_value("Corporate Account", self.company, "city_tax_on_site", 1)

	def tour(self, guests=({"adults": 2}, {"adults": 1}), nights=2, **kw):
		out = self.group([dict(g) for g in guests], nights=nights, contract=self.table, **kw)
		return out["group_booking"], self.rooms(out)

	def bill(self, gb, tax):
		names = frappe.get_all("Folio", {"group_booking": gb, "folio_type": "Group",
		                                 "city_tax_bill": tax}, pluck="name")
		self.assertLessEqual(len(names), 1)
		return frappe.get_doc("Folio", names[0]) if names else None

	def in_house(self, rooms):
		for r in rooms:
			frappe.db.set_value("Reservation", r.name, "status", "Checked In")

	def post(self, rooms):
		for r in rooms:
			post_remaining_nights(frappe.get_doc("Reservation", r.name))

	def test_the_tax_goes_on_its_own_bill(self):
		gb, rooms = self.tour()
		self.post(rooms)
		tax, main = self.bill(gb, 1), self.bill(gb, 0)
		self.assertEqual({c.charge_type for c in tax.charges}, {"Room Levy"})
		self.assertAlmostEqual(flt(tax.balance), 3 * 2 * TAX, 2)
		self.assertNotIn("Room Levy", {c.charge_type for c in main.charges})
		self.assertAlmostEqual(flt(main.balance), 2 * (111 + 77), 2)
		for r in rooms:
			own = frappe.get_all("Folio", {"reservation": r.name, "folio_type": "Guest"}, pluck="balance")
			self.assertEqual(sum(own), 0)
		# posting again adds nothing
		self.post(rooms)
		self.assertAlmostEqual(flt(self.bill(gb, 1).balance), 3 * 2 * TAX, 2)

	def test_the_operator_never_pays_it(self):
		gb, rooms = self.tour()
		self.post(rooms)
		tax, main = self.bill(gb, 1), self.bill(gb, 0)
		self.assertIsNone(company_payer_of(tax))
		self.assertIsNone(company_payer_of(frappe._dict(name=tax.name, folio_type="Group", group_booking=gb)))
		self.assertEqual(company_payer_of(main), self.company)
		from kamra.folio import invoice_company
		self.assertIsNone(invoice_company(tax))
		self.assertEqual(tax.bill_to_name, "Tour A")
		detail = api.group_detail(gb)
		self.assertEqual(detail["master_folio"], main.name)
		self.assertEqual(api.group_folios(gb)["master"].name, main.name)
		listed = {r.name: r for r in api.reservation_folios(rooms[0].name)}
		self.assertFalse(listed[tax.name].get("company"))
		self.assertEqual(listed[main.name]["company"], self.company)

	def test_without_the_tick_nothing_changes(self):
		frappe.db.set_value("Corporate Account", self.company, "city_tax_on_site", 0)
		gb, rooms = self.tour()
		self.post(rooms)
		self.assertIsNone(self.bill(gb, 1))
		self.assertAlmostEqual(flt(self.bill(gb, 0).balance), 2 * (111 + 77) + 3 * 2 * TAX, 2)
		self.assertIsNone(api.group_detail(gb)["city_tax"])
		self.assertRaises(frappe.ValidationError, gt.collect_city_tax, gb, "Cash")

	def test_paid_in_cash_on_arrival(self):
		gb, rooms = self.tour()
		before = api.group_detail(gb)["city_tax"]
		self.assertEqual((before["expected"], before["paid"], before["due"], before["guests"]),
		                 (28.2, 0, 28.2, 3))
		gt.collect_city_tax(gb, "Cash")
		self.assertEqual(api.group_detail(gb)["city_tax"]["due"], 0)
		# not a deposit on the operator's rooms, and not paid twice
		self.assertEqual(api.group_detail(gb)["money"]["deposits"], 0)
		self.assertRaises(frappe.ValidationError, gt.collect_city_tax, gb, "Cash")
		self.assertIsNone(gt.close_if_settled(gb))
		self.post(rooms)
		self.assertAlmostEqual(flt(self.bill(gb, 1).balance), 0, 2)
		self.assertEqual(api.group_detail(gb)["city_tax"]["due"], 0)

	def test_only_the_last_room_has_to_settle_it(self):
		gb, rooms = self.tour()
		self.in_house(rooms)
		self.post(rooms)
		for r in rooms:  # the bill hangs on the first room, which may leave first
			self.assertIsNone(group_bill_position(r.name))
			self.assertNotIn(self.bill(gb, 1).name, [f["name"] for f in settlement_position(r.name)["folios"]])
		frappe.db.set_value("Reservation", rooms[1].name, "status", "Checked Out")
		last = group_bill_position(rooms[0].name)
		self.assertAlmostEqual(last["owed"], 28.2, 2)
		gt.collect_city_tax(gb, "Cash")
		self.assertFalse((group_bill_position(rooms[0].name) or {}).get("owed"))

	def test_it_closes_once_everyone_left(self):
		gb, rooms = self.tour()
		gt.collect_city_tax(gb, "Cash")
		self.post(rooms)
		for r in rooms:
			frappe.db.set_value("Reservation", r.name, "status", "Checked Out")
		self.assertTrue(gt.close_if_settled(gb))
		bill = self.bill(gb, 1)
		self.assertEqual((bill.status, bill.billed_to_guest, bill.billed_company), ("Closed", 1, None))
		self.assertEqual(self.bill(gb, 0).status, "Open")

	def test_paying_part_and_one_guest_less(self):
		gb, rooms = self.tour()
		gt.collect_city_tax(gb, "Cash", amount=10)
		self.assertAlmostEqual(api.group_detail(gb)["city_tax"]["due"], 18.2, 2)
		frappe.db.set_value("Reservation", rooms[1].name, "status", "Cancelled")
		self.assertAlmostEqual(api.group_detail(gb)["city_tax"]["due"], 8.8, 2)

	def test_the_group_bill_is_found_with_the_tax_bill_first(self):
		"""The tax was paid before any room charge: the tax bill is the older one."""
		gb, rooms = self.tour()
		gt.collect_city_tax(gb, "Cash")
		self.assertIsNone(api.group_detail(gb)["master_folio"])
		self.assertNotEqual(api.group_master_folio(gb)["folio"], self.bill(gb, 1).name)
		self.assertRaises(frappe.ValidationError, api.settle_group_bill, self.tour()[0], mode="Cash")
		post_extras(gb)
		self.assertEqual(len(self.bill(gb, 1).charges), 0)

	def test_a_single_stay_pays_it_on_the_guests_bill(self):
		out = api.create_booking(self.property, self.room_type, self.wed, self.thu,
		                         guest_name="Solo", company=self.company)
		res = frappe.get_doc("Reservation", out["reservation"])
		post_remaining_nights(res)
		rows = frappe.db.sql("""SELECT f.folio_type, c.charge_type FROM `tabFolio Charge` c
			JOIN `tabFolio` f ON f.name = c.parent WHERE f.reservation = %s""", res.name)
		self.assertIn(("Guest", "Room Levy"), rows)
		self.assertIn(("Company", "Room"), rows)

	def test_the_quotation_says_so(self):
		gb, _rooms = self.tour()
		q = api.group_quotation(gb)
		self.assertTrue(q["group"]["city_tax_on_site"])
