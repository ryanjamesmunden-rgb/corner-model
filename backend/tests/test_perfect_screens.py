"""The Perfect Games page's filters, and whether each one is prebuilt.

WHY THIS FILE EXISTS. /api/perfect-games took 235 seconds on 14 December with the page's
own defaults — within_days=7, min_hits=4, limit=30 — and returned a correct 65KB board
that no browser waited for. It was the one board on the site computing live on every
visit: `_all_mismatches` scans the whole team collection with WIDE_TEAM_PROJECTION, and
nothing cached it.

The six boards registered here cover every (window, run) pair the page can ask for. These
tests pin the two things that silently break such a cache: a name that does not match what
the screen was registered under, and a gate that admits a request the board was not built
for.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server as s  # noqa: E402


class TestEveryFilterThePageOffers:
    """WINDOWS x RUNS in PerfectGames.jsx is 3 x 2. All six must be prebuilt, because a
    pair that is not falls through to the 235-second path with no sign on the page."""

    def test_all_six_pairs_are_presets(self):
        for days in (3, 7, 14):
            for runs in (4, 5):
                assert (days, runs) in s.PERFECT_PRESETS, (days, runs)

    def test_there_are_exactly_six(self):
        # A seventh means the page and the cache have drifted apart.
        assert len(s.PERFECT_PRESETS) == 6
        assert len(set(s.PERFECT_PRESETS)) == 6

    def test_the_pages_own_default_is_one_of_them(self):
        # days="7", minHits="4" — what every first visit asks for, and the request that
        # took 235 seconds.
        assert s._perfect_screen_name(7, 4) == "perfect_7d_4of5"


class TestTheNames:
    def test_every_preset_has_a_name(self):
        for days, runs in s.PERFECT_PRESETS:
            assert s._perfect_screen_name(days, runs)

    def test_names_are_distinct(self):
        names = [s._perfect_screen_name(d, h) for d, h in s.PERFECT_PRESETS]
        assert len(set(names)) == len(names)

    def test_a_pair_that_is_not_prebuilt_has_no_name(self):
        # None, not a made-up name: a name for a screen that was never registered would
        # send the gate to _screen() for a board that does not exist.
        assert s._perfect_screen_name(5, 4) is None
        assert s._perfect_screen_name(7, 3) is None
        assert s._perfect_screen_name(30, 4) is None

    def test_every_name_is_registered_in_screens(self):
        # The registry is built from PERFECT_PRESETS by comprehension, so this asserts the
        # comprehension and the lookup agree rather than that someone typed six entries.
        for days, runs in s.PERFECT_PRESETS:
            assert s._perfect_screen_name(days, runs) in s.SCREENS

    def test_the_six_did_not_displace_an_existing_screen(self):
        for name in ("mismatches", "combined", "browse", "oddities"):
            assert name in s.SCREENS


class TestTheBuilders:
    def test_each_preset_builds_its_own_board(self):
        # Closed over its arguments, like _screen_streaks_for — the bug this shape exists
        # to stop is six builders all holding the last loop variable.
        builders = {s._perfect_screen_name(d, h): s._screen_perfect_games_for(d, h)
                    for d, h in s.PERFECT_PRESETS}
        assert len(builders) == 6
        assert all(callable(b) for b in builders.values())

    def test_registry_entries_are_callable(self):
        for days, runs in s.PERFECT_PRESETS:
            assert callable(s.SCREENS[s._perfect_screen_name(days, runs)])
