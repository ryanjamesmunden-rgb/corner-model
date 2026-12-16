"""Where a fixture already ranks on the boards, so the page can say so at the top.

THE PROBLEM THIS SOLVES. A fixture page is long. A reader who does not already know the
site has to scroll past the suggestion panel, the competition note, the distribution
chart, two team reads, the pick context, the ladders and the head-to-head before
reaching the section that would have told them this game is the second-highest projected
total on the board. The boards already know that. The page did not say it.

WHY THIS IS A LOOKUP AND NOT A CALCULATION. Every board here is prebuilt and already in
front of the reader elsewhere on the site, so a placement is a position in a list that
exists. Recomputing any of it would be a second opinion that could disagree with the
board it claims to quote -- the failure mode that matters, because the whole value of
"2nd of 41 on projected corners" is that the reader can go and check.

Pure on purpose: `placements_for` takes the rows and returns the answer, so the rule can
be tested without a database or a rebuild.
"""

from typing import Dict, List, Optional

#: Nothing outside the top of a board is worth a badge. A reader told that their game is
#: 38th of 41 has been given a number, not a reason to read on, and a chip on every
#: fixture is a chip nobody sees.
TOP_N = 20

#: Inside this, the placement is the headline rather than a footnote. Matches how the
#: boards themselves are read -- the first ten are the ones that get posted.
STRONG_N = 10


def _fixture_id(row: dict) -> Optional[str]:
    """The fixture a board row is about.

    Team-shaped boards (streaks, perfect games) name it under `next_fixture`; a
    fixture-shaped board names it directly. Both appear here, and a row carrying neither
    is skipped rather than guessed at.
    """
    if not isinstance(row, dict):
        return None
    direct = row.get("fixture_id")
    if direct:
        return str(direct)
    nf = row.get("next_fixture") or {}
    fid = nf.get("fixture_id") if isinstance(nf, dict) else None
    return str(fid) if fid else None


def rank_board(rows, board: str, label: str, href: str, top_n: int = TOP_N) -> Dict[str, dict]:
    """One board's rows, as a map from fixture id to its best placement on that board.

    IN BOARD ORDER, NOT RE-SORTED. The rank a reader is promised is the position they
    will find when they open the board, so the order the board was built in is the only
    order that can be quoted. Re-sorting here by some field of our own would produce a
    number that is right about the data and wrong about the page.

    THE BEST OF A FIXTURE'S ROWS, because a board is a list of TEAMS and both sides of a
    game can be on it. Two chips for one fixture says the same thing twice; the higher
    placement is the one worth saying.

    `of` is the whole board's length, not the truncated top: "3rd of 41" is a claim about
    a field of 41, and "3rd of 20" would quietly overstate it.
    """
    out: Dict[str, dict] = {}
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    total = len(rows)
    for i, row in enumerate(rows):
        if i >= top_n:
            break
        fid = _fixture_id(row)
        if not fid or fid in out:
            continue
        out[fid] = {"board": board, "label": label, "href": href,
                    "rank": i + 1, "of": total, "strong": i < STRONG_N}
    return out


def flatten_days(board) -> List[dict]:
    """A day-grouped board as one list, earliest day first.

    `fixture_board` is built as `{"days": [{"day": ..., "fixtures": [...]}]}` and its
    rank is a position within a day, not across the week -- so the days are concatenated
    in the order the board shows them and the position is read off the result, which is
    the order a reader scrolling that page actually meets them in.
    """
    if isinstance(board, list):
        return [r for r in board if isinstance(r, dict)]
    days = (board or {}).get("days") if isinstance(board, dict) else None
    out: List[dict] = []
    for day in days or []:
        out.extend([f for f in (day or {}).get("fixtures") or [] if isinstance(f, dict)])
    return out


def placements_for(fixture_id: str, boards: List[dict]) -> List[dict]:
    """Every placement this fixture holds, strongest first.

    `boards` is a list of {rows, board, label, href} in no particular order; the result
    is sorted by rank so the best claim leads, with the board name breaking a tie so the
    order is stable between requests rather than following dict iteration.
    """
    if not fixture_id:
        return []
    found = []
    for b in boards or []:
        hit = rank_board(flatten_days(b.get("rows")), b.get("board", ""),
                         b.get("label", ""), b.get("href", "")).get(str(fixture_id))
        if hit:
            found.append(hit)
    return sorted(found, key=lambda p: (p["rank"], p["board"]))
