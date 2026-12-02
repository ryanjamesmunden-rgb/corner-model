"""The +EV board as a calendar feed.

WHY A FEED AND NOT A ONE-OFF FILE. "Sync" means the calendar keeps up on its own. An
exported .ics is a photograph: import it and it is already going stale, and the second
import leaves you with every game twice. A subscribed URL is re-read by the calendar
itself, so a price entered this afternoon reaches the phone without anybody exporting
anything again.

WHAT A FEED CANNOT DO, SAID HERE BECAUSE IT WILL BE NOTICED. Google decides for itself how
often to re-read a subscribed URL, and in practice that is hours rather than minutes —
often several, sometimes most of a day. REFRESH-INTERVAL below is a request, not a
setting, and no amount of correctness on this side makes Google poll faster. So this is
right for "what is on this week" and wrong for "a price I entered ten minutes ago". The
one-off download exists for that case and the endpoint serves both from the same builder.

ONE EVENT PER GAME, NOT PER ANGLE. The ask was +EV *games*. A game with four qualifying
markets is still one thing happening at one time, and four overlapping calendar entries
for a single kick-off is a calendar nobody keeps subscribed. The best angle titles the
event and the rest go in the description, which is also what makes the UID stable: the
event is the fixture, so re-pricing a game updates it in place rather than leaving the
old angle behind as a second entry.

THE FEED URL IS A CREDENTIAL. The board it is built from is `require_member` — the
finished product, on games that have not kicked off. A calendar client cannot carry a
session, so the URL has to carry a secret instead, which makes it a bearer token for the
paid product. Hence per-user, long, random, revocable, and membership re-checked on every
fetch rather than only when the URL was minted. See the endpoint.
"""
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional

PRODID = "-//The Corner Model//+EV board//EN"
# The domain is only a UID namespace here; nothing resolves it.
UID_HOST = "thecornermodel.com"
# How long a fixture occupies the calendar. Ninety minutes plus the half-time break and
# stoppage: a corner bet is settled at full time, so the block ends when the game does.
MATCH_MINUTES = 115
# A request, not a setting — see the module note. Harmless where it is ignored, and
# honoured by some desktop clients.
REFRESH_HINT = "PT3H"


def escape(text) -> str:
    """ICS text escaping, in the order RFC 5545 requires.

    THE BACKSLASH GOES FIRST. Escaping commas before backslashes turns a literal
    backslash into a broken escape sequence, and club names do contain punctuation this
    cares about — a comma in a description silently starts a new value otherwise.
    """
    s = "" if text is None else str(text)
    s = s.replace("\\", "\\\\")
    s = s.replace("\n", "\\n").replace("\r", "")
    s = s.replace(";", "\\;").replace(",", "\\,")
    return s


def fold(line: str) -> str:
    """Wrap one content line to 75 octets, continuations led by a space.

    OCTETS, NOT CHARACTERS, and that is the whole reason this is not a slice. Team and
    league names here are not all ASCII — a folded line split mid-character produces a
    file the calendar rejects with no useful error, and it would only ever happen to the
    clubs with accents in their names.
    """
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    out, start = [], 0
    limit = 75
    while start < len(raw):
        end = min(start + limit, len(raw))
        # Walk back off a continuation byte so a multi-byte character is never split.
        while end > start and end < len(raw) and (raw[end] & 0xC0) == 0x80:
            end -= 1
        out.append(raw[start:end].decode("utf-8"))
        start = end
        limit = 74                                  # the leading space costs one octet
    return "\r\n ".join([out[0]] + [f"{p}" for p in out[1:]])


def stamp(dt: datetime) -> str:
    """A UTC timestamp in ICS basic form.

    EVERYTHING IS UTC AND NOTHING SHIPS A VTIMEZONE. Kick-offs are stored in UTC, every
    client converts a Z time into the viewer's own zone correctly, and a hand-written
    VTIMEZONE that disagrees with the client's own database is the classic way to put a
    game an hour out for half the year.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def uid(fixture_id) -> str:
    """Stable per fixture, so re-pricing a game updates its event instead of adding one."""
    return f"ev-{fixture_id}@{UID_HOST}"


def _sequence(row: dict) -> int:
    """A revision number that rises when the row is re-priced.

    Minutes since 2020, which stays well inside a 32-bit integer for longer than this
    feed will exist. Derived from `priced_at` rather than counted, because nothing stores
    a revision and inventing one per fetch would mark every event changed on every poll.
    """
    when = _parse_dt(row.get("priced_at"))
    if not when:
        return 0
    return max(0, int((when - datetime(2020, 1, 1, tzinfo=timezone.utc)).total_seconds() // 60))


def _parse_dt(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def market_phrase(key: str, home: str, away: str) -> str:
    """`home_over_5.5` -> "Sheff Wed 6+ corners". "" for anything unrecognised.

    The board emits overs on a .5 line and the site writes them as the whole number above
    — "5.5 or more" is how a bookmaker writes it and "6+" is how everybody says it.
    """
    parts = str(key or "").split("_")
    if len(parts) < 3 or parts[0] not in ("home", "away", "total"):
        return ""
    try:
        line = float(parts[-1])
    except ValueError:
        return ""
    rung = int(line + 0.5) if parts[1] == "over" else int(line)
    if parts[0] == "total":
        return (f"Match {rung}+ corners" if parts[1] == "over"
                else f"Match under {line} corners")
    team = home if parts[0] == "home" else away
    return (f"{team} {rung}+ corners" if parts[1] == "over"
            else f"{team} under {line} corners")


def _pct(value) -> str:
    try:
        return f"{float(value):+.0f}%"
    except (TypeError, ValueError):
        return ""


def event_from_row(row: dict, site_url: str = "") -> Optional[dict]:
    """One fixture's calendar event, or None when the row is not a bet.

    REFUSES RATHER THAN GUESSES, in three cases that all used to look alike from outside:
    a row carrying a `status` instead of a price (kicked off, no fixture, outside the
    window), a row whose best market has no book price, and a row with no usable kick-off.
    A calendar entry at the wrong time, or for a game that has started, is worse than an
    absent one — it is acted on.
    """
    if row.get("status"):
        return None
    best = row.get("best") or {}
    kickoff = _parse_dt(row.get("date"))
    if not kickoff or best.get("book_odds") in (None, ""):
        return None

    home, away = row.get("home_name") or "", row.get("away_name") or ""
    phrase = market_phrase(best.get("key") or best.get("market") or "", home, away)
    ev = _pct(best.get("ev"))
    # THE TITLE IS THE BET, not the fixture. A calendar row is read in a list two words
    # wide, so "Sheff Wed 6+ @ 1.73" has to survive being cut off — which is why the
    # price comes before the EV and the league name is not in it at all.
    bits = [b for b in (phrase, f"@ {best.get('book_odds')}") if b]
    summary = " ".join(bits) or f"{home} v {away}"
    if ev:
        summary = f"{summary} ({ev})"

    lines = [f"{home} v {away}"]
    if row.get("league_name"):
        lines.append(row["league_name"])
    lines.append("")
    if phrase:
        detail = f"{phrase} at {best.get('book_odds')}"
        if best.get("book"):
            detail += f" with {best['book']}"
        lines.append(detail)
    if best.get("fair_odds"):
        lines.append(f"Model price {best['fair_odds']}" + (f" · edge {ev}" if ev else ""))
    # EVERY OTHER QUALIFYING ANGLE ON THE SAME GAME, because they are the reason this is
    # one event rather than four — leaving them out would lose them entirely.
    others = [a for a in (row.get("alternatives") or []) if a.get("book_odds")]
    if others:
        lines.append("")
        lines.append("Also priced:")
        for alt in others[:5]:
            alt_phrase = market_phrase(alt.get("key") or "", home, away)
            if alt_phrase:
                lines.append(f"· {alt_phrase} at {alt['book_odds']}"
                             + (f" ({_pct(alt.get('ev'))})" if alt.get("ev") is not None else ""))
    if site_url and row.get("fixture_id"):
        lines.append("")
        lines.append(f"{site_url.rstrip('/')}/fixture/{row['fixture_id']}")
    # SAID ON EVERY ENTRY, because a calendar is where this gets read months later, out of
    # the context of the site and its footer.
    lines.append("")
    lines.append("18+. Only stake what you can afford to lose. begambleaware.org")

    return {
        "uid": uid(row.get("fixture_id")),
        "start": kickoff,
        "end": kickoff + timedelta(minutes=MATCH_MINUTES),
        "summary": summary,
        "description": "\n".join(lines),
        "location": row.get("league_name") or "",
        "sequence": _sequence(row),
        "url": (f"{site_url.rstrip('/')}/fixture/{row['fixture_id']}"
                if site_url and row.get("fixture_id") else ""),
    }


def build(rows, name: str = "Corner Model +EV", site_url: str = "",
          now: Optional[datetime] = None) -> str:
    """A whole VCALENDAR, as the bytes to serve.

    CRLF THROUGHOUT, because RFC 5545 says so and because a feed with bare newlines is
    accepted by some clients and silently rejected by others — the failure being an empty
    calendar with no error anywhere.
    """
    now = now or datetime.now(timezone.utc)
    dtstamp = stamp(now)
    out = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        # A subscribed feed, not an invitation. PUBLISH stops clients treating each event
        # as something to accept or decline.
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape(name)}",
        f"X-WR-CALDESC:{escape('Games where the model disagrees with the book. Not advice.')}",
        f"REFRESH-INTERVAL;VALUE=DURATION:{REFRESH_HINT}",
        f"X-PUBLISHED-TTL:{REFRESH_HINT}",
    ]
    for row in rows or []:
        ev = event_from_row(row, site_url)
        if not ev:
            continue
        out.extend([
            "BEGIN:VEVENT",
            f"UID:{ev['uid']}",
            f"DTSTAMP:{dtstamp}",
            f"DTSTART:{stamp(ev['start'])}",
            f"DTEND:{stamp(ev['end'])}",
            f"SEQUENCE:{ev['sequence']}",
            f"SUMMARY:{escape(ev['summary'])}",
            f"DESCRIPTION:{escape(ev['description'])}",
        ])
        if ev["location"]:
            out.append(f"LOCATION:{escape(ev['location'])}")
        if ev["url"]:
            out.append(f"URL:{ev['url']}")
        # FREE, NOT BUSY. These are things to watch, not appointments — marking three
        # Saturday kick-offs as busy would block out somebody's afternoon in a shared
        # calendar and make the feed a nuisance to keep.
        out.extend(["TRANSP:TRANSPARENT", "END:VEVENT"])
    out.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in out) + "\r\n"


def feed_token() -> str:
    """A fresh secret for one person's feed URL.

    LONG AND RANDOM, because this is the only thing standing between a URL and the paid
    board. secrets.token_urlsafe(32) is 256 bits and safe in a query string.
    """
    import secrets
    return secrets.token_urlsafe(32)


def token_fingerprint(token: str) -> str:
    """A short, non-reversible tag for logs.

    EXISTS SO THE TOKEN ITSELF NEVER REACHES A LOG LINE. A feed URL in an access log is
    the paid product in an access log, and logs get pasted into support threads.
    """
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()[:12]
