"""Levies charged per guest and night by age: Kurtaxe and a canton's lodging levy.

A property that charges its room levy "By guest age category" keeps a dated
tariff in `guest_age_categories`: age bands, each with what the municipality
and the canton take. A night uses the newest set of bands in force on it.

Nothing here is a second way to bill. The quote, the night posting and the
total of a stay call in from the places that handle every other levy
(pricing.quote, folio._post_room_levy, Reservation). What is new is a Guest
Levy Night per stay, night and band, written when the night is posted: heads
and amounts as they were that night. Declarations read those, so editing a
tariff never changes a night already charged.

Ages count on the day of arrival. A child whose age nobody gave is charged as
the property's fallback band and the stay is marked for the desk to check.
"""

from __future__ import annotations

import json
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate

from kamra.authz import require_perm

BY_AGE = "By guest age category"
INCLUDED = "included_in_room_rate"
SEPARATE = "separate_line_item"
NO_UPPER_AGE = 120
# on the reversal of a line taken off to post it right: not a waiver by the desk
CORRECTED = "Guest ages corrected"
EXEMPTED = "City tax exemption"  # how api.set_levy_exempt starts its reason


def by_age(prop) -> bool:
	return prop.get("room_levy_basis") == BY_AGE


# --- ages and bands -------------------------------------------------------

def age_on(date_of_birth, day) -> int | None:
	"""Whole years on `day`, or None for a missing or future date of birth."""
	if not date_of_birth:
		return None
	born, day = getdate(date_of_birth), getdate(day)
	if born > day:
		return None
	return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def _upper(row) -> int:
	return cint(row.get("to_age")) or (NO_UPPER_AGE if cint(row.get("from_age")) else 0)


def classify_guest_age(age: int, property_brackets):
	"""The band of `property_brackets` (one tariff's rows) this age falls in."""
	age = min(cint(age), NO_UPPER_AGE)
	for row in property_brackets:
		if cint(row.get("from_age")) <= age <= _upper(row):
			return row
	frappe.throw(_("No guest age category covers age {0}.").format(age))


def tariff_on(prop, day) -> list:
	"""The bands in force on `day`, youngest first; empty before the first."""
	day = getdate(day)
	sets: dict = {}
	for row in prop.get("guest_age_categories") or []:
		start = getdate(row.get("effective_from") or "1900-01-01")
		if start <= day:
			sets.setdefault(start, []).append(row)
	return sorted(sets[max(sets)], key=lambda r: cint(r.get("from_age"))) if sets else []


def _adult_band(bands):
	return max(bands, key=lambda r: cint(r.get("from_age")))


def _fallback_band(prop, bands):
	"""Charged for a child of unknown age: the band the property names, else
	the dearest one below the adults', so a levy is never dropped silently."""
	named = prop.get("unknown_child_category")
	for row in bands:
		if named and row.get("category") == named:
			return row
	children = [r for r in bands if r is not _adult_band(bands)] or bands
	return max(children, key=lambda r: (flt(r.get("municipal_amount"))
	                                    + flt(r.get("cantonal_amount")), cint(r.get("from_age"))))


def validate_categories(prop) -> None:
	"""Every tariff covers each age once, from 0 up."""
	sets: dict = {}
	for row in prop.get("guest_age_categories") or []:
		if flt(row.municipal_amount) < 0 or flt(row.cantonal_amount) < 0:
			frappe.throw(_("A levy amount can't be negative."))
		if not (row.category or "").strip():
			frappe.throw(_("Every guest age category needs a name."))
		sets.setdefault(str(row.effective_from or ""), []).append(row)
	if by_age(prop) and not sets:
		frappe.throw(_("Add the guest age categories before charging the levy by age."))
	for start, rows in sets.items():
		expected, when = 0, start or _("the beginning")
		for row in sorted(rows, key=lambda r: cint(r.from_age)):
			if cint(row.from_age) != expected or _upper(row) < cint(row.from_age):
				frappe.throw(_("Guest age categories from {0}: the bands must follow each other "
				               "without a gap or overlap (check age {1}).").format(when, expected))
			expected = _upper(row) + 1
		if expected <= 99:
			frappe.throw(_("Guest age categories from {0} stop at age {1}. The last one must "
			               "cover every older guest.").format(when, expected - 1))
		names = [r.category for r in rows]
		if len(names) != len(set(names)):
			frappe.throw(_("Guest age categories from {0} name a category twice.").format(when))
		fallback = prop.get("unknown_child_category")
		if by_age(prop) and fallback and fallback not in names:
			frappe.throw(_("Children of unknown age are charged as {0}, which is not one of the "
			               "guest age categories from {1}.").format(fallback, when))


def parse_ages(raw, strict: bool = True) -> list[int]:
	"""Child ages from a list, a JSON list or "3, 8, 13". A value that is not
	an age under 18 is refused, or left out with strict=False (a channel's
	message must never cost the booking)."""
	if raw in (None, "", []):
		return []
	if isinstance(raw, str):
		text = raw.strip()
		try:
			raw = json.loads(text) if text.startswith("[") else text.split(",")
		except ValueError:
			raw = [text]
	out = []
	for value in raw if isinstance(raw, (list, tuple)) else [raw]:
		if value is None or str(value).strip() == "":
			continue
		try:
			age = int(str(value).strip())
		except ValueError:
			age = -1
		if 0 <= age <= 17:
			out.append(age)
		elif strict:
			frappe.throw(_("Child ages must be between 0 and 17."))
	return out


def ages_text(ages) -> str | None:
	return ", ".join(str(a) for a in ages) or None


# --- who is staying -------------------------------------------------------

def party(adults, children, ages=None, infants=0, adult_from_age: int = 0) -> dict:
	"""{adults, ages, unknown}: the guests as a levy counts them.

	`ages` may name more guests than `children`: a room type can sell a
	teenager as an adult, who is still a child to the municipality. Those come
	out of the adults (always leaving one)."""
	adults, children = max(cint(adults), 0), max(cint(children), 0)
	ages = sorted(ages or [])
	# babies the desk only counted are no mystery: they are under any band
	babies = max(cint(infants) - sum(1 for a in ages if a <= 2), 0)
	ages = [0] * min(babies, max(children - len(ages), 0)) + ages
	return {"adults": max(adults - max(len(ages) - children, 0), min(adults, 1)),
	        "ages": ages, "unknown": max(children - len(ages), 0)}


def stay_ages(res) -> tuple[list[int], bool]:
	"""(ages of the stay's children, do they fit the booking). The guest
	register wins once it names as many children as the booking's own list."""
	listed = parse_ages(res.get("child_ages"), strict=False)
	register = []
	for o in res.get("occupants") or []:
		known = age_on(o.get("date_of_birth"), res.check_in_date)
		age = known if known is not None else (cint(o.age) or None)  # 0 is "not given"
		if age is not None and age < 18:
			register.append(age)
	children = cint(res.children)
	if register and len(register) >= len(listed):
		return register, len(register) - children < max(cint(res.adults), 1)
	extra = len(listed) - children
	if extra > 0:
		limit = frappe.db.get_value("Room Type", res.room_type, "child_age_limit")
		limit = 11 if limit is None else cint(limit)
		if extra > sum(1 for a in listed if a > limit) or extra >= max(cint(res.adults), 1):
			# left over from a bigger party: ages nobody can match to a guest
			return [], False
	return listed, True


def stay_party(res) -> dict:
	ages, _fits = stay_ages(res)
	return party(res.adults, res.children, ages, res.get("infants"))


def needs_age_check(res) -> bool:
	"""A child is charged by assumption: the desk still has to ask."""
	if not by_age(frappe.get_cached_doc("Property", res.property)):
		return False
	_ages, fits = stay_ages(res)
	return not fits or stay_party(res)["unknown"] > 0


# --- a night's levy -------------------------------------------------------

def night_bands(prop, guests: dict, day, night: int = 0, exempt=False) -> list[dict]:
	"""One night, band by band: heads, rates and amounts. `night` counts from 0
	at arrival; the municipality's part stops after room_levy_max_nights."""
	bands = tariff_on(prop, day)
	if not bands:
		return []
	heads: dict = {}
	assumed: dict = {}

	def add(row, n, guessed=0):
		heads[row.get("category")] = heads.get(row.get("category"), 0) + n
		assumed[row.get("category")] = assumed.get(row.get("category"), 0) + guessed

	if cint(guests.get("adults")):
		add(_adult_band(bands), cint(guests["adults"]))
	for age in guests.get("ages") or []:
		add(classify_guest_age(age, bands), 1)
	if cint(guests.get("unknown")):
		add(_fallback_band(prop, bands), cint(guests["unknown"]), cint(guests["unknown"]))

	cap = cint(prop.get("room_levy_max_nights"))
	out = []
	for row in bands:
		n = heads.get(row.get("category"), 0)
		if not n:
			continue
		municipal = 0.0 if exempt or (cap and night >= cap) else flt(row.get("municipal_amount"))
		cantonal = 0.0 if exempt else flt(row.get("cantonal_amount"))
		out.append({
			"category": row.get("category"), "from_age": cint(row.get("from_age")),
			"to_age": _upper(row), "bill_label": (row.get("bill_label") or "").strip(),
			"guests": n, "ages_assumed": assumed[row.get("category")],
			"municipal_rate": municipal, "municipal_amount": _times(municipal, n),
			"cantonal_rate": cantonal, "cantonal_amount": _times(cantonal, n),
			"exempt": 1 if exempt else 0,
			"guest_group": "adult" if row is _adult_band(bands) else
			"child" if flt(row.get("municipal_amount")) or flt(row.get("cantonal_amount")) else "free",
		})
	return out


def _times(rate, n) -> float:
	return float(Decimal(str(rate)) * n)


def night_lines(prop, bands: list[dict]) -> list[dict]:
	"""What the guest is billed for those bands: one line per label and rate.
	The canton's part only when the property charges it apart."""
	lines: dict = {}

	def add(label, rate, n, tax):
		if rate and n:
			line = lines.setdefault((label, rate, tax), {
				"label": label, "rate": rate, "qty": 0, "gst_rate": tax})
			line["qty"] += n

	name = prop.get("room_levy_label") or "Room levy"
	taxed = flt(prop.get("room_levy_tax_rate"))
	# grown-ups first, as people read a bill
	for b in reversed(bands):
		add(b["bill_label"] or name, b["municipal_rate"], b["guests"], taxed)
	if prop.get("beherbergungsabgabe_mode") == SEPARATE:
		for b in reversed(bands):
			add(prop.get("cantonal_levy_label") or "Cantonal lodging levy",
			    b["cantonal_rate"], b["guests"], flt(prop.get("cantonal_levy_tax_rate")))
	return [{**line, "amount": _times(line["rate"], line["qty"])} for line in lines.values()]


def stay_lines(prop, guests: dict, check_in, nights: int, exempt=False) -> dict[str, list]:
	"""{night: its lines} over the first `nights` nights of a stay."""
	out = {}
	for i in range(max(cint(nights), 0)):
		day = str(getdate(add_days(check_in, i)))
		out[day] = night_lines(prop, night_bands(prop, guests, day, i, exempt))
	return out


def money(lines) -> tuple[float, float]:
	"""(before tax, tax) of lines."""
	base = sum((Decimal(str(line["amount"])) for line in lines), Decimal(0))
	tax = sum((Decimal(str(line["amount"])) * Decimal(str(line["gst_rate"])) / 100
	           for line in lines), Decimal(0))
	return float(base), float(tax)


# --- the bill -------------------------------------------------------------

def _charge(reservation, line, posting_date, stay_date=None) -> dict:
	return {
		"posting_date": posting_date, "stay_date": stay_date,
		"charge_type": "Room Levy", "reservation": reservation.name,
		"description": f"{line['label']} × {line['qty']}"[:140],
		"qty": line["qty"], "rate": line["rate"], "amount": line["amount"],
		"gst_rate": line["gst_rate"], "auto_posted": 1,
	}


def post_night(folios, reservation, date) -> None:
	"""The night's levy lines, and its record. Called with the room night, so
	it runs once per night; a projection of the bill writes no record."""
	from kamra.folio import ProjectedFolios, _append_charge
	prop = frappe.get_cached_doc("Property", reservation.property)
	night = date_diff(date, reservation.check_in_date)
	if not 0 <= night < date_diff(reservation.check_out_date, reservation.check_in_date):
		return  # day use: nobody stays the night
	if any(not r.voided for r in _levy_rows(reservation.name).get(str(getdate(date)), [])):
		return  # charged, or charged again after a correction
	heads, before = _heads(reservation), _night_rows(reservation.name).get(str(getdate(date)))
	if before:
		# charged once already (the room line was voided, or the stay was
		# exempt): the guests and the tariff of that night
		prop = frappe._dict(json.loads(before[0].tariff))
		heads = prop.pop("heads")
	bands = night_bands(prop, heads["guests"], date, night,
	                    cint(reservation.get("levy_exempt")))
	for line in night_lines(prop, bands):
		_append_charge(folios, reservation, "Room Levy", _charge(reservation, line, date))
	if not isinstance(folios, ProjectedFolios):
		_record(reservation, prop, date, bands, heads)


_TARIFF_FIELDS = ("room_levy_label", "room_levy_tax_rate", "room_levy_max_nights",
                  "beherbergungsabgabe_mode", "cantonal_levy_label", "cantonal_levy_tax_rate",
                  "unknown_child_category")


def _tariff_snapshot(prop, date, heads) -> str:
	"""All that priced a night, readable as `prop` by every function here."""
	return json.dumps({
		"heads": heads,
		**{k: prop.get(k) for k in _TARIFF_FIELDS},
		"guest_age_categories": [
			{k: r.get(k) for k in _ROW_FIELDS if k != "effective_from"}
			for r in tariff_on(prop, date)]})


def _record(reservation, prop, date, bands, heads) -> None:
	frappe.db.delete("Guest Levy Night", {"reservation": reservation.name, "stay_date": date})
	tariff = _tariff_snapshot(prop, date, heads)
	for b in bands:
		frappe.get_doc({
			"doctype": "Guest Levy Night", "property": reservation.property,
			"reservation": reservation.name, "stay_date": date, "tariff": tariff,
			"cantonal_mode": prop.get("beherbergungsabgabe_mode") or INCLUDED,
			**{k: v for k, v in b.items() if k != "bill_label"},
		}).insert(ignore_permissions=True)


def _night_rows(reservation: str) -> dict[str, list]:
	out: dict = {}
	for r in frappe.get_all("Guest Levy Night", filters={"reservation": reservation},
	                        fields=["stay_date", "category", "guests", "ages_assumed",
	                                "exempt", "tariff"]):
		out.setdefault(str(r.stay_date), []).append(r)
	return out


def _levy_rows(reservation: str) -> dict[str, list]:
	"""{night: the levy lines posted for it, oldest first, reversals left out,
	each with the reason it was voided for (if it was) and its bill's status}."""
	rows = frappe.db.sql(
		"""
		SELECT IFNULL(fc.stay_date, fc.posting_date) AS night, fc.name, fc.parent, f.status,
		       fc.description, fc.amount, fc.gst_rate, fc.tax_exempted_rate, v.name AS voided, v.void_reason
		FROM `tabFolio Charge` fc JOIN `tabFolio` f ON f.name = fc.parent
		LEFT JOIN `tabFolio Charge` v ON v.parent = fc.parent AND v.reversal_of = fc.name
		WHERE fc.charge_type = 'Room Levy' AND IFNULL(fc.levy_link, '') = ''
		  AND IFNULL(fc.reversal_of, '') = '' AND fc.auto_posted = 1
		  AND (fc.reservation = %(res)s
		       OR (IFNULL(fc.reservation, '') = '' AND f.reservation = %(res)s))
		ORDER BY fc.creation, fc.idx
		""", {"res": reservation}, as_dict=True)
	out: dict = {}
	for r in rows:
		out.setdefault(str(r.night), []).append(r)
	return out


def _heads(res) -> dict:
	"""Who a night was charged for, kept with it."""
	return {"adults": cint(res.adults), "children": cint(res.children), "guests": stay_party(res)}


def _corrections(reservation) -> tuple[list[dict], list[str]]:
	"""(what to change on nights already charged, nights left as invoiced),
	going by the ages known now.

	Only ages and the exemption reach back: a guest who joins or leaves does
	not change the nights before, so each night keeps its own head count. It is
	priced by the tariff it was charged under, and only the lines whose amount
	changes are touched, on the bill they stand on. A line the desk voided
	stays off. An invoiced night is offered again once its bill is reopened."""
	if not by_age(frappe.get_cached_doc("Property", reservation.property)):
		return [], []
	exempt, ages = cint(reservation.get("levy_exempt")), stay_ages(reservation)[0]
	changes, invoiced, posted = [], [], None
	for night, was in sorted(_night_rows(reservation.name).items()):
		tariff = frappe._dict(json.loads(was[0].tariff))
		heads = tariff.pop("heads")
		guests = heads["guests"]
		# more ages than children: teenagers sold as adults. One who came with
		# a later adult was not there that night
		teens = max(len(ages) - cint(reservation.children), 0)
		if heads["children"] == cint(reservation.children) and (
				not teens or heads["adults"] == cint(reservation.adults)):
			guests = party(heads["adults"], heads["children"], ages, reservation.get("infants"))
		was_exempt = any(cint(r.exempt) for r in was)
		if guests == heads["guests"] and was_exempt == bool(exempt):
			continue
		bands = night_bands(tariff, guests, night,
		                    date_diff(night, reservation.check_in_date), exempt)
		change = {"night": night, "tariff": tariff, "bands": bands,
		          "heads": {**heads, "guests": guests},
		          "void": [], "post": [], "money": (0.0, 0.0)}
		# an exemption's own lines are moved by api.set_levy_exempt
		if not exempt and not was_exempt:
			posted = _levy_rows(reservation.name) if posted is None else posted
			if not _line_changes(change, posted.get(night) or []):
				invoiced.append(night)
				continue
		changes.append(change)
	return changes, invoiced


def _waived(line) -> bool:
	"""Taken off by the desk as a kindness: not by a correction, nor by an
	exemption that may be lifted again."""
	reason = line.void_reason or ""
	return bool(line.voided) and reason != CORRECTED and not reason.startswith(EXEMPTED)


def _line_tax(line) -> float:
	# a tax exempt stay's bill shows 0% and keeps the rate it would have had
	return flt(line.amount) * (flt(line.gst_rate) or flt(line.tax_exempted_rate)) / 100


def _line_changes(change: dict, lines: list) -> bool:
	"""Fill in the lines to void and to post for one night. False when that
	would touch an invoiced bill."""
	wanted: dict = {}
	for line in night_lines(change["tariff"], change["bands"]):
		wanted.setdefault(line["label"], []).append(line)
	posted: dict = {}
	for r in lines:
		posted.setdefault((r.description or "").rsplit(" × ", 1)[0], []).append(r)
	standing = [r for r in lines if not r.voided]
	if lines and not standing and any(_waived(r) for r in lines):
		return True  # the desk let the guest off this night's levy
	ours = {b.get("bill_label") or change["tariff"].get("room_levy_label") or "Room levy"
	        for b in change["tariff"]["guest_age_categories"]}
	ours.add(change["tariff"].get("cantonal_levy_label") or "Cantonal lodging levy")
	base = tax = 0.0
	for label in ours:
		rows = posted.get(label) or []
		up = [r for r in rows if not r.voided]
		new = wanted.get(label) or []
		if rows and not up and _waived(rows[-1]):
			continue  # waived by the desk
		if abs(sum(flt(r.amount) for r in up) - sum(line["amount"] for line in new)) < 0.005:
			continue
		home = next(iter(up or standing or lines), None)
		if any(r.status == "Closed" for r in up) or (home and home.status == "Closed"):
			return False
		change["void"] += up
		change["post"] += [(home.parent if home else None, line) for line in new]
		b, t = money(new)
		base += b - sum(flt(r.amount) for r in up)
		tax += t - sum(_line_tax(r) for r in up)
	change["money"] = (base, tax)
	return True


def correct_reopened(folio) -> None:
	"""An invoice was cancelled: ages corrected while it stood reach its nights
	now, so the desk sees the balance to settle, not after check-out."""
	stays = {folio.get("reservation")} | {c.get("reservation") for c in folio.get("charges") or []}
	for name in sorted(filter(None, stays)):
		res = frappe.get_doc("Reservation", name)
		if res.status == "Checked In" and _corrections(res)[0]:
			res.save(ignore_permissions=True)


def correction_money(reservation, nights=None) -> tuple[float, float]:
	"""(before tax, tax) the corrections to charged nights (or to `nights` of
	them) add to the stay."""
	changes = [c for c in _corrections(reservation)[0] if nights is None or c["night"] in nights]
	return (sum(c["money"][0] for c in changes), sum(c["money"][1] for c in changes))


def ages_money(reservation, before) -> tuple[float, float]:
	"""(before tax, tax) that ages known now add to a stay whose price is
	kept: its nights to come at the tariff, its charged nights as corrected."""
	from kamra.folio import charged_nights
	prop = frappe.get_cached_doc("Property", reservation.property)
	base, tax = correction_money(reservation)
	was, now = stay_party(before), stay_party(reservation)
	if was == now:
		return base, tax
	nights = date_diff(reservation.check_out_date, reservation.check_in_date)
	charged = set(charged_nights(reservation.name)) | set(_night_rows(reservation.name))
	exempt = cint(reservation.get("levy_exempt"))

	def to_come(guests):
		per_night = stay_lines(prop, guests, reservation.check_in_date, nights, exempt)
		return money([line for night, lines in per_night.items()
		              if night not in charged for line in lines])

	(b0, t0), (b1, t1) = to_come(was), to_come(now)
	return b1 - b0 + base, t1 - t0 + tax


def sync_posted_nights(reservation) -> list[str]:
	"""Carry out _corrections on the bills and in the records. Returns the
	nights left as they were because their bill is invoiced."""
	from kamra.business_date import get_business_date
	from kamra.folio import _append_charge, save_folios, void_charge
	changes, invoiced = _corrections(reservation)
	for c in changes:
		_record(reservation, c["tariff"], c["night"], c["bands"], c["heads"])
		for r in c["void"]:
			void_charge(r.parent, r.name, CORRECTED, record=False)
	# after every void: each of those loads and saves the bill itself
	folios: dict = {}
	today = get_business_date(reservation.property) if changes else None
	for c in changes:
		for folio, line in c["post"]:
			charge = _charge(reservation, line, today, c["night"])
			if not folio:
				_append_charge(folios, reservation, "Room Levy", charge)
				continue
			if folio not in folios:
				folios[folio] = frappe.get_doc("Folio", folio)
			folios[folio].append("charges", charge)
	save_folios(folios)
	return invoiced


@frappe.whitelist(methods=["POST"])
@require_perm("Reservation", "handle_stays")
def confirm_child_ages(reservation: str, child_ages) -> dict:
	"""The desk enters the ages of a stay's children (a channel often sends
	none). The levy follows, on nights already charged as well while their
	bill is open. `invoiced_nights` lists those that need a credit instead."""
	from kamra.crs import assert_property_access
	doc = frappe.get_doc("Reservation", reservation)
	assert_property_access(doc.property)
	if doc.status in ("Cancelled", "No Show"):
		frappe.throw(_("This stay is not active."))
	ages = parse_ages(child_ages)
	if len(ages) != cint(doc.children):
		frappe.throw(_("Enter one age for each of the {0} children.").format(cint(doc.children)))
	doc.child_ages = ages_text(ages)
	if sorted(stay_ages(doc)[0]) != sorted(ages):
		frappe.throw(_("The guest list already gives the children other ages. Correct them there."))
	doc.save()
	from kamra.savings import log_action
	log_action("child_ages", "Reservation", doc.name, doc.property,
	           rationale=f"Child ages confirmed for the levy ({len(ages)})")
	return {"ok": True, "ages_need_check": cint(doc.ages_need_check),
	        "amount_after_tax": doc.amount_after_tax,
	        "invoiced_nights": doc.flags.levy_nights_invoiced or []}


# --- the tariff -----------------------------------------------------------

def preset_values(preset: dict) -> tuple[dict, list[dict]]:
	"""(property fields, tariff rows) of a pack's preset."""
	fields = {**preset["property"], "room_levy_basis": BY_AGE, "room_levy_percent": 0,
	          "room_levy_amount": 0, "room_levy_taxable": 0, "rates_include_levy": 0}
	rows = [{"category": c, "from_age": lo, "to_age": hi, "municipal_amount": m,
	         "cantonal_amount": k, "bill_label": label,
	         "effective_from": preset["effective_from"]}
	        for c, lo, hi, m, k, label in preset["categories"]]
	return fields, rows


def city_defaults(pack, values: dict) -> None:
	"""A new property in a town the pack has a tariff for starts with it."""
	if values.get("guest_age_categories") or values.get("room_levy_basis"):
		return
	city = (values.get("city") or "").strip().casefold()
	for preset in getattr(pack, "LEVY_PRESETS", {}).values():
		if city and city == preset["city"].casefold():
			fields, rows = preset_values(preset)
			values.update(fields)
			values["guest_age_categories"] = rows


@frappe.whitelist(methods=["POST"])
@require_perm("Property", "edit_settings")
def apply_levy_preset(property: str, preset: str) -> dict:
	"""Load a municipality's tariff from the country pack into the property.
	Rows with the same start date are replaced, earlier tariffs stay."""
	from kamra.crs import assert_property_access
	from kamra.localization import pack_for
	assert_property_access(property)
	found = getattr(pack_for(property), "LEVY_PRESETS", {}).get(preset)
	if not found:
		frappe.throw(_("There is no levy tariff called {0} for this country.").format(preset))
	fields, rows = preset_values(found)
	doc = frappe.get_doc("Property", property)
	kept = [r.as_dict() for r in doc.get("guest_age_categories") or []
	        if str(r.effective_from or "") != found["effective_from"]]
	doc.update(fields)
	_set_rows(doc, kept + rows)
	doc.save(ignore_permissions=True)
	return levy_tariff(property)


@frappe.whitelist()
@require_perm("Property", "use_settings")
def levy_tariff(property: str) -> dict:
	"""The property's tariff and the ones its country pack offers."""
	from kamra.crs import assert_property_access
	from kamra.localization import pack_for
	assert_property_access(property)
	doc = frappe.get_doc("Property", property)
	return {
		"by_age": by_age(doc),
		"rows": [{k: (str(r.get(k) or "") if k == "effective_from" else r.get(k))
		          for k in _ROW_FIELDS} for r in doc.get("guest_age_categories") or []],
		"presets": [{"id": k, "label": v["label"]}
		            for k, v in getattr(pack_for(property), "LEVY_PRESETS", {}).items()],
	}


_ROW_FIELDS = ("category", "from_age", "to_age", "municipal_amount", "cantonal_amount",
               "bill_label", "effective_from")


def _set_rows(doc, rows) -> None:
	doc.set("guest_age_categories", [])
	for r in rows:
		doc.append("guest_age_categories", {k: r.get(k) for k in _ROW_FIELDS})


@frappe.whitelist(methods=["POST"])
@require_perm("Property", "edit_settings")
def save_levy_tariff(property: str, rows) -> dict:
	"""Replace the property's guest age categories. Nights already charged
	keep the amounts they were charged at."""
	from kamra.crs import assert_property_access
	assert_property_access(property)
	rows = frappe.parse_json(rows) or []
	doc = frappe.get_doc("Property", property)
	before = levy_tariff(property)["rows"]
	_set_rows(doc, rows)
	doc.save(ignore_permissions=True)
	from kamra.savings import log_action
	after = levy_tariff(property)
	log_action("levy_tariff", "Property", property, property=property,
	           rationale="Guest levy tariff changed",
	           before_snapshot={"rows": before}, after_snapshot={"rows": after["rows"]})
	return after


# --- the declaration ------------------------------------------------------

def _nights_due(property: str, from_date, to_date) -> list:
	"""The Guest Levy Nights that count in a period: posted, room charge not voided."""
	return frappe.db.sql(
		"""
		SELECT n.stay_date, n.guest_group, n.guests, n.ages_assumed, n.exempt,
		       n.municipal_amount, n.cantonal_amount, n.cantonal_mode
		FROM `tabGuest Levy Night` n
		WHERE n.property = %(property)s AND n.stay_date BETWEEN %(from)s AND %(to)s
		  AND NOT (
		    EXISTS (SELECT 1 FROM `tabFolio Charge` c WHERE c.reservation = n.reservation
		            AND c.charge_type = 'Room' AND c.posting_date = n.stay_date
		            AND IFNULL(c.reversal_of, '') = '')
		    AND NOT EXISTS (
		      SELECT 1 FROM `tabFolio Charge` c WHERE c.reservation = n.reservation
		      AND c.charge_type = 'Room' AND c.posting_date = n.stay_date
		      AND IFNULL(c.reversal_of, '') = ''
		      AND NOT EXISTS (SELECT 1 FROM `tabFolio Charge` v
		                      WHERE v.parent = c.parent AND v.reversal_of = c.name)))
		ORDER BY n.stay_date, n.from_age
		""", {"property": property, "from": str(getdate(from_date)), "to": str(getdate(to_date))},
		as_dict=True)


def _in_price(row) -> float:
	"""The canton's part of a night the hotel pays out of its room price."""
	return flt(row.cantonal_amount) if (row.cantonal_mode or INCLUDED) == INCLUDED else 0.0


def levies_due(property: str, from_date, to_date) -> dict:
	"""For the books: what the period's nights owe the municipality and the
	canton, and how much of the canton's part is the hotel's own cost."""
	rows = _nights_due(property, from_date, to_date)
	return {"municipal": round(sum(flt(r.municipal_amount) for r in rows), 2),
	        "cantonal": round(sum(flt(r.cantonal_amount) for r in rows), 2),
	        "cantonal_in_price": round(sum(_in_price(r) for r in rows), 2)}


@frappe.whitelist()
@require_perm("Folio", "view_folio")
def levy_declaration(property: str, from_date: str, to_date: str) -> dict:
	"""Guest nights and levies due for a period, both days included, for the
	municipality's and the canton's declarations. Counts nights the audit has
	posted; one whose room charge was voided is left out.

	Heads fall in three groups by what their band pays: adult (the oldest
	band), child (pays something), free (pays nothing). `due` is what the
	tariff asks; `billed` is what stands on the guests' bills, so a levy a
	guest was let off shows as the difference. `cantonal_in_price` is the part
	of the canton's levy paid out of the room price: it is on no bill as a line,
	its VAT is the room's, and the books carry it as a cost."""
	from kamra.crs import assert_property_access
	assert_property_access(property)
	args = {"property": property, "from": str(getdate(from_date)), "to": str(getdate(to_date))}
	rows = _nights_due(property, from_date, to_date)
	empty = {"adult": 0, "child": 0, "free": 0, "exempt_stay": 0, "ages_assumed": 0,
	         "municipal_due": 0.0, "cantonal_due": 0.0, "cantonal_in_price": 0.0}
	nights: dict = {}
	for r in rows:
		day = str(r.stay_date)
		slot = nights.setdefault(day, {"date": day, **empty})
		slot[r.guest_group] += cint(r.guests)
		slot["exempt_stay"] += cint(r.guests) if r.exempt else 0
		slot["ages_assumed"] += cint(r.ages_assumed)
		slot["municipal_due"] = round(slot["municipal_due"] + flt(r.municipal_amount), 2)
		slot["cantonal_due"] = round(slot["cantonal_due"] + flt(r.cantonal_amount), 2)
		slot["cantonal_in_price"] = round(slot["cantonal_in_price"] + _in_price(r), 2)
	totals = {k: round(sum(n[k] for n in nights.values()), 2) for k in empty}
	billed = frappe.db.sql(
		"""
		SELECT SUM(c.amount) FROM `tabFolio Charge` c JOIN `tabFolio` f ON f.name = c.parent
		WHERE f.property = %(property)s AND c.charge_type = 'Room Levy'
		  AND IFNULL(c.levy_link, '') = ''
		  AND COALESCE((SELECT IFNULL(o.stay_date, o.posting_date) FROM `tabFolio Charge` o
		                WHERE o.name = c.reversal_of), c.stay_date, c.posting_date)
		      BETWEEN %(from)s AND %(to)s
		""", args)[0][0]
	prop = frappe.get_cached_doc("Property", property)
	return {"property": property, "from_date": args["from"], "to_date": args["to"],
	        "by_age": by_age(prop), "levy_label": prop.get("room_levy_label") or "Room levy",
	        "cantonal_label": prop.get("cantonal_levy_label") or "Cantonal lodging levy",
	        "nights": list(nights.values()), "totals": totals,
	        "billed_to_guests": round(flt(billed), 2)}
