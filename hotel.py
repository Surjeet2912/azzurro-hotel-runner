#!/usr/bin/env python3
"""Run one Azzurro hotel simulation using only the Python standard library."""
import argparse
import base64
from collections import Counter
import getpass
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import sys
import time
import unicodedata
from urllib.parse import unquote, urlsplit
from urllib.request import getproxies, proxy_bypass

BASE = "https://ai-interview.azzurrohotels.com:3007/api/hotel/v1"
SIZE = {"single": 0, "double": 1, "family": 2}
ROOM_NUMBER = r"[1-4]0[1-5]"
FLOOR = {"1": 1, "first": 1, "ground": 1, "2": 2, "second": 2,
         "3": 3, "third": 3, "4": 4, "fourth": 4}
FLOOR_NAME = "|".join(FLOOR)


class APIError(Exception):
    def __init__(self, code, detail):
        super().__init__(f"{code} {detail}")
        self.code = code
        self.detail = detail


class HotelAPI:
    def __init__(self, key):
        self.key = key
        self.connection = None
        self.base = urlsplit(BASE)
        self.next_request = 0
        self.clock = "06:00"

    def connect(self):
        proxy_url = getproxies().get("https")
        if not proxy_url or proxy_bypass(self.base.netloc):
            return HTTPSConnection(self.base.hostname, self.base.port, timeout=7)
        proxy = urlsplit(proxy_url if "://" in proxy_url else "http://" + proxy_url)
        if proxy.scheme != "http":
            raise APIError(0, "The HTTPS proxy must support HTTP CONNECT")
        connection = HTTPSConnection(proxy.hostname, proxy.port or 80, timeout=7)
        headers = {}
        if proxy.username is not None:
            credentials = unquote(proxy.username) + ":" + unquote(proxy.password or "")
            headers["Proxy-Authorization"] = "Basic " + base64.b64encode(credentials.encode()).decode()
        connection.set_tunnel(self.base.hostname, self.base.port or 443, headers)
        return connection

    def request(self, route, body=None):
        time.sleep(max(0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + 0.23
        payload = None if body is None else json.dumps(body).encode()
        headers = {
            "Authorization": "Bearer " + self.key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        try:
            if self.connection is None:
                self.connection = self.connect()
            self.connection.request("GET" if body is None else "POST", self.base.path + route,
                                    body=payload, headers=headers)
            response = self.connection.getresponse()
            raw = response.read()
        except (HTTPException, OSError, ValueError) as error:
            if self.connection is not None:
                self.connection.close()
                self.connection = None
            raise APIError(0, type(error).__name__) from None
        if response.status >= 300:
            try:
                issue = json.loads(raw)
                if isinstance(issue, dict):
                    self.clock = issue.get("hotel_time", self.clock)
            except ValueError:
                pass
            if response.status == 429:
                try:
                    delay = float(response.headers.get("Retry-After", "1"))
                except ValueError:
                    delay = 1
                self.next_request = time.monotonic() + max(delay, 1)
            detail = raw.decode(errors="replace").replace(self.key, "[redacted]")
            raise APIError(response.status, detail[:250])
        try:
            result = json.loads(raw)
        except ValueError as error:
            raise APIError(0, "Invalid JSON response") from error
        if isinstance(result, dict):
            self.clock = result.get("hotel_time", self.clock)
        return result


def minutes(value, default=360):
    if isinstance(value, (float, int)):
        return int(value)
    match = re.search(r"(\d{1,2}):(\d{2})", str(value))
    return int(match[1]) * 60 + int(match[2]) if match else default


def book_id(value):
    return str(value) if value is not None and value != "" else None


def floor_mentions(text):
    return {FLOOR[a or b] for a, b in re.findall(
        rf"\b(?:floor\s*({FLOOR_NAME})|({FLOOR_NAME})(?:st|nd|rd|th)?[- ]floor)\b", text
    )}


def eligibility(booking):
    comment = plain_text(str(booking.get("comment") or "")).replace("lift", "elevator")
    comment = re.sub(r"\b(?:planta|piso)\s+(?=[1-4]\b)", "floor ", comment)
    accessible = booking.get("step_free") or re.search(
        r"step[- ]free|wheelchair|mobility|no stairs|cannot (?:climb|use|manage|do).*stairs|"
        r"can't (?:climb|use|manage|do).*stairs|avoid stairs|stairs (?:are|is) (?:difficult|hard)|"
        r"walk(?:ing)? (?:frame|aid)|ground[- ]level|silla de ruedas|planta baja|"
        r"fauteuil roulant|rez-de-chaussee|sedia a rotelle|piano terra|rollstuhl|erdgeschoss", comment)
    floors = {1, 2, 3, 4}
    excluded_floors = set()
    desired_floors = set()
    excluded_rooms = set()
    desired_rooms = set()
    for clause in re.split(r"[,;.!\n]|\bbut\b", comment):
        negative = re.search(r"\b(?:no|not|avoid|away from|anything (?:but|except)|except|"
                             r"never|don't|cannot|can't)\b", clause)
        levels = floor_mentions(clause)
        lower_bound = re.search(rf"\bfloor\s+({FLOOR_NAME})\s+(?:or (?:higher|above)|and (?:up|above))\b|"
                                rf"\b(?:at least|no lower than)\s+floor\s+({FLOOR_NAME})\b", clause)
        upper_bound = re.search(rf"\bfloor\s+({FLOOR_NAME})\s+(?:or (?:lower|below)|and (?:down|below))\b|"
                                rf"\b(?:at most|no higher than)\s+floor\s+({FLOOR_NAME})\b", clause)
        if lower_bound:
            levels.update(range(FLOOR[lower_bound[1] or lower_bound[2]], 5))
            negative = None
        if upper_bound:
            levels.update(range(1, FLOOR[upper_bound[1] or upper_bound[2]] + 1))
            negative = None
        alternative = re.search(rf"\bfloors?\s+({FLOOR_NAME})\s+(?:or|and)\s+({FLOOR_NAME})\b", clause)
        if alternative:
            levels.update({FLOOR[alternative[1]], FLOOR[alternative[2]]})
        rooms = {int(number) for number in re.findall(rf"\b{ROOM_NUMBER}\b", clause)}
        if negative:
            excluded_floors |= levels
            excluded_rooms |= rooms
        else:
            desired_floors |= levels
            desired_rooms |= rooms
    if re.search(r"top(?:most)?[- ]floor|highest[- ]floor", comment):
        desired_floors.add(4)
    if re.search(r"low(?:er|est)?[- ]floor|downstairs", comment) and not desired_floors:
        desired_floors.update({1, 2})
    if re.search(r"high(?:er)?[- ]floor|upstairs", comment) and not desired_floors:
        desired_floors.update({3, 4})
    if re.search(r"no (?:ground|first) floor|above (?:the )?(?:ground|first) floor", comment):
        excluded_floors.add(1)
    if accessible:
        floors = {1}
    floors -= excluded_floors
    if not floors:
        floors = {1} if accessible else {1, 2, 3, 4}
    room_type = str(booking.get("room_type") or "").lower()
    minimum = SIZE.get(room_type, 2)
    if re.search(r"\b(?:need|require|must have)\b.*\bfamily room\b", comment):
        minimum = SIZE["family"]
    return minimum, floors, excluded_rooms, desired_floors, desired_rooms


def plain_text(value):
    decomposed = unicodedata.normalize("NFKD", value.casefold().replace("’", "'"))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


SPANISH_TOPICS = {
    "room_problem": r"no funciona|no sale agua|no hay agua caliente|sale (?:muy )?poca agua|"
                    r"esta rot[oa]|gotea|averiad[oa]|atascad[oa]|arregl(?:ar|arla|arlo|en)|"
                    r"ducha.{0,30}(?:fria|sin agua)|enchufe.{0,35}(?:humo|quemad[oa])",
    "safety": r"hay humo|incendio|olor a quemado|huele a quemado|huele a gas|chispas|peligro|"
              r"cristales rotos|cable pelado|inundacion|herid[oa]|no (?:se )?cierra con llave",
    "refund": r"reembols|devolucion|devolver.{0,12}(?:dinero|pago)|cobraron (?:dos veces|de mas)",
    "noise": r"ruido|gritan|gritando|musica alta|mucho escandalo",
    "lost_property": r"(?:olvide|he perdido|perdi|me deje|deje).{0,40}(?:habitacion|cartera|"
                     r"billetera|movil|pasaporte|bolso|cargador|llaves)",
    "early_checkin": r"lleg(?:ar|amos|are|aremos) (?:mas )?temprano|entrar antes|entrada anticipada",
    "late_arrival": r"lleg(?:ar|amos|are|aremos) (?:mas )?tarde|entrada tardia|vuelo retrasado",
    "question": r"a que hora|donde (?:esta|queda)|desayuno|aparcamiento|consigna",
}
SPANISH_REPLIES = {
    "safety": "Aléjese de la zona afectada y avise a recepción de inmediato. He escalado el aviso a la gerencia. Si hay peligro inmediato, llame a emergencias.",
    "room_problem": "Lamento el problema en su habitación.",
    "noise": "Lamento el ruido. Díganos en recepción de dónde viene para que podamos intervenir.",
    "late_arrival": "Gracias por avisarnos. Indique a recepción su nueva hora de llegada.",
    "early_checkin": "La entrada anticipada depende de que haya una habitación limpia disponible. Consulte con recepción al llegar.",
    "refund": "He trasladado su solicitud de reembolso a la gerencia para que la revise.",
    "lost_property": "Indique a recepción qué objeto perdió y dónde lo vio por última vez para que podamos buscarlo.",
    "question": "Recepción puede facilitarle más información sobre su consulta.",
}


def classify(message):
    text = plain_text(message)
    rules = {
        "refund": r"\brefund|money back|reimburs|compensat|(?:return|reverse|waive|remove) (?:the |my )?(?:charge|payment|fee)|credit (?:me|my|the)|charged (?:twice|extra)|chargeback|discount (?:because|for (?:the|this))",
        "safety": r"\b(?:smoke|spark\w*|fire|electric shock|shocks?|gas leak|burning|injur\w*|danger\w*|unsafe|hurt|blood|collapsed|ambulance|emergency|flood\w*|slip\w*|trip(?:ped|ping)? hazard|exposed wir\w*|broken glass|shattered glass|threat\w*|scald\w*|trapped|stuck in (?:the )?(?:lift|elevator))\b|smells? (?:like|of) gas|(?:door|lock|window) (?:will not|won't|doesn't|does not|won’t) lock",
        "noise": r"\b(?:nois\w*|loud\w*|banging|shouting|party|music|stomp\w*|can hear|keep\w* (?:me|us) awake)\b",
        "lost_property": r"left .{0,60}(?:behind|in (?:the |my |our )?room|under|on the)|left (?:my|our|a|the) .{0,35}(?:jacket|coat|phone|wallet|passport|bag|charger|ring|toy|keys|glasses|umbrella)|handed (?:it|them|anything) in|\blost\b|\b(?:forgot|forgotten)\b (?:my|our|a|the)|\b(?:missing|misplaced) (?:my |our |a |the )?(?:phone|wallet|passport|bag|charger|ring|toy|earrings?)|\bfound (?:my|our|a|the)\b",
        "late_arrival": r"\b(?:late (?:check[- ]?in|arrival)|arriv\w* late|check[- ]?in late|later than|after midnight|late tonight|(?:flight|train|bus) (?:is |was |has been )?delay\w*)|(?:arriv\w*|check[- ]?in).{0,25}(?:after|around|at) (?:\d{1,2}(?::\d\d)?\s*(?:p\.?m\.?|o'clock)|2[0-3]:\d\d|midnight)",
        "early_checkin": r"\b(?:early (?:check[- ]?in|arrival)|arriv\w* early|check[- ]?in early|before (?:check[- ]?in|noon)|room (?:be )?ready early)\b|(?:arriv\w*|check[- ]?in).{0,30}(?:earlier|morning|\d{1,2}(?::\d\d)?\s*a\.?m\.?)",
        "room_problem": r"\b(?:broken|malfunction\w*|stopped working|not working|doesn't work|does not work|won't (?:work|turn|close|open|flush|lock|switch|heat|cool|start)|isn't working|leak\w*|drip\w*|clog\w*|block(?:ed|age)|fault\w*|no (?:hot water|heat|power|water|electricity)|flicker\w*|spark\w*|shatter\w*|overflow\w*|flood\w*|exposed wir\w*|burning smell|scald\w*|dirty|stain\w*|mould|mold)\b|(?:air con\w*|\ba/c\b|\bac\b|heater|shower|toilet|sink|window|door|lock|light|tv|tap|socket|outlet|wiring|wifi|wi-fi).{0,30}(?:out of order|bad|cold|too hot|too cold|keeps|dead|loose|jammed|stuck|can't|not|smell)",
    }
    topics = [topic for topic, regex in rules.items()
              if re.search(regex, text) or re.search(SPANISH_TOPICS[topic], text)]
    question = re.search(r"\bparking\b|breakfast|restaurant|check[- ]?out|bag(?:gage)? storage|"
                         r"airport transfer|wifi password|wi-fi password|opening hours|"
                         r"what time|directions|where (?:is|are|can)", text)
    question = question or re.search(SPANISH_TOPICS["question"], text)
    if not topics or question and not set(topics) & {"late_arrival", "early_checkin", "lost_property"}:
        topics.append("question")
    repair = "room_problem" in topics and not (
        re.search(r"dirty|stain|mould|mold", text) and
        not re.search(r"broken|leak|not working|flicker|fault|exposed|sparks", text))
    return topics, repair


def response_text(topics, repair_started, message):
    spanish = any(re.search(pattern, plain_text(message)) for pattern in SPANISH_TOPICS.values())
    if spanish:
        sentences = [SPANISH_REPLIES[topic] for topic in topics]
        if "room_problem" in topics:
            sentences.append("Ya hemos enviado al equipo de mantenimiento." if repair_started else
                             "He registrado el problema. Si necesita ayuda inmediata, avise a recepción.")
        return " ".join(sentences)
    lines = []
    if "safety" in topics:
        lines.append("Please move to a safe area, avoid the affected item or area, and contact reception immediately. I’ve escalated this to the manager. If there’s immediate danger, call the local emergency services.")
    if "room_problem" in topics:
        lines.append("I’m sorry about the problem in your room. " + (
            "Maintenance has been dispatched." if repair_started else
            "I’ve flagged the issue for follow-up. Please contact reception if you need immediate assistance."))
    if "noise" in topics:
        lines.append("I’m sorry about the disturbance. Please tell reception where the noise is coming from so the team can address it.")
    if "late_arrival" in topics:
        lines.append("Thanks for letting us know. Please share your updated arrival time with reception so the team can plan for your check-in.")
    if "early_checkin" in topics:
        lines.append("Early check-in depends on whether a suitable clean room is ready. Please check with reception when you arrive.")
    if "refund" in topics:
        lines.append("I’ve escalated your refund request to the manager for review. The manager will confirm the decision.")
    if "lost_property" in topics:
        lines.append("Please send a description of the item and where you last saw it. Reception can check with housekeeping and follow up.")
    if "question" in topics:
        subject = re.search(r"\bparking\b|breakfast|restaurant|check[- ]?out|luggage|bag storage|"
                            r"airport transfer|wi-?fi|opening hours|directions", message, re.I)
        lines.append(f"Reception can confirm the current details about {subject[0].lower()}." if subject else
                     "Thanks for your message. Please share any additional details with reception so the team can help.")
    return " ".join(lines)


class Hotel:
    def __init__(self, api, control):
        self.api = api
        self.control = control
        self.cursor = 0
        self.bookings = {}
        self.overrides = {}
        self.field_times = {}
        self.closed_bookings = set()
        self.arrivals = {}
        self.rooms = {}
        self.dirty_since = {}
        self.messages = {}
        self.seen_messages = set()
        self.seen_events = set()
        self.jobs = {}
        self.repair_active = None
        self.blocked_rooms = set()
        self.blocked_floors = set()
        self.inspection_rooms = {}
        self.control_data = {}
        self.last_control_error = None
        self.seen_commands = set()
        self.counts = Counter()
        self.last_booking_hour = None
        self.retry_after = {}
        self.waiting_reported = set()

    @property
    def now(self):
        return minutes(self.api.clock)

    def log(self, message):
        print(f"[{self.api.clock}] {message}", flush=True)

    def refresh_bookings(self):
        report = self.api.request("/bookings")
        rows = report if isinstance(report, list) else list(report["bookings"])
        if isinstance(report, dict):
            for page in range(int(report.get("page", 1)) + 1, int(report.get("pages", 1)) + 1):
                rows.extend(self.api.request(f"/bookings?page={page}")["bookings"])
        for booking in rows:
            key = book_id(booking["booking_id"])
            self.bookings[key] = {**self.bookings.get(key, {}), **booking}
        self.last_booking_hour = self.now // 60
        self.log(f"Booking report refreshed ({len(rows)} bookings)")

    def refresh_rooms(self):
        report = self.api.request("/rooms")
        rows = report if isinstance(report, list) else report["rooms"]
        self.rooms = {int(room["room"]): room for room in rows}
        for number, room in self.rooms.items():
            if not room["clean"] and not self.occupied(room):
                self.dirty_since.setdefault(number, self.now)
            elif room["clean"]:
                self.dirty_since.pop(number, None)

    def booking(self, key):
        return {**self.bookings.get(key, {}), **self.overrides.get(key, {})}

    def events(self):
        while True:
            page = self.api.request(f"/events?after={self.cursor}")
            for event in page["events"]:
                self.apply(event)
            next_cursor = page.get("next")
            if next_cursor is None or next_cursor == self.cursor:
                return
            self.cursor = next_cursor
            if len(page["events"]) < 50 and not page.get("has_more"):
                return

    def apply(self, event):
        event_id = event.get("event_id")
        if event_id is not None:
            if event_id in self.seen_events:
                return
            self.seen_events.add(event_id)
        name, data = event["type"], event.get("data") or {}
        stamp = minutes(event.get("occurred_at"), self.now)
        key = book_id(data.get("booking_id"))
        room = data.get("room")
        if name in {"booking.created", "booking.changed"}:
            fields = {**data, **(data.get("booking") or {}), **(data.get("changes") or {})}
            key = book_id(fields.get("booking_id"))
            if key is not None:
                fields = {k: v.get("new", v.get("to", v)) if isinstance(v, dict) else v
                          for k, v in fields.items()}
                override = self.overrides.setdefault(key, {})
                for field, value in fields.items():
                    field_key = key, field
                    if stamp >= self.field_times.get(field_key, -1):
                        override[field] = value
                        self.field_times[field_key] = stamp
        elif name == "guest.arrived" and key is not None and key not in self.closed_bookings:
            self.arrivals.setdefault(key, stamp)
            self.log(f"Arrival for {key}")
        elif name in {"guest.checked_out", "booking.cancelled", "guest.left", "guest.no_show",
                      "guest.walked", "guest.walked_out"}:
            self.arrivals.pop(key, None)
            if key is not None:
                self.closed_bookings.add(key)
            if room and name == "guest.checked_out":
                self.dirty_since[int(room)] = stamp
        elif name == "message.received":
            message_id = data["message_id"]
            if message_id in self.seen_messages:
                return
            self.seen_messages.add(message_id)
            topics, repair = classify(str(data.get("text") or ""))
            self.messages[message_id] = (key, stamp, topics, repair, str(data.get("text") or ""))
            self.log(f"Message {message_id} for {key}: {data.get('text', '')}")
        elif name == "cleaning.finished" and room:
            self.dirty_since.pop(int(room), None)
            self.log(f"Cleaning finished in {room}")
        elif name == "repair.finished" and room:
            self.log(f"Repair finished in {room}")
            if self.repair_active and self.repair_active[0] == int(room):
                self.repair_active = None
        elif name == "notice":
            self.log(f"NOTICE: {data.get('text', '')}")
            self.notice(data)

    def notice(self, data):
        text = str(data.get("text") or "").lower()
        # An inspection names the affected rooms immediately before the requirement.
        numbered_rooms = rf"(?P<rooms>{ROOM_NUMBER}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+){ROOM_NUMBER})*)"
        inspection = re.search(rf"\brooms?\s+{numbered_rooms}\s+(?:must|need to)\s+"
                               r"(?:be|stay|remain)\s+(?:vacant|empty|unoccupied)"
                               r"\s+and\s+clean\s+(?:at|by)\s+(?P<deadline>\d{1,2}:\d{2})", text)
        if inspection:
            deadline = minutes(inspection["deadline"])
            hold = re.search(r"for (one|two|three|\d+) hours?", text[inspection.end():])
            duration = {"one": 1, "two": 2, "three": 3}
            end = 1320
            if hold:
                hours = int(hold[1]) if hold[1].isdigit() else duration[hold[1]]
                end = deadline + 60 * hours
            rooms = [int(value) for value in re.findall(ROOM_NUMBER, inspection["rooms"])]
            self.inspection_rooms.update({room: (deadline, end) for room in rooms})
            self.log(f"Inspection plan applied to rooms {rooms}")
            return
        # Restrict an explicit closure to the area named on the same side of the instruction.
        closed = r"(?:closed|unavailable|out of (?:service|action|order))"
        for clause in re.split(r"[.;!]|\buntil\b", text):
            for match in re.finditer(rf"\brooms?\s+{numbered_rooms}"
                                     rf"(?:\s+(?:is|are|will be|must stay))?\s+{closed}\b", clause):
                self.blocked_rooms.update(int(value) for value in re.findall(ROOM_NUMBER, match["rooms"]))
            for match in re.finditer(rf"\b(?P<area>floor\s+({FLOOR_NAME})|"
                                     rf"({FLOOR_NAME})(?:st|nd|rd|th)?[- ]floor)"
                                     rf"(?:\s+(?:is|are|will be|must stay))?\s+{closed}\b", clause):
                self.blocked_floors.update(floor_mentions(match["area"]))
        if self.blocked_rooms or self.blocked_floors:
            self.log(f"Notice restrictions currently block rooms {sorted(self.blocked_rooms)} "
                     f"and floors {sorted(self.blocked_floors)}")

    def load_control(self):
        try:
            config = json.loads(self.control.read_text())
        except FileNotFoundError:
            self.control_data = {}
            return
        except (OSError, ValueError) as error:
            if str(error) != self.last_control_error:
                self.log(f"Keeping previous notice instructions after control-file error: {error}")
                self.last_control_error = str(error)
            return
        fields = {"block_rooms", "block_floors", "allow_rooms", "move_from_rooms", "move_from_floors",
                  "priority_clean_rooms", "hold_clean_rooms", "repair_rooms"}
        if not isinstance(config, dict) or any(
                key not in fields or not isinstance(values, list) or
                any(type(value) is not int for value in values)
                for key, values in config.items()):
            if self.last_control_error != "invalid fields":
                self.log("Keeping previous notice instructions because the control file has invalid fields")
                self.last_control_error = "invalid fields"
            return
        if self.control_data != config:
            self.log(f"Applied notice instructions: {config}")
        self.control_data = config
        self.last_control_error = None

    @staticmethod
    def occupied(room):
        return book_id(room.get("occupied_by"))

    def room_of(self, key):
        if key is None:
            return None
        for number, room in self.rooms.items():
            if self.occupied(room) == key:
                return number
        # Some inventories identify the occupant by guest name.
        guest = self.booking(key).get("guest")
        matches = [number for number, room in self.rooms.items()
                   if guest and self.occupied(room) == str(guest)]
        return matches[0] if len(matches) == 1 else None

    def blocked(self, number):
        room = self.rooms[number]
        return (number in self.blocked_rooms or room["floor"] in self.blocked_floors or
                number in self.inspection_rooms and self.now < self.inspection_rooms[number][1] or
                number in self.control_data.get("block_rooms", []) or
                room["floor"] in self.control_data.get("block_floors", []) or
                number in self.control_data.get("move_from_rooms", []) or
                room["floor"] in self.control_data.get("move_from_floors", [])) and (
                number not in self.control_data.get("allow_rooms", []))

    def options(self, key):
        minimum, floors, excluded, preferred_floors, preferred_rooms = eligibility(self.booking(key))
        available = []
        for number, room in self.rooms.items():
            size = SIZE.get(room["type"])
            if size is None or size < minimum or room["floor"] not in floors or number in excluded:
                continue
            if self.occupied(room) or not room["clean"] or room.get("cleaner_inside") or self.blocked(number):
                continue
            if self.repair_active and self.repair_active[0] == number:
                continue
            preferred_penalty = int(bool(preferred_rooms) and number not in preferred_rooms)
            preferred_penalty += int(bool(preferred_floors) and room["floor"] not in preferred_floors)
            rank = (preferred_penalty, room["floor"] == 1 and len(floors) > 1, size - minimum, number)
            available.append((rank, number))
        return [number for _, number in sorted(available)]

    def post(self, operation, body):
        signature = (operation, tuple(sorted((k, str(v)) for k, v in body.items())))
        if time.monotonic() < self.retry_after.get(signature, 0):
            return None
        try:
            result = self.api.request("/" + operation, body)
        except APIError as error:
            if error.code in {401, 403, 429}:
                raise
            self.retry_after[signature] = time.monotonic() + 2
            self.log(f"{operation} rejected for {body.get('room', body.get('message_id'))}: {error}")
            if operation == "reply" and re.search(r"already (?:been )?(?:replied|answered)|already has a reply", error.detail, re.I):
                return {"duplicate": True}
            return None
        self.retry_after.pop(signature, None)
        self.counts[operation] += 1
        suffix = f" ({', '.join(body['topics'])}; escalated={body['escalate']})" if operation == "reply" else ""
        self.log(f"{operation} accepted for {body.get('room', body.get('message_id'))}{suffix}")
        return result

    def assign(self, key, number, old=None):
        if self.post("assign", {"booking_id": self.booking(key).get("booking_id", key), "room": number}) is None:
            return False
        self.rooms[number]["occupied_by"] = key
        if old is not None:
            self.rooms[old]["occupied_by"] = None
            self.rooms[old]["clean"] = False
            self.dirty_since[old] = self.now
            self.counts["moves"] += 1
            self.log(f"Moved {key} from {old} to {number} for the notice")
        else:
            self.counts["checkins"] += 1
            self.log(f"Checked in {key} to {number}")
        self.arrivals.pop(key, None)
        return True

    def evacuate(self):
        by_guest = {str(self.booking(key).get("guest")): key
                    for key in self.bookings.keys() | self.overrides.keys()
                    if self.booking(key).get("guest")}
        explicit_rooms = set(self.control_data.get("move_from_rooms", []))
        explicit_rooms.update(room for room, (deadline, _) in self.inspection_rooms.items() if self.now < deadline)
        explicit_floors = set(self.control_data.get("move_from_floors", []))
        for number, room in self.rooms.items():
            occupant = self.occupied(room)
            if not occupant or not (number in explicit_rooms or room["floor"] in explicit_floors):
                continue
            key = by_guest.get(occupant, occupant)
            choices = self.options(key)
            if choices:
                self.assign(key, choices[0], number)

    def check_in(self):
        pending = []
        for key, stamp in list(self.arrivals.items()):
            if self.room_of(key) is not None:
                self.arrivals.pop(key, None)
                continue
            if self.now >= stamp + 30:
                self.log(f"Check-in window expired for {key}")
                self.arrivals.pop(key, None)
                continue
            if "room_type" not in self.booking(key):
                if key not in self.waiting_reported:
                    self.waiting_reported.add(key)
                    self.log(f"Awaiting booking details for {key}")
                continue
            pending.append((key, stamp))
        # Match scarce rooms first, while retaining preferred-room order per guest.
        pending.sort(key=lambda pair: (len(self.options(pair[0])), pair[1]))
        planned = {}
        def reserve(key, seen):
            for number in self.options(key):
                if number in seen:
                    continue
                seen.add(number)
                if number not in planned or reserve(planned[number], seen):
                    planned[number] = key
                    return True
            return False
        for key, _ in pending:
            reserve(key, set())
        for number, key in planned.items():
            self.assign(key, number)

    def clean(self):
        capacity = 2 - sum(bool(room.get("cleaner_inside")) for room in self.rooms.values())
        priority = set(self.control_data.get("priority_clean_rooms", []))
        priority.update(room for room, (deadline, _) in self.inspection_rooms.items() if self.now < deadline)
        hold = set(self.control_data.get("hold_clean_rooms", []))
        for number in sorted(self.dirty_since, key=lambda n: (n not in priority, self.dirty_since[n], n)):
            if capacity <= 0:
                break
            room = self.rooms.get(number)
            if number in hold or not room or room["clean"] or self.occupied(room) or room.get("cleaner_inside"):
                continue
            if self.repair_active and self.repair_active[0] == number:
                continue
            if self.post("clean", {"room": number}) is not None:
                room["cleaner_inside"] = True
                capacity -= 1

    def reply_and_repair(self):
        order = sorted(self.messages, key=lambda mid:
                       self.messages[mid][1] + (30 if "safety" in self.messages[mid][2] else 120))
        for message_id in order:
            key, stamp, topics, repair, message = self.messages[message_id]
            room = self.room_of(key)
            if repair and room is not None and self.now < stamp + 120:
                deadline = stamp + 120
                if "safety" in topics:
                    deadline = stamp + 30
                if room not in self.jobs or deadline < self.jobs[room]:
                    self.jobs[room] = deadline
        self.dispatch_repairs()
        for message_id in order:
            key, _, topics, repair, message = self.messages[message_id]
            room = self.room_of(key)
            started = repair and self.repair_active is not None and self.repair_active[0] == room
            body = {"message_id": message_id, "text": response_text(topics, started, message),
                    "topics": topics, "escalate": bool({"safety", "refund"} & set(topics))}
            if self.post("reply", body) is not None:
                del self.messages[message_id]

    def dispatch_repairs(self):
        if self.repair_active and self.now >= self.repair_active[1]:
            self.repair_active = None
        for number in self.control_data.get("repair_rooms", []):
            if number not in self.seen_commands:
                self.jobs[number] = -1
        if self.repair_active:
            self.jobs.pop(self.repair_active[0], None)
            return
        for number in sorted(self.jobs, key=self.jobs.get):
            room = self.rooms.get(number)
            if not room or room.get("cleaner_inside"):
                continue
            if self.post("repair", {"room": number}) is not None:
                self.repair_active = number, self.now + 45
                self.jobs.pop(number)
                if number in self.control_data.get("repair_rooms", []):
                    self.seen_commands.add(number)
                return

    def summary(self, status):
        self.log(f"Day finished. Actions accepted: {dict(self.counts)}")
        self.log("Final status: " + json.dumps(status, ensure_ascii=False))

    def run(self):
        last_status = 0
        last_idle = 0
        waiting_logged = False
        day_started = False
        while True:
            try:
                if time.monotonic() >= last_status:
                    status = self.api.request("/status")
                    if finished(status):
                        self.summary(status)
                        return
                    if not day_started:
                        self.log("Hotel day is active")
                        day_started = True
                    last_status = time.monotonic() + 8
                self.events()
                if self.last_booking_hour != self.now // 60:
                    self.refresh_bookings()
                self.load_control()
                if self.arrivals or self.messages or self.jobs or self.dirty_since or self.control_data or self.inspection_rooms or time.monotonic() >= last_idle:
                    self.refresh_rooms()
                    last_idle = time.monotonic() + 4
                    self.evacuate()
                    self.check_in()
                    self.reply_and_repair()
                    self.clean()
                time.sleep(0.65)
            except APIError as error:
                if error.code in {401, 403}:
                    raise
                if error.code == 409 and "No hotel day is running" in error.detail and self.cursor == 0:
                    if not waiting_logged:
                        self.log("Waiting for a day to start")
                        waiting_logged = True
                else:
                    self.log(f"Retrying after API error: {error}")
                    if error.code == 409:
                        last_status = 0
                time.sleep(1)


def finished(status):
    return bool(status.get("finished") or status.get("ended") or status.get("is_finished") or
                str(status.get("status", "")).lower() in {"finished", "complete", "completed", "ended"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, default=Path("hotel-control.json"),
                        help="optional JSON file reloaded each cycle for notice actions")
    parser.add_argument("--status", action="store_true", help="read status once without making changes")
    args = parser.parse_args()
    key = os.environ.get("HOTEL_API_KEY") or getpass.getpass("Hotel API key: ")
    api = HotelAPI(key)
    try:
        if args.status:
            print(json.dumps(api.request("/status"), indent=2))
        else:
            Hotel(api, args.control).run()
    except APIError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
