"""Public programme schedules matched to the signals in Kinora's TV catalog."""

from datetime import datetime, time as day_time, timedelta, timezone
from gzip import GzipFile
from html.parser import HTMLParser
from io import BytesIO
import json
import re
from threading import Lock
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zlib import error as ZlibError


_MJH_GUIDE = "https://i.mjh.nz/all/tv.json.gz"
_MJH_HOSTS = {"i.mjh.nz", "c.mjh.nz"}
_SENAL_GUIDE = "https://www.senalcolombia.tv/parrilla"
_SENAL_SIGNAL = "https://streaming.rtvc.gov.co/TV_Senal_Colombia_live/smil:live.smil/playlist.m3u8"
_BOGOTA = timezone(timedelta(hours=-5))
_MAX_BYTES = 2 * 1024 * 1024
_CACHE = {}
_LOCK = Lock()
_IN_FLIGHT = set()


def _read(url):
    request = Request(url, headers={"User-Agent": "Kinora-TV-Guide/1.0"})
    with urlopen(request, timeout=5) as response:
        data = response.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("TV guide exceeds size limit")
    return data


def _cached(key, version, load, empty):
    now = time.monotonic()
    with _LOCK:
        entry = _CACHE.get(key)
        value, refresh_at, usable_until = entry[1:] if entry and entry[0] == version else (empty, 0, 0)
        if now >= usable_until:
            value = empty
        if now < refresh_at or key in _IN_FLIGHT:
            return value
        _IN_FLIGHT.add(key)
    try:
        try:
            value = load()
            refresh_at = time.monotonic() + 600
            usable_until = refresh_at + 1200
        except (OSError, ValueError, EOFError, ZlibError):
            refresh_at = time.monotonic() + 60
        with _LOCK:
            _CACHE[key] = (version, value, refresh_at, usable_until)
        return value
    finally:
        with _LOCK:
            _IN_FLIGHT.discard(key)


def _mjh_data():
    with GzipFile(fileobj=BytesIO(_read(_MJH_GUIDE))) as compressed:
        data = compressed.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("Expanded TV guide exceeds size limit")
    channels = json.loads(data)
    if not isinstance(channels, dict):
        raise ValueError("Invalid TV guide")
    return channels


def _mjh_programmes(channel_id, signal):
    if signal.scheme != "https" or signal.hostname not in _MJH_HOSTS:
        return []
    feed = _cached("mjh", None, _mjh_data, {}).get(channel_id.removeprefix("en-"))
    if not isinstance(feed, dict):
        return []
    master = urlsplit(str(feed.get("mjh_master") or ""))
    if master.hostname not in _MJH_HOSTS or master.path != signal.path:
        return []
    programmes = {}
    for slot in feed.get("programs") or []:
        if isinstance(slot, list) and len(slot) == 2:
            start, title = slot
            if type(start) is int and isinstance(title, str):
                programmes[start] = title.strip()
    ordered = sorted(programmes.items())
    return [
        (start, ordered[index + 1][0] if index + 1 < len(ordered) else None, title)
        for index, (start, title) in enumerate(ordered)
        if title
    ]


class _SenalParrilla(HTMLParser):
    def __init__(self):
        super().__init__()
        self.selected_date = None
        self.rows = []
        self.row = None
        self.field = None
        self.tag = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "span" and {"slider-item", "active"} <= classes:
            self.selected_date = attrs.get("rel-timestamp")
        if tag == "div" and "the_row" in classes:
            self.row = {}
            self.rows.append(self.row)
        if self.row is None:
            return
        if tag == "div" and "the_hour" in classes:
            self.field = "hour"
        elif tag == "strong" and "hour" in self.row and "title" not in self.row:
            self.field = "title"
        elif tag == "p" and "parrilla-duration" in classes:
            self.field = "duration"
        else:
            return
        self.tag = tag
        self.row[self.field] = ""

    def handle_endtag(self, tag):
        if tag == self.tag:
            self.field = self.tag = None

    def handle_data(self, data):
        if self.field:
            self.row[self.field] += data


def _senal_day(day):
    midnight = datetime.combine(day, day_time(), tzinfo=_BOGOTA)
    stamp = int(midnight.timestamp())
    parser = _SenalParrilla()
    parser.feed(_read(f"{_SENAL_GUIDE}?date={stamp}").decode("utf-8"))
    if parser.selected_date != str(stamp):
        raise ValueError("Schedule is for a different day")
    programmes = []
    for row in parser.rows:
        title = " ".join(row.get("title", "").split())
        hour = re.fullmatch(r"(1[0-2]|0?[1-9]):([0-5]\d)\s*([ap])m", row.get("hour", "").strip(), re.I)
        duration = re.match(r"\s*(\d+)h\s*(\d+)m\b", row.get("duration", ""))
        if not (title and hour and duration) or title.casefold() == "señal colombia":
            continue
        start = midnight.replace(
            hour=int(hour[1]) % 12 + (12 if hour[3].lower() == "p" else 0),
            minute=int(hour[2]),
        )
        end = start + timedelta(hours=int(duration[1]), minutes=int(duration[2]))
        if start < end <= start + timedelta(days=1):
            programmes.append((int(start.timestamp()), int(end.timestamp()), title))
    return programmes


def programmes(channel, now=None):
    """Return the actual current slot, if known, and up to seven upcoming slots."""
    now = int(time.time()) if now is None else now
    channel_id = channel["id"]
    if channel_id.startswith("en-mjh-"):
        entries = _mjh_programmes(channel_id, urlsplit(channel["url"]))
    elif channel_id.startswith("pluto-"):
        from streams.pluto_tv import programmes as pluto_programmes

        entries = pluto_programmes(channel_id)
    elif channel_id == "senal-colombia" and channel["url"] == _SENAL_SIGNAL:
        today = datetime.fromtimestamp(now, _BOGOTA).date()
        entries = _cached("senal-today", today, lambda: _senal_day(today), [])
        if sum(start > now for start, _, _ in entries) < 2:
            tomorrow = today + timedelta(days=1)
            entries = entries + _cached("senal-next", tomorrow, lambda: _senal_day(tomorrow), [])
    else:
        return []
    current = None
    upcoming = []
    for start, end, title in sorted(entries):
        if start <= now and end and end > now:
            current = {"title": title, "starts_at": start, "ends_at": end}
        elif now < start <= now + 86400:
            upcoming.append({"title": title, "starts_at": start, "ends_at": end})
    return ([current] if current else []) + upcoming[:7]
