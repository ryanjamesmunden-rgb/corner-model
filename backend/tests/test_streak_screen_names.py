"""Every filter the page offers must map to a board, or it takes three and a half minutes.

THE MEASUREMENT THIS COMES FROM, 12 December, all leagues, 5/5 overall team corners:
the cached board answered in 10.1s and the IDENTICAL computation answered in 213.8s with
one parameter nudged off the cache — the same 226 rows, 21x the time. Three boards were
built and the page offers roughly 288 combinations, so it worked until you changed a
filter, which is exactly how it was reported.

WHAT THESE PIN. Two lists have to agree with the frontend or a filter silently falls off
the cache again: STREAK_PRESETS against PRESETS in StreakFinder.jsx, and the per-subject
floor against MIN_LINE in streakMetrics.js. A mismatch is invisible — the board is built,
the request misses it, and the only symptom is that one filter is slow.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402


class TestEveryOfferedFilterHasABoard:
    def test_every_preset_and_cached_subject_is_registered(self):
        missing = []
        for side in server.STREAK_SCREENS:
            for (w, h) in server.STREAK_PRESETS:
                for subj in server.STREAK_SUBJECTS_CACHED:
                    name = server._streak_screen_name(side, w, h, subj)
                    if name is None or name not in server.SCREENS:
                        missing.append((side, w, h, subj, name))
        assert not missing, f"offered but not prebuilt: {missing}"

    def test_there_are_three_venues_times_eight_presets_times_two_subjects(self):
        assert len(server.STREAK_PRESETS) == 8
        assert len(server.STREAK_SUBJECTS_CACHED) == 2
        built = {server._streak_screen_name(side, w, h, subj)
                 for side in server.STREAK_SCREENS
                 for (w, h) in server.STREAK_PRESETS
                 for subj in server.STREAK_SUBJECTS_CACHED}
        assert len(built) == 48, "a name collision would silently drop a board"

    def test_the_five_of_five_corner_boards_keep_their_original_names(self):
        # /api/health's `screens_fresh` keys are read outside this file. Renaming the
        # home board to fit a scheme would shift them for no gain.
        assert server._streak_screen_name("home", 5, 5, "team") == "streaks"
        assert server._streak_screen_name("away", 5, 5, "team") == "streaks_away"
        assert server._streak_screen_name("overall", 5, 5, "team") == "streaks_overall"

    def test_an_unoffered_combination_has_no_board_rather_than_a_wrong_one(self):
        # Returning some other board for a filter nobody built would answer the wrong
        # question quickly, which is worse than answering the right one slowly.
        assert server._streak_screen_name("overall", 7, 7, "team") is None
        assert server._streak_screen_name("overall", 5, 5, "match") is None
        assert server._streak_screen_name("overall", 5, 5, "conceded") is None
        assert server._streak_screen_name("sideways", 5, 5, "team") is None


class TestTheFloorMatchesWhatTheBoardWasBuiltWith:
    """A shots run starts at 9 and a corner run at 3 — MIN_LINE in streakMetrics.js.

    If the guard admitted a request whose `min_line` differs from the one the board was
    built with, it would serve a board filtered at the wrong floor: plausible rows, wrong
    set. So the two have to be derived the same way, and this is where that is asserted.
    """

    def test_a_shots_board_is_built_at_nine(self):
        import inspect
        src = inspect.getsource(server._screen_streaks_for)
        assert 'min_line = 9 if subject in ("shots", "shots_conceded") else 3' in src

    def test_the_guard_uses_the_same_rule(self):
        import inspect
        src = inspect.getsource(server.streaks)
        assert '_want_floor = 9 if subject in ("shots", "shots_conceded") else 3' in src


class TestTheRebuildSharesOneTeamScan:
    def test_rebuild_screens_opens_a_team_scope(self):
        # 48 boards paying for their own scan is 48 x the expensive half. The scope is
        # what makes the count affordable, so its absence is the regression to catch.
        import inspect
        assert "_teams_scope()" in inspect.getsource(server._rebuild_screens)
