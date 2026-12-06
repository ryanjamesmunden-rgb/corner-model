"""Unit tests for FIND SIMILAR GAMES.

The one that matters most is test_the_corpus_never_sees_a_matchs_own_result: the whole
tool is worthless if a historical match's features are computed from data that includes
its outcome, and that failure is invisible — it shows up as unusually good hit rates, not
as an error. Everything else here guards a refusal: too few prior games, an unresolvable
opponent, a missing league average, a target with no close neighbours.

Pure functions — no API, no database."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import similar_games as sg  # noqa: E402


def m(date, opponent, home=True, cf=5, ca=5, gf=1, ga=1):
    return {"date": date, "opponent": opponent, "home": home,
            "corners_for": cf, "corners_against": ca, "goals_for": gf, "goals_against": ga}


def team(name, matches, league_id="L1"):
    return {"name": name, "team_id": name.lower(), "league_id": league_id,
            "real_matches": matches}


def days(n, offset=0):
    """n ascending date strings, rolling over months so no day exceeds 28."""
    return [f"2026-{1 + (offset + i) // 28:02d}-{((offset + i) % 28) + 1:02d}"
            for i in range(n)]


#: Games needed before a side's LAST match has enough prior history at its own venue.
#: Alternating venues halves the pool, so both floors double — and then one more, because
#: the final match is itself excluded from its own prior slice. Written as arithmetic
#: rather than a literal so the fixtures follow if the constants ever move.
ENOUGH = 2 * max(sg.MIN_SUBJECT_PRIOR, sg.MIN_OPPONENT_PRIOR) + 2


def season(opponent, n=ENOUGH, offset=0, **kw):
    """n games on ascending dates, alternating venue."""
    return [m(d, opponent, home=(i % 2 == 0), **kw)
            for i, d in enumerate(days(n, offset))]


def mirror(games, opponent):
    """The same fixtures seen from the other side: same dates, opposite venues."""
    return [m(g["date"], opponent, home=not g["home"],
              cf=g["corners_against"], ca=g["corners_for"],
              gf=g["goals_against"], ga=g["goals_for"]) for g in games]


# --- prior_slice: the no-leakage primitive ---
def test_prior_slice_is_strictly_before_the_date():
    games = [m("2026-01-01", "A"), m("2026-01-02", "B"), m("2026-01-03", "C")]
    got = sg.prior_slice(games, "2026-01-02", home=None)
    assert [g["opponent"] for g in got] == ["A"]


def test_a_same_day_game_is_excluded_not_included():
    """A side playing twice in a day is rare, and exactly the sort of rare thing that
    makes a hit rate inexplicably good."""
    games = [m("2026-01-02", "A"), m("2026-01-02", "B")]
    assert sg.prior_slice(games, "2026-01-02", home=None) == []


def test_prior_slice_filters_by_venue():
    games = [m("2026-01-01", "A", home=True), m("2026-01-02", "B", home=False)]
    assert len(sg.prior_slice(games, "2026-01-09", home=True)) == 1
    assert len(sg.prior_slice(games, "2026-01-09", home=False)) == 1
    assert len(sg.prior_slice(games, "2026-01-09", home=None)) == 2


def test_a_game_with_no_date_cannot_be_placed_so_is_dropped():
    assert sg.prior_slice([{"opponent": "A", "corners_for": 5}], "2026-01-09", None) == []


# --- rates ---
def test_rates_needs_every_key():
    pool = [m("2026-01-01", "A")]
    assert sg.rates(pool)["corners_for"] == 5.0
    missing = [{**pool[0], "goals_for": None}]
    assert sg.rates(missing) is None, "a half-built vector is a silent distance error"


def test_rates_of_an_empty_pool_is_none():
    assert sg.rates([]) is None


# --- vector ---
def test_vector_is_ratios_against_the_league_average():
    subj = {"corners_for": 6.0, "corners_against": 4.0, "goals_for": 1.2, "goals_against": 1.0}
    opp = {"corners_for": 5.0, "corners_against": 8.0, "goals_for": 1.0, "goals_against": 2.0}
    vec = sg.vector(subj, opp, lg_avg=4.0)
    assert vec == (1.5, 2.0, 1.2, 2.0, 1.25)
    assert len(vec) == len(sg.FEATURES)


@pytest.mark.parametrize("avg", [0, 0.0, None, -1])
def test_a_missing_or_zero_league_average_refuses_rather_than_substituting(avg):
    subj = {"corners_for": 6.0, "corners_against": 4.0, "goals_for": 1.2, "goals_against": 1.0}
    assert sg.vector(subj, subj, avg) is None


# --- the corpus, and the leakage rule ---
def test_the_corpus_never_sees_a_matchs_own_result():
    """THE TEST THIS MODULE EXISTS FOR.

    One side plays ten quiet games (2 corners) and then one enormous one (14). If the
    row for that eleventh match were built from season averages, its corner feature would
    be lifted by the 14 it is supposed to be predicting. Built from the prior slice it
    must look exactly like the quiet games that preceded it.
    """
    quiet = season("Opp", ENOUGH, cf=2, ca=4, gf=1, ga=1)
    blowup = m(days(1, ENOUGH + 5)[0], "Opp", home=True, cf=14, ca=4, gf=1, ga=1)
    subject = team("Subject", quiet + [blowup])
    opponent = team("Opp", mirror(quiet + [blowup], "Subject"))
    corpus = sg.build_corpus([subject, opponent], {"L1": 4.0})

    row = next(r for r in corpus
               if r["team"] == "Subject" and r["date"] == blowup["date"])
    assert row["corners"] == 14, "the realised outcome is still recorded"
    # ...but the feature describing the subject is the QUIET rate, untouched by the 14
    assert row["vector"][0] == pytest.approx(2.0 / 4.0)


def test_a_match_contributes_one_row_per_side():
    games = season("B", ENOUGH + 2, cf=6, ca=4)
    a, b = team("A", games), team("B", mirror(games, "A"))
    corpus = sg.build_corpus([a, b], {"L1": 5.0})
    on_a_date = [r for r in corpus if r["date"] == games[-1]["date"]]
    assert {r["team"] for r in on_a_date} == {"A", "B"}


def test_too_few_prior_games_drops_the_row():
    # enough games overall, but alternating venues leaves fewer than the floor at either
    games = season("B", sg.MIN_SUBJECT_PRIOR)
    a, b = team("A", games), team("B", mirror(games, "A"))
    assert sg.build_corpus([a, b], {"L1": 5.0}) == []


def test_an_unresolvable_opponent_drops_the_row():
    """Attributing one club's defensive record to another corrupts the feature silently;
    a thinner corpus is the cheaper mistake."""
    a = team("A", season("Someone Not In The Database", ENOUGH + 4))
    assert sg.build_corpus([a], {"L1": 5.0}) == []


def test_a_league_with_no_average_is_skipped():
    games = season("B", ENOUGH + 4)
    a = team("A", games, league_id="unknown")
    b = team("B", mirror(games, "A"), league_id="unknown")
    assert sg.build_corpus([a, b], {"L1": 5.0}) == []


def test_opponent_names_match_on_case_and_space():
    games = season("  b  ", ENOUGH + 4)
    a = team("A", games)
    b = team("B", mirror(games, "A"))
    assert sg.build_corpus([a, b], {"L1": 5.0}), "normalisation should let these resolve"


def test_a_match_with_no_corner_count_is_dropped():
    games = season("B", ENOUGH + 4)
    games[-1]["corners_for"] = None
    a, b = team("A", games), team("B", mirror(games, "A"))
    corpus = sg.build_corpus([a, b], {"L1": 5.0})
    assert not [r for r in corpus if r["team"] == "A" and r["date"] == games[-1]["date"]]


def test_the_opponent_is_read_at_the_opposite_venue():
    """A home subject meets an away opponent. If the opponent's prior were taken at the
    same venue as the subject's, the conceded figure would describe the wrong half of
    their season."""
    n = ENOUGH + 6
    dates = days(n)
    # The subject is ALWAYS at home, so its own venue pool is every game it has played.
    subject = team("S", [m(d, "O", home=True, cf=5, ca=5, gf=1, ga=1) for d in dates])
    # O leaks at home (ca=10) and is tight away (ca=2). Alternating, so both pools fill.
    o_games = [m(d, "S", home=(i % 2 == 0),
                 cf=5, ca=10 if i % 2 == 0 else 2, gf=1, ga=1)
               for i, d in enumerate(dates)]
    corpus = sg.build_corpus([subject, team("O", o_games)], {"L1": 5.0})
    rows = [r for r in corpus if r["team"] == "S"]
    assert rows
    # O's AWAY conceded figure is 2, not its home 10 and not the 6 of both pooled
    assert all(r["vector"][1] == pytest.approx(2.0 / 5.0) for r in rows)


# --- distance ---
def test_spread_is_zero_for_a_feature_every_row_agrees_on():
    corpus = [{"vector": (1.0, 1.0, 1.0, 1.0, 1.0)} for _ in range(5)]
    assert sg.spread(corpus) == (0.0,) * 5


def test_a_zero_spread_feature_is_ignored_rather_than_dividing_by_zero():
    sds = (1.0, 0.0, 1.0, 0.0, 0.0)
    d = sg.distance((0, 99, 0, 99, 99), (1, -99, 1, -99, -99), sds)
    # only features 0 and 2 count, each off by 1 -> sqrt(2/2) == 1
    assert d == pytest.approx(1.0)


def test_distance_is_zero_to_itself():
    v = (1.0, 2.0, 1.0, 1.5, 1.1)
    assert sg.distance(v, v, (0.5,) * 5) == 0.0


def test_distance_is_averaged_so_the_cap_means_the_same_thing():
    """With a sum, dropping a zero-spread feature would make every row look closer and
    MAX_DISTANCE would quietly change meaning."""
    five = sg.distance((0,) * 5, (1,) * 5, (1.0,) * 5)
    three = sg.distance((0,) * 5, (1,) * 5, (1.0, 1.0, 1.0, 0.0, 0.0))
    assert five == pytest.approx(1.0) and three == pytest.approx(1.0)


def test_all_features_have_no_spread_gives_zero_not_a_crash():
    assert sg.distance((1,) * 5, (2,) * 5, (0.0,) * 5) == 0.0


# --- nearest ---
def _corpus(n=40, is_home=True):
    return [{"vector": (1.0 + i / 100, 1.0, 1.0, 1.0, 1.0), "corners": i % 10,
             "is_home": is_home, "date": f"2026-01-{(i % 28) + 1:02d}",
             "team": f"T{i}", "opponent": "O", "league_id": "L1"} for i in range(n)]


def test_nearest_returns_closest_first_and_respects_k():
    rows = sg.nearest((1.0, 1.0, 1.0, 1.0, 1.0), _corpus(), is_home=True, k=5)
    assert len(rows) == 5
    assert [r["team"] for r in rows] == ["T0", "T1", "T2", "T3", "T4"]
    assert rows == sorted(rows, key=lambda r: r["distance"])


def test_venue_is_a_hard_filter():
    pool = _corpus(10, is_home=True) + _corpus(10, is_home=False)
    rows = sg.nearest((1.0, 1.0, 1.0, 1.0, 1.0), pool, is_home=False, k=50)
    assert rows and all(r["is_home"] is False for r in rows)


def test_a_target_with_no_close_neighbours_comes_back_empty():
    """The classic way this kind of tool misleads: an uncapped k-nearest search returns
    the eighty least-unlike rows in the database and calls them similar."""
    rows = sg.nearest((99.0, 99.0, 99.0, 99.0, 99.0), _corpus(), is_home=True,
                      k=80, max_distance=sg.MAX_DISTANCE)
    assert rows == []


def test_max_distance_is_inclusive_and_applied():
    pool = _corpus(40)
    sds = sg.spread(pool)
    rows = sg.nearest((1.0, 1.0, 1.0, 1.0, 1.0), pool, is_home=True, k=80,
                      max_distance=0.5, sds=sds)
    assert all(r["distance"] <= 0.5 for r in rows)
    assert len(rows) < 40


def test_exclude_drops_named_team_dates():
    pool = _corpus(10)
    out = sg.nearest((1.0, 1.0, 1.0, 1.0, 1.0), pool, is_home=True, k=50,
                     exclude={("T0", pool[0]["date"]), ("T1", pool[1]["date"])})
    assert {r["team"] for r in out}.isdisjoint({"T0", "T1"})


def test_an_empty_corpus_is_an_empty_answer():
    assert sg.nearest((1,) * 5, [], is_home=True) == []


def test_ties_break_deterministically():
    pool = [{"vector": (1.0,) * 5, "corners": 4, "is_home": True,
             "date": "2026-01-02", "team": "B", "league_id": "L1"},
            {"vector": (1.0,) * 5, "corners": 4, "is_home": True,
             "date": "2026-01-01", "team": "A", "league_id": "L1"}]
    rows = sg.nearest((1.0,) * 5, pool, is_home=True, k=2, sds=(1.0,) * 5)
    assert [r["date"] for r in rows] == ["2026-01-01", "2026-01-02"]


# --- outcome table ---
def test_outcome_table_counts_at_or_above_the_line():
    rows = [{"corners": c} for c in [3, 4, 5, 6, 7]]
    table = {t["line"]: t for t in sg.outcome_table(rows, lines=(4, 6))}
    assert table[4]["hits"] == 4 and table[4]["label"] == "4+"
    assert table[6]["hits"] == 2


def test_every_rate_carries_an_interval_and_a_break_even():
    rows = [{"corners": 6}] * 55 + [{"corners": 2}] * 25
    row = next(t for t in sg.outcome_table(rows, lines=(5,)) if t["line"] == 5)
    assert row["hits"] == 55 and row["n"] == 80
    assert row["pct"] == pytest.approx(68.8, abs=0.1)
    assert row["lo"] < row["pct"] < row["hi"]
    # the break-even price the empirical rate implies, as a yardstick not a fair price
    assert row["break_even"] == pytest.approx(80 / 55, abs=0.01)


def test_a_rung_nothing_cleared_has_no_break_even_rather_than_infinity():
    rows = [{"corners": 1}] * 20
    row = sg.outcome_table(rows, lines=(8,))[0]
    assert row["hits"] == 0 and row["break_even"] is None


def test_an_empty_neighbour_set_produces_no_percentages():
    row = sg.outcome_table([], lines=(5,))[0]
    assert row["n"] == 0 and row["pct"] is None


def test_the_default_lines_are_the_ones_the_site_prices():
    from calibration import TEAM_LINES
    assert sg.LINES == TEAM_LINES
    assert [t["line"] for t in sg.outcome_table([{"corners": 5}])] == list(TEAM_LINES)


# --- summary ---
def test_summarise_reports_what_the_neighbour_set_actually_is():
    rows = [{"corners": 4, "distance": 0.1, "date": "2026-01-01", "league_id": "L1"},
            {"corners": 8, "distance": 0.3, "date": "2026-03-01", "league_id": "L2"},
            {"corners": 6, "distance": 0.2, "date": "2026-02-01", "league_id": "L1"}]
    s = sg.summarise(rows)
    assert s["n"] == 3
    assert s["mean_corners"] == 6.0
    assert s["distance"] == {"min": 0.1, "median": 0.2, "max": 0.3}
    assert s["span"] == {"first": "2026-01-01", "last": "2026-03-01"}
    assert s["leagues"] == 2


def test_summarise_of_nothing_is_not_a_crash():
    assert sg.summarise([])["n"] == 0


# --- end to end, on the shape the user actually asks for ---
def _pairing(tag, cf, ca, n=ENOUGH + 6, league="L1"):
    """Two teams that only play each other: a side winning `cf`, meeting one shipping it.

    Returns both team documents. `tag` keeps the names unique so several pairings can sit
    in one corpus without the name index merging them.
    """
    games = [m(d, f"{tag}-def", home=(i % 2 == 0),
               cf=cf + (i % 3) - 1, ca=ca, gf=1, ga=1)   # a little spread within the pair
             for i, d in enumerate(days(n))]
    return [team(f"{tag}-att", games, league), team(f"{tag}-def", mirror(games, f"{tag}-att"), league)]


def test_the_sheffield_united_west_ham_shape_comes_back():
    """A strong-corner away side that does not score much, at a home side that concedes
    plenty — the query this was built for.

    The corpus holds two kinds of fixture: four pairings where the attacking side wins
    about 8 corners against a side shipping 8, and four where it wins about 2 against a
    side shipping 2. Asking for the first shape must return the first kind.
    """
    teams = []
    for i in range(4):
        teams += _pairing(f"big{i}", cf=8, ca=8)
    for i in range(4):
        teams += _pairing(f"small{i}", cf=2, ca=2)
    corpus = sg.build_corpus(teams, {"L1": 5.0})
    assert corpus, "the pipeline should produce rows from realistic team documents"

    away_big = [r for r in corpus if r["team"].startswith("big") and r["is_home"] is False
                and r["team"].endswith("-att")]
    assert away_big, "the away side's match-sides should be in the corpus"
    target = away_big[0]["vector"]

    # Nearest first, and the nearest are the high-corner analogues rather than the quiet ones
    rows = sg.nearest(target, corpus, is_home=False, k=sg.DEFAULT_K, max_distance=1.0)
    assert rows
    assert all(r["team"].startswith("big") for r in rows[:10])
    table = {t["line"]: t for t in sg.outcome_table(rows)}
    assert table[5]["pct"] > 80.0, "an 8-corner cluster clears 5+ nearly always"
    assert table[3]["pct"] == 100.0


def _slow_corpus(teams, league_avgs):
    """The reference implementation build_corpus used to BE, kept here as the thing the
    running-sum version is checked against.

    prior_slice + rates are still the readable definition of a prior slice — every rule
    about leakage is stated on them — so the fast path is only legitimate if it agrees
    with them exactly. This is that comparison, written out rather than asserted in prose.
    """
    by_name = {}
    for t in teams or []:
        key = str((t or {}).get("name") or "").strip().lower()
        if not key:
            continue
        prev = by_name.get(key)
        if prev is None or len(t.get("real_matches") or []) > len(prev.get("real_matches") or []):
            by_name[key] = t

    def sorted_matches(team):
        return sorted([m for m in ((team or {}).get("real_matches") or []) if (m or {}).get("date")],
                      key=lambda m: str(m.get("date")))

    out = []
    for team in by_name.values():
        lid = (team or {}).get("league_id")
        lg_avg = league_avgs.get(lid)
        if not lg_avg:
            continue
        own = sorted_matches(team)
        for mm in own:
            realised = sg._num(mm.get("corners_for"))
            if realised is None:
                continue
            date, is_home = str(mm.get("date")), bool(mm.get("home"))
            opp = by_name.get(str(mm.get("opponent") or "").strip().lower())
            if not opp:
                continue
            sp = sg.prior_slice(own, date, home=is_home)
            if len(sp) < sg.MIN_SUBJECT_PRIOR:
                continue
            op = sg.prior_slice(sorted_matches(opp), date, home=not is_home)
            if len(op) < sg.MIN_OPPONENT_PRIOR:
                continue
            vec = sg.vector(sg.rates(sp), sg.rates(op), lg_avg)
            if vec is None:
                continue
            out.append({"vector": vec, "corners": realised, "is_home": is_home,
                        "date": date, "team": team.get("name"),
                        "subject_prior": len(sp), "opponent_prior": len(op)})
    return out


def _key(rows):
    return sorted((r["team"], r["date"], r["is_home"], r["corners"],
                   r["subject_prior"], r["opponent_prior"],
                   tuple(round(v, 12) for v in r["vector"])) for r in rows)


def test_the_running_sum_build_agrees_with_the_slow_definition():
    """An optimisation that changes an answer is a bug wearing a performance badge."""
    import random
    rnd = random.Random(20261206)
    names = [f"Club{i}" for i in range(9)]
    teams = []
    for i, name in enumerate(names):
        dates = days(34, offset=i)
        ms = []
        for j, d in enumerate(dates):
            opp = names[(i + 1 + (j % 5)) % len(names)]
            if opp == name:
                opp = names[(i + 3) % len(names)]
            ms.append({
                "date": d, "opponent": opp, "home": (j % 2 == 0),
                "corners_for": rnd.choice([0, 2, 4, 5, 6, 7, 9, 12]),
                "corners_against": rnd.choice([1, 3, 4, 5, 8]),
                "goals_for": rnd.choice([0, 1, 2, 3]),
                "goals_against": rnd.choice([0, 1, 2]),
            })
        teams.append(team(name, ms))
    avgs = {"L1": 5.0}
    fast, slow = sg.build_corpus(teams, avgs), _slow_corpus(teams, avgs)
    assert fast, "the fixture should produce rows at all"
    assert _key(fast) == _key(slow)


def test_they_agree_when_the_record_has_holes_in_it():
    """The case a single shared denominator would get wrong: `rates` averages each
    quantity over the games that carry it, and refuses a slice where any one of the four
    has nothing at all."""
    import random
    rnd = random.Random(7)
    names = ["A", "B", "C", "D", "E", "F"]
    teams = []
    for i, name in enumerate(names):
        ms = []
        for j, d in enumerate(days(30, offset=i)):
            opp = names[(i + 1 + (j % 3)) % len(names)]
            if opp == name:
                opp = names[(i + 2) % len(names)]
            row = {"date": d, "opponent": opp, "home": (j % 2 == 0),
                   "corners_for": rnd.choice([3, 5, 7, None]),
                   "corners_against": rnd.choice([2, 4, 6, None]),
                   "goals_for": rnd.choice([0, 1, 2, None]),
                   "goals_against": rnd.choice([0, 1, None])}
            ms.append(row)
        teams.append(team(name, ms))
    avgs = {"L1": 4.5}
    assert _key(sg.build_corpus(teams, avgs)) == _key(_slow_corpus(teams, avgs))


def test_they_agree_when_two_games_share_a_date():
    """bisect_left and `>=` must make the same cut, including on a duplicate date."""
    names = ["A", "B", "C", "D", "E", "F"]
    teams = []
    for i, name in enumerate(names):
        ms = []
        ds = days(28, offset=i)
        ds[10] = ds[9]                     # a double-header
        for j, d in enumerate(ds):
            opp = names[(i + 1 + (j % 3)) % len(names)]
            if opp == name:
                opp = names[(i + 2) % len(names)]
            ms.append({"date": d, "opponent": opp, "home": (j % 2 == 0),
                       "corners_for": 4 + (j % 5), "corners_against": 3 + (j % 4),
                       "goals_for": j % 3, "goals_against": (j + 1) % 3})
        teams.append(team(name, ms))
    avgs = {"L1": 5.0}
    assert _key(sg.build_corpus(teams, avgs)) == _key(_slow_corpus(teams, avgs))


def test_the_build_is_fast_enough_for_the_backend_it_runs_on():
    """A guard against a reintroduced inner scan, not a benchmark.

    The honest figures, since an unmeasured claim here would be worse than none: at the
    shape this database is really in — 20 matches a side — the running-sum build is about
    twice the slow path, roughly two seconds on the tenth of a CPU this deploys to.
    Survivable either way. The ceiling below is deliberately far above both, because what
    it is actually protecting against is somebody putting a full scan back inside the
    per-match loop, which is quadratic and would not be survivable.
    """
    import time
    names = [f"T{i}" for i in range(140)]
    teams = []
    for i, name in enumerate(names):
        ms = [{"date": d, "opponent": names[(i + 1 + (j % 7)) % len(names)],
               "home": (j % 2 == 0), "corners_for": 4 + (j % 6),
               "corners_against": 3 + (j % 5), "goals_for": j % 3,
               "goals_against": (j + 1) % 3}
              for j, d in enumerate(days(40, offset=i % 20))]
        teams.append(team(name, ms))
    started = time.perf_counter()
    corpus = sg.build_corpus(teams, {"L1": 5.0})
    elapsed = time.perf_counter() - started
    assert len(corpus) > 1000
    assert elapsed < 2.0, f"corpus build took {elapsed:.2f}s for {len(teams)} teams"


def test_the_cap_is_what_keeps_the_quiet_games_out():
    """Why MAX_DISTANCE exists, demonstrated.

    A balanced two-cluster corpus standardises so that the far cluster sits at a distance
    of almost exactly 2.0 whatever the raw numbers are — scaling each feature by its own
    spread is what makes it scale-free. So an uncapped search happily returns the 2-corner
    games as "similar" to an 8-corner one, and the rung percentages become an average of
    two populations that have nothing to do with each other.
    """
    teams = []
    for i in range(4):
        teams += _pairing(f"big{i}", cf=8, ca=8)
    for i in range(4):
        teams += _pairing(f"small{i}", cf=2, ca=2)
    corpus = sg.build_corpus(teams, {"L1": 5.0})
    target = next(r for r in corpus if r["team"].startswith("big")
                  and r["team"].endswith("-att") and r["is_home"] is False)["vector"]

    tight = sg.nearest(target, corpus, is_home=False, k=500, max_distance=1.0)
    wide = sg.nearest(target, corpus, is_home=False, k=500, max_distance=5.0)
    assert len({r["team"].split("-")[0][:3] for r in tight}) == 1, "one cluster only"
    assert len(wide) > len(tight), "lifting the cap pulls the unlike games in"
    # and the damage it would do to the number a reader acts on
    assert (sg.outcome_table(tight)[2]["pct"] or 0) > (sg.outcome_table(wide)[2]["pct"] or 0)
