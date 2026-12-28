"""Group rate tables: the fixed prices agreed with a tour operator or company.

A Group Contract lists, per period and weekday, what a room costs for one
night by how it is used (double, single, triple, a double for one guest), and
what the agreed meals cost per guest. A group booked on it is billed exactly
those prices. Nothing that moves private prices touches them: no season, no
busy-house premium, no long-stay, early-bird, voucher or rate plan, and no
minimum stay or closed date.

A night the table has no price for is refused, never sold at the private
price. Prices are read like any price the desk types: with tax inside when the
property's rates include tax. Children sleep free in the room; a child's meal
has its own price.

The booking locks its nights (Reservation Night Rate), so changing the table
later leaves booked rooms alone until their dates or guests change."""

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate

from kamra.authz import require_perm

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PRICES = ("double", "single", "triple", "double_for_one")
DOUBLE_FOR_ONE, FREE = "Double for one", "Free"
USES = ("", DOUBLE_FOR_ONE, FREE)
_LIVE = ("Confirmed", "Checked In", "Checked Out")


def row_days(value) -> set[str]:
	return {d for d in (x.strip().lower()[:3] for x in (value or "").split(",")) if d in DAYS}


def _contract(name: str):
	return frappe.get_cached_doc("Group Contract", name)


def _row_for(contract, night):
	night = getdate(night)
	for r in contract.rates:
		days = row_days(r.days_of_week)
		if getdate(r.start_date) <= night <= getdate(r.end_date) \
				and (not days or DAYS[night.weekday()] in days):
			return r
	return None


def price_field(adults, use: str | None) -> str | None:
	"""The column a room is priced from; None for a free room. "Double for
	one" and "Free" hold only while one adult has the room, so a room that
	turns out to have two guests is never billed as one."""
	adults = cint(adults) or 1
	if adults == 1:
		if use == FREE:
			return None
		return "double_for_one" if use == DOUBLE_FOR_ONE else "single"
	if adults > 3:
		frappe.throw(_("A group rate table has prices for up to three adults in a room."))
	return "double" if adults == 2 else "triple"


def night_prices(contract: str, check_in_date, check_out_date, adults,
                 use: str | None = None) -> dict[str, Decimal]:
	"""{night: price as agreed} for one room; refuses a night with no price."""
	doc = _contract(contract)
	field = price_field(adults, use)
	out = {}
	for i in range(max(date_diff(check_out_date, check_in_date), 1)):
		night = str(getdate(add_days(check_in_date, i)))
		row = _row_for(doc, night)
		if not row or (field and flt(row.get(field)) <= 0):
			what = _(doc.meta.get_label("rates")) if not field else \
				_(frappe.get_meta("Group Contract Rate").get_label(field))
			frappe.throw(_("{0} has no price for {1} on {2}. Add it to the group rate table.").format(
				doc.contract_name, what, frappe.format(night, "Date")))
		out[night] = Decimal(str(row.get(field))) if field else Decimal(0)
	return out


def meal_row(contract: str, label: str | None):
	wanted = (label or "").strip().lower()
	return next((m for m in _contract(contract).meals if m.label.lower() == wanted), None) \
		if wanted else None


def meal_prices(contract: str, label: str | None, meal_plan: str | None, plan,
                adults, use: str | None = None) -> dict:
	"""The meal plan with the contract's prices in it. A plan the contract
	doesn't name (the desk added lunch, say) keeps its own price."""
	out = {"code": plan.get("code"), "price_per_adult": plan.get("price_per_adult"),
	       "price_per_child": plan.get("price_per_child")}
	doc, row = _contract(contract), meal_row(contract, label)
	if row and row.meal_plan == meal_plan:
		free = use == FREE and (cint(adults) or 1) == 1
		out["price_per_adult"] = 0 if free else flt(row.price_per_adult)
		out["price_per_child"] = flt(row.price_per_child)
	elif meal_plan == doc.included_meal_plan:
		out["price_per_adult"] = out["price_per_child"] = 0
	return out


def contract_for(property: str, company: str | None, check_in_date, check_out_date) -> str | None:
	"""The company's rate table for these dates. A company that has tables but
	none for these nights is refused: the private price would be wrong."""
	if not company:
		return None
	names = frappe.get_all("Group Contract", filters={
		"property": property, "company": company, "disabled": 0},
		pluck="name", order_by="creation desc")
	nights = [add_days(check_in_date, i)
	          for i in range(max(date_diff(check_out_date, check_in_date), 1))]
	missing = None
	for name in names:
		gap = next((n for n in nights if not _row_for(_contract(name), n)), None)
		if gap is None:
			return name
		missing = missing or gap
	if names:
		frappe.throw(_("{0} has a group rate table, but no price for {1}. Add the period, or choose to book without the table.").format(
			company, frappe.format(missing, "Date")))
	return None


def check_group(gb):
	"""Group Booking.validate: a contract that fits the group."""
	if not gb.get("contract"):
		gb.contract_meal = None
		return
	doc = _contract(gb.contract)
	if doc.property != gb.property:
		frappe.throw(_("The group rate table belongs to another property."))
	changed = gb.is_new() or gb.has_value_changed("contract")
	if changed and cint(doc.disabled):
		frappe.throw(_("The group rate table {0} is disabled.").format(doc.contract_name))
	if changed and doc.company and doc.company != gb.company:
		frappe.throw(_("The group rate table {0} is for {1}.").format(doc.contract_name, doc.company))
	if any(flt(b.block_rate) > 0 for b in gb.blocks):
		frappe.throw(_("A group has either a rate table or its own group rates, not both."))
	if gb.get("contract_meal"):
		row = meal_row(gb.contract, gb.contract_meal)
		if row:
			gb.contract_meal = row.label
		elif changed or gb.has_value_changed("contract_meal"):
			frappe.throw(_("{0} is not a meal of the group rate table.").format(gb.contract_meal))


def take_from_group(res):
	"""A new room of a group on a rate table is priced from it. A room with a
	price of its own (an OTA's total, a typed night) keeps that."""
	if not res.is_new() or not res.get("group_booking") or res.get("group_contract") \
			or not cint(res.get("auto_price")) or flt(res.get("agreed_rate")) > 0:
		return
	gb = frappe.db.get_value("Group Booking", res.group_booking,
	                         ["contract", "contract_meal"], as_dict=True)
	if gb and gb.contract:
		put_on_contract(res, gb.contract, gb.contract_meal, keep_plan=bool(res.meal_plan))


def put_on_contract(res, contract: str, meal: str | None, keep_plan: bool = False):
	res.group_contract = contract
	res.agreed_rate = 0
	row = meal_row(contract, meal)
	res.contract_meal = row.label if row else None
	if not keep_plan:
		res.meal_plan = row.meal_plan if row else _contract(contract).included_meal_plan


def quote_input(res) -> dict | None:
	"""What quote() needs to price the room from its table."""
	if not res.get("group_contract"):
		return None
	return {"name": res.group_contract, "use": res.get("contract_use") or "",
	        "meal": res.get("contract_meal") or ""}


# -- free places ----------------------------------------------------------

def _rooms(group: str) -> list:
	return frappe.get_all("Reservation", filters={
		"group_booking": group, "status": ("in", _LIVE), "group_contract": ("is", "set")},
		fields=["name", "adults", "contract_use", "status", "guest_name"],
		order_by="creation asc, name asc")


def _is_free(r) -> bool:
	return r.contract_use == FREE and cint(r.adults) == 1


def free_places(group: str, contract: str | None = None, rooms: list | None = None) -> dict:
	"""How many free singles the group has earned and how many it has. The
	free guests don't count toward the guests who pay: with one free per 20,
	21 guests give one and 20 give none."""
	contract = contract or frappe.db.get_value("Group Booking", group, "contract")
	every = cint(_contract(contract).free_place_every) if contract else 0
	rooms = _rooms(group) if rooms is None else rooms
	guests = sum(cint(r.adults) for r in rooms)
	return {"every": every, "guests": guests,
	        "earned": guests // (every + 1) if every else 0,
	        "given": sum(1 for r in rooms if _is_free(r))}


def apply_free_places(group: str) -> dict:
	"""Give the group the free singles it has earned: rooms already free keep
	theirs, then single rooms in the order they were booked. Rooms already
	arrived are left as they are."""
	rooms = _rooms(group)
	state = free_places(group, rooms=rooms)
	extra = state["given"] - state["earned"]
	open_rooms = [r for r in rooms if r.status == "Confirmed" and cint(r.adults) == 1]
	if extra > 0:
		change = [(r.name, "") for r in reversed([r for r in open_rooms if _is_free(r)])][:extra]
	else:
		singles = [r for r in open_rooms if not r.contract_use]
		change = [(r.name, FREE) for r in singles][:-extra or 0] if extra else []
	for name, use in change:
		_set_use(name, use)
	return {**free_places(group), "changed": [n for n, _u in change]}


def _set_use(reservation: str, use: str):
	doc = frappe.get_doc("Reservation", reservation)
	doc.contract_use = use
	doc.save(ignore_permissions=True)


# -- endpoints ------------------------------------------------------------

def _as_dict(doc) -> dict:
	return {
		"name": doc.name, "contract_name": doc.contract_name, "company": doc.company,
		"disabled": cint(doc.disabled), "included_meal_plan": doc.included_meal_plan,
		"free_place_every": cint(doc.free_place_every), "terms": doc.terms or "",
		"rates": [{"start_date": str(r.start_date), "end_date": str(r.end_date),
		           "days_of_week": r.days_of_week or "", **{f: flt(r.get(f)) for f in PRICES}}
		          for r in doc.rates],
		"meals": [{"label": m.label, "meal_plan": m.meal_plan,
		           "price_per_adult": flt(m.price_per_adult),
		           "price_per_child": flt(m.price_per_child)} for m in doc.meals],
	}


@frappe.whitelist()
@require_perm("Group Contract", "read")
def group_contracts(property: str, company: str | None = None):
	"""The property's group rate tables with their prices, newest first."""
	filters = {"property": property}
	if company:
		filters["company"] = company
	return {
		"contracts": [_as_dict(frappe.get_doc("Group Contract", n)) for n in frappe.get_all(
			"Group Contract", filters=filters, pluck="name", order_by="disabled asc, creation desc")],
		"meal_plans": frappe.get_all("Meal Plan", filters={"property": property, "disabled": 0},
		                             fields=["name", "label", "code"], order_by="code asc"),
		"companies": frappe.get_all("Corporate Account", filters={"disabled": 0},
		                            fields=["name", "company_name"], order_by="company_name asc"),
		"can_edit": bool(frappe.has_permission("Group Contract", "write")),
	}


@frappe.whitelist(methods=["POST"])
@require_perm("Group Contract", "write", scope={"name": "Group Contract"})
def save_group_contract(property: str, contract, name: str | None = None):
	"""Create or replace a group rate table. `contract` is the whole table as
	group_contracts returns it. Rooms already booked keep their prices."""
	data = frappe.parse_json(contract) if isinstance(contract, str) else contract
	if name:
		doc = frappe.get_doc("Group Contract", name)
		if doc.property != property:
			frappe.throw(_("The group rate table belongs to another property."), frappe.PermissionError)
	else:
		doc = frappe.new_doc("Group Contract")
		doc.property = property
	for f in ("contract_name", "company", "included_meal_plan", "terms"):
		doc.set(f, (data.get(f) or "").strip() or None)
	doc.disabled = cint(data.get("disabled"))
	doc.free_place_every = cint(data.get("free_place_every"))
	doc.set("rates", [{f: r.get(f) or None for f in ("start_date", "end_date", "days_of_week", *PRICES)}
	                  for r in data.get("rates") or []])
	doc.set("meals", [{f: m.get(f) or None for f in (
		"label", "meal_plan", "price_per_adult", "price_per_child")} for m in data.get("meals") or []])
	doc.save()
	from kamra.savings import log_action
	log_action("group_contract_saved", "Group Contract", doc.name, property,
	           rationale=f"{doc.contract_name}: {len(doc.rates)} price rows by {frappe.session.user}")
	return _as_dict(doc)


@frappe.whitelist(methods=["POST"])
@require_perm("Group Contract", "delete", scope={"name": "Group Contract"})
def delete_group_contract(name: str):
	"""Delete a rate table no group is booked on."""
	frappe.delete_doc("Group Contract", name)
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
@require_perm("Group Booking", "manage_group", scope={"group_booking": "Group Booking"})
def set_free_places(group_booking: str):
	"""Match the group's free singles to what its rate table gives for the
	guests now booked."""
	return apply_free_places(group_booking)


@frappe.whitelist(methods=["POST"])
@require_perm("Group Booking", "manage_group", scope={"reservation": "Reservation"})
def set_room_use(reservation: str, use: str = ""):
	"""How one room of a rate-table group is priced: "" by its guests, "Double
	for one", or "Free". More free rooms than the table gives need the right
	to set rates."""
	from kamra.api import _can_set_rate
	if use not in USES:
		frappe.throw(_("Room use must be one of: {0}").format(", ".join(u or "-" for u in USES)))
	res = frappe.get_doc("Reservation", reservation)
	if not res.get("group_contract"):
		frappe.throw(_("This room is not priced from a group rate table."))
	if res.status not in ("Confirmed", "Checked In"):
		frappe.throw(_("Only a room still to stay can change."))
	if use and cint(res.adults) != 1:
		frappe.throw(_("{0} is for a room with one adult.").format(_(use)))
	if use == FREE and res.contract_use != FREE and not _can_set_rate():
		state = free_places(res.group_booking)
		if state["given"] >= state["earned"]:
			frappe.throw(_("The group has no free place left. A Revenue Manager or Hotel Admin can give one more."),
			             frappe.PermissionError)
	_set_use(res.name, use)
	return {"reservation": res.name, "use": use,
	        "amount": flt(frappe.db.get_value("Reservation", res.name, "amount_after_tax"))}


@frappe.whitelist(methods=["POST"])
@require_perm("Group Booking", "manage_group", scope={"group_booking": "Group Booking"})
def set_group_contract(group_booking: str, contract: str | None = None,
                       contract_meal: str | None = None):
	"""Put an existing group on a rate table (or change its meal) and price its
	rooms still to arrive from it. All rooms change, or none."""
	from kamra.api import _can_set_rate
	if not _can_set_rate():
		frappe.throw(_("Only a Revenue Manager or Hotel Admin can change a group rate."),
		             frappe.PermissionError)
	gb = frappe.get_doc("Group Booking", group_booking)
	gb.contract, gb.contract_meal = contract or None, contract_meal or None
	if not contract:
		if _rooms(gb.name):
			frappe.throw(_("Rooms are already booked on the rate table. Choose another table instead."))
		gb.flags.no_contract = True
	gb.save(ignore_permissions=True)
	changed = []
	for name in frappe.get_all("Reservation", filters={
			"group_booking": gb.name, "status": "Confirmed", "auto_price": 1},
			pluck="name", order_by="creation asc") if contract else []:
		res = frappe.get_doc("Reservation", name)
		put_on_contract(res, gb.contract, gb.contract_meal)
		res.rate_plan = res.voucher = None
		res.save(ignore_permissions=True)
		changed.append(name)
	return {"group_booking": gb.name, "changed": changed,
	        "free_places": apply_free_places(gb.name) if contract else None}
