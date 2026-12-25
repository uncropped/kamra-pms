"""A season with its own free-cancellation deadline: 30 days at New Year while
the rest of the year keeps the property's 7."""

from __future__ import annotations

import frappe

from kamra import api
from kamra.pricing import quote, stay_season_rules
from kamra.tests.audit_fixtures import (
	TODAY,
	AuditTestCase,
	d,
	make_property,
	make_reservation,
	make_room,
	make_room_type,
)

PROP = "UT Season Cancel"


class TestSeasonCancellation(AuditTestCase):
	properties = (PROP,)

	def setUp(self):
		super().setUp()
		self.at(TODAY, "kamra.folio", "kamra.business_date", "kamra.ledger", "kamra.api")
		make_property(PROP, business_date=TODAY, free_cancel_days=7,
		              cancellation_fee="First Night", cancellation_tiers=[])
		self.rt = make_room_type(PROP, "DBL", base_price=200)
		for number in range(101, 109):
			make_room(PROP, self.rt, str(number))

	def season(self, first, last, **values):
		return frappe.get_doc({
			"doctype": "Season", "property": PROP, "season_name": values.pop("name", "New Year"),
			"start_date": d(first), "end_date": d(last), "adjustment_type": "Percent",
			"adjustment_value": 0, **values}).insert(ignore_permissions=True)

	def outlook(self, first, nights=2):
		return api.cancellation_outlook(PROP, self.rt, d(first), d(first + nights))

	def preview(self, first, nights=2):
		return api.cancellation_preview(make_reservation(PROP, self.rt, d(first), d(first + nights)).name)

	def peak(self, **values):
		return self.season(15, 60, **{"free_cancel_days": 30, "late_cancel_fee": "Full Stay", **values})

	def test_deadline_and_fee_of_the_season(self):
		self.peak()
		late = self.preview(29)
		self.assertTrue(late["inside_window"])
		self.assertEqual((late["fee_basis"], late["free_cancel_days"], late["cancel_season"]),
		                 ("Full Stay", 30, "New Year"))
		self.assertAlmostEqual(late["estimated_fee"], 2 * late["one_night_fee"], 1)
		out = self.outlook(29)
		self.assertEqual((out["free_now"], out["fee_basis"]), (False, "Full Stay"))

	def test_the_last_free_day_is_the_deadline(self):
		self.peak()
		on_time = self.preview(30)
		self.assertEqual((on_time["inside_window"], on_time["estimated_fee"]), (False, 0.0))
		out = self.outlook(40)
		self.assertEqual((out["free_now"], out["free_until"], out["fee_basis"]),
		                 (True, str(d(10)), "Full Stay"))

	def test_other_dates_keep_the_usual_rule(self):
		self.peak()
		self.assertFalse(self.preview(8)["inside_window"])
		self.assertEqual(self.preview(6)["fee_basis"], "First Night")
		self.assertIsNone(self.preview(6)["cancel_season"])
		self.assertEqual(self.outlook(10)["free_until"], str(d(3)))

	def test_a_stay_that_only_touches_the_season_follows_it(self):
		self.peak()
		self.assertEqual(self.preview(14)["fee_basis"], "Full Stay")
		self.assertFalse(self.preview(13)["inside_window"])

	def test_crossing_two_seasons_takes_the_strictest(self):
		self.season(15, 20, name="February", free_cancel_days=14, late_cancel_fee="Full Stay")
		self.season(21, 40, name="World Cup", free_cancel_days=30)
		rules = stay_season_rules(PROP, d(20), d(22), self.rt)
		self.assertEqual((rules["free_cancel_days"], rules["late_cancel_fee"], rules["cancel_season"]),
		                 (30, "Full Stay", "World Cup"))

	def test_empty_fee_means_the_usual_one_and_never_nothing(self):
		self.peak(late_cancel_fee="")
		self.assertEqual(self.preview(20)["fee_basis"], "First Night")
		frappe.db.set_value("Property", PROP, "cancellation_fee", "None")
		late = self.preview(20)
		self.assertEqual(late["fee_basis"], "First Night")
		self.assertGreater(late["estimated_fee"], 0)

	def test_a_season_never_makes_it_cheaper(self):
		self.season(1, 60, free_cancel_days=3, late_cancel_fee="First Night")
		self.assertEqual(self.preview(5)["fee_basis"], "First Night")
		self.assertEqual(self.preview(5)["free_cancel_days"], 7)
		doc = frappe.get_doc("Property", PROP)
		doc.set("cancellation_tiers", [{"days_before": 7, "charge_pct": 0}, {"days_before": 0, "charge_pct": 80}])
		doc.save(ignore_permissions=True)
		self.assertEqual(self.preview(2)["fee_basis"], "80% of stay")
		self.peak()
		self.assertEqual(self.preview(20)["fee_basis"], "Full Stay")

	def test_no_fee_and_no_season_deadline_stays_free_past_arrival(self):
		frappe.db.set_value("Property", PROP, "cancellation_fee", "None")
		out = self.outlook(0)
		self.assertEqual((out["free_now"], out["free_until"]), (True, None))
		res = make_reservation(PROP, self.rt, d(1), d(3))
		self.at(d(2), "kamra.api")
		self.assertEqual(api.cancellation_preview(res.name)["estimated_fee"], 0.0)

	def test_non_refundable_still_wins(self):
		self.peak(non_refundable=1)
		self.assertEqual(self.preview(50)["fee_basis"], "100% of stay")

	def test_cancelling_charges_what_was_shown(self):
		self.peak()
		res = make_reservation(PROP, self.rt, d(20), d(22))
		shown = api.cancellation_preview(res.name)["estimated_fee"]
		api._do_cancel(res)
		res.reload()
		self.assertEqual(res.status, "Cancelled")
		self.assertGreater(shown, 0)
		self.assertAlmostEqual(res.cancellation_fee, shown, 2)

	def test_the_quote_and_the_booking_page_say_so(self):
		from kamra.public_api import _has_peak_cancellation
		self.assertFalse(_has_peak_cancellation(PROP))
		self.peak()
		self.assertTrue(_has_peak_cancellation(PROP))
		rules = quote(PROP, self.rt, d(20), d(22), 2, 0)["stay_rules"]
		self.assertEqual((rules["free_cancel_days"], rules["late_cancel_fee"]), (30, "Full Stay"))

	def test_a_fee_without_a_deadline_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.peak(free_cancel_days=0)
