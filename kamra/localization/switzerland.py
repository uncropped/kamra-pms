"""Switzerland localization pack: MWST / TVA / IVA, UID, Kurtaxe.

Three VAT rates apply since 2024-01-01 and one hotel bill usually carries
several of them (MWSTG art. 25):

  - 3.8% special rate: the overnight stay, with the breakfast that goes with
    it even when it is charged as its own line
  - 8.1% standard rate: restaurant, half board, bar, minibar, room service,
    spa, parking and other services
  - 2.6% reduced rate: takeaway food and soft drinks, newspapers and books
  - no VAT: Kurtaxe and other levies passed through to a municipality, and
    multi-purpose vouchers when they are sold

Kurtaxe and the canton's lodging levy (Beherbergungsabgabe) are per person
and by age. They are not written here as rules: every property keeps its own
dated tariff (kamra.guest_levies), and LEVY_PRESETS only fills that in.

  - no VAT either: damages, and what a guest pays for cancelling or not coming

What the special rate covers is a closed list (ESTV, MWST-Branchen-Info 08,
6.1): the bed, breakfast, cleaning and linen, whether or not billed apart.
Parking, the sauna or a pet in the room share it only while they are free with
every room; charged for, they are ordinary services (6.1.3, 6.2).

Half board is billed as its own line, so it is taxed at 8.1%. Only half board
booked by check-in for the whole stay and billed with the room as one price may
take 3.8% as a whole (6.4.3.1); Kamra does not bill it that way.
"""

import re
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _

ACCOMMODATION_VAT = Decimal("3.8")
STANDARD_VAT = Decimal("8.1")
REDUCED_VAT = Decimal("2.6")
# seeds the property's room tax rate, the only rate left if this pack is ever
# not loaded: that has to be the stay's
DEFAULT_VAT = ACCOMMODATION_VAT

DEFAULT_CURRENCY = "CHF"
FX_CURRENCIES = ["EUR", "USD", "GBP"]
DEFAULT_TIMEZONE = "Europe/Zurich"
DEFAULT_NATIONALITY = "Swiss"
HOME_COUNTRY_ISO3 = "CHE"
PRIVACY_AUTHORITY = "the Federal Data Protection and Information Commissioner (FDPIC)"
ID_TYPES = ["Passport", "Identity Card", "Residence Permit", "Driving License", "Other"]
PAYMENT_MODES = ["Cash", "Card", "TWINT", "Bank Transfer"]
CASH_DENOMINATIONS = (1000, 200, 100, 50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05)
ROOM_LEVY_LABEL = "Kurtaxe"
NOTICE_LANGUAGES = ["de", "fr", "en"]
INVOICE_TITLE = "Rechnung"
# prices shown to consumers include VAT (Preisbekanntgabeverordnung)
RATES_INCLUDE_TAX = True
# and so does the price list: add-ons, massages, spa entries, laundry
LIST_PRICES_INCLUDE_TAX = True
# what a guest pays for cancelling or not turning up is damages: no VAT is due
# (ESTV, MWST-Branchen-Info 08, 8.7)
POLICY_FEES_TAXED = False

# The tax's name in the language the bill is read in
_TAX_NAMES = {"de": "MWST", "fr": "TVA", "it": "IVA"}

# Tariffs an operator can load into a property and then edit. A row counts
# from `effective_from` until a later set of rows replaces it.
LEVY_PRESETS = {
	"adelboden-2026-12": {
		"label": "Adelboden BE (from 01.12.2026)",
		"city": "Adelboden",
		"property": {
			"room_levy_label": "Kurtaxe",
			"cantonal_levy_label": "Beherbergungsabgabe Kanton Bern",
			"beherbergungsabgabe_mode": "included_in_room_rate",
			"cantonal_levy_tax_rate": 3.8,
			"unknown_child_category": "child",
		},
		"effective_from": "2026-12-01",
		"categories": (
			("infant", 0, 2, 0, 0, ""),
			("young_child", 3, 5, 0, 0, ""),
			("child", 6, 11, 2.35, 0, "Kurtaxe Kinder (6–15)"),
			("youth", 12, 15, 2.35, 0, "Kurtaxe Kinder (6–15)"),
			("adult", 16, 120, 4.70, 1.00, "Kurtaxe Erwachsene"),
		),
	},
}

_UID = re.compile(r"CHE(\d{9})(MWST|TVA|IVA|VAT)?")
_UID_WEIGHTS = (5, 4, 3, 2, 7, 6, 5, 4)

_BREAKFAST = ("breakfast", "frühstück", "fruehstueck", "petit-déjeuner",
              "petit déjeuner", "petit dejeuner", "colazione")
_REDUCED = ("takeaway", "take-away", "take away", "newspaper", "zeitung",
            "journal", "magazine", "zeitschrift")
_LEVIES = ("kurtaxe", "taxe de séjour", "tourist tax", "city tax", "beherbergungsabgabe")
# selling one is not taxed; a dinner paid with one is
_VOUCHERS = ("voucher", "gutschein", "bon cadeau")
_FOOD = ("food", "dinner", "lunch", "meal", "restaurant", "beverage", "snack",
         "room service", "kitchen", "buffet", "minibar", "mini bar", "halbpension",
         "half board", "abendessen", "mittagessen", "apéro", "apero")
_SERVICE_WORDS = (
	"massage", "spa", "wellness", "sauna", "laundry", "wäsche", "treatment", "behandlung",
	"parking", "parkplatz", "parkgebühr", "garage", "tiefgarage", "einstellhalle",
	"ladestation", "e-auto", "ev charging",
	"pet", "pets", "dog", "cat", "hund", "hunde", "haustier", "katze",
	"ski rental", "skiverleih", "skimiete", "bike", "velo", "schlitten", "sledge",
	"shuttle", "membership", "pay-tv", "telefon", "phone",
	"seminar", "seminarraum", "sitzungszimmer", "conference", "meeting room", "saalmiete", "souvenir", "postkarte", "postcard")
_ALCOHOL = ("beer", "bier", "wine", "wein", "prosecco", "champagne", "champagner", "spirits",
            "schnaps", "liqueur", "likör", "cocktail", "aperol", "whisky", "gin")
# the stay itself, and its cleaning and linen, billed apart
_LODGING = ("extra bed", "zusatzbett", "beistellbett", "baby cot", "cot", "kinderbett",
            "babybett", "early check-in", "late check-out", "late checkout", "frühe anreise",
            "späte abreise", "final cleaning", "endreinigung", "zimmerreinigung", "bettwäsche")
_LODGING_TYPES = ("Early Check-in", "Late Checkout", "Extra Guests", "Cleaning Fee")
# true damages and penalties: nothing is supplied for them (MWSTG 18 II i)
# (a reminder fee is not one: ESTV, MWST-Info 04, 3.8.2.3)
_DAMAGES = ("smoking penalty", "smoking fee", "rauchgebühr",
            "damage", "damaged", "broken", "lost key", "schaden", "beschädigt", "beschädigung",
            "zerbrochen", "schlüsselverlust", "schlüssel verloren", "annullation", "annullierung",
            "annullationskosten", "stornogebühr", "cancellation fee", "no-show", "no show")
# services with a known rate: one posted without any rate is not untaxed
_SERVICES = ("Food & Beverage", "Minibar", "Laundry", "Spa", "Taxi", "Telephone",
             "Meal Plan", "Pet Charge")


def calculate_room_tax(property, room_type_doc, nightly_rate) -> Decimal:
	"""The special rate on the stay, unless the room type names another."""
	v = room_type_doc.get("tax_percent") if room_type_doc else None
	return Decimal(str(v)) if v else ACCOMMODATION_VAT


def fnb_tax_rate(property) -> float:
	return float(STANDARD_VAT)


def services_tax_rate(property) -> float:
	return float(STANDARD_VAT)


def meal_plan_tax_rate(property, code) -> float:
	"""Bed and breakfast (CP) follows the stay it belongs to; a plan with
	dinner or lunch is a restaurant supply."""
	return float(ACCOMMODATION_VAT if code == "CP" else STANDARD_VAT)


def pet_tax_rate(property) -> float:
	"""A pet charged for is an ordinary service: only one that stays free with
	every room is part of the lodging (MBI 08, 6.1.3)."""
	return float(STANDARD_VAT)


def _has(text: str, words) -> bool:
	return any(re.search(rf"(?<!\w){re.escape(w)}", text) for w in words)


def _says(text: str, words) -> bool:
	"""As _has, for words that also begin others ("cot", "gin", "pet")."""
	return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text) for w in words)


def charge_tax_rate(property, charge_type, description, is_alcohol, provided,
                    has_stay=False) -> float | None:
	"""The rate of a charge posted at the desk, or None to leave it as given.
	Breakfast is 3.8% only for a guest who sleeps here; a walk-in's is 8.1%.
	Where the law fixes the rate it wins over the one picked."""
	text = f"{charge_type or ''} {description or ''}".lower()
	if charge_type == "Stolen / Damaged Items" or _says(text, _DAMAGES):
		return 0.0
	if charge_type in _LODGING_TYPES or (charge_type == "Room" and not provided):
		return float(ACCOMMODATION_VAT)
	if charge_type in ("Misc", "", None) and _says(text, _LODGING):
		return float(ACCOMMODATION_VAT)
	# a takeaway beer is not food; a breakfast with a glass of prosecco is breakfast
	if is_alcohol or (_says(text, _ALCOHOL) and not _has(text, _BREAKFAST)):
		return float(STANDARD_VAT)
	if _has(text, _LEVIES):
		return 0.0
	if _has(text, _VOUCHERS) and charge_type not in _SERVICES \
			and not _has(text, _FOOD + _BREAKFAST + _REDUCED + _SERVICE_WORDS):
		return 0.0
	if _has(text, _REDUCED):
		return float(REDUCED_VAT)
	if _has(text, _BREAKFAST) and "room service" not in text:
		return float(ACCOMMODATION_VAT if has_stay else STANDARD_VAT)
	if _has(text, _FOOD) or charge_type in _SERVICES or _says(text, _SERVICE_WORDS):
		return float(STANDARD_VAT)
	return None


def tax_rate_options(property) -> list:
	return [0, 2.6, 3.8, 8.1]


def tax_label() -> str:
	lang = (frappe.local.lang or "").split("-")[0].lower()
	return _TAX_NAMES.get(lang, "MWST")


def validate_tax_id(value: str) -> str:
	"""A UID as the register writes it, `CHE-123.456.789 MWST`. Refused when
	it is not one, its check digit (modulus 11) included."""
	raw = re.sub(r"[\s.\-]", "", value or "").upper()
	m = _UID.fullmatch(raw)
	digits = m.group(1) if m else ""
	check = (11 - sum(int(d) * w for d, w in zip(digits, _UID_WEIGHTS, strict=False)) % 11) % 11
	if not m or check != int(digits[8]):
		frappe.throw(_("{0} is not a valid Swiss UID. It looks like CHE-123.456.788 MWST.")
		             .format(value))
	return f"CHE-{digits[:3]}.{digits[3:6]}.{digits[6:]} {m.group(2) or 'MWST'}"


def cash_rounded(amount) -> Decimal:
	"""What is paid in cash for `amount`: to the nearest 0.05, the smallest
	coin. Only for settling in cash - bill lines, card and bank payments keep
	their centimes."""
	step = Decimal("0.05")
	steps = (Decimal(str(amount)) / step).quantize(Decimal(1), rounding=ROUND_HALF_UP)
	return (steps * step).quantize(Decimal("0.01"))


def invoice_context(prop_doc) -> dict:
	return {
		"tax_label": tax_label(),
		"tax_id_label": "UID / MWST-Nr.",
		"service_code": None,
		"sac": None,
		"place_of_supply": prop_doc.get("city") or prop_doc.get("state"),
		"split": [("mwst", Decimal("1"))],
		"footer": "Kurtaxe is collected for the municipality and carries no MWST. / "
		          "Die Kurtaxe wird für die Gemeinde erhoben und unterliegt nicht der MWST.",
	}


def locale(prop_doc) -> dict:
	return {
		# with its space: amounts read "CHF 250.00"
		"currency_symbol": "CHF ",
		"locale": "de-CH",
		"currency": prop_doc.get("currency") or DEFAULT_CURRENCY,
		"tax_label": tax_label(),
		"tax_id_label": "UID / MWST-Nr.",
		"tax_rates": tax_rate_options(prop_doc.get("name")),
	}
