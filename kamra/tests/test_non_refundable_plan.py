"""A rate plan sold as non-refundable: cancelling costs the full stay on any
date and the whole amount is due in advance."""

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

PROP = "UT Non Refundable"


class TestNonRefundablePlan(AuditTestCase):
	properties = (PROP,)

	def setUp(self):
		super().setUp()
		self.at(TODAY, "kamra.folio", "kamra.business_date", "kamra.ledger", "kamra.api")
		make_property(PROP, business_date=TODAY, free_cancel_days=7,
		              cancellation_fee="First Night", cancellation_tiers=[])
		self.rt = make_room_type(PROP, "DBL", base_price=200)
		for number in range(101, 105):
			make_room(PROP, self.rt, str(number))
		self.nrf = self.plan("NRF", non_refundable=1)
		self.flex = self.plan("FLEX")

	def plan(self, code, **values):
		return frappe.get_doc({
			"doctype": "Rate Plan", "property": PROP, "rate_plan_name": f"Plan {code}", "code": code,
			"modifier_type": "Percent", "modifier_value": -5, **values}).insert(ignore_permissions=True).name

	def booked(self, plan, first=60, nights=2):
		return make_reservation(PROP, self.rt, d(first), d(first + nights), rate_plan=plan)

	def test_cancelling_far_ahead_costs_the_full_stay(self):
		out = api.cancellation_preview(self.booked(self.nrf).name)
		self.assertTrue(out["inside_window"])
		self.assertEqual((out["fee_basis"], out["non_refundable_plan"]), ("100% of stay", "Plan NRF"))
		self.assertAlmostEqual(out["estimated_fee"], 2 * out["one_night_fee"], 1)

	def test_other_plans_and_no_plan_keep_the_usual_rule(self):
		for plan in (self.flex, None):
			out = api.cancellation_preview(self.booked(plan).name)
			self.assertEqual((out["inside_window"], out["estimated_fee"]), (False, 0.0))
			self.assertIsNone(out.get("non_refundable_plan"))

	def test_cancelling_charges_what_was_shown(self):
		res = self.booked(self.nrf)
		shown = api.cancellation_preview(res.name)["estimated_fee"]
		api._do_cancel(res)
		res.reload()
		self.assertEqual(res.status, "Cancelled")
		self.assertGreater(shown, 0)
		self.assertAlmostEqual(res.cancellation_fee, shown, 2)

	def test_the_desk_can_still_waive_it(self):
		res = self.booked(self.nrf)
		api._do_cancel(res, fee_option="none")
		res.reload()
		self.assertEqual(res.cancellation_fee, 0)

	def test_the_quote_says_so_and_asks_for_all_of_it(self):
		q = api.get_quote(PROP, self.rt, str(d(60)), str(d(62)), adults=2, rate_plan=self.nrf)
		self.assertEqual((q["advance"]["percent"], q["advance"]["season"]), (100.0, "Plan NRF"))
		self.assertAlmostEqual(q["advance"]["amount"], q["amount_after_tax"], 2)
		self.assertEqual((q["cancellation"]["free_now"], q["cancellation"]["non_refundable_plan"]),
		                 (False, "Plan NRF"))
		flex = api.get_quote(PROP, self.rt, str(d(60)), str(d(62)), adults=2, rate_plan=self.flex)
		self.assertEqual(flex["advance"]["percent"], 0)
		self.assertTrue(flex["cancellation"]["free_now"])
		self.assertEqual(flex["amount_after_tax"], q["amount_after_tax"])

	def test_it_wins_over_a_season_deposit_and_keeps_its_minimum(self):
		frappe.get_doc({
			"doctype": "Season", "property": PROP, "season_name": "Peak", "start_date": d(50),
			"end_date": d(70), "adjustment_type": "Percent", "adjustment_value": 0, "minimum_nights": 2,
			"free_cancel_days": 30, "late_cancel_fee": "First Night", "advance_percent": 30,
		}).insert(ignore_permissions=True)
		rules = stay_season_rules(PROP, d(60), d(62), self.rt, rate_plan=self.nrf)
		self.assertEqual((rules["advance_percent"], rules["minimum_nights"], rules["season"]), (100.0, 2, "Peak"))
		self.assertEqual(quote(PROP, self.rt, d(60), d(62), 2, 0, rate_plan=self.flex)["advance"]["percent"], 30)
		self.assertEqual(api.cancellation_preview(self.booked(self.nrf).name)["fee_basis"], "100% of stay")

	def test_the_booking_owes_the_whole_amount_in_advance(self):
		out = api.get_quote(PROP, self.rt, str(d(60)), str(d(62)), adults=2, rate_plan=self.nrf)
		res = self.booked(self.nrf)
		res.db_set("quote_snapshot", frappe.as_json(out))
		res.reload()
		self.assertEqual(api.booking_advance_percent(res), 100.0)

	def test_a_company_with_a_non_refundable_plan(self):
		from unittest.mock import patch
		with patch("kamra.pricing.negotiated_rate_plan", return_value=self.nrf):
			q = api.get_quote(PROP, self.rt, str(d(60)), str(d(62)), adults=2, company="Any")
		self.assertEqual(q["cancellation"].get("non_refundable_plan"), "Plan NRF")
