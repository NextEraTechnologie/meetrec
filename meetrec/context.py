"""Contexte d'une réunion : titre de la visio (fenêtre ouverte) et participants (calendrier iCalendar).

- Au démarrage et à l'arrêt de l'enregistrement, les titres des fenêtres de visio (Teams, Zoom, Meet, Webex…)
  sont notés dans <réunion>/contexte.json.
- Au traitement, le calendrier (fichier .ics ou lien « adresse secrète au format iCal » de Google Agenda ou
  Outlook) est lu une fois : l'événement qui chevauche l'heure de début donne titre et participants.
Aucun nom n'est inventé : sans calendrier ni fenêtre reconnue, le contexte reste vide.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

CONTEXT_FILE = "contexte.json"
DEFAULT_TITLE = re.compile(r"^Réunion du \d{2}/\d{2}/\d{4} à \d{2}:\d{2}$")

# --- fenêtres de visio ---
VISIO_MARKERS = ("Microsoft Teams", "Zoom", "Google Meet", "Meet -", "Meet –", "Webex", "GoTo", "BlueJeans", "Whereby")
GENERIC_TITLES = {"chat", "calendrier", "calendar", "activité", "activity", "équipes", "teams", "appels", "calls",
                  "fichiers", "files", "accueil", "home", "applications", "apps", "microsoft teams", "zoom",
                  "zoom workplace", "zoom meeting", "réunion zoom", "meet", "google meet", "webex", "réunion", "meeting", "nouvelle réunion"}


def open_window_titles() -> list[str]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    titles: list[str] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                titles.append(buffer.value)
        return True

    user32.EnumWindows(visit, 0)
    return titles


def visio_title(window: str) -> str:
    """Titre de réunion lu dans un titre de fenêtre de visio, ou « » si la fenêtre n'en donne pas."""
    if not any(marker.casefold() in window.casefold() for marker in VISIO_MARKERS):
        return ""
    text = re.sub(r"\s*[-–|]\s*(Google Chrome|Microsoft Edge|Mozilla Firefox|Brave|Opera)\b.*$", "", window, flags=re.I)
    parts = [p.strip() for p in re.split(r"\s+[|\-–—]\s+", text) if p.strip()]
    parts = [p for p in parts if p.casefold() not in GENERIC_TITLES and not re.fullmatch(r"[a-z]{3}-[a-z]{4}-[a-z]{3}", p)]
    parts = [p for p in parts if not any(marker.casefold() == p.casefold() for marker in VISIO_MARKERS)]
    return parts[0] if len(parts) == 1 else (parts[0] if parts else "")


def visio_titles(windows: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for window in windows:
        title = visio_title(window)
        if title:
            seen[title] = None
    return list(seen)


def snapshot(folder: Path) -> None:
    """Note dans le dossier de la réunion les fenêtres de visio ouvertes en ce moment."""
    try:
        found = [w for w in open_window_titles() if visio_title(w)]
    except Exception:  # noqa: BLE001 — le contexte est un plus : il ne doit jamais gêner l'enregistrement
        return
    if not found:
        return
    data = load(folder)
    data["windows"] = list(dict.fromkeys([*data.get("windows", []), *found]))[:20]
    save(folder, data)


def load(folder: Path) -> dict:
    try:
        return json.loads((folder / CONTEXT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(folder: Path, data: dict) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / CONTEXT_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


# --- calendrier iCalendar ---
@dataclass
class Event:
    title: str
    start: datetime
    end: datetime
    attendees: list[str] = field(default_factory=list)


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


_PROPERTY = re.compile(r'^([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:"[^"]*"|[^:;"]*)(?:,(?:"[^"]*"|[^:;",]*))*)*):(.*)$')


def _split_property(line: str) -> tuple[str, dict[str, str], str]:
    m = _PROPERTY.match(line)
    if not m:
        return "", {}, ""
    options = {}
    for part in re.findall(r';([A-Za-z0-9-]+)=("[^"]*"|[^:;"]*)', m.group(2)):
        options[part[0].upper()] = part[1].strip('"')
    return m.group(1).upper(), options, m.group(3)

def _unescape(value: str) -> str:
    return value.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\").strip()


def _parse_time(value: str, options: dict[str, str]) -> datetime | date | None:
    value = value.strip()
    try:
        if options.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
            return datetime.strptime(value[:8], "%Y%m%d").date()
        if value.endswith("Z"):
            return datetime.strptime(value[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=ZoneInfo("UTC"))
        naive = datetime.strptime(value, "%Y%m%dT%H%M%S")
        zone = options.get("TZID")
        if zone:
            try:
                return naive.replace(tzinfo=ZoneInfo(zone))
            except Exception:  # noqa: BLE001 — fuseau Windows (« Romance Standard Time ») ou inconnu
                return naive.astimezone()
        return naive.astimezone()
    except ValueError:
        return None


def _name_of(options: dict[str, str], value: str) -> str:
    if options.get("CUTYPE", "").upper() in ("RESOURCE", "ROOM"):
        return ""
    name = options.get("CN", "").strip()
    if not name or "@" in name:
        address = re.sub(r"^mailto:", "", value.strip(), flags=re.I)
        name = address.split("@")[0].replace(".", " ").replace("_", " ").replace("-", " ").title() if "@" in address else ""
    return name


def _occurrences(start: datetime, rrule: str, exdates: set[datetime], around: datetime) -> list[datetime]:
    """Occurrences d'un événement récurrent le jour de `around` (et la veille / le lendemain)."""
    rule = dict(p.split("=", 1) for p in rrule.split(";") if "=" in p)
    freq = rule.get("FREQ", "")
    interval = max(1, int(rule.get("INTERVAL", "1") or 1))
    count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
    until = _parse_time(rule["UNTIL"], {}) if "UNTIL" in rule else None
    days = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
    byday = [days[d[-2:]] for d in rule.get("BYDAY", "").split(",") if d[-2:] in days]
    zone = start.tzinfo
    first = start.date()
    last = (around.astimezone(zone) + timedelta(days=1)).date()
    found, seen = [], 0
    day, limit = first, 0
    while day <= last and limit < 3700:
        limit += 1
        if freq == "DAILY":
            match = (day - first).days % interval == 0
        elif freq == "WEEKLY":
            week = ((day - timedelta(days=day.weekday())) - (first - timedelta(days=first.weekday()))).days // 7
            match = week % interval == 0 and day.weekday() in (byday or [first.weekday()])
        elif freq == "MONTHLY":
            match = day.day == first.day and ((day.year - first.year) * 12 + day.month - first.month) % interval == 0
        elif freq == "YEARLY":
            match = (day.month, day.day) == (first.month, first.day) and (day.year - first.year) % interval == 0
        else:
            return []
        if match:
            occurrence = datetime.combine(day, start.timetz()).replace(tzinfo=zone)
            if until is not None and isinstance(until, datetime) and occurrence > until:
                break
            seen += 1
            if count is not None and seen > count:
                break
            if occurrence not in exdates and abs((occurrence - around).total_seconds()) < 2 * 86400:
                found.append(occurrence)
        day += timedelta(days=1)
    return found


def events_near(text: str, when: datetime) -> list[Event]:
    """Événements du calendrier qui tombent autour de `when` (récurrences développées)."""
    when = when if when.tzinfo else when.astimezone()
    events: list[Event] = []
    overridden: set[tuple[str, datetime]] = set()
    blocks = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", "\n".join(_unfold(text)), flags=re.S)
    parsed = []
    for block in blocks:
        props: dict[str, list[tuple[dict, str]]] = {}
        for line in block.split("\n"):
            if ":" in line:
                name, options, value = _split_property(line)
                props.setdefault(name, []).append((options, value))
        parsed.append(props)
        if "RECURRENCE-ID" in props and "UID" in props:
            when_id = _parse_time(props["RECURRENCE-ID"][0][1], props["RECURRENCE-ID"][0][0])
            if isinstance(when_id, datetime):
                overridden.add((props["UID"][0][1], when_id))

    for props in parsed:
        if props.get("STATUS", [({}, "")])[0][1].upper() == "CANCELLED" or "DTSTART" not in props:
            continue
        start = _parse_time(props["DTSTART"][0][1], props["DTSTART"][0][0])
        if not isinstance(start, datetime):
            continue  # événement sur toute la journée : pas une réunion
        end = _parse_time(props["DTEND"][0][1], props["DTEND"][0][0]) if "DTEND" in props else None
        length = (end - start) if isinstance(end, datetime) else timedelta(hours=1)
        title = _unescape(props.get("SUMMARY", [({}, "")])[0][1])
        attendees: list[str] = []
        for key in ("ORGANIZER", "ATTENDEE"):
            for options, value in props.get(key, []):
                name = _name_of(options, value)
                if name and name not in attendees:
                    attendees.append(name)
        if "RRULE" in props and "RECURRENCE-ID" not in props:
            exdates = set()
            for options, value in props.get("EXDATE", []):
                for part in value.split(","):
                    t = _parse_time(part, options)
                    if isinstance(t, datetime):
                        exdates.add(t)
            uid = props.get("UID", [({}, "")])[0][1]
            starts = [s for s in _occurrences(start, props["RRULE"][0][1], exdates, when) if (uid, s) not in overridden]
        else:
            starts = [start]
        for s in starts:
            events.append(Event(title, s, s + length, attendees))
    return events


def find_event(text: str, when: datetime, own_names: tuple[str, ...] = ()) -> Event | None:
    """Événement en cours à `when` (ou qui commence dans le quart d'heure suivant), le plus proche de l'heure."""
    when = when if when.tzinfo else when.astimezone()
    best: tuple[float, Event] | None = None
    for event in events_near(text, when):
        if event.start - timedelta(minutes=15) <= when <= event.end:
            gap = abs((event.start - when).total_seconds())
            if best is None or gap < best[0]:
                best = (gap, event)
    if best is None:
        return None
    event = best[1]
    mine = {n.casefold() for n in own_names if n}
    event.attendees = [a for a in event.attendees if a.casefold() not in mine and a.casefold().replace(" ", ".") not in mine]
    return event


def read_calendar(source: str, timeout: float = 15.0) -> str:
    """Contenu iCalendar d'un lien (http, https, webcal) ou d'un fichier .ics."""
    source = source.strip()
    if re.match(r"^(webcal|https?)://", source, flags=re.I):
        import httpx

        url = re.sub(r"^webcal://", "https://", source, flags=re.I)
        response = httpx.get(url, timeout=timeout, follow_redirects=True)
        response.raise_for_status()
        return response.text
    return Path(source).read_text(encoding="utf-8", errors="replace")


def gather(folder: Path, started_at: str, calendar: str = "", own: tuple[str, ...] = ()) -> dict:
    """Contexte de la réunion : {title, participants, windows}. Le calendrier n'est interrogé qu'une fois."""
    data = load(folder)
    if calendar and not data.get("calendar_checked"):
        try:
            event = find_event(read_calendar(calendar), datetime.fromisoformat(started_at), own)
            if event is not None:
                data["event_title"] = event.title
                data["participants"] = event.attendees
            data["calendar_checked"] = True
        except Exception as exc:  # noqa: BLE001 — réseau, lien invalide : on continue sans calendrier
            data["calendar_error"] = str(exc)[:200]
        save(folder, data)
    return data


def context_title(data: dict) -> str:
    """Meilleur titre connu : celui du calendrier, sinon celui de l'unique fenêtre de visio reconnue."""
    if data.get("event_title"):
        return data["event_title"]
    titles = visio_titles(data.get("windows", []))
    return titles[0] if len(titles) == 1 else ""
