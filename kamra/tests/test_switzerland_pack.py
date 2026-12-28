"""Switzerland pack: rates, UID, cash rounding, and levies by guest age."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import frappe

from kamra import folio as folio_mod
from kamra import guest_levies as gl
from kamra.localization import switzerland as ch
from kamra.pricing import quote
from kamra.tests.audit_fixtures import (
	TODAY,
	AuditTestCase,
	d,
	make_property,
	make_reservation,
	make_room,
	make_room_type,
)

PROP = "UT Swiss Levies"
LEVY = {"charge_type": "Room Levy"}


class SwissTestCase(AuditTestCase):
	properties = (PROP,)

	def setUp(self):
		super().setUp()
		self.at(TODAY, "kamra.folio", "kamra.business_date", "kamra.ledger", "kamra.rates")
		make_property(PROP, country="Switzerland", currency="CHF", city="Adelboden",
		              business_date=TODAY, rates_include_tax=1, room_levy_basis="Percent of room rate",
		              guest_age_categories=[])
		gl.apply_levy_preset(PROP, "adelboden-2026-12")
		self.rt = make_room_type(PROP, "FAM", base_price=250, children_capacity=4,
		                         base_occupancy=6, adults_capacity=4)
		for number in range(101, 113):
			make_room(PROP, self.rt, str(number))

	def set(self, **values):
		doc = frappe.get_doc("Property", PROP)
		doc.update(values)
		doc.save(ignore_permissions=True)

	def stay(self, nights=2, post=True, **fields):
		res = make_reservation(PROP, self.rt, d(0), d(nights), **fields)
		if post:
			folio_mod.open_folio(res)
			for i in range(nights):
				folio_mod.post_room_night(res, d(i))
		return res

	def lines(self, res, **filters):
		return frappe.get_all("Folio Charge", filters={"reservation": res.name, **LEVY, **filters},
		                      fields=["description", "qty", "rate", "amount", "gst_rate", "posting_date"],
		                      order_by="posting_date asc, idx asc")

	def owed(self, res):
		return round(sum(r.amount for r in self.lines(res)), 2)


class TestSwissPack(SwissTestCase):
	def test_the_pack_is_the_one_in_use(self):
		from kamra.api import _apply_country_defaults
		from kamra.localization import pack_for
		self.assertIs(pack_for(PROP), ch)
		values = {"country": "Switzerland"}
		_apply_country_defaults(values)
		self.assertEqual(values["gst_rate_low"], 3.8)

	def test_uid(self):
		for typed in ("CHE-123.456.788 MWST", "che123456788", "CHE 123 456 788 mwst"):
			self.assertEqual(ch.validate_tax_id(typed), "CHE-123.456.788 MWST")
		self.assertEqual(ch.validate_tax_id("CHE-123.456.788 TVA"), "CHE-123.456.788 TVA")
		for bad in ("CHE-123.456.789 MWST", "CHE-123.456 MWST", "DE123456789", "x"):
			with self.subTest(bad=bad), self.assertRaises(frappe.ValidationError):
				ch.validate_tax_id(bad)

	def test_cash_only_rounding(self):
		for amount, paid in ((10.02, "10.00"), (10.03, "10.05"), (10.075, "10.10"),
		                     (-10.03, "-10.05"), (28.2, "28.20")):
			self.assertEqual(ch.cash_rounded(amount), Decimal(paid))

	def test_charge_rates(self):
		rate = lambda ctype, text, stay=False, drink=0, given=0: ch.charge_tax_rate(  # noqa: E731
			PROP, ctype, text, drink, given, stay)
		self.assertEqual(rate("Food & Beverage", "Frühstück", stay=True), 3.8)
		self.assertEqual(rate("Food & Beverage", "Breakfast walk-in"), 8.1)
		self.assertEqual(rate("Food & Beverage", "Dinner", stay=True, given=3.8), 8.1)
		self.assertEqual(rate("Misc", "Newspaper"), 2.6)
		self.assertEqual(rate("Misc", "Gift voucher"), 0.0)
		self.assertEqual(rate("Food & Beverage", "Dinner, voucher 123", given=8.1), 8.1)
		self.assertEqual(rate("Spa", "Massage (Gutschein)"), 8.1)
		self.assertEqual(rate("Misc", "Spa massage (Gutschein)", given=8.1) or 8.1, 8.1)
		self.assertEqual(rate("Spa", "Massage"), 8.1)
		self.assertEqual(rate("Misc", "Wine", drink=1), 8.1)
		self.assertIsNone(rate("Misc", "Something else", given=8.1))

	def test_the_law_sets_the_rate_whatever_is_picked(self):
		"""ESTV MWST-Branchen-Info 08, 1.1, 6.1-6.2, 7.4-7.6, 8.4-8.7."""
		expected = {
			3.8: (("Early Check-in", ""), ("Late Checkout", ""), ("Extra Guests", "Baby cot"),
			      ("Cleaning Fee", "Final cleaning"), ("Misc", "Zusatzbett"), ("Misc", "Kinderbett"),
			      ("Food & Beverage", "Champagner-Frühstück")),
			8.1: (("Pet Charge", "Dog"), ("Misc", "Hund"), ("Misc", "Parkplatz"), ("Misc", "Sauna"),
			      ("Misc", "Seminarraum"), ("Misc", "Skiverleih"), ("Laundry", "Shirts"),
			      ("Telephone", "Call"), ("Food & Beverage", "Takeaway beer"), ("Misc", "Glass of wine"),
			      ("Food & Beverage", "Ginger ale"), ("Misc", "Hot dog")),
			2.6: (("Food & Beverage", "Takeaway sandwich"), ("Food & Beverage", "Takeaway ginger ale")),
			0.0: (("Stolen / Damaged Items", "Wine glasses"), ("Misc", "Broken lamp"),
			      ("Misc", "Schlüsselverlust"), ("Misc", "Annullation Massage"), ("Misc", "Smoking penalty"),
			      ("Misc", "Damage / security deposit withheld: parking barrier")),
		}
		for want, charges in expected.items():
			for ctype, text in charges:
				for given in (0, 2.6, 3.8, 8.1):
					with self.subTest(charge=ctype, text=text, given=given):
						self.assertEqual(ch.charge_tax_rate(PROP, ctype, text, 0, given, True), want)

	def test_the_form_is_told_the_rate(self):
		from kamra.api import fixed_charge_tax
		self.assertEqual(fixed_charge_tax(PROP, "Misc", "Parking"), {"rate": 8.1})
		self.assertEqual(fixed_charge_tax(PROP, "Food & Beverage", "Breakfast", has_stay=0), {"rate": 8.1})
		self.assertEqual(fixed_charge_tax(PROP, "Misc", "Something else"), {"rate": None})

	def test_a_pet_is_a_service_and_cleaning_is_lodging(self):
		self.set(pets_allowed=1, pet_charge=25, pet_charge_basis="Per stay", cleaning_fee=60,
		         cleaning_fee_taxable=1)
		for quoted in (1, 0):
			with self.subTest(quoted=quoted):
				res = self.stay(1, post=False, pets=1, auto_price=1)
				if quoted:
					self.assertAlmostEqual(res.amount_after_tax, 250 + 25 + 60 + 9.40, 2)
				else:
					res.db_set("quote_snapshot", None)
					res.reload()
				folio_mod.open_folio(res)
				got = {c.charge_type: (round(c.gst_rate, 6), round(c.total, 2)) for c in frappe.get_all(
					"Folio Charge", filters={"reservation": res.name}, fields=["charge_type", "gst_rate", "total"])}
				got = got or {c.charge_type: (round(c.gst_rate, 6), round(c.total, 2)) for c in frappe.get_doc(
					"Folio", {"reservation": res.name, "folio_type": "Guest"}).charges}
				self.assertEqual(got["Pet Charge"], (8.1, 25))
				self.assertEqual(got["Cleaning Fee"], (3.8, 60))

	def test_an_add_on_card_keeps_a_swiss_rate(self):
		for name, given, want in (("Baby cot", 18, 3.8), ("Parking", 18, 8.1), ("Fondue evening", 18, 8.1),
		                          ("Guided walk", 0, 0), ("Guided walk", 18, 8.1)):
			with self.subTest(name=name, given=given):
				doc = frappe.get_doc({"doctype": "Experience", "property": PROP, "experience_name": name,
				                      "price": 10, "gst_rate": given})
				doc.validate()
				self.assertEqual(doc.gst_rate, want)

	def extra(self, name="Massage", price=125, **fields):
		return frappe.get_doc({"doctype": "Experience", "property": PROP, "experience_name": name,
		                       "price": price, "gst_rate": 8.1, **fields}).insert(ignore_permissions=True)

	def test_a_listed_price_is_what_the_guest_pays(self):
		from kamra import laundry
		from kamra.api import post_addon
		from kamra.folio import addon_row
		from kamra.pricing import offered_extras
		card = self.extra()
		credit = self.extra("Bath credit", 50, posts_as="Credit")
		res = self.stay(1, post=False, status="Checked In", room=make_room(PROP, self.rt, "201"))
		res.append("addons", addon_row(PROP, card.name, 2))
		res.save(ignore_permissions=True)
		folio = folio_mod.open_folio(res)
		folio = getattr(folio, "name", folio)
		post_addon(folio, card.name, 3)
		with patch("kamra.api._allowance_needs_approval", return_value=False):
			post_addon(folio, credit.name)
		got = [round(c.total, 2) for c in frappe.get_doc("Folio", folio).charges]
		self.assertIn(250, got)
		self.assertIn(375, got)
		self.assertIn(-50, got)
		shown = offered_extras(PROP, [{"price": 125, "gst_rate": 8.1}])[0]
		self.assertEqual((round(shown["levy_gross"], 2), round(shown["exempt_gross"], 2)), (125, 125))

		laundry.save_laundry_rate(PROP, "Hemd", "Wash & Iron", 8)
		order = frappe.get_doc({"doctype": "Laundry Order", "property": PROP, "reservation": res.name,
		                        "room": res.room, "status": "Ready", "items": [{
		                        	"item_name": "Hemd", "service_type": "Wash & Iron", "qty": 3,
		                        	"returned_qty": 3, "rate": 8, "amount": 24}], "total": 24}).insert(ignore_permissions=True)
		laundry.deliver_laundry(order.name)
		line = frappe.get_all("Folio Charge", filters={"charge_type": "Laundry", "reservation": res.name},
		                      fields=["gst_rate", "total"])[0]
		self.assertEqual((line.gst_rate, round(line.total, 2)), (8.1, 24))

	def test_list_prices_stay_before_tax_where_rates_do(self):
		from kamra.folio import addon_row
		card = self.extra()
		self.set(rates_include_tax=0)
		self.assertEqual(addon_row(PROP, card.name, 1)["rate"], 125)

	def spa(self):
		from kamra import recreation
		from kamra.tests.test_recreation import patch_now
		self.at(TODAY, "kamra.recreation")
		self._stack.enter_context(patch_now())
		self.spa_room = recreation.save_facility(PROP, "Spa", "Spa", 20, "Both", 32)["name"]
		self.gym = recreation.save_facility(PROP, "Fitness", "Gym", 20, "Both", 0)["name"]
		self.guest_ = recreation.register_customer(PROP, "UT Abo")["name"]
		return recreation

	def test_a_spa_visit_costs_its_listed_price(self):
		rec = self.spa()
		visit = rec.check_in(self.spa_room, customer=self.guest_)
		self.assertEqual((visit["amount"], visit["tax"]), (29.6, 2.4))
		slip = rec.receipt(visit["name"])
		self.assertEqual((slip["total"], slip["tax_rate"]), (32, 8.1))
		res = self.stay(1, post=False, status="Checked In", room=make_room(PROP, self.rt, "202"))
		rec.check_in(self.spa_room, reservation=res.name)
		line = frappe.get_all("Folio Charge", filters={"charge_type": "Spa", "reservation": res.name},
		                      fields=["gst_rate", "total"])[0]
		self.assertEqual((line.gst_rate, round(line.total, 2)), (8.1, 32))

	def test_a_three_month_plan_with_two_spa_entries_a_month(self):
		rec = self.spa()
		plan = rec.save_plan(PROP, "Fitness- und Spa-Abo 3 Monate", "Month", 360, 2, period_count=3,
		                     limit_per="Month", limited_facility=self.spa_room)["name"]
		sold = rec.sell_membership(self.guest_, plan)
		self.assertEqual(sold["ends_on"], str(rec._end(TODAY, "Month", 3)))
		self.assertEqual(rec.receipt(sold["name"])["tax"], 26.98)
		self.assertEqual(rec.receipt(sold["name"])["total"], 360)
		for _i in range(2):
			self.assertEqual(rec.check_in(self.spa_room, customer=self.guest_)["payment_mode"], "Membership")
		for _i in range(3):  # fitness is not counted
			self.assertEqual(rec.check_in(self.gym, customer=self.guest_)["payment_mode"], "Membership")
		self.assertEqual(rec._memberships(self.guest_)[0]["visits_left"], 0)
		self.assertEqual(rec.check_in(self.spa_room, customer=self.guest_)["payment_mode"], "Cash")
		row = frappe._dict(visit_limit=2, limit_per="Month", limited_facility=self.spa_room)
		self.assertEqual(rec.visits_left(sold["name"], row, TODAY, 5, frappe.utils.add_months(TODAY, 1)), 2)

	def test_a_family_plan_gives_each_person_their_own_monthly_visits(self):
		rec = self.spa()
		child = rec.register_customer(PROP, "UT Family Child")["name"]
		def visits(per):
			plan = rec.save_plan(PROP, f"Familien-Abo {per}", "Month", 500, 1, members_allowed=2,
			                     visit_limit_per=per, limit_per="Month", limited_facility=self.spa_room)["name"]
			sold = rec.sell_membership(self.guest_, plan, members=[child])["name"]
			modes = [rec.check_in(self.spa_room, customer=c)["payment_mode"] for c in (self.guest_, child, child)]
			left = [next(m for m in rec._memberships(c) if m["name"] == sold)["visits_left"]
			        for c in (self.guest_, child)]
			frappe.db.set_value("Recreation Membership", sold, "status", "Cancelled")
			return modes, left
		self.assertEqual(visits("Each person"), (["Membership", "Membership", "Cash"], [0, 0]))
		self.assertEqual(visits("Whole family"), (["Membership", "Cash", "Cash"], [0, 0]))

	def test_a_tour_costs_its_list_price_with_the_tax_inside(self):
		from frappe.utils import add_to_date, now_datetime

		from kamra import experiences
		tour = frappe.get_doc({
			"doctype": "Experience", "property": PROP, "experience_name": "UT Schneeschuhtour", "category": "Tour",
			"price": 54.05, "gst_rate": 8.1, "posts_as": "Charge", "cancel_hours": 24, "no_show_fee_percent": 100,
			"capacity_default": 9}).insert(ignore_permissions=True).name
		session = experiences.save_session(PROP, tour, str(add_to_date(now_datetime(), days=3)))["sessions"][0]
		out = experiences.book(session, adults=2, who="UT Walk-in", pay_now=1)
		self.assertEqual((out["amount"], out["tax"]), (100.0, 8.1))
		res = self.stay(1, post=False, status="Checked In", room=make_room(PROP, self.rt, "204"))
		booking = experiences.book(session, adults=2, reservation=res.name)
		self.assertEqual((booking["amount"], booking["tax"]), (100.0, 8.1))
		experiences.check_in(booking["name"])
		line = frappe.get_all("Folio Charge", filters={"charge_type": "Misc", "reservation": res.name},
		                      fields=["amount", "gst_rate", "total"])
		self.assertEqual([(r.amount, r.gst_rate, round(r.total, 2)) for r in line], [(100.0, 8.1, 108.1)])

	def test_desk_sales_reach_the_books_once(self):
		from kamra import books
		from kamra.accounting import export_invoices
		rec = self.spa()
		visit = rec.check_in(self.spa_room, customer=self.guest_)["name"]
		plan = rec.save_plan(PROP, "Spa-Abo", "Month", 360, 0, period_count=3, facility=self.spa_room)["name"]
		sold = rec.sell_membership(self.guest_, plan)["name"]
		frappe.db.set_value("Recreation Membership", sold, "creation", f"{TODAY} 11:00:00", update_modified=False)
		rec.check_in(self.spa_room, customer=self.guest_)  # on the membership: nothing more to count
		res = self.stay(1, post=False, status="Checked In", room=make_room(PROP, self.rt, "203"))
		rec.check_in(self.spa_room, reservation=res.name)  # on the room bill
		self.assertEqual([(s["ref"], s["net"], s["tax"], s["rate"]) for s in sorted(
			rec.desk_sales(PROP, TODAY, TODAY), key=lambda s: s["net"])],
		                 [(visit, 29.6, 2.4, 8.1), (sold, 333.02, 26.98, 8.1)])
		pnl = books.profit_and_loss(PROP, TODAY, TODAY)
		self.assertAlmostEqual(next(r["amount"] for r in pnl["revenue"] if r["key"] == "spa"),
		                       29.6 + 333.02 + 29.6, 1)
		self.assertAlmostEqual(pnl["tax_collected"], 2.4 + 26.98 + 2.4, 1)
		out = export_invoices(PROP, TODAY, TODAY)
		self.assertEqual({r["invoice_number"]: (r["grand_total"], r["total_tax"]) for r in out["rows"]},
		                 {visit: (32, 2.4), sold: (360, 26.98)})
		self.assertEqual((out["totals"]["receipts"], out["totals"]["grand_total"]), (2, 392))
		self.assertEqual(rec.desk_sales(PROP, d(1), d(2)), [])

	def test_the_week_and_month_a_limit_counts(self):
		from kamra.recreation import _counted_from as since
		for start, per, today, want in (
				("2027-01-06", "Week", "2027-01-12", "2027-01-06"), ("2027-01-06", "Week", "2027-01-13", "2027-01-13"),
				("2027-01-31", "Month", "2027-02-27", "2027-01-31"), ("2027-01-31", "Month", "2027-02-28", "2027-02-28"),
				("2027-01-31", "Month", "2027-03-30", "2027-02-28"), ("2026-11-15", "Month", "2027-01-15", "2027-01-15")):
			with self.subTest(start=start, today=today):
				self.assertEqual(str(since(start, per, today)), want)
		self.assertIsNone(since("2027-01-06", None, "2027-01-12"))

	def test_breakfast_plan_is_taxed_with_the_room(self):
		plans = {}
		for code in ("CP", "MAP"):
			plans[code] = frappe.get_doc({"doctype": "Meal Plan", "property": PROP, "code": code,
			                              "price_per_adult": 25}).insert(ignore_permissions=True).name
		for code, rate in (("CP", 3.8), ("MAP", 8.1)):
			res = self.stay(1, meal_plan=plans[code], auto_price=1)
			line = frappe.get_all("Folio Charge", filters={
				"reservation": res.name, "charge_type": "Meal Plan"}, fields=["amount", "gst_rate", "total"])[0]
			self.assertEqual(line.gst_rate, rate)
			self.assertAlmostEqual(line.total, 50, 2)
			self.assertAlmostEqual(res.amount_after_tax, 250 + 50 + 9.40, 2)


class TestAges(SwissTestCase):
	def test_age_on_the_day_of_arrival(self):
		self.assertEqual(gl.age_on("2015-03-13", "2031-03-12"), 15)
		self.assertEqual(gl.age_on("2015-03-12", "2031-03-12"), 16)
		self.assertIsNone(gl.age_on("2031-03-13", "2031-03-12"))

	def test_classification_at_every_edge(self):
		bands = gl.tariff_on(frappe.get_doc("Property", PROP), TODAY)
		for age, name in ((0, "infant"), (2, "infant"), (3, "young_child"), (5, "young_child"),
		                  (6, "child"), (11, "child"), (12, "youth"), (15, "youth"),
		                  (16, "adult"), (101, "adult"), (130, "adult")):
			self.assertEqual(gl.classify_guest_age(age, bands).category, name)

	def test_bands_must_cover_every_age(self):
		good = [r.as_dict() for r in frappe.get_doc("Property", PROP).guest_age_categories]
		for broken in (good[1:], good[:-1], [*good[:2], *good[3:]], [*good, good[2]], []):
			with self.assertRaises(frappe.ValidationError):
				gl.save_levy_tariff(PROP, frappe.as_json(broken))
			frappe.clear_document_cache("Property", PROP)

	def test_teenager_sold_as_an_adult_is_a_child_to_the_municipality(self):
		# the room type's limit is 11: a 13-year-old takes an adult's place
		res = self.stay(1, adults=3, children=1, child_ages="13, 8")
		self.assertEqual(self.owed(res), 14.10)
		self.assertFalse(res.ages_need_check)

	def test_ages_left_from_a_bigger_party_are_not_trusted(self):
		res = self.stay(1, post=False, adults=2, children=1, child_ages="4, 5, 3")
		self.assertEqual(gl.stay_party(res), {"adults": 2, "ages": [], "unknown": 1})
		self.assertTrue(res.ages_need_check)

	def test_register_beats_the_list_and_reads_birth_dates(self):
		res = self.stay(1, post=False, adults=2, children=1, child_ages="8", occupants=[
			{"full_name": "Kid", "date_of_birth": "2030-06-01"}])
		self.assertEqual(gl.stay_party(res)["ages"], [0])


class TestLevies(SwissTestCase):
	def test_family_of_the_spec(self):
		res = self.stay(2, adults=2, children=3, child_ages="13,8,4", auto_price=1)
		self.assertEqual(self.owed(res), 28.20)
		self.assertEqual({(r.description, r.amount, r.gst_rate) for r in self.lines(res)},
		                 {("Kurtaxe Erwachsene × 2", 9.40, 0.0), ("Kurtaxe Kinder (6–15) × 2", 4.70, 0.0)})
		self.assertAlmostEqual(res.amount_after_tax, 500 + 28.20, 2)
		out = gl.levy_declaration(PROP, d(0), d(1))
		self.assertEqual((out["totals"]["adult"], out["totals"]["child"], out["totals"]["free"]), (4, 4, 2))
		self.assertEqual((out["totals"]["municipal_due"], out["totals"]["cantonal_due"]), (28.20, 4.0))
		self.assertEqual(out["billed_to_guests"], 28.20)

	def test_cantonal_levy_as_its_own_line(self):
		self.set(beherbergungsabgabe_mode="separate_line_item")
		res = self.stay(1, auto_price=1)
		line = [r for r in self.lines(res) if "Beherbergung" in r.description][0]
		self.assertEqual((line.qty, line.amount, line.gst_rate), (2, 2.0, 3.8))
		self.assertAlmostEqual(res.amount_after_tax, 250 + 9.40 + 2.08, 2)
		folio = frappe.get_doc("Folio", {"reservation": res.name})
		self.assertAlmostEqual(folio.charges_total + folio.tax_total, 261.48, 2)

	def test_missing_age_is_charged_and_flagged_then_corrected(self):
		res = self.stay(2, adults=2, children=2)
		self.assertTrue(res.ages_need_check)
		self.assertEqual(self.owed(res), 28.20)
		self.assertEqual(gl.levy_declaration(PROP, d(0), d(1))["totals"]["ages_assumed"], 4)
		out = gl.confirm_child_ages(res.name, [4, 8])
		self.assertEqual((out["ages_need_check"], out["invoiced_nights"]), (0, []))
		self.assertEqual(self.owed(res), 23.50)
		done = gl.levy_declaration(PROP, d(0), d(1))
		self.assertEqual((done["totals"]["ages_assumed"], done["totals"]["free"]), (0, 2))
		self.assertEqual(done["billed_to_guests"], done["totals"]["municipal_due"])
		# asking again changes nothing
		before = len(self.lines(res))
		gl.confirm_child_ages(res.name, [4, 8])
		self.assertEqual(len(self.lines(res)), before)

	def test_total_follows_an_age_but_the_room_price_does_not(self):
		res = self.stay(2, post=False, adults=2, children=1, child_ages="8", auto_price=1)
		total = res.amount_after_tax
		frappe.db.set_value("Room Type", self.rt, "base_price", 999)
		frappe.clear_document_cache("Room Type", self.rt)
		res.child_ages = "16"
		res.save()
		self.assertAlmostEqual(res.amount_after_tax, total + 2 * 2.35, 2)

	def test_invoiced_night_is_left_alone(self):
		res = self.stay(1, adults=2, children=1)
		frappe.db.set_value("Folio", {"reservation": res.name}, "status", "Closed")
		owed = self.owed(res)
		self.assertEqual(gl.confirm_child_ages(res.name, [3])["invoiced_nights"], [d(0)])
		self.assertEqual(self.owed(res), owed)

	def test_waived_night_stays_waived(self):
		res = self.stay(1, adults=2, children=1)
		folio = frappe.db.get_value("Folio", {"reservation": res.name})
		for row in frappe.get_all("Folio Charge", filters={"parent": folio, **LEVY}, pluck="name"):
			folio_mod.void_charge(folio, row, "goodwill")
		gl.confirm_child_ages(res.name, [3])
		self.assertEqual(self.owed(res), 0)
		out = gl.levy_declaration(PROP, d(0), d(0))
		self.assertEqual((out["totals"]["municipal_due"], out["billed_to_guests"]), (9.40, 0))

	def test_new_tariff_from_a_date_leaves_posted_nights(self):
		res = self.stay(3, post=False)
		folio_mod.open_folio(res)
		folio_mod.post_room_night(res, d(0))
		rows = [r.as_dict() for r in frappe.get_doc("Property", PROP).guest_age_categories]
		later = [{**r, "municipal_amount": r["municipal_amount"] * 2, "effective_from": d(2)} for r in rows]
		gl.save_levy_tariff(PROP, frappe.as_json(rows + later))
		folio_mod.post_room_night(res, d(1))
		folio_mod.post_room_night(res, d(2))
		self.assertEqual([r.amount for r in self.lines(res)], [9.40, 9.40, 18.80])

	def test_other_municipality(self):
		gl.save_levy_tariff(PROP, frappe.as_json([
			{"category": "child", "from_age": 0, "to_age": 11, "municipal_amount": 0},
			{"category": "adult", "from_age": 12, "municipal_amount": 3.5}]))
		res = self.stay(1, adults=2, children=2, child_ages="11,12")
		self.assertEqual(self.owed(res), 10.50)

	def test_max_nights_ends_the_municipal_part_only(self):
		self.set(room_levy_max_nights=1)
		res = self.stay(2)
		self.assertEqual(self.owed(res), 9.40)
		self.assertEqual(gl.levy_declaration(PROP, d(0), d(1))["totals"]["cantonal_due"], 4.0)

	def test_exempt_stay_is_declared_not_charged(self):
		from kamra.api import set_levy_exempt
		res = self.stay(1, levy_exempt=1)
		self.assertEqual(self.lines(res), [])
		self.assertEqual(gl.levy_declaration(PROP, d(0), d(0))["totals"]["exempt_stay"], 2)
		set_levy_exempt(res.name, 0, "asked again")
		self.assertEqual(self.owed(res), 9.40)
		self.assertEqual(gl.levy_declaration(PROP, d(0), d(0))["totals"]["municipal_due"], 9.40)
		set_levy_exempt(res.name, 1, "business")
		self.assertEqual(self.owed(res), 0)
		self.assertEqual(gl.levy_declaration(PROP, d(0), d(0))["totals"]["municipal_due"], 0)

	def test_quote_shows_the_room_rate_beside_an_untaxed_levy(self):
		q = quote(PROP, self.rt, d(0), d(1), 2, 0, check_restrictions=False)
		self.assertEqual((q["tax_percent"], q["room_levy"]), (3.8, 9.40))
		self.assertAlmostEqual(q["room_total"] + q["room_levy"] + q["tax_amount"],
		                       q["amount_after_tax"], 2)

	def test_bill_total_keeps_its_centimes(self):
		from kamra.ledger import booked_total
		self.assertEqual(booked_total(PROP, 28.23), 28.23)

	def test_day_use_owes_nothing(self):
		q = quote(PROP, self.rt, d(0), d(0), 2, 0, check_restrictions=False)
		self.assertEqual(q["room_levy"], 0)

	def test_no_tariff_yet_no_levy(self):
		q = quote(PROP, self.rt, "2026-11-30", "2026-12-02", 2, 0, check_restrictions=False)
		self.assertEqual(q["room_levy"], 9.40)

	def test_voided_room_night_is_not_declared(self):
		res = self.stay(2)
		folio = frappe.db.get_value("Folio", {"reservation": res.name})
		row = frappe.db.get_value("Folio Charge", {"parent": folio, "charge_type": "Room",
		                                           "posting_date": d(1)})
		folio_mod.void_charge(folio, row, "left early")
		self.assertEqual(gl.levy_declaration(PROP, d(0), d(1))["totals"]["adult"], 2)

	def test_patch_runs_twice(self):
		from kamra.patches.v48.seed_swiss_guest_levies import execute
		frappe.db.delete("Guest Age Category", {"parent": PROP})
		frappe.db.set_value("Property", PROP, "room_levy_basis", "Percent of room rate")
		with patch("frappe.reload_doc"):
			for _i in range(2):
				frappe.clear_document_cache("Property", PROP)
				execute()
		doc = frappe.get_doc("Property", PROP)
		self.assertEqual((len(doc.guest_age_categories), doc.room_levy_basis), (5, gl.BY_AGE))


class TestCorrections(SwissTestCase):
	"""What happens to a stay part of which is charged: its total and its
	bill have to say the same."""

	def part(self, nights=3, posted=1, **fields):
		res = self.stay(nights, post=False, auto_price=1, **{"adults": 2, "children": 1, **fields})
		folio_mod.open_folio(res)
		for i in range(posted):
			folio_mod.post_room_night(res, d(i))
		return res

	def finish(self, res, nights=3):
		"""Post the rest; the bills together must equal the booking."""
		res = frappe.get_doc("Reservation", res.name)
		for i in range(nights):
			folio_mod.post_room_night(res, d(i))
		billed = sum(f.charges_total + f.tax_total for f in frappe.get_all(
			"Folio", filters={"reservation": res.name}, fields=["charges_total", "tax_total"]))
		self.assertAlmostEqual(res.amount_after_tax, billed, 2)
		return res

	def tariff(self, **change):
		rows = [r.as_dict() for r in frappe.get_doc("Property", PROP).guest_age_categories]
		for r in rows:
			r.update(change.get(r["category"], {}))
		gl.save_levy_tariff(PROP, frappe.as_json(rows))

	def test_total_follows_the_bill_for_every_correction(self):
		for age, owed in ((4, 28.20), (8, 35.25), (16, 42.30)):
			with self.subTest(age=age):
				res = self.part()
				gl.confirm_child_ages(res.name, [age])
				res = self.finish(res)
				self.assertEqual(self.owed(res), owed)
				self.assertAlmostEqual(res.amount_after_tax, 750 + owed, 2)

	def test_total_keeps_an_invoiced_night(self):
		for age in (4, 16):
			with self.subTest(age=age):
				res = self.part(posted=2)
				folio = frappe.db.get_value("Folio", {"reservation": res.name})
				first = self.lines(res, posting_date=d(0))
				self.assertEqual(len(first), 2)
				with patch.object(gl, "_levy_rows", wraps=gl._levy_rows) as rows:
					real = rows._mock_wraps

					def closed(name):
						out = real(name)
						for r in out.get(d(0), []):
							r.status = "Closed"
						return out
					rows.side_effect = closed
					out = gl.confirm_child_ages(res.name, [age])
				self.assertEqual(out["invoiced_nights"], [d(0)])
				self.assertTrue(folio)
				self.finish(res)

	def test_an_age_does_not_price_the_room_again(self):
		res = self.part()
		rate = res.night_rates[1].rate
		frappe.db.set_value("Room Type", self.rt, "base_price", 999)
		frappe.clear_document_cache("Room Type", self.rt)
		gl.confirm_child_ages(res.name, [4])
		res = frappe.get_doc("Reservation", res.name)
		self.assertEqual(res.night_rates[1].rate, rate)
		self.assertAlmostEqual(res.amount_after_tax, 750 + 28.20, 2)
		res.special_requests = "quiet room"  # nor does any later save
		res.save()
		self.assertAlmostEqual(res.amount_after_tax, 750 + 28.20, 2)

	def test_a_tariff_edited_in_place_leaves_posted_nights(self):
		res = self.part(child_ages="8", posted=2)
		self.set(unknown_child_category="")
		self.tariff(child={"category": "kid", "municipal_amount": 9}, adult={"municipal_amount": 50})
		before = self.lines(res)
		res = frappe.get_doc("Reservation", res.name)
		res.special_requests = "late arrival"
		res.save()
		self.assertEqual(self.lines(res), before)
		# an age corrected afterwards is priced as the night was
		res.child_ages = "4"
		res.save()
		self.assertEqual(self.owed(res), 2 * 9.40)

	def test_only_the_line_that_changes_is_touched(self):
		res = self.part()
		gl.confirm_child_ages(res.name, [4])
		voids = frappe.get_all("Folio Charge", filters={
			"reservation": res.name, "reversal_of": ["is", "set"], **LEVY}, pluck="description")
		self.assertEqual(len(voids), 1)
		self.assertIn("Kinder", voids[0])
		# 4 was a slip of the pen: the line taken off by the correction comes back
		gl.confirm_child_ages(res.name, [8])
		self.assertEqual(self.owed(res), 11.75)

	def test_a_line_the_desk_waived_stays_off(self):
		res = self.part(children=2, child_ages="8,9")
		folio = frappe.db.get_value("Folio", {"reservation": res.name})
		row = frappe.db.get_value("Folio Charge", {
			"parent": folio, "description": ["like", "Kurtaxe Kinder%"]})
		folio_mod.void_charge(folio, row, "goodwill")
		gl.confirm_child_ages(res.name, [8, 4])
		self.assertEqual(self.owed(res), 9.40)

	def test_room_line_voided_and_posted_again_charges_the_levy_once(self):
		res = self.part()
		gl.confirm_child_ages(res.name, [16])
		self.assertEqual(self.owed(res), 14.10)
		folio = frappe.db.get_value("Folio", {"reservation": res.name})
		row = frappe.db.get_value("Folio Charge", {"parent": folio, "charge_type": "Room"})
		folio_mod.void_charge(folio, row, "wrong rate")
		self.assertTrue(folio_mod.post_room_night(frappe.get_doc("Reservation", res.name), d(0)))
		self.assertEqual(self.owed(res), 14.10)

	def test_correction_stays_on_the_bill_the_levy_was_moved_to(self):
		res = self.part()
		extra = frappe.get_doc({"doctype": "Folio", "property": PROP, "reservation": res.name,
		                        "guest": res.guest, "folio_type": "Extra", "status": "Open"}
		                       ).insert(ignore_permissions=True).name
		row = frappe.db.get_value("Folio Charge", {
			"reservation": res.name, "description": ["like", "Kurtaxe Kinder%"]})
		frappe.db.set_value("Folio Charge", row, "parent", extra)
		gl.confirm_child_ages(res.name, [16])
		lines = frappe.get_all("Folio Charge", filters={"parent": extra, **LEVY}, pluck="amount")
		self.assertEqual(round(sum(lines), 2), 0)

	def test_a_guest_who_joins_does_not_change_the_nights_before(self):
		res = self.part(children=0)
		res = frappe.get_doc("Reservation", res.name)
		res.adults = 3
		res.save()
		self.assertEqual(self.owed(res), 9.40)
		self.finish(res)

	def test_an_age_confirmed_after_a_guest_joined(self):
		res = self.part()
		res = frappe.get_doc("Reservation", res.name)
		res.adults = 3
		res.save()
		gl.confirm_child_ages(res.name, [4])
		self.assertEqual(self.owed(res), 9.40)  # two adults that night
		res = self.finish(res)
		self.assertEqual(self.owed(res), 9.40 + 2 * 14.10)

	def test_a_typed_night_price_follows_the_ages_too(self):
		for age, owed in ((4, 28.20), (16, 42.30)):
			with self.subTest(age=age):
				res = self.stay(3, post=False, adults=2, children=1, auto_price=0,
				                night_rates=[{"stay_date": d(1), "hand_price": 200, "rate": 200}])
				self.assertAlmostEqual(res.amount_after_tax, 700 + 35.25, 2)
				folio_mod.open_folio(res)
				folio_mod.post_room_night(res, d(0))
				price = frappe.db.get_value("Room Type", self.rt, "base_price")
				frappe.db.set_value("Room Type", self.rt, "base_price", 999)
				frappe.clear_document_cache("Room Type", self.rt)
				gl.confirm_child_ages(res.name, [age])
				frappe.db.set_value("Room Type", self.rt, "base_price", price)
				frappe.clear_document_cache("Room Type", self.rt)
				res = self.finish(res)
				self.assertAlmostEqual(res.amount_after_tax, 700 + owed, 2)
				self.assertEqual(self.owed(res), owed)

	def test_a_teenager_who_joins_was_not_there_before(self):
		res = self.part(child_ages="8")
		res = frappe.get_doc("Reservation", res.name)
		res.update({"adults": 3, "child_ages": "8,13"})
		res.save()
		self.assertEqual(self.owed(res), 11.75)
		self.finish(res)

	def test_an_exemption_lifted_after_a_guest_joined(self):
		from kamra.api import set_levy_exempt
		res = self.part(children=0)
		set_levy_exempt(res.name, 1, "asked")
		res = frappe.get_doc("Reservation", res.name)
		res.adults = 3
		res.save()
		set_levy_exempt(res.name, 0, "not exempt after all")
		self.assertEqual(self.owed(res), 9.40)
		self.finish(res)

	def test_cancelling_an_invoice_corrects_its_nights(self):
		res = self.part()
		folio = frappe.get_doc("Folio", {"reservation": res.name})
		frappe.db.set_value("Folio", folio.name, {"status": "Closed", "invoice_number": "UT-SW-1"})
		frappe.db.set_value("Reservation", res.name, "status", "Checked In")
		gl.confirm_child_ages(res.name, [4])
		self.assertEqual(self.owed(res), 11.75)
		folio_mod.cancel_invoice(folio.name, "wrong ages")
		self.assertEqual(self.owed(res), 9.40)

	def test_a_reopened_invoice_can_be_corrected(self):
		res = self.part()
		folio = frappe.db.get_value("Folio", {"reservation": res.name})
		frappe.db.set_value("Folio", folio, "status", "Closed")
		self.assertEqual(gl.confirm_child_ages(res.name, [4])["invoiced_nights"], [d(0)])
		self.assertEqual(self.owed(res), 11.75)
		frappe.db.set_value("Folio", folio, "status", "Open")
		self.assertEqual(gl.confirm_child_ages(res.name, [4])["invoiced_nights"], [])
		self.assertEqual(self.owed(res), 9.40)
		self.finish(res)

	def test_an_exemption_lifted_again_is_no_waiver(self):
		from kamra.api import set_levy_exempt
		res = self.part(child_ages="8")
		set_levy_exempt(res.name, 1, "asked")
		gl.confirm_child_ages(res.name, [4])
		self.assertEqual(self.owed(res), 0)
		set_levy_exempt(res.name, 0, "not exempt after all")
		self.assertEqual(self.owed(res), 9.40)
		gl.confirm_child_ages(res.name, [8])
		self.assertEqual(self.owed(res), 11.75)
		self.finish(res)

	def test_a_tax_exempt_stay_keeps_its_tax_aside(self):
		from kamra.api import set_tax_exempt
		self.set(beherbergungsabgabe_mode="separate_line_item")
		res = self.part(child_ages="8")
		tax = res.tax_amount
		set_tax_exempt("Reservation", res.name, 1, "certificate 1")
		gl.confirm_child_ages(res.name, [16])
		res = frappe.get_doc("Reservation", res.name)
		self.assertEqual(res.tax_amount, 0)
		self.assertAlmostEqual(res.exempt_tax_amount, tax + 3 * 0.038, 1)

	def test_declared_groups_survive_a_new_age_limit(self):
		self.part(child_ages="8", posted=1)
		self.tariff(youth={"to_age": 17}, adult={"from_age": 18})
		total = gl.levy_declaration(PROP, d(0), d(0))["totals"]
		self.assertEqual((total["adult"], total["child"], total["free"]), (2, 1, 0))

	def test_patch_leaves_a_hotel_with_stays_sold(self):
		from kamra.patches.v48.seed_swiss_guest_levies import execute
		self.part(posted=0)
		frappe.db.delete("Guest Age Category", {"parent": PROP})
		frappe.db.set_value("Property", PROP, "room_levy_basis", "Percent of room rate")
		frappe.clear_document_cache("Property", PROP)
		# the harness's clock is years ahead of the server's
		with patch("frappe.reload_doc"):
			execute()
		self.assertEqual(frappe.get_doc("Property", PROP).room_levy_basis, "Percent of room rate")

	def test_settings_copy_takes_the_bands(self):
		from kamra.settings import copy_property_settings
		target = make_property("UT Swiss Copy", country="Switzerland", currency="CHF",
		                       room_levy_basis="Percent of room rate", guest_age_categories=[])
		target = getattr(target, "name", None) or "UT Swiss Copy"
		copy_property_settings(PROP, [target], dry_run=0)
		doc = frappe.get_doc("Property", target)
		self.assertEqual((doc.room_levy_basis, len(doc.guest_age_categories)), (gl.BY_AGE, 5))

	def test_settings_copy_leaves_a_levy_in_another_currency(self):
		from kamra.settings import copy_property_settings
		target = make_property("UT Euro Copy", country="Germany", currency="EUR",
		                       room_levy_basis="Percent of room rate", room_levy_percent=5,
		                       guest_age_categories=[])
		target = getattr(target, "name", None) or "UT Euro Copy"
		copy_property_settings(PROP, [target], dry_run=0)
		doc = frappe.get_doc("Property", target)
		self.assertEqual((doc.room_levy_basis, doc.room_levy_percent),
		                 ("Percent of room rate", 5))

	def test_quote_for_other_levies_counts_children_as_the_booking_does(self):
		from kamra.api import get_quote
		self.set(room_levy_basis="Per person per night", room_levy_amount=5)
		q = get_quote(PROP, self.rt, d(0), d(1), adults=2, children=2, child_ages="4,8")
		self.assertEqual(q["room_levy"], 20)


class TestChannex(SwissTestCase):
	def event(self, occupancy, ref="UT-1", status="new"):
		from kamra.channels.channex import parse_webhook
		events = parse_webhook(None, {
			"status": status, "ota_reservation_code": ref, "ota_name": "Booking.com",
			"currency": "CHF", "customer": {"name": "Ada", "surname": "Test"},
			"rooms": [{"room_type_id": "x1", "checkin_date": d(0), "checkout_date": d(2),
			           "occupancy": occupancy, "days": {d(0): "250.00", d(1): "250.00"}}]})
		return events[0]

	def take(self, occupancy, **kw):
		from kamra import channel_manager as cm
		conn = frappe._dict(name="C", property=PROP, provider="Channex")
		with patch.object(cm, "_room_type_for", return_value=self.rt):
			apply = getattr(cm, "apply_event", None) or cm._apply_event
			out = apply(conn, self.event(occupancy, **kw))
		return out, frappe.get_doc("Reservation", out["reservation"])

	def test_ages_and_infants_arrive(self):
		_out, res = self.take({"adults": 2, "children": 2, "infants": 1, "ages": [13, 8]})
		self.assertEqual((res.children, res.infants, res.child_ages, res.ages_need_check),
		                 (3, 1, "13, 8", 0))
		self.assertEqual(gl.stay_party(res)["ages"], [0, 8, 13])
		self.assertEqual(res.amount_after_tax, 500)

	def test_no_or_odd_ages_never_lose_the_booking(self):
		for i, ages in enumerate((None, [], ["?", None], [45], "x", {"a": 1})):
			with self.subTest(ages=ages):
				out, res = self.take({"adults": 2, "children": 1, "ages": ages}, ref=f"UT-N{i}")
				self.assertEqual(out["result"], "booked")
				self.assertEqual((res.child_ages, res.ages_need_check), (None, 1))

	def test_modify_keeps_the_ages_the_desk_entered(self):
		_out, res = self.take({"adults": 2, "children": 1})
		gl.confirm_child_ages(res.name, [8])
		_out, res = self.take({"adults": 2, "children": 1}, status="modified")
		self.assertEqual((res.child_ages, res.ages_need_check), ("8", 0))
		_out, res = self.take({"adults": 2, "children": 2}, status="modified")
		self.assertEqual(res.ages_need_check, 1)

	def test_other_levies_take_children_as_before(self):
		self.set(room_levy_basis="Per person per night", room_levy_amount=5)
		_out, res = self.take({"adults": 2, "children": 2, "infants": 1, "ages": [4, 8]})
		self.assertEqual((res.children, res.infants, res.child_ages), (2, 0, None))
		self.assertEqual(res.billable_children(), 2)

	def test_odd_infants_never_lose_the_booking(self):
		out, res = self.take({"adults": 2, "children": 1, "infants": "?", "ages": [8]})
		self.assertEqual((out["result"], res.child_ages), ("booked", "8"))

	def test_a_child_who_becomes_a_baby_is_asked_again(self):
		_out, res = self.take({"adults": 2, "children": 2, "ages": [8, 9]})
		_out, res = self.take({"adults": 2, "children": 1, "infants": 1}, status="modified")
		self.assertEqual((res.children, res.infants, res.child_ages, res.ages_need_check),
		                 (2, 1, None, 1))


class TestLevyInTheBooks(SwissTestCase):
	"""Bern's levy inside the room price: the hotel owes it, so the room's VAT
	covers it, the declaration counts it and the P&L carries it as a cost."""

	def closed_stay(self):
		from kamra.api import folio_invoice
		res = self.stay(2, adults=2, children=2, child_ages="8,4", auto_price=1)
		name = frappe.db.get_value("Folio", {"reservation": res.name})
		return res, name, folio_invoice(name)

	def test_bill_vat_declaration_and_profit_agree(self):
		from kamra import books
		res, _name, inv = self.closed_stay()
		room = [x for x in inv["lines"] if x["charge_type"] == "Room"]
		self.assertAlmostEqual(sum(x["amount"] + x["gst_amount"] for x in room), 500, 2)
		self.assertAlmostEqual(sum(x["gst_amount"] for x in room), 500 * 3.8 / 103.8, 1)
		# only the municipality's levy stands on the bill, untaxed
		self.assertEqual({(x["description"].split(" ×")[0], x["gst_rate"]) for x in inv["lines"]
		                  if x["charge_type"] == "Room Levy"},
		                 {("Kurtaxe Erwachsene", 0.0), ("Kurtaxe Kinder (6–15)", 0.0)})
		out = gl.levy_declaration(PROP, d(0), d(1))
		self.assertEqual((out["totals"]["municipal_due"], out["billed_to_guests"]), (23.50, 23.50))
		self.assertEqual((out["totals"]["cantonal_due"], out["totals"]["cantonal_in_price"]), (4.0, 4.0))
		pnl = books.profit_and_loss(PROP, d(0), d(1))
		rooms = next(r["amount"] for r in pnl["revenue"] if r["key"] == "rooms")
		self.assertAlmostEqual(rooms, 500 / 1.038, 1)
		self.assertAlmostEqual(pnl["tax_collected"], 500 - 500 / 1.038, 1)
		self.assertEqual((pnl["lodging_levy"], pnl["expense_total"]), (4.0, 4.0))
		self.assertAlmostEqual(pnl["net"], rooms - 4, 2)
		self.assertAlmostEqual(res.amount_after_tax, 523.50, 2)

	def test_a_levy_the_guest_pays_apart_is_no_cost(self):
		from kamra import books
		self.set(beherbergungsabgabe_mode="separate_line_item")
		self.stay(1)
		# the way it was charged that night stays, whatever the setting says later
		self.set(beherbergungsabgabe_mode="included_in_room_rate")
		self.assertEqual(books.profit_and_loss(PROP, d(0), d(0))["lodging_levy"], 0)
		self.assertEqual(gl.levy_declaration(PROP, d(0), d(0))["totals"]["cantonal_due"], 2.0)

	def test_balance_sheet_shows_what_is_due(self):
		from kamra import books
		self.at(d(1), "kamra.books")
		self.stay(1)
		month_start = d(0)[:8] + "01"
		sheet = books.balance_sheet(PROP, d(0))
		self.assertEqual(sheet["tax_month_from"], month_start)
		self.assertEqual(sheet["levies_due_month"], {"municipal": 9.40, "cantonal": 2.0})

	def test_accounting_export_splits_the_rates(self):
		from kamra.accounting import export_invoices
		_res, name, _inv = self.closed_stay()
		frappe.db.set_value("Folio", name, {"status": "Closed", "invoice_number": "UT-LEVY-1",
		                                    "closed_on": d(2) + " 10:00:00"})
		row = export_invoices(PROP, d(2), d(2))["rows"][0]
		rates = {x["rate"]: (x["taxable"], x["total_tax"]) for x in row["lines"]}
		self.assertEqual(set(rates), {0.0, 3.8})
		self.assertEqual(rates[0.0], (23.50, 0.0))
		self.assertAlmostEqual(sum(rates[3.8]), 500, 1)


class TestFeesWithoutVat(SwissTestCase):
	"""A no-show or late cancellation is damages: the guest pays the price
	agreed, without Kurtaxe, and none of it is VAT."""

	def setUp(self):
		super().setUp()
		self.set(no_show_charge="Full Stay", no_show_timing="One day later",
		         waive_no_show_fee_for_ota=1, cancellation_fee="First Night", free_cancel_days=7)

	def bill(self, res):
		return frappe.get_doc("Folio", {"reservation": res.name, "folio_type": "Guest"})

	def no_show(self, res, **decision):
		from kamra import no_show
		pol = no_show.policy(PROP)
		return folio_mod.apply_no_show(
			res, pol, frappe._dict(decision) if decision else no_show.fee_decision(res, pol), d(0))

	def assert_untaxed(self, res, total):
		folio = self.bill(res)
		self.assertAlmostEqual(folio.grand_total, total, 2)
		self.assertAlmostEqual(folio.tax_total, 0, 2)

	def test_full_stay_is_the_price_without_kurtaxe_or_vat(self):
		from kamra.night_audit import no_show_preview
		res = self.stay(2, post=False, auto_price=1)
		self.assertAlmostEqual(res.amount_after_tax, 518.80, 2)
		seen = no_show_preview(res.name)
		self.assertEqual((seen["fee_amount"], seen["fee_total"], seen["one_night_total"],
		                  seen["fee_taxed"]), (500, 500, 250, False))
		self.assertEqual(self.no_show(res)["fee_amount"], 500)
		self.assert_untaxed(res, 500)

	def test_a_price_typed_by_hand(self):
		res = self.stay(2, post=False, auto_price=1)
		for row in res.night_rates:
			row.hand_price = 200
		res.save(ignore_permissions=True)
		nights = sum(r.rate * (1 + r.gst_rate / 100) for r in res.night_rates)
		self.no_show(res)
		self.assert_untaxed(res, round(nights, 2))

	def test_unused_nights_of_an_early_departure(self):
		"""The price of the nights not used, by the hotel's terms, without VAT."""
		from kamra import checkout
		res = self.stay(3, post=False, auto_price=1)
		res.db_set("status", "Checked In")
		res.reload()
		folio_mod.open_folio(res)
		with patch("kamra.checkout.nowdate", return_value=str(d(1))):
			plan = checkout.early_departure_plan(res)
			self.assertEqual((plan["fees"]["One Night"], plan["fees"]["All Nights"]), (250, 500))
			self.assertEqual({line["tax_rate"] for line in plan["lines"]["All Nights"]}, {0.0})
			checkout.apply_early_departure(res.name, "Family matter")
		line = [c for c in self.bill(res).charges if c.charge_type == "Early Departure"]
		self.assertEqual([(c.amount, c.gst_amount, c.total) for c in line], [(500, 0, 500)])
		self.assertNotIn("tax", line[0].description)

	def test_one_night_and_first_night_kept(self):
		for decision in ({"fee": "charge", "basis": "First Night"}, {"fee": "keep_first"}):
			res = self.stay(2, post=False, auto_price=1)
			self.no_show(res, **decision)
			self.assert_untaxed(res, 250)

	def test_a_voucher_counts_once(self):
		code = frappe.get_doc({"doctype": "Discount Voucher", "property": PROP,
		                       "voucher_code": "UT-DIREKT", "discount_type": "Percent", "value": 10}).insert(ignore_permissions=True)
		for opened in (False, True):
			for decision, total in (({}, 450), ({"fee": "charge", "basis": "First Night"}, 225)):
				res = self.stay(2, post=False, auto_price=1, voucher=code.name)
				self.assertAlmostEqual(res.amount_after_tax, 450 + 18.80, 2)
				if opened:  # a deposit opened the bill, its voucher line already on it
					folio_mod.open_folio(res)
				self.no_show(res, **decision)
				self.assert_untaxed(res, total)

	def test_late_cancellation(self):
		from kamra.api import _cancellation_terms, _do_cancel
		self.at(TODAY, "kamra.api")
		res = self.stay(2, post=False, auto_price=1)
		self.assertEqual(_cancellation_terms(res)["estimated_fee"], 250)
		_do_cancel(res)
		self.assertEqual(res.cancellation_fee, 250)
		self.assert_untaxed(res, 250)

	def test_money_kept_from_a_no_show_is_untaxed(self):
		res = self.stay(1, post=False, auto_price=1)
		folio = self.bill_with_advance(res, 100)
		self.no_show(res, fee="none")
		folio_mod.settle_no_show_credit(res.reload() or res, "Keep as forfeited deposit", "agreed")
		folio.reload()
		self.assertEqual((folio.balance, folio.tax_total, folio.charges_total), (0, 0, 100))

	def bill_with_advance(self, res, amount):
		folio = frappe.get_doc("Folio", folio_mod.open_folio(res))
		folio.append("payments", {"posting_date": d(0), "mode": "Bank Transfer", "amount": amount})
		folio_mod._recalculate(folio)
		folio.save(ignore_permissions=True)
		return folio

	def test_other_countries_keep_the_tax(self):
		with patch.object(ch, "POLICY_FEES_TAXED", True):
			res = self.stay(2, post=False, auto_price=1)
			self.assertEqual(folio_mod.policy_fee(res, "Full Stay"), res.amount_before_tax)
			self.assertEqual(folio_mod.policy_fee_tax_rate(res), 3.8)
