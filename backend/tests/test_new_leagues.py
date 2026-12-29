"""The leagues added on 29 December, and the one that was asked for and refused.

A league here is not a name on a list — adding one makes the sync pull its fixtures and
the boards price them, so a league with no corner data produces SEEDED numbers on a site
that sells measured ones. That failure is invisible: every team gets an average and
every fixture a lambda, all of it synthetic. So each entry has a probe behind it, and
these tests pin the three facts a future edit could quietly undo.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import daily_card
import leagues_meta
import streak_card

ADDED = {"ger-l3": 80, "bel-cpl": 145, "pol-ek": 106}


class TestTheThreeThatQualified:
    def test_each_is_present_with_the_probed_api_id(self):
        for key, api in ADDED.items():
            assert key in leagues_meta.LEAGUE_META, f"{key} missing"
            assert leagues_meta.LEAGUE_META[key]["api"] == api, (
                f"{key} must stay on api {api} — the id the probe confirmed. A different "
                "number is a different competition, however plausible it looks.")

    def test_every_league_has_a_flag(self):
        # A new country prefix is the thing most easily forgotten, and the cost is a
        # card that prints ⚽ beside one league while every other line carries a flag.
        for key in leagues_meta.LEAGUE_META:
            country = leagues_meta.LEAGUE_META[key]["country"]
            assert country in daily_card.FLAGS, f"{key} ({country}) has no card flag"
            assert country in streak_card.FLAGS, f"{key} ({country}) has no streak flag"

    def test_poland_reached_both_flag_maps(self):
        # Two copies of the same dict in two modules; adding to one and not the other
        # ships a card that flags Poland and a streak post that does not.
        assert daily_card.FLAGS["Poland"] == streak_card.FLAGS["Poland"]

    def test_country_resolves_from_the_league_id_alone(self):
        # The real board rows carry league_id and no country, so this is the path the
        # card actually takes. Pinned per added league rather than in general, because
        # the general case already passed while every flag printed as a ball.
        for key, country in (("ger-l3", "Germany"), ("bel-cpl", "Belgium"),
                             ("pol-ek", "Poland")):
            assert daily_card.country_of({"league_id": key}) == country
            assert daily_card.FLAGS[daily_card.country_of({"league_id": key})] != "⚽"


class TestTheNationalLeagueStaysOut:
    def test_it_is_not_in_the_league_list(self):
        # Asked for by name on 29 December and re-probed that day: the provider still
        # files corners=0/4 shots=0/4 for api 43, on a record DEEPER than most leagues
        # here (FT=287). Depth was never the problem. If a future edit adds it, this
        # test is the place that says what to check first.
        assert "eng-nl" not in leagues_meta.LEAGUE_META
        assert not any(v["api"] == 43 for v in leagues_meta.LEAGUE_META.values())

    def test_the_reason_is_recorded_where_someone_would_look(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "leagues_meta.py")).read()
        assert "RE-PROBED 29 DEC 2026" in src, (
            "the re-probe must stay recorded — without it the next person re-spends the "
            "credits and reaches the same answer")
