"""The value board's work ceiling — read off the source, because server.py will not import.

WHY A CAP EXISTS AT ALL. /value-board builds a FULL MODEL for every priced fixture inside
the window and applies `limit` on its last line, so a request for forty rows pays for every
fixture regardless. The page's own first load sends days "all" and floor "-100", which is
the most expensive request the endpoint can be given. Measured 18 December 2026: 182
fixtures priced inside three days at ~35 rungs each, and /api/verified over the same shape
of work took 96.8 seconds — on a tenth of a CPU, which the gateway answers with a 502. The
board was unreachable on the one screen people open it from.

WHAT THESE TESTS ARE FOR. Three ways to get the fix wrong, none of which any other test
would notice, because all three leave a board that still returns rows:

  THE CAP PLACED AFTER THE MODEL BUILD. It would read as a cap, trim the same rows, pass
  every assertion about output — and save nothing at all, because the cost it exists to
  bound has already been paid by the time it runs. This is the test that matters.

  A TRIMMED ROW DROPPED RATHER THAN LABELLED. The endpoint's standing promise, written out
  at length in its docstring, is that a stored price never disappears without saying why —
  "five ways for a price to vanish, all of them producing the same empty screen". A cap
  that `continue`s silently is a sixth.

  THE COUNT NOT REACHING THE BROWSER. A cross-origin header is unreadable unless it is
  named in expose_headers, so the board would be trimmed, say so in a header nobody can
  read, and look complete.
"""
import os
import pathlib
import re

SERVER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "server.py")
with open(SERVER) as fh:
    SRC = fh.read()


ROOT = pathlib.Path(__file__).resolve().parents[2]
CAP = int(re.search(r"^VALUE_MODEL_CAP = (\d+)$", SRC, re.M).group(1))


def _note() -> str:
    """The not_modelled note as the source spells it.

    Read from the source rather than imported, so this also checks that the number a
    reader is shown is the one the loop enforces — the note interpolates the constant."""
    start = SRC.index('"not_modelled":')
    return SRC[start:SRC.index('"no_fixture"', start)]


def _fn_source(name: str) -> str:
    """The text of a module-level def, from its line to the next top-level statement."""
    start = SRC.index(f"\ndef {name}(") + 1
    rest = SRC[start:]
    end = len(rest)
    for i, line in enumerate(rest.splitlines(keepends=True)):
        if i and line[:1] not in ("", " ", "\t", "\n", "#"):
            end = sum(len(x) for x in rest.splitlines(keepends=True)[:i])
            break
    return rest[:end]


def _value_board_body() -> str:
    """The text of the value_board endpoint, from its decorator to the next one."""
    start = SRC.index('@api_router.get("/value-board")')
    end = SRC.index("@api_router.", start + 10)
    return SRC[start:end]


class TestTheCeiling:
    def test_the_cap_is_a_positive_int(self):
        m = re.search(r"^VALUE_MODEL_CAP = (\d+)$", SRC, re.M)
        assert m, "VALUE_MODEL_CAP is gone, so nothing bounds the board's work"
        assert int(m.group(1)) > 0

    def test_the_cap_is_checked_before_a_model_is_built(self):
        """THE WHOLE POINT. A ceiling below `fixture_model_from` trims the same rows and
        saves nothing: the model is the cost, and by then it has been paid. The window
        filter above it carries the same reasoning in its own comment, and this is the
        second half of that fix."""
        body = _value_board_body()
        guard = body.index("if modelled >= VALUE_MODEL_CAP:")
        build = body.index("model = fixture_model_from(")
        assert guard < build, "the ceiling is below the model build and so costs nothing"

    def test_the_counter_advances_only_when_a_model_is_actually_built(self):
        """Incrementing it on rows that return early — no fixture, outside the window,
        no teams — would spend the budget on fixtures that never cost a model, and a
        board asked for one day would trim itself for no reason."""
        body = _value_board_body()
        assert body.count("modelled += 1") == 1
        bump = body.index("modelled += 1")
        build = body.index("model = fixture_model_from(")
        between = body[bump:build]
        assert "continue" not in between, \
            "something can still return early between the bump and the build"

    def test_the_counter_starts_at_zero_before_the_loop(self):
        body = _value_board_body()
        init = body.index("modelled = 0")
        # The loop is `for fid in sorted(priced, key=_kick)` — it was
        # `for fid, doc in priced.items()` until the cap was ordered by kick-off, and
        # anchoring on the old text here is how that change nearly went unchecked.
        loop = body.index("for fid in sorted(priced")
        assert init < loop


class TestATrimmedRowStillSpeaks:
    def test_not_modelled_is_a_known_status(self):
        assert '"not_modelled"' in SRC
        order = re.search(r"VALUE_STATUS_ORDER = \[(.*?)\]", SRC, re.S).group(1)
        assert "not_modelled" in order, \
            "an unordered status sorts to 99 and lands below the dead rows"

    def test_it_sorts_above_the_orphans_and_below_everything_real(self):
        """A fixture that is priced and playable is worth more to a reader than a price
        whose fixture no longer exists, and less than any row that got a model."""
        order = [s.strip().strip('"') for s in
                 re.search(r"VALUE_STATUS_ORDER = \[(.*?)\]", SRC, re.S).group(1).split(",")
                 if s.strip()]
        assert order.index("not_modelled") < order.index("no_fixture")
        assert order.index("not_modelled") > order.index("ok")

    def test_it_carries_a_note_that_names_the_way_out(self):
        """The note is the whole difference between a trimmed board and a broken one: it
        has to tell the reader that narrowing the window prices the rest."""
        note = re.search(r'"not_modelled": (.*?)\n    #', SRC, re.S).group(1)
        assert "Priced" in note
        assert "window" in note or "day" in note

    def test_the_trimmed_row_keeps_the_fields_a_reader_identifies_it_by(self):
        """`{**row, "status": ...}` rather than a bare dict, so the fixture still has its
        name, league and price count. A row that cannot be recognised is a row that may
        as well have been dropped."""
        body = _value_board_body()
        assert '{**row, "status": "not_modelled"}' in body


class TestTheCountReachesTheBrowser:
    def test_the_header_is_set(self):
        assert 'response.headers["X-Value-Trimmed"]' in _value_board_body()

    def test_the_header_is_exposed_to_cors(self):
        """Without this the browser cannot read it, so the board is trimmed silently and
        looks complete — the exact failure the endpoint is written against."""
        expose = re.search(r"expose_headers=\[(.*?)\]", SRC, re.S).group(1)
        assert "X-Value-Trimmed" in expose

    def test_zero_is_sent_rather_than_omitted(self):
        """"The board is complete" and "this backend does not count" are different
        answers, and the UI distinguishes them by whether the header parses as a number."""
        # Scoped to the live path: the prebuilt board counts its own rows instead, and
        # finding that line first said nothing about this one.
        body = _value_board_body()
        live = body[body.index("# NEWEST FIRST"):]
        line = next(l for l in live.splitlines() if "X-Value-Trimmed" in l)
        assert 'counts.get("not_modelled", 0)' in line

class TestTheCapIsSizedByWhatFits:
    """160 WAS NOT A CAP, IT WAS THE WHOLE BOARD. Paired with the 45-second client timeout
    added the day before, it guaranteed failure: measured against production on 19
    December, /api/verified — the same per-fixture modelling — answered in 66.2s over one
    day, 92.4s over three and 95.0s over seven, and the page's own first load is the
    seven-day one. The board reported "timed out" on every load."""

    def test_the_cap_fits_inside_the_clients_patience(self):
        # Not a magic number: the page asks for 40 rows, and the cap has to leave room for
        # rows that are shaped and never make the shortlist without going so wide that the
        # request cannot finish.
        assert 40 <= CAP <= 80

    def test_the_client_allows_longer_than_the_board_takes(self):
        # A timeout below the board's measured cost is not a safeguard, it is a guarantee
        # of failure — which is exactly what 45000 became.
        api = (ROOT / "frontend" / "src" / "lib" / "api.js").read_text()
        call = api[api.index("  valueBoard: ("):]
        call = call[:call.index("bookTable")]
        ms = int(re.search(r"timeout: (\d+)", call).group(1))
        assert ms >= 90000, ms

    def test_the_reader_is_told_why_a_long_load_is_long(self):
        # 120 seconds of silent spinner is a broken page whatever it is doing.
        board = (ROOT / "frontend" / "src" / "components" / "ValueBoard.jsx").read_text()
        assert 'data-testid="value-slow"' in board
        assert "setSlow(true)" in board
        assert "clearTimeout(slowTimer)" in board


class TestTheCapKeepsTheSoonestGames:
    """A CAP IN FETCH ORDER DROPS TONIGHT'S GAMES. `priced` arrives in the order prices
    were fetched, newest first, which has nothing to do with when the games are played —
    a ladder pulled an hour ago for a fixture six days out sits ahead of a game kicking
    off in two hours. Capped that way the board keeps an arbitrary 60 of 172 and silently
    omits the ones a reader is about to bet on."""

    def test_the_loop_is_ordered_by_kick_off(self):
        src = _value_board_body()
        assert "for fid in sorted(priced, key=_kick)" in src

    def test_the_order_is_read_from_the_fixture_not_the_price(self):
        src = _value_board_body()
        kick = src[src.index("def _kick("):src.index("modelled = 0")]
        assert "fixtures.get(fid)" in kick
        assert '"date"' in kick

    def test_a_fixtureless_price_sorts_last_and_costs_nothing(self):
        # It becomes a `no_fixture` row before the cap is reached, so it must not be able
        # to sort ahead of a real game and eat a model.
        src = _value_board_body()
        kick = src[src.index("def _kick("):src.index("modelled = 0")]
        assert "9999" in kick

    def test_the_note_names_what_the_cap_actually_keeps(self):
        # "had already modelled its fill of fixtures" described an arbitrary 60. With the
        # order fixed the note can say something a reader can act on.
        note = _note()
        assert "kick-off" in note
        # INTERPOLATED, NOT TYPED. A note naming a literal 60 beside a constant somebody
        # later sets to 40 is a board lying about its own limit, and nothing would catch
        # it — so the test requires the constant itself rather than today's number.
        assert "{VALUE_MODEL_CAP}" in note
        assert CAP > 0

    def test_all_upcoming_asks_for_more_than_seven_days(self):
        # The label promised everything and the request asked for seven, because
        # within_days defaults to 7 on the server rather than to no horizon.
        q = (ROOT / "frontend" / "src" / "lib" / "valueQuery.js").read_text()
        assert "ALL_UPCOMING_DAYS = 30" in q
        assert "params.within_days = ALL_UPCOMING_DAYS" in q

class TestTheFirstPaintIsPrebuilt:
    """CAPPING THE WORK WAS NOT ENOUGH AND WAS NEVER GOING TO BE. Asked what the board
    showed after a minute, the answer was "spinner, no message" — the honest state of a
    request nobody will sit through, whether or not it eventually answers. A board worth
    reading has to be there when the tab opens."""

    def test_the_screen_is_registered(self):
        # Unregistered, the builder is dead code and the cache read never finds anything:
        # the board silently goes back to the live path and the spinner comes back.
        assert "VALUE_SCREEN: _screen_value_board" in SRC

    def test_the_preset_is_what_the_page_actually_sends(self):
        # boardParams("all", "-100") -> within_days 30, min_ev -100. If the page's first
        # paint and the prebuilt board ever disagree by one parameter, the cache is never
        # hit and nothing says so — the board just goes quietly back to a spinner.
        q = (ROOT / "frontend" / "src" / "lib" / "valueQuery.js").read_text()
        all_days = int(re.search(r"ALL_UPCOMING_DAYS = (\d+)", q).group(1))
        assert int(re.search(r"^VALUE_SCREEN_DAYS = (\d+)$", SRC, re.M).group(1)) == all_days
        board = (ROOT / "frontend" / "src" / "components" / "ValueBoard.jsx").read_text()
        floor = re.search(r'useState\("(-?\d+)"\)', board[board.index("const [floor"):]).group(1)
        assert float(re.search(r"^VALUE_SCREEN_FLOOR = (-?[\d.]+)$", SRC, re.M).group(1)) == float(floor)

    def test_the_build_asks_for_the_preset(self):
        build = SRC[SRC.index("async def _screen_value_board"):SRC.index("# The streak board's three venue tabs")]
        for const in ("VALUE_SCREEN_DAYS", "VALUE_SCREEN_FLOOR", "VALUE_SCREEN_ROWS"):
            assert const in build, const
        # user={} stands in for a member; the gate is still require_member on the endpoint.
        assert "user={}" in build

    def test_only_an_exact_match_is_served(self):
        """EVERY ONE OF THESE CHANGES THE ANSWER, not the presentation. `day` and
        `league_id` drop fixtures before they are modelled, `min_ev` decides which rung
        becomes a row's `best`, and explain/ladder return a different shape entirely.
        A near-match would hand back a plausible board for a question nobody asked."""
        body = _value_board_body()
        gate = body[body.index("_preset = ("):body.index("cached = await _screen(VALUE_SCREEN)")]
        for guard in ("explain", "ladder", "league_id",
                      "within_days == VALUE_SCREEN_DAYS",
                      "float(min_ev) == VALUE_SCREEN_FLOOR"):
            assert guard in gate, guard

    def test_the_cache_is_read_before_any_price_is_loaded(self):
        body = _value_board_body()
        assert body.index("_screen(VALUE_SCREEN)") < body.index("db.odds.find")

    def test_the_gate_respects_cache_ok(self):
        # The builder calls this very endpoint. Without _cache_ok the build would read the
        # screen it is itself building.
        body = _value_board_body()
        assert "_cache_ok() and (_exact or _day_hit)" in body

    def test_an_empty_board_is_not_served_from_cache(self):
        # `if cached:` rather than `is not None`: an empty list falls through to the live
        # path, so a board built during a quiet window cannot report "you have priced
        # nothing" for a day that has since filled up.
        body = _value_board_body()
        assert "if cached:" in body

    def test_limit_is_still_applied_to_the_cached_rows(self):
        body = _value_board_body()
        cached = body[body.index("if cached:"):body.index("# NEWEST FIRST")]
        assert "cached[:max(1, min(limit, 100))]" in cached


class TestACachedPriceSaysHowOldItIs:
    """THE OBLIGATION PREBUILDING CREATES. Every other prebuilt board here is a record of
    games already played, where hours of staleness change nothing. This one is a list of
    LIVE PRICES, and an edge is a claim about a price — a board quietly showing this
    morning's number as current is worse than a slow board, because it is wrong rather
    than late."""

    def test_the_build_time_is_sent(self):
        body = _value_board_body()
        assert "X-Value-Built-At" in body

    def test_the_header_is_exposed_to_the_browser(self):
        # A header a cross-origin reader cannot see is a header that does not exist.
        expose = re.search(r"expose_headers=\[(.*?)\]", SRC, re.S).group(1)
        assert "X-Value-Built-At" in expose

    def test_it_is_only_sent_for_a_cached_board(self):
        # A live build is current by definition, and stamping it would invite a reader to
        # worry about an age that is always zero.
        body = _value_board_body()
        cached = body[body.index("if cached:"):body.index("# NEWEST FIRST")]
        assert "X-Value-Built-At" in cached
        assert "X-Value-Built-At" not in body[body.index("# NEWEST FIRST"):]

    def test_the_client_reads_it(self):
        api = (ROOT / "frontend" / "src" / "lib" / "api.js").read_text()
        assert '"x-value-built-at"' in api
        assert "body.builtAt" in api

    def test_the_board_shows_it(self):
        board = (ROOT / "frontend" / "src" / "components" / "ValueBoard.jsx").read_text()
        assert 'data-testid="value-built-at"' in board
        assert "priceAge(builtAt)" in board


class TestADayIsTheCachedBoardFiltered:
    """"TAKES AGES TO SHOW TODAY" — the day picker fell straight through the cache gate.

    It is also the most-asked question this board gets, because the picker is how the
    channel card is posted: a cumulative window carries Saturday's games into Sunday's
    post, so the day is picked every time a card goes out."""

    def test_the_gate_admits_a_day(self):
        body = _value_board_body()
        gate = body[body.index("_preset = ("):body.index("cached = await _screen(VALUE_SCREEN)")]
        assert "_day_hit = _preset and bool(day)" in gate
        assert "(_exact or _day_hit)" in gate

    def test_a_day_does_not_have_to_match_the_horizon(self):
        """The live path's day branch is an `elif`, so a request carrying a day ignores
        within_days — and the page sends none with one, which would read as the server's
        default 7 and never match."""
        body = _value_board_body()
        gate = body[body.index("_preset = ("):body.index("cached = await _screen(VALUE_SCREEN)")]
        preset = gate[gate.index("_preset = ("):gate.index("# `within_days` is only")]
        assert "within_days" not in preset
        assert "_exact = _preset and not day and within_days == VALUE_SCREEN_DAYS" in gate

    def test_the_floor_still_has_to_match(self):
        """min_ev decides which rung becomes a row's `best`, so it cannot be re-derived
        from a board built at another floor. A day at a different floor must still fall
        through."""
        body = _value_board_body()
        preset = body[body.index("_preset = ("):body.index("_exact =")]
        assert "float(min_ev) == VALUE_SCREEN_FLOOR" in preset

    def test_a_day_the_cache_did_not_reach_falls_through(self):
        """The board models in kick-off order to VALUE_MODEL_CAP, so a day near the far
        end of the window can be entirely not_modelled. Serving that answers a question
        about Saturday's prices with "this board goes as far as the next 60 kick-offs" on
        every row — worse than the minute the live path takes to answer it properly."""
        src = _fn_source("_value_board_for_day")
        assert 'any(r.get("status") == "not_modelled" for r in mine)' in src
        assert "return None" in src

    def test_a_day_with_nothing_on_it_falls_through(self):
        # An empty filter result is "the cache has no row for that day", which is not the
        # same answer as "you priced nothing on it" and must not be served as one.
        assert "if not mine or" in _fn_source("_value_board_for_day")

    def test_non_matching_rows_are_restamped_not_dropped(self):
        """The live path restamps them `outside_window` and returns them, and the count
        under the board is read off those statuses."""
        src = _fn_source("_value_board_for_day")
        assert '"status": "outside_window"' in src

    def test_the_refiled_board_is_reordered(self):
        """Rows sort by status first, so restamping without re-sorting leaves the day's
        own rows behind a block of outside_window ones — and `limit` then slices the day
        off the board entirely."""
        assert "_value_finish(out)" in _fn_source("_value_board_for_day")

    def test_the_rows_are_copied_before_restamping(self):
        # The cached payload is shared between requests; mutating it in place would leave
        # one reader's day filter stamped on the next reader's board.
        src = _fn_source("_value_board_for_day")
        assert "dict(r)" in src


class TestOneOrderingForBothPaths:
    """Written twice they drift, and the drift is invisible: both paths return a plausible
    board, ordered differently, and nothing fails."""

    def test_the_live_path_uses_the_helper(self):
        assert "rows, counts = _value_finish(rows)" in _value_board_body()

    def test_the_sort_key_exists_once(self):
        assert SRC.count('CREDIBILITY_ORDER.get(\n') == 1 or SRC.count(
            '-(r["best"]["ev"] if r["best"] else 0)') == 1

    def test_the_helper_notes_every_row(self):
        src = _fn_source("_value_finish")
        assert "_orphan_note" in src and "VALUE_STATUS_NOTE.get" in src
