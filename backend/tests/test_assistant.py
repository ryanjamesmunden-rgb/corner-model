"""The two things that decide whether the assistant works: what it costs, and whether it lies.

SIZE IS A CORRECTNESS PROPERTY HERE, not a nicety. A tool loop re-sends its history every
turn, so a fat tool result is billed again on each turn that follows it. /api/streaks is
~220,000 tokens — about 35p on Sonnet in one result, a sixth of a £2 monthly cap for a
single question — so handing a model this app's own payloads is the whole failure. Every
shaper is pinned to a character budget below; a regression that quietly doubles one of
them costs real money per question and nothing else would notice.

AND THE HONESTY RULES ARE TESTABLE. A clean sweep having no price, a record keeping its
denominator, a refused line coming back marked refused rather than dropped, and the board
keeping the order the site ranked it in — each of those is a way the assistant would state
something false while looking entirely normal.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assistant  # noqa: E402
import daily_card  # noqa: E402


def game(opponent, won, conceded=4, gf=1, ga=0, home=True, total=None):
    return {"opponent": opponent, "won": won, "conceded": conceded,
            "total": total if total is not None else won + conceded,
            "gf": gf, "ga": ga, "home": home}


def rung(**kw):
    r = {"about": "Barnsley", "label": "6+", "price": 2.10, "book_name": "Bet365",
         # `group` is what makes a rung gradeable — an under or a both-teams rung can
         # never be frozen, so daily_card refuses it and so must the assistant.
         "group": "home", "line": 6.0,
         "fair_odds": 1.82, "prob": 55.0, "break_even": 47.6, "ev": 15.4,
         "margin": 22.4, "stake_tier": "top", "fixture_id": "eng-l1-1",
         "home_name": "Barnsley", "away_name": "Mansfield",
         "league_name": "League One", "date": "2026-12-20T15:00:00+00:00",
         "sides": [{"label": "won", "hits": 7, "games": 10},
                   {"label": "conceded", "hits": 8, "games": 9}],
         "passes": True}
    r.update(kw)
    return r


# ---- what it costs ---------------------------------------------------------------------

def size(payload):
    """Characters of JSON — a stand-in for tokens at roughly 4 characters each."""
    return len(json.dumps(payload, separators=(",", ":")))


def test_a_team_record_stays_a_few_hundred_tokens():
    games = [game(f"Opponent {i}", 5 + (i % 4)) for i in range(40)]
    out = assistant.shape_team_record("Barnsley", 6, "home", games,
                                      league_avg=5.39, team_id="eng-l1-747")
    # 40 games went in; the window is what the boards use, and the rest is paid-for noise.
    assert len(out["games"]) == assistant.MAX_GAMES
    assert size(out) < 1600, f"team record grew to {size(out)} chars"


def test_a_value_board_stays_a_few_hundred_tokens():
    out = assistant.shape_value_board([rung(fixture_id=f"f{i}") for i in range(40)],
                                      day_label="Sat 20 Dec")
    assert out["count"] == assistant.MAX_PICKS
    assert size(out) < 4000, f"value board grew to {size(out)} chars"


def test_a_fixture_ladder_stays_a_few_hundred_tokens():
    out = assistant.shape_fixture_lines(
        "Barnsley", "Mansfield", "League One", "2026-12-20T15:00:00+00:00",
        [rung(label=f"{n}+") for n in range(3, 20)], fixture_id="eng-l1-1")
    assert len(out["lines"]) == assistant.MAX_RUNGS
    assert size(out) < 3000, f"fixture ladder grew to {size(out)} chars"


def test_the_tool_definitions_themselves_are_small():
    # These ride on EVERY request in the conversation, so they are the one cost paid
    # whether or not a tool is called.
    assert size(assistant.TOOLS) < 5000, f"tool defs grew to {size(assistant.TOOLS)} chars"
    assert len(assistant.SYSTEM) < 4000, f"system prompt grew to {len(assistant.SYSTEM)} chars"


# ---- whether it tells the truth ---------------------------------------------------------

def test_a_clean_sweep_has_no_price():
    # 4 from 4 is not 1.00 — it is a sample that has not met a loss, and printing 1.00
    # beside a bookmaker's 1.80 invites the exact bet the record floor exists to refuse.
    assert assistant.record_odds(4, 4) is None
    assert assistant.record_odds(10, 10) is None


def test_no_hits_has_no_price_either():
    assert assistant.record_odds(0, 10) is None


def test_a_real_record_prices_as_games_over_hits():
    assert assistant.record_odds(5, 10) == 2.0
    assert assistant.record_odds(7, 10) == 1.43


def test_a_record_keeps_its_denominator():
    games = [game("A", 7), game("B", 3), game("C", 6), game("D", 2)]
    out = assistant.shape_team_record("Barnsley", 6, "home", games)
    assert out["landed"] == "2 of 4"
    assert out["pct"] == 50.0
    # Both forms, so the model never has to derive one from the other.
    assert out["record_odds"] == 2.0


def test_the_line_is_reached_not_exceeded():
    # "Over 5.5" is line 6, and a game of exactly 6 WINS it. An off-by-one here reports
    # a losing bet as a winner and nothing downstream would catch it.
    out = assistant.shape_team_record("X", 6, "home", [game("A", 6), game("B", 5)])
    assert out["landed"] == "1 of 2"
    assert [g["hit"] for g in out["games"]] == [True, False]


def test_counting_picks_the_right_column():
    g = [game("A", won=3, conceded=9, total=12)]
    assert assistant.shape_team_record("X", 6, "home", g, pick="won")["landed"] == "0 of 1"
    assert assistant.shape_team_record("X", 6, "home", g, pick="conceded")["landed"] == "1 of 1"
    assert assistant.shape_team_record("X", 10, "home", g, pick="total")["landed"] == "1 of 1"


def test_the_shaped_record_names_which_column_it_counted():
    # A caller that asked the wrong one gets zero hits, not an error, so the payload has
    # to say what it counted or the model reports "never" for a question about conceding.
    out = assistant.shape_team_record("X", 6, "away", [game("A", 7)], pick="conceded")
    assert out["counting"] == "conceded"
    assert out["venue"] == "away"


def test_a_game_with_no_corner_count_is_dropped_not_counted_as_a_miss():
    out = assistant.shape_team_record("X", 6, "home", [game("A", 7), {"opponent": "B"}])
    assert out["landed"] == "1 of 1"


def test_a_missing_score_leaves_the_result_blank_rather_than_guessing_a_draw():
    out = assistant.shape_team_record("X", 6, "home", [game("A", 7, gf=None, ga=None)])
    assert out["games"][0]["result"] is None


def test_the_result_carries_the_score_not_just_a_letter():
    out = assistant.shape_team_record("X", 6, "home", [game("A", 7, gf=0, ga=2)])
    assert out["games"][0]["result"] == "L 0-2"


# ---- it reads the site's order, it does not form one -------------------------------------

def test_the_board_preserves_the_order_it_was_given():
    # THE BUG THIS CATCHES. Re-sorting here is a second implementation of verified.rank,
    # and the specific way it goes wrong is known: rank on EV and the longest price on
    # every ladder floats to the top, which is how a 21% record once led the board.
    # All three qualify; only their margins differ, and NOT in the order given. A shaper
    # that sorted would put "second" first.
    rows = [rung(fixture_id="first", margin=8.0, ev=9.0),
            rung(fixture_id="second", margin=50.0, ev=90.0),
            rung(fixture_id="third", margin=20.0, ev=40.0)]
    out = assistant.shape_value_board(rows)
    assert [p["link"].rsplit("/", 1)[-1] for p in out["picks"]] == ["first", "second", "third"]


def test_a_rung_that_fails_the_rules_is_not_on_the_board():
    rows = [rung(fixture_id="ok"),
            rung(fixture_id="thin", sides=[{"label": "a", "hits": 2, "games": 10},
                                           {"label": "b", "hits": 3, "games": 9}],
                 stake_tier="none", margin=-5.0, passes=False)]
    out = assistant.shape_value_board(rows)
    assert [p["link"].rsplit("/", 1)[-1] for p in out["picks"]] == ["ok"]


def test_the_board_states_the_rules_it_applied():
    out = assistant.shape_value_board([rung()])
    assert str(daily_card.MIN_ODDS) in out["rules_applied"]
    assert f"{daily_card.MIN_RECORD_WEAK:.0f}%" in out["rules_applied"]
    assert "margin over break-even" in out["ranked_by"]


def test_a_refused_line_is_marked_refused_rather_than_dropped():
    # "Over 13.5 at 3.80" with the biggest EV on the fixture and 3 of 10 behind it is the
    # shape the record floor exists to catch. Hiding it would let the model present the
    # next rung down as the only line on the board.
    bad = rung(label="14+", price=3.80, ev=93.0, margin=-5.0, stake_tier="none",
               passes=False,
               sides=[{"label": "a", "hits": 3, "games": 10},
                      {"label": "b", "hits": 4, "games": 9}])
    out = assistant.shape_fixture_lines("A", "B", "L", "2026-12-20T15:00:00+00:00",
                                        [bad, rung()])
    assert len(out["lines"]) == 2
    # Qualifying first, refused after — but present either way.
    assert [l["qualifies"] for l in out["lines"]] == [True, False]
    assert out["lines"][1]["record"] == "3 of 10 · 4 of 9"


def test_an_unchecked_rung_says_not_checked_rather_than_zero():
    # An unknown record is not a bad one, and reporting it as 0 of 0 would read as a side
    # that has never done it.
    out = assistant.shape_pick(rung(sides=[]))
    assert out["record"] == "not checked"


def test_a_typed_price_says_so_where_a_bookmaker_would_be_named():
    out = assistant.shape_pick(rung(book_name=None, typed=True))
    assert out["book"] == "typed in, unverified"


def test_a_price_with_no_source_at_all_is_null_not_invented():
    out = assistant.shape_pick(rung(book_name=None, typed=False))
    assert out["book"] is None


def test_the_margin_is_labelled_as_points_not_percent():
    # "+22%" and "+22pp" read alike and mean different things; the board ranks on points.
    out = assistant.shape_pick(rung(margin=22.4))
    assert out["margin_pp"] == 22.4
    assert "margin" not in out or out.get("margin") is None


def test_every_named_bet_carries_a_link_to_check_it_on():
    out = assistant.shape_pick(rung(fixture_id="nor-el-9"))
    assert out["link"] == f"{assistant.SITE}/fixture/nor-el-9"


def test_a_row_with_no_fixture_id_gets_no_link_rather_than_a_broken_one():
    assert assistant.shape_pick(rung(fixture_id=""))["link"] is None


# ---- the contract between the tools and the loop ------------------------------------------

def test_every_tool_has_a_schema_that_closes():
    # additionalProperties:false and a required list are what `strict` needs; without them
    # a hallucinated argument arrives as a silent extra key.
    for t in assistant.TOOLS:
        s = t["input_schema"]
        assert s["additionalProperties"] is False, t["name"]
        assert s["required"], t["name"]
        for key in s["required"]:
            assert key in s["properties"], f"{t['name']} requires undeclared {key}"


def test_tool_names_are_unique_and_match_the_lookup_set():
    names = [t["name"] for t in assistant.TOOLS]
    assert len(names) == len(set(names))
    assert assistant.TOOL_NAMES == frozenset(names)


def test_the_system_prompt_states_the_rules_it_must_not_break():
    s = assistant.SYSTEM
    for must in ["Never calculate", "denominator", "18+", "begambleaware.org",
                 "qualifies:false", "do not re-rank", "clean sweep"]:
        assert must.lower() in s.lower(), f"system prompt no longer says: {must}"


def test_the_system_prompt_carries_the_live_rule_numbers():
    # Hard-coding 1.60 in the prose would drift the day daily_card changes it.
    assert f"{daily_card.MIN_ODDS:.2f}" in assistant.SYSTEM
    assert f"{daily_card.MIN_RECORD_WEAK:.0f}%" in assistant.SYSTEM


def test_the_line_argument_is_documented_as_the_number_to_reach():
    # The single likeliest wrong argument: "over 5.5" sent as 5 instead of 6.
    line = next(t for t in assistant.TOOLS
                if t["name"] == "team_corner_record")["input_schema"]["properties"]["line"]
    assert "5.5" in line["description"] and "6" in line["description"]


# ---- the cap, which is the promise that this cannot outrun a subscription ----------------

class Usage:
    """What the SDK hands back — an object, not a dict."""
    def __init__(self, **kw):
        self.input_tokens = kw.get("input_tokens", 0)
        self.output_tokens = kw.get("output_tokens", 0)
        self.cache_read_input_tokens = kw.get("cache_read_input_tokens", 0)
        self.cache_creation_input_tokens = kw.get("cache_creation_input_tokens", 0)


def test_cost_is_read_from_the_usage_block_in_either_shape():
    u = {"input_tokens": 1_000_000, "output_tokens": 0}
    assert assistant.usd_cost(u, "claude-sonnet-5-5") == 2.00
    assert assistant.usd_cost(Usage(**u), "claude-sonnet-5-5") == 2.00


def test_output_is_priced_separately_from_input():
    assert assistant.usd_cost({"output_tokens": 1_000_000}, "claude-sonnet-5-5") == 10.00


def test_cached_input_is_priced_at_the_cache_rate_not_the_input_rate():
    # Counting a cache read as full-price input would overstate spend and cut members off
    # early; counting it as free would understate it and blow the cap.
    assert assistant.usd_cost({"cache_read_input_tokens": 1_000_000},
                              "claude-sonnet-5-5") == 0.10


def test_an_unknown_model_is_priced_as_the_dearest_one_not_as_free():
    # A cap that fails open is not a cap, and a model nobody priced is exactly the case
    # where it would.
    dear = max(assistant.PRICES.values(), key=lambda p: p[1])
    assert assistant.usd_cost({"output_tokens": 1_000_000}, "claude-not-a-model") == dear[1]


def test_a_missing_usage_field_counts_as_zero_rather_than_throwing():
    assert assistant.usd_cost({}, "claude-sonnet-5-5") == 0.0
    assert assistant.usd_cost({"input_tokens": None}, "claude-sonnet-5-5") == 0.0


def test_a_realistic_question_leaves_room_for_a_month_of_them():
    """The number that decides whether the cap feels generous or mean.

    A compact loop is roughly 7k billed input and 1.2k output. If a change to the shapers
    or the prompt pushes a question past about 5p, a £2 allowance stops being "ask
    freely" and starts being a limit members notice.
    """
    one = assistant.usd_cost({"input_tokens": 7000, "output_tokens": 1200},
                             "claude-sonnet-5-5")
    assert one < 0.06, f"a question now costs ${one:.4f}"
    assert assistant.MONTHLY_CAP_USD / one > 40, "a month now buys fewer than 40 questions"
