"""Operator allotments: rooms a group rate table keeps free for one tour
operator on every night of a period, and gives back by itself.

A row of Group Contract Allotment says how many rooms a night, on which nights
and how many days before the night the unused ones are released. Nothing is
stored per night, so no job has to run for a room to come back on sale: a
night is held while it is `release_days` or more away, and is not from then on.

What is held on a night is the agreed number less what the operator has taken
(its groups' rooms, named or still blocked), and never more than is free. When
what is left is smaller than the smallest group the operator books
(`min_rooms`), it can't be used and goes on sale at once. The cheapest rooms
are held first, so the best ones stay on sale.

kamra.group_blocks adds these rooms to the group blocks, so the desk, the
booking page, the channels and the double-booking guard all see the same.
The operator's own groups book against them."""

import frappe
from frappe.utils import add_days, cint, getdate, nowdate

ROW_FIELDS = ("start_date", "end_date", "days_of_week", "rooms", "release_days", "min_rooms")


def _rows(property: str, first, last) -> list:
	"""The allotment rows in force between two nights, oldest table first."""
	return frappe.db.sql(
		"""SELECT a.parent, a.start_date, a.end_date, a.days_of_week, a.rooms,
		          a.release_days, a.min_rooms
		   FROM `tabGroup Contract Allotment` a
		   JOIN `tabGroup Contract` c ON c.name = a.parent
		   WHERE c.property = %s AND c.disabled = 0 AND a.rooms > 0
		     AND a.start_date <= %s AND a.end_date >= %s
		   ORDER BY c.creation, a.idx""", (property, str(last), str(first)), as_dict=True)


def _covers(row, night) -> bool:
	from kamra.group_contracts import DAYS, row_days
	days = row_days(row.days_of_week)
	return getdate(row.start_date) <= night <= getdate(row.end_date) \
		and (not days or DAYS[night.weekday()] in days)


def _taken_and_free(property: str, nights: list, types: list, for_update: bool):
	"""({contract: {night: rooms its groups have}}, {room type: {night: rooms
	free}}), from one read of the stays and group blocks of the range."""
	from kamra.group_blocks import _holding_groups, left_by_night, stay_covers
	from kamra.kamra.doctype.reservation.reservation import countable_rooms, rooms_out_of_sale
	from kamra.reservation_state import LIVE_STATUSES

	first, after = nights[0], getdate(add_days(nights[-1], 1))
	lock = " FOR UPDATE" if for_update else ""
	stays = frappe.db.sql(  # nosemgrep: frappe-sql-format-injection -- `lock` is one of two constants
		f"""SELECT room_type, group_booking, group_contract, status,
		           check_in_date, check_out_date
		    FROM `tabReservation`
		    WHERE property = %(p)s AND status IN %(s)s
		      AND check_in_date < %(b)s AND check_out_date >= %(a)s{lock}""",
		{"p": property, "s": (*LIVE_STATUSES, "Checked Out"), "a": str(first), "b": str(after)},
		as_dict=True)
	groups = _holding_groups(property, first, after)
	names = {s.group_booking for s in stays if s.group_booking} | {g.name for g in groups}
	contract_of = dict(frappe.get_all("Group Booking", filters={"name": ("in", list(names))},
	                                  fields=["name", "contract"], as_list=True)) if names else {}
	keys = [str(n) for n in nights]
	free = {}
	for rt in types:
		out = rooms_out_of_sale(rt, keys)
		total = countable_rooms(property, rt)
		free[rt] = {k: total - out[k] for k in keys}
	taken: dict[str, dict[str, int]] = {}

	def take(contract, room_type, key, n):
		if contract:
			by_night = taken.setdefault(contract, {})
			by_night[key] = by_night.get(key, 0) + n
		if room_type in free:
			free[room_type][key] -= n

	for s in stays:
		contract = s.group_contract or contract_of.get(s.group_booking)
		for night, key in zip(nights, keys, strict=True):
			if stay_covers(s, night):
				# a stay that has left gives its room back, but was the operator's
				take(contract, s.room_type if s.status != "Checked Out" else None, key, 1)
	if groups:
		blocks = frappe.get_all("Group Room Block", filters={
			"parent": ("in", [g.name for g in groups])},
			fields=["parent", "room_type", "rooms_blocked", "nightly_counts"])
		by_group = {g.name: g for g in groups}
		for b in blocks:
			g = by_group[b.parent]
			own = [s for s in stays if s.group_booking == g.name and s.room_type == b.room_type]
			for key, n in left_by_night(b, g, own).items():
				if key in keys and n:
					take(contract_of.get(g.name), b.room_type, key, n)
	return taken, free


def held(property: str, nights: list, for_group: str | None = None,
         for_contract: str | None = None, for_update: bool = False) -> dict[str, dict[str, int]]:
	"""{room type: {night: rooms held for operators}}. The table a booking is
	made on (`for_contract`, or its group's) holds nothing against it."""
	if not nights:
		return {}
	nights = sorted({getdate(n) for n in nights})
	rows = _rows(property, nights[0], nights[-1])
	if rows and for_group and not for_contract:
		for_contract = frappe.db.get_value("Group Booking", for_group, "contract")
	today = getdate(nowdate())
	by_night: dict = {}
	for n in nights:
		mine = [r for r in rows if r.parent != for_contract and _covers(r, n)
		        and (n - today).days >= cint(r.release_days)]
		if mine:
			by_night[n] = mine
	if not by_night:
		return {}

	from kamra.kamra.doctype.reservation.reservation import uses_member_rooms
	types = [rt for rt in frappe.get_all(
		"Room Type", filters={"property": property, "disabled": 0},
		pluck="name", order_by="base_price asc, name asc") if not uses_member_rooms(property, rt)]
	taken, free = _taken_and_free(property, list(by_night), types, for_update)
	out: dict[str, dict[str, int]] = {}
	for night, mine in by_night.items():
		key = str(night)
		for r in mine:
			need = cint(r.rooms) - taken.get(r.parent, {}).get(key, 0)
			need = min(need, sum(max(0, free[rt][key]) for rt in types))
			if need <= 0 or need < cint(r.min_rooms):
				continue
			for rt in types:
				n = min(need, max(0, free[rt][key]))
				if n:
					free[rt][key] -= n
					need -= n
					by_type = out.setdefault(rt, {})
					by_type[key] = by_type.get(key, 0) + n
	return out


def first_held(row) -> str | None:
	"""The first night the row still holds rooms for, None once all of its
	nights are released."""
	night = max(getdate(row.start_date), getdate(add_days(nowdate(), cint(row.release_days))))
	while night <= getdate(row.end_date):
		if _covers(row, night):
			return str(night)
		night = getdate(add_days(night, 1))
	return None


def release_due() -> list[dict]:
	"""Scheduler (every 15 min, acts once a day): the nights that came inside
	their release period since the last run are on sale already; tell the
	channels, which only hear about changes, and write it down."""
	from kamra.channel_manager import enqueue_property_push
	from kamra.savings import log_action
	today = getdate(nowdate())
	out = []
	for name in set(frappe.get_all("Group Contract Allotment", pluck="parent")):
		sp = f"alr_{frappe.generate_hash(length=8)}"
		frappe.db.savepoint(sp)
		try:
			doc = frappe.get_doc("Group Contract", name)
			last = getdate(doc.allotment_checked_on) if doc.allotment_checked_on else today
			if doc.disabled or (doc.allotment_checked_on and last >= today):
				continue
			nights = sorted({n for r in doc.allotments for i in range(min((today - last).days, 400))
			                 for n in [getdate(add_days(last, cint(r.release_days) + i))]
			                 if n >= today and _covers(r, n)})
			frappe.db.set_value("Group Contract", name, "allotment_checked_on", today,
			                    update_modified=False)
			if not nights:
				continue
			log_action("allotment_release", "Group Contract", name, doc.property,
			           rationale=(f"{doc.contract_name}: unused rooms back on sale for "
			                      + (str(nights[0]) if len(nights) == 1
			                         else f"{len(nights)} nights, {nights[0]} to {nights[-1]}")),
			           channel=None)
			enqueue_property_push(doc.property)
			out.append({"contract": name, "nights": [str(n) for n in nights]})
		except Exception:
			frappe.db.rollback(save_point=sp)
			frappe.log_error(title=f"Allotment release failed: {name}")
	return out
