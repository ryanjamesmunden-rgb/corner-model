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
import re

SERVER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "server.py")
with open(SERVER) as fh:
    SRC = fh.read()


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
        loop = body.index("for fid, doc in priced.items():")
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
        body = _value_board_body()
        line = next(l for l in body.splitlines() if "X-Value-Trimmed" in l)
        assert 'counts.get("not_modelled", 0)' in line
