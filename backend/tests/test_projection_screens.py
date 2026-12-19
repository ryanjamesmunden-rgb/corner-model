"""The Projected Corners windows, and whether each one is prebuilt.

WHY THIS FILE EXISTS. "Projected corners isn't loading" on 18 December. /api/fixture-board
with days=7 — which runs the identical `_fixture_projections(7)` scan the page runs — did
not answer in 280 seconds: `http 000`, the connection never completed. The page's default
IS days=7, and `api.projections` carried no timeout, so the browser sat on "Projecting
every fixture…" forever with nothing to show. Third board with this exact shape, after
Perfect Games at 235s and the streak board at 213.8s.

The three windows registered here cover what the page opens on. These tests pin the four
things that silently break a cache of this kind: a name that does not match what the screen
was registered under, a gate that serves a cached board to a request it was not built for,
a sort served from a board built under a different one, and a rank carried across.
"""
import ast
import inspect
import os
import pathlib
import re
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server as s  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "pages" / "Projections.jsx"
API = ROOT / "frontend" / "src" / "lib" / "api.js"


def _projections_source() -> str:
    """The body of the endpoint, from its decorator to the next one."""
    src = (ROOT / "backend" / "server.py").read_text()
    start = src.index('@api_router.get("/projections")')
    rest = src[start + 10:]
    end = rest.index("@api_router.")
    return src[start:start + 10 + end]


class TestTheWindowsThePageOffers:
    def test_the_pages_default_is_prebuilt(self):
        # days=7 is what every first visit asks for, and the request that did not answer
        # in 280 seconds. If this is ever not a preset the fault returns in full.
        assert 7 in s.PROJECTION_PRESETS
        assert s._projection_screen_name(7) == "projections_7d"

    def test_the_presets_are_the_head_of_the_pages_own_list(self):
        # DAYS in Projections.jsx is [3, 7, 14, 21, 28]. The first three are prebuilt; the
        # two long windows fall through on purpose, since a reader who widens to 28 days
        # has asked for something rarer than it costs to keep warm. This pins the overlap
        # so a reordering of the page's chips cannot quietly orphan the cache.
        days = re.search(r"const DAYS = \[([^\]]+)\]", PAGE.read_text()).group(1)
        page = [int(d.strip()) for d in days.split(",")]
        assert page[:len(s.PROJECTION_PRESETS)] == list(s.PROJECTION_PRESETS)

    def test_there_are_exactly_three(self):
        assert len(s.PROJECTION_PRESETS) == 3
        assert len(set(s.PROJECTION_PRESETS)) == 3


class TestTheNames:
    def test_every_preset_has_a_name(self):
        for d in s.PROJECTION_PRESETS:
            assert s._projection_screen_name(d)

    def test_names_are_distinct(self):
        names = [s._projection_screen_name(d) for d in s.PROJECTION_PRESETS]
        assert len(set(names)) == len(names)

    def test_a_window_that_is_not_prebuilt_has_no_name(self):
        # None, not a made-up name: a name for a screen nobody registered sends the gate
        # into _screen() for a board that does not exist, which blocks and then 503s.
        for d in (1, 5, 21, 28, 30):
            assert s._projection_screen_name(d) is None

    def test_the_name_carries_no_sort(self):
        # THE SCAN DEPENDS ON THE WINDOW ALONE. Four sorts x three windows would be twelve
        # boards holding identical rows in different orders; the endpoint re-sorts instead.
        # A sort in the name is the sign that somebody has built the twelve.
        for d in s.PROJECTION_PRESETS:
            name = s._projection_screen_name(d)
            for sort in ("total", "edge", "home", "away"):
                assert sort not in name

    def test_every_name_is_registered_in_screens(self):
        for d in s.PROJECTION_PRESETS:
            assert s._projection_screen_name(d) in s.SCREENS

    def test_the_three_did_not_displace_an_existing_screen(self):
        for name in ("mismatches", "combined", "browse", "oddities", "fixture_board",
                     "perfect_7d_4of5"):
            assert name in s.SCREENS


class TestTheBuilders:
    def test_each_window_builds_its_own_board(self):
        # Closed over its argument — the bug this shape exists to stop is three builders
        # all holding the last loop variable, so every screen holds the 14-day board.
        builders = {s._projection_screen_name(d): s._screen_projections_for(d)
                    for d in s.PROJECTION_PRESETS}
        assert len(builders) == 3
        assert all(callable(b) for b in builders.values())

    def test_registry_entries_are_callable(self):
        for d in s.PROJECTION_PRESETS:
            assert callable(s.SCREENS[s._projection_screen_name(d)])

    def test_built_at_the_endpoints_own_ceiling(self):
        # `limit` is applied on the very last line of `projections`, so a board built at
        # the page's first page of 200 could never answer "show more". Built at the
        # ceiling, one board answers every limit the page asks for.
        src = _projections_source()
        builder = inspect.getsource(s._screen_projections_for)
        assert "PROJECTION_MAX_ROWS" in builder
        assert "PROJECTION_PAGE" not in builder
        assert "PROJECTION_MAX_ROWS" in src

    def test_built_as_a_member(self):
        # user={} is the member view. A board built for the signed-out view would be a
        # blurred board that every member then had to have rebuilt; built this way the
        # per-tier trim still happens on each request, through _preview.
        assert "user={}" in inspect.getsource(s._screen_projections_for)


class TestTheGate:
    """What the cached board may and may not answer. Each of these, wrong, returns a
    plausible board for a different question — the failure nobody reports as a bug."""

    def test_the_cache_is_read_before_the_scan(self):
        src = _projections_source()
        assert src.index("_screen(_screen_name)") < src.index("rows = await _fixture_projections(")

    def test_a_single_league_request_falls_through(self):
        # The screens are built with league_id=None. Serving one to a request narrowed to
        # a league would answer a different question in the right shape.
        src = _projections_source()
        gate = src[src.index("_screen_name = "):src.index("cached = await")]
        assert "league_id" in gate
        assert '"all"' in gate

    def test_the_gate_respects_cache_ok(self):
        # Without this the builder, which calls this very endpoint, reads the screen it is
        # itself building. _building_screen is the ContextVar that breaks the loop.
        src = _projections_source()
        assert "_cache_ok()" in src
        assert src.index("_cache_ok()") < src.index("rows = await _fixture_projections(")

    def test_an_empty_payload_is_not_served(self):
        # `cached.get("rows")` rather than `cached is not None`: a board built during a
        # quiet window holds no rows, and serving it would report "nothing is on" for a
        # window that has since filled up.
        src = _projections_source()
        assert 'cached.get("rows")' in src

    def test_the_cached_rows_are_re_sorted(self):
        # Built at sort="total". Returning them in that order under sort="edge" would be a
        # ranking by the wrong number, with the column headers of the one asked for.
        src = _projections_source()
        cached = src[src.index('cached.get("rows")'):src.index("rows = await _fixture")]
        assert "keep.sort(" in cached

    def test_the_cached_rows_are_re_ranked(self):
        # `rank` means "position in THIS ranking". Carrying the cached board's numbers
        # across a different sort labels the top row by edge with its position by total —
        # a wrong number that looks entirely normal.
        src = _projections_source()
        cached = src[src.index('cached.get("rows")'):src.index("rows = await _fixture")]
        assert '"rank": i + 1' in cached

    def test_min_games_is_applied_to_the_cached_rows(self):
        # The board is built at min_games=0, the unfiltered ranking, so every stricter
        # request is a filter over it rather than a rebuild.
        src = _projections_source()
        cached = src[src.index('cached.get("rows")'):src.index("rows = await _fixture")]
        assert "home_games" in cached and "away_games" in cached and "min_games" in cached

    def test_both_paths_report_the_same_shape(self):
        # A reader cannot tell which path answered, so the keys must not differ.
        src = _projections_source()
        cut = src.index("rows = await _fixture")
        for field in ('"sort":', '"within_days":', '"scanned":', '"returned":',
                      '"total":', '"rows":'):
            assert field in src[:cut], field
            assert field in src[cut:], field

    def test_the_server_still_parses(self):
        ast.parse((ROOT / "backend" / "server.py").read_text())


class TestTheClientCanShowAnError:
    """THE OTHER HALF OF THE FAULT. A prebuilt board still has a first build, and a
    rebuild still runs. Without a timeout the page waits forever rather than saying so."""

    def test_projections_has_a_timeout(self):
        src = API.read_text()
        call = src[src.index("  projections: ("):]
        call = call[:call.index("projectionRecord")]
        assert "timeout: 45000" in call

    def test_projections_caps_its_wake_retries(self):
        # The wake interceptor retries a sleeping worker. Unbudgeted, a 502 became five
        # copies of the heaviest query on the site, aimed at a worker already failing.
        src = API.read_text()
        call = src[src.index("  projections: ("):]
        call = call[:call.index("projectionRecord")]
        assert "__wakeBudget: 1" in call

    def test_the_page_caps_react_querys_own_retries(self):
        # Three retries against a 45s timeout is four copies and three minutes before the
        # reader is told anything at all.
        assert "retry: 1" in PAGE.read_text()

    def test_the_page_offers_a_way_to_try_again(self):
        page = PAGE.read_text()
        assert 'data-testid="projections-retry"' in page
        assert "refetch()" in page


class TestShowMoreDoesNotBlankTheTable:
    """`keepPreviousData: true` IS NOT AN OPTION IN REACT-QUERY v5. It was removed and
    replaced by `placeholderData: keepPreviousData`; the boolean is silently ignored,
    because an unknown key in a plain object is just an unknown key. So every "show more"
    emptied the table and put "Projecting every fixture…" back, which is part of what
    "projected corners isn't loading" looked like."""

    PAGES = ("pages/Projections.jsx", "pages/Browse.jsx")

    def test_the_pinned_version_is_the_one_this_is_about(self):
        pkg = (ROOT / "frontend" / "package.json").read_text()
        ver = re.search(r'"@tanstack/react-query": "([^"]+)"', pkg).group(1)
        assert ver.startswith("5."), ver

    def test_no_page_still_passes_the_v4_boolean(self):
        for rel in self.PAGES:
            src = (ROOT / "frontend" / "src" / rel).read_text()
            # Only in prose explaining why it is wrong, never as a key.
            for line in src.splitlines():
                if "keepPreviousData: true" in line:
                    assert line.strip().startswith("//"), f"{rel}: {line.strip()}"

    def test_each_page_uses_the_v5_spelling(self):
        for rel in self.PAGES:
            src = (ROOT / "frontend" / "src" / rel).read_text()
            assert "placeholderData: keepPreviousData" in src, rel

    def test_each_page_imports_the_helper(self):
        # placeholderData takes a FUNCTION here. Without the import this is a bare
        # identifier, which fails the build rather than failing quietly — but only if
        # somebody builds, so it is pinned.
        for rel in self.PAGES:
            src = (ROOT / "frontend" / "src" / rel).read_text()
            assert re.search(r"import \{[^}]*keepPreviousData[^}]*\} from "
                             r'"@tanstack/react-query"', src), rel

class TestTheRebuildCanReachANewScreen:
    """THE PASS DOES NOT FIT IN A REQUEST. POST /api/screens/rebuild walks all 67 boards
    in one handler; on 19 December Render's gateway cut it at exactly 300.2s and the three
    projection screens, registered that morning and never built, were still unbuilt after
    it — while the other 64 carried build times from earlier runs. A board the pass never
    reaches blocks its page until the nightly job happens to run."""

    def _handler(self) -> str:
        src = (ROOT / "backend" / "server.py").read_text()
        start = src.index('@api_router.post("/screens/rebuild")')
        rest = src[start + 10:]
        return src[start:start + 10 + rest.index("@api_router.")]

    def test_the_pass_can_be_narrowed(self):
        assert "names" in inspect.signature(s._rebuild_screens).parameters

    def test_narrowing_keeps_the_registry_order(self):
        # Built by filtering SCREENS rather than iterating the caller's list, so a caller
        # cannot reorder a pass whose cheapness depends on one shared team scan.
        body = inspect.getsource(s._rebuild_screens)
        assert "for n in SCREENS if names is None" in body

    def test_the_whole_pass_is_still_the_default(self):
        # The nightly job calls it with no arguments. If that ever stopped meaning
        # "everything", boards would go stale with nothing to say so.
        assert inspect.signature(s._rebuild_screens).parameters["names"].default is None

    def test_an_unknown_name_is_rejected(self):
        # Not a silent no-op: a typo would answer "ok" with an empty list, which reads
        # exactly like a rebuild that worked.
        h = self._handler()
        assert "No such screen" in h
        assert "status_code=400" in h

    def test_background_answers_without_waiting(self):
        h = self._handler()
        assert "background" in h
        assert "create_task(_rebuild_screens(" in h

    def test_two_passes_cannot_stack(self):
        # The endpoint takes no authentication — get_current_user returns the guest rather
        # than refusing — so two visitors could otherwise each hold their own copy of
        # every team document on a tenth of a CPU.
        h = self._handler()
        assert "_rebuilding_screens" in h
        body = inspect.getsource(s._rebuild_screens)
        assert "_rebuilding_screens = True" in body
        assert "finally:" in body

    def test_the_flag_is_cleared_even_when_a_board_raises(self):
        # Set outside the loop and cleared in a finally: a build that dies must not leave
        # the site believing a pass is forever in flight.
        body = inspect.getsource(s._rebuild_screens)
        assert body.index("_rebuilding_screens = True") < body.index("with _teams_scope()")
        assert body.index("finally:") < body.index("_rebuilding_screens = False")

    def test_the_scheduled_job_is_unchanged(self):
        src = (ROOT / "backend" / "server.py").read_text()
        assert "scheduler.add_job(_rebuild_screens, CronTrigger(" in src
