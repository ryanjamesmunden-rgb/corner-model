"""Which bookmaker is actually worth an account, measured over every market on file.

THE QUESTION THE BOARD COULD NOT ANSWER. Every row already names the book with the best
price, and BookOdds opens to show what the others quoted — so "who is best on THIS line"
has been answered for a while. What nobody could see was the pattern: across a whole
weekend, which books keep turning up on top, which keep turning up at the bottom, and what
it costs to be the kind of person who only has two accounts.

That is a different question and it is the one that decides where somebody opens an
account, so it gets its own section rather than being inferred by reading forty rows.

THE NUMBER THAT MATTERS IS NOT "TIMES BEST". A book can be best twice out of forty and be
an excellent account to hold, because the other thirty-eight times it was a tick behind;
and a book can be best six times and be a bad one, because the rest of the time it is
miles off. So the headline here is `cost_vs_best`: over the markets this book quotes, the
average amount given up by taking its price instead of the best available. A book at 1.5%
is a fine single account. A book at 9% is costing a point and a half of edge on every bet.

WHAT THIS IS NOT. It is not a claim about which book will be best on the next fixture, and
nothing here is a betting signal — it is a description of prices already fetched. It also
cannot see books the aggregator does not carry, and it is weighted by whatever the feed
happened to price, so a book quoting only the busiest fixtures looks better than one
quoting everything. `markets` rides with every row so that is visible rather than hidden.

TIES COUNT FOR EVERY BOOK THAT HOLDS THEM. Three books level at the top are three books
that were best, not one winner and two losers — anything else would make a book look worse
for agreeing with the market.

Pure functions. No database, no HTTP.
"""
from typing import Dict, Iterable, List, Optional

#: Fewest markets a book must be quoted on before it is ranked at all. Below this the
#: percentages are noise: a book seen three times and best twice reads as 67%, which would
#: sit above every real book on the table. Unranked books are still returned, flagged
#: `thin`, because "we barely see this book" is itself worth knowing.
MIN_MARKETS = 20


def _num(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


def tally(docs: Iterable[dict], keys: Optional[set] = None) -> List[dict]:
    """Per-bookmaker counts over every market in `docs`.

    `docs` are feed documents carrying `quoted`: {market_key: {book: price}}.
    `keys` optionally restricts to the market keys actually shown on a board, so the
    table describes the prices somebody is looking at rather than every line ever stored.

    A market quoted by only one book is SKIPPED ENTIRELY, not counted as a win for it.
    There is no best and no worst in a market of one — recording it as a win would hand
    the top of the table to whichever book quotes the most obscure lines alone.
    """
    stats: Dict[str, dict] = {}
    markets = 0
    for doc in docs or []:
        quoted = (doc or {}).get("quoted") or {}
        for key, prices in quoted.items():
            if keys is not None and key not in keys:
                continue
            rows = {b: _num(p) for b, p in (prices or {}).items()}
            rows = {b: p for b, p in rows.items() if p is not None}
            if len(rows) < 2:
                continue
            markets += 1
            best, worst = max(rows.values()), min(rows.values())
            for book, price in rows.items():
                s = stats.setdefault(book, {
                    "book": book, "markets": 0, "best": 0, "worst": 0, "behind": 0.0})
                s["markets"] += 1
                # `>=` on purpose: see the module note on ties.
                if price >= best:
                    s["best"] += 1
                if price <= worst:
                    s["worst"] += 1
                s["behind"] += (best / price - 1) * 100.0

    out = []
    for s in stats.values():
        n = s["markets"]
        out.append({
            "book": s["book"],
            "markets": n,
            "best": s["best"],
            "worst": s["worst"],
            "best_pct": round(s["best"] / n * 100, 1) if n else None,
            "worst_pct": round(s["worst"] / n * 100, 1) if n else None,
            # THE HEADLINE. What holding only this account costs against always taking
            # the best price, averaged over the markets it quotes.
            "cost_vs_best": round(s["behind"] / n, 2) if n else None,
            "thin": n < MIN_MARKETS,
        })
    # Cheapest first among ranked books; thin ones last whatever their percentages, so a
    # book seen four times cannot head the table. Name breaks ties so the order is stable.
    out.sort(key=lambda r: (r["thin"], r["cost_vs_best"], r["book"]))
    return out


def summary(rows: List[dict], markets_seen: int = 0) -> dict:
    """The sentence above the table, and the figures it needs.

    `best_account` is the cheapest ranked book — the one single account that gives up
    least. `spread_cost` is the gap between the cheapest and the dearest ranked book,
    which is the real answer to "does it matter where I bet".
    """
    ranked = [r for r in rows if not r["thin"]]
    if not ranked:
        return {"books": len(rows), "ranked": 0, "markets": markets_seen,
                "best_account": None, "worst_account": None, "spread_cost": None}
    cheap, dear = ranked[0], ranked[-1]
    return {
        "books": len(rows),
        "ranked": len(ranked),
        "markets": markets_seen,
        "best_account": {"book": cheap["book"], "cost_vs_best": cheap["cost_vs_best"],
                         "best_pct": cheap["best_pct"], "markets": cheap["markets"]},
        "worst_account": {"book": dear["book"], "cost_vs_best": dear["cost_vs_best"],
                          "worst_pct": dear["worst_pct"], "markets": dear["markets"]},
        "spread_cost": round(dear["cost_vs_best"] - cheap["cost_vs_best"], 2),
    }


def market_count(docs: Iterable[dict], keys: Optional[set] = None) -> int:
    """Markets with at least two books, which is what the table is computed over."""
    n = 0
    for doc in docs or []:
        for key, prices in ((doc or {}).get("quoted") or {}).items():
            if keys is not None and key not in keys:
                continue
            good = [p for p in (prices or {}).values()
                    if isinstance(p, (int, float)) and not isinstance(p, bool) and p > 0]
            if len(good) >= 2:
                n += 1
    return n
