"""The streak post, as it goes to Twitter and Telegram.

WHY A MODULE AND NOT A SCRIPT. The same post gets written several times a week, and the
parts that go wrong are the parts a human retypes: a model price copied off the wrong
rung, a date left on a one-day card, a flag guessed from a league name. Everything here
reads the streaks endpoint's own rows, so a column is either in the data or it is absent
from the post.

WHAT A ROW CLAIMS. `6/6` is the team's hit rate over the window that was asked for, and
the run beside it is the live streak. They are not the same number: a side can be 5/5 in
its last five and on a run of eighteen. The run is the longer claim and the one worth
leading with.

THE MODEL PRICE IS NOT AN OFFER. `fair_odds` is this app's own number for the streak's
line on the team's next fixture. Printing it beside a bookmaker's price is the point —
the reader sees both and decides. Printing it ALONE, with no book price, is a statement
about the model and nothing else, which is why `odds` and `ev` are blank rather than
filled with the fair price when no quote exists. A post that silently substituted one for
the other would read as an available bet that nobody is offering.
"""
import math
from datetime import datetime, timezone
from typing import Dict, List, Optional
import zoneinfo

from leagues_meta import CUP_META, LEAGUE_META

LONDON = zoneinfo.ZoneInfo("Europe/London")

FLAGS = {
    "Argentina": "🇦🇷", "Australia": "🇦🇺", "Austria": "🇦🇹", "Belgium": "🇧🇪",
    "Brazil": "🇧🇷", "Denmark": "🇩🇰", "England": "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "Europe": "🇪🇺",
    "France": "🇫🇷", "Germany": "🇩🇪", "Greece": "🇬🇷", "Italy": "🇮🇹",
    "Japan": "🇯🇵", "Netherlands": "🇳🇱", "Norway": "🇳🇴", "Poland": "🇵🇱",
    "Portugal": "🇵🇹",
    "Scotland": "🏴󠁧󠁢󠁳󠁣󠁴󠁿", "Spain": "🇪🇸", "Sweden": "🇸🇪", "Switzerland": "🇨🇭",
    "Turkey": "🇹🇷", "USA": "🇺🇸",
}

#: Rows per post. Past this a Telegram message scrolls and a tweet will not fit at all.
MAX_ROWS = 12

#: THE LINE HAS TO BE WORTH REACHING. A run is measured at the lowest line it never
#: missed, so the unfiltered board fills with 3+ runs that the model prices at 1.03 to
#: 1.27 — Bayern, Benfica, Arsenal, all 5/5, none of it a statistic anybody would save.
#: The same floor the stats list already advertises ("all these lines are 1.50 odds or
#: higher") is the honest cut here: below it the run says the side turns up, not that it
#: does anything unusual.
MIN_MODEL_PRICE = 1.50

#: EXCEPT THAT A LONG ENOUGH RUN CARRIES ITS OWN SHORT PRICE. Heracles 5+ in seventeen
#: straight is the best number on the board and the model prices it 1.29, so a flat 1.50
#: floor would throw out the one row most worth posting. Ten is where a run stops being
#: the line being easy and starts being the side: at 1.29 a side clears that line about
#: 78% of the time, and ten in a row at 78% is a 1-in-12 stretch, while five in a row is
#: better than even money and happens to somebody every week.
LONG_RUN = 10

SITE = "thecornermodel.com/streaks"


def flag_for(league_id: Optional[str]) -> str:
    meta = LEAGUE_META.get(league_id or "") or CUP_META.get(league_id or "") or {}
    return FLAGS.get(meta.get("country") or "", "⚽")


def kickoff(row: dict) -> Optional[datetime]:
    nf = row.get("next_fixture") or {}
    try:
        return datetime.fromisoformat(str(nf.get("date")).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _num(v) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) else None


def run_length(row: dict) -> int:
    return int(((row.get("streak") or {}).get("length")) or 0)


def rarity(row: dict) -> float:
    """How unlikely this run is: -log10 of the chance of it, bigger meaning rarer.

    NEITHER THE RUN NOR THE LINE ALONE RANKS THESE ROWS, and both of the obvious sorts
    were tried here first and thrown out. By model price the long shots lead, and a long
    line is where a run means least. By run length the trivial lines lead: a run is
    measured at the lowest line it never missed, so the top of that list was Bayern 3+ and
    Benfica 3+, priced 1.03 and 1.05, on runs nobody would save.

    What separates them is the two together. At 1.03 a side clears its line 97% of the
    time, so even forty in a row is an even-money stretch; at 3.60 it clears 28% of the
    time and six in a row is one chance in two thousand. Six at 3.60 is therefore a far
    bigger statistic than forty at 1.03, and no single column says that.

    THIS IS A RANKING NUMBER, NOT A PROBABILITY. It applies the model's chance for the
    side's NEXT fixture to a run played against other opponents, and it treats the games
    as independent, which corner counts are not. It is honest enough to order a post by
    and nowhere near honest enough to print.
    """
    p = _num((row.get("projection") or {}).get("prob"))
    n = run_length(row)
    if not p or p <= 0 or n <= 0:
        return 0.0
    return -n * math.log10(min(p, 99.999) / 100.0)


def rank_key(row: dict):
    """Rarest run first, then the longer run, then the biggest hit rate."""
    hits, window = row.get("hits") or 0, row.get("window") or 1
    return (-rarity(row), -run_length(row), -(hits / window))


def eligible(row: dict, now: Optional[datetime] = None) -> bool:
    """A row the post can carry: a live run, a named line, a game to play, a real line.

    An unpriced row is KEPT: most streak rows have no bookmaker quote, and dropping them
    would cut the post to a handful. A row the model cannot price at all is dropped,
    because then there is no way to tell a hard line from a trivial one.

    The line must be worth reaching OR the run long enough to speak for itself.
    """
    now = now or datetime.now(timezone.utc)
    if (row.get("streak") or {}).get("status") != "active":
        return False
    if not row.get("line_label") or not row.get("name"):
        return False
    fair = _num((row.get("projection") or {}).get("fair_odds"))
    if fair is None:
        return False
    if fair < MIN_MODEL_PRICE and run_length(row) < LONG_RUN:
        return False
    k = kickoff(row)
    return bool(k and k > now)


def render_row(row: dict, with_date: bool = True) -> str:
    """One line of the post. Columns the data cannot fill are left out, not guessed."""
    pj = row.get("projection") or {}
    fair, book, ev = (_num(pj.get("fair_odds")), _num(pj.get("book_odds")),
                      _num(pj.get("ev")))
    # THE RUN, NOT THE WINDOW. The endpoint is asked for sides that went 5 from their
    # last 5, so `hits`/`window` reads "5/5" on every row and says only which question was
    # asked. The live run is the claim — Heracles is 5/5 in its last five AND unbeaten at
    # the line for nineteen — and printing the window where the run belongs turned a
    # nineteen-game streak into the same row as everybody else's five.
    run = run_length(row)
    bits = [f"{flag_for(row.get('league_id'))} {row['line_label']} {row['name']}",
            f"{run}/{run}"]
    if with_date:
        k = kickoff(row)
        if k:
            bits.append(f"📅 {k.astimezone(LONDON):%a %H:%M}")
    head = "🚩 " + " ".join(bits)

    # THE BOOK PRICE AND THE EV TRAVEL TOGETHER OR NOT AT ALL. An EV is a comparison
    # between the model and a quote; printed without the quote it is a number the reader
    # cannot check and cannot bet.
    #
    # A PRICED ROW BREAKS, AN UNPRICED ONE DOES NOT. Three numbers plus a date runs past
    # the width of a phone and wraps wherever the client decides, which puts the break
    # mid-figure. A row carrying only the model price is short enough to stay on one line,
    # and giving it a second line holding one number would look like a missing quote.
    if book is None:
        return head if fair is None else f"{head} {fair:.2f}"
    mark = "✅" if (ev is not None and ev >= 0) else "❌"
    price = f"{fair:.2f} 📉 {book:.2f}" if fair is not None else f"📉 {book:.2f}"
    return f"{head}\n{price} {mark}" + (f" {ev:+.0f}%" if ev is not None else "")


def render(rows: List[dict], with_date: bool = True, total: Optional[int] = None,
           now: Optional[datetime] = None) -> str:
    """The whole post.

    `with_date` is the one-day / whole-week switch: a card of today's games repeats the
    same date on every line, which is noise, while a week's card is unreadable without it.
    """
    picked = sorted([r for r in rows if eligible(r, now)], key=rank_key)[:MAX_ROWS]
    header = ["🔥 Corner streak finder (highest stats overall)"]
    cols = ["Line & team", "Streak"]
    if with_date:
        cols.append("Date")
    cols.append("Model price")
    header.append("🚩 " + " / ".join(cols))
    # The second header line describes the second ROW line, so it appears only when some
    # row actually breaks — otherwise it promises an odds column the post does not have.
    if any((r.get("projection") or {}).get("book_odds") is not None for r in picked):
        header.append("📊 Model 📉 Best odds / EV")
    body = [render_row(r, with_date) for r in picked]
    more = (total if total is not None else len(rows)) - len(picked)
    tail = [f"+{more} more on the site {SITE}"] if more > 0 else [SITE]
    return "\n".join(header + [""] + body + [""] + tail)


def summary(rows: List[dict], now: Optional[datetime] = None) -> Dict[str, int]:
    """What the post could and could not say, for the caller to report honestly."""
    live = [r for r in rows if eligible(r, now)]
    return {
        "rows": len(rows),
        "eligible": len(live),
        "priced": sum(1 for r in live
                      if (r.get("projection") or {}).get("book_odds") is not None),
        "modelled": sum(1 for r in live
                        if (r.get("projection") or {}).get("fair_odds") is not None),
    }
