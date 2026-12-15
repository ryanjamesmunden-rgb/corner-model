"""A cup tie on the board, over a database small enough to read.

test_cups covers the rules. This covers the four places that looked up a league reference
with the FIXTURE's id and used it for both sides — correct for as long as every fixture in
the database was domestic, and silently wrong the first time one was not.

WHY THESE FAILURES ARE THE DANGEROUS KIND. None of them raises. A cup has no teams, so:

  - `league_avg.get(fx["league_id"]) or 10.0` returns the HARDCODED 10.0, and every
    European tie is judged busy-or-quiet against a number nobody measured. The board still
    sorts, still ranks, still prints a `corner_edge` to three decimal places.
  - `leagues.get(fx["league_id"]).get("avg_shots") or REF_SHOTS` prices both sides off the
    reference constant, so the intent term — the whole v3 model — is switched off for
    European games and nothing says so.
  - filtering `db.teams` by the requested league returns nothing for a cup, every fixture
    falls out at the `if not home or not away` guard, and the board renders an empty
    competition that looks exactly like a quiet week.

Each test below asserts against the wrong number specifically, not merely that a number
came back.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402

NOW = datetime.now(timezone.utc)


def iso(hours):
    return (NOW + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


def matches(n, won, conceded, shots, blocked=4):
    """n real games, alternating venue, with the features the v3 lambda reads."""
    return [{"home": i % 2 == 0, "corners_for": won, "corners_against": conceded,
             "shots_for": shots, "shots_against": shots,
             "blocked_shots_for": blocked, "blocked_shots_against": blocked,
             "goals_for": 1, "goals_against": 1, "fh_goals_for": 1, "fh_goals_against": 0,
             "date": (NOW - timedelta(days=n - i)).isoformat(), "opponent": "Someone"}
            for i in range(n)]


def team(tid, api, lid, won=6, conceded=5, shots=14, n=20):
    return {"team_id": tid, "api_team_id": api, "league_id": lid, "name": tid,
            "real_samples": n, "real_matches": matches(n, won, conceded, shots),
            "matches": matches(n, won, conceded, shots)}


# TWO LEAGUES THAT PRODUCE VISIBLY DIFFERENT CORNER COUNTS, so a blended yardstick, a
# per-league one and the hardcoded 10.0 are all distinguishable in an assertion. If they
# averaged the same, every version of this code would pass.
BUSY = team("eng-pl-42", 42, "eng-pl", won=7, conceded=6, shots=16)      # 13/game
QUIET = team("ger-bl-157", 157, "ger-bl", won=4, conceded=3, shots=10)   # 7/game
BUSY2 = team("eng-pl-47", 47, "eng-pl", won=7, conceded=6, shots=16)

LEAGUES = [
    {"league_id": "eng-pl", "name": "Premier League", "avg_shots": 16.0, "avg_blocked": 4.0},
    {"league_id": "ger-bl", "name": "Bundesliga", "avg_shots": 10.0, "avg_blocked": 4.0},
    # WHAT sync_cup ACTUALLY WRITES: a name, and no averages at all, because a cup has no
    # teams to compute them from. Every failure this file guards starts here.
    {"league_id": "ucl", "name": "Champions League", "is_cup": True,
     "teams_from": "domestic"},
]


def fixture(fid, lid, home, away, hours=48, **extra):
    return {"fixture_id": fid, "league_id": lid, "date": iso(hours), "round": "Round 1",
            "home_team_id": home["team_id"], "away_team_id": away["team_id"],
            "home_name": home["team_id"], "away_name": away["team_id"],
            "status": "upcoming", **extra}


class FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, field, direction=1):
        self._docs.sort(key=lambda d: d.get(field) or "", reverse=direction < 0)
        return self

    async def to_list(self, n):
        return [dict(d) for d in self._docs[:n]]


class FakeCollection:
    """Honours the league filter, because the filter is the thing under test.

    A fake that ignored the query would pass whether `_fixture_projections` filtered teams
    by the requested league or not — which is exactly the bug."""

    def __init__(self, docs):
        self._docs = list(docs)

    def find(self, q=None, proj=None):
        return FakeCursor([d for d in self._docs if self._match(d, q or {})])

    async def find_one(self, q=None, proj=None):
        rows = [d for d in self._docs if self._match(d, q or {})]
        return dict(rows[0]) if rows else None

    @staticmethod
    def _match(doc, q):
        for key, want in q.items():
            # $or, because the head-to-head lookup asks for a pairing in either order and
            # a fake that ignored it would match every stored fixture — which is the one
            # way that panel can be wrong without looking wrong.
            if key == "$or":
                if not any(FakeCollection._match(doc, branch) for branch in want):
                    return False
            elif isinstance(want, dict) and "$in" in want:
                if doc.get(key) not in want["$in"]:
                    return False
            elif doc.get(key) != want:
                return False
        return True


class FakeDB:
    def __init__(self, teams, fixtures, leagues=LEAGUES, fixture_stats=(),
                 fixtures_played=()):
        self.teams = FakeCollection(teams)
        self.fixtures = FakeCollection(fixtures)
        self.leagues = FakeCollection(leagues)
        self.odds = FakeCollection([])
        # The fetched-price store. _odds_for and _odds_for_many read both collections now,
        # so a double that knows only about db.odds raises AttributeError on every path
        # that looks up a price. Empty: these tests are about which league prices a cup
        # tie, not about where the number came from.
        self.odds_feed = FakeCollection([])
        # The results cache the head-to-head panel reads. Empty unless a test hands it
        # meetings: most of this file is about which league prices a cup tie, and a
        # pairing with no stored history is the ordinary case anyway.
        self.fixture_stats = FakeCollection(fixture_stats)
        # The results store. A cup tie's page now reads it for the two sides' games in
        # THIS competition — see cup_form — and a double without it raises on every cup
        # fixture whose document carries `cup: True`.
        self.fixtures_played = FakeCollection(fixtures_played)


def run(coro):
    """Sync runner — the repo has no async pytest plugin, and asyncio.run() would close
    the loop other modules in the suite hold on to."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def projections(monkeypatch, teams, fixtures, **kwargs):
    monkeypatch.setattr(server, "db", FakeDB(teams, fixtures))
    return run(server._fixture_projections(**kwargs))


CUP_TIE = "ucl-1"
DOMESTIC = "eng-pl-1"


class TestTheYardstickIsNotAHardcodedDefault:
    def test_a_cup_tie_is_judged_against_the_two_leagues_and_not_10(self, monkeypatch):
        rows = projections(monkeypatch, [BUSY, QUIET],
                           [fixture(CUP_TIE, "ucl", BUSY, QUIET)], days=7)
        row = rows[CUP_TIE]
        # eng-pl produces 13 corners a game, ger-bl 7. The midpoint is 10.0 — which is
        # ALSO the hardcoded default, so that pair cannot tell the two apart. Asserted
        # against a deliberately lopsided pair below instead; here just pin the blend.
        assert row["league_avg_total"] == 10.0
        assert row["is_cup"] is True and row["cross_league"] is True

    def test_the_blend_moves_with_the_leagues_rather_than_sitting_on_10(self, monkeypatch):
        """THE ASSERTION THAT ACTUALLY SEPARATES THE TWO IMPLEMENTATIONS. Two busy
        leagues must not come back at 10.0, because 10.0 is what the bug returns."""
        busier = team("ita-sa-1", 1, "ita-sa", won=8, conceded=7, shots=16)   # 15/game
        leagues = LEAGUES + [{"league_id": "ita-sa", "name": "Serie A",
                              "avg_shots": 16.0, "avg_blocked": 4.0}]
        monkeypatch.setattr(server, "db", FakeDB([BUSY, busier],
                                                 [fixture(CUP_TIE, "ucl", BUSY, busier)],
                                                 leagues))
        row = run(server._fixture_projections(days=7))[CUP_TIE]
        assert row["league_avg_total"] == 14.0        # (13 + 15) / 2
        assert row["league_avg_total"] != 10.0

    def test_a_domestic_fixture_is_completely_unchanged(self, monkeypatch):
        """The blend degrades to the single league's own average when both sides share
        one — which is every fixture in all 27 leagues. If this ever fails, the cup work
        has quietly re-priced the entire board."""
        rows = projections(monkeypatch, [BUSY, BUSY2],
                           [fixture(DOMESTIC, "eng-pl", BUSY, BUSY2)], days=7)
        row = rows[DOMESTIC]
        assert row["league_avg_total"] == 13.0
        assert row["is_cup"] is False and row["cross_league"] is False
        assert row["transfer_note"] == ""


class TestEachSideIsPricedAgainstItsOwnLeague:
    def test_the_two_sides_get_different_shot_references(self, monkeypatch):
        """Bayern's shot volume judged against the Premier League's average measures the
        difference between two competitions, not the team's intent. The cup league
        document carries no averages at all, so the broken version prices BOTH sides off
        REF_SHOTS — and the giveaway is that the tie then matches a fixture where the
        references really were identical."""
        cup = projections(monkeypatch, [BUSY, QUIET],
                          [fixture(CUP_TIE, "ucl", BUSY, QUIET)], days=7)[CUP_TIE]
        # The same two teams, priced with one shared reference (what the bug does).
        wrong = server.expected_lambdas(BUSY, QUIET, server.REF_SHOTS, 0.0)
        assert (cup["lambda_home"], cup["lambda_away"]) != (wrong["home"], wrong["away"])
        # And it matches the per-side call, which is the intended behaviour spelled out.
        right = server.expected_lambdas(BUSY, QUIET, 16.0, 4.0, 10.0, 4.0)
        assert cup["lambda_home"] == right["home"]
        assert cup["lambda_away"] == right["away"]

    def test_a_domestic_fixture_still_uses_one_reference_for_both(self, monkeypatch):
        row = projections(monkeypatch, [BUSY, BUSY2],
                          [fixture(DOMESTIC, "eng-pl", BUSY, BUSY2)], days=7)[DOMESTIC]
        same = server.expected_lambdas(BUSY, BUSY2, 16.0, 4.0)
        assert (row["lambda_home"], row["lambda_away"]) == (same["home"], same["away"])


class TestAskingForTheCupReturnsItsFixtures:
    def test_filtering_by_the_cup_id_does_not_come_back_empty(self, monkeypatch):
        """The failure this exists for renders as a perfectly normal, empty competition.
        Teams filtered by `ucl` find nothing, both sides fail to resolve, and every
        fixture is dropped by the guard that exists for deleted teams."""
        rows = projections(monkeypatch, [BUSY, QUIET],
                           [fixture(CUP_TIE, "ucl", BUSY, QUIET)], days=7, league_id="ucl")
        assert set(rows) == {CUP_TIE}

    def test_filtering_by_a_league_still_excludes_other_leagues_fixtures(self, monkeypatch):
        """Loading every team must not become loading every fixture — a request for the
        Premier League board that also returned Bundesliga games would be a regression
        hiding inside the fix."""
        rows = projections(monkeypatch, [BUSY, QUIET, BUSY2],
                           [fixture(CUP_TIE, "ucl", BUSY, QUIET),
                            fixture(DOMESTIC, "eng-pl", BUSY, BUSY2)],
                           days=7, league_id="eng-pl")
        assert set(rows) == {DOMESTIC}

    def test_the_competition_name_is_the_cups_not_a_sides_league(self, monkeypatch):
        """`league_name` is what a posted pick prints. "Premier League" on an
        Arsenal v Bayern tie would be wrong in a way nobody notices until it is published."""
        row = projections(monkeypatch, [BUSY, QUIET],
                          [fixture(CUP_TIE, "ucl", BUSY, QUIET)], days=7)[CUP_TIE]
        assert row["league_name"] == "Champions League"
        assert row["home_league_name"] == "Premier League"
        assert row["away_league_name"] == "Bundesliga"


class TestTheTransferCaveatRidesOnTheRow:
    def test_a_cross_league_tie_carries_a_note_naming_both_leagues(self, monkeypatch):
        row = projections(monkeypatch, [BUSY, QUIET],
                          [fixture(CUP_TIE, "ucl", BUSY, QUIET)], days=7)[CUP_TIE]
        assert "Premier League" in row["transfer_note"]
        assert "Bundesliga" in row["transfer_note"]

    def test_an_all_english_tie_in_europe_carries_none(self, monkeypatch):
        """Both records are Premier League records, directly comparable. A warning here
        would be a warning about nothing, which teaches people to ignore the real ones."""
        row = projections(monkeypatch, [BUSY, BUSY2],
                          [fixture("ucl-2", "ucl", BUSY, BUSY2)], days=7)["ucl-2"]
        assert row["is_cup"] is True
        assert row["cross_league"] is False
        assert row["transfer_note"] == ""

    def test_a_mismatch_angle_on_a_cup_tie_is_flagged(self, monkeypatch):
        leaky = team("ger-bl-9", 9, "ger-bl", won=3, conceded=9, shots=10)
        row = projections(monkeypatch, [BUSY, leaky],
                          [fixture(CUP_TIE, "ucl", BUSY, leaky)], days=7)[CUP_TIE]
        mm = [a for a in row["angles"] if a["kind"] == "mismatch"]
        assert mm, "a 7-corner side against a defence conceding 9 should be a mismatch"
        assert all(a.get("cross_league") for a in mm)


class TestTheMismatchBarIsBlendedAndTheLambdaIsNot:
    def test_the_bar_comes_from_both_leagues(self, monkeypatch):
        """Whether a side wins unusually many corners is a question about the TIE, so it
        is asked against the midpoint of the two leagues. Against the busy league alone a
        genuinely strong Bundesliga side would be judged by English standards and never
        qualify; against the quiet one alone every English side would."""
        # ger-bl averages 4.0 corners won per team-game here, eng-pl 5.67. The blend is
        # 4.83, so the bar (x MISMATCH_EDGE) is 5.32 — which a Bundesliga side winning 6
        # clears. Against eng-pl's own average the bar would be 6.23 and the same side
        # would not qualify, which is the whole point.
        strong_de = team("ger-bl-5", 5, "ger-bl", won=6, conceded=3, shots=10)
        leaky_en = team("eng-pl-9", 9, "eng-pl", won=7, conceded=9, shots=16)
        rest = [team("ger-bl-6", 6, "ger-bl", won=3, conceded=3, shots=10),
                team("ger-bl-7", 7, "ger-bl", won=3, conceded=3, shots=10),
                team("eng-pl-10", 10, "eng-pl", won=5, conceded=5, shots=16),
                team("eng-pl-11", 11, "eng-pl", won=5, conceded=5, shots=16)]
        row = projections(monkeypatch, [strong_de, leaky_en] + rest,
                          [fixture(CUP_TIE, "ucl", strong_de, leaky_en)], days=7)[CUP_TIE]
        teams = [a["team"] for a in row["angles"] if a["kind"] == "mismatch"]
        assert "ger-bl-5" in teams
        # The contrast, spelled out: 6.0 would have failed the busy league's own bar.
        assert 6.0 < (5 + 5 + 7) / 3 * server.MISMATCH_EDGE


class TestTheIdIsAcceptedWhereItWorksAndRefusedWhereItDoesNot:
    """MANAGED_LEAGUE_IDS had to widen to include cups, or boot cleanup would delete every
    cup fixture on restart. That widening reaches four tool endpoints that were validating
    against it — and those tools sync teams, backfill per-fixture statistics and probe api
    ids, none of which a cup has. Accepted there, they would launch a subprocess that exits
    with "unknown league key" into a log nobody reads, while the endpoint reported that it
    had started fine."""

    def test_the_per_league_tools_refuse_a_cup_and_say_why(self):
        msg = server._not_a_league("ucl")
        assert "cup" in msg.lower()
        # Not "unknown": the id is perfectly well known and simply belongs to the other
        # list, and a reader told "unknown league_id ucl" would go looking for a typo.
        assert "unknown" not in msg.lower()

    def test_a_genuinely_unknown_id_still_reads_as_unknown(self):
        assert "unknown" in server._not_a_league("zzz-x").lower()

    def test_the_tool_endpoints_validate_against_the_league_list(self):
        """FIVE ENDPOINTS, AND ONLY FIVE. They launch per-league scripts — backfilling
        per-fixture statistics and goals, measuring, probing odds and probing leagues —
        and every one of those iterates LEAGUE_META. A cup id accepted here starts a
        subprocess that exits with "unknown league key" while the endpoint reports that it
        began fine. (Four until /tools/probe-leagues gained the same check.)"""
        import inspect
        import re
        src = inspect.getsource(server)
        assert src.count("_not_a_league(league_id)") == 5
        # Named, so a sixth turning up says which one rather than just a number.
        guarded = set()
        for m in re.finditer(r"_not_a_league\(league_id\)", src):
            route = re.findall(r'@api_router\.\w+\("([^"]+)"\)', src[:m.start()])[-1]
            guarded.add(route)
        assert guarded == {"/tools/backfill-shots", "/tools/backfill-goals", "/tools/measure",
                           "/tools/probe-odds", "/tools/probe-leagues"}

    def test_but_refresh_can_still_be_pointed_at_a_cup(self):
        """The opposite requirement, and the reason the check above is a count rather
        than a ban on the string. `refresh_league` runs sync_real, which DOES dispatch
        cups — so it validates against the managed set, deliberately, and it is the only
        place that should."""
        import inspect
        assert "MANAGED_LEAGUE_IDS" in inspect.getsource(server.refresh_league)
        src = inspect.getsource(server)
        assert src.count("if league_id not in MANAGED_LEAGUE_IDS") == 1, \
            "only refresh_league may accept a cup id"

    def test_a_competition_that_has_never_synced_can_still_be_refreshed(self, monkeypatch):
        """THE CHICKEN AND EGG. `refresh_league` used to require an existing document in
        db.leagues — which is written at the END of a sync. So a newly added league or
        cup, whose entire problem is having no data, answered 404 to the one endpoint
        that would give it some, and the only way in was a full refresh-all or waiting
        for the cron."""
        import server as srv
        monkeypatch.setattr(srv, "db", FakeDB([], [], leagues=[]))       # nothing synced
        monkeypatch.setattr(srv, "TOOLS_TOKEN", "t" * 20)
        monkeypatch.setattr(srv, "run_sync_all", lambda *a, **k: None)
        srv._last_refresh.clear()
        # Patched on the real module: refresh_league imports subprocess INSIDE the
        # function, so there is no server.subprocess attribute to reach for.
        import subprocess
        started = []
        monkeypatch.setattr(subprocess, "Popen",
                            lambda *a, **k: started.append(a) or object())
        out = run(srv.refresh_league("ucl", token="t" * 20, user={"user_id": "u1"}))
        assert out["status"] == "syncing"
        assert started, "no sync process was launched"

    def test_and_an_id_we_do_not_manage_is_still_a_404(self, monkeypatch):
        import pytest
        import server as srv
        monkeypatch.setattr(srv, "db", FakeDB([], [], leagues=[]))
        monkeypatch.setattr(srv, "TOOLS_TOKEN", "t" * 20)
        srv._last_refresh.clear()
        with pytest.raises(srv.HTTPException) as e:
            run(srv.refresh_league("not-a-league", token="t" * 20, user={"user_id": "u1"}))
        assert e.value.status_code == 404

    def test_logging_a_cup_pick_can_find_its_competition_name(self):
        """The pick endpoint validates against MANAGED_LEAGUE_IDS — which now accepts a
        cup — and then reads the name out of the metadata. A league-only read there is a
        KeyError: a 500 on the one endpoint that writes the published record."""
        assert server.COMPETITION_META["ucl"]["name"]
        for lid in ("ucl", "eng-pl"):
            assert lid in server.MANAGED_LEAGUE_IDS
            assert lid in server.COMPETITION_META


class TestTheFixturePage:
    """The detail page read `db.teams.find({"league_id": fx["league_id"]})` for its
    yardstick. On a cup that finds NOTHING, `league_avg_corners` comes back 0.0, and
    team_profile returns an empty list whenever the yardstick is falsy — so every trait on
    both sides disappears. No error, no empty state: a fixture page that mysteriously has
    nothing to say about either team."""

    def detail(self, monkeypatch, teams, fixtures, fid, member=True, played=()):
        monkeypatch.setattr(server, "db", FakeDB(teams, fixtures, fixtures_played=played))
        # A MEMBER, BECAUSE THESE TESTS ARE ABOUT THE MODEL. The page now withholds the
        # model's own numbers from anyone who has not paid — see _blur_model — so reading
        # `lambdas` off a non-member's payload asserts the gating rather than the pricing.
        # `member=False` is here for the test that checks the gating itself.
        return run(server.fixture_detail(fid, user={"user_id": "u1", "member": member}))

    def test_a_cup_tie_still_has_a_league_average_to_measure_against(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, QUIET],
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET)], CUP_TIE)
        assert d["league_avg_corners"] > 0

    def test_and_therefore_still_has_traits_on_both_sides(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, QUIET],
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET)], CUP_TIE)
        assert d["home_team"]["profile"], "the home side's traits vanished"
        assert d["away_team"]["profile"], "the away side's traits vanished"

    def test_the_page_names_the_competition_not_a_sides_league(self, monkeypatch):
        """`league_name` is what a posted pick prints."""
        d = self.detail(monkeypatch, [BUSY, QUIET],
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET)], CUP_TIE)
        assert d["league_name"] == "Champions League"
        assert d["competition"]["name"] == "Champions League"

    def test_the_caveat_travels_with_the_payload(self, monkeypatch):
        """Built server-side so the page, the export and any posted pick quote the same
        sentence — two copies of a warning drift."""
        d = self.detail(monkeypatch, [BUSY, QUIET],
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET)], CUP_TIE)
        comp = d["competition"]
        assert comp["is_cup"] is True and comp["cross_league"] is True
        assert comp["home_league_name"] == "Premier League"
        assert comp["away_league_name"] == "Bundesliga"
        assert "Premier League" in comp["transfer_note"]

    def test_a_domestic_fixture_carries_no_caveat(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, BUSY2],
                        [fixture(DOMESTIC, "eng-pl", BUSY, BUSY2)], DOMESTIC)
        assert d["competition"]["is_cup"] is False
        assert d["competition"]["cross_league"] is False
        assert d["competition"]["transfer_note"] == ""

    def test_an_all_english_tie_in_europe_is_a_cup_without_the_caveat(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, BUSY2],
                        [fixture("ucl-2", "ucl", BUSY, BUSY2)], "ucl-2")
        assert d["competition"]["is_cup"] is True
        assert d["competition"]["cross_league"] is False
        assert d["competition"]["transfer_note"] == ""

    def test_each_side_is_priced_against_its_own_league_here_too(self, monkeypatch):
        """The page and the board must not disagree about the same fixture."""
        d = self.detail(monkeypatch, [BUSY, QUIET],
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET)], CUP_TIE)
        right = server.expected_lambdas(BUSY, QUIET, 16.0, 4.0, 10.0, 4.0)
        assert d["model"]["lambdas"]["home"] == right["home"]
        assert d["model"]["lambdas"]["away"] == right["away"]


class TestPreviousMeetings:
    """The head-to-head panel, end to end through the endpoint.

    h2h.py has its own unit tests; what these cover is the WIRING, which is where this
    can go wrong without looking wrong: the wrong id handed to the lookup, or the wrong
    one handed to the orientation. Both produce a full, plausible panel of somebody
    else's numbers."""

    def detail(self, monkeypatch, teams, fixtures, fid, stats):
        monkeypatch.setattr(server, "db", FakeDB(teams, fixtures, fixture_stats=stats))
        return run(server.fixture_detail(fid, user={"user_id": "u1", "member": True}))

    def stat(self, host_api, guest_api, hg, ag, hc, ac, date="2026-02-01T15:00:00Z",
             lid="eng-pl"):
        return {"_id": 1, "league_id": lid, "date": date,
                "home_id": host_api, "away_id": guest_api,
                "home_goals": hg, "away_goals": ag,
                "home_corners": hc, "away_corners": ac}

    DOM = "eng-pl-1"

    def _fx(self):
        return fixture(self.DOM, "eng-pl", BUSY, BUSY2)

    def test_a_stored_meeting_reaches_the_payload(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, BUSY2], [self._fx()], self.DOM,
                        [self.stat(42, 47, 2, 1, 7, 4)])
        rows = d["h2h"]["meetings"]
        assert len(rows) == 1
        assert rows[0]["goals_home_team"] == 2 and rows[0]["corners_home_team"] == 7
        assert rows[0]["league_name"] == "Premier League"

    def test_a_meeting_the_other_way_round_is_flipped_to_this_fixtures_home_side(self, monkeypatch):
        """THE WIRING BUG THAT WOULD NOT LOOK LIKE ONE. Handing the lookup the away side's
        id — or orienting on it — returns a full panel of numbers with the two teams
        silently swapped. Every row still reads as a plausible result."""
        d = self.detail(monkeypatch, [BUSY, BUSY2], [self._fx()], self.DOM,
                        [self.stat(47, 42, 3, 0, 9, 2)])
        row = d["h2h"]["meetings"][0]
        assert row["venue"] == "away"
        assert (row["goals_home_team"], row["goals_away_team"]) == (0, 3)
        assert (row["corners_home_team"], row["corners_away_team"]) == (2, 9)

    def test_a_match_against_somebody_else_is_not_a_meeting(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, BUSY2], [self._fx()], self.DOM,
                        [self.stat(42, 999, 1, 0, 5, 5)])
        assert d["h2h"]["meetings"] == []

    def test_no_history_still_carries_the_sentence_that_explains_the_gap(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, BUSY2], [self._fx()], self.DOM, [])
        assert d["h2h"]["meetings"] == []
        assert "as far as this site has been syncing" in d["h2h"]["window"]

    def test_an_unbeaten_run_comes_through(self, monkeypatch):
        stats = [self.stat(42, 47, 2, 0, 7, 4, date=f"2026-0{i}-01T15:00:00Z")
                 for i in range(1, 5)]
        d = self.detail(monkeypatch, [BUSY, BUSY2], [self._fx()], self.DOM, stats)
        runs = d["h2h"]["unbeaten"]["home_team"]
        assert runs and runs[0]["run"] == 4
        assert d["h2h"]["unbeaten"]["away_team"] == []

    def test_a_cup_tie_surfaces_the_sides_domestic_meetings_too(self, monkeypatch):
        """The lookup is on team ids, not on the competition, so European and domestic
        meetings both come back — each labelled with where it was played, because a 1-1
        in a league game and a 1-1 in a second leg are different facts."""
        d = self.detail(monkeypatch, [BUSY, QUIET], [fixture(CUP_TIE, "ucl", BUSY, QUIET)],
                        CUP_TIE,
                        [self.stat(42, 157, 1, 1, 6, 6, lid="ucl"),
                         self.stat(157, 42, 0, 2, 3, 8, date="2025-11-01T15:00:00Z",
                                   lid="ger-bl")])
        comps = [r["league_name"] for r in d["h2h"]["meetings"]]
        assert comps == ["Champions League", "Bundesliga"]

    def test_previous_meetings_reach_a_non_member(self, monkeypatch):
        """Games already played, like the streaks and the form beside them.

        THE SECOND HALF OF THIS USED TO ASSERT THE MODEL WAS BLURRED. It is not any more:
        the fixture page is public in full, and what is sold is /value-board and the Bets
        board. Both halves are checked here because they were gated by one switch and a
        change to it should have to come past this test."""
        monkeypatch.setattr(server, "db",
                            FakeDB([BUSY, BUSY2], [self._fx()],
                                   fixture_stats=[self.stat(42, 47, 2, 1, 7, 4)]))
        d = run(server.fixture_detail(self.DOM, user={"user_id": "u1", "member": False}))
        assert "blurred" not in d["model"]
        assert len(d["h2h"]["meetings"]) == 1


class TestTheCardsCorroborationBar:
    """`weak_opponent` asks whether a defence concedes more corners than most, and "most"
    meant the STREAKING TEAM's league. Correct while both sides were in it; in a cup tie
    it reads every low-corner league as full of strong defences and every high-corner one
    as leaky — a bar silently measuring the wrong thing, on the card people pay for."""

    ROW = {"streak": {"length": 6},
           "projection": {"prob": 71.0, "lambda": 6.8, "opp_conceded": 6.0}}

    def test_a_genuinely_leaky_side_from_a_quiet_league_is_not_read_as_solid(self):
        import angle_of_day
        import cups as cuplib
        # eng-pl averages 7.0 corners won per team-game, ger-bl 3.5. A Bundesliga defence
        # conceding 6.0 is nearly double its own league's norm — genuinely leaky, and the
        # exact case the streaking side is looking for.
        against_england_only = angle_of_day.support_for(dict(self.ROW), 7.0)
        assert against_england_only["weak_opponent"] is False, \
            "this is the misreading: 6.0 judged against a 7.7 English bar looks solid"
        blended = angle_of_day.support_for(dict(self.ROW),
                                           cuplib.blend(7.0, 3.5, None))
        assert blended["weak_opponent"] is True

    def test_and_a_domestic_row_is_judged_exactly_as_before(self):
        import angle_of_day
        import cups as cuplib
        one = angle_of_day.support_for(dict(self.ROW), 4.5)
        both = angle_of_day.support_for(dict(self.ROW), cuplib.blend(4.5, 4.5, None))
        assert one == both

    def test_a_missing_opponent_league_falls_back_rather_than_dropping_the_bar(self):
        import angle_of_day
        import cups as cuplib
        s = angle_of_day.support_for(dict(self.ROW), cuplib.blend(3.5, None, None))
        assert s["opp_bar"] is not None
        assert s["weak_opponent"] is True

    def test_the_board_blends_and_records_the_flag(self):
        """Source-level, because reaching `_angle_board` needs the whole streak scan. The
        two things that must not drift: the bar spans both leagues, and the fact that a
        pick was a cup tie is written onto the row where the snapshot will freeze it."""
        import inspect
        src = inspect.getsource(server._angle_rows)
        assert "cups.blend(league_avgs.get(r[\"league_id\"]), opp_avg, None)" in src
        assert "cross_league" in src

    def test_the_snapshot_freezes_whether_a_pick_was_a_cup_tie(self):
        """Derived afterwards from a fixture list that has since been resynced is exactly
        the survivorship problem the snapshot exists to avoid."""
        import inspect
        src = inspect.getsource(server)
        i = src.index('"opponent": nf.get("opponent"), "is_home": nf.get("is_home")')
        assert '"cross_league": bool(nf.get("cross_league"))' in src[i:i + 1200]


class TestTheGuardsThatWereAlreadyThere:
    def test_a_fixture_whose_side_is_missing_is_still_dropped(self, monkeypatch):
        rows = projections(monkeypatch, [BUSY],
                           [fixture(CUP_TIE, "ucl", BUSY, QUIET)], days=7)
        assert rows == {}

    def test_a_fixture_outside_the_window_is_still_dropped(self, monkeypatch):
        rows = projections(monkeypatch, [BUSY, QUIET],
                           [fixture(CUP_TIE, "ucl", BUSY, QUIET, hours=24 * 40)], days=7)
        assert rows == {}

    def test_a_kickoff_in_the_past_is_still_dropped(self, monkeypatch):
        rows = projections(monkeypatch, [BUSY, QUIET],
                           [fixture(CUP_TIE, "ucl", BUSY, QUIET, hours=-2)], days=7)
        assert rows == {}


class TestTheCompetitionsOwnGames:
    """Open a Champions League tie and every game listed was Serie A.

    That is the cup design working as written — a cup has no teams of its own, so the
    fixture points at the domestic rows and the model prices off twenty league games
    rather than four European ones. It is also not what somebody opening a European page
    is asking. The European results were in db.fixtures_played the whole time, stored by
    the cup sync against these same domestic team ids.
    """

    def detail(self, monkeypatch, fixtures, fid, played=()):
        monkeypatch.setattr(server, "db",
                            FakeDB([BUSY, QUIET], fixtures, fixtures_played=played))
        return run(server.fixture_detail(fid, user={"user_id": "u1", "member": True}))

    def tie(self, fid, home, away, hc, ac, date, **over):
        return {"fixture_id": fid, "league_id": "ucl", "round": "League Stage - 4",
                "home_team_id": home["team_id"], "away_team_id": away["team_id"],
                "home_name": home["team_id"], "away_name": away["team_id"],
                "date": date, "status": "played", "cup": True,
                "home_corners": hc, "away_corners": ac, "total_corners": hc + ac,
                "home_goals": 1, "away_goals": 0,
                "corners_known": True, "finished_as": "FT", **over}

    def test_a_cup_tie_carries_each_side_s_games_in_that_competition(self, monkeypatch):
        d = self.detail(monkeypatch,
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET, cup=True)], CUP_TIE,
                        played=[self.tie("ucl-9", BUSY, QUIET, 8, 2,
                                         "2026-11-03T20:00:00Z")])
        home = d["home_team"]["competition_form"]
        assert home["summary"]["games"] == 1
        assert home["games"][0]["won"] == 8
        assert d["away_team"]["competition_form"]["games"][0]["won"] == 2

    def test_a_league_fixture_does_not_grow_the_field_or_the_query(self, monkeypatch):
        # Nothing to add on a domestic page, and no read of the played store either —
        # this runs on every fixture page on the site.
        d = self.detail(monkeypatch, [fixture(DOMESTIC, "eng-pl", BUSY, QUIET)], DOMESTIC)
        assert d["home_team"]["competition_form"] is None
        assert d["away_team"]["competition_form"] is None

    def test_a_side_with_no_european_game_on_file_says_nothing(self, monkeypatch):
        # An empty panel reads as "they have played none in this competition", which on a
        # store that only keeps a window of results is a claim we cannot make.
        d = self.detail(monkeypatch,
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET, cup=True)], CUP_TIE)
        assert d["home_team"]["competition_form"] is None

    def test_the_domestic_form_is_still_there_underneath(self, monkeypatch):
        # ADDED, NOT SWAPPED. A European league phase is eight games a side and the store
        # holds a window of them; replacing forty domestic games with one would answer
        # the question asked and leave a worse page.
        d = self.detail(monkeypatch,
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET, cup=True)], CUP_TIE,
                        played=[self.tie("ucl-9", BUSY, QUIET, 8, 2,
                                         "2026-11-03T20:00:00Z")])
        assert d["home_team"]["recent"], "the domestic games were dropped"


class TestTheShotsYardstick:
    """`league_avg_shots` is the yardstick the suppression note measures a defence against
    — the one that says Benfica facing 7.4 shots at home is quiet rather than ordinary.

    It is computed from the same pool as `league_avg_corners`, which is what this pins: a
    cup tie reaches outside the fixture's own league for its teams, and if the shots half
    had been built off a narrower query it would come back 0.0 on exactly the fixtures the
    corner half was widened to cover. Zero is not a lie — the note reads it as "cannot
    measure" — but it would silence the note on every cup tie for no reason."""

    def detail(self, monkeypatch, teams, fixtures, fid):
        monkeypatch.setattr(server, "db", FakeDB(teams, fixtures))
        return run(server.fixture_detail(fid, user={"user_id": "u1", "member": True}))

    def test_a_league_fixture_carries_one(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, BUSY2],
                        [fixture(DOMESTIC, "eng-pl", BUSY, BUSY2)], DOMESTIC)
        assert d["league_avg_shots"] > 0

    def test_a_cup_tie_carries_one_too(self, monkeypatch):
        d = self.detail(monkeypatch, [BUSY, QUIET],
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET)], CUP_TIE)
        assert d["league_avg_shots"] > 0

    def test_it_is_measured_from_the_same_pool_as_the_corner_average(self, monkeypatch):
        # BUSY takes 16 shots a game, QUIET 10, so a pool holding both averages 13.
        d = self.detail(monkeypatch, [BUSY, QUIET],
                        [fixture(CUP_TIE, "ucl", BUSY, QUIET)], CUP_TIE)
        assert 12.5 <= d["league_avg_shots"] <= 13.5
