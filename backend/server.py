from fastapi import FastAPI, APIRouter, HTTPException, Depends, Request, Response
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import asyncio
import contextvars
import os
import secrets
import logging
import math
import random
import re
import time
import uuid

import auth
import billing
import icsfeed
import signup
import telegram_bot
import trial_cap
from pathlib import Path
from pydantic import BaseModel
from typing import List, Optional, Dict, Tuple
from datetime import datetime, date, timezone, timedelta
from zoneinfo import ZoneInfo
from collections import Counter, defaultdict, deque

import settlement
import angle_of_day
import bot_cards
import cup_form
import cups
import feedback
import h2h
import log_redact
import record_view
import calibration
import combined
import banker
import book_table
import markets
import price_review
import week_card
import league_change
import oddities
import projection_record
import state_corners
import formations
import odds_feed
import placements as placements_lib
import possession_splits
import provider_budget
import similar_games
import verified
import game_state
import daily_card
import assistant
from pick_context import pick_context
from settlement import settle_pending

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

app = FastAPI()
api_router = APIRouter(prefix="/api")

logging.basicConfig(level=logging.INFO)
# IMMEDIATELY AFTER basicConfig, because there are no handlers to filter before it and the
# very first outbound call could otherwise be logged in the clear. Telegram puts the bot
# token in the URL PATH and httpx logs every request URL at INFO, so this level — set right
# above — was publishing the token on every message the bot sent. See log_redact.
log_redact.install()
logger = logging.getLogger(__name__)

# ----------------------------- Poisson Engine -----------------------------

def poisson_pmf(k: int, lam: float) -> float:
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def poisson_ge(k: int, lam: float) -> float:
    if k <= 0:
        return 1.0
    cum = sum(poisson_pmf(i, lam) for i in range(0, k))
    return max(0.0, min(1.0, 1.0 - cum))


def fair_odds(p: float) -> Optional[float]:
    if p <= 0:
        return None
    return round(1.0 / p, 2)


def ev_percent(book_odds: float, p: float) -> float:
    return round((book_odds * p - 1.0) * 100.0, 2)


def tier_for_ev(ev: float) -> str:
    if ev >= 5.0:
        return "strong"
    if ev >= 0.0:
        return "small"
    return "none"


# HOW BIG AN EDGE IS TOO BIG TO BELIEVE.
#
# A board ranked by EV is ranked by how far the model disagrees with the market, and the
# top of it is therefore a mix of real edges and the lines the model has got MOST wrong.
# The board said so in a footnote for months and then sorted the errors to the top of the
# page anyway, which is the worst of both: the warning is there to be scrolled past and
# the first thing a reader sees is the junk.
#
# A corner market is quoted by thirty-odd books and arbitraged between them. An edge of a
# few per cent is a line the market has shaded; thirty per cent is the market having
# missed something, which happens but is rare; past a hundred the price is not a price.
# These are the two places to draw the line, and they are deliberately generous — the
# point is to stop an error heading the board, not to hide a real outlier.
EV_CREDIBLE_MAX = 30.0
EV_HARD_CAP = 100.0

#: How far clear of the SECOND best price the top one can be before it is one book on its
#: own rather than a market. quote_spread's own note makes the argument.
EV_OUTLIER_SPREAD = 5.0

#: Fewer books than this and there is no market to compare against, so an outlier cannot
#: be told from a consensus either way.
EV_QUORUM = 3

#: Worst first: the sort has to put the believable rows at the top, and `credible` is the
#: default for a row carrying no EV at all so that a board of unpriced rows is unchanged.
CREDIBILITY_ORDER = {"credible": 0, "stretch": 1, "outlier": 2, "implausible": 3}


def ev_credibility(ev: Optional[float], spread: Optional[dict] = None) -> Optional[dict]:
    """Whether an edge this big is a finding or a fault, and which kind of fault.

    THE SPREAD IS WHAT SEPARATES THE TWO, and it was already computed and thrown away.
    A 40% edge against a price only one book quotes is a mispriced LINE — a wrong
    half-point, a stale number — and the fix is to go and look at what is stored. A 40%
    edge against a price every book agrees on is a real price, so the disagreement is
    between the model and the whole market, and the thing to go and look at is the
    projection. Same number on screen, opposite jobs, and a single threshold cannot tell
    them apart.

    Returns None when there is no EV to judge, so a row with no priced market is left
    exactly as it was rather than being labelled.
    """
    if ev is None:
        return None
    if ev <= EV_CREDIBLE_MAX:
        return {"band": "credible", "note": ""}
    # The size is already on screen beside the note, so the note says what to DO about it
    # rather than repeating the number back.
    if ev > EV_HARD_CAP:
        return {"band": "implausible",
                "note": "Not an edge. A price this far from fair is stored against the "
                        "wrong line or is long stale — check it before anything else."}
    books = (spread or {}).get("books") or 0
    over_second = (spread or {}).get("over_second")
    if books >= EV_QUORUM and over_second is not None:
        if over_second <= EV_OUTLIER_SPREAD:
            return {"band": "stretch",
                    "note": f"All {books} books are within {over_second:.1f}% of this "
                            f"price, so the price is real and the model is the one out "
                            f"on its own. Check the projection, not the odds."}
        return {"band": "outlier",
                "note": f"This book is {over_second:.1f}% clear of the next best of "
                        f"{books}. One book alone at a price is more often a wrong line "
                        f"than a gift — check the line before the model."}
    return {"band": "stretch",
            "note": "An edge this big needs the market to have missed something. No "
                    "other book is quoted here, so there is nothing to check it against."}


# ---- Model v2: Negative-Binomial (dispersion-corrected) + shots/form intent ----
NB_R = 11          # dispersion param tuned via backtester (Brier 0.2226, calibration gap 0.80%)
REF_SHOTS = 12.0   # fallback league avg shots when unknown

# v3 (live): the shots-intent term is driven by BLOCKED shots instead. Chosen on the
# backtester — 0.15 beat 0.10 on Brier (0.2219 -> 0.2214) and on calibration
# (0.71 -> 0.68) — after the offline harness showed the swap beating both the live
# model and adding blocked shots alongside shots (the two are largely collinear).
V3_BLOCKED_WEIGHT = 0.15
# a team needs this many games carrying the stat before it moves a price; below it,
# pricing falls back to v2's shots intent rather than trusting a thin sample
MIN_BLOCKED_GAMES = 5


def _intent(value: float, league_avg: float, weight: float) -> float:
    """Intent multiplier: +/- `weight` on lambda, clamped to 0.6-1.5x the league average."""
    return (1.0 - weight) + weight * max(0.6, min(1.5, value / league_avg))



def nb_pmf(k: int, lam: float, r: float = NB_R) -> float:
    """P(X == k) under a Negative Binomial with mean lam."""
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    k = int(k)
    if k < 0:
        return 0.0
    p = r / (r + lam)
    return math.exp(math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1)
                    + r * math.log(p) + k * math.log(1.0 - p))


def nb_ge(k: int, lam: float, r: float = NB_R) -> float:
    """P(X >= k) under a Negative Binomial with mean lam (better tail fit than Poisson)."""
    if lam <= 0:
        return 0.0
    k = int(k)
    cum = 0.0
    for i in range(k):
        cum += nb_pmf(i, lam, r)
    return max(0.0, min(1.0, 1.0 - cum))


def _shots_form(team: dict, venue: str):
    rms = (team or {}).get("real_matches") or []
    if venue == "home":
        pool = [m for m in rms if m["home"]]
    elif venue == "away":
        pool = [m for m in rms if not m["home"]]
    else:
        pool = rms
    if not pool:
        pool = rms
    if not pool:
        return None, None
    sf = sum(m.get("shots_for", 0) for m in pool) / len(pool)
    fh = sum(1 for m in pool if m.get("fh_goals_for", 0) >= 1) / len(pool)
    return sf, fh


def _blocked_form(team: dict, venue: str) -> Optional[float]:
    """Team's blocked-shots average on this venue, or None where the backfill hasn't
    reached far enough. A missing stat is never read as zero, and a handful of games
    is not enough to move a price — under MIN_BLOCKED_GAMES we say we don't know."""
    rms = (team or {}).get("real_matches") or []
    if venue == "home":
        pool = [m for m in rms if m["home"]]
    elif venue == "away":
        pool = [m for m in rms if not m["home"]]
    else:
        pool = rms
    if not pool:
        pool = rms
    vals = [m["blocked_shots_for"] for m in pool if m.get("blocked_shots_for") is not None]
    if len(vals) < MIN_BLOCKED_GAMES:
        return None
    return sum(vals) / len(vals)


def _blocked_covered(team: dict, venue: str) -> int:
    """Games on this venue that carry blocked shots — the count `_blocked_form` tests."""
    rms = (team or {}).get("real_matches") or []
    if venue == "home":
        pool = [m for m in rms if m["home"]]
    elif venue == "away":
        pool = [m for m in rms if not m["home"]]
    else:
        pool = rms
    if not pool:
        pool = rms
    return sum(1 for m in pool if m.get("blocked_shots_for") is not None)


def intent_breakdown(team: dict, venue: str, league_shots: float,
                     league_blocked: float = 0.0) -> dict:
    """Which intent term the live model applies to this team here, and why.

    `live_lambda` is DEFINED in terms of this, so a panel built on it cannot claim one
    thing while pricing quietly does another.

    source: blocked (v3) | shots (v2 fallback) | none (no shot history at all)"""
    sf, fh = _shots_form(team, venue)
    covered = _blocked_covered(team, venue)
    flat = {"source": "none", "multiplier": 1.0, "form": 1.0, "value": None,
            "league_avg": None, "weight": None, "covered": covered,
            "min_games": MIN_BLOCKED_GAMES, "fh_rate": None, "reason": "no shot data yet"}
    if sf is None:
        return flat
    form = 1.0 + 0.03 * (fh - 0.5)
    blocked = _blocked_form(team, venue)
    if blocked is not None and league_blocked:
        return {"source": "blocked", "multiplier": _intent(blocked, league_blocked, V3_BLOCKED_WEIGHT),
                "form": form, "value": round(blocked, 2), "league_avg": round(league_blocked, 2),
                "weight": V3_BLOCKED_WEIGHT, "covered": covered, "min_games": MIN_BLOCKED_GAMES,
                "fh_rate": round(fh, 3), "reason": None}
    if not league_shots:
        return {**flat, "reason": "league has no shot average"}
    reason = ("league has no blocked-shots data" if not league_blocked
              else f"only {covered} game(s) here carry blocked shots — needs {MIN_BLOCKED_GAMES}")
    return {"source": "shots", "multiplier": _intent(sf, league_shots, 0.10), "form": form,
            "value": round(sf, 2), "league_avg": round(league_shots, 2), "weight": 0.10,
            "covered": covered, "min_games": MIN_BLOCKED_GAMES, "fh_rate": round(fh, 3),
            "reason": reason}


def live_lambda(base: float, team: dict, venue: str, league_shots: float,
                league_blocked: float = 0.0) -> float:
    """Production corner-lambda (v3): blocked-shots intent x first-half-goal form.

    Falls back to v2's shots intent for any team without enough blocked-shots history,
    so a thinly-covered team prices exactly as it does today rather than worse. Both
    branches are the same shape; only the stat driving the intent differs."""
    b = intent_breakdown(team, venue, league_shots, league_blocked)
    return round(base * b["multiplier"] * b["form"], 2)


def _league_shots_map(teams: list) -> dict:
    agg = defaultdict(list)
    for t in teams:
        for m in (t.get("real_matches") or []):
            agg[t["league_id"]].append(m.get("shots_for", 0))
    return {lid: (sum(v) / len(v) if v else REF_SHOTS) for lid, v in agg.items()}


def _league_blocked_map(teams: list) -> dict:
    """League average blocked shots, over the fixtures that actually carry the stat.
    A league missing from the map has no blocked data and falls back to shots intent."""
    agg = defaultdict(list)
    for t in teams:
        for m in (t.get("real_matches") or []):
            v = m.get("blocked_shots_for")
            if v is not None:
                agg[t["league_id"]].append(v)
    return {lid: sum(v) / len(v) for lid, v in agg.items() if v}


TOTAL_LINES = [6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5, 13.5]
# UP TO 10+ FOR ONE TEAM, which is three rungs higher than this used to stop. The ladder
# ended at Over 6.5 — 7+ corners — and a side the board itself rates at 8 or 9 a game had
# no row to type a price into, so the one market worth pricing on those games was the one
# the page could not price. The rungs are the same shape as the rest: Over 7.5 is "8+".
#
# The model already answers these: nb_ge reads the negative binomial's tail, which is why
# team corners use it rather than a Poisson — a long rung is exactly where the two
# disagree. What a reader should know is that the tail is thinner evidence than the middle
# of the ladder, so the "Landed" column beside it (hit rate on this venue) is the honest
# check on any green EV up there.
TEAM_LINES = [2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5, 9.5]

# ----------------------------- Mock Data Seed -----------------------------

LEAGUES = [
    {"league_id": "ned-ed", "name": "Eerste Divisie", "country": "Netherlands", "base": 10.6},
    {"league_id": "nor-el", "name": "Eliteserien", "country": "Norway", "base": 10.1},
    {"league_id": "aus-al", "name": "A-League", "country": "Australia", "base": 9.7},
    {"league_id": "bra-sa", "name": "Série A", "country": "Brazil", "base": 9.9},
    {"league_id": "fin-vk", "name": "Veikkausliiga", "country": "Finland", "base": 9.4},
    {"league_id": "swe-al", "name": "Allsvenskan", "country": "Sweden", "base": 10.0},
    {"league_id": "eng-pl", "name": "Premier League", "country": "England", "base": 10.8},
]

TEAM_NAMES = {
    "ned-ed": ["PSV II", "Utrecht II", "Willem II", "Roda JC", "FC Emmen", "VVV-Venlo", "Den Bosch", "Dordrecht", "Helmond Sport", "TOP Oss"],
    "nor-el": ["Bodo/Glimt", "Molde", "Rosenborg", "Brann", "Viking", "Lillestrom", "Tromso", "Sarpsborg 08", "Odd", "HamKam"],
    "aus-al": ["Melbourne City", "Sydney FC", "Wanderers", "Adelaide United", "Central Coast", "Macarthur FC", "Perth Glory", "Brisbane Roar", "Wellington", "Newcastle Jets"],
    "bra-sa": ["Flamengo", "Palmeiras", "Botafogo", "Fluminense", "Sao Paulo", "Gremio", "Internacional", "Atletico-MG", "Corinthians", "Cruzeiro"],
    "fin-vk": ["HJK", "KuPS", "Inter Turku", "Ilves", "SJK", "Honka", "VPS", "Lahti", "Haka", "AC Oulu"],
    "swe-al": ["Malmo FF", "AIK", "Djurgarden", "Hammarby", "IFK Goteborg", "Elfsborg", "Hacken", "Norrkoping", "Kalmar FF", "Sirius"],
    "eng-pl": ["Man City", "Arsenal", "Liverpool", "Tottenham", "Chelsea", "Newcastle", "Man United", "Aston Villa", "Brighton", "West Ham"],
}


def _rng(seed_str: str) -> random.Random:
    return random.Random(hash(seed_str) & 0xffffffff)


# Per-feature averages exposed on every team split, each with its OWN sample count.
# Coverage differs sharply by feature — shots are reported for ~100% of fixtures but
# on-target for only ~half — so one shared count would misdescribe the thinner ones.
SPLIT_FEATURES = (("shots", "shots"), ("shots_on_target", "sot"))


def _feature_avgs(pool: List[dict], field: str, prefix: str) -> dict:
    """for/against averages over only the fixtures the provider actually covered, so a
    coverage gap reads as a smaller sample instead of dragging the average toward zero."""
    covered = [m for m in pool
               if m.get(f"{field}_for") is not None or m.get(f"{field}_against") is not None]
    fors = [m[f"{field}_for"] for m in covered if m.get(f"{field}_for") is not None]
    againsts = [m[f"{field}_against"] for m in covered if m.get(f"{field}_against") is not None]
    return {f"{prefix}_for_avg": round(sum(fors) / len(fors), 2) if fors else None,
            f"{prefix}_against_avg": round(sum(againsts) / len(againsts), 2) if againsts else None,
            f"{prefix}_games": len(covered)}


def team_split(matches: List[dict], split: str, window: int) -> dict:
    if split == "home":
        pool = [m for m in matches if m["home"]]
    elif split == "away":
        pool = [m for m in matches if not m["home"]]
    else:
        pool = matches
    pool = pool[-window:] if window else pool
    n = len(pool)
    empty_feats = {k: (0 if k.endswith("_games") else None)
                   for field, prefix in SPLIT_FEATURES
                   for k in (f"{prefix}_for_avg", f"{prefix}_against_avg", f"{prefix}_games")}
    if n == 0:
        return {"played": 0, "for_avg": 0, "against_avg": 0, "total_avg": 0, **empty_feats}
    cf = sum(m["corners_for"] for m in pool)
    ca = sum(m["corners_against"] for m in pool)
    feats = {}
    for field, prefix in SPLIT_FEATURES:
        feats.update(_feature_avgs(pool, field, prefix))
    return {"played": n, "for_avg": round(cf / n, 2), "against_avg": round(ca / n, 2),
            "total_avg": round((cf + ca) / n, 2), **feats}


# ----------------------------- Shot-volume features -----------------------------
# Captured per team per fixture by sync_real.py alongside corners. These are NOT wired
# into the projection — they are exposed so their predictive value can be measured
# before anything depends on them. A fixture the provider didn't cover carries None,
# so every average travels with the sample size it was actually computed from.

#: Mirrors sync_real.STAT_TYPES. `possession` is the odd one out and is listed last on
#: purpose: the others are counts, it is a percentage, so an average of it is a mean share
#: of the ball rather than a mean per game. Nothing here feeds lambda — see the note on
#: STAT_TYPES — but listing it means feature_coverage reports how much of it actually
#: landed, which is the first thing to check before reading anything into a split.
SHOT_FEATURES = ("shots", "shots_on_target", "blocked_shots", "dangerous_attacks",
                 "red_cards", "yellow_cards", "fouls", "possession")


def _feature_avg(pool: List[dict], key: str) -> Optional[float]:
    vals = [m[key] for m in pool if m.get(key) is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def team_features(matches: List[dict], split: str = "overall", window: int = 0) -> dict:
    """Per-game feature averages for a team, with the coverage behind each one.

    `covered` counts the games in the pool that actually carried the stat: an average
    over 3 of 12 games is not the same evidence as one over 12, and the caller has to
    be able to tell the difference."""
    if split == "home":
        pool = [m for m in matches if m["home"]]
    elif split == "away":
        pool = [m for m in matches if not m["home"]]
    else:
        pool = list(matches)
    pool = pool[-window:] if window else pool
    out = {"played": len(pool), "covered": {}}
    for f in SHOT_FEATURES:
        out[f"{f}_for"] = _feature_avg(pool, f"{f}_for")
        out[f"{f}_against"] = _feature_avg(pool, f"{f}_against")
        out["covered"][f] = sum(1 for m in pool if m.get(f"{f}_for") is not None)
    return out


# ----------------------------- Corners by match state -----------------------------
# Corners grouped by the state the team was in. NOTE the limitation this carries:
# API-Football gives corner totals for the whole match only — there are no corner
# timings and no half split — so these are the team's FULL-MATCH corners in games
# where it was, say, behind at half-time. That is not the same as "corners won while
# behind", and a chase effect concentrated in the second half will read diluted here.
#
# ASKED AND ANSWERED — probe_corner_halves.py, run 13 Oct 2026, issue #260. The answer is
# NO on every route, so this limitation is permanent for history rather than pending:
#
#   /fixtures/statistics          17 stat types, exactly ONE corner type ("Corner Kicks").
#                                 A single full-match number.
#   /fixtures/statistics?half=1   THE TRAP. The parameter is ACCEPTED — no error, HTTP 200
#                                 — and the payload comes back byte-identical to the call
#                                 without it. Anything written against this would look
#                                 like it worked and would be storing full-match corners
#                                 under a half's name, which is the same false number this
#                                 very comment exists to warn about.
#   /fixtures/events              8 event kinds: cards, goals, substitutions. NO corner
#                                 events, so timings cannot be reconstructed afterwards.
#   /fixtures?id=                 halftime/fulltime splits exist — for GOALS. Corners are
#                                 not in the score object.
#
# So no half-level corner figure can be recovered for any match already played. The only
# route is snapshotting /fixtures/statistics AT half-time on a live fixture, which
# accumulates going forward only and needs a poller on a schedule tight enough to catch a
# ~15-minute window — which GitHub cron is not (see daily_slip.yml on its delays). Until
# that exists, every half-based market is unpriceable here, and the site should not imply
# otherwise.

HT_LABELS = {-1: "trailing", 0: "level", 1: "leading"}
FT_LABELS = {-1: "lost", 0: "drew", 1: "won"}


def _match_state(m: dict, phase: str) -> Optional[int]:
    """-1 behind, 0 level, +1 ahead — at half-time or at full-time."""
    if phase == "ht":
        f, a = m.get("fh_goals_for"), m.get("fh_goals_against")
    else:
        f, a = m.get("goals_for"), m.get("goals_against")
    if f is None or a is None:
        return None
    return (f > a) - (f < a)


def team_state_splits(matches: List[dict], split: str = "overall", window: int = 0) -> dict:
    """Corners won/conceded per game, grouped by half-time state and by final result.

    `games` travels with every bucket: a 6.8 average over three matches is not the
    same evidence as one over twenty, and these buckets get thin fast."""
    if split == "home":
        pool = [m for m in matches if m["home"]]
    elif split == "away":
        pool = [m for m in matches if not m["home"]]
    else:
        pool = list(matches)
    pool = pool[-window:] if window else pool

    out = {}
    for phase, labels in (("ht", HT_LABELS), ("ft", FT_LABELS)):
        buckets, covered = {}, 0
        for state, label in labels.items():
            rows = [m for m in pool if _match_state(m, phase) == state]
            covered += len(rows)
            n = len(rows)
            buckets[label] = {
                "games": n,
                "won": round(sum(m["corners_for"] for m in rows) / n, 2) if n else None,
                "conceded": round(sum(m["corners_against"] for m in rows) / n, 2) if n else None,
                "total": round(sum(m["corners_for"] + m["corners_against"] for m in rows) / n, 2) if n else None,
            }
        # games the provider left without the goals needed to classify them
        buckets["unknown_games"] = len(pool) - covered
        out[phase] = buckets
    out["played"] = len(pool)
    return out


GOAL_WINDOWS = [(0, 15), (16, 30), (31, 45), (46, 60), (61, 75), (76, 90)]


def _goal_window(minute: int) -> str:
    for lo, hi in GOAL_WINDOWS:
        if minute <= hi:
            return f"{lo or 1}-{hi}"
    return "76-90"                      # 90+ stoppage time belongs to the last window


def goal_profile(matches: List[dict], split: str = "overall", window: int = 0) -> dict:
    """Who scores, when, and how long this team spends chasing.

    Built from `/fixtures/events`, which — unlike the corner data — does carry minutes.
    `minutes_trailing` is the reason this exists: the game-state split classifies a match
    by its half-time score, so a team a goal down from the 10th minute and one that
    conceded on 43 land in the same bucket. Minutes separate them.

    Only matches the goal backfill has reached carry these keys, so `games` is the count
    of COVERED matches, not of matches played."""
    if split == "home":
        pool = [m for m in matches if m["home"]]
    elif split == "away":
        pool = [m for m in matches if not m["home"]]
    else:
        pool = list(matches)
    pool = pool[-window:] if window else pool
    covered = [m for m in pool if m.get("minutes_trailing") is not None]
    n = len(covered)
    if not n:
        return {"games": 0, "played": len(pool), "scorers": [], "windows": {},
                "minutes": {}, "first_goal": {}}

    def avg(key):
        return round(sum(m.get(key) or 0 for m in covered) / n, 1)

    tally: Dict[str, dict] = {}
    windows = {f"{lo or 1}-{hi}": 0 for lo, hi in GOAL_WINDOWS}
    for m in covered:
        for g in m.get("scorers") or []:
            name = g.get("player") or "unknown"
            row = tally.setdefault(name, {"player": name, "goals": 0, "minutes": []})
            row["goals"] += 1
            row["minutes"].append(g.get("minute"))
            windows[_goal_window(int(g.get("minute") or 0))] += 1

    scored_first = [m for m in covered if m.get("scored_first") is not None]
    firsts = [m["first_goal_min"] for m in covered if m.get("first_goal_min") is not None]
    conceded = [m["opp_first_goal_min"] for m in covered if m.get("opp_first_goal_min") is not None]
    return {
        "games": n, "played": len(pool),
        "scorers": sorted(tally.values(), key=lambda r: (-r["goals"], r["player"]))[:12],
        "windows": windows,
        "minutes": {"trailing": avg("minutes_trailing"), "level": avg("minutes_level"),
                    "leading": avg("minutes_leading")},
        "first_goal": {
            "scored_first_pct": round(sum(1 for m in scored_first if m["scored_first"])
                                      / len(scored_first) * 100, 1) if scored_first else None,
            "avg_first_scored_min": round(sum(firsts) / len(firsts), 1) if firsts else None,
            "avg_first_conceded_min": round(sum(conceded) / len(conceded), 1) if conceded else None,
        },
    }


def _src(team: dict) -> list:
    """Prefer real match data; fall back to (synthetic) matches only if no real games."""
    return team.get("real_matches") or team.get("matches") or []


# ---- one scan of the team collection per composite board -------------------------------
#
# WHAT THIS FIXES. `_combined_rows` gathers five boards, and each of them scans the whole
# team collection for itself: _all_mismatches once, streaks once per venue, and
# perfect_games — which internally calls streaks AND _all_mismatches again. Counted on the
# real handler that is eight scans of ~2,000 documents carrying up to sixty match rows
# each, on one worker, for a single page load. The week card calls it on every visit.
#
# The screens were the visible end of it: eleven of thirteen stale, four not rebuilt in two
# days, because a rebuild heavy enough to exhaust the worker never finishes, so the screen
# never goes fresh and the next visitor queues the same doomed rebuild.
#
# A CONTEXTVAR RATHER THAN A MODULE-LEVEL CACHE, for the reason given above
# `_building_screen`: it is visible only to the task that opened the scope. Nothing is
# cached between requests, so a board still reads whatever the database holds now — this
# collapses the repeats WITHIN one composite build and changes nothing else. Outside a
# scope the memo is None and every caller queries exactly as it did before, so no endpoint
# but the ones that opt in can be affected.
#
# KEYED ON THE PROJECTION, NOT JUST THE QUERY, because the callers deliberately ask for
# different fields: streaks excludes `matches` (it never reads it), while _all_mismatches
# needs it for _src's fallback. Sharing one widest projection would have made the
# standalone streaks path — the most visited board here — load more than it does today.
# Two scans serve all eight callers.
_teams_memo: contextvars.ContextVar = contextvars.ContextVar("teams_memo", default=None)

#: What a whole-collection team scan asks for, and what it deliberately leaves behind.
#:
#: `history_matches` IS FORTY GAMES PER TEAM and the widest thing in the document. The
#: three callers that take this projection — _all_mismatches, _chase_board and
#: _fixture_projections — read `real_matches` through _src, _real_avg_detail and
#: live_lambda, and `matches` as _src's fallback. None of them reads the forty-game array;
#: its only readers are fixtures_played, settle_streak_leg and fixture_price_ladder, none
#: of which is on these paths. The streak walk DOES need it, which is why that scan keeps
#: its own projection (`{"matches": 0}`) rather than sharing this one.
#:
#: WHY IT IS WORTH THE CUT RATHER THAN A COMMENT. The scan is shared across a whole
#: composite request now, so one copy is pinned in memory for the duration instead of
#: being freed when its board finishes — which trades queries for peak memory on an
#: instance that has been restarting under load. Dropping the array nobody reads buys
#: back most of that without giving up the sharing.
#:
#: `matches` STAYS: dropping it would silently reprice every team with no real games off
#: an empty history. test_wide_projection pins both halves of that.
WIDE_TEAM_PROJECTION = {"_id": 0, "history_matches": 0}

#: One cap for every whole-collection team scan, so they can share one read.
#:
#: The callers had drifted to 2000 and 5000 for the same `find({}, {"_id": 0})`, and the
#: memo keys on the cap — so two scans differing only by a number neither collection comes
#: near would each have paid for themselves. Set to the LARGEST of the previous values, so
#: unifying them cannot truncate a result that used to be whole: the collection is the
#: 27 managed leagues plus their cup entrants, a few hundred documents.
TEAM_SCAN_CAP = 5000


def _teams_scope():
    """Open a scope in which identical team scans happen once. Use with `async with`."""

    class _Scope:
        def __enter__(self):
            self._token = _teams_memo.set({})
            return self

        def __exit__(self, *exc):
            _teams_memo.reset(self._token)
            return False

    return _Scope()


async def _teams_scan(q: dict, proj: dict, cap: int) -> list:
    """The team collection, scanned once per (query, projection) inside a scope.

    THE DOCUMENTS ARE SHARED, NOT COPIED — that is the whole saving. Safe because every
    caller here only reads them and builds new dicts for its rows; none writes back onto a
    team document. A caller that needs to mutate one must copy it first.
    """
    memo = _teams_memo.get()
    if memo is None:                       # no scope: exactly the previous behaviour
        return await db.teams.find(q, proj).to_list(cap)
    key = (repr(sorted(q.items())), repr(sorted(proj.items())), cap)
    if key not in memo:
        memo[key] = await db.teams.find(q, proj).to_list(cap)
    return memo[key]


def expected_lambdas(home: dict, away: dict, league_shots: float = REF_SHOTS,
                     league_blocked: float = 0.0,
                     away_shots: Optional[float] = None,
                     away_blocked: Optional[float] = None) -> dict:
    """Projected corners for each side of one fixture.

    THE LEAGUE REFERENCES CAN DIFFER BY SIDE, and for a cup tie they must. `live_lambda`
    uses them to judge whether a team's shot volume is high FOR ITS LEAGUE, so measuring
    Bayern's shots against the Premier League's average is simply the wrong comparison —
    it would read as intent that is really just a difference between two competitions.
    They already entered this function per team-call; they just came from one source.

    `away_shots`/`away_blocked` default to the home pair, so every existing caller — and
    every one of the 27 domestic leagues, where both sides share a league anyway — keeps
    exactly the behaviour it had.
    """
    a_shots = league_shots if away_shots is None else away_shots
    a_blocked = league_blocked if away_blocked is None else away_blocked
    h_home = team_split(_src(home), "home", 0)
    a_away = team_split(_src(away), "away", 0)
    # fall back to overall if a team has no games on that venue
    if h_home["played"] == 0:
        h_home = team_split(_src(home), "overall", 0)
    if a_away["played"] == 0:
        a_away = team_split(_src(away), "overall", 0)
    lam_home = live_lambda((h_home["for_avg"] + a_away["against_avg"]) / 2, home, "home",
                           league_shots, league_blocked)
    lam_away = live_lambda((a_away["for_avg"] + h_home["against_avg"]) / 2, away, "away",
                           a_shots, a_blocked)
    return {"home": lam_home, "away": lam_away, "total": round(lam_home + lam_away, 2)}


async def seed_data():
    if await db.leagues.count_documents({}) > 0:
        return
    logger.info("Seeding mock corner data...")
    await db.leagues.insert_many([{**l} for l in LEAGUES])

    all_teams = []
    for lg in LEAGUES:
        rng = _rng(lg["league_id"])
        for name in TEAM_NAMES[lg["league_id"]]:
            strength = rng.uniform(0.85, 1.2)
            defense = rng.uniform(0.85, 1.2)
            home_for = (lg["base"] / 2) * strength * rng.uniform(1.05, 1.25)
            away_for = (lg["base"] / 2) * strength * rng.uniform(0.8, 0.98)
            home_ag = (lg["base"] / 2) * defense * rng.uniform(0.8, 0.98)
            away_ag = (lg["base"] / 2) * defense * rng.uniform(1.05, 1.25)
            matches = []
            for i in range(12):
                is_home = i % 2 == 0
                cf_mean = home_for if is_home else away_for
                ca_mean = home_ag if is_home else away_ag
                cf = max(0, int(round(rng.gauss(cf_mean, 1.6))))
                ca = max(0, int(round(rng.gauss(ca_mean, 1.6))))
                matches.append({"home": is_home, "corners_for": cf, "corners_against": ca})
            all_teams.append({
                "team_id": f"{lg['league_id']}-{name.lower().replace(' ', '-')}",
                "league_id": lg["league_id"], "name": name, "matches": matches,
            })
    await db.teams.insert_many(all_teams)

    fixtures = []
    now = datetime.now(timezone.utc)
    for lg in LEAGUES:
        teams = [t for t in all_teams if t["league_id"] == lg["league_id"]]
        rng = _rng(lg["league_id"] + "-fix")
        rng.shuffle(teams)
        for i in range(0, len(teams) - 1, 2):
            ht, at = teams[i], teams[i + 1]
            kickoff = now + timedelta(days=rng.randint(1, 6), hours=rng.randint(0, 10))
            fixtures.append({
                "fixture_id": str(uuid.uuid4()), "league_id": lg["league_id"], "round": "Upcoming Round",
                "home_team_id": ht["team_id"], "away_team_id": at["team_id"],
                "home_name": ht["name"], "away_name": at["name"],
                "date": kickoff.isoformat(), "status": "upcoming",
            })
    await db.fixtures.insert_many(fixtures)

    team_map = {t["team_id"]: t for t in all_teams}
    odds_docs = []
    for fx in fixtures:
        rng = _rng(fx["fixture_id"])
        if rng.random() > 0.7:
            continue
        lambdas = expected_lambdas(team_map[fx["home_team_id"]], team_map[fx["away_team_id"]])
        odds = {}
        for line in TOTAL_LINES:
            k = int(line) + 1
            p = poisson_ge(k, lambdas["total"])
            fo = fair_odds(p)
            if not fo:
                continue
            odds[f"total_over_{line}"] = round(fo * rng.uniform(0.9, 1.18), 2)
        odds_docs.append({"fixture_id": fx["fixture_id"], "odds": odds})
    if odds_docs:
        await db.odds.insert_many(odds_docs)
    logger.info("Seed complete: %d teams, %d fixtures, %d odds", len(all_teams), len(fixtures), len(odds_docs))


# ----------------------------- Model helpers -----------------------------

def _std(vals: List[float]) -> float:
    if len(vals) < 2:
        return 0.0
    m = sum(vals) / len(vals)
    return math.sqrt(sum((v - m) ** 2 for v in vals) / len(vals))


def confidence_for(home: dict, away: dict) -> dict:
    hs, as_ = _src(home), _src(away)
    played = min(len(hs), len(as_))
    sample_score = min(played / 10.0, 1.0)
    h_vals = [m["corners_for"] + m["corners_against"] for m in hs] or [0]
    a_vals = [m["corners_for"] + m["corners_against"] for m in as_] or [0]
    avg_total = (sum(h_vals) / len(h_vals) + sum(a_vals) / len(a_vals)) / 2 or 1
    stability = max(0.0, 1.0 - ((_std(h_vals) + _std(a_vals)) / 2) / avg_total)
    hf = team_split(hs, "home", 0)["total_avg"]
    af = team_split(as_, "away", 0)["total_avg"]
    overall = (team_split(hs, "overall", 0)["total_avg"] + team_split(as_, "overall", 0)["total_avg"]) / 2 or 1
    consistency = max(0.0, 1.0 - abs(hf - af) / overall)
    score = 0.45 * sample_score + 0.35 * stability + 0.2 * consistency
    label = "High" if score >= 0.7 else ("Medium" if score >= 0.5 else "Low")
    return {"score": round(score * 100), "label": label}


# ----------------------------- Shape of the projection -----------------------------
# A single percentage tells you the model's answer but not how confident the shape of it
# is. 55% off a tight distribution and 55% off a flat one are very different bets, and the
# number alone hides that. These serve the curve behind the number so the site can DRAW
# it — the same pmf pricing uses, never a reimplementation in JavaScript, because a chart
# that disagrees with the price is worse than no chart.

DIST_TAIL = 0.001   # stop once the remaining tail is this thin; keeps the x-axis readable


def corner_distribution(lam: float, group: str, max_k: int = 30) -> List[dict]:
    """P(exactly k corners) for each plausible k, as [{k, p}].

    Uses the same pmf as the price: NB for team lines, Poisson for match totals. Trimmed
    at both ends where the probability is negligible, so the chart spans the range that
    actually happens rather than a long flat tail nobody needs to look at."""
    pmf = poisson_pmf if group == "total" else nb_pmf
    rows = [{"k": k, "p": round(pmf(k, lam), 5)} for k in range(0, max_k + 1)]
    lo = next((i for i, r in enumerate(rows) if r["p"] >= DIST_TAIL), 0)
    hi = next((i for i in range(len(rows) - 1, -1, -1) if rows[i]["p"] >= DIST_TAIL), len(rows) - 1)
    return rows[lo:hi + 1]


def build_markets(lambdas: dict, odds: Dict[str, float],
                  home: Optional[dict] = None, away: Optional[dict] = None,
                  books: Optional[Dict[str, str]] = None,
                  better: Optional[Dict[str, float]] = None,
                  drift: Optional[Dict[str, dict]] = None) -> List[dict]:
    """Every market this model can price for one fixture.

    THE OVERS COME FIRST AND UNCHANGED. Everything downstream — the value board's ladder,
    the week card, the bot's quoted rung, the spreadsheet — reads these rows by shape, and
    the single-side overs are the ones with a betting record behind them. The extra
    markets are appended, never interleaved, so an existing caller that takes rows in
    order sees exactly what it saw before.

    `home` and `away` are the team documents, needed only for the both-teams lines: their
    stored matches are what the dependence between the two sides is measured from. Without
    them those lines are still priced, under independence, and say so.

    `books` NAMES WHO QUOTED EACH FETCHED PRICE, and without it every screen built on this
    function printed a price with no source. The streak ladder has carried the name for
    weeks because it builds its rungs separately; the fixture page, the value board and
    the verified card all come through here and showed none — thirty-four priced markets
    on a fixture, nought with a bookmaker against them. A price nobody can name is a price
    nobody can check.

    A KEY ABSENT FROM `books` IS A HAND-TYPED PRICE, not a missing name. feed_book_names
    only keeps the ones the feed actually quoted, exactly so a number a person typed is
    never attributed to a bookmaker who never offered it, and `typed` says which it is so
    a screen can tell "you entered this" from "nobody quoted it". Those are different
    facts and only one of them is worth chasing a better price on.
    """
    books = books or {}
    # WHERE THE FEED IS QUOTING MORE THAN THE PRICE ON THE ROW. merge_prices has worked
    # this out since the day fetching landed — a hand-typed price wins and the feed's is
    # kept beside it precisely so a screen can say a better one exists without switching
    # to it behind your back — and nothing has ever read it.
    #
    # It matters because a typed price NEVER AGES. The staleness rule only drops fetched
    # numbers, on the reasoning that a person chose theirs; so a price entered on Monday
    # sits on the board all week suppressing a better one the feed found on Tuesday, and
    # no screen says a word.
    better = better or {}
    # WHICH WAY EACH PRICE HAS MOVED since it was last fetched, keyed as `odds` is.
    # Optional and empty by default: the boards price dozens of fixtures at a time and
    # read drift from their own merged document, so only the single-fixture screens pass
    # it. A key absent from it has no earlier price to compare against — which is not the
    # same fact as a price that has held, and the row says so by carrying no `drift` at
    # all rather than a zero.
    drift = drift or {}
    rows = []
    specs = [("total", "Total", lambdas["total"], TOTAL_LINES),
             ("home", "Home Team", lambdas["home"], TEAM_LINES),
             ("away", "Away Team", lambdas["away"], TEAM_LINES)]
    for group, label, lam, lines in specs:
        for line in lines:
            k = int(line) + 1
            p = nb_ge(k, lam) if group in ("home", "away") else poisson_ge(k, lam)
            key = f"{group}_over_{line}"
            fo = fair_odds(p)
            book = odds.get(key)
            ev = ev_percent(book, p) if book else None
            rows.append({"key": key, "group": group, "group_label": label, "line": line,
                         "label": f"Over {line}", "prob": round(p * 100, 1), "fair_odds": fo,
                         "book_odds": book, "ev": ev,
                         "book_name": books.get(key) if book else None,
                         "typed": bool(book) and key not in books,
                         # Only when it is actually bigger — the same number on both
                         # sides is not news, and a nudge that fires on every row is one
                         # nobody reads.
                         "feed_price": better.get(key),
                         "drift": drift.get(key),
                         "tier": tier_for_ev(ev) if ev is not None else None})
    rows.extend(markets.build_extra_markets(
        lambdas, odds, team_ge=nb_ge, total_ge=poisson_ge, fair_odds=fair_odds,
        ev_percent=ev_percent, tier_for_ev=tier_for_ev,
        team_lines=TEAM_LINES, total_lines=TOTAL_LINES,
        pairs=markets.pair_counts(home, away) if (home or away) else None,
        # THE TWO MAPS THE OVER PATH ABOVE ALREADY USES. Without them every under on the
        # site reported no bookmaker and `typed: False` — see build_extra_markets.
        books=books, better=better, drift=drift))
    return rows


def fixture_model_from(home: dict, away: dict, league: dict, odds: Dict[str, float],
                       with_distribution: bool = False,
                       away_league: Optional[dict] = None,
                       books: Optional[Dict[str, str]] = None,
                       better: Optional[Dict[str, float]] = None,
                       drift: Optional[Dict[str, dict]] = None) -> dict:
    """The model for one fixture, from documents ALREADY LOADED.

    Split out so a screen that prices many fixtures at once can fetch its teams and
    leagues in two queries instead of three per fixture. get_fixture_model below is the
    single-fixture wrapper, and it stays a wrapper on purpose: two implementations of
    this would eventually disagree, and a board whose EV differs from the fixture page's
    EV for the same line is a board nobody can trust.
    """
    league = league or {}
    # `away_league` is the away side's OWN league, which for a cup tie is not the
    # fixture's. It defaults to `league`, so a domestic fixture is unchanged.
    away_league = away_league or league
    ls = league.get("avg_shots") or REF_SHOTS
    lb = league.get("avg_blocked") or 0.0
    lambdas = expected_lambdas(home, away, ls, lb,
                               away_league.get("avg_shots") or REF_SHOTS,
                               away_league.get("avg_blocked") or 0.0)
    out = {"lambdas": lambdas,
           "markets": build_markets(lambdas, odds, home, away, books, better, drift),
           "confidence": confidence_for(home, away)}
    # OPT-IN, because it is ~60 rows per fixture and the boards price dozens at a time.
    # Only the single-fixture screens draw the curve, so only they ask for it.
    if with_distribution:
        out["distribution"] = {g: corner_distribution(lambdas[g], g)
                               for g in ("total", "home", "away")}
    return out


async def _league_doc(league_id) -> dict:
    return await db.leagues.find_one({"league_id": league_id}, {"_id": 0}) or {}


async def get_fixture_model(fixture: dict, odds: Dict[str, float],
                            books: Optional[Dict[str, str]] = None,
                            better: Optional[Dict[str, float]] = None,
                            drift: Optional[Dict[str, dict]] = None) -> dict:
    home = await db.teams.find_one({"team_id": fixture["home_team_id"]}, {"_id": 0})
    away = await db.teams.find_one({"team_id": fixture["away_team_id"]}, {"_id": 0})
    # EACH SIDE'S OWN LEAGUE, not the fixture's. They are the same for all 27 domestic
    # leagues; for a cup tie the fixture's league document has no shot averages on it at
    # all (see sync_real.sync_cup), so reading them from it would silently price both
    # sides off REF_SHOTS and call it a model.
    h_league = await _league_doc((home or {}).get("league_id") or fixture["league_id"])
    a_league = await _league_doc((away or {}).get("league_id") or fixture["league_id"])
    return fixture_model_from(home, away, h_league, odds, with_distribution=True,
                              books=books, better=better, drift=drift,
                              away_league=a_league)


# ----------------------------- Public access -----------------------------
# Auth was removed when the app went public: every request acts as a single
# shared local user, which keeps the bankroll/bets storage model intact.

PUBLIC_USER_ID = "public"


async def _guest() -> dict:
    user = await db.users.find_one({"user_id": PUBLIC_USER_ID}, {"_id": 0})
    if not user:
        user = {"user_id": PUBLIC_USER_ID, "email": "", "name": "Guest", "picture": "",
                "created_at": datetime.now(timezone.utc).isoformat()}
        await db.users.insert_one(dict(user))
        user.pop("_id", None)
    return user


async def get_current_user(request: Request) -> dict:
    """Whoever is asking — a signed-in member, or the shared guest.

    The site stays PUBLIC. Every screen that worked before sign-in existed still works
    signed out, so this never refuses: no session simply means the guest, which is the
    behaviour every existing route was written against. Only the routes that genuinely
    need to know who you are use `require_user` below.

    The row is re-read from the database rather than trusted from the token, so a stale
    session cannot carry a stale name or a deleted account back to life."""
    uid = auth.read_session(auth.bearer(request.headers.get("authorization")))
    if uid:
        user = await db.users.find_one({"user_id": uid}, {"_id": 0})
        if user:
            return user
    return await _guest()


async def require_user(request: Request) -> dict:
    """For routes that are meaningless without an identity — your stars, your prices."""
    user = await get_current_user(request)
    if user.get("user_id") == PUBLIC_USER_ID:
        raise HTTPException(status_code=401, detail="Sign in to do that")
    return user


# MEMBERSHIP. One code, posted in the paid Telegram, redeemed once per account.
#
# Chosen over matching against Stripe because the emails do not line up: the address
# someone signs in with is routinely not the one on their card, and every mismatch would
# be a person who paid and cannot get in. The channel already contains exactly the paying
# members, so posting the code there is the same list by a simpler route.
#
# ROTATION: changing MEMBER_CODE stops the old one being redeemed but does NOT remove
# anyone already unlocked — membership is a flag on the account, not a re-check of the
# code. That is deliberate; rotating should close a leak, not log out paying members.
MEMBER_CODE = os.environ.get("MEMBER_CODE", "").strip()


async def require_member(request: Request) -> dict:
    """For the screens that are the paid product."""
    user = await get_current_user(request)
    if user.get("user_id") == PUBLIC_USER_ID:
        raise HTTPException(status_code=401, detail="Sign in to view this")
    if not user.get("member"):
        raise HTTPException(status_code=402, detail="Members only — enter your code from the channel")
    return user


async def require_premium(request: Request) -> dict:
    """For screens on the premium band.

    NOTHING USES THIS YET, AND THAT IS DELIBERATE. The bands and the tier are built; what
    premium actually unlocks has not been decided, and gating a screen is the one step
    that takes something away from people who already pay for it. Wiring this to an
    endpoint is a one-line change per endpoint when that decision is made.

    STANDARD IS THE DEFAULT, so an account whose tier is missing reads as standard rather
    than as premium — see billing.TIER_STANDARD for why that direction and not the other.
    """
    user = await require_member(request)
    if (user.get("tier") or billing.TIER_STANDARD) != billing.TIER_PREMIUM:
        raise HTTPException(status_code=402,
                            detail="This is on the premium membership")
    return user


class RedeemBody(BaseModel):
    code: str


@api_router.post("/membership/redeem")
async def redeem_code(body: RedeemBody, user: dict = Depends(require_user)):
    if not MEMBER_CODE:
        raise HTTPException(status_code=503, detail="Membership is not set up yet")
    # compare_digest so a wrong code cannot be narrowed down by timing
    if not secrets.compare_digest(body.code.strip().upper(), MEMBER_CODE.upper()):
        raise HTTPException(status_code=403, detail="That code is not right — check the channel")
    await db.users.update_one({"user_id": user["user_id"]}, {"$set": {
        "member": True, "member_since": datetime.now(timezone.utc).isoformat(),
        # Tagged as a COMP so no Stripe event can ever take it away — see billing.py.
        # Without this a code-redeemed member who once had a lapsed subscription would
        # be revoked by a webhook about that old subscription.
        "member_source": billing.MEMBER_SOURCE_CODE}})
    return {"member": True}


class GoogleSignInBody(BaseModel):
    credential: str          # the ID token Google Identity Services hands the browser


@api_router.post("/auth/google")
async def sign_in_with_google(body: GoogleSignInBody):
    """Exchange a Google ID token for one of our sessions.

    Keyed on Google's `sub`, never on email: an address can be changed or reassigned,
    while sub is stable for the life of the account. Using email as the key would mean
    someone who changes theirs becomes a stranger, and — worse on a Workspace domain —
    a reassigned address could inherit the previous holder's data."""
    try:
        claims = auth.verify_google_token(body.credential)
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e))
    now = datetime.now(timezone.utc).isoformat()
    existing = await db.users.find_one({"google_sub": claims["sub"]}, {"_id": 0})
    if existing:
        # Refresh the profile: people change their Google name and picture, and a stale
        # avatar looks like the site is broken rather than merely behind.
        await db.users.update_one({"user_id": existing["user_id"]}, {"$set": {
            "email": claims["email"], "name": claims["name"],
            "picture": claims["picture"], "last_seen": now}})
        user = {**existing, **claims, "last_seen": now}
        user.pop("sub", None)
    else:
        user = {"user_id": str(uuid.uuid4()), "google_sub": claims["sub"],
                "email": claims["email"], "name": claims["name"],
                "picture": claims["picture"], "created_at": now, "last_seen": now}
        await db.users.insert_one(dict(user))
        user.pop("_id", None)
    return {"token": auth.issue_session(user["user_id"]), "user": _public_user(user)}


def _public_user(u: dict) -> dict:
    """Only what the browser needs. google_sub is an account identifier and stays here.

    The billing fields are here so the account page can say something TRUE about the
    subscription without a second round trip — and specifically so it can tell a paying
    member (who gets a cancel button) from a comped one (who must not be shown one, since
    there is nothing of theirs to cancel)."""
    return {"user_id": u.get("user_id"), "name": u.get("name"),
            "email": u.get("email"), "picture": u.get("picture"),
            "member": bool(u.get("member")),
            "member_source": u.get("member_source"),
            # WHICH BAND THEY ARE ON. Absent on every account written before premium
            # existed, which reads as standard — the same default the gate uses, so the
            # page and the backend cannot disagree about what somebody has.
            "tier": u.get("tier") or billing.TIER_STANDARD,
            "grandfathered": bool(u.get("grandfathered")),
            "member_since": u.get("member_since"),
            "subscription_status": u.get("subscription_status"),
            "subscription_ends_at": u.get("subscription_ends_at"),
            "cancel_at_period_end": bool(u.get("cancel_at_period_end")),
            # Drives the "Manage subscription" button. The id itself never leaves the
            # backend — only whether there is one. NOTE this now becomes true as soon as
            # somebody OPENS checkout, because that is when the customer is created; it
            # means "has a Stripe customer", not "has ever subscribed".
            "has_billing": bool(u.get("stripe_customer_id")),
            # WHICH IS WHY TRIAL ELIGIBILITY READS THIS INSTEAD. The two used to be the
            # same field, and splitting them is what stops somebody who opened checkout
            # and thought better of it being refused the free week they never used.
            "had_subscription": bool(u.get("had_subscription")),
            # HAS THIS MEMBER ACTUALLY GOT INTO THE CHANNEL. Set when they walk through an
            # issued invite — see record_channel_join, the one moment both identities are
            # visible together.
            #
            # It is here because paying and arriving are different events and the site was
            # treating them as one. A subscriber who never returned to /account after
            # Stripe had bought the channel and never been handed it, and nothing anywhere
            # knew to say so. Now the difference is a fact the UI can act on.
            "vip_joined": bool(u.get("vip_joined_at")),
            "vip_invited": bool(u.get("vip_invite_link"))}


# ----------------------------- Billing -----------------------------
# Subscriptions live on Stripe; this is the thin layer that links one to an account and
# hands people to Stripe's own portal to cancel. See billing.py for the revocation rule.


@api_router.post("/billing/checkout")
async def billing_checkout(plan: Optional[str] = None,
                           expect_trial: bool = False,
                           user: dict = Depends(require_user)):
    """Start a subscription for the SIGNED-IN account.

    require_user, not get_current_user, and that is the point of the change: the old flow
    was a bare Stripe Payment Link that anyone could open, so a payment arrived with no
    way to tell whose it was. Checkout now begins from an account, which is what makes a
    cancel button possible later.
    """
    if not billing.configured():
        # The join page falls back to the payment link when `stripe_ready` is false, so
        # reaching this means somebody called the endpoint directly. They get the same
        # calm sentence as any other checkout failure rather than a list of the backend's
        # environment variables — see billing.checkout_error_message.
        raise HTTPException(status_code=503, detail=billing.checkout_error_message(
            RuntimeError("STRIPE_SECRET_KEY/STRIPE_PRICE_ID missing or malformed")))
    if user.get("member") and user.get("member_source") == billing.MEMBER_SOURCE_STRIPE:
        raise HTTPException(status_code=409, detail="You already have an active subscription")
    # THE WINDOW IS ENFORCED HERE, and this is the only place it counts. The join page
    # hides the button on a closed day, but a hidden button stops nobody who calls this
    # endpoint — and this endpoint starts a subscription.
    #
    # Whether a CLOSED day blocks THIS person depends on what they are starting: with
    # SIGNUP_SCOPE=trial the cohort rule applies to the free trial only, and somebody
    # willing to pay full price on a Wednesday is let through, because turning them away
    # buys no measurement and costs £20 a month. signup.blocks owns that decision so the
    # page and the endpoint cannot disagree about it.
    #
    # THE TRIAL IS DECIDED ONCE, HERE, and the same answer goes to the window check and to
    # Stripe. Working it out twice is how the page and the checkout come to disagree about
    # what somebody is starting.
    #
    # ASKED OF STRIPE WHEN THERE IS A CUSTOMER TO ASK ABOUT. Stripe cannot be out of date
    # about whether this customer has subscribed before, and a missing webhook cannot make
    # it wrong — which is exactly how three accounts ended up with no customer id at all
    # this morning. An account with no customer has plainly never subscribed, so that case
    # needs no call.
    existing = user.get("stripe_customer_id")
    prior = None
    if existing:
        try:
            prior = await asyncio.to_thread(billing.has_prior_subscription, existing)
        except Exception:
            # A blip at Stripe must not hand out a free week, nor deny one to somebody
            # genuinely new. Falling through to None leaves trial_days_for on its stored
            # flag, which is right far more often than either guess.
            logger.exception("stripe: could not check prior subscriptions for %s",
                             user["user_id"])
    # THE PLAN IS PART OF THE TRIAL DECISION, because weekly gets none — see
    # trial_days_for. It matters here and not only in Stripe: `signup.blocks` is asked
    # whether this is a trial, and with SIGNUP_SCOPE=trial somebody paying full price is
    # let through on a closed day. A weekly subscriber is paying full price, so they
    # should be let through too, and that follows automatically from the trial being 0.
    trial = billing.trial_days_for(user, prior_subscription=prior, plan=plan)
    # THE WEEK'S TEN FREE TRIALS, SPENT HERE OR NOT AT ALL.
    #
    # A FULL WEEK DOES NOT REFUSE THE SALE, it only withdraws the free days. Somebody who
    # arrives as the eleventh person can still subscribe this minute at full price, and
    # trial_cap.py's own header says why that distinction is the whole design: a cap that
    # turned paying customers away would be a worse version of the signup window it
    # replaces, whose default is off precisely because it did that.
    #
    # THE ONE CASE THAT IS REFUSED is somebody who was PROMISED the trial and lost the
    # last slot between reading the page and pressing the button. `expect_trial` is what
    # the page promised; charging them £20 instead, with no warning, is the bait and
    # switch offerStillStands already exists to prevent on the other path — and it would
    # land on a brand-new visitor during exactly the burst that filled the week. A 409
    # they can read and act on is recoverable; a card charge is not.
    capped = False
    if trial > 0 and await trial_cap.full(db):
        if expect_trial:
            raise HTTPException(status_code=409, detail=(
                "This week's free trials have all gone — the last one went while you were "
                "signing in. Join the waiting list for next week's, or subscribe now at "
                "full price and skip the queue."))
        trial, capped = 0, True
    if signup.blocks(is_trial=trial > 0):
        raise HTTPException(status_code=409, detail=signup.closed_message())
    try:
        # THE CUSTOMER IS CREATED AND WRITTEN DOWN BEFORE THE REDIRECT, which is the whole
        # point of this path. Stripe used to mint it from `customer_email` at payment and
        # we learned the id from the webhook — so an account whose webhook never arrived
        # had none, and its next checkout created a SECOND customer with the same email
        # and another free trial attached.
        #
        # Deliberately after the window check: a visitor turned away on a closed day
        # should not leave an unused customer behind in Stripe.
        customer_id = existing
        if not customer_id:
            customer_id = await asyncio.to_thread(billing.create_customer, user)
            # Persisted BEFORE the session is created. If session creation then fails, the
            # retry reuses this customer instead of making another — the duplicate being
            # the thing this is here to prevent.
            await db.users.update_one({"user_id": user["user_id"]},
                                      {"$set": {"stripe_customer_id": customer_id}})
        # THE PLAN IS PASSED THROUGH, NOT VALIDATED AGAINST A LIST HERE. billing.price_for
        # falls back to monthly for anything it does not recognise, which is the right
        # answer for a query parameter a browser supplies: somebody who edits the URL gets
        # the subscription they came for rather than a 400. The join page builds its
        # buttons from billing.available_plans, so a plan with no price behind it has no
        # button to press in the first place.
        url = await asyncio.to_thread(billing.create_checkout_session,
                                      user, customer_id, trial, plan)
        # `trial_days` and `capped` are what was ACTUALLY granted, not what was asked for.
        # The page does not need them to redirect, but a checkout that silently granted
        # nothing was previously indistinguishable from one that granted a week, and that
        # made the cap untestable from outside.
        return {"url": url, "plan": plan or billing.PLAN_MONTHLY,
                "trial_days": trial, "capped": capped}
    except Exception as e:
        logger.exception("stripe: checkout failed for %s", user["user_id"])
        # NOT STRIPE'S OWN WORDS. `detail` is rendered verbatim in a toast on the join
        # page, so a misconfigured key showed a visitor "Invalid API Key provided:
        # sk_live_" over a payment form. The detail is in the log above and in
        # /api/billing/status, which explains it better than Stripe does.
        raise HTTPException(status_code=502, detail=billing.checkout_error_message(e))


# ----------------------------- The waiting list -----------------------------
# WHAT THE ELEVENTH PERSON DOES. trial_cap caps the free week at ten a week, and a cap
# with nothing behind it is just a closed door — which is the thing signup.py's own default
# was turned off for avoiding badly. This is the something: a place to leave your name, so
# the scarcity produces a list of interested people rather than a bounce.
#
# SIGNED IN, NOT AN EMAIL BOX, and that is a deliberate trade. It costs a Google button in
# front of a free action, and it buys three things an email field cannot: the entries are
# real accounts rather than typos, nobody can fill the list with other people's addresses,
# and when a slot opens the operator can grant access to an account that already exists
# instead of emailing a stranger and hoping.
#
# THERE IS NO AUTOMATIC INVITE, AND THE COPY MUST NOT IMPLY ONE. This backend cannot send
# email — there is no SMTP, no provider, nothing — so the only outbound channel is
# Telegram, to the owner. The list notifies the OPERATOR, who admits people. Promising
# "we'll email you on Monday" would be promising a thing no code here can do.


async def _waitlist_position(uid: str) -> int:
    """Where in the queue this account sits, 1-based. 0 when it is not on the list.

    Oldest first, by `created_at`, which is the only order a queue can defensibly have.
    Counting the entries ahead of you rather than storing a number, because a stored
    position is wrong the moment anybody leaves.
    """
    mine = await db.waitlist.find_one({"user_id": uid}, {"_id": 0, "created_at": 1})
    if not mine:
        return 0
    ahead = await db.waitlist.count_documents({"created_at": {"$lt": mine["created_at"]}})
    return ahead + 1


@api_router.get("/waitlist")
async def waitlist_me(user: dict = Depends(require_user)):
    """This account's own place in the queue, for the join page to render."""
    pos = await _waitlist_position(user["user_id"])
    return {"on_list": bool(pos), "position": pos,
            "waiting": await db.waitlist.count_documents({}),
            "trial_cap": await trial_cap.state(db)}


@api_router.post("/waitlist")
async def waitlist_join(user: dict = Depends(require_user)):
    """Put this account on the list for next week's trials."""
    if user.get("member"):
        # They are already in. A waiting list for something you have reads as a bug about
        # who the site thinks you are.
        raise HTTPException(status_code=409,
                            detail="You're already a member — there's nothing to wait for")
    state = await trial_cap.state(db)
    if not state["full"]:
        # REFUSED WHILE A SLOT EXISTS, rather than quietly accepted. Somebody joining a
        # queue they could walk straight past is a person who will wait a week for
        # something that was available, and blame the site when they find out.
        raise HTTPException(status_code=409, detail=(
            "There's a free trial available right now — no need to wait. "
            "Start it from the join page."))
    now = datetime.now(timezone.utc).isoformat()
    # Upsert on user_id, so pressing twice is one entry and does not move anybody's place:
    # `created_at` is written on insert only.
    await db.waitlist.update_one(
        {"user_id": user["user_id"]},
        {"$setOnInsert": {"user_id": user["user_id"], "created_at": now},
         # Refreshed each time, because a name or email can change on the account and the
         # operator reads these to decide who to admit.
         "$set": {"name": user.get("name") or "", "email": user.get("email") or "",
                  "seen_at": now}},
        upsert=True)
    pos = await _waitlist_position(user["user_id"])
    # THE OPERATOR IS TOLD, because nothing else would tell them. The list is only useful
    # if somebody acts on it, and an unwatched collection in Mongo is not a waiting list.
    # Wrapped so a Telegram outage cannot fail a join that already succeeded.
    if telegram_bot.OWNER_CHAT_ID:
        try:
            await telegram_bot.send(telegram_bot.OWNER_CHAT_ID, (
                f"Waiting list: {user.get('name') or 'someone'} joined "
                f"({user.get('email') or 'no email'}) — #{pos} in the queue. "
                f"This week's {state['cap']} trials are gone."))
        except Exception:                               # noqa: BLE001 - reported, not raised
            logger.exception("waitlist: could not notify the owner")
    return {"on_list": True, "position": pos,
            "waiting": await db.waitlist.count_documents({})}


@api_router.delete("/waitlist")
async def waitlist_leave(user: dict = Depends(require_user)):
    """Come off the list. Cheap to offer, and a list you cannot leave is one people think
    twice about joining."""
    res = await db.waitlist.delete_one({"user_id": user["user_id"]})
    return {"on_list": False, "removed": res.deleted_count}


@api_router.get("/waitlist/all")
async def waitlist_all(token: Optional[str] = None, limit: int = 200):
    """The whole queue, oldest first — the operator's view.

    BEHIND TOOLS_TOKEN because it is a list of people's names and email addresses. There
    is no admin account on this site, so the token is the only thing that distinguishes
    the operator from a visitor who guessed the path.
    """
    _check_tools_token(token)
    rows = await db.waitlist.find({}, {"_id": 0}).sort("created_at", 1).to_list(
        max(1, min(1000, limit)))
    for i, r in enumerate(rows, 1):
        r["position"] = i
    return {"waiting": await db.waitlist.count_documents({}),
            "trial_cap": await trial_cap.state(db), "rows": rows}


# ----------------------------- The calendar feed -----------------------------
# THE +EV BOARD AS A SUBSCRIBABLE CALENDAR. See backend/icsfeed.py for the shape of the
# file and why it is one event per game; this is the access rule around it.
#
# THE URL IS A BEARER CREDENTIAL FOR THE PAID BOARD, and everything here follows from
# that. Google fetches a subscribed feed anonymously — no cookie, no header, no sign-in —
# so the only thing that can identify the subscriber is a secret in the URL itself. That
# makes the URL equivalent to a password for /api/value-board, which is the product.
#
# So: 256 bits of randomness, one per account, revocable in a single call, never written
# to a log, and MEMBERSHIP IS RE-CHECKED ON EVERY FETCH rather than at the moment the URL
# was minted. That last one is the difference between a feed and a leak — without it, a
# member who cancels in March keeps a working private copy of the board forever.

CALENDAR_TOKEN_FIELD = "calendar_token"


def _calendar_url(token: str) -> str:
    """The feed URL to hand somebody. Built from SITE_URL so it is the public address
    rather than whatever hostname this process happens to answer on."""
    base = (os.environ.get("BACKEND_PUBLIC_URL")
            or "https://corner-model.onrender.com").rstrip("/")
    return f"{base}/api/calendar/value.ics?token={token}"


async def _calendar_token_for(user: dict, reset: bool = False) -> str:
    """This account's feed secret, minting one the first time it is asked for.

    CREATED ON DEMAND rather than for every account at signup: a secret that exists is a
    secret that can leak, and most members will never use this.
    """
    existing = user.get(CALENDAR_TOKEN_FIELD)
    if existing and not reset:
        return existing
    token = icsfeed.feed_token()
    await db.users.update_one({"user_id": user["user_id"]},
                              {"$set": {CALENDAR_TOKEN_FIELD: token}})
    return token


@api_router.get("/calendar/feed")
async def calendar_feed_url(user: dict = Depends(require_member)):
    """Where to point Google Calendar. Members only — it hands out the credential."""
    token = await _calendar_token_for(user)
    return {"url": _calendar_url(token), "subscribed": True}


@api_router.post("/calendar/feed/reset")
async def calendar_feed_reset(user: dict = Depends(require_member)):
    """Mint a new secret and kill the old URL.

    The only remedy if a feed URL is shared by accident, and the reason the token is a
    field rather than something derived from the account id — a derived one could not be
    changed without changing the account.
    """
    token = await _calendar_token_for(user, reset=True)
    return {"url": _calendar_url(token), "reset": True}


@api_router.get("/calendar/value.ics")
async def calendar_value_ics(token: Optional[str] = None,
                             within_days: int = 14, min_ev: float = 0.0,
                             download: bool = False):
    """The +EV board, as a calendar.

    NO `Depends(require_member)`, deliberately and carefully: the caller is Google, which
    cannot sign in. The token does the identifying and the membership check below does
    the authorising — both, every time.

    THE REFUSALS ARE PLAIN TEXT, NOT JSON, because the thing reading them is a calendar
    client that will show a user whatever it got. A 401 body of {"detail": ...} surfaces
    in Google's UI as unreadable noise; a sentence surfaces as a sentence.
    """
    if not token:
        raise HTTPException(status_code=401, detail="This calendar needs its own link — "
                            "get one from your account page on the site.")
    account = await db.users.find_one({CALENDAR_TOKEN_FIELD: token}, {"_id": 0})
    if not account:
        # Never says whether the token was wrong or merely unknown, and never logs the
        # token itself — see icsfeed.token_fingerprint.
        logger.info("calendar: unknown feed token %s", icsfeed.token_fingerprint(token))
        raise HTTPException(status_code=401, detail="That calendar link is no longer "
                            "valid. Get a new one from your account page.")
    if not account.get("member"):
        # A LAPSED MEMBER STOPS RECEIVING THE BOARD, which is the whole reason this is
        # checked here rather than when the link was created. Answering 402 rather than
        # deleting the token means resubscribing brings the same calendar back.
        raise HTTPException(status_code=402, detail="Your subscription has ended, so this "
                            "calendar has stopped updating. Resubscribe and it fills again.")

    # THE SAME BOARD THE SITE SHOWS, called as a function rather than reimplemented. Two
    # code paths deciding what counts as +EV is two definitions of the product, and the
    # one nobody looks at is the one that goes wrong.
    rows = await value_board(within_days=within_days, min_ev=min_ev, limit=200,
                             response=None, user=account)
    if not isinstance(rows, list):
        rows = []
    body = icsfeed.build(rows, site_url=SITE_URL or "")
    headers = {
        # Calendars re-read this constantly; a cached copy would hide a new price for
        # longer than Google's own polling interval already does.
        "Cache-Control": "no-cache, must-revalidate",
        # Serves the one-off import case from the same builder: ?download=1 lands as a
        # file, without it the feed renders in place for a subscription.
        **({"Content-Disposition": 'attachment; filename="corner-model-ev.ics"'}
           if download else {}),
    }
    return Response(content=body, media_type="text/calendar; charset=utf-8",
                    headers=headers)


@api_router.post("/billing/portal")
async def billing_portal(user: dict = Depends(require_user)):
    """A link into Stripe's billing portal, where cancelling actually happens."""
    customer_id = user.get("stripe_customer_id")
    if not customer_id:
        # A comped or legacy member has no Stripe customer, so there is nothing to
        # manage. Saying so plainly beats a portal error, and beats hiding the button
        # and leaving them wondering where their cancel option went.
        raise HTTPException(status_code=404,
                            detail="This account has no Stripe subscription to manage")
    try:
        return {"url": billing.create_portal_session(customer_id)}
    except Exception as e:
        logger.exception("stripe: portal failed for %s", user["user_id"])
        raise HTTPException(status_code=502, detail=f"Stripe could not open the portal: {e}")


class CancelBody(BaseModel):
    # False resumes a subscription that was set to end. One endpoint rather than two
    # because they are the same write, and splitting them invites the two halves to
    # drift on validation.
    cancel: bool = True


@api_router.post("/billing/cancel")
async def billing_cancel(body: CancelBody, user: dict = Depends(require_user)):
    """Cancel a subscription from the site, without a trip to Stripe's portal.

    The portal button stays — it is where cards and invoices live — but cancelling is
    the one thing people must not have to hunt for, and an off-site redirect is exactly
    where someone gives up and emails you instead, or charges back.

    Takes effect at the end of the period already paid for; see
    billing.set_cancel_at_period_end for why it is never immediate.
    """
    sub_id = user.get("stripe_subscription_id")
    if not sub_id:
        raise HTTPException(status_code=404,
                            detail="This account has no subscription to cancel")
    try:
        sub = billing.set_cancel_at_period_end(sub_id, body.cancel)
    except Exception as e:
        logger.exception("stripe: cancel(%s) failed for %s", body.cancel, user["user_id"])
        raise HTTPException(status_code=502, detail=f"Stripe could not update the subscription: {e}")
    # Write the new state straight away rather than waiting for the webhook. The webhook
    # is the source of truth and will confirm this within seconds, but a page that still
    # says "renews" right after someone cancelled reads as the cancellation not working —
    # which is what sends them to their bank.
    await billing.apply_subscription(db, sub, user_id=user["user_id"])
    fresh = await db.users.find_one({"user_id": user["user_id"]}, {"_id": 0})
    return {"cancel_at_period_end": bool(sub.get("cancel_at_period_end")),
            "subscription_ends_at": (fresh or {}).get("subscription_ends_at"),
            "user": _public_user(fresh or user)}


async def _record_webhook(kind: str, result: dict, error: Optional[str] = None) -> None:
    """One line in the ledger per Stripe event received. Never raises — a failure to
    write the audit row must not turn a handled event into a retry."""
    try:
        await db.billing_events.insert_one({
            "type": kind, "received_at": datetime.now(timezone.utc).isoformat(),
            "matched": bool(result.get("matched")), "user_id": result.get("user_id"),
            "status": result.get("status"), "member": result.get("member"),
            "error": error,
        })
    except Exception:
        logger.exception("stripe: could not record webhook %s", kind)


async def _last_webhook() -> Optional[dict]:
    """The most recent Stripe event this backend received, for the diagnostic."""
    try:
        rows = await db.billing_events.find({}, {"_id": 0}) \
            .sort("received_at", -1).limit(1).to_list(1)
        return rows[0] if rows else None
    except Exception:
        return None


@api_router.post("/billing/webhook")
async def billing_webhook(request: Request):
    """Stripe telling us a subscription started, renewed, lapsed or was cancelled.

    UNAUTHENTICATED BY NECESSITY and signature-verified without exception — Stripe cannot
    present a session token, so the signature is the only thing separating a real event
    from anyone who finds this URL. An unverified webhook here would let a stranger grant
    themselves paid access, or cancel someone else's.

    Always answers 200 once the signature checks out, even when we cannot match the event
    to an account. Stripe retries non-2xx responses for days, and a permanently
    unmatchable event — a test payment, a customer deleted on our side — would otherwise
    be redelivered forever. The mismatch is logged instead, where it can be looked at.
    """
    payload = await request.body()
    try:
        event = billing.verify_event(payload, request.headers.get("stripe-signature"))
    except RuntimeError as e:
        # No signing secret configured. Recorded, because otherwise the diagnostic reports
        # this identically to Stripe never having called at all — and those need opposite
        # fixes: one is a variable on Render, the other is an endpoint in Stripe.
        await _record_webhook("unverified", {}, error="STRIPE_WEBHOOK_SECRET is not set")
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        # A REJECTED DELIVERY IS STILL A DELIVERY, and the ledger has to say so. It only
        # recorded events that got past this point, so "no event ever received" covered
        # both "Stripe has never called" and "Stripe calls constantly and every one is
        # turned away at the door" — the second being what a mismatched signing secret
        # looks like, and indistinguishable from the first in the checklist.
        #
        # The reply stays terse; the LEDGER is where the reason goes. A forged request
        # learns nothing from being refused, and the operator learns everything.
        await _record_webhook("rejected", {}, error=f"signature rejected: {type(e).__name__}")
        raise HTTPException(status_code=400, detail="Bad signature")

    kind = event["type"]
    obj = event["data"]["object"]
    result = {"matched": False}
    applied_error = None

    # EVERYTHING FROM HERE IS OUR PROBLEM, NOT STRIPE'S, and the response has to say so.
    #
    # STRIPE DISABLED THIS ENDPOINT ON 2026-10-01 after nine consecutive days of failures.
    # The signing secret had drifted, which is a 400 and correct — but the handler could
    # also 500, and that is the half this guard is for. Past the signature check it calls
    # out to Stripe (fetch_subscription), writes to Mongo (apply_subscription) and talks to
    # Telegram (_revoke_channel_access), and ANY of those raising returned a 500. Stripe
    # reads a 500 as "try again", retries for days, and after enough of them turns the
    # endpoint off — which removes the fast path entirely.
    #
    # The docstring above has always promised "always answers 200 once the signature checks
    # out". It was an intention the code did not keep. It does now.
    #
    # WHY 200 ON A FAILURE IS SAFE HERE, and it is only safe because of what already exists:
    # _reconcile_billing runs every fifteen minutes, asks Stripe directly for the live
    # subscription state and re-applies it. A dropped event self-heals inside a quarter of
    # an hour. A retry, by contrast, hits the same bug with the same payload — so for a
    # deterministic failure the retries buy nothing and cost the endpoint.
    #
    # The error is recorded rather than swallowed: signup_audit reads db.billing_events and
    # reports failed rows first, so this stays visible as a thing to fix rather than
    # becoming a silent drop.
    try:
        if kind == "checkout.session.completed":
            # The session carries our user id; the subscription carries the status. Fetch it
            # rather than assuming active — a session can complete while payment is still
            # processing, and granting access on the session alone would let a failed
            # bank debit through.
            uid = obj.get("client_reference_id")
            sub_id = obj.get("subscription")
            # THE NAME ON THE CARD, captured here because this is the only event that carries
            # it — a Subscription object does not. It is what the channel's invite-link list is
            # labelled with, which is how you tell who a given Telegram member actually is.
            #
            # IT IS NOT AN ANTI-FRAUD CONTROL and must not be treated as one: a name is typed,
            # and anybody wanting a second trial types a different one. The trial is limited by
            # stripe_customer_id, which is issued rather than claimed.
            name = ((obj.get("customer_details") or {}).get("name") or "").strip()
            if uid and name:
                await db.users.update_one({"user_id": uid}, {"$set": {"billing_name": name}})
            if sub_id:
                # fetch_subscription, not Subscription.retrieve: the raw object raises on
                # .get, and apply_subscription reads it like a dict from its first line.
                sub = billing.fetch_subscription(sub_id)
                result = await billing.apply_subscription(db, sub, user_id=uid)
        elif kind in ("customer.subscription.created", "customer.subscription.updated",
                      "customer.subscription.deleted"):
            result = await billing.apply_subscription(db, obj)
        else:
            logger.info("stripe: ignoring %s", kind)

        # ACCESS ACTUALLY ENDED, which is not the same as "Stripe said the subscription is
        # over". apply_subscription reports the membership it settled on, and that is the
        # only safe thing to key removal on:
        #
        #   · a grandfathered account keeps access when its later subscription lapses
        #   · so does a comp that happens to have a lapsed subscription
        #   · `past_due` is still a member — a failed renewal is a retry window, and kicking
        #     somebody out of the channel over a card blip is how a payment problem becomes
        #     a cancellation
        #   · cancelling mid-period leaves them active until the period ends; the deletion
        #     event arrives later, and that is the one that lands here
        #
        # Keying on `sub.status` instead would remove people in every one of those cases.
        if result.get("matched") and result.get("member") is False:
            await _revoke_channel_access(result["user_id"])
    except Exception as e:
        # NOT RE-RAISED, and that is the whole point of this block — see the note above.
        # The event was genuine and we failed to act on it; Stripe retrying cannot fix our
        # bug, and enough retries disable the endpoint. The reconcile sweep re-applies from
        # Stripe within fifteen minutes, and this row is what makes the failure findable.
        logger.exception("stripe: %s verified but could not be applied", kind)
        applied_error = f"{type(e).__name__}: {e}"[:300]

    # WRITTEN DOWN, because "did the webhook arrive" had no answer anywhere on this side.
    # The events that decide who is a member were crashing for a day, Stripe's dashboard
    # knew, and nothing here did — the setup checklist reported the webhook secret as set
    # and stopped there. One row per event turns that into a fact the checklist can print:
    # when the last one landed, what it was, and whether it matched an account.
    await _record_webhook(kind, result, error=applied_error)
    # 200 EITHER WAY. `applied` is how the ledger and anyone reading the response tell a
    # handled event from one that was accepted and then failed on our side.
    return {"received": True, "type": kind, "applied": applied_error is None, **result}


# ----------------------------- Favourites -----------------------------
# Star a fixture now, come back to it when the prices are up. Per-user by definition,
# so these are the first routes on the site that require an identity.

@api_router.get("/favourites")
async def list_favourites(user: dict = Depends(require_user)):
    """Your starred fixtures, upcoming first, with the fixture attached.

    A star can outlive its fixture — the sync rebuilds db.fixtures every run, so a game
    that has been played or a league that stopped syncing leaves the star pointing at
    nothing. Those are reported as `missing` rather than silently dropped, so a star that
    vanished is visible instead of looking like it was never saved."""
    favs = await db.favourites.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)
    if not favs:
        return {"favourites": [], "missing": 0}
    fx_ids = [f["fixture_id"] for f in favs]
    fixtures = {f["fixture_id"]: f for f in
                await db.fixtures.find({"fixture_id": {"$in": fx_ids}}, {"_id": 0}).to_list(500)}
    starred_at = {f["fixture_id"]: f.get("created_at") for f in favs}

    # THE MODEL'S VIEW OF EACH SAVED GAME, so the list can be ranked by it rather than
    # only by kick-off. Starring is a "come back to this once prices are up" gesture, and
    # coming back to six games with no idea which projects highest means re-opening all
    # six — which is the re-scanning this feature exists to avoid.
    #
    # ONE IMPLEMENTATION, DELIBERATELY. _fixture_projections' own header asks for this:
    # a second projection here would be a second expected_lambdas call site to keep in
    # step, and it would eventually disagree with the board about the same fixture. So
    # this reuses it and looks the saved ids up in the result.
    #
    # THE WINDOW IS SIZED TO THE FURTHEST SAVED GAME rather than left at the default.
    # A star can sit weeks out, and a fixed seven-day window would quietly return no
    # projection for exactly the games somebody saved early. Capped at BOARD_MAX_DAYS,
    # beyond which the board itself does not project; anything further out comes back
    # with `projection: None` and says so rather than sorting as a zero.
    now = datetime.now(timezone.utc)
    furthest = 0
    for fx in fixtures.values():
        try:
            dt = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        furthest = max(furthest, (dt - now).days + 1)
    proj = {}
    if furthest > 0:
        proj = await _fixture_projections(days=min(max(furthest, 1), BOARD_MAX_DAYS))

    out = []
    for fid, fx in fixtures.items():
        p = proj.get(fid)
        out.append({**fx, "starred_at": starred_at.get(fid),
                    # Trimmed to what a saved-games list ranks and reads on. The whole
                    # projection row carries the mismatch angles and cup wording the
                    # fixture page needs and this list does not.
                    "projection": None if p is None else {
                        "lambda_home": p["lambda_home"], "lambda_away": p["lambda_away"],
                        "lambda_total": p["lambda_total"],
                        "league_avg_total": p["league_avg_total"],
                        "corner_edge": p["corner_edge"],
                        "home_games": p["home_games"], "away_games": p["away_games"],
                    }})
    out.sort(key=lambda f: f.get("date") or "")
    return {"favourites": out, "missing": len(favs) - len(out),
            # Said out loud so the page can explain a blank projection instead of the
            # reader assuming the model has no opinion on their game.
            "projected_within_days": BOARD_MAX_DAYS}


@api_router.post("/favourites/{fixture_id}")
async def add_favourite(fixture_id: str, user: dict = Depends(require_user)):
    """Idempotent — starring twice is not an error, it is a double tap."""
    if not await db.fixtures.find_one({"fixture_id": fixture_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="No such fixture")
    await db.favourites.update_one(
        {"user_id": user["user_id"], "fixture_id": fixture_id},
        {"$setOnInsert": {"user_id": user["user_id"], "fixture_id": fixture_id,
                          "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"fixture_id": fixture_id, "starred": True}


@api_router.delete("/favourites/{fixture_id}")
async def remove_favourite(fixture_id: str, user: dict = Depends(require_user)):
    """Also idempotent: un-starring something already gone is a success, not a 404.
    The caller wanted it not starred, and it is not starred."""
    await db.favourites.delete_one({"user_id": user["user_id"], "fixture_id": fixture_id})
    return {"fixture_id": fixture_id, "starred": False}


# ---- Followed teams. A star on a FIXTURE is "come back to this game"; a star on a TEAM
# is "tell me whenever they play". Different shelf-life, so a different collection: a
# fixture star is spent once the game kicks off, a team star is meant to outlive seasons.


#: How many games the followed-team form graph draws. The sync keeps twenty real games per
#: side (sync_real: `real_matches = ...[-20:]`), so this is "everything on file".
FAVOURITE_FORM_GAMES = 20


def _favourite_team_form(team, limit: int = FAVOURITE_FORM_GAMES):
    """A followed side's last `limit` REAL games, OLDEST FIRST — the order a graph reads.

    Real matches only, never `matches`: sync_real pads a thin side with synthetic games,
    and a bar on a form graph that no scoreline can back up is worse than a shorter graph.
    Sorted on the date rather than trusting the stored order. Home/away and last-5/10
    slicing is left to the page, because the toggle should not cost a round trip.

    The same per-game numbers the fixture page already shows to everyone, so following a
    team gives no member-only data away.
    """
    rms = [m for m in ((team or {}).get("real_matches") or [])
           if m.get("corners_for") is not None]
    rms = sorted(rms, key=lambda m: str(m.get("date") or ""))[-limit:]
    out = []
    for m in rms:
        ca = m.get("corners_against")
        out.append({"date": m.get("date"), "opponent": m.get("opponent"),
                    "home": bool(m.get("home")), "season": m.get("season"),
                    "won": m["corners_for"], "conceded": ca,
                    "total": (m["corners_for"] + ca) if ca is not None else None,
                    "gf": m.get("goals_for"), "ga": m.get("goals_against")})
    return out


#: Most teams one /team-form call returns. The page draws ten at a time; this is a whole
#: league plus room, and a ceiling so a long starred list cannot become a huge payload.
TEAM_FORM_MAX = 40
TEAM_FORM_SOURCES = ("favourites", "tracking", "league")


async def _team_form_ids(source: str, user: dict, league_id: Optional[str]) -> Optional[list]:
    """The team ids a /team-form source names, in the order the page should show them.

    favourites  the teams you follow (the bell), oldest follow first
    tracking    teams you are keeping an eye on (the eye icon), oldest first — a trial
                list, separate from favourites until a side has proven itself
    league      every team in one league — handled by the caller, returns None

    Favourites and tracking are per-person, so a signed-out visitor gets an empty list
    rather than a 401: the page says "sign in" instead of breaking.
    """
    if source == "league":
        return None
    if not user or user.get("user_id") == PUBLIC_USER_ID:
        return []
    if source == "favourites":
        favs = await db.favourite_teams.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)
        favs.sort(key=lambda f: str(f.get("created_at") or ""))
        return [f["team_id"] for f in favs]
    tracked = await db.tracked_teams.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)
    tracked.sort(key=lambda f: str(f.get("created_at") or ""))
    return [f["team_id"] for f in tracked]


@api_router.get("/team-form")
async def multi_team_form(source: str = "favourites", league_id: Optional[str] = None,
                    user: dict = Depends(get_current_user)):
    """Several teams' last-20 corner form at once, for the multi-line form page.

    Same per-game numbers the fixture page already shows everyone, so no gate beyond
    favourites/tracking being someone's own lists. Slicing (venue, window, metric,
    vs-average) is done on the page so every toggle is instant.
    """
    if source not in TEAM_FORM_SOURCES:
        raise HTTPException(status_code=400, detail=f"source must be one of {TEAM_FORM_SOURCES}")
    signed_in = bool(user) and user.get("user_id") != PUBLIC_USER_ID
    leagues = {l["league_id"]: l.get("name", "") for l in
               await db.leagues.find({}, {"_id": 0}).to_list(200)}
    if source == "league":
        if not league_id:
            raise HTTPException(status_code=400, detail="league_id is required for source=league")
        docs = await db.teams.find({"league_id": league_id}, {"_id": 0}).to_list(TEAM_FORM_MAX)
    else:
        ids = (await _team_form_ids(source, user, league_id))[:TEAM_FORM_MAX]
        found = {t["team_id"]: t for t in
                 await db.teams.find({"team_id": {"$in": ids}}, {"_id": 0}).to_list(TEAM_FORM_MAX)}
        docs = [found[i] for i in ids if i in found]
    since = {}
    if source == "tracking" and signed_in:
        since = {r["team_id"]: r.get("created_at") for r in
                 await db.tracked_teams.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)}
    teams = [{"team_id": t["team_id"], "name": t["name"], "league_id": t["league_id"],
              "league_name": leagues.get(t["league_id"], ""),
              # When tracking started, so the page can mark it and compare before/after.
              "tracked_at": since.get(t["team_id"]),
              "form": _favourite_team_form(t)} for t in docs]
    if source == "league":
        # Best corner side first, so the first ten on the page are the ones worth seeing.
        def won_avg(t):
            f = t["form"]
            return sum(g["won"] for g in f) / len(f) if f else 0
        teams.sort(key=won_avg, reverse=True)
    return {"source": source, "league_id": league_id, "signed_in": signed_in,
            "teams": [t for t in teams if t["form"]]}


# --- When to start or stop tracking: fixtures ahead + current form ---------------------
#
# PROMPTS, NOT PREDICTIONS. measure_chase_board.py could not separate four board orderings
# from a shuffled control, so nothing here claims these teams WILL win corners. It flags
# the two situations worth a human look: a side in form with soft opponents coming up
# (start tracking), and a side you watch with stingy opponents coming up (consider pausing).
#
# FIXTURE DIFFICULTY is the opponent's corners CONCEDED AT THAT VENUE over the league's
# average corners per team per game. 1.25 = the next opponent gives away a quarter more
# corners than a typical side. Venue-split because conceding at home and away differ, and
# the opponent plays at the opposite venue to the team. Fewer than OUTLOOK_MIN_GAMES at
# that venue falls back to all their games; fewer than that overall is left unrated.

OUTLOOK_FIXTURES = 3
OUTLOOK_MIN_GAMES = 5
SOFT_RATIO, TOUGH_RATIO = 1.10, 0.90


def _real_sorted(team):
    return sorted([m for m in ((team or {}).get("real_matches") or [])
                   if m.get("corners_for") is not None],
                  key=lambda m: str(m.get("date") or ""))


def _conceded_at(team, home: bool):
    """(average corners conceded, games) at a venue, falling back to all games."""
    rms = [m for m in _real_sorted(team) if m.get("corners_against") is not None]
    venue = [m for m in rms if bool(m.get("home")) == home]
    pool = venue if len(venue) >= OUTLOOK_MIN_GAMES else rms
    if len(pool) < OUTLOOK_MIN_GAMES:
        return None, len(pool)
    return sum(m["corners_against"] for m in pool) / len(pool), len(pool)


def _schedule_label(ratio):
    if ratio is None:
        return "unknown"
    return "soft" if ratio >= SOFT_RATIO else "tough" if ratio <= TOUGH_RATIO else "normal"


def _team_outlook(team, upcoming, teams_by_id, league_avg):
    """Form now, and how corner-friendly the next few opponents are."""
    rms = _real_sorted(team)
    won = [m["corners_for"] for m in rms]
    l20 = won[-20:]
    l5 = won[-5:]
    avg20 = sum(l20) / len(l20) if l20 else None
    avg5 = sum(l5) / len(l5) if l5 else None
    line = max(1, int(avg20)) if avg20 is not None else None
    run = 0
    if line is not None:
        for v in reversed(won):
            if v < line:
                break
            run += 1
    games = []
    for fx in upcoming[:OUTLOOK_FIXTURES]:
        is_home = fx["home_team_id"] == team["team_id"]
        opp_id = fx["away_team_id"] if is_home else fx["home_team_id"]
        opp = teams_by_id.get(opp_id)
        conc, n = _conceded_at(opp, home=not is_home) if opp else (None, 0)
        lg = league_avg.get(fx.get("league_id") or team.get("league_id"))
        ratio = round(conc / lg, 2) if (conc is not None and lg) else None
        games.append({"fixture_id": fx.get("fixture_id"), "date": fx.get("date"),
                      "opponent": fx["away_name"] if is_home else fx["home_name"],
                      "is_home": is_home,
                      "opp_conceded": round(conc, 2) if conc is not None else None,
                      "opp_games": n, "league_avg": round(lg, 2) if lg else None,
                      "ratio": ratio, "label": _schedule_label(ratio)})
    rated = [g["ratio"] for g in games if g["ratio"] is not None]
    sched = round(sum(rated) / len(rated), 2) if rated else None
    return {"team_id": team["team_id"], "name": team.get("name"),
            "league_id": team.get("league_id"),
            "l5": round(avg5, 2) if avg5 is not None else None,
            "l20": round(avg20, 2) if avg20 is not None else None,
            "form_delta": round(avg5 - avg20, 2) if (avg5 is not None and avg20 is not None) else None,
            "line": line, "run": run, "games_on_file": len(rms),
            "schedule": sched, "schedule_label": _schedule_label(sched), "next": games}


def _in_form(o):
    """Hot enough to be worth a look: a lift over its own norm, or a live run."""
    return ((o.get("form_delta") or 0) >= 1.0) or (o.get("run") or 0) >= 3


def _outlook_flag(o):
    """What, if anything, to say about a team already on one of your lists."""
    if o["schedule_label"] == "tough":
        return "tough_run"            # stingy opponents ahead — consider pausing
    if o["schedule_label"] == "soft" and _in_form(o):
        return "good_spot"            # in form, soft run — the time to watch closely
    if (o.get("form_delta") or 0) <= -1.0:
        return "cooling"              # recent games well under its own norm
    return None


@api_router.get("/tracking/suggestions")
async def tracking_suggestions(within_days: int = 21, limit: int = 10,
                               user: dict = Depends(get_current_user)):
    """Teams worth starting to track, and a fixtures-ahead flag for the ones you watch."""
    within_days = max(3, min(within_days, 45))
    limit = max(1, min(limit, 30))
    teams = await db.teams.find({}, {"_id": 0}).to_list(5000)
    by_id = {t["team_id"]: t for t in teams}
    leagues = {l["league_id"]: l.get("name", "") for l in
               await db.leagues.find({}, {"_id": 0}).to_list(200)}
    per_league = {}
    for t in teams:
        per_league.setdefault(t["league_id"], []).extend(m["corners_for"] for m in _real_sorted(t))
    league_avg = {lid: sum(v) / len(v) for lid, v in per_league.items() if v}

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=within_days)
    upcoming = {}
    for fx in await db.fixtures.find({}, {"_id": 0}).to_list(20000):
        try:
            dt = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if not (now <= dt <= horizon):
            continue
        for tid in (fx.get("home_team_id"), fx.get("away_team_id")):
            upcoming.setdefault(tid, []).append(fx)
    for v in upcoming.values():
        v.sort(key=lambda f: f.get("date") or "")

    mine_t, mine_f = set(), set()
    if user and user.get("user_id") != PUBLIC_USER_ID:
        mine_t = {r["team_id"] for r in
                  await db.tracked_teams.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)}
        mine_f = {r["team_id"] for r in
                  await db.favourite_teams.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)}

    suggestions, watched = [], {}
    for tid, t in by_id.items():
        fxs = upcoming.get(tid) or []
        if not fxs or len(_real_sorted(t)) < 10:
            continue
        o = _team_outlook(t, fxs, by_id, league_avg)
        o["league_name"] = leagues.get(t["league_id"], "")
        if tid in mine_t or tid in mine_f:
            o["flag"] = _outlook_flag(o)
            o["list"] = "tracking" if tid in mine_t else "favourites"
            watched[tid] = o
        elif o["schedule_label"] == "soft" and _in_form(o):
            suggestions.append(o)
    # Softest run first, then the hotter side: the two things the suggestion rests on.
    suggestions.sort(key=lambda o: (-(o["schedule"] or 0), -(o["form_delta"] or 0)))
    return {"within_days": within_days, "suggestions": suggestions[:limit], "watched": watched,
            "thresholds": {"soft": SOFT_RATIO, "tough": TOUGH_RATIO,
                           "fixtures": OUTLOOK_FIXTURES, "min_games": OUTLOOK_MIN_GAMES}}


# How far ahead "my teams" looks, and how many games each side brings. Wider than
# OUTLOOK_FIXTURES because this is the screen somebody plans a weekend from, not a
# should-I-track prompt: four games is the run a follower expects to see, which is what
# the favourites list has always shown.
MY_TEAMS_FIXTURES = 4
MY_TEAMS_DAYS = 21

# Sorts, each named for the question it answers rather than the field it reads.
MY_TEAMS_SORTS = ("form", "run", "schedule", "next", "average")


def _my_teams_sort_key(o: dict, sort: str):
    """Rank one team's outlook. Descending for everything except `next`.

    EVERY KEY ENDS WITH A TIE-BREAK ON form_delta AND THEN THE NAME, so the order is
    stable: without it a list of teams all on the same run reshuffles between requests
    and the thing you were about to tap moves.
    """
    delta = o.get("form_delta")
    delta = delta if isinstance(delta, (int, float)) else -99.0
    name = str(o.get("name") or "")
    if sort == "next":
        # Ascending on kick-off, so the soonest game is first. The sort below reverses,
        # so this is negated to come back out the right way round.
        nxt = (o.get("next") or [{}])[0].get("date") or "9999"
        return (-_date_rank(nxt), delta, name)
    if sort == "run":
        return (o.get("run") or 0, delta, name)
    if sort == "schedule":
        # Softest run of opponents first: a high ratio means they concede more corners
        # than their division does.
        return (o.get("schedule") or 0, delta, name)
    if sort == "average":
        return (o.get("l5") or 0, delta, name)
    return (delta, o.get("run") or 0, name)


def _date_rank(iso: str) -> float:
    """An ISO date as a sortable number, and a huge one when it cannot be read — so an
    unreadable date sorts last instead of raising mid-sort."""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except Exception:
        return 9e18
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


# ----------------------------- The month ahead -----------------------------
#
# WHAT THIS ANSWERS THAT NO OTHER SCREEN DOES. Every board here looks forward in DAYS —
# three, seven, at most thirty — and answers "what is worth backing soon". None of them
# answers "when do my teams actually play", which is a question about a month and about
# six particular sides, not about a window and every side in the database.
#
# THE HONEST PART IS THE HORIZON, and it is the whole reason this is not a frontend-only
# feature. The sync stores the fixtures a provider has published, and that is not a clean
# month for every league: some are listed to the end of the season, some only a round or
# two out. A grid that drew an empty square for both "nobody plays that day" and "we have
# not been told yet" would be inventing a free weekend. So the endpoint reports where the
# data actually stops and the grid greys out everything past it.
#
# AND THE DAY IS THE UK DAY. Fixtures are stored in UTC and a 23:00Z kick-off in summer is
# half past midnight the NEXT day in London. Grouping on the raw ISO prefix would file it
# under the wrong square — the same bug shareText.postDate carries a note about, one unit
# up. Grouped here rather than in the browser so the per-day COUNTS and the squares cannot
# disagree about which day a game belongs to.

CALENDAR_TZ = ZoneInfo("Europe/London")
#: The last day holding at least this many fixtures is where the data is said to stop. A
#: single far-future friendly would otherwise push the horizon a month past anything
#: usable, which is the same lie as having no horizon at all.
CALENDAR_HORIZON_MIN = 3
#: How many months either side of today may be asked for. The sync keeps played fixtures
#: for PLAYED_KEEP_DAYS and upcoming ones as far as the provider lists them; beyond this
#: there is nothing to draw in either direction.
CALENDAR_MONTHS_BACK = 2
CALENDAR_MONTHS_AHEAD = 3
#: How many of the month's sides to offer for following. Every league in a full month runs
#: to several hundred, and the point of the list is to put a star within reach, not to be
#: a directory — the page filters it by typing.
CALENDAR_PLAYING_MAX = 300


def _month_bounds(month: str):
    """'2026-11' -> (first day, last day) as dates. Raises ValueError on anything else."""
    year, mon = month.split("-")
    y, m = int(year), int(mon)
    if not 1 <= m <= 12:
        raise ValueError("month must be 1-12")
    first = date(y, m, 1)
    last = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
    return first, last


def local_day(iso: Optional[str]) -> Optional[str]:
    """The UK calendar day a kick-off belongs to, as 'YYYY-MM-DD'.

    NOT THE FIRST TEN CHARACTERS OF THE TIMESTAMP. A 23:00Z game in summer is 00:30 the
    following day in London, and filing it under the UTC date puts it in the wrong square
    — on the wrong side of a weekend, for a reader deciding which day to be free.
    """
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(CALENDAR_TZ).date().isoformat()


def data_horizon(days: Dict[str, int], min_fixtures: int = CALENDAR_HORIZON_MIN) -> Optional[str]:
    """The last day the fixture list can be trusted to be complete, by count.

    Walks BACK from the furthest day stored and stops at the first one carrying a real
    card. Everything past that is days the provider has not published yet, and a grid that
    did not say so would show an empty Saturday in three weeks as a free weekend.
    """
    for day in sorted(days, reverse=True):
        if days[day] >= min_fixtures:
            return day
    return None


@api_router.get("/calendar")
async def calendar(month: Optional[str] = None, source: str = "all",
                   league_id: Optional[str] = None,
                   user: dict = Depends(require_user)):
    """A month of fixtures, with the games your teams are in picked out.

    MEMBERS ARE NOT REQUIRED AND THAT IS DELIBERATE. This carries no line, no price and no
    projection — it is a fixture list and a list of which of them involve a side you
    follow, both of which are facts about the schedule rather than the product. What it is
    FOR is deciding which evenings to be free, and a wall in front of that sells nothing.
    `require_user` only because "my teams" needs to know whose.
    """
    today = datetime.now(timezone.utc).astimezone(CALENDAR_TZ).date()
    month = month or today.strftime("%Y-%m")
    try:
        first, last = _month_bounds(month)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400,
                            detail=f"month must look like 2026-11, got {month!r}")
    # Bounded so a crawler cannot walk the database a month at a time.
    span = (first.year - today.year) * 12 + (first.month - today.month)
    if not -CALENDAR_MONTHS_BACK <= span <= CALENDAR_MONTHS_AHEAD:
        raise HTTPException(
            status_code=400,
            detail=f"{month} is outside the {CALENDAR_MONTHS_BACK} months back and "
                   f"{CALENDAR_MONTHS_AHEAD} ahead this holds fixtures for")

    source = source if source in ("all", "favourites", "tracking", "saved") else "all"
    fav_ids = {r["team_id"] for r in await db.favourite_teams.find(
        {"user_id": user["user_id"]}, {"_id": 0}).to_list(500)}
    trk_ids = {r["team_id"] for r in await db.tracked_teams.find(
        {"user_id": user["user_id"]}, {"_id": 0}).to_list(500)}
    # A team on both lists counts once, as a favourite — the same rule /my-teams applies,
    # so a side cannot appear twice on one square.
    wanted = {tid: "favourites" for tid in fav_ids}
    for tid in trk_ids:
        wanted.setdefault(tid, "tracking")
    if source != "all":
        # "saved" is not a team list, so this empties `wanted` by itself and the month
        # comes back carrying nothing but the games that were starred.
        wanted = {tid: lst for tid, lst in wanted.items() if lst == source}

    # A SAVED GAME IS ONE OF YOURS TOO, and leaving it out is why this page could look
    # broken to somebody who had been using the site for weeks.
    #
    # There are two stars. StarButton saves a FIXTURE into db.favourites — the one on a
    # game, the one the Saved page lists. TeamStar follows a TEAM into favourite_teams.
    # They are different stores and nothing on either control says so, so a reader who
    # had saved thirty games and followed no teams got an empty grid and a note telling
    # them they followed nobody. True, and no use at all: they had told us exactly which
    # games they cared about and the calendar ignored every one.
    saved_ids = set()
    if source in ("all", "saved"):
        saved_ids = {r["fixture_id"] for r in await db.favourites.find(
            {"user_id": user["user_id"]}, {"_id": 0, "fixture_id": 1}).to_list(2000)}

    q: Dict[str, object] = {}
    if league_id and league_id != "all":
        q["league_id"] = league_id
    fixtures = await db.fixtures.find(q, {"_id": 0}).to_list(40000)

    leagues = {l["league_id"]: l.get("name", "") for l in
               await db.leagues.find({}, {"_id": 0}).to_list(200)}
    team_ids = {tid for tid in wanted}
    teams = {t["team_id"]: t for t in await db.teams.find(
        {"team_id": {"$in": list(team_ids)}}, {"_id": 0}).to_list(2000)} if team_ids else {}

    # EVERY stored day, for the horizon — not just this month's. The question "has the
    # provider published past here" is about the whole fixture list, and asking it of one
    # month would answer "no" every time the month happens to be the last one.
    per_day: Dict[str, int] = {}
    days: Dict[str, dict] = {}
    #: Every side playing this month that you do NOT already follow, so the page can offer
    #: them rather than sending you elsewhere to find the star. Built from the fixtures
    #: already in hand — no second query, and the list is exactly the teams for which this
    #: month would actually change if you followed them.
    playing: Dict[str, dict] = {}
    lo, hi = first.isoformat(), last.isoformat()

    for fx in fixtures:
        day = local_day(fx.get("date"))
        if not day:
            continue
        per_day[day] = per_day.get(day, 0) + 1
        if not (lo <= day <= hi):
            continue
        slot = days.setdefault(day, {"date": day, "fixtures": 0, "leagues": set(),
                                     "mine": []})
        slot["fixtures"] += 1
        if fx.get("league_id"):
            slot["leagues"].add(fx["league_id"])
        for side, tid in (("home", fx.get("home_team_id")), ("away", fx.get("away_team_id"))):
            if tid in wanted:
                slot["mine"].append({
                    "fixture_id": fx.get("fixture_id"),
                    "team_id": tid,
                    "team": (teams.get(tid) or {}).get("name") or "",
                    "side": side,
                    "list": wanted[tid],
                    "home_name": fx.get("home_name"), "away_name": fx.get("away_name"),
                    "opponent": fx.get("away_name") if side == "home" else fx.get("home_name"),
                    "league_id": fx.get("league_id"),
                    "league_name": leagues.get(fx.get("league_id"), ""),
                    "kickoff": fx.get("date"),
                    "round": fx.get("round"),
                })
                # ONE ROW PER TEAM, not per fixture: when two sides you follow play each
                # other the square should say so twice, once from each of their points of
                # view, because that is how it reads on the page — "Vila Nova (vs
                # Fortaleza)" and "Fortaleza (vs Vila Nova)" are both true.

        # The saved game, but ONLY where neither side is already on the square. A game you
        # saved whose home team you also follow is one game, and counting it twice would
        # inflate every total under the grid — the counts are the thing a reader checks
        # this page for.
        if fx.get("fixture_id") in saved_ids and not any(
                m["fixture_id"] == fx.get("fixture_id") for m in slot["mine"]):
            slot["mine"].append({
                "fixture_id": fx.get("fixture_id"),
                # NO team_id AND NO side, because a saved game is not held from any
                # side's point of view — it is the fixture that was starred. The page
                # reads `list` to decide that, rather than inferring it from a blank name.
                "team_id": None, "team": "", "side": None, "list": "saved",
                "home_name": fx.get("home_name"), "away_name": fx.get("away_name"),
                "opponent": None,
                "league_id": fx.get("league_id"),
                "league_name": leagues.get(fx.get("league_id"), ""),
                "kickoff": fx.get("date"),
                "round": fx.get("round"),
            })

        for tid, name in ((fx.get("home_team_id"), fx.get("home_name")),
                          (fx.get("away_team_id"), fx.get("away_name"))):
            if tid and tid not in wanted:
                row = playing.setdefault(tid, {"team_id": tid, "name": name or "",
                                               "league_id": fx.get("league_id"),
                                               "league_name": leagues.get(fx.get("league_id"), ""),
                                               "games": 0})
                row["games"] += 1

    out = []
    day = first
    while day <= last:
        key = day.isoformat()
        slot = days.get(key)
        if slot:
            slot["mine"].sort(key=lambda m: (m.get("kickoff") or "", m.get("team") or ""))
            out.append({**slot, "leagues": len(slot["leagues"])})
        else:
            out.append({"date": key, "fixtures": 0, "leagues": 0, "mine": []})
        day += timedelta(days=1)

    horizon = data_horizon(per_day)
    return {
        "month": month,
        "from": first.isoformat(), "to": last.isoformat(),
        "today": today.isoformat(),
        "zone": "Europe/London",
        "days": out,
        # WHERE THE FIXTURE LIST STOPS. Past this the squares are empty because nobody has
        # published them, not because nobody is playing, and the grid has to draw those
        # two states differently or it is inventing free weekends.
        "horizon": horizon,
        "source": source,
        "counts": {"favourites": len(fav_ids), "tracking": len(trk_ids - fav_ids),
                   "saved": len(saved_ids),
                   "mine": sum(len(d["mine"]) for d in out),
                   "fixtures": sum(d["fixtures"] for d in out)},
        # MOST GAMES FIRST, because the side worth following is the one this month would
        # actually show. Capped: a full month across every league is several hundred
        # sides, and the page filters by typing rather than by scrolling.
        "playing": sorted(playing.values(),
                          key=lambda t: (-t["games"], t["name"]))[:CALENDAR_PLAYING_MAX],
        "teams": sorted(
            ({"team_id": tid, "name": (teams.get(tid) or {}).get("name") or "",
              "league_id": (teams.get(tid) or {}).get("league_id"),
              "league_name": leagues.get((teams.get(tid) or {}).get("league_id"), ""),
              "list": lst} for tid, lst in wanted.items()),
            key=lambda t: t["name"]),
        "months_back": CALENDAR_MONTHS_BACK, "months_ahead": CALENDAR_MONTHS_AHEAD,
    }


@api_router.get("/my-teams")
async def my_teams(sort: str = "form", source: str = "all",
                   within_days: int = MY_TEAMS_DAYS,
                   fixtures: int = MY_TEAMS_FIXTURES,
                   user: dict = Depends(require_user)):
    """The teams you follow and the teams you are trialling, ranked, with their next games.

    WHY THE TWO LISTS ARE SHOWN TOGETHER. Favourites and tracking are deliberately
    separate stores — tracking is a trial list, so promoting a team is a decision rather
    than a side effect — but "which of my teams is in the best shape" is a question about
    all of them at once. Keeping them apart in the data and together on one screen is the
    arrangement that serves both. Every row says which list it came from.

    TWO SHAPES OF THE SAME DATA, because they answer different questions:

      `teams`     one row per side, ranked by `sort`. Which of mine is performing best.
      `fixtures`  every one of those sides' next games, flattened and in kick-off order.
                  What is actually coming up, which is the thing a bet gets placed on.

    Both are returned from one request rather than two endpoints: they share the whole
    computation, and a page that can switch between them instantly is the point.

    THE PRICE AND THE PROBABILITY COME FROM _streak_projection — the same function the
    streak board prices with, at the team's own usual line. So a number here and a number
    there cannot disagree, and `ev` is only present where a real price is stored to
    measure against. A fixture with no stored price carries the model's side and says
    nothing about value, which is the honest half of the answer rather than a blank row.
    """
    sort = sort if sort in MY_TEAMS_SORTS else "form"
    source = source if source in ("all", "favourites", "tracking") else "all"
    within_days = max(1, min(within_days, 60))
    fixtures = max(1, min(fixtures, 10))

    fav_ids = {r["team_id"] for r in await db.favourite_teams.find(
        {"user_id": user["user_id"]}, {"_id": 0}).to_list(500)}
    trk_ids = {r["team_id"] for r in await db.tracked_teams.find(
        {"user_id": user["user_id"]}, {"_id": 0}).to_list(500)}
    # A TEAM ON BOTH LISTS COUNTS AS A FAVOURITE. The promote endpoint untracks as it
    # follows, so this should not happen — but if it ever does, showing the side twice
    # would double it in every count and in the fixture list.
    wanted = {tid: "favourites" for tid in fav_ids}
    for tid in trk_ids:
        wanted.setdefault(tid, "tracking")
    if source != "all":
        wanted = {tid: lst for tid, lst in wanted.items() if lst == source}
    counts = {"favourites": len(fav_ids), "tracking": len(trk_ids - fav_ids)}
    if not wanted:
        return {"teams": [], "fixtures": [], "sort": sort, "source": source,
                "within_days": within_days, "counts": counts}

    all_teams = await db.teams.find({}, {"_id": 0}).to_list(5000)
    by_id = {t["team_id"]: t for t in all_teams}
    leagues = {l["league_id"]: l.get("name", "") for l in
               await db.leagues.find({}, {"_id": 0}).to_list(200)}
    per_league = {}
    for t in all_teams:
        per_league.setdefault(t["league_id"], []).extend(
            m["corners_for"] for m in _real_sorted(t))
    league_avg = {lid: sum(v) / len(v) for lid, v in per_league.items() if v}
    ls_map, bl_map = _league_shots_map(all_teams), _league_blocked_map(all_teams)

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=within_days)
    ahead = {}
    for fx in await db.fixtures.find(
            {"$or": [{"home_team_id": {"$in": list(wanted)}},
                     {"away_team_id": {"$in": list(wanted)}}]}, {"_id": 0}).to_list(20000):
        try:
            dt = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if not (now <= dt <= horizon):
            continue
        for tid in (fx.get("home_team_id"), fx.get("away_team_id")):
            if tid in wanted:
                ahead.setdefault(tid, []).append(fx)
    for v in ahead.values():
        v.sort(key=lambda f: f.get("date") or "")

    # Prices for every fixture in view, both stores merged with a hand-typed price winning.
    fx_ids = list({fx["fixture_id"] for v in ahead.values() for fx in v[:fixtures]})
    priced = await _odds_for_many(fx_ids)

    rows, flat = [], []
    for tid, which in wanted.items():
        t = by_id.get(tid)
        if not t:
            # A follow pointing at a team that has stopped syncing. Reported rather than
            # dropped, so a list that has gone quiet is visible instead of looking empty.
            rows.append({"team_id": tid, "list": which, "name": None, "missing": True,
                         "next": []})
            continue
        fxs = ahead.get(tid) or []
        o = _team_outlook(t, fxs, by_id, league_avg)
        o["list"] = which
        o["league_name"] = leagues.get(t["league_id"], "")
        o["next"] = o["next"][:fixtures]
        # OUTLOOK_FIXTURES caps _team_outlook's own list at three; this screen wants four,
        # so the extra games are rated here with the same helper rather than a second rule.
        if len(o["next"]) < min(fixtures, len(fxs)):
            o["next"] = []
            for fx in fxs[:fixtures]:
                is_home = fx["home_team_id"] == tid
                opp = by_id.get(fx["away_team_id"] if is_home else fx["home_team_id"])
                conc, n = _conceded_at(opp, home=not is_home) if opp else (None, 0)
                lg = league_avg.get(fx.get("league_id") or t.get("league_id"))
                ratio = round(conc / lg, 2) if (conc is not None and lg) else None
                o["next"].append({
                    "fixture_id": fx.get("fixture_id"), "date": fx.get("date"),
                    "opponent": fx["away_name"] if is_home else fx["home_name"],
                    "is_home": is_home,
                    "opp_conceded": round(conc, 2) if conc is not None else None,
                    "opp_games": n, "league_avg": round(lg, 2) if lg else None,
                    "ratio": ratio, "label": _schedule_label(ratio)})

        for g in o["next"]:
            fx = next((f for f in fxs if f["fixture_id"] == g["fixture_id"]), None)
            proj = None
            if fx is not None and o.get("line"):
                opp_id = fx["away_team_id"] if g["is_home"] else fx["home_team_id"]
                row = priced.get(g["fixture_id"]) or {}
                proj = _streak_projection(
                    t, by_id.get(opp_id),
                    "home" if g["is_home"] else "away",
                    "away" if g["is_home"] else "home",
                    o["line"], "over", "team",
                    ls_map.get(t["league_id"], REF_SHOTS), row.get("odds") or {},
                    bl_map.get(t["league_id"], 0.0))
                if proj is not None:
                    proj["odds_source"] = row.get("source")
            g["line"] = o.get("line")
            g["projection"] = proj
            flat.append({**g, "team_id": tid, "team": o.get("name"),
                         "league_name": o.get("league_name"), "list": which,
                         "form_delta": o.get("form_delta"), "run": o.get("run"),
                         "l5": o.get("l5"), "l20": o.get("l20")})
        rows.append(o)

    live = [r for r in rows if not r.get("missing")]
    live.sort(key=lambda o: _my_teams_sort_key(o, sort), reverse=True)
    # Missing follows go last: they are a maintenance note, not a ranking.
    rows = live + [r for r in rows if r.get("missing")]
    flat.sort(key=lambda g: _date_rank(g.get("date") or ""))
    return {"teams": rows, "fixtures": flat, "sort": sort, "source": source,
            "within_days": within_days, "counts": counts,
            "thresholds": {"soft": SOFT_RATIO, "tough": TOUGH_RATIO}}


@api_router.get("/tracking/teams")
async def list_tracked_teams(user: dict = Depends(require_user)):
    """Just the ids and when each was tracked — enough for the eye icons. The form graph
    comes from /team-form?source=tracking."""
    rows = await db.tracked_teams.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)
    return {"teams": [{"team_id": r["team_id"], "tracked_at": r.get("created_at")} for r in rows]}


@api_router.post("/tracking/teams/{team_id}")
async def add_tracked_team(team_id: str, user: dict = Depends(require_user)):
    """Keep an eye on a side without following it. Idempotent, like the bell."""
    if not await db.teams.find_one({"team_id": team_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="No such team")
    await db.tracked_teams.update_one(
        {"user_id": user["user_id"], "team_id": team_id},
        {"$setOnInsert": {"user_id": user["user_id"], "team_id": team_id,
                          "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"team_id": team_id, "tracked": True}


@api_router.delete("/tracking/teams/{team_id}")
async def remove_tracked_team(team_id: str, user: dict = Depends(require_user)):
    await db.tracked_teams.delete_one({"user_id": user["user_id"], "team_id": team_id})
    return {"team_id": team_id, "tracked": False}


@api_router.post("/tracking/teams/{team_id}/promote")
async def promote_tracked_team(team_id: str, user: dict = Depends(require_user)):
    """It has proven itself: follow it, and take it off the trial list, in one step."""
    await add_favourite_team(team_id, user)
    await db.tracked_teams.delete_one({"user_id": user["user_id"], "team_id": team_id})
    return {"team_id": team_id, "starred": True, "tracked": False}


@api_router.get("/favourites/teams")
async def list_favourite_teams(user: dict = Depends(require_user), within_days: int = 30):
    """Followed teams with their upcoming fixtures — the point of following one.

    Returns the NEXT FEW games per team rather than just the next one. Someone following
    a side wants to see the run coming up, which is the whole difference between this and
    starring a single fixture; answering with one game would just be a slower way of
    doing what the fixture star already does.

    A team that stops syncing leaves a star pointing at nothing. Those come back with an
    empty fixture list rather than being dropped, so a follow that has gone quiet is
    visible instead of looking like it was never saved."""
    favs = await db.favourite_teams.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)
    if not favs:
        return {"teams": [], "missing": 0}
    ids = [f["team_id"] for f in favs]
    teams = {t["team_id"]: t for t in
             await db.teams.find({"team_id": {"$in": ids}}, {"_id": 0}).to_list(500)}
    leagues = {l["league_id"]: l["name"] for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=max(1, min(within_days, 120)))
    fixtures = await db.fixtures.find(
        {"$or": [{"home_team_id": {"$in": ids}}, {"away_team_id": {"$in": ids}}]},
        {"_id": 0}).to_list(5000)

    upcoming = {tid: [] for tid in ids}
    for fx in fixtures:
        try:
            dt = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < now or dt > horizon:
            continue
        for tid, opp, is_home in ((fx["home_team_id"], fx["away_name"], True),
                                  (fx["away_team_id"], fx["home_name"], False)):
            if tid in upcoming:
                upcoming[tid].append({"fixture_id": fx["fixture_id"], "date": fx["date"],
                                      "round": fx.get("round"), "opponent": opp,
                                      "is_home": is_home, "league_id": fx["league_id"]})
    for v in upcoming.values():
        v.sort(key=lambda f: f["date"])

    starred_at = {f["team_id"]: f.get("created_at") for f in favs}
    out = []
    for tid in ids:
        t = teams.get(tid)
        if not t:
            continue
        out.append({"team_id": tid, "name": t["name"], "league_id": t["league_id"],
                    "league_name": leagues.get(t["league_id"], ""),
                    "starred_at": starred_at.get(tid),
                    "real_samples": t.get("real_samples", 0),
                    "form": _favourite_team_form(t),
                    "fixtures": upcoming.get(tid, [])})
    # Teams with a game soonest first; those with nothing scheduled fall to the bottom
    # rather than being hidden, because "no fixture found" is information too.
    out.sort(key=lambda r: (r["fixtures"][0]["date"] if r["fixtures"] else "9999"))
    return {"teams": out, "missing": len(favs) - len(out), "within_days": within_days}


#: How far ahead a team page looks. A month covers the run a reader is deciding about and
#: keeps a side in a cup competition from filling the list with one-off ties months away.
TEAM_PAGE_DAYS = 45

#: Past games shown on a team page. The same 20 the form graph uses, so the two agree.
TEAM_PAGE_PAST = FAVOURITE_FORM_GAMES


def _upcoming_for_team(rows, team_id, now, horizon):
    """This side's fixtures inside the window, soonest first, each with its opponent.

    A fixture whose date will not parse is DROPPED rather than defaulted to now: a row
    with no usable kick-off placed at the top of "next up" is the worst possible answer,
    because it reads as the most imminent game.

    A stored date with no timezone is read as UTC, which is what sync writes; treating it
    as local would move every kick-off by the container's offset and silently drop the
    games either side of the window's edges.
    """
    out = []
    for fx in rows or []:
        try:
            dt = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < now or dt > horizon:
            continue
        is_home = fx.get("home_team_id") == team_id
        out.append({
            "fixture_id": fx.get("fixture_id"), "date": fx.get("date"),
            "round": fx.get("round"), "is_home": is_home,
            "opponent": (fx.get("away_name") if is_home else fx.get("home_name")) or "",
            # The OPPONENT'S id as well as their name, so the next page is one tap away
            # and the reader can walk a run of fixtures without going back to a board.
            "opponent_id": fx.get("away_team_id") if is_home else fx.get("home_team_id"),
            "league_id": fx.get("league_id"),
        })
    out.sort(key=lambda f: str(f["date"] or ""))
    return out


@api_router.get("/team/{team_id}")
async def team_page(team_id: str, within_days: int = TEAM_PAGE_DAYS,
                    user: dict = Depends(get_current_user)):
    """One side on its own: its venue splits, its last games, and what is coming up.

    WHY THIS EXISTS. Every board on this site names two teams and links to the fixture
    between them, so the only way to ask "what else has this side got on" was to go back
    to a list and search for them. A team name is the most clicked-looking text on the
    page and it went nowhere.

    NO GATE BEYOND WHAT THE FIXTURE PAGE ALREADY SHOWS. The splits and the per-game
    corner counts are the same numbers `/fixtures/{id}` serves to everyone; there are no
    prices here at all, so there is nothing to blur. A price belongs to a fixture and a
    bookmaker, not to a team.

    UPCOMING FIXTURES ARE THE POINT, so a side with none comes back with an empty list
    and a reason rather than a 404 — a team between seasons, or one whose league has
    stopped syncing, is a different thing from a team that does not exist, and collapsing
    the two is how "no such team" ends up on screen for a side the reader was just
    looking at.
    """
    team = await db.teams.find_one({"team_id": team_id}, {"_id": 0})
    if not team:
        raise HTTPException(status_code=404, detail="No such team")

    league = await db.leagues.find_one({"league_id": team.get("league_id")}, {"_id": 0}) or {}
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=max(1, min(within_days, 120)))
    rows = await db.fixtures.find(
        {"$or": [{"home_team_id": team_id}, {"away_team_id": team_id}]},
        {"_id": 0}).to_list(500)

    upcoming = _upcoming_for_team(rows, team_id, now, horizon)

    return {
        "team_id": team_id,
        "name": team.get("name", ""),
        "league_id": team.get("league_id"),
        "league_name": league.get("name", ""),
        "current_season": league.get("season"),
        "league_avg_corners": league.get("avg_corners"),
        "real_samples": team.get("real_samples", 0),
        # Same three venues and four windows the fixture page shows, from the same helper,
        # so a number here can be checked against a number there.
        "splits": {sp: {str(w): team_split(_src(team), sp, w) for w in [3, 5, 10, 0]}
                   for sp in ["home", "away", "overall"]},
        "form": _favourite_team_form(team, TEAM_PAGE_PAST),
        "fixtures": upcoming,
        "within_days": within_days,
    }


#: How far ahead a league page looks. A fortnight is the next round or two in most
#: competitions, which is what "what is on in this league" means to a reader. A season's
#: worth of fixtures is a different page and nobody has asked for one.
LEAGUE_PAGE_DAYS = 14


def _upcoming_in_league(rows, now, horizon):
    """Every fixture in the window, soonest first, with BOTH sides named.

    This is the league's view of the same rows `_upcoming_for_team` reads, and it cannot
    share that helper: a team page says "v Brighton" because it already knows whose page
    it is, and a league page has no such side, so each row has to carry both names and
    both ids.

    A fixture whose date will not parse is DROPPED for the reason given over there: a row
    with no usable kick-off sorts to the top of a list headed "next up" and so reads as
    the most imminent game in the competition.
    """
    out = []
    for fx in rows or []:
        try:
            dt = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < now or dt > horizon:
            continue
        out.append({
            "fixture_id": fx.get("fixture_id"),
            "date": fx.get("date"),
            "round": fx.get("round"),
            "home_name": fx.get("home_name") or "",
            "away_name": fx.get("away_name") or "",
            # Both team ids, so a reader can walk league -> fixture -> team -> league
            # without going back through a board to find the side they just read about.
            "home_team_id": fx.get("home_team_id"),
            "away_team_id": fx.get("away_team_id"),
        })
    out.sort(key=lambda f: str(f["date"] or ""))
    return out


@api_router.get("/league/{league_id}")
async def league_page(league_id: str, within_days: int = LEAGUE_PAGE_DAYS,
                      user: dict = Depends(get_current_user)):
    """One competition on its own: its corner level, its sides ranked, and what is next.

    WHY THIS EXISTS, and it is the same gap the team page filled. Every board and every
    fixture header on this site names a league and a country, and that text went nowhere
    — so "what else is on in the Eerste Divisie" meant going back to a list and filtering
    it. The league name sits beside the team names, which ARE links, which makes it read
    as the one broken link on the page.

    NOT /leagues/{id}/fixtures, WHICH ALREADY EXISTS. That endpoint prices every fixture
    through `get_fixture_model`, and one fixture takes seconds on this container — a
    twenty-game round would time the page out before it drew anything. A league page is a
    place to START from, so it answers from stored documents only: no model, no odds, no
    EV. The prices are one tap away on each fixture's own page, which is where a price
    belongs anyway, because it belongs to a bookmaker and a market rather than a league.

    THE TABLE IS SEASON-TO-DATE, not a window. A league page is the wider view by
    definition — the fixture page and the team page both carry the last 3/5/10 — so
    narrowing it here would give the reader a third slightly different version of a
    number they have already seen twice. Home and away come along because the rank is on
    the overall figure and a side can be a different team at each venue.

    NAME AND COUNTRY COME FROM THE METADATA, not the stored document, for the reason
    spelled out in `/leagues`: a league doc is only rewritten when that league next
    syncs, so a freshly added competition would render with an empty country for hours.
    The collection is a cache of the metadata here, not the source of truth.

    A COMPETITION IN THE METADATA BUT NOT YET SYNCED IS NOT A 404. It has a name and a
    country and no games, which is a real thing to show; collapsing it into "no such
    league" is how a reader gets told a competition does not exist while they are reading
    its name on the page they came from.
    """
    league = await db.leagues.find_one({"league_id": league_id}, {"_id": 0})
    meta = LEAGUE_META.get(league_id) or {}
    if not league and not meta:
        raise HTTPException(status_code=404, detail="No such league")
    league = league or {}

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=max(1, min(within_days, 120)))
    teams, rows = await asyncio.gather(
        db.teams.find({"league_id": league_id}, {"_id": 0}).to_list(200),
        db.fixtures.find({"league_id": league_id}, {"_id": 0}).to_list(500),
    )

    table = []
    for t in teams:
        src = _src(t)
        overall = team_split(src, "overall", 0)
        table.append({
            "team_id": t.get("team_id"),
            "name": t.get("name", ""),
            "played": overall["played"],
            "for_avg": overall["for_avg"],
            "against_avg": overall["against_avg"],
            "total_avg": overall["total_avg"],
            "home": team_split(src, "home", 0),
            "away": team_split(src, "away", 0),
            "real_samples": t.get("real_samples", 0),
        })
    # Corners won, most first, and the NAME breaks the tie rather than the collection's
    # order: two sides on the same average would otherwise swap places between requests.
    table.sort(key=lambda r: (-(r["for_avg"] or 0), r["name"]))

    return {
        "league_id": league_id,
        "name": meta.get("name") or league.get("name") or league_id,
        "country": meta.get("country") or league.get("country", ""),
        "tier": meta.get("tier"),
        "is_cup": cups.is_cup(league_id),
        "season": league.get("season"),
        "avg_corners": league.get("avg_corners"),
        "avg_shots": league.get("avg_shots"),
        "teams": table,
        "fixtures": _upcoming_in_league(rows, now, horizon),
        "within_days": within_days,
    }


@api_router.post("/favourites/teams/{team_id}")
async def add_favourite_team(team_id: str, user: dict = Depends(require_user)):
    """Idempotent — following twice is a double tap, not an error."""
    if not await db.teams.find_one({"team_id": team_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="No such team")
    await db.favourite_teams.update_one(
        {"user_id": user["user_id"], "team_id": team_id},
        {"$setOnInsert": {"user_id": user["user_id"], "team_id": team_id,
                          "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"team_id": team_id, "starred": True}


@api_router.delete("/favourites/teams/{team_id}")
async def remove_favourite_team(team_id: str, user: dict = Depends(require_user)):
    """Also idempotent: unfollowing something already gone is a success."""
    await db.favourite_teams.delete_one({"user_id": user["user_id"], "team_id": team_id})
    return {"team_id": team_id, "starred": False}


@api_router.get("/auth/me")
async def whoami(user: dict = Depends(get_current_user)):
    """Who the current token belongs to, or null when signed out — not a 401, because
    being signed out is the ordinary state on a public site, not an error."""
    if user.get("user_id") == PUBLIC_USER_ID:
        return {"user": None}
    return {"user": _public_user(user)}


# ----------------------------- App Routes -----------------------------

def _csv_response(rows: List[dict], filename: str):
    """Rows of dicts -> a CSV download, with the header taken from the widest row.

    THE HEADER COMES FROM THE UNION, not from rows[0]. DictWriter is given one row's keys
    everywhere else in this file, which is right only while every row has the same shape —
    and the projections export does not: a match-total row carries the total ladder and a
    team row carries the team ladder. Keyed off the first row, every column the first row
    happened not to have would be silently dropped by `extrasaction="ignore"`, and the
    file would look complete.
    """
    import csv as _csv
    import io as _io
    from fastapi.responses import PlainTextResponse
    if not rows:
        return PlainTextResponse("no rows\n", media_type="text/csv")
    cols: List[str] = []
    seen = set()
    for r in rows:
        for k in r:
            if k not in seen:
                seen.add(k)
                cols.append(k)
    buf = _io.StringIO()
    w = _csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return PlainTextResponse(
        buf.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@api_router.get("/export/projections.csv")
async def export_projections_csv(days: int = 7, league_id: Optional[str] = None,
                                 user: dict = Depends(get_current_user)):
    """Every upcoming fixture's projected corners, priced at every line, as a spreadsheet.

    WHAT WAS MISSING. /export/csv?type=fixtures has been on the site all along and carries
    the three lambdas and nothing else, so working out an EV from it meant rebuilding the
    whole ladder by hand in the sheet — which is both the work this model exists to do and
    the step where a hand-built sheet stops agreeing with the site. /tools/sheet.csv does
    price the ladder, but it is token-gated, team-lines only, and predates the price feed.

    THE NUMBERS COME FROM fixture_model_from, THE SAME CALL THE FIXTURE PAGE MAKES. Not
    from a re-derivation with nb_ge: two implementations of a ladder eventually disagree,
    and a figure in a downloaded sheet that differs from the one on screen for the same
    line is worse than no sheet, because the sheet is the one that gets acted on later.

    ONE ROW PER SUBJECT, THREE PER FIXTURE — the home side's corners, the away side's, and
    the match total. A fixture is not one bet; those are three different claims with
    different ladders, and flattening them into one row is what forces a reader to
    remember which columns belong to whom.

    PRICES AND EV ARE MEMBERS-ONLY, and the model's own numbers are not. That is the line
    the rest of the site already draws: /projections shows every lambda to everyone, and
    /value-board — a ranked list of live prices the model disagrees with — is the finished
    product behind require_member. A CSV carrying book prices and EV is that board in
    another format, so it follows the same rule rather than quietly routing around it.
    """
    days = max(1, min(days, 21))
    member = bool(user.get("member"))
    rows_by_fid = await _fixture_projections(days, league_id)
    if not rows_by_fid:
        return _csv_response([], "corner-model-projections.csv")

    fx_ids = list(rows_by_fid)
    priced = await _odds_for_many(fx_ids)
    base = await _browse_base()
    by_id, leagues = base["by_id"], base["leagues"]
    # THE TEAM IDS, WHICH THE PROJECTION ROWS DO NOT CARRY — they hold names only.
    # Matching on (league_id, name) is what sheet.csv does and it is wrong for a cup tie,
    # where the fixture's league is the competition and neither side belongs to it. One
    # query for the ids avoids guessing, and avoids the name-collision trap entirely:
    # "Athletic Club" exists in both La Liga and Série B.
    sides = {f["fixture_id"]: f for f in await db.fixtures.find(
        {"fixture_id": {"$in": fx_ids}},
        {"_id": 0, "fixture_id": 1, "home_team_id": 1, "away_team_id": 1}).to_list(5000)}

    out: List[dict] = []
    for fid, fx in rows_by_fid.items():
        ids = sides.get(fid) or {}
        home = by_id.get(ids.get("home_team_id")) or {}
        away = by_id.get(ids.get("away_team_id")) or {}
        if not home or not away:
            continue
        lg = leagues.get(fx.get("league_id")) or {}
        row = priced.get(fid) or {}
        model = fixture_model_from(home, away, lg, row.get("odds") or {},
                                   away_league=leagues.get(away.get("league_id")))
        conf = model.get("confidence") or {}
        for group, subject, opponent in (
                ("home", fx.get("home"), fx.get("away")),
                ("away", fx.get("away"), fx.get("home")),
                ("total", f"{fx.get('home')} v {fx.get('away')}", "")):
            base_row = {
                "kickoff": (fx.get("date") or "")[:16],
                "league": fx.get("league_name"),
                "fixture_id": fid,
                "home": fx.get("home"), "away": fx.get("away"),
                "subject": group,
                "team": subject, "opponent": opponent,
                "lambda": model["lambdas"].get(group),
                "lambda_total": model["lambdas"].get("total"),
                "league_avg_total": fx.get("league_avg_total"),
                "corner_edge": fx.get("corner_edge"),
                "home_games": fx.get("home_games"), "away_games": fx.get("away_games"),
                "confidence": conf.get("score"), "confidence_label": conf.get("label"),
                "is_cup": fx.get("is_cup"), "cross_league": fx.get("cross_league"),
            }
            if member:
                # Where the price on this fixture came from, carried so a reader can
                # refuse to act on an EV computed against a number the model effectively
                # wrote itself — the seeders generate fair_odds * uniform(0.90, 1.15).
                base_row["price_source"] = row.get("source")
            for m in model["markets"]:
                if m["group"] != group:
                    continue
                # "Over 4.5" is five or more, and the channel's posts say "5+". The column
                # is named for the bet, not for the stored line, because a reader pricing
                # a 5+ claim against a column headed 4.5 is the error this costs nothing
                # to prevent. See bot_cards.plus_line.
                n = int(m["line"]) + 1
                base_row[f"p{n}plus"] = m["prob"]
                base_row[f"fair{n}plus"] = m["fair_odds"]
                if member:
                    base_row[f"book{n}plus"] = m["book_odds"]
                    base_row[f"ev{n}plus"] = m["ev"]
            out.append(base_row)

    # Biggest projected total first: the question the sheet gets opened to answer.
    out.sort(key=lambda r: (-(r.get("lambda_total") or 0), r.get("kickoff") or ""))
    return _csv_response(out, "corner-model-projections.csv")


def _add_discipline_columns(rows: List[dict]) -> List[dict]:
    """The two columns that are about BEHAVIOUR rather than about the model.

    Both need the whole list, which is why they are added after it is built rather than
    per row, and both come straight out of the October P&L:

    CLAIMS ON ONE FIXTURE. Three or more bets on the same game returned -4.4% over 112
    units while one or two returned +13.0% over 512.5, and 59% of those ladders won or
    lost as a block — so a ladder is one opinion with several stakes, not several bets. A
    row with no fixture resolved counts as 1 rather than 0: it is still one claim, and a
    zero there would read as "no claims on this fixture", which is false of a row that is
    itself a claim on it.

    DAY TOTALS. October finished +48.7 units with 76% of that on 24 October; ex-that-day
    the ROI was +6.5%. Per-day figures are what let a month carried by one afternoon read
    as one afternoon instead of as an edge.

    `day_units` sums only the rows that HAVE units, and most do not — a frozen board entry
    is a claim with no stake behind it. So it is the day's realised P/L over the priced
    rows, and `day_claims` counts everything, priced or not. They are deliberately
    different denominators and the names say which is which.
    """
    per_fixture: Dict[str, int] = {}
    per_day_units: Dict[str, float] = {}
    per_day_claims: Dict[str, int] = {}
    for r in rows:
        if r.get("fixture_id"):
            per_fixture[r["fixture_id"]] = per_fixture.get(r["fixture_id"], 0) + 1
        day = r.get("day") or ""
        per_day_claims[day] = per_day_claims.get(day, 0) + 1
        if isinstance(r.get("units"), (int, float)):
            per_day_units[day] = round(per_day_units.get(day, 0.0) + r["units"], 2)
    for r in rows:
        r["claims_on_fixture"] = per_fixture.get(r.get("fixture_id")) or 1
        r["day_claims"] = per_day_claims.get(r.get("day") or "")
        r["day_units"] = per_day_units.get(r.get("day") or "")
    return rows


@api_router.get("/export/form.csv")
async def export_form_csv(window: int = 5, min_games: int = 5,
                          user: dict = Depends(get_current_user)):
    """Every team, and whether it has actually been reaching each corner line.

    THE QUESTION THIS ANSWERS, which the site could not answer from a page: before
    pricing a 5+ claim, has this side been winning 5+? The data has existed since
    /tools/sheet.csv was written and has only ever been reachable with the tools token,
    so the one view that says "yes, 9 of the last 10, and 4 in a row" was the one view
    nobody could open.

    A RATE AND A RUN AT EVERY LINE, side by side, because they are different claims and
    the difference is the whole point. 9 of 10 with a run of 2 means the miss was the
    second-most-recent game: still good form, no longer a live streak. A sheet that
    printed only the rate would have hidden that, and only the run would have hidden
    the 9/10.

    MEMBERS ONLY, and for the reason /tools/sheet.csv was gated in the first place: these
    are the recent-form numbers the streak screen is built from, and that screen is the
    paid product. The projections export draws the same line — model numbers for
    everyone, the finished article for members.
    """
    if not user.get("member"):
        raise HTTPException(status_code=402,
                            detail="The form sheet is the streak board's own numbers — "
                                   "members only")
    window = max(2, min(window, 20))
    min_games = max(0, min(min_games, 30))
    base = await _browse_base()
    teams = list(base["by_id"].values())
    leagues = {lid: l.get("name", "") for lid, l in base["leagues"].items()}
    return _csv_response(_form_rows(teams, leagues, window, min_games),
                         "corner-model-form.csv")


#: How far back the tracking export reads snapshots. Long, because the whole point of it
#: is the questions that need a season rather than a week — and it reads frozen rows, so
#: a wide window costs a query and not an API call.
TRACKING_WEEKS = 52


@api_router.get("/export/tracking.csv")
async def export_tracking_csv(weeks: int = TRACKING_WEEKS, token: Optional[str] = None,
                              user: dict = Depends(get_current_user)):
    """Every graded claim, with the columns that decide whether this is profitable.

    WHY THIS EXISTS RATHER THAN ANOTHER BOARD. The site can already say what the record is.
    What it cannot say is WHY, and the October P&L is the argument for the difference: it
    finished +48.7 units, 76% of which came on a single day, and ex-that-day the ROI was
    +6.5%. A headline number that one afternoon can carry is not a measurement of an edge.
    Three things in that sheet actually predicted profit and none of them were tracked:

      - CLV. A hundred settled bets cannot separate a 5% edge from noise. The closing
        price is a second opinion on every one of them, win or lose, and it is the only
        evidence available that does not need hundreds of games. `clv` and `closing` here
        are empty for everything bet before the capture existed — that is a fact about
        the past, not a gap to fill in.
      - CLAIMS PER FIXTURE. Three or more bets on one game returned -4.4% over 112 units
        while one or two returned +13.0% over 512.5. `claims_on_fixture` is the column
        that makes that visible; 59% of those ladders won or lost as a block, so they are
        one bet with one outcome and several stakes.
      - CONCENTRATION. `day_units` and `day_claims` are per kick-off day, so a month
        carried by one afternoon reads as one afternoon.

    Everything else here exists to be pivoted: `prob` against `result` is calibration,
    `league` and `line` against `units` is where the model is actually right, and `run`
    against `result` is the one that tests the premise the whole streak board rests on —
    whether a longer run actually lands more often.

    MOST ROWS HAVE NO PRICE, AND THAT IS NOT A BUG TO WORK AROUND. A frozen snapshot entry
    records the claim, not a bet: the boards store `prob` and `fair_odds` and nothing was
    ever staked against them. Only angles posted by hand carry `price` and `stake`, so
    `units`, `clv` and `closing` populate for those and stay empty for the rest. Filling
    them in with a fair price would turn the model's own number into a result, which is
    the one substitution that makes a record meaningless.

    UNPRICED ROWS ARE KEPT, WITH units EMPTY. settlement.pick_profit answers None for a win
    at an unknown price rather than 0, and dropping those rows instead would quietly change
    the denominator of every ROI computed from this file.
    """
    if not _has_tools_token(token) and user.get("user_id") == PUBLIC_USER_ID:
        raise HTTPException(status_code=401, detail="Sign in to see the record")
    weeks = max(1, min(weeks, 400))

    closing = {d["fixture_id"]: d for d in
               await db.odds_closing.find({}, {"_id": 0}).to_list(20000)}

    graded_rows: List[dict] = []
    for key, label, coll_name, _blurb in RESULT_BOARDS:
        snaps = await db[coll_name].find({}, {"_id": 0}).sort("tag", -1).to_list(weeks)
        entries = [e for _, e in one_claim_per_fixture(snaps)]
        if not entries:
            continue
        for g in _grade_entries(entries, await _teams_for(entries)):
            graded_rows.append((key, label, g))

    # Hand-posted angles count too, and only the ones recorded BEFORE kick-off: a rate you
    # can add winners to is not a rate. The flag is already on the document.
    posted = await db.posted_angles.find({}, {"_id": 0}).sort("kickoff", -1).to_list(2000)
    if posted:
        for g in _grade_entries(posted, await _teams_for(posted)):
            if g.get("before_kickoff"):
                graded_rows.append(("posted", "Posted by hand", g))

    # Resolve each claim to its fixture once, so a closing price can be found for it.
    team_ids = [g.get("team_id") for _, _, g in graded_rows if g.get("team_id")]
    fixtures = await db.fixtures.find(
        {"$or": [{"home_team_id": {"$in": team_ids}},
                 {"away_team_id": {"$in": team_ids}}]},
        {"_id": 0, "fixture_id": 1, "date": 1,
         "home_team_id": 1, "away_team_id": 1}).to_list(20000) if team_ids else []
    by_team_day = {}
    for fx in fixtures:
        day = (fx.get("date") or "")[:10]
        for tid in (fx.get("home_team_id"), fx.get("away_team_id")):
            by_team_day.setdefault((tid, day), fx)

    out: List[dict] = []
    for board_key, board_label, g in graded_rows:
        day = (g.get("kickoff") or "")[:10]
        # A frozen entry already knows its fixture; a hand-posted angle does not, so only
        # that half needs resolving by (team, day). Preferring the stored id also keeps a
        # claim attached to the right game when a side plays twice in a week.
        fid = g.get("fixture_id") or (by_team_day.get((g.get("team_id"), day)) or {}).get("fixture_id")
        price, stake = g.get("price"), g.get("stake") or 1.0
        units = None
        if g.get("result") in (WIN, LOSS):
            p = settlement.pick_profit(
                settlement.WON if g["result"] == WIN else settlement.LOST, price)
            units = round(p * float(stake), 2) if p is not None else None

        clv = closing_price = closing_book = None
        key, _why = odds_feed.market_key(g.get("subject"), g.get("is_home"),
                                         g.get("line"), g.get("direction"))
        if key and price and fid:
            doc = closing.get(fid)
            if doc:
                closing_price = (doc.get("odds") or {}).get(key)
                closing_book = (doc.get("books") or {}).get(key)
                clv = odds_feed.clv_percent(price, closing_price)

        out.append({
            "day": day, "kickoff": g.get("kickoff"), "board": board_label,
            "league": g.get("league_id"),
            "team": g.get("name"), "opponent": g.get("opponent"),
            "venue": "home" if g.get("is_home") else
                     "away" if g.get("is_home") is False else "",
            "subject": g.get("subject"), "direction": g.get("direction"),
            "line": g.get("line"),
            # The bet as the channel states it: "5+", not the 4.5 line it is struck on.
            "claim": f"{g.get('line')}+" if g.get("direction") == "over"
                     else f"under {g.get('line')}",
            "prob": g.get("prob"), "fair_odds": g.get("fair_odds"),
            "price": price, "stake": stake,
            "closing": closing_price, "closing_book": closing_book, "clv": clv,
            "result": g.get("result"), "corners": g.get("value"), "units": units,
            # THE EVIDENCE THE CLAIM WAS MADE ON, frozen with it. `run` against `result`
            # tests the premise the streak board rests on; `hits`/`window` is the rate,
            # which is a different claim from a live run — a 4/5 whose most recent game
            # was the miss is a broken streak wearing a good record.
            "run": (g.get("streak") or {}).get("length") or g.get("streak_len"),
            "hits": g.get("hits"), "window": g.get("window"),
            "market_key": key or "",
            "fixture_id": fid or "",
        })

    _add_discipline_columns(out)
    out.sort(key=lambda r: (r.get("kickoff") or "", r.get("team") or ""), reverse=True)
    return _csv_response(out, "corner-model-tracking.csv")


@api_router.get("/export/csv")
async def export_csv(type: str = "teams", user: dict = Depends(get_current_user)):
    from fastapi.responses import PlainTextResponse
    leagues = {l["league_id"]: l for l in await db.leagues.find({}, {"_id": 0}).to_list(100)}
    rows = []
    if type == "fixtures":
        rows.append("League,Date,Home,Away,Lambda_Home,Lambda_Away,Lambda_Total,Confidence")
        teams = {t["team_id"]: t for t in await db.teams.find({}, {"_id": 0}).to_list(5000)}
        fixtures = await db.fixtures.find({}, {"_id": 0}).to_list(2000)
        fixtures.sort(key=lambda f: (f["league_id"], f["date"]))
        for fx in fixtures:
            h, a = teams.get(fx["home_team_id"]), teams.get(fx["away_team_id"])
            if not h or not a:
                continue
            lam = expected_lambdas(h, a)
            conf = confidence_for(h, a)
            ln = leagues.get(fx["league_id"], {}).get("name", fx["league_id"])
            rows.append(f"{ln},{fx['date'][:10]},{fx['home_name']},{fx['away_name']},{lam['home']},{lam['away']},{lam['total']},{conf['label']}")
    else:
        rows.append("League,Team,GamesReal,Won_Overall,Conc_Overall,Won_Home,Conc_Home,Won_Away,Conc_Away,Won_Last5,Conc_Last5,Total_PerGame")
        teams = await db.teams.find({}, {"_id": 0}).to_list(5000)
        for t in teams:
            src = _src(t)
            ov = team_split(src, "overall", 0)
            hm = team_split(src, "home", 0)
            aw = team_split(src, "away", 0)
            l5 = team_split(src, "overall", 5)
            ln = leagues.get(t["league_id"], {}).get("name", t["league_id"])
            name = t["name"].replace(",", " ")
            rows.append(f"{ln},{name},{t.get('real_samples',0)},{ov['for_avg']},{ov['against_avg']},{hm['for_avg']},{hm['against_avg']},{aw['for_avg']},{aw['against_avg']},{l5['for_avg']},{l5['against_avg']},{ov['total_avg']}")
    return PlainTextResponse("\n".join(rows), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename=corner-model-{type}.csv"})


@api_router.get("/")
async def root():
    return {"message": "Corner Model 2.0 API"}


# The subscription link, served at RUNTIME rather than compiled into the frontend.
#
# It began as REACT_APP_JOIN_URL, a build-time variable, and that turned out to be a bad
# place for it: Create React App inlines those during the build, so changing the link
# means a rebuild — and a Vercel redeploy reuses the build cache by default, which can
# hand back the previously compiled bundle. The deploy goes green and the value never
# changes, with nothing anywhere saying why.
#
# Read here instead, JOIN_URL is an ordinary environment variable on the backend: set it,
# restart, done. No build, no cache, and it can be changed without touching the frontend
# at all. The build-time variable still works as a fallback so nothing breaks.
JOIN_URL = os.environ.get("JOIN_URL", "").strip()

# The "how to use this" video, shown to someone the moment their payment clears.
#
# Runtime, not build-time, for exactly the reason JOIN_URL is — see the note above. A
# YouTube link is the sort of thing that gets re-recorded and swapped, and needing a
# frontend rebuild (which Vercel may serve from cache) to change a URL is how a dead
# link outlives the deploy that was supposed to fix it.
TUTORIAL_URL = os.environ.get("TUTORIAL_URL", "").strip()

# Where a member goes when the site itself cannot help them: a refund under the
# guarantee, a payment that did not land, an account they are locked out of.
#
# Runtime env vars for the same reason JOIN_URL is, and OPTIONAL by design: when neither
# is set the frontend says plainly that the Telegram channel is the way through rather
# than printing a mailto that goes nowhere. An address is never invented.
#
# There is a real reason to set one. /join and the FAQ both promise the month is
# "refunded on request", and a promise to honour a request with nowhere to make it is
# the exact failure that made this billing work necessary — someone who cannot reach you
# does not give up, they ask their bank instead.
SUPPORT_EMAIL = os.environ.get("SUPPORT_EMAIL", "").strip()
# Stored bare so the frontend owns how it is displayed and linked; a pasted "@handle" or
# a full t.me URL both reduce to the handle.
SUPPORT_TELEGRAM = (os.environ.get("SUPPORT_TELEGRAM", "").strip()
                    .rsplit("/", 1)[-1].lstrip("@"))

#: A TIP JAR, OFF UNLESS A URL IS SET. Deliberately a plain link and not a Stripe one-off:
#: Ko-fi, a Stripe payment link, BuyMeACoffee and a PayPal.me are all the same single
#: setting this way, where a native integration would support exactly one of them and
#: need a deploy to change. Empty is the default and renders nothing.
DONATE_URL = os.environ.get("DONATE_URL", "").strip()

#: One line of the owner's own words above the button. Without it the box is a bare
#: "donate", which asks for money without saying what for.
DONATE_NOTE = os.environ.get("DONATE_NOTE", "").strip()

#: WHETHER PAYING MEMBERS ARE ASKED. Off by default, and that default is the argument:
#: somebody already paying £20 a month being shown a tip jar reads as double-dipping,
#: and the people who get real value from the free boards are the ones it is for.
DONATE_ASK_MEMBERS = os.environ.get("DONATE_ASK_MEMBERS", "").strip().lower() in ("1", "true", "yes")


class FeedbackBody(BaseModel):
    message: str
    topic: Optional[str] = None
    page: Optional[str] = None


@api_router.post("/feedback")
async def post_feedback(body: FeedbackBody, user: dict = Depends(get_current_user)):
    """Somebody telling you something about the site.

    SIGNED IN ONLY, and that is about being able to reply rather than about gatekeeping.
    Feedback worth acting on usually needs a follow-up — "the 5+ number looks wrong on
    this board" cannot be chased without knowing who saw it — and signing in here is free.
    An anonymous box would also be an open write endpoint on a public URL.

    STORED AND FORWARDED. The database keeps it because a note that only ever existed as
    a Telegram message is gone by morning; the owner is pinged because a collection
    nobody opens is a bin rather than a feedback box. feedback.py argues both at length.
    """
    if not user or not user.get("user_id"):
        raise HTTPException(status_code=401, detail="Sign in to send feedback")

    ok, text, reason = feedback.validate(body.message)
    if not ok:
        raise HTTPException(status_code=422, detail=reason)

    # PER PERSON, NOT GLOBAL. A global cap would let one angry visitor silence everybody
    # else's feedback for an hour, which is the opposite of the point.
    try:
        recent = await db.feedback.count_documents({
            "user_id": user["user_id"],
            "created_at": {"$gte": feedback.since()}})
        today = await db.feedback.count_documents({
            "user_id": user["user_id"],
            "created_at": {"$gte": feedback.day_start()}})
    except Exception:                                   # noqa: BLE001
        recent, today = 0, 0                            # fail open: losing a note is worse
    if recent:
        raise HTTPException(status_code=429,
                            detail="Thanks — give it a minute before the next one.")
    if today >= feedback.DAILY_CAP:
        raise HTTPException(status_code=429,
                            detail="That is plenty for one day. Back tomorrow.")

    record = feedback.doc(user, text, body.topic, page=body.page)
    await db.feedback.insert_one(dict(record))

    if telegram_bot.OWNER_CHAT_ID:
        try:
            await telegram_bot.send(telegram_bot.OWNER_CHAT_ID, feedback.notice(record))
        except Exception:                               # noqa: BLE001 - reported, not raised
            # A Telegram outage must not fail a note that is already saved.
            logger.exception("feedback: could not notify the owner")
    return {"sent": True, "topics": feedback.TOPICS}


@api_router.get("/feedback/all")
async def feedback_all(limit: int = 100, token: Optional[str] = None):
    """Everything sent, newest first. The operator's read of the box."""
    _check_tools_token(token)
    rows = await db.feedback.find({}, {"_id": 0}).sort("created_at", -1) \
        .to_list(max(1, min(limit, 500)))
    return {"count": len(rows), "feedback": rows,
            "unhandled": sum(1 for r in rows if not r.get("handled"))}


@api_router.get("/config")
async def public_config():
    """Runtime settings the frontend needs. Public by design — the join link is a URL
    meant to be clicked by anyone, not a secret."""
    return {"join_url": JOIN_URL, "tutorial_url": TUTORIAL_URL,
            "google_client_id": auth.GOOGLE_CLIENT_ID,
            "support_email": SUPPORT_EMAIL, "support_telegram": SUPPORT_TELEGRAM,
            # WHERE A TIP GOES, or empty. A link rather than a Stripe one-off on purpose:
            # the owner may want Ko-fi, a Stripe payment link or nothing at all, and all
            # three are the same one env var here instead of a payment integration that
            # only works for one of them. Empty means the box does not render.
            "donate_url": DONATE_URL, "donate_note": DONATE_NOTE,
            # Who is ASKED. Members already pay; a tip jar shown to somebody on £20 a
            # month reads as double-dipping, and the default reflects that. Set
            # DONATE_ASK_MEMBERS=1 to show it to everyone.
            "donate_ask_members": DONATE_ASK_MEMBERS,
            # Whether checkout can run. The page falls back to the old payment link when
            # this is false, so the switchover needs no coordinated deploy.
            "stripe_ready": billing.configured(),
            # WHICH PLANS HAVE A PRICE BEHIND THEM, monthly first. Served rather than
            # assumed for the same reason `trial_days` is: the page builds a button per
            # plan, and a weekly button rendered against a backend with no weekly price is
            # a button that 503s when pressed. Setting STRIPE_PRICE_ID_WEEKLY on Render
            # makes the button appear at the same moment it makes checkout work.
            "plans": billing.available_plans(),
            # WHAT STRIPE WILL ACTUALLY CHARGE, so the page stops carrying prices of its
            # own. It carried "£7" against a Stripe price of £7.99 — a number typed in two
            # places disagreed, and the half that was wrong was the half on the payment
            # page. Cached for an hour inside billing.plan_prices, so this is a dictionary
            # lookup rather than a Stripe round trip per visitor. None when Stripe cannot
            # be read, and the page falls back to its own copy rather than showing blanks.
            "plan_prices": await asyncio.to_thread(billing.plan_prices),
            # WHICH BAND BUYS WHICH TIER, and the tiers that have any band configured.
            # Served rather than hardcoded for the same reason `plans` is: the page groups
            # the buttons into columns, and a column whose bands have no price behind them
            # is a column that should not be drawn. Setting a premium price on Render is
            # what makes the premium column appear.
            "plan_tiers": {p: billing.tier_for(p) for p in billing.available_plans()},
            "tiers": billing.available_tiers(),
            "plan_labels": {p: billing.PLANS[p]["label"] for p in billing.available_plans()},
            # THE OFFER, from the backend rather than hardcoded in the bundle, so changing
            # TRIAL_DAYS on Render changes what the page PROMISES at the same moment it
            # changes what checkout DOES. A page advertising ten free days against a
            # checkout that grants none is the one version of this worth designing against.
            # 0 means no trial is running and the page says nothing about one.
            "trial_days": billing.TRIAL_DAYS,
            # HOW MANY FREE TRIALS ARE LEFT THIS WEEK, served whole for the same reason
            # the signup window below it is: the page has to be able to show a waiting
            # list INSTEAD of a trial it cannot deliver, and the only way the promise and
            # the checkout cannot drift is for both to read one source. `left` is what the
            # page counts down; `full` is what swaps the offer for the list.
            #
            # Costs one count_documents per /api/config, on an indexed-by-nothing field
            # with a few hundred documents behind it. Measured at well under a
            # millisecond, and trial_cap.taken fails open to 0 if it cannot run at all.
            "trial_cap": await trial_cap.state(db),
            # WHEN THE DOOR IS OPEN. Served whole — open/closed, the day it opens, the
            # next date and the sentence to show — so the page renders the closed state
            # without reimplementing the rule and drifting from what checkout enforces.
            "signup": signup.state()}


@api_router.get("/health")
async def health():
    """Liveness + scheduler visibility. Used by the platform healthcheck and by any
    external uptime ping; reports the scheduler because a dead scheduler is the
    failure mode that would otherwise go unnoticed."""
    jobs = []
    scheduler = getattr(app.state, "scheduler", None)
    if scheduler:
        jobs = [{"id": j.id, "next_run": j.next_run_time.isoformat() if j.next_run_time else None}
                for j in scheduler.get_jobs()]
    try:
        await db.command("ping")
        db_ok = True
    except Exception:                                         # noqa: BLE001
        db_ok = False
    screens = {}
    if db_ok:
        try:
            built = {d["_id"]: d for d in await db.screens.find({}, {"payload": 0}).to_list(None)}
            screens = {name: bool(built.get(name)) and not await _screen_is_stale(built[name])
                       for name in SCREENS}
        except Exception:                                     # noqa: BLE001
            screens = {}
    return {"status": "ok" if db_ok else "degraded", "db": db_ok,
            "scheduler_running": bool(scheduler and scheduler.running), "jobs": jobs,
            "screens_fresh": screens,
            "explainer": bool(_llm()), "time": datetime.now(timezone.utc).isoformat()}


@api_router.get("/leagues")
async def get_leagues(user: dict = Depends(get_current_user)):
    # Tier is OVERLAID FROM LEAGUE_META at read time, not read from the stored document.
    # The sync writes it too, but a league doc only gets rewritten when that league next
    # syncs — so reading the stored value would leave tiers missing for hours or days
    # after a deploy, and "missing" renders as a team with no level against its name on
    # the very board the field exists to label. The metadata is the source of truth here
    # and the collection is a cache of it.
    rows = await db.leagues.find({}, {"_id": 0}).to_list(100)
    for r in rows:
        meta = LEAGUE_META.get(r.get("league_id"))
        if meta and meta.get("tier"):
            r["tier"] = meta["tier"]
        # A CUP HAS NO TIER, and leaving the field off is the honest answer rather than an
        # oversight. Tier is the level within a COUNTRY — see leagues_meta — and a
        # competition whose entrants come from twenty of them has no such level. The flag
        # is what a filter list needs to know instead: a cup groups separately, and its
        # rows carry the transfer caveat that domestic ones do not.
        r["is_cup"] = cups.is_cup(r.get("league_id"))
    return rows


_last_refresh = {}


# SYNCING SPENDS API-FOOTBALL CREDITS, and this app is public with no user auth. Both
# refresh endpoints were open to anyone who found the URL — which is in the frontend
# bundle, so that is everyone. They now need TOOLS_TOKEN, the same gate the other
# credit-spending endpoints use.
#
# Nothing on the site calls these any more: the manual Refresh buttons are gone and the
# sync runs on a schedule (.github/workflows/sync.yml, every 12 hours). The token is for
# that workflow, and for a deliberate one-off — adding a league, say.
@api_router.post("/leagues/{league_id}/refresh")
async def refresh_league(league_id: str, token: Optional[str] = None,
                         user: dict = Depends(get_current_user)):
    _check_tools_token(token)
    # THE ONE COMPETITION YOU CANNOT SYNC IS THE ONE THAT HAS NEVER SYNCED.
    #
    # This checked `db.leagues` for an existing document, which is written at the END of
    # a sync — so a newly added league or cup, whose whole problem is that it has no data
    # yet, answered 404 to the endpoint that exists to give it some. The only way in was
    # a full refresh-all or waiting for the cron. It went unnoticed because every league
    # in the list was added before the endpoint, so the case had never come up.
    #
    # The managed set is the right question: it is what the sync will accept as a target,
    # and it is the same set boot cleanup keeps. An id that is in neither is a genuine
    # 404, and its message says which list to look at rather than just "not found".
    if league_id not in MANAGED_LEAGUE_IDS:
        if not await db.leagues.find_one({"league_id": league_id}):
            raise HTTPException(
                status_code=404,
                detail=f"'{league_id}' is not a competition this app manages — it is in "
                       f"neither LEAGUE_META nor CUP_META, so there is nothing to sync.")
    now = datetime.now(timezone.utc)
    last = _last_refresh.get(league_id)
    if last and (now - last).total_seconds() < 120:
        return {"status": "already_syncing", "league_id": league_id,
                "started_at": last.isoformat()}
    _last_refresh[league_id] = now
    import subprocess, sys, os as _os
    subprocess.Popen([sys.executable, str(ROOT_DIR / "sync_real.py"), league_id], cwd=str(ROOT_DIR),
                     env={**_os.environ, "SYNC_TRIGGER": "manual"})
    return {"status": "syncing", "league_id": league_id, "started_at": now.isoformat()}


_last_refresh_all = {"at": None}


@api_router.post("/sync/refresh-all")
async def refresh_all(token: Optional[str] = None,
                      user: dict = Depends(get_current_user)):
    """Full sync. Gated — see the note above `refresh_league`. Called by the scheduled
    GitHub workflow, which holds the token as a repo secret."""
    _check_tools_token(token)
    now = datetime.now(timezone.utc)
    last = _last_refresh_all["at"]
    if last and (now - last).total_seconds() < 300:
        return {"status": "already_syncing", "started_at": last.isoformat()}
    _last_refresh_all["at"] = now
    run_sync_all("manual")
    return {"status": "syncing", "started_at": now.isoformat()}


@api_router.post("/sync/if-stale")
async def sync_if_stale(user: dict = Depends(get_current_user)):
    """Sync, but ONLY if the data is actually stale. UNGATED, deliberately.

    The scheduled workflow calls this. It needs no token, which matters because a token
    means a GitHub secret, and a secret is a piece of setup that can be missing — which is
    exactly how the data sat four days old while every run went green.

    Safe to leave open because it is self-limiting rather than trusted: it does nothing
    unless the newest data is older than STALE_HOURS (11), and a DB lock blocks a second
    sync within SYNC_LOCK_MINUTES (20). The most an unlimited caller can cause is the
    sync that was already due. `refresh-all` stays gated because it is unconditional.

    Returns fresh | already_syncing | syncing, with the data's age, so a caller can tell
    "nothing to do" apart from "did not work" — a distinction the old ping could not make.
    """
    return await _sync_if_stale("scheduled")


@api_router.get("/sync/runs")
async def sync_runs(limit: int = 8, user: dict = Depends(get_current_user)):
    runs = await db.sync_runs.find({}, {"_id": 0}).sort("started_at", -1).limit(limit).to_list(limit)
    return runs


def _pick_profit(p: dict) -> Optional[float]:
    """Profit in units at a flat 1u stake, including Asian half-wins and pushes."""
    return settlement.pick_profit(p.get("status"), p.get("odds"))


# statuses that represent a graded outcome; a void returns the stake, so it counts
# as settled but must stay out of strike-rate and ROI denominators
_WIN_STATUSES = (settlement.WON, settlement.HALF_WON)
_LOSS_STATUSES = (settlement.LOST, settlement.HALF_LOST)
_GRADED = _WIN_STATUSES + _LOSS_STATUSES


def _record(picks: List[dict]) -> dict:
    """Flat 1u summary. Strike rate covers graded picks (voids excluded); profit
    only those with a real price, since a win at an unknown price has no return."""
    graded = [p for p in picks if p.get("status") in _GRADED]
    voided = [p for p in picks if p.get("status") == settlement.VOID]
    # A pick counts toward profit only when its PRICE is known. Testing profit-is-not-None
    # instead would silently keep every unpriced loss (a loss costs 1u whatever the price)
    # while dropping every unpriced win, which forces ROI to -100% no matter how well the
    # picks actually did. Both sides must be priced or neither is counted.
    priced = [p for p in graded if p.get("odds")]
    won = sum(1 for p in graded if p["status"] in _WIN_STATUSES)
    profit = round(sum(_pick_profit(p) for p in priced), 2)
    return {"picks": len(picks), "settled": len(graded), "void": len(voided),
            "won": won, "lost": len(graded) - won,
            "pending": sum(1 for p in picks if p.get("status") == settlement.PENDING),
            "win_rate": round(won / len(graded) * 100, 1) if graded else 0.0,
            "staked": len(priced), "profit": profit,
            "roi": round(profit / len(priced) * 100, 1) if priced else 0.0,
            "unpriced": sum(1 for p in graded if not p.get("odds")),
            "unpriced_wins": sum(1 for p in picks
                                 if p.get("status") in _WIN_STATUSES and not p.get("odds"))}


class ManualPickBody(BaseModel):
    """A pick you actually sent out, logged so it becomes part of the published record."""
    league_id: str
    date: str                       # YYYY-MM-DD, the day it kicks off
    home: str
    away: str
    team: str                       # must be one of home/away — see below
    line: int                       # e.g. 6 for "6+ corners"
    odds: Optional[float] = None    # the price you actually took
    note: Optional[str] = None


@api_router.post("/picks")
async def add_pick(body: ManualPickBody, token: Optional[str] = None):
    """Log a pick you sent to Telegram, so the site's record is the record you SELL.

    Until this existed there was no write path for a real pick at all: db.picks was
    only ever written by _snapshot_daily_picks, so the ledger held the model's own
    unattended selections and nothing else. The picks actually being posted lived
    nowhere on the site, which meant /join was publishing one record while the product
    was a different one.

    TOKEN-GATED, and that is not optional. This writes the record /join advertises and
    the money-back guarantee is measured against, so it has to be writable by you and
    nobody else. The site is public; an open endpoint here would let anyone edit your
    published P&L.

    Nothing is computed or assumed. A pick is settled later by settle_picks against the
    real result, exactly like the automated ones — so a logged pick can only ever report
    what actually happened.
    """
    _check_tools_token(token)
    if body.league_id not in MANAGED_LEAGUE_IDS:
        raise HTTPException(status_code=400,
                            detail=f"Unknown league '{body.league_id}'. Settlement can only "
                                   f"grade leagues the model syncs.")
    try:
        datetime.fromisoformat(body.date)
    except Exception:
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
    if body.line < 1:
        raise HTTPException(status_code=400, detail="line must be 1 or more")
    if body.odds is not None and body.odds <= 1.0:
        raise HTTPException(status_code=400, detail="odds must be greater than 1.0")
    # Settlement decides WHICH SIDE you backed by name overlap against the real fixture.
    # If `team` is neither of the two names, that comparison still returns a winner and
    # would grade the wrong side's corners — silently, and in your favour half the time.
    names = {body.home.strip().lower(), body.away.strip().lower()}
    if body.team.strip().lower() not in names:
        raise HTTPException(status_code=400,
                            detail="team must be exactly the home or away name, or settlement "
                                   "cannot tell which side you backed")
    doc = {
        "pick_id": str(uuid.uuid4()), "auto": False,
        # COMPETITION_META, so logging a cup pick does not raise a KeyError on a league id
        # this endpoint has just accepted as valid.
        "league_id": body.league_id,
        "league_name": COMPETITION_META[body.league_id]["name"],
        "date": body.date, "home": body.home.strip(), "away": body.away.strip(),
        "team": body.team.strip(), "line": body.line,
        "venue": "home" if body.team.strip().lower() == body.home.strip().lower() else "away",
        "odds": body.odds, "note": (body.note or "").strip() or None,
        "signal": "manual", "selected_by": "manual",
        "status": settlement.PENDING,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    # THE KICK-OFF, WHEN THE FIXTURE CAN BE FOUND. A manual pick carries a date and no
    # time, which is enough to grade it and not enough to place it on a card that reads in
    # kick-off order: an unstamped row sorts to the top of the day whatever time it starts.
    # Matched on the day and both names, so a repeat fixture cannot claim it.
    fx = await db.fixtures.find_one(
        {"league_id": body.league_id, "date": {"$regex": f"^{body.date}"},
         "home_name": doc["home"], "away_name": doc["away"]},
        {"_id": 0, "fixture_id": 1, "date": 1})
    if fx:
        doc["fixture_id"] = fx["fixture_id"]
        doc["kickoff"] = fx["date"]
    await db.picks.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@api_router.delete("/picks/{pick_id}")
async def delete_pick(pick_id: str, token: Optional[str] = None):
    """Remove a mis-typed pick. Token-gated for the same reason as adding one.

    Only ever for a mistake — deleting a pick because it LOST would make the published
    record a selection of the good ones, which is the thing the whole ledger exists to
    make impossible."""
    _check_tools_token(token)
    res = await db.picks.delete_one({"pick_id": pick_id, "auto": False})
    if not res.deleted_count:
        raise HTTPException(status_code=404, detail="No manual pick with that id")
    return {"deleted": pick_id}


@api_router.get("/picks")
async def get_picks(user: dict = Depends(get_current_user)):
    # auto-tracked Daily 2 picks live on their own ledger (/ledger), not the curated board
    picks = await db.picks.find({"auto": {"$ne": True}}, {"_id": 0}).to_list(500)
    picks.sort(key=lambda p: (p.get("date") or "", p.get("kickoff") or "", p.get("home") or p.get("team") or ""))
    for p in picks:
        p["profit"] = _pick_profit(p)
    return {"record": {**_record(picks), "total": len(picks)}, "picks": picks}


_settle_state = {"at": None, "running": False, "last_result": None}
SETTLE_MIN_INTERVAL_SECONDS = 60


async def _run_settlement() -> dict:
    """Grade pending picks. Safe to call repeatedly — settlement is idempotent and
    a short interval guard stops overlapping runs (e.g. cron ping + UI button)."""
    now = datetime.now(timezone.utc)
    last = _settle_state["at"]
    if _settle_state["running"]:
        return {"status": "already_running", "started_at": last.isoformat() if last else None,
                **(_settle_state["last_result"] or {})}
    if last and (now - last).total_seconds() < SETTLE_MIN_INTERVAL_SECONDS:
        return {"status": "throttled", "started_at": last.isoformat(),
                **(_settle_state["last_result"] or {})}
    _settle_state.update({"at": now, "running": True})
    try:
        import httpx
        async with httpx.AsyncClient() as hc:
            result = await settle_pending(db, hc)
    except Exception as exc:                                  # noqa: BLE001
        logger.exception("settlement run failed")
        _settle_state["running"] = False
        return {"status": "error", "error": str(exc)}
    _settle_state.update({"running": False, "last_result": result})
    return {"status": "ok", **result}


@api_router.post("/settle")
async def settle_now(user: dict = Depends(get_current_user)):
    """Settlement entrypoint — also the target for an external cron ping."""
    return await _run_settlement()


@api_router.post("/picks/settle")
async def settle_picks_now(user: dict = Depends(get_current_user)):
    return await _run_settlement()


# ----------------------------- Daily 2 — DISABLED -----------------------------
# NOTHING CALLS THIS ANY MORE. The scheduled job and the endpoint that triggered it are
# both gone: the picks it produced carried no price, so they had no EV and no trackable
# P/L, and they polluted the ledger they were meant to evidence.
#
# Kept rather than deleted because the selection rule below is real work and the history
# is one merge deep, but do not re-arm it without giving each pick a price first — an
# unpriced ledger is worse than no ledger, because it looks like evidence.
#
# The day's two strongest chase spots were snapshotted into db.picks BEFORE kickoff and
# never recomputed. This is the whole point: a ledger that re-selected its picks from
# finished games would be look-ahead biased and could not evidence anything.

DAILY_PICK_COUNT = 2


# WHAT THE DAILY 2 SELECTS ON.
#
# THE SEARCH FOR A RANKING IS OVER, AND IT FAILED. Every candidate was replayed
# walk-forward and scored by residual — actual hit rate minus the model's own probability,
# i.e. does the order find spots the model UNDERRATES:
#
#   chase_score  +0.02   lambda_only  +0.01   no_opp_fh  +0.03   RANDOM  flat
#   venue_delta  +9.1 -> FLAT once lambda was built venue-split, as production builds it.
#                 It was correcting an error only the HARNESS was making.
#   consistency_only  +7.9 — but synthetic validation on data with NO edge by
#                 construction already produces 7.5 from estimation error alone. 7.9
#                 against 7.5 is not a finding.
#
# So this is a STATED rule, not a discovered edge, and it is labelled as one everywhere
# it appears. Two parts:
#
#   1. A QUALITY BAR. Spots where the estimate is thin or uncorroborated are dropped.
#      `consistency` is used here as a RELIABILITY FILTER — this team has actually cleared
#      this line lately — NOT as a ranking. That distinction is the whole point: filtering
#      on corroboration is defensible, claiming it beats the price is not.
#   2. Then order by MODEL PROBABILITY. Readable, and it makes the ledger measure
#      something meaningful: how the model's most confident calls actually land. That is a
#      calibration record, which is worth having, rather than a fake edge.
#
# WHAT THIS DELIBERATELY DOES NOT DO: chase long odds. Highest probability means lowest
# lines. If you want the ledger to chase value instead, that is a different rule and it
# needs its own measurement — do not just flip the sort.
#
# NEXT HYPOTHESIS, if anyone picks this up: consistency surviving where venue_delta died
# points at DISPERSION rather than the mean. Lambda is a mean and NB_R is fixed at 11 for
# every team; consistency counts how often a team CLEARED a line, which carries shape
# information a fixed r cannot. Per-league or per-team dispersion is the thing to test.
DAILY_PICK_RULE = "quality_bar_then_probability"
DAILY_MIN_VENUE_GAMES = 4      # the chase board's own floor; stated here so it is visible
DAILY_MIN_CONSISTENCY = 0.8    # cleared the line in 4 of the last 5 on this venue


def daily_pick_qualifies(c: dict, min_consistency: float = DAILY_MIN_CONSISTENCY) -> bool:
    """The quality bar. A filter on corroboration, NOT a claim about beating the price."""
    of = c.get("consistency_of") or 0
    if of < DAILY_MIN_VENUE_GAMES:
        return False
    return (c.get("consistency") or 0) / of >= min_consistency


def daily_pick_order(c: dict) -> float:
    """Order among qualifying spots: the model's own confidence, nothing cleverer."""
    return c.get("prob") or 0.0


async def _daily_shortlist(day: str, count: int = DAILY_PICK_COUNT) -> List[dict]:
    """Chase spots kicking off on `day` (UTC) that clear the quality bar, most confident
    first. See DAILY_PICK_RULE — this ordering is stated, not discovered."""
    board = await _chase_board(within_days=2, limit=500)
    now = datetime.now(timezone.utc)
    out = []
    for c in board:
        nf = c.get("next_fixture") or {}
        try:
            dt = datetime.fromisoformat((nf.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt <= now or dt.date().isoformat() != day:
            continue
        if not daily_pick_qualifies(c):
            continue
        out.append(c)
    # A thin day yields fewer than `count`, deliberately: the bar is absolute, and
    # topping up with spots that failed it would defeat the whole point.
    out.sort(key=daily_pick_order, reverse=True)
    return out[:count]


async def _snapshot_daily_picks(day: Optional[str] = None) -> dict:
    """Lock in the day's picks. Idempotent — a pick already stored is never rewritten."""
    day = day or datetime.now(timezone.utc).date().isoformat()
    shortlist = await _daily_shortlist(day)
    inserted = []
    for c in shortlist:
        nf = c["next_fixture"]
        key = {"auto": True, "date": day, "team": c["name"], "line": c["line"]}
        if await db.picks.find_one(key):
            continue
        doc = {**key, "signal": "chase", "venue": "home" if nf["is_home"] else "away",
               "home": c["name"] if nf["is_home"] else nf["opponent"],
               "away": nf["opponent"] if nf["is_home"] else c["name"],
               "league_id": c["league_id"], "league_name": c["league_name"],
               "kickoff": nf["date"], "fixture_id": nf["fixture_id"],
               "odds": c.get("book_odds"), "model_odds": c.get("fair_odds"),
               "model_prob": c.get("prob"), "chase_score": c.get("chase_score"),
               # which rule picked this, so a later rule change leaves the ledger's
               # history readable rather than silently mixing two strategies
               "selected_by": DAILY_PICK_RULE,
               "status": "pending", "created_at": datetime.now(timezone.utc).isoformat()}
        await db.picks.insert_one(dict(doc))
        doc.pop("_id", None)
        inserted.append(doc)
    return {"day": day, "shortlisted": len(shortlist), "inserted": len(inserted), "picks": inserted}


# ----------------------------- Today's bets -----------------------------
# The day's PRICED positive-EV bets, frozen before kick-off and graded afterwards, so a
# card can be published that carries a real price, a real result and a real unit figure.
#
# THIS IS THE RE-ARM THE DAILY 2 BLOCK ABOVE SANCTIONS, under the one condition it set:
# "do not re-arm it without giving each pick a price first — an unpriced ledger is worse
# than no ledger, because it looks like evidence." Every pick here carries a book price
# BY CONSTRUCTION. It cannot be selected without one, because EV cannot be computed
# without one, and the floor is on EV.
#
# SO THIS IS A DIFFERENT RULE FROM THE DAILY 2, DELIBERATELY. That one dropped price
# entirely and ordered on the model's own confidence, which makes a calibration record.
# This one selects purely on the gap between a price somebody typed in and the model's
# fair value, which is the only thing that can honestly be called a bet. The two would
# pollute each other's record, so they carry different `signal` values and the ledger
# already groups by it.
#
# ONLY MANUALLY ENTERED PRICES COUNT. seed_team_odds and reseed_odds generate demo prices
# as `fair_odds * rng.uniform(0.90, 1.15)` — an EV computed against one of those is the
# model finding value in its own jitter, which on a published card is indistinguishable
# from a real edge. value_board carries `odds_source` for exactly this, and anything that
# is not "manual" is refused here rather than filtered somewhere downstream.
#
# THE DAY IS A LONDON DAY, not a UTC one. This is the same decision dailySlip.js makes
# and for the same reason: the card is drawn once on a runner and read by an audience in
# one place, so "today" has to mean today where they are. A Brazilian kick-off at 23:30
# UTC is on the card headed with the next morning's date, which is when it kicks off for
# the reader.
# The board's own status slugs, in words, because this line is read by a person deciding
# what to do next. The first real multi-day preview reported "10 no_fixture", which is the
# least alarming thing on the list — prices on games that have since been played, kept as
# a record — and the most alarming-looking. "4 below_floor" was the sentence that mattered:
# four live priced games, none of them offering anything.
BOARD_DROP_WORDS = {
    "below_floor": "priced with no edge",
    "kicked_off": "already kicked off",
    "no_fixture": "on a game already played",
    "no_market": "priced against no market the model builds",
    "no_teams": "teams not synced yet",
    "outside_window": "outside the window",
}

# WHOSE BETS GO ON THE CARD. Two kinds, and both belong on something headed "today's bets":
#
#   value   the model's own selection — a price typed in that beats its fair value, frozen
#           before kick-off by _snapshot_value_picks.
#   manual  a bet you took and logged through POST /api/picks, which exists precisely so
#           "the site's record is the record you SELL".
#
# IT USED TO BE value ALONE, and that made the card a report on the model rather than on
# the day: a bet backed at a price the model never saw — because the price was never typed
# in, or because the model rated it short — simply did not exist as far as the card was
# concerned. The card then went out missing a bet that had been placed, which is the one
# error a published record cannot make.
#
# A manual pick with no price stays off, like everything else here: cardFrom drops rows
# without odds, because a bet nobody can price is not one this card can report.
CARD_PICKS = {"signal": {"$in": ["value", "manual"]}}

VALUE_PICK_RULE = "priced_positive_ev"
VALUE_PICK_TZ = ZoneInfo("Europe/London")
# How many go on the card. A card is read once and scrolled; past about six rows the
# reader is skimming, and the seventh-best bet of the day is not what sold the first six.
VALUE_PICK_COUNT = 6


def value_pick_day(when: Optional[datetime] = None) -> str:
    """Today in London, as YYYY-MM-DD. See VALUE_PICK_TZ above."""
    return (when or datetime.now(timezone.utc)).astimezone(VALUE_PICK_TZ).date().isoformat()


def value_pick_market(key: str, home: str, away: str):
    """Map a market key onto the fields settlement.resolve_market grades, or None.

    RETURNS None RATHER THAN A GUESS. parse_market_key does not recognise `both_*` at
    all, so a both-teams rung still cannot be written down: nothing grades "both sides
    reached N" and freezing one would put a bet on the card that can never settle, which
    is the one failure a ledger must not have.

    UNDERS ARE ACCEPTED NOW, AND THAT IS A REAL CHANGE. This refused every direction but
    "over", because resolve_market's team_corners branch forced "over" and would have
    settled a team under as its own opposite — every loser recorded as a winner. That
    branch honours the claim's direction now, and asian_total always did, so both halves
    of a total or team market can be frozen and settled.

    What that unlocks is the strike-rate test: verified.record_at counts in the claim's
    own direction too, so an under can be checked against both sides' records exactly as
    an over is. Before this, build_markets priced unders that nothing could grade and
    nothing could evaluate — on one board, 180 of them cleared the EV floor.
    """
    parsed = parse_market_key(key)
    if parsed is None:
        return None
    group, direction, line = parsed
    if group == "total":
        # Graded against the match total at the line as typed, so a whole line can push.
        # `team` still names a side because settlement resolves which side's corners are
        # "team" from it; for a total the two sides sum either way round.
        return {"market": "asian_total", "line": line, "direction": direction,
                "team": home, "venue": "home", "subject": "match"}
    # Stored as "X+" because that is what resolve_market's team_corners branch expects:
    # it grades `line - 0.5` in the claim's own direction, so 5.5 is written down as 6.
    return {"market": "team_corners", "line": line + 0.5, "direction": direction,
            "team": home if group == "home" else away,
            "venue": group, "subject": "team"}


async def _value_day_map(start: str, days: int = 1, min_ev: float = 0.0,
                         count: int = VALUE_PICK_COUNT
                         ) -> Tuple[Dict[str, List[dict]], Dict[str, int]]:
    """The qualifying bets for `days` days from `start`, grouped by the day they kick off.

    ONE BOARD PASS FOR THE WHOLE WINDOW. Looking ahead a day at a time would be one full
    scan of every stored price per day — four requests to answer "today is quiet, what
    about tomorrow" — on a free instance whose own docstrings warn that this scan is the
    expensive thing here. The board is fetched once over the whole window and the rows are
    bucketed by day afterwards, which costs nothing extra.

    A DAY OUTSIDE THE WINDOW IS STILL COUNTED AS A DROP, so "another day" keeps meaning
    "there is a priced bet, just not in what you asked for".
    """
    horizon = max(1, days)
    wanted = {(date.fromisoformat(start) + timedelta(days=i)).isoformat()
              for i in range(horizon)}
    rows, drops = await _value_rows(wanted, min_ev, horizon + 1)
    by_day: Dict[str, List[dict]] = {}
    for row in rows:
        by_day.setdefault(row["day"], []).append(row)
    for day in by_day:
        by_day[day].sort(key=lambda r: -(r["best"]["ev"] or 0))
        by_day[day] = by_day[day][:count]
    return {d: by_day[d] for d in sorted(by_day)}, drops


async def _value_shortlist(day: str, min_ev: float = 0.0,
                           count: int = VALUE_PICK_COUNT) -> Tuple[List[dict], Dict[str, int]]:
    """One day's best priced bets. See _value_rows for the rules."""
    rows, drops = await _value_rows({day}, min_ev, 2)
    rows.sort(key=lambda r: -(r["best"]["ev"] or 0))
    return rows[:count], drops


async def _value_rows(days: set, min_ev: float = 0.0,
                      within_days: int = 2) -> Tuple[List[dict], Dict[str, int]]:
    """Every priced bet that qualifies on one of `days`, biggest edge first — and why the
    rest are not here.

    ONE BET PER FIXTURE. value_board already ranks a fixture's whole priced ladder and
    hands back the best plus three alternatives; putting two lines on the same game on a
    card doubles the exposure while reading like two separate calls.

    EVERY DROP IS COUNTED, because an empty card is the common case and the SIX ways of
    being empty need different answers: a price that has not been typed, a price typed
    against tomorrow, a price on a game that has kicked off, a seeded price, a line below
    the floor, a market that cannot be settled. The first real run reported "no priced bet
    cleared EV 0%" and could not say which — that is the same shape of failure value_board
    itself was rewritten to end, where five ways for a price to vanish all rendered as the
    same empty screen.
    """
    board = await value_board(within_days=within_days, min_ev=min_ev, limit=200,
                              ladder=True, response=None, user={})
    now = datetime.now(timezone.utc)
    out: List[dict] = []
    drops: Dict[str, int] = {}

    def drop(reason):
        drops[reason] = drops.get(reason, 0) + 1

    for row in board:
        best = row.get("best")
        if row.get("status") != "ok" or not best:
            drop(BOARD_DROP_WORDS.get(row.get("status"), row.get("status") or "no market"))
            continue
        if row.get("odds_source") != "manual":
            drop("price not typed in")     # a price the model effectively wrote itself
            continue
        if best.get("ev") is None or best["ev"] < min_ev or not best.get("book_odds"):
            drop("below the floor")
            continue
        # THE POSTING RULE, not the biggest EV: the lowest line priced at 1.80+, if THAT
        # line clears the floor. The board's own `best` is the top EV, which is usually
        # the longest price on the ladder. See bot_cards.posting_rungs.
        rule = bot_cards.posting_rungs(
            [m for m in (row.get("ladder") or []) if isinstance(m, dict)]
            or [best] + list(row.get("alternatives") or []), min_ev)
        if not rule:
            drop("no safe line clears the floor")
            continue
        best = rule[0]
        try:
            kick = datetime.fromisoformat((row.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            drop("no kick-off time")
            continue
        if kick.tzinfo is None:
            kick = kick.replace(tzinfo=timezone.utc)
        if kick <= now:
            drop("kicked off")
            continue
        kick_day = value_pick_day(kick)
        if kick_day not in days:
            drop("another day")
            continue
        market = value_pick_market(best["key"], row["home_name"], row["away_name"])
        if market is None:
            drop("market cannot be settled")
            continue
        out.append({**row, "best": best, "market": market,
                    "kickoff": kick.isoformat(), "day": kick_day})
    return out, drops


async def _snapshot_value_picks(day: Optional[str] = None, min_ev: float = 0.0,
                                count: int = VALUE_PICK_COUNT,
                                rows: Optional[List[dict]] = None) -> dict:
    """Freeze the day's priced bets. Idempotent — a pick already stored is never rewritten.

    FROZEN AT THE PRICE THAT WAS THERE. The price can move after this runs, and the
    record has to be of the bet that was actually published rather than of whatever the
    market settled at — so a pick already on file is left exactly as it was, including
    its odds. Re-running this an hour later tops the day up; it never revises it.

    `rows` lets a caller that has already built the day map hand its rows straight in,
    rather than paying for a second pass over every stored price to rebuild the same list.
    """
    day = day or value_pick_day()
    drops: Dict[str, int] = {}
    if rows is None:
        shortlist, drops = await _value_shortlist(day, min_ev, count)
    else:
        shortlist = rows[:count]
    inserted = []
    for row in shortlist:
        best, market = row["best"], row["market"]
        key = {"auto": True, "signal": "value", "date": day,
               "fixture_id": row["fixture_id"], "market_key": best["key"]}
        if await db.picks.find_one(key):
            continue
        doc = {**key, **{k: v for k, v in market.items() if k != "subject"},
               "subject": market["subject"],
               "home": row["home_name"], "away": row["away_name"],
               "league_id": row["league_id"], "league_name": row["league_name"],
               "kickoff": row["kickoff"], "label": best["label"],
               "odds": best["book_odds"], "model_odds": best["fair_odds"],
               "model_prob": best["prob"], "ev": best["ev"], "ev_tier": best["tier"],
               "selected_by": VALUE_PICK_RULE, "min_ev": min_ev,
               "status": settlement.PENDING,
               "created_at": datetime.now(timezone.utc).isoformat()}
        await db.picks.insert_one(dict(doc))
        doc.pop("_id", None)
        inserted.append(doc)
    return {"day": day, "shortlisted": len(shortlist), "inserted": len(inserted),
            "picks": inserted, "drops": drops}


def _ledger_agg(subset: List[dict]) -> dict:
    return _record(subset)


@api_router.get("/ledger")
async def ledger(user: dict = Depends(get_current_user)):
    picks = await db.picks.find({"auto": True}, {"_id": 0}).to_list(5000)
    picks.sort(key=lambda p: (p.get("kickoff") or p.get("date") or "", p.get("team") or ""))
    running = 0.0
    rows = []
    for p in picks:
        profit = _pick_profit(p)
        if profit is not None:
            running = round(running + profit, 2)
        rows.append({**p, "profit": profit, "balance": running if profit is not None else None})
    signals = sorted({p.get("signal") or "chase" for p in picks})
    summary = _ledger_agg(picks)
    return {"summary": summary,
            "unpriced_wins": summary["unpriced_wins"],
            "by_venue": {v: _ledger_agg([p for p in picks if p.get("venue") == v]) for v in ("home", "away")},
            "by_signal": {s: _ledger_agg([p for p in picks if (p.get("signal") or "chase") == s]) for s in signals},
            "rows": rows}


# ----------------------------- Precomputed screens -----------------------------
# Every scanner screen scans the whole team collection. Doing that once per visitor is
# what would take a free-tier Atlas down, so each screen's default payload is built once
# per sync and served from a single document. A request whose parameters differ from the
# canonical set still computes live — this is an optimisation, never a limit on what the
# API can answer.
#
# `_building_screen` is a ContextVar rather than a plain flag so it is visible only to
# the task doing the build: a builder calls the same endpoint functions the cache fronts,
# and must reach the live path without concurrent requests also being pushed onto it.

SCREEN_STALE_HOURS = 13  # a little over the 12h sync cadence
# BUMP THIS whenever a screen's payload SHAPE changes. Staleness is otherwise keyed on
# the data alone, so a deploy that adds a field would keep serving the old shape from
# cache until the next sync happened to move data_version.
SCREEN_SCHEMA = 6   # 4: fixture-board angles gained `mismatch`, and rows gained `reason`
# Must match TOP_TEAMS_LIMIT in frontend/src/components/BestTeams.jsx, or that screen
# misses its cache on every visit.
TOP_TEAMS_LIMIT = 60

#: HOW LONG A FAILED BUILD IS LEFT ALONE, and why this has to live in the database.
#
# `_refreshing` below already stops two rebuilds of one screen running at once, and that
# is enough for a build that RAISES: the `finally` clears the name and the next visitor
# gets a fresh attempt. It is no help at all for a build that takes the PROCESS with it.
#
# Seen on 12 December: a combined rebuild was started, the worker was killed under it, and
# the instance then answered exactly one request before dying again — ten times over. The
# note on `_screen` already describes the shape ("the outage feeds itself") and the fix it
# describes — serve stale, rebuild in the background — stops the REQUEST hanging but not
# the process dying. `_combined_rows` loads every team document five times over, and when
# that is killed it takes the serving worker with it.
#
# A set in memory cannot break that loop, because the memory holding it is what died. So
# the attempt is written to the screen document BEFORE the build starts, and a restarted
# worker reads it back and declines. Stale is served instead, which is the whole point of
# the cache; what the reader loses is some movement on one board, against a site that
# answers at all.
SCREEN_RETRY_COOLDOWN_MINUTES = 20
_building_screen = contextvars.ContextVar("building_screen", default=False)
_screen_locks: Dict[str, asyncio.Lock] = {}


def _cache_ok() -> bool:
    return not _building_screen.get()


async def _screen_chase():
    return await chase_board(within_days=7, limit=25, league_id="all", user={})


async def _screen_mismatches():
    return await top_mismatches(within_days=7, limit=30, user={})


#: Every (within_days, min_hits) pair the Perfect Games page can ask for.
#:
#: SIX BOARDS COST NO EXTRA SCAN. `perfect_games` reads two things: `streaks`, which is
#: already prebuilt at both 4-of-5 and 5-of-5 (see STREAK_PRESETS), and
#: `_all_mismatches`, which scans the whole team collection with WIDE_TEAM_PROJECTION —
#: the scan `_screen_mismatches` ALREADY makes in the nightly pass. `_rebuild_screens`
#: runs inside `_teams_scope()`, where an identical scan happens once, so these six reuse
#: it and add nothing to the build.
#:
#: Live, each request WAS that scan. /api/perfect-games took 235 SECONDS on 14 December
#: with the page's own defaults (within_days=7, min_hits=4, limit=30) and returned a
#: correct 65KB board that no browser waited for. The page's `.catch(() => setRows([]))`
#: then rendered "No fixture has both a run and a favourable matchup in this window",
#: which blames the filter for a timeout — the same bug lib/boardError.js was written for.
#:
#: Must match WINDOWS x RUNS in frontend/src/components/PerfectGames.jsx.
PERFECT_PRESETS = ((3, 4), (3, 5), (7, 4), (7, 5), (14, 4), (14, 5))


def _perfect_screen_name(within_days: int, min_hits: int) -> Optional[str]:
    """The screen holding one Perfect Games filter pair, or None when it is not prebuilt."""
    if (within_days, min_hits) not in PERFECT_PRESETS:
        return None
    return f"perfect_{within_days}d_{min_hits}of5"


def _screen_perfect_games_for(within_days: int, min_hits: int):
    """A builder for one pair, closed over its arguments like _screen_streaks_for, so the
    screen's name and the board it holds cannot drift apart.

    Built at the endpoint's own cap of 100 rather than the page's 30: `limit` is applied
    at the very end of `perfect_games` and is not part of the computation, so one board
    answers every limit the page asks for.
    """

    async def build():
        return await perfect_games(within_days=within_days, min_hits=min_hits,
                                   limit=100, user={})

    return build


#: THE PROJECTED CORNERS PAGE, prebuilt — because live it does not answer at all.
#:
#: MEASURED 18 DECEMBER. /api/fixture-board?days=7 runs the SAME `_fixture_projections(7)`
#: scan this page runs, and it did not answer in 280 SECONDS: the connection never
#: completed. The Projected page's own default is days=7, and `api.projections` had no
#: timeout, so the page sat on its loading row for ever. Third time this exact shape has
#: been found — see PERFECT_PRESETS for 235 seconds and STREAK_PRESETS for 213.8.
#:
#: WHY THE SORT IS NOT PART OF THE KEY. `projections` calls `_fixture_projections(days)`,
#: then sorts the result, then applies `limit` — so the scan depends on the WINDOW alone
#: and the four sorts are a list sort over rows already in hand. Prebuilding per sort
#: would multiply the only expensive part by four to save nothing, so a screen holds the
#: endpoint's payload for its window at the default sort and the other three sorts of the
#: same window are served by re-sorting it. That is why `_projection_screen_name` takes no
#: sort: a name that accepted one would imply four boards exist when there is one.
#:
#: THREE WINDOWS, NOT FIVE. The page offers 3, 7, 14, 21 and 28; its own comment says the
#: last two exist "for looking past an international break", which is a question asked
#: occasionally rather than on arrival. Those two still compute live — now behind a 45s
#: timeout, so they fail with a message instead of hanging.
#:
#: Must match the head of DAYS in frontend/src/pages/Projections.jsx.
PROJECTION_PRESETS = (3, 7, 14)


def _projection_screen_name(days: int) -> Optional[str]:
    """The screen holding one window of the Projected board, or None when it is live.

    Takes no `sort` on purpose — see PROJECTION_PRESETS. The window is the whole of the
    cost and the whole of the key.
    """
    if int(days) not in PROJECTION_PRESETS:
        return None
    return f"projections_{int(days)}d"


def _screen_projections_for(days: int):
    """A builder for one window, closed over it like _screen_perfect_games_for.

    Built at PROJECTION_MAX_ROWS rather than the page's first page of 200, because `limit`
    is applied at the very end of `projections` and is not part of the computation — so
    one board answers every limit the page asks for, including "show more".

    `user={}` builds the MEMBER view. The endpoint trims it per tier on the way out, so a
    board built for the signed-out view would have to be rebuilt for everybody else; built
    this way round, the trimming still happens per request.
    """

    async def build():
        return await projections(days=days, sort="total",
                                 limit=PROJECTION_MAX_ROWS, user={})

    return build


def _value_finish(rows: list) -> tuple:
    """Order the value board and stamp each row's note. Returns (rows, counts).

    IN A FUNCTION BECAUSE TWO PATHS PRODUCE THIS BOARD — the live build and the cached
    board refiled to one day. Written twice they drift, and the drift is invisible: both
    return a plausible board, ordered differently, and nothing fails.

    CREDIBILITY BEFORE SIZE, and this is the fix rather than a nicety. Ranking by EV alone
    ranks by how far the model disagrees with the market, so the head of the board was the
    model's worst errors — a screen whose first rows are the ones least worth backing,
    under a footnote saying as much. The believable edges now come first, each band still
    ordered by size within itself, and nothing is dropped: a +300% row is still on the
    board, at the bottom, saying why it is there.
    """
    order = {s: i for i, s in enumerate(VALUE_STATUS_ORDER)}
    rows.sort(key=lambda r: (order.get(r["status"], 99),
                             CREDIBILITY_ORDER.get(
                                 (r["best"] or {}).get("credibility"), 0),
                             -(r["best"]["ev"] if r["best"] else 0),
                             r.get("date") or ""))
    counts = {}
    for r in rows:
        r["note"] = (_orphan_note(r["priced_at"]) if r["status"] == "no_fixture"
                     else VALUE_STATUS_NOTE.get(r["status"], ""))
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return rows, counts


def _value_board_for_day(cached: list, day: str):
    """The cached board refiled to one day, or None when the cache cannot answer honestly.

    A DAY IS THE CACHED BOARD FILTERED, NOT A BOARD OF ITS OWN. The day picker is how the
    channel card gets posted, so "Today" is the most-asked question this board gets — and
    it was the one still taking a minute, because `day` fell through the cache gate. Every
    cached row already carries its date, and the live path's day branch does nothing to a
    row but restamp the non-matching ones `outside_window`, so the same answer is a filter
    away.

    IT REFUSES A DAY THE CACHE DID NOT REACH. The board models in kick-off order up to
    VALUE_MODEL_CAP, so today and the days just after it are complete while a day near the
    far end of the window can be entirely `not_modelled`. Serving that would answer a
    question about Saturday's prices with "this board goes as far as the next 60
    kick-offs" on every row — worse than the minute the live path takes to answer it
    properly. So any `not_modelled` row on the asked-for day sends the request to the live
    path instead.
    """
    mine = [r for r in cached if local_day(r.get("date")) == day]
    if not mine or any(r.get("status") == "not_modelled" for r in mine):
        return None
    out = [dict(r) if local_day(r.get("date")) == day
           else {**r, "status": "outside_window"}
           for r in cached]
    return _value_finish(out)[0]


VALUE_SCREEN = "value_board"
VALUE_SCREEN_DAYS = 30
VALUE_SCREEN_FLOOR = -100.0
VALUE_SCREEN_ROWS = 100


async def _screen_value_board():
    """The Value tab's first paint, built in advance. See VALUE_SCREEN.

    `user={}` stands in for a member. The board is `require_member` and returns its rows
    without going through `_preview`, so there is no per-tier trimming to preserve — the
    gate is on the endpoint and this never bypasses it: a request still has to pass
    require_member before anything here is read.

    Built at VALUE_SCREEN_ROWS rather than the page's 40, because `limit` is applied on
    the endpoint's last line and is not part of the computation, so one board answers
    every limit the page asks for.
    """
    return await value_board(within_days=VALUE_SCREEN_DAYS, min_ev=VALUE_SCREEN_FLOOR,
                             limit=VALUE_SCREEN_ROWS, user={})


# The streak board's three venue tabs, each prebuilt.
#
# ONE SIDE WAS CACHED AND THE OTHER TWO WERE NOT, which is a worse arrangement than
# caching none of them because nothing said which was which. The screen was built with
# side="home" and the guard below demanded side="home", so the Streaks page's first paint
# was instant — it opens on Home — and tapping Away or Overall silently fell through to a
# full walk of every team. During the slow spell on 14 Oct that was the difference between
# a page and a timeout, and nothing in the response distinguished them.
#
# WORSE, THE ENDPOINT'S OWN DEFAULT WAS THE UNCACHED ONE. `streaks(side="overall")` is the
# signature, so the plainest possible call — /api/streaks with no arguments — took the
# slowest possible path. That is the most surprising arrangement available, and it is how
# the probe that found this spent sixty seconds getting nothing while a fresh cache of
# the same board sat unused.
#
# All three now, because all three are one tap on the page, and the bare call lands on
# `overall` and is therefore fast as well. The name "streaks" stays on the home board so
# /api/health's screens_fresh keys do not shift under anything reading them.
STREAK_SCREENS = {"home": "streaks", "away": "streaks_away",
                  "overall": "streaks_overall"}

#: EVERY PRESET THE PAGE OFFERS, not just the one that was cached.
#:
#: Measured 12 December, all leagues, 5/5 overall team corners: the cached board answers
#: in 10.1s and the IDENTICAL computation answers in 213.8s when one parameter pushes it
#: off the cache — same 226 rows, 21x the time. Until now exactly three boards were built
#: (5/5, over, team, one per venue), so of roughly 288 combinations the page can ask for,
#: three were fast. Reported, accurately, as "it works until you change the filter".
#:
#: WHY THIS IS AFFORDABLE NOW AND WAS NOT BEFORE. The cost is the team scan, not the
#: walk, and `_rebuild_screens` now runs inside `_teams_scope()` — so N boards share ONE
#: scan instead of paying for N. The note on that scope warns it pins a copy in memory
#: for the duration rather than freeing it per board, which is true and is the reason it
#: was left alone on an instance that keeps restarting. What that note does not say, and
#: what makes this safe: the peak is still ONE scan. Every uncached request already holds
#: exactly that, for as long as it runs. Holding it longer does not hold more. What is
#: added per board is its payload, a few hundred rows.
#:
#: Matches PRESETS in frontend/src/components/StreakFinder.jsx. A preset here that the
#: page cannot ask for is a board nobody reads; one there and missing here is a filter
#: that takes three and a half minutes, which is what this is fixing.
STREAK_PRESETS = ((5, 4), (5, 5), (10, 7), (10, 8), (10, 9), (10, 10), (15, 11), (20, 15))

#: The metrics worth prebuilding. `team` is the default and `shots` is the other one the
#: metric control offers — both were reported. `conceded`, `match` and the shots variants
#: stay live for now: each one added is another board in the nightly pass, and these two
#: are what the page opens on.
STREAK_SUBJECTS_CACHED = ("team", "shots")


def _streak_screen_name(side: str, window: int, min_hits: int, subject: str) -> str:
    """The screen holding one filter combination, or None when it is not prebuilt.

    The three ORIGINAL names are kept exactly as they were — /api/health's
    `screens_fresh` keys are read by things outside this file, and renaming the home
    board to fit a scheme would shift them for no gain.
    """
    if (window, min_hits) == (5, 5) and subject == "team" and side in STREAK_SCREENS:
        return STREAK_SCREENS[side]
    if (window, min_hits) not in STREAK_PRESETS or subject not in STREAK_SUBJECTS_CACHED:
        return None
    if side not in STREAK_SCREENS:
        return None
    return f"streaks:{side}:{window}-{min_hits}:{subject}"


def _screen_streaks_for(side: str, window: int = 5, min_hits: int = 5,
                        subject: str = "team"):
    """A builder for one combination. Closed over its arguments rather than registered by
    hand, so they cannot drift apart between boards — which is the exact class of bug
    this whole block exists to fix.

    `min_line` follows the subject because the ladders do: a shots run starts at 9 where
    a corner run starts at 3, and prebuilding a shots board with the corner floor would
    cache a board the page never asks for. It must match MIN_LINE in
    frontend/src/lib/streakMetrics.js.
    """
    min_line = 9 if subject in ("shots", "shots_conceded") else 3

    async def build():
        return await streaks(league_id="all", side=side, window=window,
                             min_hits=min_hits, min_line=min_line, direction="over",
                             subject=subject, user={})
    return build


async def _screen_oddities():
    # Takes no parameters at all, so there is exactly one shape of it and the guard in
    # oddities_survey needs no conditions beyond _cache_ok().
    return await oddities_survey(user={})


async def _screen_browse():
    """The front door's own payload, exactly as the home page asks for it on first paint.

    THE ONE HEAVY BOARD THAT WAS NEVER CACHED, and it is the page everybody lands on.
    Every other screen here has been served from a prebuilt payload for months; browse
    rebuilt itself from scratch on every single request, and on 14 Oct that stopped
    fitting inside a minute — the home page showed no fixtures at all and /api/browse
    answered nothing, while /api/leagues read the same database in 0.3s and /api/health
    reported db:true, scheduler running and every other screen fresh.

    WHY IT IS CONSTANT COST, which is what made it look like a hang rather than a cost
    problem: the expensive half runs BEFORE the window filter. Every team is fetched and
    every team's every match is walked to build league_par, whatever `days` was asked for
    — so days=1 and days=7 timed out identically, and a cost curve that should have risen
    with the window came back flat. A flat curve is normally the signature of something
    stuck, and reading it that way is what cost two probes.

    The arguments MUST match the guard in browse() exactly, or the page asks for one
    payload and the cache holds another — a miss on every request. The streak board had
    exactly that bug beside this one: it cached side="home" while the endpoint defaulted
    to side="overall". It is fixed now; see STREAK_SCREENS.
    """
    return await browse(days=7, show="all", day=None, min_run=PANEL_MIN_RUN, user={})


async def _angle_rows(within_days: int = 2):
    """The streak board, with each row's FIXTURE evidence attached.

    ONE FUNCTION FOR THE PANEL AND THE SNAPSHOT. The panel filters on this evidence and the
    snapshot freezes it, so if they computed it separately the record would eventually be
    grading rows against a bar the page no longer applies — and nothing would say so.

    The two numbers added are the ones the streak itself cannot supply: how leaky this
    particular opponent is, measured against the league's own average, and how often that
    opponent scores first. The first is a bar. The second is context and nothing else —
    see angle_of_day, and test_chase_score for the five measurements behind that.
    """
    rows = await streaks(league_id="all", side="overall", window=5, min_hits=5,
                         threshold=None, min_line=3, within_days=within_days,
                         direction="over", subject="team", user={})
    if not rows:
        return rows
    teams = await _teams_scan({}, WIDE_TEAM_PROJECTION, TEAM_SCAN_CAP)
    by_id = {t["team_id"]: t for t in teams}
    # Corners won per game, by league. In aggregate a league's corners won and corners
    # conceded are the same pool, so this is the right yardstick for "concedes more than
    # most" — and it is the yardstick _all_mismatches already uses, deliberately.
    league_vals = {}
    for t in teams:
        league_vals.setdefault(t["league_id"], []).extend(m["corners_for"] for m in _src(t))
    league_avgs = {k: (sum(v) / len(v) if v else 5.0) for k, v in league_vals.items()}
    for r in rows:
        nf = r.get("next_fixture") or {}
        opp = by_id.get(nf.get("opponent_team_id"))
        opp_venue = "away" if nf.get("is_home") else "home"
        fh = fh_rate(opp, opp_venue) if opp else {"games": 0, "hits": 0}
        r["opp_fh_rate"] = (round(fh["hits"] / fh["games"] * 100)
                            if fh.get("games") else None)
        # THE BAR THE OPPONENT IS JUDGED AGAINST SPANS BOTH LEAGUES.
        #
        # `weak_opponent` asks whether this defence concedes more corners than most, and
        # "most" used to mean the STREAKING TEAM's league — correct for as long as both
        # sides were in it. In a cup tie they are not, and the comparison then reads every
        # low-corner league as full of strong defences and every high-corner one as leaky:
        # a Bundesliga side conceding 5.5 where the league average is 3.5 is genuinely
        # leaky, and judged against England's 7.0 bar it looks solid. That is a
        # corroboration bar silently measuring the wrong thing, on the card people pay for.
        opp_avg = league_avgs.get(opp["league_id"]) if opp else None
        r["support"] = angle_of_day.support_for(
            r, cups.blend(league_avgs.get(r["league_id"]), opp_avg, None))
        # Recorded on the row so a FROZEN snapshot says the pick was a cup tie. The record
        # is the only thing that can eventually answer whether cross-league picks land at
        # the same rate as domestic ones, and it can only answer it if it was written down
        # at the time — going back and deriving it later is survivorship bias.
        r["support"]["cross_league"] = bool(nf.get("cross_league"))
    return rows


async def _screen_angle_board():
    """The scan behind the angle panel — the snapshot's own call, two days wide.

    TWO DAYS, THEN FILTERED TO TODAY, rather than asking for one. `within_days` counts from
    now, so a one-day window drops a game kicking off at 20:00 whenever the scan happens
    to run after 20:00 the day before, and keeps one at 00:30 tomorrow. The day boundary
    the reader means is a London calendar date, so the window is taken wide and the date is
    applied exactly.
    """
    # SIX DAYS, BECAUSE THE WEEKEND CARD LOOKS FIVE AHEAD. It was two, which was right when
    # the panel was a single day and silently wrong the moment it became a card: Wednesday's
    # weekend card runs to Monday, and a two-day scan would have returned an empty card
    # every week without erroring once.
    return await _angle_rows(within_days=6)


async def _screen_trends():
    # The Streaks page's opening tab, as the frontend asks for it on first paint — see
    # WINDOWS/METRICS/SIDES defaults in frontend/src/components/TrendFinder.jsx. Any other
    # combination of those knobs still computes live, off the warmed memo.
    return await trends(league_id="all", window=5, metric="total", side="overall", user={})


async def _screen_top_teams():
    return await top_corner_teams(side="overall", window=0, limit=TOP_TEAMS_LIMIT,
                                  league_id="all", user={})


async def _screen_best_bets():
    return await best_bets(user={})


async def _screen_combined():
    return await _combined_rows(within_days=7, user={})


async def _screen_fixture_board():
    # days=3 mirrors the home page's default tab, not this endpoint's own default
    return await fixture_board(days=3, user={})


# Canonical payloads — these mirror what the frontend requests on first paint.
SCREENS = {
    "best_bets": _screen_best_bets,
    "fixture_board": _screen_fixture_board,
    "chase": _screen_chase,
    "mismatches": _screen_mismatches,
    # EVERY WINDOW x RUN THE PERFECT GAMES PAGE OFFERS. Six boards that share the team
    # scan `mismatches` above already makes — see PERFECT_PRESETS for the 235 seconds
    # this replaces.
    **{_perfect_screen_name(d, h): _screen_perfect_games_for(d, h)
       for (d, h) in PERFECT_PRESETS},
    # THE THREE WINDOWS THE PROJECTED PAGE OPENS ON. One scan each, shared with every
    # other board in the pass through _teams_scope. See PROJECTION_PRESETS for the 280
    # seconds this replaces, and for why the four sorts are not four boards.
    **{_projection_screen_name(d): _screen_projections_for(d)
       for d in PROJECTION_PRESETS},
    # THE VALUE TAB'S FIRST PAINT. The one board on the site that is the paid product, and
    # the one that answered a spinner. See VALUE_SCREEN.
    VALUE_SCREEN: _screen_value_board,
    # EVERY VENUE x PRESET x CACHED SUBJECT, which is 48 boards where it used to be 3.
    # See STREAK_PRESETS for the measurement that made three indefensible and for why
    # 48 costs one team scan rather than 48.
    **{_streak_screen_name(side, w, h, subj): _screen_streaks_for(side, w, h, subj)
       for side in STREAK_SCREENS
       for (w, h) in STREAK_PRESETS
       for subj in STREAK_SUBJECTS_CACHED},
    # THE HOME PAGE. Last to be added and the one that mattered most — see _screen_browse.
    "browse": _screen_browse,
    "angle_board": _screen_angle_board,
    "top_teams": _screen_top_teams,
    # The Streaks page's opening tab, which until now computed live on every visit.
    "trends": _screen_trends,
    # The whole-database superlatives behind the daily post. One shape, no parameters.
    "oddities": _screen_oddities,
    # Quick Scan + Streaks + Perfect Games together, for the week ahead.
    "combined": _screen_combined,
}


def _iso_to_dt(value) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


async def _data_version() -> Optional[str]:
    """What a screen's contents actually depend on: the team data AND the prices.

    IT USED TO BE THE LEAGUE SYNC ALONE, and that left every board an hour or more out of
    date on the one number people act on. A screen is stale only when this string changes,
    so a board built at 08:15 stayed "fresh" until the next rebuild however many prices
    arrived in between — and prices arrive hourly, plus every manual fetch. A full scan
    could price forty fixtures at lunchtime and the Streaks page would still show them
    unpriced at seven in the evening, which reads as "the site never fetched the odds".

    TRUNCATED TO THE HOUR, because the alternative is a rebuild on every write. The odds
    passes run hourly, so an hour is the real resolution of the thing being tracked, and
    at this grain a screen goes stale at most once an hour. The rebuild that follows is
    the background one — see _screen — so nobody waits for it either way.
    """
    newest = await db.leagues.find({}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    synced = (newest[0].get("synced_at") if newest else None) or ""
    # BEST EFFORT, because this decides whether a cached page may be served and must
    # never be the reason one cannot be. A store that is missing or unreachable falls
    # back to the league version alone — the behaviour before prices were tracked here —
    # rather than raising out of a function every board calls.
    at = ""
    try:
        priced = await db.odds_feed.find({}, {"_id": 0, "fetched_at": 1}) \
            .sort("fetched_at", -1).limit(1).to_list(1)
        at = str((priced[0].get("fetched_at") if priced else "") or "")[:13]  # to the hour
    except Exception:                                         # noqa: BLE001
        logger.debug("no odds version available; screens keyed on the sync alone")
    return f"{synced}|{at}" if (synced or at) else None


async def _newest_price_at() -> Optional[datetime]:
    """When the most recent price was written, to the second.

    Best effort, for the same reason _data_version's odds half is: this decides whether a
    cached page may be served and must never be the reason one cannot be.
    """
    try:
        newest = await db.odds_feed.find({}, {"_id": 0, "fetched_at": 1}) \
            .sort("fetched_at", -1).limit(1).to_list(1)
    except Exception:                                         # noqa: BLE001
        logger.debug("no odds clock available; screens aged on the sync alone")
        return None
    return _iso_to_dt(newest[0].get("fetched_at")) if newest else None


async def _screen_is_stale(doc: dict) -> bool:
    if doc.get("schema") != SCREEN_SCHEMA:
        return True
    version = await _data_version()
    if version and doc.get("data_version") != version:
        return True
    built = _iso_to_dt(doc.get("built_at"))
    if not built:
        return True
    # A PRICE WRITTEN AFTER THIS WAS BUILT MAKES IT STALE, compared exactly rather than
    # through the version string.
    #
    # _data_version truncates the odds clock to the hour, so a rebuild and a later write
    # inside the same hour produce the identical version and the screen stays marked
    # fresh holding pre-fetch prices. Seen directly: a fetch at 23:24 stored 3,922 lines
    # while all three streak screens, built 23:22-23:24, reported `fresh: true` and went
    # on serving a weekend with no prices on it. Truncation was chosen to avoid a rebuild
    # on every write, and this keeps that property for a better reason — a rebuild happens
    # only when a write genuinely postdates the build, which is exactly when one is owed.
    newest = await _newest_price_at()
    if newest and newest > built:
        return True
    return (datetime.now(timezone.utc) - built).total_seconds() > SCREEN_STALE_HOURS * 3600


def _retry_cooldown_left(cached: Optional[dict]) -> float:
    """Seconds still to wait before this screen may be built again. 0 means go ahead.

    Read from `last_attempt_at`, which `_build_screen` writes BEFORE it builds — so an
    attempt that never came back is indistinguishable from one that failed, which is
    exactly right. A killed process leaves no other trace.
    """
    at = _iso_to_dt((cached or {}).get("last_attempt_at"))
    if at is None:
        return 0.0
    waited = (datetime.now(timezone.utc) - at).total_seconds()
    return max(0.0, SCREEN_RETRY_COOLDOWN_MINUTES * 60 - waited)


async def _screen_exists(name: str) -> bool:
    """Whether a screen has a payload to serve, without asking for one.

    A DOCUMENT IS NOT A PAYLOAD: `_build_screen` stamps `last_attempt_at` before it
    builds, so a screen whose first build was killed leaves a row with the mark and
    nothing else. Only `built_at` marks a build that finished.
    """
    doc = await db.screens.find_one({"_id": name}, {"built_at": 1})
    return bool(doc and doc.get("built_at"))


async def _build_screen(name: str) -> dict:
    # STAMPED BEFORE THE BUILD, NOT AFTER, because the failure this guards against never
    # reaches an `after`. A build that is killed must still leave the mark that stops the
    # next worker repeating it; one that succeeds overwrites the whole document below.
    await db.screens.update_one(
        {"_id": name},
        {"$set": {"last_attempt_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    token = _building_screen.set(True)
    try:
        payload = await SCREENS[name]()
    finally:
        _building_screen.reset(token)
    doc = {"_id": name, "payload": payload, "schema": SCREEN_SCHEMA,
           "built_at": datetime.now(timezone.utc).isoformat(),
           "data_version": await _data_version()}
    await db.screens.update_one({"_id": name}, {"$set": doc}, upsert=True)
    return doc


async def _screen(name: str):
    """Cached payload. Stale is served at once and refreshed behind the request.

    A STALE SCREEN MUST NEVER BE REBUILT ON THE REQUEST PATH, and that is what this
    function used to do. The combined screen's build IS `_combined_rows`, which loads
    every team document five times over; measured against production it ran for 300
    seconds, dropped the connection and took every other endpoint on the site down with
    it. Once a build fails the screen stays stale, so the NEXT visitor runs the same
    doomed rebuild, and the next — the outage feeds itself.

    So a cached payload is returned immediately however old it is, and the rebuild is
    handed to a background task. What the reader loses is at most half a day of movement
    on a board the sync rebuilds nightly; what they gain is a page that answers. Only a
    screen that has NEVER been built blocks, because there is nothing else to send.

    The per-screen lock still matters: without it the first visitors after a sync would
    all miss together and each kick off the same full scan.

    A DOCUMENT IS NOT THE SAME THING AS A PAYLOAD, which matters since `_build_screen`
    stamps `last_attempt_at` before it builds: a screen whose first build was killed
    leaves a row with the mark and nothing else. Reading `payload` off that row is a
    KeyError on every request for the board, so what counts as cached is a payload rather
    than the presence of a row.
    """
    doc = await db.screens.find_one({"_id": name})
    cached = doc if (doc and doc.get("payload") is not None) else None
    if cached and not await _screen_is_stale(cached):
        return cached["payload"]
    if cached:
        _refresh_screen_later(name)
        return cached["payload"]
    # NEVER BUILT, so there is nothing to serve and this one has to block — but it must
    # not block on a build that has just been killed. Without this the first worker after
    # a crash runs the same doomed build, dies, and the one after it does it again; with
    # it, one board answers 503 for twenty minutes and the rest of the site stays up.
    left = _retry_cooldown_left(doc)
    if left > 0:
        raise HTTPException(
            status_code=503,
            detail=f"{name} is being rebuilt after a failed attempt; try again in "
                   f"{int(left // 60) + 1} min")
    lock = _screen_locks.setdefault(name, asyncio.Lock())
    async with lock:
        doc = await db.screens.find_one({"_id": name})  # may have been rebuilt while waiting
        if doc and doc.get("payload") is not None:
            return doc["payload"]
        return (await _build_screen(name))["payload"]


def _rows_within_days(rows: List[dict], within_days: int) -> List[dict]:
    """Board rows whose next fixture falls inside the window, as the live walk filters.

    THE SAME RULE, IN ONE PLACE, so the cached board can answer a windowed request. The
    live handler applied this at the end of its loop and the cache therefore could not
    serve any caller that passed `within_days` — which was every call from
    /api/share/rows, the request the daily post needs.

    A ROW WITH NO NEXT FIXTURE IS DROPPED, because the live path drops it (`if not nf:
    continue` under the same condition). Keeping it here would make the cached answer a
    superset of the live one, which is exactly the kind of near-match that reads as
    correct until somebody counts.
    """
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=within_days)
    out = []
    for r in rows or []:
        nf = r.get("next_fixture")
        if not nf or not nf.get("date"):
            continue
        dt = _iso_to_dt(nf["date"])
        if dt is None or dt < now or dt > horizon:
            continue
        out.append(r)
    return out


#: Screens with a rebuild already in flight, so a burst of visitors starts one, not fifty.
_refreshing: set = set()


def _refresh_screen_later(name: str) -> None:
    """Rebuild a stale screen off the request path, at most one at a time.

    FAILURE IS SWALLOWED ON PURPOSE. Nobody is waiting on this: the request it was
    started from has already been answered from the stale copy, and a build that dies
    must leave that copy in place rather than take anything down with it. The log line
    is how it is noticed.

    `_refreshing` STOPS TWO AT ONCE; THE COOLDOWN STOPS TWO IN A ROW. The set is enough
    for a build that raises, because the `finally` clears the name and the next visitor is
    owed a fresh go. It does nothing for a build that takes the process with it — the set
    lived in that process. So the cooldown is read from the screen row, which is the only
    thing that outlives the worker.
    """
    if name in _refreshing:
        return
    _refreshing.add(name)

    async def go():
        try:
            doc = await db.screens.find_one({"_id": name}, {"last_attempt_at": 1})
            left = _retry_cooldown_left(doc)
            if left > 0:
                # Checked HERE rather than before the task is created so the read is off
                # the request path too: the point of this function is that a visitor who
                # finds a stale screen pays nothing for the rebuild, and a database round
                # trip is not nothing on a tenth of a CPU.
                logger.warning("screen rebuild skipped, %ds of cooldown left: %s",
                               int(left), name)
                return
            await _build_screen(name)
            logger.info("screen refreshed in the background: %s", name)
        except Exception:                                     # noqa: BLE001
            logger.exception("background screen rebuild failed: %s", name)
        finally:
            _refreshing.discard(name)

    try:
        asyncio.get_running_loop().create_task(go())
    except RuntimeError:                                      # no loop: nothing to do
        _refreshing.discard(name)


#: True while a rebuild pass is running, so a second caller joins rather than stacks.
#:
#: The endpoint below takes no authentication — `get_current_user` never refuses, it
#: returns the guest — so without this two visitors could each start a full pass over 67
#: boards, each holding its own copy of every team document on a tenth of a CPU.
_rebuilding_screens = False


async def _rebuild_screens(names: Optional[List[str]] = None) -> dict:
    # ONE TEAM SCAN FOR THE WHOLE PASS, which is what makes 48 streak boards cost about
    # what 3 did. Without this each board repeats the same `find` over every team
    # document — the expensive half by far: all leagues, 5/5 overall, cached 10.1s
    # against 213.8s uncached for the identical 226 rows.
    #
    # `names` NARROWS THE PASS, and exists because the whole pass cannot finish inside a
    # request. 67 boards do not fit in Render's 300-second gateway window: on 19 December
    # the pass was cut at exactly 300.2s and `projections_3d`, `projections_7d` and
    # `projections_14d` — registered that morning, never built — were still unbuilt after
    # it, while the other 64 carried build times from earlier runs. A board that is never
    # reached is a board that blocks its page forever, so a targeted pass is the only way
    # to build a newly registered screen without waiting for the nightly job.
    #
    # The note on _teams_scope warns that sharing pins one copy in memory for the
    # duration instead of freeing it per board. True, and it is why this was left alone
    # while the instance was restarting under load. The peak is unchanged though: it is
    # ONE scan either way, and every uncached request already holds exactly that for as
    # long as it runs. This holds it longer, not more.
    global _rebuilding_screens
    wanted = [n for n in SCREENS if names is None or n in set(names)]
    _rebuilding_screens = True
    try:
        with _teams_scope():
            out = {}
            for name in wanted:
                try:
                    await _build_screen(name)
                    out[name] = "ok"
                except Exception as exc:                      # noqa: BLE001
                    logger.exception("screen build failed: %s", name)
                    out[name] = f"error: {exc}"
    finally:
        _rebuilding_screens = False
    logger.info("screens rebuilt: %s", out)
    return {"rebuilt": out, "at": datetime.now(timezone.utc).isoformat()}


@api_router.post("/screens/rebuild")
async def screens_rebuild(names: Optional[str] = None, background: bool = False,
                          user: dict = Depends(get_current_user)):
    """Rebuild the prebuilt boards. Every board by default, as the nightly job calls it.

    `names` is a comma-separated subset, and `background` answers at once and builds off
    the request path. Both exist for the same reason: THE WHOLE PASS DOES NOT FIT IN A
    REQUEST. See _rebuild_screens — 67 boards were cut at 300.2s by the gateway and the
    three newest were never reached, so the Projected page kept blocking on a screen that
    could only ever be built by the nightly job.

    AN UNKNOWN NAME IS AN ERROR, not a silent no-op. A typo would otherwise answer "ok"
    with an empty list, which reads exactly like a successful rebuild.
    """
    wanted = None
    if names:
        wanted = [n.strip() for n in names.split(",") if n.strip()]
        unknown = [n for n in wanted if n not in SCREENS]
        if unknown:
            raise HTTPException(status_code=400,
                                detail=f"No such screen: {', '.join(sorted(unknown))}")
    if not background:
        return await _rebuild_screens(wanted)
    # Already running: say so rather than stacking a second pass, which on a tenth of a
    # CPU is how one slow board becomes an outage.
    if _rebuilding_screens:
        return {"scheduled": [], "busy": True,
                "at": datetime.now(timezone.utc).isoformat()}
    try:
        asyncio.get_running_loop().create_task(_rebuild_screens(wanted))
    except RuntimeError:                                      # no loop: nothing to do
        raise HTTPException(status_code=503, detail="No event loop to build on")
    return {"scheduled": wanted or list(SCREENS), "busy": False,
            "at": datetime.now(timezone.utc).isoformat()}


@api_router.get("/screens/status")
async def screens_status(user: dict = Depends(get_current_user)):
    version = await _data_version()
    docs = {d["_id"]: d for d in await db.screens.find({}, {"payload": 0}).to_list(None)}
    return {"data_version": version,
            "screens": {name: {"built_at": (docs.get(name) or {}).get("built_at"),
                               "fresh": bool(docs.get(name)) and not await _screen_is_stale(docs[name])}
                        for name in SCREENS}}


# ---- Claude explainer — justify a model-flagged corner pick ----
try:
    import anthropic
except ImportError:  # keep the app importable; the endpoint reports 503 instead
    anthropic = None

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
EXPLAIN_MODEL = "claude-opus-5"
_anthropic_client = None


def _llm():
    """One shared async client, built on first use. None when unconfigured."""
    global _anthropic_client
    if _anthropic_client is None and anthropic and ANTHROPIC_API_KEY:
        _anthropic_client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)
    return _anthropic_client


_explain_calls = defaultdict(deque)  # per-user timestamps for LLM rate limiting


class ExplainReq(BaseModel):
    key: str
    team: str
    opponent: str
    league: str = ""
    is_home: bool = True
    line: int
    team_for: float
    opp_conceded: float
    lam: float
    prob: float
    fair_odds: float
    team_shots: Optional[float] = None
    fh_goal_rate: Optional[float] = None


@api_router.post("/explain")
async def explain_pick(req: ExplainReq, user: dict = Depends(get_current_user)):
    # derive the cache key server-side from the actual stats (ignore client key to prevent poisoning)
    import hashlib
    sig = f"{req.team}|{req.opponent}|{req.line}|{round(req.team_for,1)}|{round(req.opp_conceded,1)}|{round(req.lam,1)}|{round(req.prob)}"
    ckey = hashlib.md5(sig.encode()).hexdigest()
    cached = await db.explanations.find_one({"_id": ckey}, {"_id": 0})
    if cached:
        return {"explanation": cached["text"], "cached": True}
    client = _llm()
    if client is None:
        raise HTTPException(status_code=503, detail="Explainer not configured (set ANTHROPIC_API_KEY)")
    # light per-user throttle on uncached (paid) calls
    now_ts = datetime.now(timezone.utc).timestamp()
    bucket = _explain_calls[user["user_id"]]
    while bucket and now_ts - bucket[0] > 60:
        bucket.popleft()
    if len(bucket) >= 20:
        raise HTTPException(status_code=429, detail="Too many explanations — please wait a moment.")
    bucket.append(now_ts)
    venue = "at home" if req.is_home else "away"
    extra = ""
    if req.team_shots is not None:
        extra += f"\n- {req.team} average shots/game: {req.team_shots:.1f}"
    if req.fh_goal_rate is not None:
        extra += f"\n- {req.team} scores a first-half goal in {round(req.fh_goal_rate * 100)}% of games"
    prompt = (
        f"Fixture: {req.team} vs {req.opponent} ({req.league}), {req.team} playing {venue}.\n"
        f"Model read on the '{req.team} {req.line}+ team corners' market:\n"
        f"- {req.team} wins {req.team_for:.1f} corners/game (recent form)\n"
        f"- {req.opponent} concedes {req.opp_conceded:.1f} corners/game\n"
        f"- Projected corners (lambda) for {req.team}: {req.lam:.1f}\n"
        f"- Model probability of {req.line}+: {req.prob:.0f}%  (fair odds {req.fair_odds:.2f}){extra}\n\n"
        f"Explain in 2 short sentences WHY this is a strong corner angle, in plain punter language. "
        f"Reference the concrete numbers. Do not invent stats, injuries or news. No preamble, no disclaimer."
    )
    try:
        resp = await client.beta.messages.create(
            model=EXPLAIN_MODEL,
            # deliberately short answer; low effort keeps a per-pick endpoint cheap
            max_tokens=2000,
            output_config={"effort": "low"},
            # on a policy decline, the API re-runs the request on a fallback model
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system="You are a sharp, concise football corners betting analyst. "
                   "You only use the numbers provided.",
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.RateLimitError:
        raise HTTPException(status_code=429, detail="Explainer busy — try again shortly.")
    except anthropic.APIStatusError as e:
        logger.error("explain LLM error %s: %s", e.status_code, e.message)
        raise HTTPException(status_code=502, detail="Could not generate explanation")
    except anthropic.APIConnectionError as e:
        logger.error("explain LLM connection error: %s", e)
        raise HTTPException(status_code=502, detail="Could not generate explanation")

    if resp.stop_reason == "refusal":
        logger.warning("explain refused (%s)", getattr(resp.stop_details, "category", None))
        raise HTTPException(status_code=502, detail="Could not generate explanation")
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if not text:
        logger.error("explain returned no text (stop_reason=%s)", resp.stop_reason)
        raise HTTPException(status_code=502, detail="Could not generate explanation")
    await db.explanations.update_one(
        {"_id": ckey},
        {"$set": {"_id": ckey, "text": text, "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"explanation": text, "cached": False}


# ---- the corner assistant — a question answered from this site's own data ----------------
#
# WHY A TOOL LOOP AND NOT A SEARCH. There is nothing to search: every answer a reader
# wants is already a computed figure on a board here. So the model gets five narrow tools
# (assistant.TOOLS), each returning a few hundred tokens, and its job is to choose one and
# read the result out. It has no knowledge of its own to fall back on, which is the point.
#
# AND IT DOES NOT PICK. `value_board` hands back rows this app has already ranked and
# already filtered by the posting rules; naming a bet here is reading that order out, not
# forming a view. See assistant.py.

ASSISTANT_MODEL = "claude-sonnet-5-5"

#: Hard stop on one conversation's tool calls. A loop that cannot terminate is a loop that
#: bills, and five is already more tools than any of these questions needs.
ASSISTANT_MAX_TURNS = 5

#: Per-question ceiling, separate from the monthly one. Catches a single pathological
#: question before it eats a month, which a monthly cap alone only reports afterwards.
ASSISTANT_MAX_USD_PER_ASK = 0.25


class AskReq(BaseModel):
    question: str
    #: Prior turns, so a follow-up ("and away?") works. Trimmed server-side — a client
    #: that sent its whole history would be choosing how much we get billed.
    history: List[dict] = []


def _month_key(now: Optional[datetime] = None) -> str:
    n = now or datetime.now(timezone.utc)
    return f"{n.year:04d}-{n.month:02d}"


async def _assistant_spent(user_id: str) -> dict:
    """What this member has spent this calendar month.

    IN MONGO, NOT IN MEMORY. The explainer's throttle above is an in-process deque: it
    resets on every Render restart and each worker keeps its own, so as a spend cap it
    would be decorative. A cap has to survive a redeploy to be a cap.
    """
    doc = await db.assistant_usage.find_one(
        {"_id": f"{user_id}:{_month_key()}"}, {"_id": 0}) or {}
    return {"usd": float(doc.get("usd") or 0.0), "questions": int(doc.get("questions") or 0)}


async def _assistant_charge(user_id: str, usd: float, tokens: dict) -> None:
    await db.assistant_usage.update_one(
        {"_id": f"{user_id}:{_month_key()}"},
        {"$inc": {"usd": round(usd, 6), "questions": 1,
                  "input_tokens": int(tokens.get("input_tokens") or 0),
                  "output_tokens": int(tokens.get("output_tokens") or 0)},
         "$set": {"user_id": user_id, "month": _month_key(),
                  "last_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)


#: A short memory of the checked board, so one conversation does not rebuild it per
#: question. In-process and per-worker, which is fine for a CACHE and would not be for the
#: spend cap — a cache that forgets costs a rebuild, a cap that forgets costs money.
_assistant_board: Dict[tuple, tuple] = {}
_ASSISTANT_BOARD_TTL = 600.0


async def _assistant_checked_board(within_days: int, min_ev: float) -> List[dict]:
    """The verified board, cached for ten minutes.

    WHY THIS IS NOT JUST `await verified_card(...)`. That call checks every priced rung
    across the window, and the widest form of it — seven days with no EV floor, which is
    what showing a fixture's REFUSED lines needs — is among the slowest things this app
    does. Called straight from a tool, it is a bot that appears to hang. The sync rebuilds
    the underlying prices on its own clock, so ten minutes of staleness costs a reader
    nothing they would notice and saves a rebuild per question.
    """
    key = (int(within_days), round(float(min_ev), 1))
    now = datetime.now(timezone.utc).timestamp()
    hit = _assistant_board.get(key)
    if hit and now - hit[0] < _ASSISTANT_BOARD_TTL:
        return hit[1]
    card = await verified_card(within_days=within_days, min_ev=min_ev,
                               include_fails=True, user={"user_id": "assistant"})
    rows = card.get("rows") or []
    _assistant_board[key] = (now, rows)
    # Two keys is all any question needs; more than that is a leak, not a cache.
    for stale in [k for k, v in _assistant_board.items() if now - v[0] > _ASSISTANT_BOARD_TTL]:
        _assistant_board.pop(stale, None)
    return rows


async def _assistant_tool(name: str, args: dict) -> dict:
    """Run one tool and return the SMALL payload the model sees.

    Every branch here reuses a function the site already runs — `verified_card` for the
    board, `verified.venue_games` for a record, `_upcoming_for_team` for fixtures — so a
    figure the assistant states is the same figure the page states. A second computation
    here is how the bot and the board end up disagreeing in front of a member.
    """
    if name == "find_team":
        q = str(args.get("name") or "").strip()
        if len(q) < 2:
            return {"matches": [], "note": "name too short to search"}
        rows = await db.teams.find(
            {"name": {"$regex": re.escape(q), "$options": "i"}},
            {"_id": 0, "team_id": 1, "name": 1, "league_id": 1}).to_list(12)
        leagues = {l["league_id"]: l.get("name", "")
                   for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}
        return {"matches": [{"team_id": r["team_id"], "name": r.get("name", ""),
                             "league": leagues.get(r.get("league_id"), "")} for r in rows],
                "note": "" if rows else f"no team on file matching {q}"}

    if name == "team_corner_record":
        tid = str(args.get("team_id") or "")
        team = await db.teams.find_one({"team_id": tid}, {"_id": 0})
        if not team:
            return {"note": "no such team id — call find_team first"}
        venue = str(args.get("venue") or "overall")
        src = _src(team)
        games = (src if venue == "overall"
                 else verified.venue_games(src, is_home=(venue == "home")))
        league = await db.leagues.find_one({"league_id": team.get("league_id")},
                                          {"_id": 0}) or {}
        return assistant.shape_team_record(
            team.get("name", ""), int(args.get("line") or 0), venue, games,
            league_avg=league.get("avg_corners"), team_id=tid,
            pick=str(args.get("counting") or "won"))

    if name == "value_board":
        within = max(1, min(int(args.get("within_days") or 1), 7))
        rows = await _assistant_checked_board(within, daily_card.MIN_EV)
        raw = args.get("min_odds")
        floor = float(raw) if isinstance(raw, (int, float)) else None
        if floor:
            rows = [r for r in rows if (daily_card.rung_price(r) or 0) >= floor]
        label = "today" if within == 1 else f"the next {within} days"
        # THE ORDER IS THE CALLER'S TO ASK FOR, not the model's to apply. An unknown value
        # falls back to the site's ranking rather than erroring: the worst case is then a
        # board in its default order, which is the order the reader would have got anyway.
        order = str(args.get("sort") or "board")
        if order not in assistant.BOARD_ORDERS:
            order = "board"
        return assistant.shape_value_board(rows, day_label=label, sort=order)

    if name == "fixture_corner_lines":
        fid = str(args.get("fixture_id") or "")
        fx = await db.fixtures.find_one({"fixture_id": fid}, {"_id": 0})
        if not fx:
            return {"note": "no such fixture id — call value_board or team_fixtures first"}
        # Taken off the checked board rather than re-priced: get_fixture_model takes
        # seconds per fixture on this container, and a bot that stalls is not a feature.
        #
        # THE WINDOW IS THE FIXTURE'S OWN, not a flat seven days. A game tomorrow needs a
        # two-day board; asking for seven to answer about tomorrow is paying for five days
        # of other people's fixtures on the slowest call this app makes.
        ko = _iso_to_dt(fx.get("date"))
        days = 1
        if ko:
            days = max(1, min((ko - datetime.now(timezone.utc)).days + 1, 7))
        # No EV floor, because a REFUSED line is part of the answer — see shape_fixture_lines.
        rungs = [r for r in await _assistant_checked_board(days, -100.0)
                 if r.get("fixture_id") == fid]
        if not rungs:
            return {"note": f"no priced corner lines stored for {fid} right now",
                    "link": f"{assistant.SITE}/fixture/{fid}"}
        league = await db.leagues.find_one({"league_id": fx.get("league_id")},
                                          {"_id": 0}) or {}
        return assistant.shape_fixture_lines(
            fx.get("home_name", ""), fx.get("away_name", ""),
            league.get("name", ""), fx.get("date"), rungs, fixture_id=fid)

    if name == "team_fixtures":
        tid = str(args.get("team_id") or "")
        team = await db.teams.find_one({"team_id": tid}, {"_id": 0})
        if not team:
            return {"note": "no such team id — call find_team first"}
        now = datetime.now(timezone.utc)
        rows = await db.fixtures.find(
            {"$or": [{"home_team_id": tid}, {"away_team_id": tid}]},
            {"_id": 0}).to_list(500)
        upcoming = _upcoming_for_team(rows, tid, now, now + timedelta(days=TEAM_PAGE_DAYS))
        return assistant.shape_fixtures(team.get("name", ""), upcoming)

    # An unknown name is the model inventing a tool. Said back as an error rather than
    # raised, so the loop can correct itself instead of the request dying.
    return {"error": f"no tool named {name}"}


@api_router.post("/assistant")
async def ask_assistant(req: AskReq, user: dict = Depends(require_member)):
    """Ask a question about corners and get it answered from this site's own numbers.

    MEMBERS ONLY, AND CAPPED PER MEMBER PER MONTH. Every answer costs real money and the
    cost is driven by the reader, not by us, so the cap is the promise that the feature
    cannot outrun a subscription. It is checked BEFORE the call and charged after, from
    the response's own usage block — an estimate would drift, because a tool loop re-sends
    its history each turn and bills several times the tokens the question contains.
    """
    question = (req.question or "").strip()
    if not 2 <= len(question) <= 500:
        raise HTTPException(status_code=400, detail="Ask a question between 2 and 500 characters.")
    client = _llm()
    if client is None:
        raise HTTPException(status_code=503, detail="Assistant not configured (set ANTHROPIC_API_KEY)")

    uid = user["user_id"]
    spent = await _assistant_spent(uid)
    if spent["usd"] >= assistant.MONTHLY_CAP_USD:
        raise HTTPException(
            status_code=402,
            detail=f"You have used this month's assistant allowance "
                   f"({spent['questions']} questions). It resets on the 1st.")

    # The client's history is trimmed and rebuilt from text only: a client that could
    # post arbitrary assistant turns could put words in the model's mouth, and one that
    # could post arbitrary tool results could put false numbers in an answer.
    messages: List[dict] = []
    for m in (req.history or [])[-6:]:
        role = m.get("role")
        text = str(m.get("content") or "")[:2000]
        if role in ("user", "assistant") and text:
            messages.append({"role": role, "content": text})
    if messages and messages[-1]["role"] == "user":
        messages.pop()
    messages.append({"role": "user", "content": question})

    tools = [{**t, "strict": True} for t in assistant.TOOLS]
    cost, tokens, used = 0.0, {"input_tokens": 0, "output_tokens": 0}, []

    for _turn in range(ASSISTANT_MAX_TURNS):
        try:
            resp = await client.beta.messages.create(
                model=ASSISTANT_MODEL,
                max_tokens=1500,
                # Low effort on purpose: the reasoning this needs is "which tool", and
                # paying for more would not make a counted record any more true.
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=assistant.SYSTEM,
                tools=tools,
                messages=messages,
            )
        except anthropic.RateLimitError:
            raise HTTPException(status_code=429, detail="Assistant busy — try again shortly.")
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            logger.error("assistant LLM error: %s", e)
            raise HTTPException(status_code=502, detail="Could not answer that right now")

        cost += assistant.usd_cost(resp.usage, ASSISTANT_MODEL)
        tokens["input_tokens"] += getattr(resp.usage, "input_tokens", 0) or 0
        tokens["output_tokens"] += getattr(resp.usage, "output_tokens", 0) or 0

        if resp.stop_reason == "refusal":
            await _assistant_charge(uid, cost, tokens)
            raise HTTPException(status_code=502, detail="Could not answer that one.")

        if resp.stop_reason != "tool_use":
            text = "".join(b.text for b in resp.content if b.type == "text").strip()
            await _assistant_charge(uid, cost, tokens)
            if not text:
                raise HTTPException(status_code=502, detail="Could not answer that right now")
            left = assistant.MONTHLY_CAP_USD - (spent["usd"] + cost)
            return {"answer": text, "tools_used": used,
                    "cost_usd": round(cost, 5),
                    "allowance_left_pct": max(0, round(left / assistant.MONTHLY_CAP_USD * 100)),
                    "truncated": resp.stop_reason == "max_tokens"}

        # A single question that has already cost this much is pathological; stop it here
        # rather than let the monthly cap report it after the fact.
        if cost >= ASSISTANT_MAX_USD_PER_ASK:
            await _assistant_charge(uid, cost, tokens)
            raise HTTPException(status_code=400,
                                detail="That question needed more digging than one answer allows "
                                       "— try asking about one team or one game.")

        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if block.type != "tool_use":
                continue
            if block.name not in assistant.TOOL_NAMES:
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": _json.dumps({"error": "no such tool"}),
                                "is_error": True})
                continue
            used.append(block.name)
            try:
                payload = await _assistant_tool(block.name, dict(block.input or {}))
                is_err = False
            except Exception as e:  # a broken tool must not kill the turn
                logger.exception("assistant tool %s failed", block.name)
                payload, is_err = {"error": f"{block.name} failed"}, True
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": _json.dumps(payload, default=str), "is_error": is_err})
        # All results in ONE user message: splitting them teaches the model to stop
        # making parallel calls.
        messages.append({"role": "user", "content": results})

    await _assistant_charge(uid, cost, tokens)
    raise HTTPException(status_code=400,
                        detail="Could not settle that one — try asking about one team or one game.")


@api_router.get("/assistant/allowance")
async def assistant_allowance(user: dict = Depends(require_member)):
    """What is left this month, so the UI can say so before a member hits the wall."""
    spent = await _assistant_spent(user["user_id"])
    left = max(0.0, assistant.MONTHLY_CAP_USD - spent["usd"])
    return {"questions_asked": spent["questions"],
            "allowance_left_pct": round(left / assistant.MONTHLY_CAP_USD * 100),
            "exhausted": left <= 0,
            "configured": _llm() is not None}


def model_lambda(model: str, team_for: float, opp_against: float,
                 team_shots: float = 0.0, league_shots: float = 0.0, team_fh: float = 0.5,
                 team_blocked: float = 0.0, league_blocked: float = 0.0,
                 blocked_weight: float = V3_BLOCKED_WEIGHT) -> float:
    """Expected team corners.
    v1 = corner form only.
    v2 = + shots-intent x first-half-goal form (matches the tuned production formula).
    v3 = v2 with the shots-intent term SWAPPED for blocked-shots intent (candidate).

    v3 FALLS BACK TO v2 when a team has no blocked-shots history. Blocked shots only
    exist as far back as the backfill reached, while shots are on every cached fixture,
    so without this a team short on blocked data would price off bare corner form —
    losing the first-half-goal term too, and coming out WORSE than the model it is
    meant to replace. The backtester skips those rows, so it would never show it."""
    base = (team_for + opp_against) / 2.0
    form = 1.0 + 0.03 * (team_fh - 0.5)
    if model == "v3" and league_blocked > 0 and team_blocked > 0:
        return base * _intent(team_blocked, league_blocked, blocked_weight) * form
    if model in ("v2", "v3") and league_shots > 0 and team_shots > 0:
        return base * _intent(team_shots, league_shots, 0.10) * form
    return base


def _backtest_summary(stats: dict, lines: List[int]) -> dict:
    out_lines, total_brier, total_n, gaps = [], 0.0, 0, []
    for L in lines:
        s = stats[L]
        if s["n"] == 0:
            continue
        gap = round(abs(s["pred"] - s["hit"]) / s["n"] * 100, 1)
        gaps.append(gap)
        out_lines.append({"line": L, "n": s["n"],
                          "model_prob": round(s["pred"] / s["n"] * 100, 1),
                          "actual_hit_rate": round(s["hit"] / s["n"] * 100, 1),
                          "calibration_gap": gap,
                          "brier": round(s["brier"] / s["n"], 4)})
        total_brier += s["brier"]; total_n += s["n"]
    return {"overall_brier": round(total_brier / total_n, 4) if total_n else None,
            "avg_calibration_gap": round(sum(gaps) / len(gaps), 2) if gaps else None,
            "lines": out_lines}


# ----------------------------- Tool runners (phone-operable) -----------------------------
# The analysis scripts are the one part of the workflow that needs a shell. These run them
# as subprocesses and store the output so the whole loop works from a browser.
#
# The app is PUBLIC (auth was removed), and backfill_shots.py spends API-Football credits,
# so these are gated behind TOOLS_TOKEN and are DISABLED unless that env var is set.
# Arguments are built from validated values only — never from raw user strings.

TOOLS_TOKEN = os.environ.get("TOOLS_TOKEN")
TOOL_SCRIPTS = {"backfill_shots": "backfill_shots.py", "measure_features": "measure_features.py",
                "measure_chase_board": "measure_chase_board.py",
                # Whether the trailing bias measure_game_state found can be predicted
                # before kick-off rather than only observed afterwards.
                "measure_chase_predictor": "measure_chase_predictor.py",
                # Whether game_state's verdict (chase spot / avoid) picks better spots,
                # replayed walk-forward through the same function the value board calls.
                "measure_chase_filter": "measure_chase_filter.py",
                # Whether "strong side away in a UEFA tie" beats the same strength gap
                # measured in domestic football, for the away side's UNDER.
                "measure_euro_away": "measure_euro_away.py",
                "measure_suppression": "measure_suppression.py",
                "measure_verified_window": "measure_verified_window.py",
                "measure_mismatch_board": "measure_mismatch_board.py",
                "night_results": "night_results.py",
                "measure_calibration": "measure_calibration.py",
                "calibration_report": "calibration_report.py",
                "audit_settlement": "audit_settlement.py",
                "audit_pick_lines": "audit_pick_lines.py",
                "audit_bets": "audit_bets.py",
                "audit_signups": "audit_signups.py",
                "watchlist": "watchlist.py",
                "press_board": "press_board.py",
                "browse_audit": "browse_audit.py",
                "chase_angle": "chase_angle.py",
                "history_export": "history_export.py",
                "ticker_feed": "ticker_feed.py",
                "backfill_fh": "backfill_fh.py",
                "backfill_goal_events": "backfill_goal_events.py",
                "probe_corner_halves": "probe_corner_halves.py",
                # CAN CORNER PRICES BE FETCHED INSTEAD OF TYPED IN.
                "probe_odds": "probe_odds.py",
                "probe_stat_types": "probe_stat_types.py",
                "probe_leagues": "probe_leagues.py",
                "measure_h2h": "measure_h2h.py",
                # The two harnesses written to answer questions nothing in the repo had
                # measured. They were never reachable from here, which is exactly why
                # neither had ever been run against real data.
                "backfill_goals": "backfill_goals.py",
                "tune_model": "tune_model.py",
                "tune_totals": "tune_totals.py",
                "measure_game_state": "measure_game_state.py",
                # HOW MANY LANDED, AND HOW MANY WOULD HAVE ONE LINE LOWER.
                "line_ladder": "line_ladder.py"}
TOOL_COOLDOWN = {"backfill_shots": 600, "measure_features": 120,
                 # Roughly doubled since the null run was added — it replays every cached
                 # fixture twice, once real and once synthetic.
                 "measure_chase_board": 300,
                 # Same shape of replay as the chase board, single pass (no null).
                 "measure_mismatch_board": 300,
                 # One pass over fixture_stats keeping five short histories per team, no
                 # null replay — measured at ~3s, the same shape as measure_game_state.
                 # Paced with the other read-only measures rather than the replays: the
                 # answer only moves when the sync adds finished games.
                 "measure_chase_predictor": 120,
                 # One pass over fixture_stats with a 40-game history per team; the
                 # answer only moves when the sync adds finished games.
                 "measure_chase_filter": 120,
                 # Same shape again, and the UEFA bucket only grows on a European
                 # matchweek, so there is even less reason to re-run it often.
                 "measure_euro_away": 120,
                 # Same shape again: one pass over fixture_stats with a venue history
                 # per team, and the answer only moves when the sync adds finished games.
                 "measure_suppression": 120,
                 # Same shape as chase_filter: one pass over fixture_stats with a 20-game
                 # venue history per team, and the answer only moves when the sync adds
                 # finished games.
                 "measure_verified_window": 120,
                 # One window query and two name lookups; the answer only moves
                 # when a game finishes and the sync catches up.
                 "night_results": 120,
                 "measure_calibration": 120,
                 "calibration_report": 120,
                 "audit_settlement": 120, "audit_pick_lines": 120,
                 "audit_bets": 120, "audit_signups": 120,
                 "watchlist": 120,
                 "press_board": 120,
                 "browse_audit": 120,
                 "chase_angle": 120,
                 "history_export": 300,
                 "ticker_feed": 120,
                 # Reads both ledgers and grades them. Cheap, but the answer only
                 # moves when a game finishes and the sync catches up.
                 "line_ladder": 120,
                 "backfill_fh": 120,
                 "backfill_goal_events": 600,
                 "probe_corner_halves": 600,
                 # Spends a call per sampled fixture, so it is paced like the
                 # other provider probes rather than like a read.
                 "probe_odds": 600,
                 "probe_stat_types": 600, "probe_leagues": 120,
                 # Reads the whole results cache. Cheap per row but the collection only
                 # grows, and the answer moves at the speed of the twice-daily sync.
                 "measure_h2h": 300,
                 # Both sweep every stored match. Long cooldowns because re-running one
                 # answers the same question with the same data — the reason to run it
                 # again is new matches, which arrive twice a day at most.
                 "tune_model": 900, "tune_totals": 900, "measure_game_state": 600,
                 "backfill_goals": 1800}    # seconds
# What a script with no entry above gets. It exists because a MISSING entry used to raise a
# bare KeyError inside the guard, which FastAPI served as a 500 — and the guard only reaches
# that line once a PREVIOUS run exists, so a newly added tool worked exactly once and then
# returned "Internal Server Error" for ever. The failure named nothing and pointed nowhere.
#
# A default is the safe degradation, not the answer: test_tool_registry requires every
# registered script to have an explicit cooldown, so nothing reaches production relying on
# this. It is here so the consequence of forgetting is a conservative wait rather than an
# endpoint that 500s.
TOOL_COOLDOWN_DEFAULT = 600
# mode -> (script, fixed argv, accepts --league). Modes are an enum precisely so
# nothing user-supplied ever reaches argv; --league is appended only after validation
# AND only for the scripts that actually take it — backfill_fh.py does not, and passing
# it would kill the run with an unrecognised-argument error.
MEASURE_MODES = {
    "features": ("measure_features", [], True),
    "sweep": ("measure_features", ["--sweep"], True),
    "game_state": ("measure_features", ["--game-state"], True),
    "chase_board": ("measure_chase_board", [], True),
    # CAN THE CHASE BE PREDICTED, as opposed to observed. game_state above found the
    # trailing bias and cannot be acted on: its buckets are decided by what happened in
    # the match being priced. This buckets on rates knowable BEFORE kick-off — how often
    # the opponent scores at all, how often this side concedes — and carries the falsified
    # first-half feature plus a random split as controls, so a gap can be told apart from
    # the harness inventing one.
    "chase_predictor": ("measure_chase_predictor", [], False),
    # DOES THE VALUE BOARD'S GAME-STATE LABEL WORK. game_state.side_verdict, replayed
    # walk-forward with a random control; until it separates, the board shows the label
    # and does not sort on it.
    "chase_filter": ("measure_chase_filter", [], False),
    # IS THE AWAY UNDER A EUROPEAN ANGLE OR AN AWAY-FAVOURITE ANGLE. chase_filter above
    # already found that a side 0.4+ goals a game better has its corners overrated by
    # 4.6-4.9 points, in domestic football. So a "strong side away in a UEFA tie" filter
    # has to beat the same bucket measured domestically before the competition has earned
    # a place in the rule, and this scores both on one population so they compare.
    "euro_away": ("measure_euro_away", [], False),
    # DO TWO TIGHT DEFENCES SUPPRESS THE TOTAL, OR IS IT THE STRENGTH GAP. The fixture
    # page prints a note when both sides concede below 0.85 of their league at the venue
    # they are about to play. "Both defences tight" and "one side is much better" travel
    # together -- Benfica v Braga was both -- and chase_filter already measured the second
    # at 4.6-4.9 points. So every bucket here is also cut by the gap band, and the note
    # only earns its place if a both-tight mismatch beats an ordinary mismatch.
    "suppression": ("measure_suppression", [], False),
    # SHOULD THE VERIFIED CARD READ 10 VENUE GAMES OR 20. `_src` hands it `real_matches`
    # (20 games, so ~10 a venue) while the fixture page's own panels read `history_matches`
    # (40, so ~20), and the two flip verdicts on real rows. Walk-forward, both windows
    # scored on an IDENTICAL population so the comparison is of the window and not of which
    # teams each one happened to admit, with a shuffle control.
    "verified_window": ("measure_verified_window", [], False),
    # IS THE PRINTED PROBABILITY HONEST. Distinct from `chase_board` above, which asks
    # whether the ORDER finds better spots; this asks whether the NUMBER is true. It
    # scores the published ledger against the model_prob frozen into each pick before
    # kick-off, then replays the same model over every cached fixture at three levels of
    # selection — so an overconfident model and an unlucky 44 games can be told apart,
    # which the ledger alone cannot do.
    "calibration": ("measure_calibration", [], True),
    # DOES A STATED PERCENTAGE COME TRUE THAT OFTEN. Distinct from `calibration` above,
    # which scores the Daily 2 LEDGER — a selection of the model's most confident opinions,
    # and therefore a measurement of the winner's curse as much as of the model. This reads
    # the nightly projection snapshots instead: every upcoming fixture, no quality bar,
    # both ends of the board, so there is no selection to explain away. It is also what
    # /evidence publishes, so running it is how you find out what the public page is about
    # to say before anybody else reads it.
    "calibration_table": ("calibration_report", [], True),
    # WAS EACH SETTLED PICK GRADED AGAINST THE RIGHT TEAM. Re-derives every pick's side
    # from TEAM IDS, which is an independent path from settlement._pick_side's name
    # matching — so it can catch a pick recorded with the opponent's corner count, which
    # settles cleanly and looks like a confident loss. Reads only; it never writes.
    "settlement_audit": ("audit_settlement", [], True),
    # WAS LAMBDA RIGHT FOR THE PICKS ACTUALLY PUBLISHED. Inverts each pick's
    # frozen probability back to the lambda that produced it and compares that
    # with the corners the team really won — the error in CORNERS rather than in
    # percentage points, which is what distinguishes a bad input from a bad line
    # rule. Reads db.picks only.
    "pick_line_audit": ("audit_pick_lines", [], True),
    # WHY IS EACH PENDING SLIP STILL PENDING. "Pending" on the Bets page covers a match not
    # played yet and a match played that the settler could not grade, and the page shows
    # them identically — so a wall of pending rows carries no information about whether the
    # site is working. Names a reason for every one, and separates a bug in our own join
    # (a string fixture id against an int-keyed cache) from corner data we simply do not
    # have. Reads db.bets and db.fixture_stats; runs across all users.
    # HOW MANY CORNER LINES LANDED, AND HOW MANY WOULD HAVE ONE LINE LOWER. The
    # counterfactual is free information — a lower line cannot win less often — so the
    # number that carries the finding is the MARGIN underneath it: winners clearing by 5
    # and 6 mean the lines were set too low, which calls for HIGHER ones. Also counts
    # what a match-total line would have done on the fixtures the board was already on,
    # which is the Barnsley v Cambridge 11-11 question asked with a denominator. Reads
    # db.streak_snapshots and db.posted_angles; writes nothing.
    "line_ladder": ("line_ladder", [], True),
    # DID THE MISMATCH BOARD'S PICKS LAND, AND WAS ITS PROBABILITY HONEST. The one board
    # with no run behind it — two averages above their league's, priced at the midpoint —
    # so lambda is the entire claim and a bad lambda moves the LINE, not just the stated
    # percentage. Replays the board walk-forward over every cached fixture, lists the
    # current month's rows with their results, and splits the residual home against away,
    # which is where the known home overstatement should show up if it is real. Reads
    # db.fixture_stats; writes nothing.
    "mismatch_board": ("measure_mismatch_board", [], True),
    # WHAT THE GAMES ACTUALLY PRODUCED, which nothing else here can answer. Every
    # board looks forward and is rebuilt from current records, so a fixture vanishes
    # the moment it kicks off and the corner counts it produced are unreachable from
    # the site. Reads db.fixture_stats; grades nothing and claims nothing.
    "night_results": ("night_results", [], True),
    "bet_audit": ("audit_bets", [], False),
    # DID ANYBODY TRY TO SUBSCRIBE AND NOT GET THROUGH. Prints the weekly signup window
    # first, in words, because SIGNUP_DAY defaults to Monday and a new visitor is always
    # offered a trial — so under the defaults new signups are Monday-only, which is by
    # design, invisible from outside, and the likeliest answer to the question. Then the
    # accounts that opened a checkout and never finished, and any Stripe event that failed
    # to apply. Reads db.users and db.billing_events; no Stripe calls.
    "signup_audit": ("audit_signups", [], False),
    # WHICH FIXTURES TO WATCH WHEN FOOTBALL COMES BACK. Looks past an international
    # break and ranks the restart's games by mismatch — not by streak, which is one
    # result from ending and so the wrong signal at three weeks' range. Produces a
    # watchlist for setting price alerts, never a card: nothing in the window is
    # priced yet, which is the whole premise.
    "watchlist": ("watchlist", [], True),
    # AN ATTACK IN FORM AGAINST A DEFENCE THAT CONCEDES NOTHING AWAY. The inverse of the
    # mismatch screen, which looks for a defence that leaks CORNERS: this looks for one
    # whose away goals-against column is empty, on the reading that such a side survives
    # by blocking and clearing rather than by keeping the ball — and a blocked shot is
    # where a corner comes from. Every figure on it is a venue split over a handful of
    # games, so thin rows are ranked apart rather than allowed to lead. Not measured
    # against a control, and says so on every run. Reads db.fixtures and db.teams.
    "press_board": ("press_board", [], True),
    # HOW MUCH THE FRONT DOOR'S FILTERS ACTUALLY KEEP. The streak filter on /browse
    # has been tuned three times on reasoning and never once on a count — it kept
    # everything, then kept ordinary sides, then came back nearly empty. This prints
    # the share each filter keeps and, as importantly, the runs the margin rule threw
    # away, broken down by subject, direction and venue. Reads db.teams and
    # db.fixtures. It counts what the filter does; it does not measure whether the
    # filter is right, which would need a control.
    "browse_audit": ("browse_audit", [], True),
    # A CORNER SIDE THAT LEAKS GOALS, against a solid winner that gives corners up.
    # The inverse premise to press_board: there, our attack cannot convert and the
    # pressure becomes corners; here our DEFENCE fails, so our side spends the game
    # behind and chases. Corner bars are league-relative, goal bars absolute, and
    # the sample floors are press_board's. Reads db.fixtures and db.teams.
    # UNMEASURED, and says so on every run: the per-game form of this premise was
    # tested five times and came out flat, and the season-shape form has not been
    # tested at all. A list of fixtures to look at, never a card.
    "chase_angle": ("chase_angle", [], True),
    # THE SAME SHAPE ASKED OF A TEAM. `chase_angle` needs both halves to line up, so a
    # side that fits it perfectly returns nothing in a week when nobody suitable plays
    # them — it answered 2 of 371 fixtures. This drops the opponent legs and lists who
    # the shape describes. Still a screen, never confirmed; see the script header.
    "chase_teams": ("chase_angle", ["--teams"], True),
    # EVERYTHING THE SITE HAS PUBLISHED, GRADED, WEEK BY WEEK. Two sections are the
    # real record — the frozen projections board and the frozen streak board, the
    # second carrying the mismatch evidence each row rested on. One is a walk-forward
    # REPLAY of the 20-of-20 board, which was never snapshotted and so has no record
    # to read; it is labelled as a replay everywhere it appears. Prints a weekly
    # summary and a coverage table, because a week with no snapshot and a week with
    # nothing on look identical in a table that counts rows. The row level comes from
    # /tools/history.csv — the harness output cap truncates, and "every game" does
    # not fit. Reads db.projection_snapshots, db.streak_snapshots and db.teams.
    "history_export": ("history_export", [], True),
    # THE CORNER TICKER'S TWO LISTS, as JSON ready to paste. The ticker that runs
    # along the bottom of a recording carries its teams as literals, because it is a
    # standalone page with no connection to this database — which makes its numbers a
    # snapshot taken by hand, and one that goes stale quietly: the figures stay
    # plausible and simply stop being true. Prints the season list and the last-five
    # form list in the page's own shape. A form list requires a full window rather
    # than ranking short ones low, since there the window IS the claim.
    # Reads db.teams and db.leagues. Descriptions, not picks.
    "ticker_feed": ("ticker_feed", [], True),
    # IS THERE ANYTHING FOR THE PREVIOUS MEETINGS PANEL TO SHOW. The panel renders nothing
    # when a pairing has no stored meeting — correctly, since an empty one would have to
    # choose between "no history on file" and "they have never met" — and that makes a
    # panel shipping dark indistinguishable from one that was never built. This counts,
    # per league, against the fixtures on the board right now. Reads db.fixture_stats,
    # db.fixtures and db.teams.
    "h2h_coverage": ("measure_h2h", [], True),
    "backfill_fh": ("backfill_fh", [], False),
    # WHICH DISTRIBUTION SHOULD PRICE A MATCH TOTAL. Team lines use a Negative Binomial
    # chosen on a recorded Brier; match totals use a Poisson that nothing in the repo
    # records ever being compared against anything. The two disagree about the same
    # fixture by up to ~6pp, and both curves are drawn on the same page.
    # IS r=11 RIGHT FOR A TEAM LINE. It was chosen against r=10 and nothing else, and
    # tune_totals gave a reason to look higher — see the note at the top of tune_model.py.
    "team_r": ("tune_model", [], False),
    "totals": ("tune_totals", [], False),
    # WHERE THE MODEL IS WRONG, split by what was happening in the match. Distinct from
    # `game_state` above, which is measure_features' feature test — this one scores the
    # live model inside each half-time state and prints the bias.
    "state_bias": ("measure_game_state", [], False),
}
TOOL_OUTPUT_CAP = 60000                                            # chars kept per run


def _check_tools_token(token: Optional[str]):
    import secrets
    if not TOOLS_TOKEN:
        raise HTTPException(status_code=503,
                            detail="Tool endpoints are disabled — set TOOLS_TOKEN in the backend env")
    if not token or not secrets.compare_digest(token, TOOLS_TOKEN):
        raise HTTPException(status_code=403, detail="Bad or missing token")


def _not_a_league(league_id: str) -> str:
    """Why a league_id was rejected by the per-league tools.

    THE TOOLS BELOW ITERATE LEAGUE_META, NOT THE MANAGED SET. They sync teams, backfill
    per-fixture statistics and probe api ids — all things a cup does not have, because it
    stores fixtures only and no teams of its own. Validating against MANAGED_LEAGUE_IDS
    (which now includes the cups, so boot cleanup does not wipe them) would accept `ucl`
    here, launch a subprocess, and have it exit with "unknown league key" into a log
    nobody is reading while the endpoint reported that it had started fine.

    So the message says WHICH kind of id this is, rather than "unknown" about an id that
    is perfectly well known and simply belongs to the other list.
    """
    if cups.is_cup(league_id):
        return (f"'{league_id}' is a cup. It stores fixtures only and has no teams of its "
                f"own, so there is nothing here to sync, backfill or probe — its sides are "
                f"covered by their domestic leagues.")
    return f"unknown league_id {league_id}"


async def _tool_guard(script: str):
    """One run of a script at a time, and not more often than its cooldown."""
    running = await db.script_runs.find_one({"script": script, "status": "running"}, {"_id": 1})
    if running:
        raise HTTPException(status_code=409, detail=f"{script} is already running")
    last = await db.script_runs.find({"script": script}, {"_id": 0, "started_at": 1}) \
        .sort("started_at", -1).limit(1).to_list(1)
    if last and last[0].get("started_at"):
        try:
            age = (datetime.now(timezone.utc)
                   - datetime.fromisoformat(last[0]["started_at"])).total_seconds()
        except Exception:
            age = 1e9
        cd = TOOL_COOLDOWN.get(script, TOOL_COOLDOWN_DEFAULT)
        if age < cd:
            raise HTTPException(status_code=429,
                                detail=f"{script} ran {int(age)}s ago — wait {int(cd - age)}s")


async def _run_tool(run_id: str, script: str, argv: List[str]):
    import sys as _sys
    try:
        proc = await asyncio.create_subprocess_exec(
            _sys.executable, str(ROOT_DIR / TOOL_SCRIPTS[script]), *argv, cwd=str(ROOT_DIR),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        text = out.decode("utf-8", "replace")
        await db.script_runs.update_one({"_id": run_id}, {"$set": {
            "status": "success" if proc.returncode == 0 else "failed",
            "exit_code": proc.returncode, "output": text[-TOOL_OUTPUT_CAP:],
            "truncated": len(text) > TOOL_OUTPUT_CAP,
            "finished_at": datetime.now(timezone.utc).isoformat()}})
    except Exception as e:
        logger.exception("tool %s failed", script)
        await db.script_runs.update_one({"_id": run_id}, {"$set": {
            "status": "failed", "exit_code": -1, "output": f"runner error: {e}",
            "finished_at": datetime.now(timezone.utc).isoformat()}})


async def _start_tool(script: str, argv: List[str], label: str) -> dict:
    await _tool_guard(script)
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    doc = {"_id": run_id, "script": script, "label": label, "argv": argv, "status": "running",
           "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None,
           "output": "", "exit_code": None}
    await db.script_runs.insert_one(dict(doc))
    asyncio.create_task(_run_tool(run_id, script, argv))
    # keep the last 30 runs only
    old = await db.script_runs.find({}, {"_id": 1}).sort("started_at", -1).skip(30).to_list(500)
    if old:
        await db.script_runs.delete_many({"_id": {"$in": [o["_id"] for o in old]}})
    doc.pop("output", None)
    return {"started": True, **doc}


@api_router.post("/tools/purge-auto-picks")
async def purge_auto_picks(token: Optional[str] = None, confirm: bool = False):
    """Delete the Daily 2's auto-generated picks. DRY RUN unless confirm=true.

    These are the unpriced selections the removed scheduler wrote every morning. They
    carried no price, so no EV and no gradeable P/L, and nothing displays them any more —
    but they are still in db.picks skewing anything that counts rows there.

    DRY RUN BY DEFAULT, and that is not politeness. This is a delete_many against
    production records, triggered by a URL, with no undo: a typo'd query or a
    misunderstanding about what "auto" covers destroys history that cannot be
    reconstructed. So the first call only ever REPORTS — what it would remove, over what
    dates, and how many manual picks it is leaving alone — and deleting takes a second,
    deliberate call. Anyone who reads the report and still passes confirm=true has seen
    the number.

    ONLY `auto: True`. Manually logged picks are the real record — the ones actually sent,
    with the price taken — and they are matched by a different query entirely so that no
    mistake here can reach them. The manual count is reported both times as proof they
    were untouched.
    """
    _check_tools_token(token)
    auto_q = {"auto": True}
    docs = await db.picks.find(auto_q, {"_id": 0, "date": 1, "status": 1}).to_list(20000)
    manual = await db.picks.count_documents({"auto": {"$ne": True}})

    dates = sorted(d["date"] for d in docs if d.get("date"))
    by_status = {}
    for d in docs:
        by_status[d.get("status") or "unknown"] = by_status.get(d.get("status") or "unknown", 0) + 1
    report = {
        "auto_picks": len(docs),
        "by_status": by_status,
        "earliest": dates[0] if dates else None,
        "latest": dates[-1] if dates else None,
        "manual_picks_kept": manual,
    }

    if not confirm:
        return {"status": "dry_run",
                "message": "Nothing deleted. Re-run with &confirm=true to delete the "
                           f"{len(docs)} auto pick(s) listed here.",
                **report}

    res = await db.picks.delete_many(auto_q)
    logger.info("tools: purged %d auto picks; %d manual picks untouched",
                res.deleted_count, manual)
    return {"status": "deleted", "deleted": res.deleted_count, **report}


@api_router.post("/tools/backfill-shots")
async def tool_backfill_shots(token: Optional[str] = None, league_id: Optional[str] = None,
                              limit: int = 120, project_only: bool = False,
                              user: dict = Depends(get_current_user)):
    """Fill shot-volume features on this season's cached fixtures. SPENDS API CREDITS —
    one statistics call per un-filled fixture, capped by `limit` per league."""
    _check_tools_token(token)
    argv, parts = [], []
    if league_id and league_id != "all":
        if league_id not in LEAGUE_META:
            raise HTTPException(status_code=400, detail=_not_a_league(league_id))
        argv.append(league_id)
        parts.append(league_id)
    argv += ["--limit", str(max(1, min(int(limit), 500)))]
    parts.append(f"limit={max(1, min(int(limit), 500))}")
    if project_only:
        argv.append("--project-only")
        parts.append("project-only")
    return await _start_tool("backfill_shots", argv, " ".join(parts) or "all leagues")


@api_router.post("/tools/backfill-goals")
async def tool_backfill_goals(token: Optional[str] = None, league_id: Optional[str] = None,
                              limit: int = 120, project_only: bool = False,
                              user: dict = Depends(get_current_user)):
    """Fill goal AND card detail — scorers, minutes spent trailing, and who went down to
    ten — onto cached fixtures, then project it onto team history.

    SPENDS API CREDITS on the fetch half: one `/fixtures/events` call per fixture not yet
    done, capped by `limit` per league and resumable, so the spend is yours to pace.
    `project_only` re-runs the cache -> teams half for free, which is what you want after
    a sync has added matches the cache already covers.

    CARDS COST A ONE-OFF CATCH-UP. They come out of the same response as the goals, so a
    fixture fetched from here on gets both for one call — but fixtures already done for
    goals were stored before cards existed and are re-fetched once to pick them up. After
    that pass the marginal cost is zero again."""
    _check_tools_token(token)
    argv, parts = [], []
    if league_id and league_id != "all":
        if league_id not in LEAGUE_META:
            raise HTTPException(status_code=400, detail=_not_a_league(league_id))
        argv.append(league_id)
        parts.append(league_id)
    capped = max(1, min(int(limit), 500))
    argv += ["--limit", str(capped)]
    parts.append(f"limit={capped}")
    if project_only:
        argv.append("--project-only")
        parts.append("project-only")
    return await _start_tool("backfill_goal_events", argv, " ".join(parts) or "all leagues")


@api_router.post("/tools/backfill-goal-scores")
async def tool_backfill_goal_scores(token: Optional[str] = None,
                                    user: dict = Depends(get_current_user)):
    """Fill final and HALF-TIME scores onto the cached fixtures.

    SPENDS API CREDITS — which is why it is here rather than behind /tools/measure, whose
    whole promise is that every mode it offers costs nothing. Roughly three calls per
    managed league: one to resolve the current season, then the season's fixture list and
    the one before it. No per-fixture calls, so it is cheap, not free.

    WHAT NEEDS IT. measure_game_state scores the model separately inside each half-time
    state — leading, level, trailing, two up, two down — and every one of those buckets is
    decided by `home_fh_goals` / `away_fh_goals` on fixture_stats. Without this the harness
    has nothing to bucket on and says so rather than reporting an empty result.

    Distinct from /tools/backfill-goals, which fetches per-fixture EVENTS — scorers, minutes
    trailing, red cards — at one call per fixture. That one is the expensive one. This is
    the score line only."""
    _check_tools_token(token)
    return await _start_tool("backfill_goals", [], "goals + half-time scores onto the cache")


@api_router.post("/tools/measure")
async def tool_measure(token: Optional[str] = None, mode: str = "features",
                       league_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Run an offline tool. All of these touch the DATABASE ONLY — no API calls, so
    they cost nothing to run. (The one tool that does spend API credits, the half-split
    probe, has its own endpoint below so this promise stays true.)

    mode: features (blocked shots) | sweep (weights) | game_state (chase thesis)
        | chase_board (does the board's ranking pick better spots?)
        | backfill_fh (fill half-time goals onto team history from the fixture cache)"""
    _check_tools_token(token)
    if mode not in MEASURE_MODES:
        raise HTTPException(status_code=400,
                            detail=f"mode must be one of {'|'.join(MEASURE_MODES)}")
    script, fixed, takes_league = MEASURE_MODES[mode]
    argv, parts = list(fixed), [mode]
    if league_id and league_id != "all":
        if league_id not in LEAGUE_META:
            raise HTTPException(status_code=400, detail=_not_a_league(league_id))
        if not takes_league:
            raise HTTPException(status_code=400,
                                detail=f"mode {mode} runs across all leagues; drop league_id")
        argv += ["--league", league_id]
        parts.append(league_id)
    return await _start_tool(script, argv, " ".join(parts))


@api_router.post("/tools/probe-halves")
@api_router.get("/tools/where-is-the-db")
async def tool_where_is_the_db(token: Optional[str] = None,
                               user: dict = Depends(get_current_user)):
    """How far away the database is, and whether distance is even the problem.

    THE QUESTION THIS SETTLES, and it decides whether the fix is free or costs money.
    Pulling 10.70MB of teams takes 90.9s, which is about 120 KB/s. Two very different
    things produce that number:

      DISTANCE — the app and the cluster are in different regions, so every round trip
        crosses an ocean. Round-trip time is then 80-150ms and throughput is throttled by
        latency rather than by any limit. The fix is to move one of them, and it is free.

      THROTTLING — a shared free-tier cluster rate-limits reads. Round-trip time is then
        LOW, single-digit milliseconds, and the bytes still crawl. No amount of moving
        helps; the fix is a paid tier.

    A dashboard tells you the region labels. It does not tell you which of these is
    happening, and the labels can match while the throughput is still awful. So this
    measures: ping round trips, and then a real read of known size to get bytes per
    second against the same link.

    NO CONNECTION STRING, NO CREDENTIALS, AND NOT EVEN THE FULL HOSTNAME. The URL holds a
    password, and the cluster address is the thing that password protects — neither
    belongs in a workflow summary or a GitHub issue. The first label is masked and only
    the shape that identifies a provider and region is kept.
    """
    _check_tools_token(token)
    out: Dict[str, object] = {}

    # ROUND TRIPS FIRST, several of them, because one sample on a shared instance is
    # noise. The MINIMUM is the honest measure of distance: scheduling delays and
    # contention can only ever add to it, never subtract.
    pings = []
    for _ in range(7):
        t0 = time.perf_counter()
        try:
            await db.command("ping")
        except Exception as exc:                              # noqa: BLE001
            out["ping_error"] = str(exc)[:200]
            break
        pings.append((time.perf_counter() - t0) * 1000)
    if pings:
        out["ping_ms_min"] = round(min(pings), 1)
        out["ping_ms_median"] = round(sorted(pings)[len(pings) // 2], 1)
        out["ping_ms_max"] = round(max(pings), 1)

    # THROUGHPUT ON THE SAME LINK, from a read whose size is measured rather than assumed.
    import json as _json
    t0 = time.perf_counter()
    sample = await db.teams.find({}, {"_id": 0, "real_matches": 1}).to_list(100)
    secs = time.perf_counter() - t0
    nbytes = sum(len(_json.dumps(d, default=str)) for d in sample)
    out["sample_docs"] = len(sample)
    out["sample_bytes"] = nbytes
    out["sample_ms"] = round(secs * 1000)
    out["kb_per_sec"] = round((nbytes / 1024) / secs) if secs > 0 else None

    # WHERE IT IS, as much as can be said without handing over the address. An Atlas host
    # looks like ac-xxxx-shard-00-00.<cluster>.mongodb.net; the leading label is masked.
    try:
        addr = db.client.address
        host = addr[0] if addr else ""
        parts = host.split(".")
        out["db_host_masked"] = ".".join(["***"] + parts[1:]) if len(parts) > 1 else "***"
        hello = await db.command("hello")
        out["db_nodes"] = len(hello.get("hosts") or [])
        out["db_set"] = bool(hello.get("setName"))
    except Exception as exc:                                  # noqa: BLE001
        out["db_topology_error"] = str(exc)[:200]

    # WHAT THE PLATFORM SAYS ABOUT ITSELF. Render does not reliably export a region
    # variable, so the NAMES of what it does export are listed — if a region is in there
    # under a name I did not expect, it shows up here rather than being missed. Values are
    # given only for keys that cannot carry a secret.
    safe = ("RENDER_SERVICE_NAME", "RENDER_SERVICE_TYPE", "RENDER_GIT_BRANCH",
            "RENDER_REGION", "RENDER_INSTANCE_ID", "FLY_REGION", "RAILWAY_REGION")
    out["platform_env_keys"] = sorted(
        k for k in os.environ
        if k.startswith(("RENDER_", "FLY_", "RAILWAY_")))
    out["platform"] = {k: os.environ[k] for k in safe if k in os.environ}

    # THE VERDICT, stated rather than left to be inferred from two numbers. 40ms is well
    # past same-region (which is single digits) and well short of nothing, so it is the
    # line between "they are far apart" and "the link is being limited".
    # THREE OUTCOMES, NOT TWO, and the third is the one the first version could not say.
    #
    # It branched on ping alone: slow ping meant distance, anything else meant throttling.
    # That assumes the link IS slow, which was true when it was written and false the
    # first time it ran — 9,309 KB/s, and it still reported "the link is being limited"
    # and pointed at a paid tier. A diagnosis that cannot return "nothing is wrong" will
    # eventually sell somebody an upgrade they do not need.
    #
    # 1,000 KB/s is the line. A healthy link to a nearby cluster does several thousand;
    # the incident on 14 Oct measured 120.
    p = out.get("ping_ms_min")
    kb = out.get("kb_per_sec") or 0
    if p is None:
        out["verdict"] = "could not reach the database to time it."
    elif kb >= 1000:
        out["verdict"] = (f"Healthy: {p}ms round trip and {kb} KB/s. Neither distance nor "
                          "throttling is a problem right now, and nothing here needs "
                          "paying for.")
    elif p > 40:
        out["verdict"] = (f"{p}ms round trip and only {kb} KB/s — the app and the database "
                          "are FAR APART. Moving one to the other's region is the fix, "
                          "and it is free.")
    else:
        out["verdict"] = (f"{p}ms round trip is same-region, so distance is not the "
                          f"problem — but {kb} KB/s is being limited somewhere. A shared "
                          "free tier throttling reads fits. Moving regions would change "
                          "nothing; a paid tier might.")
    return out


@api_router.get("/tools/browse-profile")
async def tool_browse_profile(token: Optional[str] = None,
                              user: dict = Depends(get_current_user)):
    """Where the front door's time actually goes, stage by stage.

    WRITTEN AFTER THREE WRONG GUESSES, which is the point of it. The home page died and
    the cause was narrowed by elimination — not the signal, not Vercel, not a sleeping
    instance, not the database, not CPU starvation — and then I guessed at WHICH part of
    the remaining work was expensive and shipped two caches on that guess. The first fixed
    only the landing request. The second deferred the cost instead of removing it, because
    something still has to build the memo once and a browser cancels the request long
    before it finishes.

    Each stage is timed separately and the counts come back with them, so "the teams fetch
    is slow" and "the ladder walk is slow" stop being the same answer. The row counts
    matter as much as the milliseconds: 4.2s for sixty teams and 4.2s for six hundred are
    different problems.

    IT TIMES ONE TEAM'S LADDER WALK, not all of them. If that single walk is slow then the
    per-team work is the problem and no amount of fetching faster will help; if it is
    instant then the cost is the collection scan and the walk is a red herring.

    Tools-token gated: it is a diagnostic, it reads the same collections the board does,
    and it is nobody's business but the owner's.
    """
    _check_tools_token(token)
    out: Dict[str, object] = {}

    t0 = time.perf_counter()
    teams = await db.teams.find({}, {"_id": 0}).to_list(5000)
    out["teams_fetch_ms"] = round((time.perf_counter() - t0) * 1000)
    out["teams"] = len(teams)
    # A rough sense of how much came over the wire, which is what distinguishes "many
    # documents" from "enormous documents" — and only the second is fixed by a projection.
    out["matches_total"] = sum(len(t.get("real_matches") or []) for t in teams)

    # HOW BIG ARE THEY, and how much of that is the duplicate. sync_real stores the match
    # history TWICE on every team — `real_matches`, and `matches` which is a copy of it
    # padded with synthetic games for sparse sides — and browse reads only the first. If
    # the documents are large then the fetch is paying for bytes and a projection fixes
    # it; if they are small then 173ms per document is something else entirely and a
    # projection would change nothing. Those need different work, so they get measured.
    import json as _json
    sizes = [len(_json.dumps(t, default=str)) for t in teams]
    out["bytes_total"] = sum(sizes)
    out["bytes_per_team_avg"] = round(sum(sizes) / len(sizes)) if sizes else 0
    out["bytes_per_team_max"] = max(sizes) if sizes else 0
    out["bytes_in_matches_copy"] = sum(
        len(_json.dumps(t.get("matches") or [], default=str)) for t in teams)
    out["teams_with_no_real_matches"] = sum(1 for t in teams if not t.get("real_matches"))

    # WHAT THE PROJECTION WOULD COST INSTEAD — the same query asking only for the fields
    # browse actually reads. Measured rather than assumed, because the last three fixes
    # were assumptions.
    t0 = time.perf_counter()
    lean = await db.teams.find({}, {"_id": 0, "team_id": 1, "name": 1, "league_id": 1,
                                    "real_matches": 1}).to_list(5000)
    out["teams_fetch_projected_ms"] = round((time.perf_counter() - t0) * 1000)
    out["bytes_projected"] = sum(len(_json.dumps(t, default=str)) for t in lean)

    t0 = time.perf_counter()
    leagues = await db.leagues.find({}, {"_id": 0}).to_list(200)
    out["leagues_fetch_ms"] = round((time.perf_counter() - t0) * 1000)
    out["leagues"] = len(leagues)

    t0 = time.perf_counter()
    fixtures = await db.fixtures.find({}, {"_id": 0}).to_list(5000)
    out["fixtures_fetch_ms"] = round((time.perf_counter() - t0) * 1000)
    out["fixtures"] = len(fixtures)

    t0 = time.perf_counter()
    by_league: Dict[str, Dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for t in teams:
        for m in _src(t):
            for subject in BROWSE_SUBJECTS:
                by_league[t["league_id"]][subject].append(streak_value(m, subject))
    league_par = {lid: {s: (sum(v) / len(v) if v else None) for s, v in subs.items()}
                  for lid, subs in by_league.items()}
    out["league_par_ms"] = round((time.perf_counter() - t0) * 1000)

    # ONE TEAM, all three venues plus trends — exactly what browse() does per side.
    if teams:
        t = teams[0]
        par = league_par.get(t["league_id"], {})
        t0 = time.perf_counter()
        for v in ("overall", "home", "away"):
            _browse_streak(t, par, v, PANEL_MIN_RUN)
        _trends_of(t)
        one = (time.perf_counter() - t0) * 1000
        out["one_team_flags_ms"] = round(one, 1)
        # What the whole walk would cost if every side in a week's fixtures paid that.
        out["flags_for_400_sides_ms"] = round(one * 400)

    out["total_ms"] = (out["teams_fetch_ms"] + out["leagues_fetch_ms"]
                       + out["fixtures_fetch_ms"] + out["league_par_ms"])
    return out


async def tool_probe_halves(token: Optional[str] = None,
                            user: dict = Depends(get_current_user)):
    """Probe whether API-Football can give corners split by half.

    SPENDS API CREDITS — a handful of calls on a single fixture. Deliberately not a
    `measure` mode, because that endpoint promises no API calls and this one breaks it."""
    _check_tools_token(token)
    return await _start_tool("probe_corner_halves", [], "1H/2H availability")


@api_router.post("/tools/probe-odds")
async def tool_probe_odds(token: Optional[str] = None, league_id: Optional[str] = None,
                          fixtures: int = 8,
                          user: dict = Depends(get_current_user)):
    """Can corner PRICES be fetched automatically instead of typed in by hand?

    WHY THIS IS A PROBE AND NOT A FEATURE YET. Every price on this site is hand-entered —
    db.odds stamps `source: "manual"` and the value board trusts only that flag, because
    the seeders derive prices from the model itself and an EV computed against one of
    those is the model finding value in its own noise. Replacing that with a feed turns
    on whether the provider quotes corner markets for the competitions here, which is a
    fact about the provider and not a design choice.

    SPENDS API CREDITS — one /odds/bets call plus one /odds call per sampled fixture.
    Deliberately not a `measure` mode, for the same reason probe-halves is not: that
    endpoint promises no API calls.

    `fixtures` is clamped, because each one is a credit and the interesting number is the
    per-competition split rather than the sample size."""
    _check_tools_token(token)
    n = max(1, min(int(fixtures), 20))
    argv = ["--fixtures", str(n)]
    label = f"corner odds on {n} fixtures"
    if league_id and league_id != "all":
        if league_id not in LEAGUE_META and league_id not in CUP_META:
            raise HTTPException(status_code=400, detail=_not_a_league(league_id))
        argv += ["--league", league_id]
        label += f", {league_id}"
    return await _start_tool("probe_odds", argv, label)


@api_router.post("/tools/probe-stat-types")
async def tool_probe_stat_types(token: Optional[str] = None,
                                user: dict = Depends(get_current_user)):
    """List every statistic API-Football actually returns for our leagues.

    Answers "can we add crosses?" with evidence instead of a guess. SPENDS API CREDITS —
    roughly a dozen calls across a few leagues."""
    _check_tools_token(token)
    return await _start_tool("probe_stat_types", [], "available statistic types")


COUNTRY_RE = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,39}$")


@api_router.post("/tools/probe-leagues")
async def tool_probe_leagues(token: Optional[str] = None, league_id: Optional[str] = None,
                             country: Optional[str] = None,
                             user: dict = Depends(get_current_user)):
    """Check a league is the competition we think it is, and that it carries corner data.

    SPENDS API CREDITS — about 6 calls per league, or 1 for a `country` listing.
    Deliberately its own endpoint rather than a `measure` mode, because that endpoint
    promises no API calls.

    `country` lists every league the provider has for that country, with ids. That is how
    you find the RIGHT id after a MISMATCH — guessing a second time is what put a wrong
    one in to begin with.

    Worth running before syncing any newly added league: 250 statistics calls spent on a
    competition with no Corner Kicks is the expensive way to find that out."""
    _check_tools_token(token)
    if country:
        # argv goes to create_subprocess_exec as a list — no shell, so metacharacters are
        # inert — but keep the pattern strict anyway so nothing odd reaches the provider.
        name = country.strip()
        if not COUNTRY_RE.match(name):
            raise HTTPException(status_code=400,
                                detail="country must be letters, spaces, . ' or - (max 40)")
        return await _start_tool("probe_leagues", ["--country", name], f"leagues in {name}")
    argv, label = [], "recently added leagues"
    if league_id and league_id != "all":
        # RAW PROVIDER IDS TOO, AND THAT IS THE POINT OF PROBING AT ALL. `league_id` had to
        # be a key already in LEAGUE_META, so the one competition you cannot check is the
        # one you have not added yet — which is exactly when this is worth running. The
        # note on nor-d2 says to verify a competition carries corners BEFORE spending 250
        # statistics calls on it, and that was impossible through this endpoint.
        #
        # Digits only, and every part must be one, so nothing that is not a provider id
        # reaches argv. probe_leagues takes them after --id.
        raw = [x.strip() for x in str(league_id).split(",") if x.strip()]
        if all(x.isdigit() for x in raw):
            if len(raw) > 6:
                raise HTTPException(status_code=400,
                                    detail="probe at most 6 ids at once — each costs ~6 calls")
            argv = ["--id", *raw]
            label = f"api ids {' '.join(raw)}"
        elif league_id not in LEAGUE_META:
            raise HTTPException(status_code=400, detail=_not_a_league(league_id))
        else:
            argv.append(league_id)
            label = league_id
    return await _start_tool("probe_leagues", argv, label)


@api_router.get("/tools/runs")
async def tool_runs(token: Optional[str] = None, script: Optional[str] = None, limit: int = 5,
                    user: dict = Depends(get_current_user)):
    _check_tools_token(token)
    q = {"script": script} if script in TOOL_SCRIPTS else {}
    runs = await db.script_runs.find(q, {"_id": 0, "argv": 0}).sort("started_at", -1) \
        .limit(max(1, min(limit, 20))).to_list(20)
    return {"enabled": True, "runs": runs}


@api_router.get("/tools/history.csv")
async def tools_history_csv(token: Optional[str] = None, kind: str = "projections",
                            weeks: int = 26, window: int = 20,
                            user: dict = Depends(get_current_user)):
    """Everything the site has published, graded, one row per claim, as a CSV.

    A DOWNLOAD RATHER THAN A HARNESS RUN, because the harness stores at most
    TOOL_OUTPUT_CAP characters and truncates from the front — which is fine for a
    summary and silently useless for "every game". The summary lives in
    history_export's printed output; this is the thing you open in a spreadsheet.

    `kind` is one of projections, streaks, consistency. The first two are the RECORDED
    snapshots and are the real published record; the third is a walk-forward REPLAY of a
    board that was never frozen, and history_export's module docstring sets out the
    three ways a replay differs from a record. Do not quote one as the other.

    Token-gated like the rest of /tools: it is the whole publishing history in one file,
    including rows that never reached a card.
    """
    from fastapi.responses import PlainTextResponse
    import history_export                                  # local: it imports server

    _check_tools_token(token)
    if kind not in history_export.KINDS:
        raise HTTPException(400, f"kind must be one of {', '.join(history_export.KINDS)}")
    data = await history_export.gather(max(1, min(weeks, 260)),
                                       max(2, min(window, 40)))
    body = history_export.to_csv(data.get(kind) or [])
    return PlainTextResponse(
        body or "no rows\n", media_type="text/csv",
        headers={"Content-Disposition":
                 f'attachment; filename="corner-model-{kind}.csv"'})


# The lines a corners-over is actually bought at, and the ones the sheet below prices.
# calibration.TEAM_LINES runs 3..8; the sheet keeps 5..8 because that is the range asked
# for, and 3+ and 4+ are short enough that no book price makes them interesting.
SHEET_LINES = tuple(L for L in calibration.TEAM_LINES if L >= 5)


def _form_block(team, venue=None, window=5):
    """A side's recent corner record, and the hit counts the lines are judged on.

    REAL MATCHES ONLY, for the reason oddities.py gives in full: sync_real pads a thin
    team with gaussian noise around its average, so `matches` can hold games nobody
    played. A padded game in a form table is a number that cannot be checked against a
    scoreline, which is the one thing this sheet is for.

    NEWEST LAST, and every slice is taken off the END. The stored order is not
    guaranteed, so this sorts on the date rather than trusting it.
    """
    rms = [m for m in ((team or {}).get("real_matches") or [])
           if m.get("corners_for") is not None]
    if venue == "home":
        rms = [m for m in rms if m.get("home")]
    elif venue == "away":
        rms = [m for m in rms if not m.get("home")]
    rms = sorted(rms, key=lambda m: str(m.get("date") or ""))
    last = rms[-window:]
    cf = [m["corners_for"] for m in last]
    ca = [m.get("corners_against") for m in last if m.get("corners_against") is not None]
    return {
        "games": len(rms),
        "n": len(last),
        "avg": round(sum(cf) / len(cf), 2) if cf else None,
        "against_avg": round(sum(ca) / len(ca), 2) if ca else None,
        "values": cf[::-1],                      # newest first, how a form string reads
        "low": min(cf) if cf else None,
        "high": max(cf) if cf else None,
        "matches": rms,
    }


def _hits_and_run(matches, line):
    """(hits in the window, current consecutive run at this line).

    TWO DIFFERENT CLAIMS AND THE SHEET NEEDS BOTH. "9 of the last 10" is a rate and
    tolerates one bad night; "9 in a row" is a run and does not. A team can be 9/10 with
    a run of 2 — the miss was the second-most-recent game — and those are not the same
    bet. Reporting only the rate would hide that; only the run would hide the 9/10.
    """
    hits = sum(1 for m in matches if m["corners_for"] >= line)
    run = 0
    for m in reversed(matches):
        if m["corners_for"] < line:
            break
        run += 1
    return hits, run


def _form_rows(teams, leagues, window: int, min_games: int) -> List[dict]:
    """One row per team: what it wins, and whether it has been clearing each line.

    EXTRACTED SO THERE IS ONE IMPLEMENTATION. /tools/sheet.csv built this inline and
    /export/form.csv needs the identical thing behind a different gate. Two copies of a
    hit count would eventually disagree, and the disagreement would be between the sheet
    somebody prices from and the sheet they check it against.

    BOTH A RATE AND A RUN AT EVERY LINE, which _hits_and_run exists to keep apart: "9 of
    the last 10" tolerates one bad night and "9 in a row" does not, and a team can be
    9/10 with a run of 2. Reporting one without the other hides the difference between
    form and a live streak.
    """
    rows: List[dict] = []
    for t in teams:
        overall = _form_block(t, None, window)
        if overall["games"] < min_games or overall["avg"] is None:
            continue
        ten = _form_block(t, None, 10)
        home = _form_block(t, "home", window)
        away = _form_block(t, "away", window)
        row = {
            "team": t.get("name"), "team_id": t.get("team_id"),
            "league": leagues.get(t.get("league_id")) or t.get("league_id"),
            "games": overall["games"],
            f"last{window}_avg": overall["avg"],
            f"last{window}": "-".join(str(v) for v in overall["values"]),
            f"last{window}_low": overall["low"], f"last{window}_high": overall["high"],
            "last10_avg": ten["avg"], "conceded_last10": ten["against_avg"],
            "home_avg": home["avg"], "home_games": home["n"],
            "away_avg": away["avg"], "away_games": away["n"],
        }
        for line in SHEET_LINES:
            h5, run = _hits_and_run(overall["matches"][-window:], line)
            h10, _ = _hits_and_run(overall["matches"][-10:], line)
            row[f"hit{line}_of{window}"] = h5
            row[f"hit{line}_of10"] = h10
            row[f"run{line}"] = run
        rows.append(row)
    # Best recent attack first, which is the question the sheet gets opened to answer.
    rows.sort(key=lambda r: r.get(f"last{window}_avg") or 0, reverse=True)
    return rows


@api_router.get("/tools/streaks.csv")
async def tools_streaks_csv(subject: str = "shots", direction: str = "over",
                            window: int = 5, min_hits: int = 5, side: str = "overall",
                            within_days: Optional[int] = 7,
                            league_id: Optional[str] = None,
                            threshold: Optional[int] = None, limit: int = 200,
                            token: Optional[str] = None,
                            user: dict = Depends(get_current_user)):
    """The live streak board as CSV, for any subject — including the shot ones.

    WHY THIS EXISTS. /streaks is members-only and answers over HTTP, so there was no way
    to read the board from a workflow, and `tools/sheet.csv` deliberately does not use it
    (its kind=form gives every team and every line, which is the right shape for a
    spreadsheet and the wrong one for "what is running this week"). kind=form also only
    ladders CORNERS 5+ to 8+, so no existing export can show a shots run at all.

    CALLED INTERNALLY WITH response=None, which is what returns the whole board rather
    than a non-member's taste — see _preview, where `response is None` is the documented
    internal path that perfect_games and best_bets already use. Token-gated like the rest
    of /tools, because this reaches the paid board.

    `min_line` IS TAKEN FROM THE SUBJECT'S OWN FLOOR, not left at the endpoint's default
    of 3. Three is a corner line; on a shots subject it would wave through "3+ shots",
    which every side in every division clears every week.
    """
    _check_tools_token(token)
    if subject not in STREAK_LADDERS:
        raise HTTPException(400, f"subject must be one of {sorted(STREAK_LADDERS)}")
    rows = await streaks(
        league_id=league_id, side=side, window=max(2, min(window, 20)),
        min_hits=min_hits, threshold=threshold,
        min_line=OVER_LINE_FLOOR.get(subject, 3),
        within_days=within_days, direction=direction, subject=subject,
        response=None, user={})
    out = []
    for r in rows[:max(1, min(limit, 500))]:
        nf = r.get("next_fixture") or {}
        cur = r.get("streak") or {}
        out.append({
            "team": r.get("name"), "league": r.get("league_name"),
            "line": r.get("line_label"), "direction": r.get("direction"),
            "run": cur.get("length"), "since": cur.get("start_date"),
            "hits": r.get("hits"), "settled": r.get("settled"),
            "voids": r.get("voids"), "window": r.get("window"),
            "hit_rate": r.get("hit_rate"), "avg": r.get("avg"),
            "lowest": r.get("min_won"), "highest": r.get("max_won"),
            # An average over three of five games is not the evidence five is, and on a
            # shot subject the gap is the provider's rather than the team's.
            "covered": r.get("covered"), "games_on_file": r.get("real_samples"),
            "opponent": nf.get("opponent"), "venue": "H" if nf.get("is_home") else "A",
            "kickoff": nf.get("date"), "fixture_id": nf.get("fixture_id"),
        })
    return _csv_response(out, f"streaks-{subject}-{direction}.csv")


@api_router.get("/tools/sheet.csv")
async def tools_sheet_csv(kind: str = "form", days: int = 7, window: int = 5,
                          min_games: int = 5, token: Optional[str] = None,
                          user: dict = Depends(get_current_user)):
    """The two tables an EV sheet is built from, as CSV.

    WHY NOT /share/rows OR /streaks. Both answer "what qualifies", which is the right
    question for a board and the wrong one for a spreadsheet: a sheet needs every team so
    the reader can sort it themselves, and it needs the lines that did NOT qualify so a
    near-miss is visible as a near-miss. /streaks with a loose gate would come close and
    still filter on its own rules; this filters on nothing but sample size.

    kind=form      one row per team, every league. Corners won over the last `window`
                   games and over the last 10, the venue splits, and for each line from
                   5+ to 8+ both the HIT COUNT and the CURRENT RUN — see _hits_and_run
                   for why a rate and a run are different claims.

    kind=fixtures  one row per side per upcoming fixture inside `days`, with that side's
                   projected lambda and, at each line, the model's probability and fair
                   price. The ladder comes from nb_ge, the same function the site and the
                   snapshots price with, so a figure here and a figure on the fixture page
                   cannot disagree.

    NO BOOK ODDS AND THEREFORE NO EV, which is the half that stays manual — there is no
    price feed. The sheet built from this leaves the book column empty and computes EV
    from it, so what is typed in is the only thing EV depends on.

    Token-gated like the rest of /tools: kind=form reaches the same recent-form numbers
    the streak screen is built on, and that screen is the paid product.
    """
    _check_tools_token(token)
    if kind not in ("form", "fixtures"):
        raise HTTPException(400, "kind must be form or fixtures")
    days = max(1, min(days, 21))
    window = max(2, min(window, 20))

    base = await _browse_base()
    teams = list(base["by_id"].values())
    leagues = {lid: l.get("name", "") for lid, l in base["leagues"].items()}
    rows = []

    if kind == "form":
        rows = _form_rows(teams, leagues, window, min_games)
    else:
        proj = await _fixture_projections(days)
        by_id = base["by_id"]
        name_to_team = {}
        for t in teams:
            name_to_team.setdefault((t.get("league_id"), t.get("name")), t)
        for fx in proj.values():
            for side in ("home", "away"):
                lam = fx.get(f"lambda_{side}")
                if lam is None:
                    continue
                team_name = fx.get(side)
                opp = fx.get("away" if side == "home" else "home")
                t = name_to_team.get((fx.get("league_id"), team_name))
                # Form at the venue this game is actually played at, not pooled: a side
                # that wins 8 at home and 4 away has no single recent average worth
                # printing next to a home fixture.
                f_at = _form_block(t, side, window) if t else None
                row = {
                    "kickoff": (fx.get("date") or "")[:16],
                    "league": fx.get("league_name"), "fixture_id": fx.get("fixture_id"),
                    "team": team_name, "side": side, "opponent": opp,
                    "lambda": round(float(lam), 2),
                    "lambda_total": fx.get("lambda_total"),
                    "league_avg_total": fx.get("league_avg_total"),
                    "corner_edge": fx.get("corner_edge"),
                    "games": fx.get(f"{side}_games"),
                    f"venue_last{window}_avg": (f_at or {}).get("avg"),
                    f"venue_last{window}": "-".join(
                        str(v) for v in (f_at or {}).get("values") or []),
                    "is_cup": fx.get("is_cup"), "cross_league": fx.get("cross_league"),
                }
                for line in SHEET_LINES:
                    p = nb_ge(line, float(lam))
                    row[f"p{line}"] = round(p * 100, 1)
                    row[f"fair{line}"] = fair_odds(p)
                rows.append(row)
        rows.sort(key=lambda r: (r.get("lambda") or 0), reverse=True)

    if not rows:
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse("no rows\n", media_type="text/csv")
    import csv as _csv
    import io as _io
    buf = _io.StringIO()
    w = _csv.DictWriter(buf, fieldnames=list(rows[0].keys()), extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(
        buf.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="corner-{kind}.csv"'})


@api_router.get("/tools/state_corners")
async def tools_state_corners(token: Optional[str] = None,
                              user: dict = Depends(get_current_user)):
    """Does a side concede more corners in the games it keeps clean?

    THE MEASUREMENT BEHIND A SENTENCE WE HAVE NOT EARNED YET. The claim is that a clean
    sheet means a side spent the match protecting a lead while the other threw bodies
    forward, so it concedes MORE corners. It is plausible and it is not obvious — a
    defence nobody breaches may just be facing nobody who gets near the box, which would
    run the other way.

    `pick_context.d_opp_clean_sheets` prints the clean-sheet run and deliberately stops
    there. This endpoint is what decides whether it may ever say more than that, and the
    verdict it returns is allowed to be "contradicts" or "unclear".

    WHAT IT CANNOT SETTLE, stated here because the number will be quoted: corner data is
    full-match only (probe_corner_halves.py, issue #260), so a late siege reads diluted
    across ninety minutes. Support here is consistent with the mechanism rather than
    proof of it, and a null does not rule it out.

    Token-gated like the rest of /tools; it reads the same match pool the paid screens do.
    """
    _check_tools_token(token)
    base = await _browse_base()
    agg = state_corners.bucket_state_corners(list(base["by_id"].values()))
    agg["caveat"] = ("Full-match corner counts only — no half split exists "
                     "(probe_corner_halves.py, issue #260). A chase concentrated in the "
                     "last ten minutes reads diluted over ninety.")
    return agg


# ----------------------------- Fetching prices over HTTP -----------------------------
#
# WHY THESE EXIST AS ENDPOINTS AT ALL. fetch_odds.py is a CLI, and a CLI needs MONGO_URL
# and the provider key — which the backend already has and a GitHub runner does not. Every
# scheduled job in this repo is a workflow that curls an endpoint with TOOLS_TOKEN, so a
# CLI-only fetcher had nothing a cron could call. In particular the CLOSING pass cannot be
# a CLI: a closing price is captured in the hour before kick-off or lost for that fixture
# for good, and no amount of running it later recovers one.
#
# BOTH REPORT `calls`, EVERY TIME. These are the only endpoints here that spend money per
# fixture rather than per league, so the bill has to be readable from the run that caused
# it rather than discovered on an invoice.


def _odds_fetcher(name: str):
    """Import a fetch_odds function, turning a missing variable into a readable answer.

    IMPORTED LATE, NOT AT MODULE SCOPE, for the reason the local import in
    /results/boards gives: fetch_odds pulls in sync_real, which opens its own Mongo client
    and reads API_FOOTBALL_KEY at import time. A server start that never fetches a price
    should pay neither.

    AND A MISSING KEY SAYS WHICH ONE. sync_real does `os.environ["API_FOOTBALL_KEY"]` at
    module scope, so on a deployment without it this import raises KeyError and the caller
    gets a bare 500 — which looks identical to the provider being down, and the two need
    completely different fixes. 503 and the variable's name instead: this is a deployment
    that is not finished being set up, not a request that did anything wrong.
    """
    try:
        import fetch_odds
    except KeyError as e:
        raise HTTPException(status_code=503,
                            detail=f"{e.args[0] if e.args else 'an environment variable'} "
                                   "is not set on the backend, so prices cannot be fetched")
    except Exception as e:
        logger.exception("could not load the odds fetcher")
        raise HTTPException(status_code=503,
                            detail=f"the odds fetcher could not be loaded: "
                                   f"{type(e).__name__}")
    return getattr(fetch_odds, name)


@api_router.get("/books/table")
async def books_table(hours: int = 0, user: dict = Depends(get_current_user)):
    """Which bookmaker is worth an account, over every price currently on file.

    THE QUESTION THE BOARD COULD NOT ANSWER. Every row already names the book with the
    best price and BookOdds opens to show the rest, so "who is best on THIS line" has
    been answered for a while. What nobody could see was the pattern across a weekend —
    which books keep turning up on top, which keep turning up at the bottom, and what it
    costs to hold only two accounts. book_table.py has the reasoning, including why the
    table is not sorted on times-best.

    NOT A BETTING SIGNAL. It describes prices already fetched. Nothing here predicts
    which book will be best on the next fixture, and no board is ordered by it.

    `hours` defaults to the same staleness rule every other price reader uses, so this
    table describes the prices a reader is actually being shown rather than every price
    ever stored.
    """
    window = odds_feed.PRICE_MAX_AGE_HOURS if hours <= 0 else max(1, min(hours, 720))
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=window)).isoformat()
    try:
        # Projected to the two fields the tally reads. `quoted` is the big one — every
        # book's price for every market — so pulling whole documents here would move
        # megabytes to count integers, the same mistake the note at ODDS_SCAN describes.
        docs = await db.odds_feed.find(
            {"fetched_at": {"$gte": cutoff}}, {"_id": 0, "quoted": 1, "fixture_id": 1},
        ).sort("fetched_at", -1).to_list(ODDS_SCAN)
    except Exception as e:
        logger.warning("book table unavailable: %s", e)
        return {"rows": [], "summary": book_table.summary([], 0), "window_hours": window,
                "error": type(e).__name__}
    rows = book_table.tally(docs)
    return {
        "rows": rows,
        "summary": book_table.summary(rows, book_table.market_count(docs)),
        "window_hours": window,
        "fixtures": len(docs),
        "min_markets": book_table.MIN_MARKETS,
    }


@api_router.get("/provider/budget")
async def provider_budget_status(token: Optional[str] = None):
    """The provider's own view of this account: plan, daily limit, and what is left.

    FREE. /status does not count against the limit, which is what makes it safe to call
    from a workflow before deciding how much to spend. It is still token-gated, because
    it names the plan and the day's usage — operational detail, not something a visitor
    to the fixture page needs.

    REPORTS, DOES NOT GUARD. Nothing here declines a fetch. A fetcher that quietly
    refused to price a Saturday because an estimate said it was near a ceiling would be a
    worse failure than going over: the board would be empty, with no error, on the day it
    matters most. provider_budget.py has the full note.
    """
    _check_tools_token(token)
    import httpx
    try:
        from sync_real import BASE, HEADERS
    except KeyError as e:
        raise HTTPException(status_code=503,
                            detail=f"{e.args[0] if e.args else 'an environment variable'} "
                                   "is not set on the backend")
    try:
        async with httpx.AsyncClient(headers=HEADERS) as hc:
            r = await hc.get(f"{BASE}/status", timeout=20.0)
            r.raise_for_status()
            payload = (r.json() or {}).get("response")
    except Exception as e:
        logger.warning("provider status unavailable: %s", e)
        return {**provider_budget.plan(None), "error": type(e).__name__}
    return provider_budget.plan(provider_budget.read_status(payload))


@api_router.post("/possession/backfill")
async def possession_backfill(limit: int = 300, league_id: Optional[str] = None,
                              dry_run: bool = False, project: bool = True,
                              token: Optional[str] = None):
    """Fill possession onto fixtures synced before it was captured, then project it.

    Possession is free on a FRESH sync — it rides in the statistics block already being
    paid for. This is for everything already on file, which sync_real will never ask
    about again. Without it the panel shows nothing for about six weeks; see
    backfill_possession.py.

    `project` copies what is cached onto team.real_matches, which is what the fixture page
    actually reads. It makes no API calls and is the half that makes the panel appear, so
    it defaults on — but it walks every team, so a caller running the fetch in several
    passes should send project=false until the last one.

    `backlog` IS THE WHOLE QUEUE, `batch` is what this run took. They are reported
    separately because a run capped at 50 that says "50 pending" cannot tell a caller
    whether to run it again, which is the only question it is ever asked.
    """
    _check_tools_token(token)
    try:
        import backfill_possession
        import backfill_shots
    except KeyError as e:
        raise HTTPException(status_code=503,
                            detail=f"{e.args[0] if e.args else 'an environment variable'} "
                                   "is not set on the backend")
    except Exception as e:
        logger.exception("could not load the possession backfill")
        raise HTTPException(status_code=503,
                            detail=f"the possession backfill could not be loaded: "
                                   f"{type(e).__name__}")
    import httpx
    from sync_real import HEADERS
    async with httpx.AsyncClient(headers=HEADERS) as hc:
        got = await backfill_possession.fill(db, hc, limit=limit, league_id=league_id,
                                             dry_run=dry_run)
    if project and not dry_run:
        got["projected"] = await backfill_shots.project_onto_teams()
    return got


@api_router.post("/lineups/backfill")
async def lineups_backfill(limit: int = 200, league_id: Optional[str] = None,
                           dry_run: bool = False, token: Optional[str] = None):
    """Fill starting formations onto played fixtures, newest first.

    ONE API CALL PER FIXTURE, and unlike the statistics pass — where possession, cards
    and fouls all ride along on a call already being made — lineups are their own
    endpoint and buy one thing. So this is token-gated like the odds fetchers, capped per
    run, and reports `calls` for the same reason they do: the bill has to be readable
    from the run that caused it.

    Resumable: a fixture that has been asked about carries a stamp and is skipped, so
    running this daily fills the backlog over a week without paying twice for anything.
    """
    _check_tools_token(token)
    try:
        import backfill_formations
    except KeyError as e:
        raise HTTPException(status_code=503,
                            detail=f"{e.args[0] if e.args else 'an environment variable'} "
                                   "is not set on the backend, so lineups cannot be fetched")
    except Exception as e:
        logger.exception("could not load the formation backfill")
        raise HTTPException(status_code=503,
                            detail=f"the formation backfill could not be loaded: "
                                   f"{type(e).__name__}")
    import httpx
    from sync_real import HEADERS
    async with httpx.AsyncClient(headers=HEADERS) as hc:
        return await backfill_formations.fill(
            db, hc, limit=limit, league_id=league_id, dry_run=dry_run)


@api_router.post("/odds/fetch")
async def odds_fetch(days: int = 2, limit: int = 180, token: Optional[str] = None):
    """Fetch corner prices for the next few days of fixtures.

    ONE API CALL PER FIXTURE. `limit` is the ceiling and it is deliberately low: the board
    carries roughly 300 fixtures a week and a price is only useful while it is fresh, so
    fetching everything repeatedly is the expensive way to do this. Soonest-first, so a
    cap keeps the fixtures about to be bet rather than whichever the database returned.

    Token-gated, unlike /sync/if-stale. That one is safe to leave open because it is
    self-limiting — it does nothing unless the data is already stale. This one spends on
    every call, so it cannot be.
    """
    _check_tools_token(token)
    fetch_window = _odds_fetcher("fetch_window")
    # CEILINGS RAISED (6 Dec 2026) because the plan is paid and calls are no longer the
    # scarce thing. They are still ceilings rather than targets: `limit` caps one run, and
    # most of what this pass sees is skipped as already priced. GET /api/provider/budget
    # reports the plan's real daily allowance and what these crons intend to spend.
    got = await fetch_window(db, days=max(1, min(days, 7)), limit=max(1, min(limit, 400)))
    return {"mode": "window", **got}


@api_router.post("/odds/ahead")
async def odds_ahead(days: int = 6, from_days: int = 1, limit: int = 200,
                     token: Optional[str] = None):
    """Price the week ahead, once per fixture, as each market opens.

    WHY THIS IS NOT JUST /odds/fetch WITH A BIGGER `days`. That one takes the soonest N
    fixtures whatever their state, which is right for a pass running every hour against
    games about to be bet — it is re-reading prices that MOVE. Pointed six days out on the
    same rule it would re-pay for every fixture once an hour for a price that had not
    changed since the morning.

    This one prices only what has never been priced, so the cost collapses as a week fills
    in: the first run of a week is expensive and every run after it is nearly free. A
    market that opens on Wednesday is picked up on Wednesday rather than on Friday night.

    THE MEASUREMENT THAT JUSTIFIES IT. fetch_odds.DEFAULT_DAYS carries a note saying a
    wide window buys empty answers — 2 priced out of 62 over seven days. That was true
    when it was measured. Re-measured on 17 Nov 2026: 83 of 100 over six days, with
    Saturday's Bundesliga, La Liga and Serie B fixtures among those that priced. The books
    open corner markets earlier than they used to, and until this existed the only prices
    the board ever showed were the ones left after the market had already moved.

    `skipped_priced` is the number that says the rule is working: it climbs through the
    week while `calls` falls towards nothing.
    """
    _check_tools_token(token)
    fetch_ahead = _odds_fetcher("fetch_ahead")
    days = max(2, min(days, 10))
    # WHICH GAMES THE BUDGET SHOULD REACH FIRST. The ceiling is being hit — a run on
    # 23 Nov 2026 spent all 120 calls and reported `capped: true` — and sorted by date
    # alone it is spent on whatever kicks off soonest, so a weekend carrying twenty
    # qualifying runs got none of them priced. These are the fixtures the streak board
    # would actually recommend, so they go first.
    #
    # FREE. The three venue tabs are prebuilt screens, so this costs no extra scan, and
    # it changes the ORDER of the calls rather than their number.
    prefer = set()
    try:
        for name in STREAK_SCREENS.values():
            for row in (await _screen(name)) or []:
                fid = (row.get("next_fixture") or {}).get("fixture_id")
                if fid:
                    prefer.add(fid)
    except Exception as e:                   # aiming is an optimisation, never a blocker
        logger.warning(f"odds ahead could not read the streak boards: {e}")
    got = await fetch_ahead(db, days=days,
                            from_days=max(0, min(from_days, 5)),
                            limit=max(1, min(limit, 600)), prefer=prefer)
    return {"mode": "ahead", **got}


@api_router.post("/odds/closing")
async def odds_closing(minutes: int = 90, limit: int = 150, token: Optional[str] = None):
    """Capture the last price before kick-off, so CLV can be computed at all.

    THIS IS THE ONE WITH A DEADLINE. The provider serves PRE-MATCH markets: once a fixture
    has been played there is nothing left to ask for. So this is not a backfill that can be
    run when somebody gets round to it — a closing price exists for a fixture only if
    something called this inside the window before it kicked off. That is why the P&L has
    107 bets with the CLV column blank: nothing was ever capturing it.

    SAFE TO CALL OFTEN, WHICH IS WHY AN HOURLY CRON IS SENSIBLE. It only reaches fixtures
    kicking off within `minutes`, and a second capture replaces the first only when it is
    CLOSER to kick-off — so a repeat inside the window improves the reading rather than
    spending for nothing, and a late call cannot overwrite a good capture with an empty one.
    """
    _check_tools_token(token)
    fetch_closing = _odds_fetcher("fetch_closing")
    # THE CEILING THAT COSTS THE MOST TO GET WRONG. A closing price missed is gone for
    # that fixture for good — there is no backfill — so this one is raised furthest.
    got = await fetch_closing(db, minutes=max(5, min(minutes, 240)),
                              limit=max(1, min(limit, 400)))
    return {"mode": "closing", "window_minutes": minutes, **got}


@api_router.get("/tools/clv")
async def tools_clv(limit: int = 300, token: Optional[str] = None,
                    user: dict = Depends(get_current_user)):
    """Did we beat the closing price? Per posted angle, and in total.

    THE COLUMN IN THE P&L THAT HAS NEVER HAD A NUMBER IN IT. 107 logged bets, CLV blank on
    every one — not from carelessness but because nothing captured a closing price, so
    there was nothing to compare against. fetch_odds --closing is what fills it.

    WHY IT MATTERS MORE THAN THE RESULT ON THIS SAMPLE. A hundred settled bets cannot
    separate a five percent edge from noise; October finished +48.7 units with 76% of it
    on a single day, which is the same point from the other direction. The closing price
    is an independent read on every bet, win or lose, and it is the only evidence here
    that does not need hundreds of games to mean something.

    EVERY ANGLE IS REPORTED, INCLUDING THE ONES THAT CANNOT BE MEASURED, each with the
    reason. A summary over only the measurable ones, with the rest dropped silently, would
    be a mean CLV over an unstated subset — exactly the mistake _tally's priced/unpriced
    split exists to prevent. `measured` is the denominator to quote.

    Token-gated: it reads what was staked and at what price.
    """
    _check_tools_token(token)
    angles = await db.posted_angles.find({}, {"_id": 0}) \
        .sort("kickoff", -1).to_list(max(1, min(limit, 2000)))
    if not angles:
        return {"angles": 0, "measured": 0, "mean_clv": None, "rows": [],
                "note": "no angles have been logged"}

    days = {(a.get("kickoff") or "")[:10] for a in angles if a.get("kickoff")}
    team_ids = [a["team_id"] for a in angles if a.get("team_id")]
    fixtures = await db.fixtures.find(
        {"$or": [{"home_team_id": {"$in": team_ids}},
                 {"away_team_id": {"$in": team_ids}}]},
        {"_id": 0, "fixture_id": 1, "date": 1,
         "home_team_id": 1, "away_team_id": 1}).to_list(20000)
    # (team, day) -> fixture. A side plays once a day, so this is unambiguous, and it
    # avoids one query per angle.
    by_team_day = {}
    for fx in fixtures:
        day = (fx.get("date") or "")[:10]
        if day not in days:
            continue
        for tid in (fx.get("home_team_id"), fx.get("away_team_id")):
            by_team_day.setdefault((tid, day), fx)

    closing = {d["fixture_id"]: d for d in await db.odds_closing.find(
        {}, {"_id": 0}).to_list(20000)}

    rows, measured, total = [], 0, 0.0
    for a in angles:
        row = {"name": a.get("name"), "line": a.get("line"),
               "direction": a.get("direction"), "subject": a.get("subject"),
               "opponent": a.get("opponent"), "kickoff": a.get("kickoff"),
               "price": a.get("price"), "stake": a.get("stake"),
               "clv": None, "closing": None, "why": None}
        if not a.get("price"):
            row["why"] = "no price was logged for this angle"
            rows.append(row)
            continue
        key, why = odds_feed.market_key(a.get("subject"), a.get("is_home"),
                                        a.get("line"), a.get("direction"))
        if key is None:
            row["why"] = why
            rows.append(row)
            continue
        row["market_key"] = key
        fx = by_team_day.get((a.get("team_id"), (a.get("kickoff") or "")[:10]))
        if not fx:
            row["why"] = "could not find the fixture this angle was about"
            rows.append(row)
            continue
        doc = closing.get(fx["fixture_id"])
        if not doc:
            row["why"] = ("no closing price was captured for this fixture — it cannot be "
                          "fetched after the game, so this one is lost")
            rows.append(row)
            continue
        close = (doc.get("odds") or {}).get(key)
        if close is None:
            row["why"] = f"the closing capture carried no price for {key}"
            rows.append(row)
            continue
        row["closing"] = close
        row["closing_book"] = (doc.get("books") or {}).get(key)
        row["captured_minutes_before"] = doc.get("minutes_before_kickoff")
        row["clv"] = odds_feed.clv_percent(a["price"], close)
        if row["clv"] is not None:
            measured += 1
            total += row["clv"]
        rows.append(row)

    beat = sum(1 for r in rows if isinstance(r.get("clv"), (int, float)) and r["clv"] > 0)
    return {
        "angles": len(angles), "measured": measured,
        # Over the measured rows only, and `measured` is published beside it so the
        # denominator is never implied.
        "mean_clv": round(total / measured, 2) if measured else None,
        "beat_the_close": beat if measured else None,
        "beat_rate": round(beat / measured * 100, 1) if measured else None,
        "reasons": dict(Counter(r["why"] for r in rows if r["why"]).most_common()),
        "rows": rows,
    }


@api_router.get("/backtest")
async def backtest(league_id: str = "all", window: int = 10, min_games: int = 5,
                   model: str = "v1", blocked_weight: float = V3_BLOCKED_WEIGHT,
                   only_covered: bool = False, venue_form: bool = True,
                   user: dict = Depends(get_current_user)):
    """Walk-forward backtest over cached fixture stats: for each past match we predict
    team-corner probabilities from prior form only, then compare to what actually happened.

    VENUE FORM (`venue_form`, default true). Production prices from venue-split form:
    `expected_lambdas` calls `team_split(team, "home"|"away")`, and the shots and
    blocked-shots intent terms are venue-split too. This harness POOLED both venues until
    2026-08-27, so it was never describing production — and that gap is not academic: it
    is what made `venue_delta` look like a +9.1 edge on the chase-board rank test, when it
    was really correcting an error only the harness was making.

    Set `venue_form=false` to reproduce the old pooled basis. When venue_form is on and
    the model is not v3, `pooled_same_sample` returns the pooled basis scored on identical
    rows, so one call says what the fix was worth.

    Row eligibility is gated on POOLED history in both modes, deliberately: the sample
    must not move when the flag is toggled, or the comparison would be between two
    different sets of matches.

    A v3 run always also returns v2 scored on the SAME rows (`v2_same_sample`) —
    comparing a v3 run against a separate v2 run would compare two different samples.

    Two v3 questions, two modes:
    - default: every row is scored, v3 falling back to v2 where a team has no
      blocked-shots history. This is the SHIPPING question — how the model would
      behave in production, uneven coverage included. `rows_using_blocked` says how
      many rows actually got the new term.
    - only_covered=true: rows without blocked history are skipped instead. This is the
      FEATURE question — how much the blocked term is worth where it applies."""
    q = {} if league_id == "all" else {"league_id": league_id}
    matches = await db.fixture_stats.find(q, {"_id": 0}).to_list(30000)
    matches.sort(key=lambda m: m["date"])
    # league averages for the intent terms (blocked shots is None where uncovered)
    all_shots = [m.get("home_shots", 0) for m in matches] + [m.get("away_shots", 0) for m in matches]
    league_shots = (sum(all_shots) / len(all_shots)) if all_shots else 0.0
    all_blocked = [m[f"{side}_blocked_shots"] for m in matches for side in ("home", "away")
                   if m.get(f"{side}_blocked_shots") is not None]
    league_blocked = (sum(all_blocked) / len(all_blocked)) if all_blocked else 0.0

    hist_for = defaultdict(lambda: deque(maxlen=window))
    hist_against = defaultdict(lambda: deque(maxlen=window))
    hist_shots = defaultdict(lambda: deque(maxlen=window))
    hist_fh = defaultdict(lambda: deque(maxlen=window))
    hist_blocked = defaultdict(lambda: deque(maxlen=window))
    # ...and the same history keyed by (team, venue), because that is what production
    # actually prices from. Kept alongside the pooled deques rather than replacing them,
    # so both bases can be scored on identical rows in a single pass.
    hist_for_v = defaultdict(lambda: deque(maxlen=window))
    hist_against_v = defaultdict(lambda: deque(maxlen=window))
    hist_shots_v = defaultdict(lambda: deque(maxlen=window))
    hist_fh_v = defaultdict(lambda: deque(maxlen=window))
    hist_blocked_v = defaultdict(lambda: deque(maxlen=window))
    lines = [4, 5, 6, 7]
    stats = {L: {"n": 0, "pred": 0.0, "hit": 0, "brier": 0.0} for L in lines}
    alt_stats = {L: {"n": 0, "pred": 0.0, "hit": 0, "brier": 0.0} for L in lines}
    preds = skipped_no_blocked = fell_back = 0

    def avg(d):
        return sum(d) / len(d) if d else 0.0

    prob_fn = nb_ge if model in ("v2", "v3") else poisson_ge

    def form(pooled, by_venue):
        """The average production would use. Venue-split, falling back to pooled when
        this team has never played on this venue — which mirrors `expected_lambdas`,
        where `team_split(..., venue)` falls back to overall at played == 0."""
        if venue_form and by_venue:
            return avg(by_venue)
        return avg(pooled)

    for m in matches:
        h, a = m["home_id"], m["away_id"]
        sides = [
            ("home", "away", h, a, m["home_corners"],
             len(hist_for[h]) >= min_games and len(hist_against[a]) >= min_games),
            ("away", "home", a, h, m["away_corners"],
             len(hist_for[a]) >= min_games and len(hist_against[h]) >= min_games),
        ]
        for side, opp_side, team, opp, actual, can in sides:
            if not can:
                continue
            # Row eligibility stays on POOLED history on purpose: the sample must not
            # move when venue_form is toggled, or the two modes would be scored on
            # different rows and the comparison would mean nothing.
            tf_d, oa_d = hist_for[team], hist_against[opp]
            ts_d, fh_d, bl_d = hist_shots[team], hist_fh[team], hist_blocked[team]
            vf_d, voa_d = hist_for_v[(team, side)], hist_against_v[(opp, opp_side)]
            vts_d, vfh_d = hist_shots_v[(team, side)], hist_fh_v[(team, side)]
            vbl_d = hist_blocked_v[(team, side)]

            # blocked coverage follows whichever pool is actually being used
            bl_used = vbl_d if (venue_form and vbl_d) else bl_d
            has_blocked = len(bl_used) >= min_games
            if model == "v3" and not has_blocked:
                if only_covered:
                    skipped_no_blocked += 1
                    continue
                fell_back += 1               # thin history -> v3 prices as v2 would
            # a too-short window is passed as 0 so the fallback fires, rather than
            # letting two games of blocked data masquerade as form
            args = (form(tf_d, vf_d), form(oa_d, voa_d), form(ts_d, vts_d), league_shots,
                    form(fh_d, vfh_d))
            lam = model_lambda(model, *args, avg(bl_used) if has_blocked else 0.0,
                               league_blocked, blocked_weight)
            preds += 1
            for L in lines:
                p = prob_fn(L, lam)
                hit = 1 if actual >= L else 0
                s = stats[L]
                s["n"] += 1; s["pred"] += p; s["hit"] += hit; s["brier"] += (p - hit) ** 2
            # The comparison row. For v3 that is v2 on identical rows. Otherwise it is
            # THIS model with pooled form — the old harness's basis — so one call shows
            # what the fidelity fix was worth.
            if model == "v3":
                lam2 = model_lambda("v2", *args)
                alt_fn = nb_ge
            elif venue_form:
                lam2 = model_lambda(model, avg(tf_d), avg(oa_d), avg(ts_d), league_shots,
                                    avg(fh_d), avg(bl_d) if len(bl_d) >= min_games else 0.0,
                                    league_blocked, blocked_weight)
                alt_fn = prob_fn
            else:
                lam2 = alt_fn = None
            if lam2 is not None:
                for L in lines:
                    p = alt_fn(L, lam2)
                    hit = 1 if actual >= L else 0
                    s = alt_stats[L]
                    s["n"] += 1; s["pred"] += p; s["hit"] += hit; s["brier"] += (p - hit) ** 2
        # update rolling form AFTER predicting (no leakage)
        hist_for[h].append(m["home_corners"]); hist_against[h].append(m["away_corners"]); hist_shots[h].append(m.get("home_shots", 0)); hist_fh[h].append(1 if m.get("home_fh_goals", 0) >= 1 else 0)
        hist_for[a].append(m["away_corners"]); hist_against[a].append(m["home_corners"]); hist_shots[a].append(m.get("away_shots", 0)); hist_fh[a].append(1 if m.get("away_fh_goals", 0) >= 1 else 0)
        for tid, side, other in ((h, "home", "away"), (a, "away", "home")):
            hist_for_v[(tid, side)].append(m[f"{side}_corners"])
            hist_against_v[(tid, side)].append(m[f"{other}_corners"])
            hist_shots_v[(tid, side)].append(m.get(f"{side}_shots", 0))
            hist_fh_v[(tid, side)].append(1 if m.get(f"{side}_fh_goals", 0) >= 1 else 0)
            bl = m.get(f"{side}_blocked_shots")
            if bl is not None:              # uncovered fixtures never enter the window
                hist_blocked[tid].append(bl)
                hist_blocked_v[(tid, side)].append(bl)

    out = {"league_id": league_id, "model": model, "window": window, "min_games": min_games,
           "venue_form": venue_form,
           "matches": len(matches), "predictions": preds, **_backtest_summary(stats, lines)}
    if venue_form and model != "v3":
        out["pooled_same_sample"] = _backtest_summary(alt_stats, lines)
        out["note"] = ("venue_form=true mirrors production, which prices from venue-split "
                       "form. pooled_same_sample is the old harness basis on identical "
                       "rows — the difference is what the fidelity fix was worth.")
    if model == "v3":
        out["blocked_weight"] = blocked_weight
        out["only_covered"] = only_covered
        out["skipped_no_blocked_history"] = skipped_no_blocked
        out["rows_using_blocked"] = preds - fell_back
        out["rows_fell_back_to_v2"] = fell_back
        out["v2_same_sample"] = _backtest_summary(alt_stats, lines)
        out["note"] = ("v3 is a candidate, not live pricing. Compare against v2_same_sample, "
                       "not against a separate v2 run — that would be a different sample. "
                       + ("only_covered=true: scored only where blocked history exists (what the "
                          "feature is worth where it applies)."
                          if only_covered else
                          "Default mode: every row scored, falling back to v2 where blocked "
                          "history is short (what shipping this would actually do)."))
    return out


@api_router.get("/leagues/{league_id}/teams")
async def get_teams(league_id: str, split: str = "overall", window: int = 5, user: dict = Depends(get_current_user)):
    teams = await db.teams.find({"league_id": league_id}, {"_id": 0}).to_list(100)
    out = []
    for t in teams:
        src = _src(t)
        s = team_split(src, split, window)
        overall = team_split(src, "overall", 0)
        out.append({"team_id": t["team_id"], "name": t["name"], "played": s["played"],
                    "for_avg": s["for_avg"], "against_avg": s["against_avg"],
                    "total_avg": s["total_avg"], "season_total_avg": overall["total_avg"],
                    "features": team_features(src, split, window)})
    out.sort(key=lambda x: x["for_avg"], reverse=True)
    return out


CORNER_TABLE_SPLITS = ("overall", "home", "away")

# How many recent games each window keeps. "all" is the season; the other two answer the
# question a season average cannot — what a side is doing NOW. A table that only knows
# the season cannot tell a side that has started winning eight a game from one that has
# been winning eight all year and has just stopped.
#
# THE WINDOW IS APPLIED INSIDE THE VENUE, not before it. The last five HOME games are the
# five most recent games played at home, not whichever of the last five overall happened
# to be at home — the second would give a side that has just played four away games a
# one-game "last five at home", which is a different and much worse number.
CORNER_TABLE_WINDOWS = {"all": 0, "10": 10, "5": 5}


def _corner_table_split(matches: List[dict], split: str, window: int = 0) -> dict:
    """One venue's row for a team over one window: corners both ways, and the shots.

    `covered` RIDES ON EVERY SHOT FIGURE, because the provider's coverage of shots is not
    the coverage of corners — a side can have twelve games of corner data and four of
    shots on target, and an average over four games sorted into a league table looks
    exactly like an average over twelve. A column that can quietly be a four-game sample
    has to say so, and the figure is None rather than zero where nothing is covered:
    "no data" and "no shots" are different claims and only one of them is true.
    """
    pool = (matches if split == "overall"
            else [m for m in matches if bool(m.get("home")) == (split == "home")])
    pool = pool[-window:] if window else pool
    n = len(pool)
    feats = team_features(pool)
    return {
        "games": n,
        "corners_won": round(sum(m["corners_for"] for m in pool) / n, 2) if n else None,
        "corners_conceded": round(sum(m["corners_against"] for m in pool) / n, 2) if n else None,
        "shots": feats["shots_for"],
        "shots_against": feats["shots_against"],
        "shots_on_target": feats["shots_on_target_for"],
        "shots_on_target_against": feats["shots_on_target_against"],
        "covered": {"shots": feats["covered"]["shots"],
                    "shots_on_target": feats["covered"]["shots_on_target"]},
    }


@api_router.get("/leagues/{league_id}/corner-table")
async def corner_table(league_id: str, user: dict = Depends(get_current_user)):
    """Corner-league standings: teams with corners won and conceded, and the shot columns.

    EVERY VENUE AND EVERY WINDOW IN ONE PAYLOAD. A league has twenty-odd teams and nine
    small blocks each, which is smaller than the page already carries — and sending them
    together means switching to "away, last five" is instant and cannot show a split that
    disagrees with the one beside it. A per-view request would also have to decide what to
    show while it was in flight, which is a problem this does not have.

    AND THE SORT IS THE CALLER'S. Everything needed to rank by any column is here, so the
    table reorders in the browser. A server-side sort would be a round trip to reorder
    twenty rows that are already on screen.

    The top-level corners/shots fields are the OVERALL season split, kept flat because
    that is the shape this endpoint has always had.
    """
    teams = await db.teams.find({"league_id": league_id}, {"_id": 0}).to_list(200)
    league = await db.leagues.find_one({"league_id": league_id}, {"_id": 0}) or {}
    out = []
    for t in teams:
        real = t.get("real_matches") or []
        splits = {s: {w: _corner_table_split(real, s, n)
                      for w, n in CORNER_TABLE_WINDOWS.items()}
                  for s in CORNER_TABLE_SPLITS}
        o = splits["overall"]["all"]
        feats = team_features(real)
        out.append({"team_id": t["team_id"], "name": t["name"], "games": o["games"],
                    # Flat and zero-filled, as this endpoint has always returned them.
                    "corners_won": o["corners_won"] or 0.0,
                    "corners_conceded": o["corners_conceded"] or 0.0,
                    "shots": o["shots"] or 0.0,
                    "real_samples": t.get("real_samples", 0),
                    "shots_on_target": feats["shots_on_target_for"],
                    "blocked_shots": feats["blocked_shots_for"],
                    "dangerous_attacks": feats["dangerous_attacks_for"],
                    "splits": splits,
                    "features": feats})
    out.sort(key=lambda x: x["corners_won"], reverse=True)
    return {"league_id": league_id, "league_name": league.get("name", league_id),
            "country": league.get("country", ""), "teams": out}


async def _odds_for(fixture_id: str) -> Dict[str, float]:
    """Every price this app holds for one fixture — typed in OR fetched.

    WHY THIS READS BOTH STORES. The value board merged them from the day fetching landed
    and nothing else did, so a market the feed had priced showed a live EV on the Value
    page and an empty box on the fixture's own page. A price that exists on one screen and
    not on the next is worse than no price at all: it does not read as a feature boundary,
    it reads as the site being wrong about something, and then neither screen gets
    believed. This function is what the fixture page, the league list, the scanner and bet
    logging all go through, so merging here is what makes the site agree with itself.

    MANUAL STILL WINS, PER MARKET, via odds_feed.merge_prices — a human who typed a number
    has seen the market and chosen it, and a fetch must never quietly replace that.

    TWO QUERIES INSTEAD OF ONE, and this is called inside a loop over fixtures by
    /leagues/{id}/fixtures. That loop was already one query per fixture; this makes it two,
    which is why `_odds_for_many` exists beside it — any caller holding a list of fixtures
    should use that instead and pay two queries in total.
    """
    doc, feed = await asyncio.gather(
        db.odds.find_one({"fixture_id": fixture_id}, {"_id": 0}),
        db.odds_feed.find_one({"fixture_id": fixture_id}, {"_id": 0}))
    return {k: v["price"] for k, v in _merge_one(doc, feed).items()}


async def _odds_and_books_for(fixture_id: str):
    """One fixture's prices AND who quoted each fetched one.

    `_odds_for` throws the names away — it returns prices alone, and every screen built on
    `get_fixture_model` therefore printed a price with no source: thirty-four priced
    markets on a fixture, nought with a bookmaker against them, while the streak board
    beside it named every one. The streak board builds its rungs through
    `fixture_price_ladder`, which has taken a `books` map for weeks; everything else comes
    through `build_markets`, which had nowhere to put one.

    Same two queries as `_odds_for`, so no screen pays for this. Kept as a separate
    function rather than changing that one's return shape, because five callers read it
    as a plain price map and a tuple would break every one of them.
    """
    doc, feed = await asyncio.gather(
        db.odds.find_one({"fixture_id": fixture_id}, {"_id": 0}),
        db.odds_feed.find_one({"fixture_id": fixture_id}, {"_id": 0}))
    merged = _merge_one(doc, feed)
    return ({k: v["price"] for k, v in merged.items()},
            feed_book_names((feed or {}).get("books"),
                            {k: v["source"] for k, v in merged.items()}),
            {k: v["feed_price"] for k, v in merged.items() if v.get("feed_better")},
            # HOW FAR EACH FETCHED PRICE HAS DRIFTED SINCE IT OPENED. "opening" and not
            # "previous" here, which is the opposite of the value board's choice and
            # deliberately so: this document is read whole and unsliced, so the full move
            # is available, and a reader who has opened one fixture wants the week's drift
            # rather than the last hour's. See the projection note in _merged_prices for
            # why the board cannot ask the same question.
            odds_feed.drifts(feed or {}, since="opening"))


def _merge_one(manual: Optional[dict], feed: Optional[dict]) -> Dict[str, dict]:
    """One fixture's two documents -> per-key prices, each labelled with its source.

    The staleness rule lives here rather than in merge_prices because it is about the
    DOCUMENT's clock, not the price: a number older than a sync cycle has had team news
    happen underneath it.

    IT APPLIES TO BOTH DOCUMENTS NOW. This used to read "a hand-typed one is left alone at
    any age because somebody chose to put it there and nothing here knows better", and
    that reasoning does not survive its own first sentence: team news happens underneath a
    typed price exactly as it does underneath a fetched one, and the typing was a choice
    made against the market as it stood that day, not this one.

    Jong AZ v FC OSS was priced by hand on 27 November and still setting the ladder on 7
    December — ten days, through a round of fixtures, with the typed numbers sitting above
    every live quote. odds_feed.allowed_age_hours already scales the tolerance with the
    distance to kick-off, which is the rule this wants: three hours before kick-off it
    allows twelve hours and refuses that price, while the four fixtures priced by hand
    earlier the same day are three to seven hours old and stand.

    So there is one clock rule and both documents are held to it. Aged out, the typed odds
    fall back to the feed rather than to nothing, which is the whole reason the feed is
    fetched for fixtures that already have a price.
    """
    feed_odds = (feed or {}).get("odds") or {}
    # The kick-off is carried on the feed document, so a fixture with no feed has no
    # distance to measure against and both halves fall back to the twelve-hour floor —
    # deliberately the conservative end, as allowed_age_hours says of an unknown distance.
    kickoff = (feed or {}).get("kickoff") or (manual or {}).get("kickoff")
    if feed_odds and _feed_is_stale((feed or {}).get("fetched_at"), kickoff):
        feed_odds = {}
    manual_odds = (manual or {}).get("odds") or {}
    if manual_odds and _typed_is_stale((manual or {}).get("updated_at"), kickoff):
        manual_odds = {}
    return odds_feed.merge_prices(manual_odds, feed_odds)


def _typed_is_stale(updated_at, kickoff=None) -> bool:
    """True when a HAND-TYPED price is old enough that team news has happened under it.

    THE SAME CLOCK RULE AS THE FEED, WITH ONE ASYMMETRY: no timestamp is not stale here,
    where for a fetched price it is.

    That is not a softening, it is the difference between the two stores. odds_feed writes
    `fetched_at` on every write, so a feed document without one is malformed and refusing
    it costs nothing. db.odds predates `updated_at` entirely — the test suite still calls
    those documents "a price from before timestamps existed" — so treating a missing clock
    as stale deletes every price typed before the field was added.

    Which is what the first version of this did, and two tests caught it: the value board
    went to zero rows. They were right to. That board's stated invariant is "six prices
    in, six rows out — whatever is wrong with them", because it returns everything it
    looked at labelled with WHY, so a screen can explain an absence instead of a fixture
    silently not being there.

    And nothing is lost by the narrower rule. The case this exists for — Jong AZ, typed on
    27 November and read on 7 December — has a timestamp. A price that can be shown to be
    too old is refused; one whose age cannot be known is left to the reader, as it always
    was.
    """
    if not updated_at:
        return False
    return _feed_is_stale(updated_at, kickoff)


def _feed_is_stale(fetched_at, kickoff=None) -> bool:
    """True when a fetched price is too old to rank on, or carries no readable clock.

    THE RULE LIVES IN odds_feed SO THE FETCHER OBEYS THE SAME ONE. This function and
    fetch_odds.unpriced_ahead used to decide separately — twelve hours flat here, "has a
    price at all" there — and between them a fixture could be priced and invisible
    simultaneously, permanently, with nothing able to notice. A price this refuses is now
    a price the fetcher re-asks.

    Judged against the distance to kick-off rather than the clock alone: books post a
    Saturday corner market on the Monday, and a Monday price for a Saturday game is the
    market for that game, not a memory of it. See odds_feed.allowed_age_hours.
    """
    return odds_feed.price_is_stale(fetched_at, kickoff)


async def _odds_for_many(fixture_ids) -> Dict[str, dict]:
    """Prices and their source for many fixtures, in TWO queries rather than two per row.

    `{fixture_id: {"odds": {key: price}, "source": "manual" | "api"}}`.

    The boards that carry a price column — streaks, the chase board and everything built
    on them — read their odds in bulk precisely because a per-fixture query across a few
    hundred rows is what makes a board slow. Adding the feed had to keep that property.

    THE SOURCE IS PER FIXTURE HERE, NOT PER MARKET, because that is the question its one
    consumer asks: `projection["odds_source"]` feeds the frontend's isRealPrice, which
    decides whether a row may be published as carrying a real price at all. It answers
    "manual" whenever a human typed anything on this fixture, so the flag keeps the exact
    meaning every existing caller already reads it as, and "api" only when none did.
    """
    ids = [f for f in (fixture_ids or []) if f]
    if not ids:
        return {}
    cap = len(ids) + 100
    manual, feed = await asyncio.gather(
        db.odds.find({"fixture_id": {"$in": ids}}, {"_id": 0}).to_list(cap),
        db.odds_feed.find({"fixture_id": {"$in": ids}}, {"_id": 0}).to_list(cap))
    m = {d["fixture_id"]: d for d in manual}
    f = {d["fixture_id"]: d for d in feed}
    out: Dict[str, dict] = {}
    for fid in set(m) | set(f):
        merged = _merge_one(m.get(fid), f.get(fid))
        if not merged:
            continue
        out[fid] = {
            "odds": {k: v["price"] for k, v in merged.items()},
            # Who quoted each fetched price, so a post can say "via Sky Bet". Fetched
            # prices only — see feed_book_names for why a typed price gets no name.
            "books": feed_book_names((f.get(fid) or {}).get("books"),
                                     {k: v["source"] for k, v in merged.items()}),
            # `.get("odds")` and not the document's presence: a row can exist carrying an
            # empty odds dict, and that is not a human having chosen anything.
            "source": (m.get(fid) or {}).get("source") if (m.get(fid) or {}).get("odds")
            else odds_feed.SOURCE,
        }
    return out


async def purge_orphan_odds(database=None) -> int:
    """Delete stored prices whose fixture no longer exists. Returns how many went.

    THIS IS THE BUG THAT EMPTIED THE VALUE BOARD, and it is worth writing down because
    nothing about it was visible from either end.

    The demo seeder gave every mock fixture `str(uuid.uuid4())` and wrote a matching odds
    document. When real data arrived, `sync_real` deleted the mock FIXTURES — and left
    the odds behind, because odds are user data and deleting them on every sync would
    destroy prices someone had typed in. Five thousand-odd price documents pointing at
    fixtures that no longer existed, none of them reachable, none of them visible.

    They were not merely useless, they were CROWDING OUT the real ones. The board read
    `db.odds.find({}).to_list(5000)` — natural order, oldest first, which is exactly the
    dead seed data. Every price entered on the live site sat past the cap and was never
    read at all. The board was not filtering them out; it was never seeing them.

    So they go, on boot and after every sync. Three guards:

      - nothing happens unless the fixtures collection is populated, so a half-loaded
        database is never read as "no fixtures exist, delete everything";
      - the ids are diffed in memory, so the delete names exactly what it removes rather
        than leaning on a huge $nin;
      - AND A PRICE YOU TYPED IN RECENTLY IS NEVER DELETED. `sync_real` only keeps
        UPCOMING fixtures, so every game drops off the list once it has been played —
        which makes its price an orphan through no fault of anyone's. Deleting those the
        moment the whistle goes would erase your record of what you backed. Only prices
        with no timestamp at all (exactly the dead seed data, which was written before
        stamping existed) or older than ORPHAN_KEEP_DAYS are removed.
    """
    dbx = database if database is not None else db
    live = {f["fixture_id"] for f in
            await dbx.fixtures.find({}, {"_id": 0, "fixture_id": 1}).to_list(50000)}
    if not live:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=ORPHAN_KEEP_DAYS)
    orphans = []
    for d in await dbx.odds.find({}, {"_id": 0, "fixture_id": 1, "updated_at": 1}).to_list(100000):
        if d["fixture_id"] in live:
            continue
        try:
            stamped = datetime.fromisoformat(d["updated_at"])
            if stamped.tzinfo is None:
                stamped = stamped.replace(tzinfo=timezone.utc)
        except Exception:
            stamped = None                       # unstamped, or unreadable — seed data
        if stamped is None or stamped < cutoff:
            orphans.append(d["fixture_id"])
    orphans.sort()
    removed = 0
    for i in range(0, len(orphans), 1000):
        res = await dbx.odds.delete_many({"fixture_id": {"$in": orphans[i:i + 1000]}})
        removed += res.deleted_count
    return removed


@api_router.get("/leagues/{league_id}/fixtures")
async def get_fixtures(league_id: str, user: dict = Depends(get_current_user)):
    fixtures = await db.fixtures.find({"league_id": league_id}, {"_id": 0}).to_list(100)
    fixtures.sort(key=lambda x: x["date"])
    out = []
    for fx in fixtures:
        odds = await _odds_for(fx["fixture_id"])
        model = await get_fixture_model(fx, odds)
        best = None
        for m in model["markets"]:
            if m["ev"] is not None and (best is None or m["ev"] > best["ev"]):
                best = m
        out.append({**fx, "lambdas": model["lambdas"], "confidence": model["confidence"],
                    "has_odds": len(odds) > 0, "best_bet": best})
    return out


# ----------------------------- Reading a team in plain English -----------------------------
# The site had the numbers and never said what they MEANT. "4.33 / 5.67 / 10.00" is a fact;
# "wins a lot of corners but leaks them at the other end" is a read, and only one of those
# tells a newcomer whether to care.
#
# Every trait carries the number it came from and the games behind it. Nothing here is
# generated prose — each is a threshold on a measured average, so it cannot say something
# the data does not, and it stays silent rather than guessing when the sample is thin.

PROFILE_MIN_GAMES = 4      # below this a "trait" is noise wearing a confident sentence
# How many context lines a pick is published with. Low on purpose: the module verifies
# every line it can and hands back the lot, and a panel that prints twenty sentences
# buries the one number the reader came for. Three is a run, a reason and the opponent.
PICK_CONTEXT_LINES = 3
BIG_EDGE, MILD_EDGE = 1.20, 1.08


def _trait(key, label, text, value, league_avg, tone):
    return {"key": key, "label": label, "text": text, "value": round(value, 2),
            "league_avg": round(league_avg, 2),
            "delta_pct": round((value / league_avg - 1) * 100) if league_avg else None,
            "tone": tone}


def team_profile(team: dict, venue: str, league_avg: float) -> dict:
    """A short read on a team at the venue it is about to play, from its own corner record.

    `league_avg` is corners won per team per game, so it is the yardstick for BOTH sides of
    the ledger: winning more than it is a good attack, conceding more than it is a leaky
    defence."""
    pool = _venue_matches(team, venue)
    games = len(pool)
    out = {"venue": venue, "games": games, "traits": [], "summary": None}
    if games < PROFILE_MIN_GAMES or not league_avg:
        out["summary"] = f"Only {games} game(s) on this venue — too few to read anything into."
        return out

    won = sum(m["corners_for"] for m in pool) / games
    conceded = sum(m["corners_against"] for m in pool) / games
    where = "at home" if venue == "home" else "away from home"

    if won >= league_avg * BIG_EDGE:
        out["traits"].append(_trait("attack", "Big corner threat",
            f"Wins {won:.1f} corners a game {where} — well above the {league_avg:.1f} average.",
            won, league_avg, "strong"))
    elif won >= league_avg * MILD_EDGE:
        out["traits"].append(_trait("attack", "Good for corners",
            f"Wins {won:.1f} a game {where}, a bit above average.", won, league_avg, "streak"))
    elif won <= league_avg / BIG_EDGE:
        out["traits"].append(_trait("attack", "Quiet attack",
            f"Only {won:.1f} corners a game {where} — below the {league_avg:.1f} average.",
            won, league_avg, "under"))

    # Corners CONCEDED. High is the interesting one here: it is the half of a mismatch the
    # opposing team's price is built on.
    if conceded >= league_avg * BIG_EDGE:
        out["traits"].append(_trait("defence", "Leaks corners",
            f"Concedes {conceded:.1f} a game {where} — the sort of defence that feeds the "
            f"other side's corner count.", conceded, league_avg, "edge"))
    elif conceded <= league_avg / BIG_EDGE:
        out["traits"].append(_trait("defence", "Strong defence",
            f"Concedes just {conceded:.1f} a game {where}, one of the tighter records here.",
            conceded, league_avg, "strong"))

    # Does this team travel? Only worth saying when both splits have enough games.
    other = _venue_matches(team, "away" if venue == "home" else "home")
    if len(other) >= PROFILE_MIN_GAMES:
        other_won = sum(m["corners_for"] for m in other) / len(other)
        if won >= other_won * BIG_EDGE:
            out["traits"].append(_trait("venue", f"Much better {where}",
                f"{won:.1f} corners a game {where} against {other_won:.1f} elsewhere.",
                won, other_won, "strong"))
        elif other_won >= won * BIG_EDGE:
            out["traits"].append(_trait("venue", f"Weaker {where}",
                f"Only {won:.1f} {where} against {other_won:.1f} elsewhere.",
                won, other_won, "under"))

    out["summary"] = (" ".join(t["text"] for t in out["traits"])
                      if out["traits"] else
                      f"Nothing unusual — around the league average at both ends "
                      f"({won:.1f} won, {conceded:.1f} conceded {where}).")
    return out


# ----------------------------- What could change the game -----------------------------
# The scenarios that decide a corner bet after kick-off. A corner count is driven by who
# has to chase: a team that goes ahead early can stop attacking, and a team behind piles
# forward. So the risk to a corners-over is the backed team scoring FIRST, and the gift is
# the other side going down to ten or falling behind.
#
# Each factor is measured or it is not shown, with ONE exception that is labelled as such:
# red cards are not in the data at all (the sync collects shots, on-target, blocked and
# dangerous attacks — no cards), so that entry carries no number and says why.

def key_factors(team: dict, opp: dict, venue: str, team_name: str, opp_name: str,
                league_teams: Optional[List[dict]] = None) -> List[dict]:
    """Ranked list of what would help or hurt a corners-over on `team`."""
    out = []
    opp_venue = "away" if venue == "home" else "home"
    gp = goal_profile(team.get("real_matches") or [], venue)
    fg = gp.get("first_goal") or {}
    states = team_state_splits(team.get("real_matches") or [], venue)
    ht = (states.get("ht") or {})

    # RISK: this team scores early and stops needing corners.
    pct, when = fg.get("scored_first_pct"), fg.get("avg_first_scored_min")
    if pct is not None and gp.get("games", 0) >= PROFILE_MIN_GAMES:
        detail = f"{team_name} score first in {pct:.0f}% of these games"
        if when is not None:
            detail += f", on average around {when:.0f}'"
        out.append({"key": "early_goal", "kind": "risk", "title": "An early goal for them",
                    "detail": detail + ". A side that goes in front early can settle and "
                              "stop forcing the play, which is what flattens a corner count.",
                    "games": gp["games"]})

    # The same idea, but MEASURED on this team rather than argued: corners in games they
    # led at the break versus games they trailed.
    lead, trail = ht.get("leading") or {}, ht.get("trailing") or {}
    if (lead.get("won") is not None and trail.get("won") is not None
            and lead.get("games", 0) >= 2 and trail.get("games", 0) >= 2):
        gap = trail["won"] - lead["won"]
        if abs(gap) >= 0.5:
            chasing = gap > 0
            out.append({
                "key": "chase", "kind": "boost" if chasing else "risk",
                "title": "Chasing suits them" if chasing else "They fade when behind",
                "detail": (f"{trail['won']:.1f} corners a game when behind at half-time "
                           f"({trail['games']} games) against {lead['won']:.1f} when ahead "
                           f"({lead['games']}). "
                           + ("Falling behind is good news for this bet."
                              if chasing else
                              "Going behind has not made them attack more.")),
                "games": trail["games"] + lead["games"]})

    # BOOST: the opponent is the one who tends to be chasing.
    opp_gp = goal_profile(opp.get("real_matches") or [], opp_venue) if opp else {}
    opp_pct = (opp_gp.get("first_goal") or {}).get("scored_first_pct")
    if opp_pct is not None and opp_gp.get("games", 0) >= PROFILE_MIN_GAMES and opp_pct <= 40:
        out.append({"key": "opp_slow", "kind": "boost", "title": f"{opp_name} rarely lead",
                    "detail": f"They score first in only {opp_pct:.0f}% of their games here, "
                              "so this is more often played on your team's terms.",
                    "games": opp_gp["games"]})

    # CARDS. See the note above `_card_factors`: reds are too rare to rate from a team's
    # own games, so the question is answered by the league's climate, both sides' fouls and
    # yellows, and what these two produced last time they met.
    out.extend(_card_factors(team, opp, venue, team_name, opp_name, league_teams))
    return out


# ----------------------------- Cards, honestly -----------------------------
# THE FIRST VERSION OF THIS WAS NOISE WEARING A PERCENTAGE. It reported a team's red-card
# rate from its venue window — six to nine games — and the corners in those games. At that
# sample the numbers cannot carry the claim: 1 red in 9 games is a rate somewhere between
# 2% and 44%, 0 in 9 is anywhere up to 30%, and the corner average behind it was drawn from
# one or two matches, where a single game swings the mean by three corners.
#
# So reds are no longer a rate. They are a COUNT with the window it came from, and the
# question "is this a card game?" is answered by three things that are actually measurable:
#
#   1. THE LEAGUE'S CLIMATE. Cards vary far more between leagues than between teams, and
#      a red is only a live factor at all in a league that produces them.
#   2. FOULS AND YELLOWS. Twenty-odd fouls and several yellows a match, versus one red
#      every several matches — these are the dense version of "likely to be carded".
#   3. THE HEAD-TO-HEAD. Free: every stored match carries the opponent's name, so a
#      card-heavy history between these two is a query, not an API call.

CLIMATE_MIN_GAMES = 40     # a league rate needs a league's worth of matches behind it
DISCIPLINE_MIN_GAMES = 6
FOUL_EDGE = 1.12           # how far above the league average is worth remarking on


def _card_rows(matches: List[dict]) -> List[dict]:
    """Matches whose cards were actually collected. A fixture the backfill never reached
    carries no key, and must not be counted as a clean one."""
    return [m for m in matches or [] if m.get("yellow_cards_for") is not None
            or m.get("red_cards_for") is not None]


def _mean(rows: List[dict], key: str) -> Optional[float]:
    vals = [m[key] for m in rows if m.get(key) is not None]
    return (sum(vals) / len(vals)) if vals else None


def card_climate(teams: List[dict]) -> Optional[dict]:
    """How many cards this league produces, and how often a match contains a red.

    Counted over TEAM-matches, which is what the store holds — every fixture appears once
    per side. Cards-per-team doubles cleanly into cards-per-match, and "did this match
    contain a red" is the same answer from either side's row, so the share is match-level
    even though the rows are not."""
    rows = _card_rows([m for t in teams or [] for m in _src(t)])
    if len(rows) < CLIMATE_MIN_GAMES:
        return None
    per_team = ((_mean(rows, "yellow_cards_for") or 0.0)
                + (_mean(rows, "red_cards_for") or 0.0))
    reds = sum(1 for m in rows
               if (m.get("red_cards_for") or 0) or (m.get("red_cards_against") or 0))
    return {"games": len(rows), "cards_per_match": round(per_team * 2, 2),
            "red_share": reds / len(rows),
            "fouls_per_team": _mean(rows, "fouls_for")}


def team_discipline(team: dict) -> Optional[dict]:
    """A team's fouls and yellows per game, over ALL its matches.

    Not venue-split, deliberately: fouling is a trait rather than a home-or-away habit, and
    the split would halve a sample that is the whole point of using fouls instead of reds."""
    rows = _card_rows(_src(team))
    if len(rows) < DISCIPLINE_MIN_GAMES:
        return None
    return {"games": len(rows), "yellows": _mean(rows, "yellow_cards_for"),
            "fouls": _mean(rows, "fouls_for"),
            "reds": sum(m.get("red_cards_for") or 0 for m in rows)}


#: The tag every card and referee row carries. The fixture panel shows this whole family
#: only on a game that looks like a card game — see cardGate.js for the rule and why.
#: Tagged here rather than listed there so adding a sixth card row cannot quietly slip
#: past the gate and back onto every fixture.
CARD_FAMILY = "cards"


def h2h_cards(team: dict, opp_name: str) -> Optional[dict]:
    """What happened last time these two met, card-wise.

    Matched on the opponent NAME stored with every match — both sides come from the same
    provider, so the strings agree. Costs nothing: this is already in the database."""
    if not opp_name:
        return None
    rows = [m for m in _card_rows(_src(team))
            if str(m.get("opponent") or "").strip().lower() == opp_name.strip().lower()]
    if not rows:
        return None
    rows.sort(key=lambda m: str(m.get("date") or ""))
    last = rows[-1]
    cards = ((last.get("yellow_cards_for") or 0) + (last.get("yellow_cards_against") or 0)
             + (last.get("red_cards_for") or 0) + (last.get("red_cards_against") or 0))
    return {"meetings": len(rows), "cards": cards, "date": last.get("date"),
            "reds": (last.get("red_cards_for") or 0) + (last.get("red_cards_against") or 0),
            "corners": (last.get("corners_for") or 0) + (last.get("corners_against") or 0)}


def _card_factors(team, opp, venue, team_name, opp_name, league_teams=None) -> List[dict]:
    """Is this a card game, and does it matter here? Four rows, none of them a rate the
    sample cannot support."""
    out = []
    climate = card_climate(league_teams or [])
    disc = team_discipline(team)
    opp_disc = team_discipline(opp) if opp else None

    if climate is None and disc is None:
        # No card history at all yet. Say what is missing rather than dropping the topic:
        # a sending-off is still the biggest in-play swing there is.
        out.append({"key": "red_card", "kind": "watch", "family": CARD_FAMILY,
                    "title": "A red card either way",
                    "detail": f"A sending-off for {opp_name} is the best thing that can happen "
                              f"to a corners-over — ten men defend deeper and concede more. One "
                              f"for {team_name} is the worst. No card history collected yet, so "
                              "there is no number on this.",
                    "games": None, "measured": False})
        return out

    # 1. THE LEAGUE. Whether cards are a live factor here at all.
    if climate:
        share = climate["red_share"] * 100
        out.append({
            "key": "card_climate", "kind": "watch", "family": CARD_FAMILY,
            "title": "Cards in this league",
            # WHAT THE GATE READS. The panel shows this family only on a game that looks
            # like a card game, and it must decide that from numbers rather than by
            # pattern-matching the sentence below.
            "cards_per_match": climate["cards_per_match"],
            "detail": (f"{climate['cards_per_match']:.1f} cards a match, and a red in "
                       f"{share:.0f}% of them. "
                       + ("Sendings-off are common enough here to be worth watching."
                          if share >= 12 else
                          "Reds are rare enough here that this is unlikely to be the game "
                          "that turns on one.")),
            "games": climate["games"], "measured": True})

    # 2. FOULS AND YELLOWS — the dense signal, for both sides.
    for who, d, label in ((team_name, disc, "risk"), (opp_name, opp_disc, "boost")):
        if not d or not climate:
            continue
        bits = []
        if d["fouls"] is not None and climate["fouls_per_team"]:
            bits.append(f"{d['fouls']:.1f} fouls a game against a league {climate['fouls_per_team']:.1f}")
        if d["yellows"] is not None:
            bits.append(f"{d['yellows']:.1f} yellows")
        if not bits:
            continue
        hot = (d["fouls"] is not None and climate["fouls_per_team"]
               and d["fouls"] >= climate["fouls_per_team"] * FOUL_EDGE)
        # Whose discipline it is decides which way it points: this team getting carded is
        # the risk to a corners-over on them, the opponent getting carded is the gift.
        mine = label == "risk"
        out.append({
            "key": f"discipline_{'team' if mine else 'opp'}",
            "kind": (label if hot else "watch"),
            "family": CARD_FAMILY,
            # `hot` is the measured bit: this side fouls enough above the league rate to
            # be worth a line. The kind already encodes it, but only by being something
            # other than "watch", which is a fact about rendering rather than about cards.
            "hot": bool(hot),
            "title": f"{who} and the referee",
            # The two sides get different sentences on purpose. When both fire — which is
            # exactly the card game worth flagging — one shared line reads as boilerplate
            # and buries the fact that they point in opposite directions.
            "detail": (f"{' · '.join(bits)}. "
                       + (("They give the referee plenty to think about, which is the risk "
                           "here: their man off is what kills the bet."
                           if mine else
                           "They give the referee plenty to think about — and it is THEIR "
                           "man off that makes this bet, not yours.")
                          if hot else
                          ("Nothing unusual, so a sending-off would be luck rather than a "
                           "pattern."
                           if mine else
                           "Nothing unusual from them either, so do not price in ten men."))),
            "games": d["games"], "measured": True})

    # 3. THE HEAD-TO-HEAD, which is what makes a fixture a card game more than either team.
    h = h2h_cards(team, opp_name)
    if h:
        when = str(h["date"] or "")[:10]
        out.append({
            "key": "h2h_cards", "kind": "watch", "family": CARD_FAMILY,
            "title": "Last time these two met",
            "cards": h["cards"], "reds": h["reds"], "meetings": h["meetings"],
            "detail": (f"{h['cards']} card{'' if h['cards'] == 1 else 's'}"
                       + (f" and {h['reds']} sending{'' if h['reds'] == 1 else 's'}-off"
                          if h["reds"] else "")
                       + f", {h['corners']} corners"
                       + (f" ({when})" if when else "") + ". "
                       + ("A meeting like that is the sort that produces another."
                          if h["cards"] >= 5 or h["reds"] else
                          "A quiet one, for what one game is worth.")),
            "games": h["meetings"], "measured": True})

    # 4. REDS — a COUNT with its window. Never a percentage: see the note at the top.
    if disc:
        out.append({
            "key": "red_card",
            "kind": "risk" if disc["reds"] else "boost",
            "family": CARD_FAMILY, "reds": disc["reds"],
            "title": f"{team_name} sendings-off",
            "detail": (f"{disc['reds']} in their last {disc['games']} games. "
                       if disc["reds"] else
                       f"None in their last {disc['games']} games. ")
                      + "Too few either way to turn into a rate — this is the count, not a "
                        "claim about how likely the next one is.",
            "games": disc["games"], "measured": True})
    return out


# BEFORE /fixtures/{fixture_id}, AND THAT IS THE WHOLE REASON IT LIVES UP HERE.
# FastAPI matches routes in the order they are registered, so the parameterised route
# below swallowed this one: /api/fixtures/played resolved with fixture_id="played"
# and answered 404 "Fixture not found". The endpoint was unreachable in production —
# not broken, not slow, just never called, and a 404 that names a fixture reads like a
# bad id rather than a route that cannot be hit. Any further literal /fixtures/<word>
# route has to go above that decorator too.
#: How far back the review reaches by default. The played store keeps 30 days, so a week
#: is a review and a month is the whole archive.
REVIEW_DAYS = 7

#: How many of a team's most recent played games a line's history looks through. The
#: store keeps 30 days, so this is deeper than the archive and the cap never bites on one
#: team — it exists so the week card, which asks for sixty teams at once, cannot turn a
#: price lookup into a scan of everything ever played.
LINE_HISTORY_SCAN = 40


async def _odds_by_fixture(fixture_ids: List[str]) -> Dict[str, Dict[str, float]]:
    """Every stored price for these fixtures, hand-typed and fetched merged.

    The same merge the boards use, so a reviewed line is graded against the number the
    board actually showed — a review computed off a different price than the one that was
    published is worse than no review.
    """
    got = await _odds_for_many(fixture_ids)
    return {fid: (row.get("odds") or {}) for fid, row in got.items()}


@api_router.get("/line-history")
async def line_history(team_id: str, key: str, limit: int = 6,
                       token: Optional[str] = None,
                       user: dict = Depends(get_current_user)):
    """What this exact market did the last few times it was priced on this team.

    WHY A LINE NEEDS A MEMORY. The board shows "Bradford 5+ @ 1.80, model says 68%" and
    stops. Whether that same line was offered last week at 1.62 and landed, or has been
    missed three games running, is a fact the site already holds and has never shown — and
    it is the first thing anybody asks before taking a price.

    THE SAME KEY, NOT A SIMILAR ONE. `home_over_4.5` and `away_over_4.5` are different
    bets and a team is not always at home, so the caller passes the key it means. A game
    is only reported when it had BOTH a stored price and a corner count: "it landed" with
    no price attached answers half the question and invites the reader to fill in the
    other half from memory.
    """
    if not price_review.parse_key(key):
        raise HTTPException(status_code=400,
                            detail=f"{key!r} is not a market this can settle")
    limit = max(1, min(limit, 20))
    rows = await db.fixtures_played.find(
        {"$or": [{"home_team_id": team_id}, {"away_team_id": team_id}]},
        {"_id": 0}).to_list(PLAYED_SCAN)
    rows.sort(key=lambda r: str(r.get("date") or ""), reverse=True)
    rows = rows[:LINE_HISTORY_SCAN]
    odds = await _odds_by_fixture([r["fixture_id"] for r in rows if r.get("fixture_id")])
    games = [{**r, "odds": odds.get(r.get("fixture_id")) or {}} for r in rows]

    out, seen = [], 0
    for g in games:
        got = price_review.last_time(key, [g])
        if got:
            # WHICH SIDE OF THE GAME THIS TEAM WAS ON, so a reader can see at a glance
            # that a run of home_over_4.5 results is a run of HOME games.
            got["was_home"] = g.get("home_team_id") == team_id
            out.append(got)
            seen += 1
        if seen >= limit:
            break
    landed = [g for g in out if g["result"] == price_review.WIN]
    return {"team_id": team_id, "key": key, "games": out,
            "found": len(out), "landed": len(landed),
            # The last one is what the board wants to print beside the price; the rest is
            # there so a reader can see whether it was a run or a one-off.
            "last": out[0] if out else None,
            "prices_seen": sorted({g["book_odds"] for g in out}) if out else []}


@api_router.get("/review")
async def price_review_board(days: int = REVIEW_DAYS, league_id: Optional[str] = None,
                             limit: int = 120, min_ev: float = 0.0,
                             user: dict = Depends(require_member)):
    """Games that have been played, with every price that was stored on them, settled.

    WHY A FIXTURE SHOULD NOT VANISH AT KICK-OFF. Until now it did: the boards drop a game
    the moment it starts, and its twenty-odd stored lines went with it. So the question
    behind every week — "which of the edges we published actually landed, and at what
    price" — had nothing to read, and the model's mistakes were only ever visible one
    fixture at a time, by memory.

    The prices survive already (the sync stopped deleting them), and fixtures_played keeps
    the same fixture_id across kick-off. This is the join nobody had written.

    EVERY LINE COMES BACK, WINNERS AND LOSERS. A review listing only the winners is a
    tipster's results page. The figure to read is `ev_plus_rate`: the whole ladder
    includes rungs nobody would back, so its hit rate describes the ladder rather than
    the model.

    MEMBERS ONLY, like the value board it reviews — it is the same prices, after the fact.
    """
    days = max(1, min(days, PLAYED_KEEP_DAYS))
    q: Dict[str, object] = {"date": {"$gte": (datetime.now(timezone.utc)
                                              - timedelta(days=days)).isoformat()}}
    if league_id and league_id != "all":
        q["league_id"] = league_id
    rows = await db.fixtures_played.find(q, {"_id": 0}).to_list(PLAYED_SCAN)
    rows.sort(key=lambda r: str(r.get("date") or ""), reverse=True)
    rows = rows[:max(1, min(limit, 300))]
    if not rows:
        return {"days": days, "games": [], "best": [], **price_review.tally([])}

    odds = await _odds_by_fixture([r["fixture_id"] for r in rows if r.get("fixture_id")])

    # THE MODEL AS IT STANDS NOW, not as it stood then, and that is a real limitation
    # rather than a detail. A team's lambda moves as results come in, so the EV printed
    # here is this morning's opinion of a price from last week. It is the right number for
    # "is the model any good at spotting these" and the wrong one for "what did the board
    # show on the day" — the frozen snapshots answer that, and /results grades them.
    teams, leagues_by_id = {}, {}
    ids = {t for r in rows for t in (r.get("home_team_id"), r.get("away_team_id")) if t}
    if ids:
        for t in await db.teams.find({"team_id": {"$in": list(ids)}}, {"_id": 0}) \
                               .to_list(len(ids) + 100):
            teams[t["team_id"]] = t
    lids = {r.get("league_id") for r in rows if r.get("league_id")}
    if lids:
        for lg in await db.leagues.find({"league_id": {"$in": list(lids)}},
                                        {"_id": 0}).to_list(len(lids) + 100):
            leagues_by_id[lg["league_id"]] = lg

    reviews = []
    for r in rows:
        fid = r.get("fixture_id")
        fx_odds = odds.get(fid) or {}
        model = {}
        home, away = teams.get(r.get("home_team_id")), teams.get(r.get("away_team_id"))
        if fx_odds and home and away:
            try:
                # home/away are POSITIONAL here. Passing them again by keyword raises
                # TypeError, which the except below would swallow — leaving every
                # reviewed line with no EV and a review that looked merely empty.
                built = fixture_model_from(home, away,
                                           leagues_by_id.get(r.get("league_id")) or {},
                                           fx_odds)
                model = {m["key"]: m for m in built["markets"]}
            except Exception as e:          # one unpriceable game must not take the week
                logger.warning(f"review model failed for {fid}: {e}")
        rv = price_review.review_fixture(r, fx_odds, model)
        rv["league_name"] = (leagues_by_id.get(r.get("league_id")) or {}).get("name", "")
        reviews.append(rv)

    # `games`, NOT `fixtures`. tally() spreads a `fixtures` COUNT at the top level — the
    # same shape /combined/history uses — and naming the list the same thing meant the
    # count silently replaced it. The list is the point of this endpoint.
    return {"days": days, "games": reviews,
            "best": price_review.best_landed(reviews, limit=20, min_ev=min_ev),
            "keep_days": PLAYED_KEEP_DAYS,
            **price_review.tally(reviews)}


@api_router.get("/fixtures/played")
async def fixtures_played(days: Optional[int] = None, league_id: Optional[str] = None,
                          limit: int = 200, user: dict = Depends(get_current_user)):
    """Games that have been played, with the score and the corner count.

    WHY THIS IS A SEPARATE STORE AND NOT A STATUS ON db.fixtures. Twenty-two call sites
    read db.fixtures and only five of them test `status`: the one that sorts ascending on
    date to find each team's NEXT game would have returned a game from last week, the
    boards that walk every row would have handed a finished fixture a projection, and the
    league yardsticks would have counted it twice. Keeping results in their own collection
    means a results view cannot leak into a board that means "what is on" — the same
    reasoning that keeps db.odds_feed out of db.odds.

    THE RETENTION WINDOW LIVES IN THE SYNC, not here. sync_real rebuilds this collection
    from the provider's own fixture list on every run and simply does not re-insert a game
    older than PLAYED_KEEP_DAYS, so there is nothing to prune and no way for the store and
    the stated window to disagree. `days` here only narrows what a caller wants to see
    inside that window; asking for more than the sync keeps cannot conjure older games.

    `corners_known` IS NOT DECORATION. A fixture whose statistics were never fetched comes
    back with null corners rather than zero, because 0-0 corners is a real result and
    "nobody asked the provider" is not. A caller must not render the second as the first.
    """
    # Annotated `dict` and not Dict[str, Any]: `Any` is not in this file's typing import,
    # and naming it there is a NameError at import time that takes the whole backend down
    # on deploy rather than failing this one endpoint. That has happened twice here.
    q: dict = {}
    if league_id and league_id != "all":
        q["league_id"] = league_id
    if days:
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
        q["date"] = {"$gte": cutoff.isoformat()}
    rows = await db.fixtures_played.find(q, {"_id": 0}).to_list(PLAYED_SCAN)
    # Newest first: a results view is read from the top, and the most recent round is the
    # one anybody opening it is looking for.
    rows.sort(key=lambda r: str(r.get("date") or ""), reverse=True)
    rows = rows[:max(1, min(limit, 500))]
    leagues = {l["league_id"]: l.get("name", "")
               for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}
    for r in rows:
        r["league_name"] = leagues.get(r.get("league_id"), "")
    return {"fixtures": rows, "count": len(rows),
            # Stated rather than assumed, so a caller can say "last 30 days" without
            # hardcoding a number that only the sync actually controls — and a cup keeps
            # a season rather than a month, because for a cup this store IS the record.
            "keep_days": (CUP_KEEP_DAYS if cups.is_cup(league_id) else PLAYED_KEEP_DAYS),
            "with_corners": sum(1 for r in rows if r.get("corners_known"))}


NEXT_FIXTURE_SCAN = 6000

#: AN HOUR, AND THE REASON IS WHAT MOVES UNDERNEATH. The index is points per game over
#: every team's stored record, and that record only changes when the sync runs — twice a
#: day. An hour is therefore already far tighter than the data warrants; it is not shorter
#: because building it reads every team in the database and this backend has a tenth of a
#: CPU to do it with.
STRENGTH_TTL_SECONDS = 3600

#: (built_at, index), plus a lock for the same reason _combined_cache has one: two page
#: loads a second apart would otherwise both miss an empty cache and both run the scan.
_strength_cache: Tuple[float, Dict[str, dict]] = (0.0, {})
_strength_lock: Optional[asyncio.Lock] = None


async def _strength_index() -> Dict[str, dict]:
    """Every team banded against its own league by points per game, cached.

    ONLY FOUR FIELDS ARE READ, and the projection matters rather than being a tidiness
    nicety: the whole point of this scan is that it touches every team, and `real_matches`
    carries twenty samples of twenty-odd keys each. Pulling the full documents moves
    megabytes to compute a points-per-game figure that needs two integers per match.

    Returns {} rather than raising if the read fails. An unavailable index means every
    opponent comes back unrated, which the panel already renders as "not enough on file" —
    the honest outcome, and better than a 500 on a fixture page over a side panel.
    """
    global _strength_cache, _strength_lock
    if _strength_lock is None:
        _strength_lock = asyncio.Lock()
    async with _strength_lock:
        built_at, index = _strength_cache
        if index and (time.time() - built_at) < STRENGTH_TTL_SECONDS:
            return index
        try:
            teams = await db.teams.find({}, {
                "_id": 0, "name": 1, "league_id": 1, "team_id": 1,
                "real_matches.goals_for": 1, "real_matches.goals_against": 1,
            }).to_list(NEXT_FIXTURE_SCAN)
            index = possession_splits.strength_index(teams)
        except Exception as e:
            logger.warning("strength index unavailable: %s", e)
            return {}
        _strength_cache = (time.time(), index)
        return index


#: Games read back for the formation panel. Thirty rather than the twenty real_matches
#: keeps, because a side playing three shapes needs more rows before any single bucket
#: clears formations.MIN_SHAPE_GAMES — and this read is one indexed query per side, not a
#: scan, so the extra ten cost almost nothing.
FORMATION_GAMES = 30


async def _formation_games(team) -> List[dict]:
    """One side's recent fixtures as {date, home, formation, corners_for/against}.

    READ FROM db.fixture_stats, NOT FROM real_matches, and the reason is the join. The
    backfill writes formations against the provider's fixture id, real_matches samples
    carry no fixture id at all (sync_real stores the opponent's NAME), and there is no
    key to attach one to the other without matching on team-and-date — which is the same
    text join the H2H lookup already does and gets wrong the moment two competitions put
    a side on the pitch on one day. fixture_stats has both sides' provider ids on every
    row, so this is exact.
    """
    api_id = (team or {}).get("api_team_id")
    if not api_id:
        return []
    try:
        docs = await db.fixture_stats.find(
            {"$or": [{"home_id": api_id}, {"away_id": api_id}]},
            {"_id": 0, "date": 1, "home_id": 1, "home_formation": 1, "away_formation": 1,
             "home_corners": 1, "away_corners": 1},
        ).sort("date", -1).to_list(FORMATION_GAMES)
    except Exception as e:
        logger.warning("formation history unavailable: %s", e)
        return []
    out = []
    for d in docs:
        at_home = d.get("home_id") == api_id
        out.append({
            "date": d.get("date"), "home": at_home,
            "formation": d.get("home_formation") if at_home else d.get("away_formation"),
            "corners_for": d.get("home_corners") if at_home else d.get("away_corners"),
            "corners_against": d.get("away_corners") if at_home else d.get("home_corners"),
        })
    return out


@api_router.get("/fixtures/{fixture_id}")
async def fixture_detail(fixture_id: str, token: Optional[str] = None,
                         timings: bool = False,
                         user: dict = Depends(get_current_user)):
    # WHERE THE FOURTEEN SECONDS WENT, answerable from production without a deploy.
    #
    # This page was taking 14.5s of server time, consistently, on a warm backend serving
    # /api/health in 1.5s — so not a cold start and not the network. Working out which of
    # a dozen awaits owned it meant guessing, deploying, and guessing again. `?timings=1`
    # returns the elapsed milliseconds per stage instead, so the next regression is read
    # off the endpoint rather than reasoned about.
    #
    # Off unless asked for, and it adds one key to the payload when it is.
    _t0 = time.perf_counter()
    _last = [_t0]
    _marks: Dict[str, float] = {}

    def _mark(name: str) -> None:
        if not timings:
            return
        now = time.perf_counter()
        _marks[name] = round((now - _last[0]) * 1000, 1)
        _last[0] = now

    fx = await db.fixtures.find_one({"fixture_id": fixture_id}, {"_id": 0})
    if not fx:
        raise HTTPException(status_code=404, detail="Fixture not found")
    _mark("fixture")
    odds, books, better, drift = await _odds_and_books_for(fixture_id)
    _mark("odds")
    model = await get_fixture_model(fx, odds, books, better, drift)
    _mark("model")
    home = await db.teams.find_one({"team_id": fx["home_team_id"]}, {"_id": 0})
    away = await db.teams.find_one({"team_id": fx["away_team_id"]}, {"_id": 0})
    _mark("teams")

    def splits(team):
        return {sp: {str(w): team_split(_src(team), sp, w) for w in [3, 5, 10, 0]} for sp in ["home", "away", "overall"]}

    def features(team):
        return {sp: team_features(team.get("real_matches") or [], sp) for sp in ["home", "away", "overall"]}

    def states(team):
        return {sp: team_state_splits(team.get("real_matches") or [], sp)
                for sp in ["home", "away", "overall"]}

    def goals(team):
        return {sp: goal_profile(team.get("real_matches") or [], sp)
                for sp in ["home", "away", "overall"]}

    # HOW THIS SIDE PLAYS AGAINST GOOD TEAMS, which the corner average cannot say.
    # possession_splits.py has the reasoning at length; the short version is that a side
    # winning 6 corners a game by dominating the ball and one winning 6 on the counter
    # behave in opposite directions when the opponent is better, and this is the column
    # that tells them apart.
    #
    # NOT A PRICING INPUT. It is not in lambda, nothing is sorted on it, and the panel
    # carries the same kind of badge game_state does.
    strength = await _strength_index()
    _mark("strength_index")

    # WHAT SHAPE EACH SIDE LINES UP IN, from the fixtures already played. The provider
    # will not say what today's lineup is until twenty minutes before kick-off, so this
    # is the record and the expectation drawn from it — never a claimed lineup.
    # formations.py has the caveats, and `confounded` carries the important one onto the
    # payload so the page and any post made from it quote the same warning.
    shapes = {side: await _formation_games(t)
              for side, t in (("home", home), ("away", away))}
    _mark("formations")

    def formation_panel(side):
        games = shapes[side]
        return {
            "expected": formations.expected(games),
            "usage": formations.usage(games),
            "coverage": formations.coverage(games),
            "confounded": ("Shape is chosen for the opponent, so a gap between two "
                           "formations is partly a gap between the teams they were "
                           "played against. A prompt to look, not a reason on its own."),
        }

    def possession(team):
        return {sp: possession_splits.possession_splits(
            team.get("real_matches") or [], strength, sp)
            for sp in ["home", "away", "overall"]}

    # Why the live model nudges this team's lambda, per split — the same call pricing
    # makes, so the panel and the price cannot disagree.
    #
    # PER SIDE, because a cup tie's two teams are in different leagues and the fixture's
    # own league document has no averages on it. Keyed by team_id so `intent` picks the
    # right pair for whichever side it is handed.
    side_lids = {t["team_id"]: t["league_id"] for t in (home, away) if t}
    league_docs = {lid: await _league_doc(lid) for lid in set(side_lids.values())}
    # The COMPETITION, which is what the fixture is played in and what a posted pick names.
    # Kept separate from the per-side references above: for a cup they are different
    # documents, and putting "Premier League" on an Arsenal v Bayern post would be wrong
    # in a way nobody would notice until it was published.
    league = await _league_doc(fx["league_id"])

    def _refs(team):
        lg = league_docs.get(side_lids.get((team or {}).get("team_id"))) or {}
        return lg.get("avg_shots") or REF_SHOTS, lg.get("avg_blocked") or 0.0

    def intent(team):
        ls, lb = _refs(team)
        return {sp: intent_breakdown(team, sp, ls, lb) for sp in ["home", "away", "overall"]}

    def _ctx_refs(team):
        """League yardsticks for the context lines, with NO fallback substituted.

        Deliberately not `_refs`, which swaps in REF_SHOTS when a league has no stored
        average. That fallback is right for pricing — lambda needs a number — and wrong
        here, because the yardstick gets PRINTED. "against a league average of 12" when
        12 is a hardcoded default is a made-up sentence, so an absent average is passed
        as None and the line reports the bare rate instead."""
        lg = league_docs.get(side_lids.get((team or {}).get("team_id"))) or {}
        return {"avg_shots": lg.get("avg_shots"), "avg_blocked": lg.get("avg_blocked")}

    # League corners-per-team-per-game, the yardstick every trait is measured against.
    # Computed from the teams in this league rather than stored on the league doc, so it is
    # right the moment the code deploys instead of after the next sync.
    #
    # BOTH SIDES' LEAGUES, and for a cup tie that is the only version that produces a
    # number at all: the cup has no teams, `lg_avg` would be 0.0, and team_profile returns
    # nothing when the yardstick is falsy — so every trait on the page would vanish with
    # no error and no empty state, just a fixture that mysteriously has nothing to say.
    # PROJECTED TO THE ONE FIELD IT AVERAGES, and that is the difference between this page
    # answering in under a second and in fourteen.
    #
    # It used to fetch `{"_id": 0}` — every field of up to 200 full team documents — to
    # compute the mean of a single number. A team document carries `real_matches` (twenty
    # samples of twenty-odd keys) and `history_matches` (up to forty more), so this moved
    # megabytes out of Mongo and decoded all of it, per fixture page, on one worker with a
    # tenth of a CPU. _strength_index's docstring warns about exactly this on exactly this
    # collection; this call was written without the warning being noticed.
    #
    # `_src` reads real_matches then matches, so those two arrays' `corners_for` is the
    # whole requirement. Nothing else in this block touches `lg_teams`.
    # `shots_for` RIDES ALONG ON THE SAME QUERY. The suppression note needs a shots
    # baseline for the same reason it needs a corners one: "11.6 shots" means nothing
    # without the league it was taken in. Two more fields on a projection this block
    # already makes, so it costs no extra round trip.
    lg_teams = await db.teams.find({"league_id": {"$in": sorted(set(side_lids.values()))}},
                                   {"_id": 0, "real_matches.corners_for": 1,
                                    "real_matches.shots_for": 1,
                                    "matches.corners_for": 1,
                                    "matches.shots_for": 1}).to_list(200)
    lg_src = [m for t in lg_teams for m in _src(t)]
    lg_vals = [m["corners_for"] for m in lg_src if m.get("corners_for") is not None]
    lg_avg = (sum(lg_vals) / len(lg_vals)) if lg_vals else 0.0
    lg_shots = [m["shots_for"] for m in lg_src if m.get("shots_for") is not None]
    lg_shot_avg = (sum(lg_shots) / len(lg_shots)) if lg_shots else 0.0
    _mark("league_avg")

    # THE COMPETITION'S OWN GAMES, on a cup tie.
    #
    # `recent` below is the side's DOMESTIC season, which is right for the model — a cup
    # has no teams of its own, so every projection here is computed off the twenty-odd
    # league games rather than the four European ones (cups.py has the reasoning). It is
    # wrong for the reader, who opened a Champions League page and got Serie A.
    #
    # The European results were already in db.fixtures_played, stored by the cup sync
    # against these same domestic team ids. Nothing was reading them for this. No API
    # call, no new collection, and nothing on this query for the 27 leagues, where
    # `cup` is false and the fetch is skipped entirely.
    comp_form = {"home": None, "away": None}
    if fx.get("cup"):
        comp_played = await db.fixtures_played.find(
            {"league_id": fx["league_id"]}, {"_id": 0}).to_list(PLAYED_SCAN)
        comp_form = cup_form.for_fixture(fx, comp_played)

    def recent(team):
        # THE LONG HISTORY (up to 40 games) so the fixture page's slider and charts can
        # reach back further. Prices on this page still come off the model's 20.
        rms = team.get("history_matches") or team.get("real_matches") or []
        return [{"date": m["date"], "opponent": m["opponent"], "home": m["home"],
                 # WHICH SEASON EACH GAME BELONGS TO. The pool mixes them on purpose — the
                 # sync tops up from last season while the current one is thin, which is what
                 # gives a side twenty games of history in August — and until this was carried
                 # nothing downstream could tell a game from six weeks ago from one last
                 # April. "Won 5+ in 7 of 10" could be 5 of 7 this season plus two from a
                 # squad that has since changed manager and formation.
                 #
                 # Absent on rows synced before this shipped, so every reader has to treat
                 # None as "unknown" rather than as the current season.
                 "season": m.get("season"),
                 "won": m["corners_for"], "conceded": m["corners_against"],
                 "total": m["corners_for"] + m["corners_against"],
                 "gf": m.get("goals_for"), "ga": m.get("goals_against"),
                 "fh": (m["fh_goals_for"] >= 1) if m.get("fh_goals_for") is not None else None,
                 # THE FIRST-HALF SCORE ITSELF, not just whether they scored in it.
                 #
                 # `fh` collapses the half to a boolean and `ht_state` collapses it to one
                 # of three words, and both throw away the thing a reader asking about game
                 # state actually needs: HOW MANY. "Trailing at the break" covers 0-1 and
                 # 0-3, which are different games and produce very different corner counts
                 # in the second half. The numbers are already on the match document —
                 # backfill_fh.py put them there and game_state.py reads them server-side —
                 # so this is the same two fields the state is derived FROM, carried
                 # alongside the derived label rather than in place of it.
                 #
                 # None on rows the backfill has not reached, like every other goal field
                 # here, so a reader must treat missing as unknown and not as nil-nil.
                 "fh_gf": m.get("fh_goals_for"), "fh_ga": m.get("fh_goals_against"),
                 "ht_state": HT_LABELS.get(_match_state(m, "ht")),
                 "ft_state": FT_LABELS.get(_match_state(m, "ft")),
                 # goal detail — present only on matches the goal backfill has reached
                 "scorers": m.get("scorers"), "minutes_trailing": m.get("minutes_trailing"),
                 "first_goal_min": m.get("first_goal_min"),
                 "opp_first_goal_min": m.get("opp_first_goal_min"),
                 "scored_first": m.get("scored_first"),
                 # both sides of each feature: sync stores _for and _against, and the
                 # conceded half is what tells you whether a shot count was earned
                 # against a leaky defence or a solid one
                 **{f"{feat}_{side}": m.get(f"{feat}_{side}")
                    for feat in ("shots", "shots_on_target", "blocked_shots", "dangerous_attacks")
                    for side in ("for", "against")}}
                for m in reversed(rms)]

    # PREVIOUS MEETINGS, out of the results cache rather than the provider.
    #
    # db.fixture_stats is the only collection here that is never swept, so it already
    # holds every meeting this site has synced — both corner counts, both scores, and the
    # date — and nothing was reading it for this. No API call, no new sync, no new
    # collection. h2h.py has the reasoning and the depth caveat.
    #
    # A SYNTHESIZED FIXTURE HAS NO HISTORY TO LOOK UP. Those carry a string team id
    # instead of the provider's int, and db.fixture_stats is keyed by ints — the same
    # type trap that left nineteen slips pending. h2h.query returns None rather than
    # building a filter that matches nothing and looks like "they have never met".
    h2h_filter = h2h.query((home or {}).get("api_team_id"), (away or {}).get("api_team_id"))
    h2h_docs = await db.fixture_stats.find(h2h_filter, {"_id": 0}).to_list(50) if h2h_filter else []
    # What each of those competitions is CALLED. A cup pairing's history spans their
    # domestic league and Europe, and "eng-pl" against "ucl" on a row is the difference
    # between a league game and a knockout tie.
    h2h_names = {lid: (await _league_doc(lid)).get("name", "")
                 for lid in {d.get("league_id") for d in h2h_docs if d.get("league_id")}}

    # THE MODEL'S NUMBERS ARE FOR MEMBERS; EVERYTHING ELSE ON THIS PAGE IS NOT. `user` was
    # a dependency here that nothing read, which is how the priced angle on every fixture
    # went out to anyone with the URL. See _blur_model.
    #
    # THE TOKEN IS A SECOND WAY IN, and withholding the model without it broke the daily
    # animation. tools/social_draft.mjs builds the picture from `distribution` and `lambdas`
    # on this endpoint — its own comment says "which is public: no token" — so blurring
    # those left `story` null and the job logged "no fixture curve in today's draft — text
    # only". That reads like a quiet day rather than a break, which is the worst way for a
    # regression to present. Same pattern and same reasoning as set_odds: the token is
    # already the credential for every other automation here.
    # PUBLIC NOW, LIKE THE BOARDS. This used to be `user.get("member") or
    # _has_tools_token(token)` and the paragraph above explains what that was protecting.
    # The model's price is no longer the paid half of this site — /value-board and the
    # Bets board are — so withholding it here would hide from a visitor the one number
    # that lets them check whether any of the records above it mean anything.
    #
    # _blur_model is left in place for the same reason _preview is: this is one line to
    # put back.
    full = True
    _mark("rest")
    return {**({"_timings_ms": {**_marks,
                                "total": round((time.perf_counter() - _t0) * 1000, 1)}}
               if timings else {}),
            "fixture": fx,
            "model": model if full else _blur_model(model),
            "league_avg_corners": round(lg_avg, 2),
            # THE SHOTS TWIN, for the suppression note. Zero means the league's games
            # carry no shot data, which the note reads as "cannot measure" rather than
            # as a league where nobody shoots.
            "league_avg_shots": round(lg_shot_avg, 2),
            # WHAT IS ALREADY RUNNING INTO THIS GAME. Rides along on the fixture payload
            # rather than a second endpoint: the page has to load this anyway to show it,
            # and a separate call would just be a second thing to keep in step.
            "streaks": fixture_streaks(home, away, home["name"], away["name"]),
            # PREVIOUS MEETINGS. Not behind the member wall: it is a record of games that
            # have already been played, the same class of thing as the streaks and the
            # form above. What stays behind the wall is the model's read of it — the
            # price, the EV and the line — which _blur_model strips.
            "h2h": h2h.build(h2h_docs, (home or {}).get("api_team_id"),
                             home["name"], away["name"], league_names=h2h_names),
            # Game state next to the corner line: who is on the front foot and who is
            # likely to be chasing. Both produce corners, for opposite reasons.
            "form": fixture_form(home, away, home["name"], away["name"]),
            # THE SENTENCES THAT SIT UNDER A POSTED PICK. Both sides, because either can
            # be the pick, and each side's lines are measured against the OTHER side's
            # venue record — the opponent-facing lines are frequently the real reason a
            # projection is high, and leading with the picked team's form instead can
            # assert something its own record contradicts.
            #
            # Rides on this payload for the same reason `streaks` does: the page already
            # loads it, and a second endpoint would be a second thing to keep in step.
            # `limit` is deliberately low — every verified line is in `all`, and what to
            # print is a layout decision, not a data one.
            "pick_context": {
                "home": pick_context(home, away, "home", lg_avg,
                                     refs=_ctx_refs(home), limit=PICK_CONTEXT_LINES),
                "away": pick_context(away, home, "away", lg_avg,
                                     refs=_ctx_refs(away), limit=PICK_CONTEXT_LINES),
            },
            # The evidence a posted pick quotes — both sides' corner ladders and the
            # defence each is meeting. Named on the fixture because the post is written
            # from the fixture page, with a line that has just been priced there.
            "card": fixture_card(home, away, home["name"], away["name"]),
            # The league as it is SAID, not its id. `bra-sb` is what the flag is derived
            # from; "Série B" is what goes in the post.
            "league_name": league.get("name", ""),
            # WHAT COMPETITION THIS IS, AND WHOSE FORM THE PAGE IS SHOWING.
            #
            # On a cup tie the two sides' twenty games come from two different leagues, and
            # every number below — the splits, the traits, the ladders — was earned against
            # different opposition on each side. The page looks identical to a domestic one
            # either way, so the caveat travels WITH the payload rather than being inferred
            # in the component from a league name.
            #
            # BUILT SERVER-SIDE so the page, the export and any posted pick all quote the
            # same sentence. Two copies of a warning drift, and then the page and the post
            # disagree about what the row means.
            "competition": {
                "league_id": fx["league_id"],
                "name": league.get("name", ""),
                "is_cup": cups.is_cup(fx["league_id"]),
                "cross_league": cups.cross_league(home, away),
                "home_league_name": (league_docs.get((home or {}).get("league_id")) or {}
                                     ).get("name", ""),
                "away_league_name": (league_docs.get((away or {}).get("league_id")) or {}
                                     ).get("name", ""),
                "transfer_note": cups.transfer_note(home, away),
            },
            "key_factors": {
                "home": key_factors(home, away, "home", home["name"], away["name"], lg_teams),
                "away": key_factors(away, home, "away", away["name"], home["name"], lg_teams)},
            # WHICH SEASON IS THE CURRENT ONE, per side, so the page can tell a game played
            # six weeks ago from one last April. PER SIDE because on a cup tie the two teams
            # come from different leagues on different calendars — Brazil and Japan run on the
            # calendar year, Europe does not — and one number for the fixture would be wrong
            # for one of them. Taken from the league document the sync stamps, which is
            # authoritative; deriving it as max(season) over the games would read a team whose
            # history is entirely last season's as being up to date.
            "home_team": {"name": home["name"], "splits": splits(home), "features": features(home),
                          "current_season": (league_docs.get((home or {}).get("league_id")) or {}
                                             ).get("season"),
                          "state_splits": states(home), "goal_profile": goals(home),
                          "possession": possession(home),
                          "formations": formation_panel("home"),
                          "intent": intent(home), "recent": recent(home),
                          # THIS COMPETITION'S games, on a cup tie, with their count.
                          # None on a league fixture and on a side with none on file.
                          "competition_form": comp_form["home"],
                          "profile": team_profile(home, "home", lg_avg),
                          "real_samples": home.get("real_samples", 0)},
            "away_team": {"name": away["name"], "splits": splits(away), "features": features(away),
                          "current_season": (league_docs.get((away or {}).get("league_id")) or {}
                                             ).get("season"),
                          "state_splits": states(away), "goal_profile": goals(away),
                          "possession": possession(away),
                          "formations": formation_panel("away"),
                          "intent": intent(away), "recent": recent(away),
                          "competition_form": comp_form["away"],
                          "profile": team_profile(away, "away", lg_avg),
                          "real_samples": away.get("real_samples", 0)}}


# ─────────────────────────────── FIND SIMILAR GAMES ───────────────────────────────
#
# similar_games.py carries the reasoning and the leakage rule. This half is the plumbing:
# one expensive corpus, cached, and an endpoint that turns a fixture into a query against
# it. Nothing here writes a price or an EV — see the module note.

#: SIX HOURS, because the corpus only changes when the sync writes new results, and that
#: runs twice a day. The expense is the reason it is not shorter: building it walks every
#: stored match of every team and resolves each one's opponent, which is the heaviest
#: computation on this backend and runs on a tenth of a CPU.
SIMILAR_TTL_SECONDS = 6 * 3600

#: (built_at, corpus, spreads, league_avgs). The lock is load-bearing for the same reason
#: _combined_cache's is: two requests arriving together on a cold cache would both build
#: it, and this is the one computation on the site big enough to take the backend down.
_similar_cache: Tuple[float, List[dict], tuple, Dict[str, float]] = (0.0, [], (), {})
_similar_lock: Optional[asyncio.Lock] = None

#: Fields the corpus needs off each stored match. Projected rather than taking whole
#: documents because this read touches every team: `real_matches` carries twenty samples
#: of twenty-odd keys and the corpus uses seven of them.
_SIMILAR_FIELDS = ("date", "opponent", "home", "corners_for", "corners_against",
                   "goals_for", "goals_against")


async def _similar_corpus():
    """(corpus, spreads, league_avgs), cached.

    `league_avgs` is corners per team per game per league, computed from the same read
    rather than from the stored league documents — so it is right the moment this deploys
    instead of after the next sync, which is the rule the fixture page already follows for
    its own yardstick.

    Returns an empty corpus rather than raising if the read fails: the panel renders "not
    enough history" and the fixture page still loads.
    """
    global _similar_cache, _similar_lock
    if _similar_lock is None:
        _similar_lock = asyncio.Lock()
    async with _similar_lock:
        built_at, corpus, sds, avgs = _similar_cache
        if corpus and (time.time() - built_at) < SIMILAR_TTL_SECONDS:
            return corpus, sds, avgs
        try:
            proj = {"_id": 0, "name": 1, "league_id": 1, "team_id": 1}
            proj.update({f"real_matches.{f}": 1 for f in _SIMILAR_FIELDS})
            teams = await db.teams.find({}, proj).to_list(NEXT_FIXTURE_SCAN)
            vals: Dict[str, List[float]] = {}
            for t in teams:
                lid = t.get("league_id")
                if not lid:
                    continue
                for mt in (t.get("real_matches") or []):
                    c = mt.get("corners_for")
                    if isinstance(c, (int, float)) and not isinstance(c, bool):
                        vals.setdefault(lid, []).append(float(c))
            avgs = {lid: sum(v) / len(v) for lid, v in vals.items() if v}
            corpus = similar_games.build_corpus(teams, avgs)
            # Spread over the WHOLE corpus, not per venue. Standardising a home-only
            # search against home-only spread and an away-only search against away-only
            # spread would make the two searches' distances incomparable, and
            # MAX_DISTANCE is one constant shared by both.
            sds = similar_games.spread(corpus)
        except Exception as e:
            logger.warning("similar-games corpus unavailable: %s", e)
            return [], (), {}
        _similar_cache = (time.time(), corpus, sds, avgs)
        return corpus, sds, avgs


def _similar_target(subject: dict, opponent: dict, *, is_home: bool, before: str,
                    lg_avg: float):
    """The query vector for one side of an upcoming fixture, plus what it was built from.

    THE SAME PRIOR-SLICE RULE THE CORPUS USES, applied to `before` — the fixture's own
    kickoff. For a fixture that has not been played this changes nothing, every stored
    game being earlier. For one that has, it is what stops the page describing the match
    using its own result, which is precisely the mistake the corpus is built to avoid.
    """
    subj_prior = similar_games.prior_slice(
        (subject or {}).get("real_matches") or [], before, home=is_home)
    opp_prior = similar_games.prior_slice(
        (opponent or {}).get("real_matches") or [], before, home=not is_home)
    subj_rates = similar_games.rates(subj_prior)
    opp_rates = similar_games.rates(opp_prior)
    vec = similar_games.vector(subj_rates, opp_rates, lg_avg)
    return vec, {
        "subject_games": len(subj_prior), "opponent_games": len(opp_prior),
        "subject": subj_rates and {k: round(v, 2) for k, v in subj_rates.items()},
        "opponent": opp_rates and {k: round(v, 2) for k, v in opp_rates.items()},
        "league_avg": round(lg_avg, 2) if lg_avg else None,
        "enough": (vec is not None
                   and len(subj_prior) >= similar_games.MIN_SUBJECT_PRIOR
                   and len(opp_prior) >= similar_games.MIN_OPPONENT_PRIOR),
    }


# WHERE THIS FIXTURE ALREADY RANKS, so the top of the page can say so.
#
# Reported: a fixture page is long, and a reader has to scroll past eight sections before
# finding out this game is second on the projected-corners board. Everything needed to
# say that at the top is already prebuilt -- these are the same boards the site serves
# elsewhere, read rather than recomputed, so a badge can never disagree with the board it
# sends the reader to.
#
# ITS OWN ENDPOINT, NOT A FIELD ON THE FIXTURE PAYLOAD. That payload is the slowest thing
# on the site and the complaint here is about the experience, not the data: hanging four
# more reads off it would make the page the reader is already waiting for slower in order
# to tell them it was worth waiting for. Fetched alongside instead, so the badges appear
# when they are ready and nothing else is held up.
PLACEMENT_TTL_SECONDS = 600

#: The boards worth a badge, and what each is called where the reader lands.
#: `screen` is the prebuilt payload; `href` is the page that payload belongs to.
#:
#: EVERY HREF IS A ROUTE THAT EXISTS, checked against App.js rather than assumed from the
#: board's name. Three of these boards live in tabs on /scanner, which has no addressable
#: tab, so the link lands on the right page rather than the right tab -- a real page one
#: tap short beats a 404 that makes the badge look broken.
PLACEMENT_BOARDS = (
    {"screen": "fixture_board", "board": "projected",
     "label": "projected corners", "href": "/scanner"},
    {"screen": "perfect_7d_4of5", "board": "perfect",
     "label": "perfect games", "href": "/scanner"},
    {"screen": "streaks_overall", "board": "streak",
     "label": "streaks", "href": "/streaks"},
    {"screen": "mismatches", "board": "mismatch",
     "label": "mismatches", "href": "/quick-scan"},
)

_placement_cache: Tuple[float, Dict[str, list]] = (0.0, {})
_placement_lock: Optional[asyncio.Lock] = None


async def _placement_index() -> Dict[str, list]:
    """Fixture id -> its placements, built once per TTL from the cached boards.

    MEMOISED ACROSS FIXTURES RATHER THAN READ PER REQUEST. The four boards are a few
    hundred rows each; reading them on every fixture page would put that work on the
    request path for an answer that is identical for every reader until the next
    rebuild. One pass fills in every fixture at once.

    A screen that has never been built is skipped, not waited for. `_screen` only blocks
    on a screen with no stored payload at all, and blocking a side panel behind a full
    board build is the exact shape of the outage that `_screen`'s own note describes.
    """
    global _placement_cache, _placement_lock
    if _placement_lock is None:
        _placement_lock = asyncio.Lock()
    async with _placement_lock:
        built_at, index = _placement_cache
        if index and (time.time() - built_at) < PLACEMENT_TTL_SECONDS:
            return index
        boards = []
        for spec in PLACEMENT_BOARDS:
            try:
                rows = await _screen(spec["screen"])
            except Exception as e:
                logger.warning("placement board %s unavailable: %s", spec["screen"], e)
                continue
            boards.append({**spec, "rows": rows})
        out: Dict[str, list] = {}
        for b in boards:
            flat = placements_lib.flatten_days(b["rows"])
            for fid, hit in placements_lib.rank_board(
                    flat, b["board"], b["label"], b["href"]).items():
                out.setdefault(fid, []).append(hit)
        for fid in out:
            out[fid].sort(key=lambda p: (p["rank"], p["board"]))
        _placement_cache = (time.time(), out)
        return out


@api_router.get("/fixtures/{fixture_id}/placements")
async def fixture_placements(fixture_id: str, user: dict = Depends(get_current_user)):
    """Which boards this fixture is near the top of, best placement first.

    An empty list is the normal answer for most fixtures and is not an error: a badge on
    every game would be a badge on none.
    """
    try:
        index = await _placement_index()
    except Exception as e:
        # A side panel must never take the fixture page down with it.
        logger.warning("placements unavailable: %s", e)
        return {"placements": []}
    return {"placements": index.get(str(fixture_id), [])}


@api_router.get("/similar/{fixture_id}")
async def similar_fixture(fixture_id: str,
                          k: int = similar_games.DEFAULT_K,
                          max_distance: float = similar_games.MAX_DISTANCE,
                          user: dict = Depends(get_current_user)):
    """What happened the last `k` times a matchup looked like this one, for both sides.

    One entry per side, because "the home team's corners" and "the away team's corners"
    are two different bets with two different neighbour sets.

    BOTH TEAMS' OWN ROWS ARE EXCLUDED FROM THEIR OWN SEARCH. The target vector is built
    out of these two sides' records, so their own past match-sides are the closest rows in
    the corpus by construction — a side would otherwise be offered as the headline
    evidence about itself, and the hit rate would mostly restate the run already printed
    at the top of the fixture page. What is wanted here is the OTHER games that looked
    like this one.
    """
    k = max(10, min(k, 400))
    max_distance = max(0.1, min(max_distance, 5.0))
    fx = await db.fixtures.find_one({"fixture_id": fixture_id}, {"_id": 0})
    if not fx:
        raise HTTPException(status_code=404, detail="Fixture not found")
    home = await db.teams.find_one({"team_id": fx["home_team_id"]}, {"_id": 0})
    away = await db.teams.find_one({"team_id": fx["away_team_id"]}, {"_id": 0})
    if not home or not away:
        raise HTTPException(status_code=404, detail="Teams not found for this fixture")

    corpus, sds, avgs = await _similar_corpus()
    before = str(fx.get("date") or "")
    names = {str((t or {}).get("name") or "") for t in (home, away)}
    exclude = {(r.get("team"), r.get("date")) for r in corpus if r.get("team") in names}

    out = {}
    for side, subject, opponent in (("home", home, away), ("away", away, home)):
        is_home = side == "home"
        lg_avg = avgs.get(subject.get("league_id")) or 0.0
        vec, basis = _similar_target(subject, opponent, is_home=is_home,
                                     before=before, lg_avg=lg_avg)
        if vec is None or not basis["enough"] or not corpus:
            out[side] = {"team": subject.get("name"), "basis": basis,
                         "rows": [], "table": [], "summary": similar_games.summarise([]),
                         "reason": ("not enough games on file for this matchup"
                                    if not corpus else "not enough games on file")}
            continue
        rows = similar_games.nearest(vec, corpus, is_home=is_home, k=k,
                                     max_distance=max_distance, sds=sds, exclude=exclude)
        out[side] = {
            "team": subject.get("name"), "basis": basis,
            "table": similar_games.outcome_table(rows),
            "summary": similar_games.summarise(rows),
            # A SAMPLE OF THE ACTUAL GAMES, not all of them. The table is the product; the
            # rows are there so a reader can check that the "similar" games really do look
            # similar, which is the only way to audit a nearest-neighbour search by eye.
            "rows": [{"date": r["date"], "team": r["team"], "opponent": r["opponent"],
                      "corners": r["corners"], "distance": r["distance"],
                      "league_id": r.get("league_id")} for r in rows[:25]],
            "reason": None if rows else "no games in the database resemble this matchup closely enough",
        }
    out["corpus"] = {"rows": len(corpus), "leagues": len(avgs),
                     "features": list(similar_games.FEATURES),
                     "max_distance": max_distance, "k": k}
    return out


class OddsBody(BaseModel):
    odds: Dict[str, float]


def _has_tools_token(token: Optional[str]) -> bool:
    """The same check _check_tools_token makes, as a question rather than a refusal.

    Exists so an endpoint can offer the token as ONE way in among several. The raising
    version is right where the token is the only credential; here a member is the normal
    caller and the token is the operator's guaranteed path in."""
    import secrets
    return bool(TOOLS_TOKEN and token and secrets.compare_digest(token, TOOLS_TOKEN))


@api_router.post("/fixtures/{fixture_id}/odds")
async def set_odds(fixture_id: str, body: OddsBody, token: Optional[str] = None,
                   user: dict = Depends(get_current_user)):
    """Store bookmaker prices against a fixture.

    MEMBERS ONLY, AND THIS IS THE ONE WRITE ON THE SITE THAT HAD NO GATE AT ALL. It ran on
    `get_current_user`, which by design never refuses — so any anonymous visitor could write
    prices to any fixture, and the write stamped `"source": "manual"`.

    That flag is not decoration. It is the check that stops the model finding value in its
    own jitter: seed_team_odds writes `fair_odds * uniform(0.90, 1.15)`, and pickGameDetailed
    will only choose a game on VALUE when `odds_source == "manual"` — i.e. when a human typed
    the number. A stranger's price carried the same stamp as the operator's, into the same
    single odds document per fixture, and from there into the value board, the angle menu,
    and the automatic choice of the daily public post. A planted price could pick the tweet.

    THE TOKEN IS A SECOND WAY IN, not a loosening. `require_member` as the only gate would
    lock the operator out of their own pricing page the moment their membership row is not
    what anyone assumed — and the pricing page is the thing every value feature waits on.
    The token is already the credential for every other automation endpoint here.

    WHO wrote it is recorded now as well as THAT a human did. One shared document per
    fixture means two members pricing the same game overwrite each other silently, and
    `source: manual` could never say whose number was live."""
    by_token = _has_tools_token(token)
    if not by_token and not user.get("member"):
        # Two codes because they need two different asks — see require_member.
        if user.get("user_id") == PUBLIC_USER_ID:
            raise HTTPException(status_code=401, detail="Sign in to enter prices")
        raise HTTPException(status_code=402,
                            detail="Members only — prices you enter drive the value board")
    fx = await db.fixtures.find_one({"fixture_id": fixture_id}, {"_id": 0})
    if not fx:
        raise HTTPException(status_code=404, detail="Fixture not found")
    existing = await _odds_for(fixture_id)
    merged = {**existing, **{k: v for k, v in body.odds.items() if v and v > 1.0}}
    # WHEN matters as much as what. A value board ranks lines by the gap between the
    # model and a price you typed in, and a price typed in last Tuesday is not a price —
    # it is a memory of one. Stamped here so the board can show its age and let someone
    # tell a live edge from a stale one.
    await db.odds.update_one(
        {"fixture_id": fixture_id},
        # SOURCE, because a seeded demo price and a typed one are otherwise the same
        # document. seed_team_odds.py and reseed_odds.py derive prices FROM the model and
        # jitter them, so an EV computed against those is the model finding value in its
        # own noise. Anything ranked or posted on EV has to be able to tell them apart.
        {"$set": {"odds": merged, "source": "manual",
                  "priced_by": "tools-token" if by_token else user.get("user_id"),
                  "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    model = await get_fixture_model(fx, merged)
    return {"model": model, "odds": merged}


@api_router.get("/scanner")
async def scanner(league_id: Optional[str] = None, market: Optional[str] = None,
                  min_edge: float = -100.0, user: dict = Depends(get_current_user)):
    q = {"league_id": league_id} if league_id and league_id != "all" else {}
    fixtures = await db.fixtures.find(q, {"_id": 0}).to_list(200)
    leagues = {l["league_id"]: l["name"] for l in await db.leagues.find({}, {"_id": 0}).to_list(100)}
    results = []
    for fx in fixtures:
        odds = await _odds_for(fx["fixture_id"])
        if not odds:
            continue
        model = await get_fixture_model(fx, odds)
        for m in model["markets"]:
            if m["ev"] is None:
                continue
            if market and market != "all":
                if market == "team":
                    if m["group"] not in ("home", "away"):
                        continue
                elif m["group"] != market:
                    continue
            if m["ev"] < min_edge:
                continue
            results.append({"fixture_id": fx["fixture_id"], "league_id": fx["league_id"],
                            "league_name": leagues.get(fx["league_id"], ""), "home_name": fx["home_name"],
                            "away_name": fx["away_name"], "date": fx["date"],
                            "round": fx.get("round"),
                            "market_label": f"{m['group_label']} {m['label']}", "group": m["group"],
                            "book_odds": m["book_odds"], "fair_odds": m["fair_odds"], "prob": m["prob"],
                            "ev": m["ev"], "tier": m["tier"], "confidence": model["confidence"]})
    results.sort(key=lambda x: x["ev"], reverse=True)
    return results


# ----------------------------- Value board -----------------------------
# The best priced-up line on EACH game, once you have entered what the shop is offering.
#
# /scanner above returns every +EV market it can find, which sounds like more and reads
# as less: one fixture whose whole ladder is a point over the model contributes six rows,
# pushes the other games off the screen, and none of those six is a separate bet — you
# are taking one of them. This returns ONE ROW PER FIXTURE, the best line on it, with the
# runners-up folded in behind so the second choice is still visible.
#
# It is DRIVEN FROM THE ODDS, not from the fixture list. Only games with a price typed in
# can have an edge at all, and those are a handful out of thousands — so the odds
# collection is read first and the fixtures are fetched by id, rather than walking every
# fixture asking whether anyone priced it. /scanner does the latter, capped at 200
# fixtures, at four database round trips each.
#
# TWO THINGS THE SCREEN HAS TO SAY, because a board that ranks by EV invites both
# mistakes:
#
#   - AGE. The edge is measured against a price you typed in. If that was three days ago
#     the number on screen is arithmetic about a price that no longer exists. Every row
#     carries how old its price is.
#   - SELECTION. Sorting by EV sorts by how far the model disagrees with the market, and
#     the top of that list is made of two things: real edges, and the lines where the
#     model is most wrong. The biggest number on the board is the one most likely to be a
#     modelling error rather than a gift, which is the opposite of how it looks.

# Every row the board can carry, in the order they are shown. "ok" first, then every
# way a price can fail to become a bet — each one visible, none of them silent.
VALUE_STATUS_ORDER = ["ok", "below_floor", "no_market", "outside_window", "kicked_off",
                      "no_teams", "not_modelled", "no_fixture"]

#: HOW MANY FIXTURES ONE REQUEST WILL BUILD A MODEL FOR.
#:
#: The board's cost is the model, and `limit` does not bound it: the cap is applied to
#: `rows` on the last line of the endpoint, after every model has been built. So a request
#: for 40 rows over a seven-day window pays for every priced fixture in seven days, and
#: the page's own first load — days "all", floor -100 — is exactly that request. Measured
#: 18 December: 182 fixtures priced inside three days, ~35 rungs each, and /api/verified
#: over the same shape of work took 96.8 seconds. Seven days is more than twice that, on
#: a tenth of a CPU, which the gateway answers with a 502.
#:
#: 160 WAS NOT A CAP, IT WAS THE WHOLE BOARD, and pairing it with a 45-second client
#: timeout turned "slow" into "never". Measured against production on 19 December,
#: /api/verified — the same per-fixture modelling — answered in 66.2s over one day, 92.4s
#: over three and 95.0s over seven. The page's own first load is the seven-day one, and
#: 160 models of it cannot finish inside any timeout a reader will sit through. The board
#: reported "timed out" on every single load.
#:
#: SO THE CAP IS SIZED BY WHAT FITS, and the page asks for 40 rows anyway. 60 leaves room
#: for the rows that are shaped but never make the shortlist, and lands inside the 120s
#: the client now allows with the free tier's cold start to spare.
VALUE_MODEL_CAP = 60

#: THE BOARD THE PAGE OPENS ON, BUILT IN ADVANCE.
#:
#: Capping the work was not enough and was never going to be. Asked what the board showed
#: after a minute, the answer was "spinner, no message" — which is the honest state of a
#: request that takes longer than anybody will sit through, whether or not it eventually
#: answers. A board worth reading has to be there when the tab opens.
#:
#: These are the exact parameters the Value tab sends on first paint: boardParams("all",
#: "-100") -> within_days 30, min_ev -100, no day, no league. Nothing else is served from
#: the cache, because everything else changes the ANSWER rather than the presentation:
#: `day` and `league_id` drop fixtures before they are modelled, and `min_ev` decides
#: which rung of a ladder becomes the row's `best`, so a board built at one floor cannot
#: be re-read at another without the whole ladder. Those fall through to the live path,
#: which the cap now bounds — and a single day is genuinely quick there, because the day
#: filter runs before any model is built.

# How many price documents the board reads, newest first, and how many dead ones it will
# show before folding the rest into a count. purge_orphan_odds should keep the dead ones
# at zero; this is what stops a flood of them burying the live rows if it ever doesn't.
ODDS_SCAN = 2000

#: A fetched price older than this is a memory of a price rather than a price. The feed
#: refreshes on the sync's clock, so anything much past a cycle has had a team-news
#: announcement happen underneath it. Matches fetch_odds.STALE_HOURS deliberately.
FEED_PRICE_STALE_HOURS = 12


#: How many books a market row carries. Seven is the most the aggregator has been seen to
#: quote on one corner market, so this is a ceiling rather than a trim in normal use.
MAX_QUOTES_SHOWN = 8


def book_quotes(quoted, key: str, cap: int = MAX_QUOTES_SHOWN) -> List[dict]:
    """Every book's price for one market, best first, as [{book, price}].

    SORTED HERE RATHER THAN TRUSTED FROM STORAGE. feed_doc writes them in order, but a
    document written before that did not, and a list whose first entry is not the best
    price would put the wrong number under a heading that says "best".
    """
    prices = (quoted or {}).get(key) or {}
    rows = [{"book": b, "price": p} for b, p in prices.items()
            if isinstance(p, (int, float)) and not isinstance(p, bool)]
    rows.sort(key=lambda r: -r["price"])
    return rows[:max(0, cap)]


def quote_spread(rows: List[dict]) -> Optional[dict]:
    """How far clear the best price is, and how wide the market is.

    THE NUMBER THAT SAYS WHETHER TO BELIEVE THE BEST PRICE. 2.30 against 2.28 and 2.25 is
    a market agreeing with itself and a real edge at the top of it; 2.30 against 1.95 and
    1.90 is one book out on its own, which is far more often a mispriced LINE — the wrong
    half-point, a stale number — than free money. The board cannot tell those apart from
    a single figure, and this is the figure that separates them.

    None for fewer than two quotes: there is no spread in one price, and reporting 0%
    would read as "every book agrees" when the truth is nobody else was asked.
    """
    if not rows or len(rows) < 2:
        return None
    best, second = rows[0]["price"], rows[1]["price"]
    worst = rows[-1]["price"]
    return {"books": len(rows), "best": best, "second": second, "worst": worst,
            # Against the SECOND best, not the mean: the question is what you give up by
            # not having an account at the one book on top.
            "over_second": round((best / second - 1) * 100, 1) if second else None,
            "over_worst": round((best / worst - 1) * 100, 1) if worst else None}


def feed_book_names(books, sources) -> Dict[str, str]:
    """Which bookmaker quoted each FETCHED price, and only the fetched ones.

    extract() takes the best price across all 33 books the aggregator carries and has
    always recorded who gave it, in the feed document's `books` map — it just stopped
    there and never reached the board. A price nobody can name is a price nobody can
    check, and an edge measured against a book the reader has no account with is not an
    edge they can take.

    FILTERED BY SOURCE, WHICH IS THE WHOLE CARE HERE. merge_prices lets a hand-typed price
    win over a fetched one on the same market and keeps the feed's figure beside it. The
    `books` map still holds a name for that market, so copying it across unfiltered would
    attribute a number a person typed to a bookmaker who never quoted it — a false
    provenance, which is worse than none at all because it reads as checkable.
    """
    return {k: v for k, v in (books or {}).items()
            if v and sources.get(k) == odds_feed.SOURCE}


async def _merged_prices(manual_docs: Dict[str, dict]) -> Dict[str, dict]:
    """Hand-entered prices and fetched ones, per fixture, with the human's always winning.

    WHY THE TWO STORES ARE MERGED HERE RATHER THAN IN ONE COLLECTION. db.odds holds ONE
    document per fixture with a single `source` flag that set_odds merges dicts into, so a
    fetched price written there would either overwrite a price somebody chose or be
    overwritten by one — and that one flag could never say which key came from where. Kept
    apart, a manual price always wins, a fetched price ages on its own clock, and neither
    can quietly become the other. odds_feed.merge_prices owns the per-key rule.

    `price_sources` IS PER KEY, AND THAT IS THE WHOLE POINT. The row-level `odds_source`
    the board has always carried answers "did a human type anything on this fixture",
    which is not the same question as "where did the price on the market I am about to
    back come from". A fixture can now hold both kinds at once.

    A STALE PRICE IS DROPPED, NOT SHOWN, WHOEVER PUT IT THERE. An edge measured against a
    price that was available yesterday is not an edge. This used to add "a hand-typed
    price is left alone because a person chose to put it there and nothing here knows
    better", which was wrong in the way that matters: the choice was made against the
    market of the day it was typed. _merge_one carries the reasoning and the case that
    disproved it.
    """
    # ONLY THE WINDOW IN WHICH A PRICE CAN STILL BE VALID, and this is lossless rather
    # than a trim. allowed_age_hours caps at PRICE_MAX_AGE_HOURS, so price_is_stale
    # rejects EVERY price older than that whatever its kick-off — the documents excluded
    # here are exactly the ones the loop below would have thrown away a moment later.
    #
    # It was `find({})` sorted on `fetched_at` with no index and no projection: an
    # in-memory sort of every price document ever written, each carrying its `quoted` map
    # of every book's price for every market, to produce a board that returns forty rows.
    # The collection only grows, so this got slower every day the feed ran — and it got
    # slower fastest once the weekend fixes landed and coverage jumped, which is why the
    # page felt worse after the odds arrived rather than better.
    cutoff = (datetime.now(timezone.utc)
              - timedelta(hours=odds_feed.PRICE_MAX_AGE_HOURS)).isoformat()
    # `history` IS SLICED IN THE QUERY, AND THE CALL SITE BELOW DEPENDS ON THE NUMBER.
    #
    # A price document keeps odds_feed.PRICE_HISTORY snapshots so drift can be measured.
    # Reading all eight for every fixture on a board that returns forty rows is the same
    # mistake the paragraph above is about, one field along, so only the two that answer
    # "has this moved since it was last asked" come back: the snapshot that produced the
    # current prices and the one before it.
    #
    # THAT MAKES `since="opening"` UNANSWERABLE FROM THESE DOCUMENTS — sliced to two, the
    # oldest entry is the PREVIOUS price, not the opening one, and `drifts` cannot tell it
    # was handed a truncated list. The board therefore asks for "previous" only; the
    # fixture page reads one document unsliced and can ask for either.
    feed_docs = await db.odds_feed.find({"fetched_at": {"$gte": cutoff}},
                                        {"_id": 0, "history": {"$slice": -2}}) \
        .sort("fetched_at", -1).to_list(ODDS_SCAN)
    # ONE STALENESS RULE, in _feed_is_stale, shared with _odds_for and _odds_for_many.
    # It was written out twice and that is how the Value page and the fixture page end up
    # disagreeing about whether a price still counts — the bug this whole merge exists to
    # stop, reintroduced one layer down.
    feed = {d["fixture_id"]: d for d in feed_docs
            if d.get("odds") and not _feed_is_stale(d.get("fetched_at"),
                                                    d.get("kickoff"))}

    out: Dict[str, dict] = {}
    for fid in set(manual_docs) | set(feed):
        m, f = manual_docs.get(fid) or {}, feed.get(fid) or {}
        # THROUGH _merge_one, NOT merge_prices DIRECTLY, so the typed-price clock rule
        # applies to the boards and not only to the fixture page. This called
        # merge_prices itself, which is how a hand-typed price ten days old went on
        # setting the value board's ladder while the fixture page was being fixed. The
        # note above says it in general terms — "written out twice and that is how the
        # Value page and the fixture page end up disagreeing about whether a price still
        # counts" — and this was the second copy.
        #
        # The feed half is already filtered above; re-testing it here is idempotent.
        merged = _merge_one(m, f)
        if not merged:
            continue
        sources = {k: v["source"] for k, v in merged.items()}
        out[fid] = {
            **m, "fixture_id": fid,
            "odds": {k: v["price"] for k, v in merged.items()},
            "price_sources": sources,
            # WHICH BOOKMAKER QUOTED IT, per market. extract() takes the BEST price across
            # all 33 books the aggregator carries and has always recorded who gave it, in
            # the feed document's `books` map — it just stopped there. A price nobody can
            # name is a price nobody can check, and an edge measured against a book the
            # reader has no account with is not an edge they can take. Only meaningful
            # where the price came from the feed: a hand-typed one has no book attached,
            # because the person who typed it did not say.
            "feed_books": feed_book_names(f.get("books"), sources),
            # EVERY BOOK'S PRICE for each fetched market, best first. Carried whole rather
            # than reduced here: how far clear the best price is decides whether it is a
            # market or an outlier, and that is a judgement for the screen reading it, not
            # one to make on the way past. Absent on documents written before the feed
            # started keeping it, which every reader has to tolerate.
            "feed_quoted": f.get("quoted") or {},
            # The market's 1X2 view, when the fetch carried one. Read by the game-state
            # verdict as a FACT beside it, never as part of it (see game_state.py).
            "match_odds": f.get("match_odds"),
            # Where a BETTER price was quoted elsewhere than the one a human typed, so a
            # row can say so without the board switching off somebody's own choice.
            "feed_better": {k: v["feed_price"] for k, v in merged.items()
                            if v.get("feed_better")},
            # WHICH WAY EACH FETCHED PRICE HAS MOVED since the last time it was asked.
            # "previous" and not "opening" because these documents are sliced to two
            # snapshots in the query above — see the note there. Empty for every document
            # written before the history existed, and empty for a hand-typed price, which
            # has no earlier version to compare against.
            "feed_drift": odds_feed.drifts(f, since="previous") if f else {},
            "updated_at": m.get("updated_at") or f.get("fetched_at"),
            # The row-level flag keeps meaning what every caller already reads it as — a
            # human typed something on this fixture — and only says "api" when none did.
            "source": m.get("source") if m.get("odds") else odds_feed.SOURCE,
        }
    return out
ORPHAN_ROWS = 10
# How long a price outlives the fixture it was entered against. Played games leave the
# fixture list, so this is the window in which your record of what you backed survives.
ORPHAN_KEEP_DAYS = 21

VALUE_STATUS_NOTE = {
    "ok": "",
    "below_floor": "Priced, but its best line sits below the edge filter above.",
    "no_market": "Prices are stored against this game, but none of them line up with a "
                 "market the model builds. Open the fixture and enter them again.",
    "outside_window": "Kicks off later than the window above.",
    "kicked_off": "Already kicked off — kept as a record of what you priced, not a bet.",
    "no_teams": "The teams on this fixture are missing from the database, so it cannot "
                "be modelled yet. It should return after the next sync.",
    "not_modelled": "Priced, but this board goes as far as the next "
                    f"{VALUE_MODEL_CAP} kick-offs. Pick its day above and it is "
                    "priced in full — one day is a fraction of the work.",
    # Replaced per row by _orphan_note — the two causes need opposite messages.
    "no_fixture": "No fixture matches this price any more.",
}


def _orphan_note(priced_at) -> str:
    """Why a price has no fixture behind it. There are two answers and they are not alike.

    A price with a timestamp belongs to a game that has been PLAYED: only upcoming
    fixtures are kept, so every game leaves the list once it kicks off. Telling someone to
    re-enter that would be nonsense — it is a finished bet, and the row is their record.

    A price with no timestamp at all predates stamping, which in practice means the demo
    seed data. That one really is junk, and it clears itself.
    """
    if priced_at:
        return ("That game has left the fixture list, which happens once it has been "
                "played. Kept as a record of what you priced.")
    return ("Left over from an older version of the site — there is no game behind this "
            "price. It clears itself on the next sync.")


def _game_state_for(best: Optional[dict], home: dict, away: dict, league: dict,
                    match_odds: Optional[dict] = None) -> Optional[dict]:
    """game_state.side_verdict for the side a value-board line is on, or None for a total.

    The opponent's win probability is taken from the fetched Match Winner consensus when
    there is one: for a home line that is the AWAY win, and vice versa."""
    group = (best or {}).get("group")
    if group not in ("home", "away"):
        return None
    us, them = (home, away) if group == "home" else (away, home)
    opp_win = None
    if match_odds:
        opp_win = match_odds.get("away" if group == "home" else "home")
    try:
        return game_state.side_verdict(_src(us), _src(them),
                                       (league or {}).get("avg_shots") or REF_SHOTS,
                                       opp_win,
                                       # Corners per side per game in this competition,
                                       # so `opponent_corners` rates a defence against
                                       # its own division rather than a flat number —
                                       # six conceded is leaky in a 4.8 league and
                                       # ordinary in a 6.3 one.
                                       league_corners=(league or {}).get("avg_corners"))
    except Exception as e:                       # a label must never take the board down
        logger.warning(f"game_state verdict failed: {e}")
        return None


#: How many rungs the verified card will carry. Bigger than a day's reading so a quiet
#: midweek keeps its tail, small enough that the page is still one screen's decision.
VERIFIED_CAP = 60


@api_router.get("/verified")
async def verified_card(within_days: int = 3, min_ev: float = 5.0,
                        include_fails: bool = True,
                        user: dict = Depends(get_current_user)):
    """Every priced +EV rung ahead, checked against both sides' own venue records.

    WHY THIS IS A SEPARATE BOARD. Every other screen here ranks by EV, and EV is the
    model's opinion of the price — so when the model is wrong the EV is wrong the same
    way and the top of the board is its worst mistakes. That is not a worry, it is what
    the card does: Peterborough 6+ at 2.20 led a day's board on +41% EV with the model
    calling it 64%, against four of their last nineteen away games. 21%.

    So this ranks on something the model has no say in: how often each side has actually
    done it, at this venue, against the rate the price needs. Both ends have to clear —
    the attacking side's record and the defence's record of conceding it — because a rung
    where only one clears is a bet with a hole in it, and the hole is what settles it.

    FAILURES ARE SHOWN, NOT DROPPED, and that is deliberate. Half the value of this screen
    is seeing the biggest number on the other boards sitting here with a reason beside it;
    a card that silently hid them would be making the same judgement in private that the
    EV ranking makes in public.
    """
    within = max(1, min(within_days, 7))
    odds_docs = await db.odds.find({}, {"_id": 0}).sort("updated_at", -1).to_list(ODDS_SCAN)
    priced = await _merged_prices({d["fixture_id"]: d for d in odds_docs if d.get("odds")})
    if not priced:
        return {"rows": [], "checked": 0, "note": "no prices stored"}

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=within)
    fixtures = [f for f in await db.fixtures.find(
        {"fixture_id": {"$in": list(priced)}}, {"_id": 0}).to_list(5000)]
    live = []
    for fx in fixtures:
        ko = _iso_to_dt(fx.get("date"))
        # A game that has started is not a bet. The boards rebuild on the sync's clock
        # and keep offering them; this is the same guard the streaks day picker needed.
        if not ko or ko <= now or ko > horizon:
            continue
        live.append(fx)
    team_ids = {t for fx in live for t in (fx["home_team_id"], fx["away_team_id"])}
    teams = {t["team_id"]: t for t in await db.teams.find(
        {"team_id": {"$in": list(team_ids)}},
        {"_id": 0, "team_id": 1, "real_matches": 1, "matches": 1}).to_list(10000)}
    leagues = {l["league_id"]: l for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}

    out = []
    for fx in live:
        home, away = teams.get(fx["home_team_id"]), teams.get(fx["away_team_id"])
        if not home or not away:
            continue
        row_prices = priced.get(fx["fixture_id"]) or {}
        model = fixture_model_from(home, away, leagues.get(fx["league_id"], {}),
                                   row_prices.get("odds") or {},
                                   books=row_prices.get("feed_books") or {},
                                   better=row_prices.get("feed_better") or {})
        hg = verified.venue_games(_src(home), True)
        ag = verified.venue_games(_src(away), False)
        for m in model.get("markets") or []:
            ev, book = m.get("ev"), m.get("book_odds")
            if ev is None or book is None or ev < min_ev:
                continue
            group = m.get("group")
            # THE UNDER IS THE SAME CLAIM FROM THE OTHER END, so it is checked against
            # the same two populations with the comparison flipped — see record_at.
            # `both` is still skipped: nothing can grade "both sides reached N", so there
            # is no record to check it against and no way to settle it afterwards.
            base = group[:-6] if (group or "").endswith("_under") else group
            direction = "under" if (group or "").endswith("_under") else "over"
            if base in ("home", "away"):
                subject = "team" if base == "home" else "opponent"
                a, b = (hg, ag)
            elif base == "total":
                subject, a, b = "match", hg, ag
            else:
                continue            # both-teams rungs are not this card's job
            row = verified.check(
                # THE LINE IS THE SAME INTEGER FOR BOTH DIRECTIONS and only the wording
                # changes: the over at 5 is "5+", the under beside it is "under 5", and
                # between them they cover every result exactly once. Printing an under as
                # "5+" is the bug that put the opposite bet in a channel message, so the
                # label is built from the direction rather than assumed.
                {"subject": subject, "direction": direction,
                 "line": math.ceil(m["line"]) if m.get("line") else None,
                 "label": (f"under {math.ceil(m['line'])}" if direction == "under"
                           else f"{math.ceil(m['line'])}+") if m.get("line")
                          else m.get("label"),
                 "price": book, "book_name": m.get("book_name"),
                 # Whether this number came from the feed or was typed here. The card
                 # shows "yours" rather than an empty slot, because "nobody quoted this"
                 # and "this is the price you entered" are different facts.
                 "typed": bool(m.get("typed")),
                 # A better number the feed is quoting on this exact market, when there
                 # is one — a typed price never expires, so without this it suppresses
                 # the feed's silently and forever.
                 "feed_price": m.get("feed_price"), "ev": ev,
                 "prob": m.get("prob"), "fair_odds": m.get("fair_odds"),
                 "market_key": m.get("key")},
                a, b)
            # NAMED FROM `base`, so an under is still about the side whose corners settle
            # it. Reading `group` here would have called every under "the match", which
            # is how `total_under_7` once went out labelled "Match total 7+".
            side = (fx["home_name"] if base == "home"
                    else fx["away_name"] if base == "away" else "the match")
            row.update({
                "fixture_id": fx["fixture_id"], "kickoff": fx.get("date"),
                "home_name": fx["home_name"], "away_name": fx["away_name"],
                # WHICH SIDE'S CORNERS SETTLE THIS RUNG. `subject` says what kind of claim
                # it is; only the group plus the ids say whose played matches to grade it
                # against — "opponent" is the AWAY team's own corners, and a frozen leg
                # that cannot name that team cannot be settled at all. See banker.py.
                "group": group,
                "home_team_id": fx["home_team_id"], "away_team_id": fx["away_team_id"],
                "league_id": fx.get("league_id"),
                "league_name": (leagues.get(fx["league_id"]) or {}).get("name"),
                "about": side,
                # The column that explains the losses nobody sees coming — and which
                # points the OTHER WAY on a match rung, where one side going clear makes
                # the other chase.
                "blowout": verified.blowout(hg if base != "away" else ag),
            })
            out.append(row)

    ranked = verified.rank(out)
    if not include_fails:
        ranked = [r for r in ranked if r.get("passes") is not False]
    return {"rows": ranked[:VERIFIED_CAP],
            "checked": len(out),
            "passing": sum(1 for r in out if r.get("passes") is True),
            "failing": sum(1 for r in out if r.get("passes") is False),
            "unknown": sum(1 for r in out if r.get("passes") is None),
            "fixtures": len(live), "within_days": within, "min_ev": min_ev}


@api_router.get("/banker")
async def banker_of_the_day(within_days: int = 1, min_ev: float = 5.0,
                            min_odds: float = banker.MIN_ODDS,
                            max_odds: float = banker.MAX_ODDS,
                            user: dict = Depends(get_current_user)):
    """The bet of the day: two corner angles paired, at a price worth opening the site for.

    BUILT OFF /verified RATHER THAN OFF THE PRICES, which is the whole design. The value
    board would hand this the biggest edges, and the biggest edges are where the model is
    most wrong — measured on the live board, pairing the two largest produced a +118%
    double off Peterborough 6+ at 2.40, the row verified.py was written to reject. Pairing
    multiplies a mistake instead of diversifying it, so the legs come from the screen that
    ranks on counts of played games and the pairing never looks at EV at all. See banker.py
    for the four rules and what each one is there to stop.

    PUBLIC ON PURPOSE, where /verified is not. This is the shop window: one pair, both
    records printed beside it, and the page carries its own settled count underneath. A
    reader who cannot check the claim has been given an advert.

    Returns `{"banker": null}` on a day no two qualifying legs sit in the band, which is a
    real answer. A bet of the day that always exists is a tip sheet with a schedule.
    """
    card = await verified_card(within_days=max(1, min(within_days, 3)), min_ev=min_ev,
                               include_fails=False, user=user)
    pick = banker.build(card.get("rows") or [], min_odds=min_odds, max_odds=max_odds)
    return {
        "banker": pick,
        # SAID EVEN WHEN THERE IS NO PICK, because "nothing qualified" and "nothing was
        # priced" are different facts and a blank panel cannot tell them apart.
        "eligible_legs": len(banker.eligible(card.get("rows") or [])),
        "checked": card.get("checked", 0),
        "within_days": max(1, min(within_days, 3)),
        "band": [min_odds, max_odds],
    }


class BankerFreezeBody(BaseModel):
    """Which pair was on the card, so it can be graded later.

    `tag` defaults to today in the endpoint rather than here, for the reason
    ValueSnapshotBody spells out at length: a Pydantic class-body default is evaluated at
    import time, and a name resolved there that is defined later is a NameError on module
    load — which takes the whole backend down on deploy rather than failing one endpoint.
    """
    tag: Optional[str] = None
    within_days: Optional[int] = None
    min_ev: Optional[float] = None


def banker_snapshot_entry(pick: dict, seen_at: str) -> Optional[dict]:
    """One banker, frozen in a shape whose legs _grade_entries can settle.

    THE PRICE IS THE CLAIM, so it is frozen with it — the same reason value_snapshot_entry
    gives. A banker is "these two records beat this combined price", and a record of it
    without the price is not a record of anything.

    EACH LEG IS NORMALISED TO THE SIDE WHOSE CORNERS SETTLE IT, which is the one piece of
    translation this needs. `subject` on a verified row says what KIND of claim the rung is
    — "opponent" means the away side's own corners — and _grade_entries works from
    `team_id` and a subject it understands. So "opponent" becomes the away team with
    subject "team", exactly as VALUE_GROUP_SUBJECT maps the value board's groups. A leg
    that cannot name its team is dropped rather than stored unsettleable.
    """
    legs = []
    for leg in (pick or {}).get("legs") or []:
        group = leg.get("group")
        home_id, away_id = leg.get("home_team_id"), leg.get("away_team_id")
        line = leg.get("line")
        if not isinstance(line, int) or isinstance(line, bool):
            return None
        if group == "away":
            team_id, subject = away_id, "team"
            opponent, is_home = leg.get("home_name"), False
        elif group in ("home", "total"):
            team_id, subject = home_id, "team" if group == "home" else "match"
            opponent, is_home = leg.get("away_name"), True
        else:
            return None
        if not team_id or not leg.get("fixture_id"):
            return None
        legs.append({
            "team_id": team_id, "name": leg.get("about"),
            "league_id": leg.get("league_id"), "league_name": leg.get("league_name"),
            "line": line, "direction": "over", "subject": subject, "group": group,
            "market_key": leg.get("market_key"), "label": leg.get("label"),
            "price": leg.get("price"), "book_name": leg.get("book_name"),
            # The evidence the pair was chosen on, kept so the record can be read back
            # against the reasoning rather than only against the result.
            "record": leg.get("record"), "margin": leg.get("margin"),
            "break_even": leg.get("break_even"),
            "fixture_id": leg.get("fixture_id"), "kickoff": leg.get("kickoff"),
            "opponent": opponent, "is_home": is_home,
        })
    if len(legs) != 2:
        return None
    return {
        "pair_id": "::".join(sorted(f"{l['fixture_id']}|{l['market_key']}" for l in legs)),
        "odds": pick.get("odds"), "records_imply": pick.get("records_imply"),
        "break_even": pick.get("break_even"), "margin": pick.get("margin"),
        "stake": 1.0, "seen_at": seen_at, "legs": legs,
    }


@api_router.post("/banker/freeze")
async def freeze_banker(body: BankerFreezeBody, token: Optional[str] = None):
    """Freeze today's banker so it can be graded.

    WITHOUT THIS THE CARD IS AN ADVERT. A bet of the day that is published and never
    settled is a claim nobody can check, and the pair drops off the board the moment the
    games kick off — so counting what survives would report a perfect week every week, the
    same failure /api/streaks/snapshot exists to prevent.

    ONE PAIR PER TAG, AND THE FIRST ONE WINS. The board moves as prices come in, so a
    second call later in the day would find a different pair; storing that would silently
    replace the claim somebody actually read. A stored banker is immutable, exactly as a
    stored value claim is.

    Stale-refusing on the same rule as the other snapshots: grading a claim built on a
    board that has not synced is grading yesterday's football.
    """
    _check_tools_token(token)
    tag = body.tag or datetime.now(timezone.utc).date().isoformat()
    now_ = datetime.now(timezone.utc)
    existing = await db.banker_snapshots.find_one({"_id": tag}, {"_id": 0})
    if existing is not None:
        return {"status": "unchanged", "tag": tag,
                "pair_id": (existing.get("pair") or {}).get("pair_id")}

    age_h = await _data_age_hours()
    if age_h is None or age_h > SNAPSHOT_MAX_AGE_HOURS:
        return {"status": "stale", "tag": tag, "data_age_hours": age_h,
                "max_age_hours": SNAPSHOT_MAX_AGE_HOURS}

    card = await banker_of_the_day(
        within_days=1 if body.within_days is None else int(body.within_days),
        min_ev=5.0 if body.min_ev is None else float(body.min_ev), user={})
    pick = card.get("banker")
    if not pick:
        # NOTHING IS A RESULT AND IT IS RECORDED AS ONE. A day with no banker that stores
        # no document is indistinguishable from a day the job did not run, and the second
        # one is the excuse that lets a bad week disappear.
        await db.banker_snapshots.insert_one(
            {"_id": tag, "tag": tag, "created_at": now_.isoformat(),
             "pair": None, "eligible_legs": card.get("eligible_legs", 0),
             "checked": card.get("checked", 0)})
        return {"status": "no_banker", "tag": tag,
                "eligible_legs": card.get("eligible_legs", 0)}

    entry = banker_snapshot_entry(pick, now_.isoformat())
    if entry is None:
        return {"status": "unsettleable", "tag": tag,
                "note": "a leg could not name the team whose corners settle it"}
    await db.banker_snapshots.insert_one(
        {"_id": tag, "tag": tag, "created_at": now_.isoformat(), "pair": entry,
         "eligible_legs": card.get("eligible_legs", 0), "checked": card.get("checked", 0)})
    return {"status": "created", "tag": tag, "pair_id": entry["pair_id"],
            "odds": entry["odds"], "margin": entry["margin"]}


@api_router.get("/banker/record")
async def banker_record(weeks: int = 26, token: Optional[str] = None,
                        user: dict = Depends(get_current_user)):
    """Every banker that has been published, and how it settled.

    PUBLIC, like the card itself. The whole proposition is that the pairing rule is
    checkable; a record behind a sign-in is a claim the people being asked to believe it
    cannot read.

    GRADED FROM THE FROZEN PAIR, never from today's board — a side that misses drops off
    the card, so counting the survivors would report a perfect run forever.

    DAYS WITH NO BANKER ARE COUNTED AND REPORTED. They are not failures, but a rule that
    produces a pair twice a week is a different product from one that produces six, and a
    record that silently omits the blank days cannot be used to tell them apart.
    """
    weeks = max(1, min(weeks, 400))
    snaps = await db.banker_snapshots.find({}, {"_id": 0}).sort("tag", -1).to_list(weeks)
    pairs = [s for s in snaps if s.get("pair")]
    legs = [l for s in pairs for l in (s["pair"].get("legs") or [])]
    teams = await _teams_for(legs)

    rows, settled, landed, units, unpriced = [], 0, 0, 0.0, 0
    for snap in pairs:
        pair = snap["pair"]
        graded = _grade_entries(pair.get("legs") or [], teams)
        out = banker.settle(graded)
        if out["result"] in (WIN, LOSS, VOID):
            settled += 1
            if out["result"] == WIN:
                landed += 1
            if out["returns"] is None:
                unpriced += 1
            else:
                units += (out["returns"] - 1.0) * float(pair.get("stake") or 1.0)
        rows.append({**{k: v for k, v in pair.items() if k != "legs"},
                     "tag": snap.get("tag"), "legs": graded, **out})

    return {
        "rows": rows,
        "published": len(pairs),
        # Named `blank_days` rather than left out: see the docstring.
        "blank_days": len(snaps) - len(pairs),
        "settled": settled, "landed": landed,
        "hit_rate": round(landed / settled * 100, 1) if settled else None,
        # UNITS ONLY OVER THE PAIRS THAT CAN CARRY THEM, the rule _tally already enforces:
        # a win at an unknown price has no computable return, and counting it as zero
        # would understate a winning record while inventing a price would inflate it.
        "units": round(units, 2) if settled and not unpriced else None,
        "unpriced": unpriced,
    }


@api_router.get("/tools/value-explain")
async def tools_value_explain(token: Optional[str] = None,
                              within_days: Optional[int] = None,
                              user: dict = Depends(get_current_user)):
    """Why the Value Board has the rows it has — the counts, without the board.

    WHY THIS EXISTS. "The value board doesn't work" has been reported three times and has
    not once been reproducible from outside, because /value-board is `require_member` and
    its client turns every failure into the same empty screen. There was no way to ask the
    question "is it empty because nothing is priced, because nothing joins to a fixture, or
    because everything fell outside the window" without an account.

    The board's own `explain=true` answers exactly that and is locked behind the same wall
    as the rows. So this reaches it with the tools token, the gate every other diagnostic
    in this file already uses, and returns ONLY counts and a handful of ids — never a
    priced row, never an edge. The paid product is the ranked list of prices the model
    disagrees with, and none of it is here.

    `within_days` defaults to None rather than to the board's 7, because the first thing
    worth knowing is how many priced fixtures exist AT ALL. The board's own default is
    then visible as the difference between this and the same call with within_days=7.
    """
    _check_tools_token(token)
    out = await value_board(within_days=within_days, min_ev=-1000.0, limit=1,
                            explain=True, user=user)
    # A count of stored prices alongside the join, because "nothing is priced" and
    # "plenty is priced and none of it joins" are the two answers this has to separate
    # and the board's own explain payload cannot tell them apart.
    out["odds_docs"] = await db.odds.count_documents({})
    out["feed_docs"] = await db.odds_feed.count_documents({})
    cutoff = (datetime.now(timezone.utc)
              - timedelta(hours=odds_feed.PRICE_MAX_AGE_HOURS)).isoformat()
    out["feed_docs_in_window"] = await db.odds_feed.count_documents(
        {"fetched_at": {"$gte": cutoff}})
    out["fixtures"] = await db.fixtures.count_documents({})
    return out


@api_router.get("/value-board")
async def value_board(within_days: Optional[int] = 7, min_ev: float = 0.0,
                      day: Optional[str] = None,
                      league_id: Optional[str] = None, limit: int = 40,
                      explain: bool = False, ladder: bool = False,
                      response: Response = None,
                      user: dict = Depends(require_member)):
    """Every price you have entered, best line first — and never an unexplained blank.

    MEMBERS ONLY, AND THE ONE EXCEPTION TO "A TASTE, NOT A WALL". Every other board here
    returns its first few rows to anyone and the whole thing to members, on the reasoning
    that rows sell better than an assertion does. This board is different in kind: it is
    not a list of teams in form, it is a ranked list of LIVE PRICES THE MODEL DISAGREES
    WITH — the finished product, on games that have not kicked off. Three rows of that is
    not a taste, it is the three best bets on the board, which is the whole thing.

    `require_member` rather than `_preview`, so nothing reaches the browser at all: 401
    for a visitor who is not signed in, 402 for one who is but has not paid. The two are
    separate codes because they need different asks, and a UI wall on its own would be no
    gate — the JSON would still be one request away.

    THIS IS ODDS-DRIVEN, NOT FIXTURE-DRIVEN, and that is the whole design. The previous
    version walked fixtures and ended every failure path in a bare `continue`: no fixture
    matched the id, the game had kicked off, no stored key matched a market, nothing
    cleared the floor. Five ways for a price to vanish, all of them producing the same
    empty screen, and no way to tell them apart from the outside. Days went into guessing
    which one was firing.

    So the loop now runs over the PRICES rather than the fixtures, and every price you
    have stored produces a row. A row that cannot become a bet says why in `status` and
    `note` instead of disappearing. The board can still be empty — but only when you have
    genuinely entered nothing, which is a state the empty message can then state plainly.
    """
    # THE FIRST PAINT IS SERVED FROM A PREBUILT BOARD. See VALUE_SCREEN.
    #
    # ONLY AN EXACT MATCH. Every parameter below changes the ANSWER rather than the
    # presentation of it: `day` and `league_id` drop fixtures before they are modelled,
    # `min_ev` decides which rung of a ladder becomes a row's `best`, and `explain` and
    # `ladder` return a different shape entirely. Serving a near-match would hand back a
    # plausible board for a question nobody asked, which is the one failure this endpoint
    # was rewritten to make impossible.
    #
    # `limit` is the exception and is applied below: it is a slice of a finished list, so
    # one board answers every limit up to the one it was built at.
    _preset = (not explain and not ladder
               and (not league_id or league_id == "all")
               and float(min_ev) == VALUE_SCREEN_FLOOR)
    # `within_days` is only part of the match when no day is asked for: the live path's day
    # branch is an `elif`, so a request carrying a day ignores the horizon entirely — and
    # the page sends no `within_days` at all with one, which would otherwise read as the
    # server's default 7 and never match.
    _exact = _preset and not day and within_days == VALUE_SCREEN_DAYS
    _day_hit = _preset and bool(day)
    if _cache_ok() and _day_hit and not await _screen_exists(VALUE_SCREEN):
        # A DAY MUST NEVER BLOCK ON A BUILD IT DOES NOT NEED. `_screen` blocks when a
        # screen has never been built, and this screen's build is the whole 30-day board —
        # far more work than the live path does for one day, which models only that day's
        # fixtures. So a day checks first and falls through rather than queueing behind a
        # build it would be faster without. The first paint still blocks, because there
        # the build and the answer are the same work.
        _day_hit = False
    if _cache_ok() and (_exact or _day_hit):
        cached = await _screen(VALUE_SCREEN)
        if cached and day:
            cached = _value_board_for_day(cached, day)
        if cached:
            if response is not None:
                # WHEN THESE PRICES WERE READ, because a board served from cache is the
                # one screen here where age is not cosmetic: an edge is measured against a
                # price, and a price from this morning is a different claim from a price
                # from a minute ago. _data_version carries the odds clock, so a fetch
                # marks this stale and _screen refreshes it behind the next reader.
                doc = await db.screens.find_one({"_id": VALUE_SCREEN}, {"built_at": 1})
                if doc and doc.get("built_at"):
                    response.headers["X-Value-Built-At"] = str(doc["built_at"])
                response.headers["X-Value-Ok"] = str(
                    sum(1 for r in cached if r.get("status") == "ok"))
                response.headers["X-Value-Trimmed"] = str(
                    sum(1 for r in cached if r.get("status") == "not_modelled"))
            return cached[:max(1, min(limit, 100))]

    # NEWEST FIRST, and this is not a nicety. Read in natural order the collection hands
    # back its oldest documents, which for a year were dead seed data — so the prices
    # typed in today sat past the cap and were never read. Sorting by when the price was
    # entered means the board can only ever be starved by real, recent prices.
    odds_docs = await db.odds.find({}, {"_id": 0}).sort("updated_at", -1).to_list(ODDS_SCAN)
    manual_docs = {d["fixture_id"]: d for d in odds_docs if d.get("odds")}
    priced = await _merged_prices(manual_docs)
    if not priced:
        if explain:
            return {"counts": {}, "note": "no odds stored at all"}
        # No `_preview` here: this board is members-only, so a reader reaching this line
        # has already paid and there is nothing to trim. Calling it would imply otherwise.
        return []

    fixtures = {f["fixture_id"]: f for f in
                await db.fixtures.find({"fixture_id": {"$in": list(priced)}},
                                       {"_id": 0}).to_list(5000)}
    # Batch the lookups the model needs. Three queries in total rather than three per
    # fixture — the whole reason fixture_model_from was split out.
    team_ids = {tid for fx in fixtures.values()
                for tid in (fx["home_team_id"], fx["away_team_id"])}
    # THE GAMES THE MODEL PRICES FROM, AND NOTHING ELSE — the same cut _teams_for
    # documents, for the same reason and the same symptom. A team document holds
    # `history_matches` (forty games), `real_matches` (the last twenty of those) and
    # `matches` (a copy of the twenty), so two thirds of it is duplicate. Everything
    # this board reaches reads `real_matches`, falling back to `matches` where a team
    # has no real games: expected_lambdas and confidence_for through _src, the intent
    # helpers, and markets.pair_counts. Nothing on the path touches `history_matches`.
    #
    # It was fetching all three for every team on every priced fixture — up to ODDS_SCAN
    # fixtures, so most of the collection — on one worker, which is why this board
    # answered 502 while /api/health stayed up.
    #
    # `matches` STAYS. It is the _src fallback, so dropping it would silently reprice
    # every thinly-covered team off an empty history rather than off its stored games.
    teams = {t["team_id"]: t for t in
             await db.teams.find({"team_id": {"$in": list(team_ids)}},
                                 {"_id": 0, "team_id": 1,
                                  "real_matches": 1, "matches": 1}).to_list(10000)}
    leagues = {l["league_id"]: l for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=within_days) if within_days else None

    def shape(m, doc=None):
        """One market row. `price_source` IS PER MARKET, not per fixture.

        The row-level `odds_source` says whether a human typed anything on this fixture;
        this says who chose the number THIS EV was computed against. They differ as soon
        as a fixture carries one hand-entered line and a fetched ladder around it, and the
        difference is exactly what a reader needs to judge the edge."""
        out = {"key": m["key"], "group": m["group"],
               "label": f"{m['group_label']} {m['label']}",
               "line": m["line"], "book_odds": m["book_odds"], "fair_odds": m["fair_odds"],
               "prob": m["prob"], "ev": m["ev"], "tier": m["tier"]}
        if doc:
            out["price_source"] = (doc.get("price_sources") or {}).get(m["key"])
            # The bookmaker behind a fetched price, so a row can be checked against the
            # book that actually quoted it rather than against "the market".
            out["book"] = (doc.get("feed_books") or {}).get(m["key"])
            # EVERY BOOK ON THE ROW, best first, and how far clear the top one is. The
            # board quoted one price and named one book, which answers "can I take this"
            # and not "is this a market or an outlier" — and the second question is the
            # one that decides whether a 36% edge is real or a wrong half-point.
            quotes = book_quotes(doc.get("feed_quoted"), m["key"])
            if quotes:
                out["quotes"] = quotes
                out["spread"] = quote_spread(quotes)
            better = (doc.get("feed_better") or {}).get(m["key"])
            if better:
                # Said, never acted on: a price somebody chose stands.
                out["feed_price"] = better
            # WHICH WAY THIS PRICE HAS GONE, where there is an earlier one to compare to.
            # Absent, not "flat", on a market with no history: the board already draws
            # that distinction for the preview headers and the CLV column, and collapsing
            # it here would put a confident "unchanged" on a price first seen an hour ago.
            moved = (doc.get("feed_drift") or {}).get(m["key"])
            if moved:
                out["drift"] = moved
        # HOW BIG IS TOO BIG. Computed here rather than in the browser because the bot's
        # card, the spreadsheet and this board all read these rows, and three readers each
        # holding their own opinion about which edges to believe is how the same row ends
        # up flagged on one screen and headlined on another.
        #
        # OUTSIDE the `if doc` block: the band depends on the EV, which every row has, and
        # only the REASON needs the spread. A row shaped without a document would
        # otherwise come back with no opinion at all, which reads as "fine".
        cred = ev_credibility(m.get("ev"), out.get("spread"))
        if cred:
            out["credibility"] = cred["band"]
            out["credibility_note"] = cred["note"]
        return out

    rows = []
    # SOONEST KICK-OFF FIRST, WHICH IS WHAT MAKES THE CAP DEFENSIBLE.
    #
    # `priced` arrives in the order the prices were FETCHED, newest first, which has
    # nothing to do with when the games are played — a ladder pulled an hour ago for a
    # fixture six days out sits ahead of tonight's. Capped in that order the board keeps an
    # arbitrary 60 of the 172 priced games and silently omits games kicking off in two
    # hours, which is the one thing a reader cannot afford it to do.
    #
    # Ordered by kick-off, the cap means "the next 60 games you have a price for", which is
    # a sentence the `not_modelled` note can honestly stand behind. A fixture with no
    # document sorts last and costs nothing: it becomes a `no_fixture` row before the cap
    # is ever reached.
    def _kick(fid: str):
        fx = fixtures.get(fid)
        return str((fx or {}).get("date") or "9999")

    modelled = 0                    # models built this request; see VALUE_MODEL_CAP
    for fid in sorted(priced, key=_kick):
        doc = priced[fid]
        row = {"fixture_id": fid,
               "priced_at": doc.get("updated_at"),      # None on rows entered before stamping
               # WHERE THE PRICE CAME FROM, carried so a caller can refuse to act on one the
               # model effectively wrote itself. seed_team_odds and reseed_odds generate demo
               # prices as `fair_odds * rng.uniform(0.90, 1.15)`, and an EV computed against
               # that is the model finding value in its own jitter — indistinguishable from a
               # real edge on screen. Unstamped documents predate the stamp, so they come
               # back as None: unknown, not trusted.
               "odds_source": doc.get("source"),
               "market_count": len(doc.get("odds") or {}),
               "league_id": "", "league_name": "", "tier": None,
               "home_name": "", "away_name": "", "date": None, "round": None,
               "best": None, "alternatives": [], "other_count": 0,
               "confidence": None, "lambda_total": None}

        fx = fixtures.get(fid)
        if not fx:
            rows.append({**row, "status": "no_fixture"})
            continue
        if league_id and league_id != "all" and fx.get("league_id") != league_id:
            continue                                    # an explicit narrowing, not a drop

        lg = leagues.get(fx["league_id"], {})
        row.update({"league_id": fx["league_id"], "league_name": lg.get("name", ""),
                    "tier": (LEAGUE_META.get(fx["league_id"]) or {}).get("tier"),
                    "home_name": fx["home_name"], "away_name": fx["away_name"],
                    # THE IDS, because settlement is team-keyed. _grade_entries finds the
                    # played game in a TEAM's real_matches, so a frozen value claim has to
                    # name which team to look in — and the names alone cannot be resolved
                    # back to one without a lookup that could match two clubs.
                    "home_team_id": fx.get("home_team_id"),
                    "away_team_id": fx.get("away_team_id"),
                    "date": fx.get("date"), "round": fx.get("round")})

        try:
            kickoff = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
            if kickoff.tzinfo is None:
                kickoff = kickoff.replace(tzinfo=timezone.utc)
        except Exception:
            kickoff = None
        if kickoff and kickoff < now:
            rows.append({**row, "status": "kicked_off"})
            continue

        # THE WINDOW IS DECIDED HERE, BEFORE A MODEL IS BUILT FOR THE ROW.
        #
        # This block used to sit AFTER fixture_model_from, so a board asked for one day
        # built a full model for every priced fixture in the whole horizon and then threw
        # most of them away. A model is the expensive thing in this loop — team history,
        # lambdas, a ladder of markets — and the week card asks for a single day on every
        # load, so it was paying about seven times what it needed and doing it on the
        # event loop of a single worker.
        #
        # Nothing below needs the model to decide this: the kick-off and the fixture are
        # both already in hand. Moving it up changes which rows get a model, never which
        # rows come back — a fixture outside the window produced `outside_window` before
        # and produces it now, with the same fields on it.
        if day:
            if local_day(fx.get("date")) != day:
                rows.append({**row, "status": "outside_window"})
                continue
        elif kickoff and horizon and kickoff > horizon:
            rows.append({**row, "status": "outside_window"})
            continue

        home, away = teams.get(fx["home_team_id"]), teams.get(fx["away_team_id"])
        if not home or not away:
            rows.append({**row, "status": "no_teams"})
            continue

        # THE CEILING SITS HERE, FOR THE SAME REASON THE WINDOW FILTER DOES: a row past it
        # costs one dict instead of one model. Above, the window already decides WHICH
        # fixtures deserve a model; this decides HOW MANY, which is the half that `limit`
        # was never able to bound — see VALUE_MODEL_CAP. Nothing is hidden: the fixture
        # keeps its name, its league and its price count and says why it has no edge yet.
        if modelled >= VALUE_MODEL_CAP:
            rows.append({**row, "status": "not_modelled"})
            continue
        modelled += 1

        model = fixture_model_from(home, away, lg, doc["odds"])
        row["confidence"] = model["confidence"]
        row["lambda_total"] = model["lambdas"]["total"]
        marks = [m for m in model["markets"] if m.get("ev") is not None]
        if not marks:
            rows.append({**row, "status": "no_market"})
            continue

        # SHAPED BEFORE SORTED, so the credibility verdict is available to sort on.
        #
        # THE SAME BUG, ONE LEVEL DOWN, and sorting the board alone would have made this
        # fixture worse rather than better. A ladder ranked by raw EV makes a fixture's
        # HEADLINE line its most broken rung: a game with a sound +7% on one line and a
        # mispriced +180% on another led with the +180%, and once the board started
        # demoting flagged rows that whole fixture — the good line included — would have
        # sunk to the bottom. The rung chosen to represent the game has to be the one
        # worth backing.
        shaped = [shape(m, doc) for m in marks]
        # THE FLOOR FILTERS RUNGS, not just the row. Asking for 100%+ is asking to see
        # the broken prices so they can be fixed, so when only a flagged rung clears the
        # floor that rung is the one to show; with the default floor everything clears and
        # credibility picks the line. Falling back to the whole ladder keeps a row that
        # clears nothing from losing its `best` entirely — it is still shown, as
        # below_floor, exactly as before.
        clearing = [s for s in shaped if s["ev"] >= min_ev]
        pool = clearing or shaped
        pool.sort(key=lambda s: (CREDIBILITY_ORDER.get(s.get("credibility"), 0), -s["ev"]))
        row["best"] = pool[0]
        # Capped: the point is the shortlist, and a fixture whose whole ladder is priced
        # over would otherwise bring its whole ladder with it.
        row["alternatives"] = pool[1:4]
        # Every other PRICED line on the game, not just the ones that cleared the floor:
        # the drawer's label is a fact about the fixture.
        row["other_count"] = len(shaped) - 1
        # WILL THIS SIDE BE CHASING. The verdict for the side the headline line is on —
        # chase spot, neutral, caution or avoid — with its reasons in words. A total line
        # has no side, so it carries none.
        #
        # SHOWN, NOT SORTED ON. game_state is unmeasured as a filter until
        # measure_chase_filter has replayed it; ordering the board by it before then would
        # be the chase board's mistake again (issue #220: an ordering that looked like
        # insight and replayed flat against random).
        row["game_state"] = _game_state_for(row["best"], home, away, lg,
                                            doc.get("match_odds"))
        # EVERY RUNG, PRICED OR NOT, when asked for — and OFF BY DEFAULT because this is
        # twenty-four markets a fixture and the member board does not read it.
        #
        # WHY IT HAS TO BE AVAILABLE AT ALL. `marks` keeps only markets with an EV, and an
        # EV needs a fetched price, so a rung no book quoted is absent from this row
        # entirely — no row, no note, nothing. That is how a +18% bet on a 5+ line went
        # unmentioned while a +12% bet on 6+ was sent: the model had priced 5+ at 69.6%
        # all along and simply had nothing to compare it against. shape() carries `prob`
        # and `fair_odds` whether or not `book_odds` exists, so the fair price for an
        # unquoted rung is already computed and was only ever being thrown away.
        if ladder:
            row["ladder"] = [shape(m, doc) for m in model["markets"]]

        # ONE DAY, OR A HORIZON — never both, because `day` IS the window.
        #
        # WHY A DAY AND NOT A SHORTER `within_days`. The windows are cumulative: "next 3
        # days" is today AND tomorrow AND the day after, which is the right shape for
        # browsing and the wrong one for the job this grew out of — posting the day's EV+
        # card to the channel. A card built from a cumulative window carries Saturday's
        # games into Sunday's post, and the only way to stop it was to read the kick-off
        # on every row and leave the rest out by hand.
        #
        # local_day, not the first ten characters of the timestamp: a 23:00Z game in
        # summer is 00:30 the next day in London, and filing it under the UTC date puts it
        # in the wrong post. That function's own note has the reasoning.
        rows.append({**row, "status": "ok" if clearing else "below_floor"})

    rows, counts = _value_finish(rows)

    # Orphans are already last in the sort, so this only ever trims the tail.
    kept, shown, hidden = [], 0, 0
    for r in rows:
        if r["status"] == "no_fixture":
            if shown >= ORPHAN_ROWS:
                hidden += 1
                continue
            shown += 1
        kept.append(r)
    if hidden:
        kept[-1]["more_orphans"] = hidden
    rows = kept

    if explain:
        # A sample of each side of the join. When odds were stored against ids the sync
        # has since replaced, the two lists simply do not look like each other — which is
        # visible at a glance in a way a count is not.
        return {"counts": counts,
                "odds_keyed_to": sorted(priced)[:5],
                "fixtures_matched": sorted(fixtures)[:5],
                "sample_market_keys": sorted(list(priced.values())[0]["odds"])[:8],
                "now": now.isoformat(), "within_days": within_days, "min_ev": min_ev}
    if response is not None:
        response.headers["X-Value-Ok"] = str(counts.get("ok", 0))
        # HOW MANY PRICES THIS REQUEST DID NOT REACH. On a header rather than in the body
        # for the reason the preview flags are: the board returns a bare list and half a
        # dozen components destructure it. Zero is still sent, so a reader can tell "the
        # board is complete" from "an older backend that never counted".
        response.headers["X-Value-Trimmed"] = str(counts.get("not_modelled", 0))
    return rows[:max(1, min(limit, 100))]      # members only — nothing is held back here


# A venue split needs this many games before it is trusted on its own. Below it the
# full history is used instead: a team promoted mid-table with one home game on record
# was previously handed a "home average" of that single match, and that number then
# drove its lambda, its projection and its place on every board.
MIN_VENUE_GAMES = 3


def _real_avg_detail(team, side, field, recent: int = 6):
    """The average, AND the games it was actually computed over.

    This exists because of the fallback three lines down. A venue pool thinner than
    MIN_VENUE_GAMES is dropped in favour of every game, which is the right call for a
    projection — a two-game home average is noise — and a trap for anything that shows
    its working. A card headed "wins 6.8 at home" whose evidence panel then lists eleven
    games, most of them away, is the sort of thing a paying subscriber spots before you
    do, and it costs more trust than the fallback saves.

    So the pool that was USED is reported alongside the pool that was ASKED for, and the
    panel can say "not enough home games, so this is all games" instead of implying a
    venue split that was never applied.
    """
    rms = (team or {}).get("real_matches") or []
    if side == "home":
        pool = [m for m in rms if m["home"]]
    elif side == "away":
        pool = [m for m in rms if not m["home"]]
    else:
        pool = list(rms)
    used = side
    if len(pool) < MIN_VENUE_GAMES:
        pool, used = rms, "all"         # too thin to mean anything — fall back to everything
    if not pool:
        return None
    vals = [m[field] for m in pool]
    return {"avg": sum(vals) / len(vals), "games": len(pool),
            "venue_asked": side, "venue_used": used,
            # newest first, matching how streak rows hand back `recent`
            "recent": vals[-recent:][::-1]}


def _real_avg(team, side, field):
    """Just the number. A thin wrapper ON PURPOSE: the evidence panel and the projection
    have to be computing the same average, and the only way to guarantee that is for
    there to be one implementation of it."""
    d = _real_avg_detail(team, side, field)
    return d["avg"] if d else None


#: The ceiling on one fixture sweep. DERIVED FROM WHAT IS ACTUALLY STORED, not picked:
#: sync_real keeps UPCOMING_FIXTURES (80) per competition, and there are 36 of them, so
#: the worst case is 2880 documents. The old value was a flat 2000, which silently sat
#: BELOW that from the moment the Swedish and second-tier leagues went in.
PLAYED_SCAN = 3000

# MUST MATCH sync_real.PLAYED_KEEP_DAYS, and it cannot simply import it: sync_real reads
# API_FOOTBALL_KEY at module scope, so server.py importing it would make the backend
# refuse to start without a provider key. That is the same constraint that put the league
# list in leagues_meta.py. Duplicated deliberately and pinned by test_played_fixtures,
# which parses both files and fails if the two numbers ever drift — the sync is what
# actually enforces the window, so a disagreement here would have the API stating a
# retention period the data does not have.
PLAYED_KEEP_DAYS = 30

# MUST MATCH sync_real.CUP_KEEP_DAYS, for the same reason and pinned by the same test.
#
# A cup's results ARE its teams' record — there is no db.teams row for a side's European
# season — so the sync keeps a competition's whole season of them rather than a month.
# Stated separately here so /fixtures/played can report the window a caller's competition
# actually has rather than the leagues' one.
CUP_KEEP_DAYS = 240




async def _next_fixtures(q):
    # SORTED IN THE QUERY, AND THAT IS THE FIX RATHER THAN THE BIGGER NUMBER. This fetched
    # with no sort and capped at 2000 against up to 2880 stored documents, so Mongo
    # returned the first 2000 in NATURAL order and the ~880 it dropped were arbitrary —
    # not the far-future ones. Every caller then read a map that was missing some teams'
    # next games for no stateable reason, and nothing could tell which.
    #
    # Sorting by date server-side means a truncation can only ever lose the games furthest
    # away, which is the one thing this map does not care about: it wants each team's
    # EARLIEST fixture. The raised cap makes truncation unreachable in practice; the sort
    # makes it harmless if the data ever outgrows it again.
    fixtures = await db.fixtures.find(q, {"_id": 0}) \
        .sort("date", 1).to_list(NEXT_FIXTURE_SCAN)
    nf = {}
    for fx in fixtures:
        for tid, opp, opp_id, is_home in ((fx["home_team_id"], fx["away_name"], fx["away_team_id"], True),
                                          (fx["away_team_id"], fx["home_name"], fx["home_team_id"], False)):
            if tid not in nf:
                nf[tid] = {"fixture_id": fx["fixture_id"], "date": fx["date"],
                           "round": fx.get("round"),
                           "opponent": opp, "opponent_team_id": opp_id, "is_home": is_home,
                           # A team's next game can now be a cup tie against a side from
                           # another league. Everything built on top of this map — the
                           # streak rows, the angle card, the snapshot — needs to be able
                           # to SAY so, because a run earned in one league meeting a
                           # defence measured in another is weaker evidence than the same
                           # run meeting a domestic opponent, and a chip that does not
                           # mention it is quietly overstating its case.
                           "league_id": fx["league_id"],
                           "cross_league": bool(fx.get("cross_league"))}
    return nf


def teams_playing(home_ids, away_ids) -> set:
    """Every team id that appears in an upcoming fixture, from two id lists.

    Split out from the query so the rule itself can be tested without a database.
    """
    return {t for t in list(home_ids or []) + list(away_ids or []) if t}


async def _teams_playing() -> set:
    """Teams with an upcoming fixture in ANY competition.

    DELIBERATELY NOT SCOPED TO THE BOARD'S LEAGUE, which is the whole reason this is not
    just `set(next_fx)`. `_next_fixtures` takes the caller's query, so on a single-league
    board it can only see that league's games — and a Norwegian side whose domestic
    season has ended can still have a European tie, which is exactly the game a run is
    evidence for. Asking the unfiltered collection means that tie keeps the team on the
    board, and a side with genuinely nothing to play is the only one dropped.

    `distinct` rather than a capped find: this answers a yes/no question about every
    team, so a truncation would read as "no fixture" and quietly delete rows.
    """
    return teams_playing(await db.fixtures.distinct("home_team_id"),
                         await db.fixtures.distinct("away_team_id"))


# ----------------------------- Streak model -----------------------------
# One model, two directions. A streak is always described by a whole-number line
# plus a DIRECTION:
#   over  — the historic behaviour: "line+" corners, i.e. value >= line (= Over line-0.5).
#           A half-line can't land exactly, so an over leg never voids.
#   under — a laddered whole line: below it wins, EXACTLY on it is a void (stake back,
#           as books settle a whole corner line) and above it loses.
# A void is neutral: it neither extends nor breaks a run, and it is excluded from the
# hit-rate denominator instead of counting as a miss.
# SUBJECT picks what the line is measured against: the team's own corners, or the
# match total (team + opponent). Same model, same rows — no parallel collection.

WIN, VOID, LOSS = "win", "void", "loss"

# Laddered lines the auto-picker walks. Team corners top out far lower than match totals.
STREAK_LADDERS = {"team": list(range(1, 16)), "match": list(range(1, 31)),
                  # Corners CONCEDED runs on the same scale as corners won — it is the
                  # same count, measured from the other end of the same match.
                  "conceded": list(range(1, 16)),
                  # SHOTS, ON THEIR OWN SCALE, which is three times the corner one.
                  # measure_features, run 11 Nov over 20,664 team-sides: total shots are
                  # 99.7% covered at a league average of 13.17 a side — so a shots board
                  # rests on as much data as the corner one, which is why it is here and
                  # shots_on_target (69.9% covered) is not. A run filter needs the stat in
                  # EVERY game of the window, and a third of them missing turns a 5-of-5
                  # question into one the data cannot answer.
                  #
                  # Shots also correlate with corners harder than anything else measured
                  # (r=+0.221, against +0.182 for shots on target), which is why they are
                  # already in the production lambda. A shots run is a related signal
                  # rather than a separate sport.
                  "shots": list(range(1, 31)),
                  "shots_conceded": list(range(1, 31)),
                  "shots_match": list(range(1, 61))}
# A run of one game is a result, not a streak. Two things could put one on the board:
#   - a line carried by VOIDS — four exact-line pushes and a single win cleared the old
#     `hits >= 1 and hits + voids >= min_hits` test, and showed as "streak: 1"
#   - a team with barely any history, so its whole record is one or two games
# Both are the same complaint: the row claims a pattern the sample cannot support.
MIN_STREAK_LEN = 2

#: How many of a side's most recent games travel with a streak row, ungraded, for a
#: reader to see the window in context. Ten, because five is the window the record is
#: measured over and the useful question is whether those five were a fair sample.
STREAK_LAST_GAMES = 10


# How much of a paid board somebody who has not paid gets to see.
#
# Three rows rather than none. A hard wall proves nothing: it asks for £20 on trust, and
# the only evidence it offers that the product is worth having is that it exists. Three
# real rows — team, line, record intact — let a visitor check the thing is any good
# before paying for it, and the count of what is hidden does the selling that an empty
# screen cannot.
#
# TRIMMED ON THE SERVER, never in the browser. Hiding rows client-side ships the whole
# board to anyone who opens devtools; that is not a preview, it is the product with a
# blindfold laid over it.
# THREE TIERS, NOT TWO. A signed-out visitor and someone who has made an account are not
# the same person: the first has given nothing and the second has given you an identity and
# a way to reach them. Rewarding that costs little and is the whole reason anyone bothers.
#
# AND THE ROW LIMIT IS NOW ZERO FOR EVERYONE WHO HAS NOT PAID, which reverses the numbers
# above rather than tuning them. It used to be three readable rows signed out and six signed
# in, with the rest blurred. Every row now comes back, and every row a non-member sees has
# the model's numbers stripped.
#
# THE SPLIT IS NO LONGER HOW MANY ROWS, IT IS WHICH COLUMNS. The whole board — the teams,
# the lines, the runs, the records, the counts — is public, because that is the evidence a
# visitor needs to judge whether any of this works, and a board they can check is a better
# advert than three rows they cannot. What stays behind the subscription is the model's
# opinion: the probability, the fair price, the edge and the tier.
#
# THE OLD SHAPE GAVE AWAY THE WRONG HALF. Three fully readable rows meant the three best
# spots on the board — priced, with an edge attached — went out free every day, while the
# other forty teams' RECORDS, which cost nothing to show, were the part held back. That is
# backwards on both counts.
# AND NOW THE COLUMNS ARE PUBLIC TOO. The paragraphs above describe the shape this used
# to have — every row, no model numbers — and the split has moved again: the boards are
# public in full, probability, fair price and lambda included.
#
# WHAT IS SOLD IS NO LONGER A COLUMN, IT IS TWO SCREENS. /value-board stays members-only
# and so does the Bets board, and between them they are the product: the value board is
# the ranked list of live prices the model disagrees with, and the Bets board is the
# weekend's slips. The boards here are the EVIDENCE for those, and evidence that cannot
# be checked sells nothing.
#
# A FAIR PRICE IS AN EV, AND THAT WAS SAID BEFORE THIS WAS CHANGED. Anyone holding a
# bookmaker's price does one division and has the edge, so publishing `fair_odds` while
# withholding `ev` would be a lock with the key beside it — the same mistake the
# `distribution` note below calls out. This does not pretend otherwise: the edge is out,
# on purpose, and what is kept back is the finished list of where it currently is.
#
# REVERSIBLE IN ONE LINE. _preview and _blur are left in place and still work; put a
# number here and _row_limit will start trimming again.
READABLE_ROWS = None      # None = no trim for anybody: the stats are public

# What gets taken OFF a row that is shown but not readable. These are the model's own
# numbers, which are the product — see the note on gameShare for why a probability and a
# fair price are the same fact written twice.
BLURRED_FIELDS = ("prob", "fair_odds", "ev", "tier", "lambda", "lambda_total",
                  "lambda_home", "lambda_away", "book_odds", "chase_score")


def _row_limit(user: dict) -> Optional[int]:
    """How many rows this reader may read WITH the model's numbers. None means all of them.

    NOBODY IS TRIMMED NOW. Signed out, signed in and paid all read the same board, numbers
    and all — see READABLE_ROWS for why the line moved off the columns and onto /value-board
    and the Bets board instead.

    `user` is kept in the signature rather than removed. It is the one place the policy
    lives, and a reader asking "who sees what" should find the question asked here even
    while the answer is "everyone"; deleting the parameter would scatter that decision back
    across nine call sites the day it changes again.
    """
    return None if user.get("member") else READABLE_ROWS


def _blur(row):
    """A row with the model's numbers taken out, kept so the reader can see it exists.

    THE REDACTION IS SERVER-SIDE AND THAT IS THE POINT. The screen blurs these rows, which
    is a presentation choice and not a gate — a CSS filter leaves the real values sitting in
    the network tab for anyone who presses F12. So the values do not leave the machine at
    all, and `blurred: true` tells the UI to draw the lock over a row it could not read even
    if it wanted to.
    """
    if not isinstance(row, dict):
        return row
    out = {k: v for k, v in row.items() if k not in BLURRED_FIELDS}
    # Nested model numbers hide in the same places on every board.
    for nest in ("projection", "best", "quick_scan"):
        if isinstance(row.get(nest), dict):
            out[nest] = {k: v for k, v in row[nest].items() if k not in BLURRED_FIELDS}
    ladder = (row.get("projection") or {}).get("ladder") if isinstance(row.get("projection"), dict) else None
    if isinstance(ladder, list):
        out["projection"]["ladder"] = [{k: v for k, v in a.items() if k not in BLURRED_FIELDS}
                                       if isinstance(a, dict) else a for a in ladder]
    if isinstance(row.get("angles"), list):
        out["angles"] = [{k: v for k, v in a.items() if k not in BLURRED_FIELDS}
                         if isinstance(a, dict) else a for a in row["angles"]]
    out["blurred"] = True
    return out


# A FIXTURE PAGE IS A BOARD ROW TURNED INSIDE OUT, and it was handing the whole model to
# anyone who opened it.
#
# FOUND WHILE OPENING THE BOARDS UP. `fixture_detail` took `user` as a dependency and never
# read it, so every signed-out visitor got the complete `model` for any fixture — every
# market's probability, fair price, edge and tier. The boards were being carefully trimmed
# to three rows while a URL one click away gave away the priced angle on the same games, one
# fixture at a time and without a login.
#
# So it is the same rule here as everywhere else now: the stats are public, the model's
# opinion is not.
#
# THE CURVE GOES TOO, and that is a judgement rather than an oversight. `distribution` is
# the probability mass function the markets are priced off — a reader can hold a ruler to it
# and recover the numbers this strips out, so leaving the chart while removing the column
# would be a lock with the key beside it. `lambdas` is the same fact in one number.
#
# WHAT STAYS IS EVERYTHING THAT DESCRIBES WHAT HAPPENED: the streak panel, the form splits,
# the corner ladders, the recent games, the league averages. That is the half a visitor can
# check, and it is the half worth showing.
FIXTURE_BLURRED = BLURRED_FIELDS + ("distribution", "lambdas")


def _blur_model(model):
    """The fixture's model with its own numbers taken out, shape otherwise intact.

    The page still renders every market row — the label, the line, the record against it —
    so a reader sees what is priced and what they are not being told, rather than a shorter
    table that looks like a thinner model.
    """
    if not isinstance(model, dict):
        return model
    out = {k: v for k, v in model.items() if k not in FIXTURE_BLURRED}
    if isinstance(model.get("markets"), list):
        out["markets"] = [{k: v for k, v in m.items() if k not in FIXTURE_BLURRED}
                          if isinstance(m, dict) else m for m in model["markets"]]
    out["blurred"] = True
    return out


def _preview(rows, user: dict, response, limit: Optional[int] = None):
    """Trim a members-only board to a taste, and describe the trim in the headers.

    WHAT A NON-MEMBER GETS is now two different things. The first few rows come back whole
    and readable — three signed out, six signed in. Everything AFTER that still comes back,
    with the model's numbers stripped out, so the screen can show how much more is there
    rather than asserting it. Rows sell; a sentence about rows does not.

    `response is None` means this was called INTERNALLY by another endpoint rather than
    served over HTTP — perfect_games builds on streaks, best_bets on both — and an
    internal caller needs the whole list to work from. Trimming happens once, at the
    boundary that actually answers a visitor, so a preview can never be computed from an
    already-trimmed list.
    """
    if response is None:
        return rows
    total = len(rows)
    response.headers["X-Total-Rows"] = str(total)
    keep = _row_limit(user) if limit is None else limit
    if keep is None:
        response.headers["X-Preview"] = "false"
        return rows
    keep = max(0, keep)
    response.headers["X-Preview"] = "true"
    response.headers["X-Readable-Rows"] = str(min(keep, total))
    return list(rows[:keep]) + [_blur(r) for r in rows[keep:]]
# Default ceiling for under streaks: above these a line is true so often it says nothing.
UNDER_LINE_CAP = {"team": 8, "match": 12, "conceded": 8,
                  # Scaled off the measured averages rather than guessed: 13.17 shots a
                  # side, so about 26 in a match. The per-team average yardstick in
                  # live_streak_candidates still does the real work — an under may sit no
                  # more than one rung above what the side itself produces — so these caps
                  # only stop the obviously meaningless end of the ladder.
                  "shots": 16, "shots_conceded": 16, "shots_match": 30}
# The mirror of the cap: below these, an OVER is not a claim worth making. Every side
# clears "1+ corners" most weeks, so the ladder's bottom rungs manufacture long runs that
# say nothing — a suggested line of "1+ corners, 3 in a row" is technically true and reads
# as a joke. The streak board already refuses them via min_line; this is the same floor.
OVER_LINE_FLOOR = {"team": 3, "match": 7, "conceded": 3,
                   # A side averages 13.17 shots, so an over below about 9 describes the
                   # sport rather than the team — the same reasoning that puts the corner
                   # floor at 3 against an average near 5.
                   "shots": 9, "shots_conceded": 9, "shots_match": 20}

# WHICH real_matches KEYS EACH SHOT SUBJECT ADDS UP. Separate from the corner subjects
# because the lookup is the thing that differs; the run logic is identical.
STREAK_SHOT_KEYS = {"shots": ("shots_for",),
                    "shots_conceded": ("shots_against",),
                    "shots_match": ("shots_for", "shots_against")}


def settle_streak_leg(value: Optional[int], line: int, direction: str) -> str:
    """Settle one game against a streak line. Exact-line results void on unders.

    A VALUE OF None IS A VOID, not a loss. It means the stat was not recorded for that
    game, and streak_runs already skips voids — so a run reads through an uncovered match
    instead of being broken by one. Scoring it as a loss would end runs on a gap in the
    provider's coverage; scoring it as a win would invent them. Only shot subjects can
    produce None: a corner count is always present and a genuine 0 corners is a real
    result.
    """
    if value is None:
        return VOID
    if direction == "under":
        if value < line:
            return WIN
        return VOID if value == line else LOSS
    return WIN if value >= line else LOSS


def streak_value(match: dict, subject: str) -> Optional[int]:
    """The number a streak line is measured against for one played match.

    `conceded` IS A PROPERTY OF THE DEFENCE, not the inverse of somebody's attack, and
    that is the whole reason it is worth a subject of its own. A side that has conceded
    5+ corners in six straight games did it against six different opponents — that is a
    statement about them, and it is the one that finds a leaky defence before its next
    opponent's own numbers say anything.

    A SHOT SUBJECT CAN ANSWER None, AND ZERO IS WHAT THAT LOOKS LIKE IN THE DATA.
    sync_real's _match_features coerces shots with `mine or 0` — deliberately, because the
    production lambda consumes them and must not start seeing None — so a game the
    provider filed no shots for is stored as 0 rather than as missing. A team does not
    take zero shots in a professional match, and coverage is 99.7%, so a 0 here is the
    absence and not the number. Reading it literally would break every over run on a gap
    and hand every under run a free win, which is the worst of both directions.
    Returning None sends it to settle_streak_leg as a VOID, which streak_runs skips.
    """
    keys = STREAK_SHOT_KEYS.get(subject)
    if keys:
        vals = [match.get(k) for k in keys]
        # BOTH SIDES REQUIRED ON A MATCH TOTAL. One side covered and the other absent
        # would total to roughly half the shots in the game and read as a real, quiet
        # match — a plausible wrong number, which is worse than no number.
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0
               for v in vals):
            return None
        return int(sum(vals))
    if subject == "match":
        return match["corners_for"] + match["corners_against"]
    if subject == "conceded":
        return match["corners_against"]
    return match["corners_for"]


def streak_legs(matches: List[dict], line: int, direction: str, subject: str) -> List[dict]:
    return [{"date": m.get("date"), "value": streak_value(m, subject),
             "result": settle_streak_leg(streak_value(m, subject), line, direction)}
            for m in matches]


def streak_runs(legs: List[dict]) -> dict:
    """Current and longest run over chronological (oldest-first) settled legs.

    The current run is the one still alive at the newest game — its length, the date it
    started and whether it is still active. Voids are skipped, so a run that goes
    win-win-void-win is three long and unbroken."""
    longest = {"length": 0, "start_date": None, "end_date": None, "voids": 0}
    length, voids, start, end = 0, 0, None, None
    for leg in legs:
        if leg["result"] == VOID:
            if length:
                voids += 1
            continue
        if leg["result"] == WIN:
            length += 1
            if length == 1:
                start, voids = leg["date"], 0
            end = leg["date"]
            if length > longest["length"]:
                longest = {"length": length, "start_date": start, "end_date": end, "voids": voids}
        else:
            length, start, end, voids = 0, None, None, 0
    current = {"length": length, "start_date": start, "last_date": end, "voids": voids,
               "status": "active" if length else "broken"}
    longest["is_current"] = bool(length) and longest["length"] == length and longest["end_date"] == end
    return {"current": current, "longest": longest}


def streak_qualifies(hits: int, voids: int, run_length: int, min_hits: int, floor: int) -> bool:
    """Is this a streak, or just a result that happened to fall the right way?

    Three separate hurdles, and a row has to clear all of them:
      - `hits >= floor`      — real WINS in the window, so voids can't carry a line
      - `hits + voids >= min_hits` — the coverage the user asked for, voids allowed
      - `run_length >= floor` — the run alive right now is actually a run
    The last one is what removes single-game streaks from a team with almost no history."""
    return hits >= floor and hits + voids >= min_hits and run_length >= floor


def streak_spread(values: List[Optional[int]]) -> dict:
    """What the side actually produced over the window: the average and the range.

    OVER THE COVERED GAMES ONLY, and this is not a nicety. A shot subject answers None for
    a game the provider filed no shots for, and `sum()`, `min()` and `max()` all raise on
    a list containing one — so the row builder in /streaks would 500 the entire board, for
    every reader, the moment a single side in any league had a gap inside its last five.
    At 99.7% coverage over five-game windows that is roughly fifteen sides out of a
    thousand, which in practice means always.

    `covered` is returned beside the figures because an average over three of five games
    is not the same evidence as one over five, and the row has to be able to say so —
    the same rule team_features already applies to every shot average on the site.

    A qualifying row always has at least one covered game (pick_streak_line needs a win,
    and a win needs a value), so `avg` is only None on a pool that could not have produced
    a row. It is still returned rather than assumed, because the caller sorts on it.
    """
    covered = [v for v in values if v is not None]
    if not covered:
        return {"avg": None, "min": None, "max": None,
                "covered": 0, "games": len(values)}
    return {"avg": round(sum(covered) / len(covered), 2),
            "min": min(covered), "max": max(covered),
            "covered": len(covered), "games": len(values)}


def streak_line_label(line: int, direction: str, subject: str = "team") -> str:
    """The line as a chip.

    THE UNIT HAS TO BE ON A SHOTS CHIP. "13+" beside a team's name reads as corners
    everywhere else on this site, and 13 is a perfectly ordinary corner line for a match
    total — so an unmarked shots chip is the same two characters meaning a different bet.
    Same reasoning as the `conc` prefix on a conceded row, and the same fix.
    """
    base = f"under {line}" if direction == "under" else f"{line}+"
    return f"{base} shots" if subject in STREAK_SHOT_KEYS else base


def live_streak_candidates(team: dict, venue: str, subject: str, direction: str,
                           min_len: int = MIN_STREAK_LEN) -> List[dict]:
    """EVERY laddered line this team carries a live run of, into its next game.

    Reuses streak_legs/streak_runs rather than counting here — the streak board, the
    snapshot grading and this all have to agree about what a run is, and they only can if
    there is one implementation of it.

    VENUE-FILTERED, because that is what the run actually is: "9 in a row" over a team's
    home games is a claim about its home games, and mixing the aways in would quietly
    describe a different streak from the one the board shows.

    THE WHOLE LADDER, UNRANKED, because the one worth showing depends on who is asking.
    A side whose last nine read 2, 2, 2, 3, 9, 9, 9, 9, 9 is on a six-game run at 3+ AND
    a five-game run at 9+. The first is the longer story and the second is the only one
    that means anything, and a caller that can only see live_streak's pick gets the
    first and throws it away. live_streak ranks them for callers that want a headline.
    """
    # Runs are counted over the LONG history (up to 40 games, see sync_real.HISTORY_GAMES)
    # so this panel and the streak board agree on how long a run is. The par below still
    # comes off the model's 20, which is the window every other average uses.
    model_pool = _src(team)
    history = team.get("history_matches") or model_pool
    if venue in ("home", "away"):
        want = venue == "home"
        history = [m for m in history if bool(m.get("home")) is want]
        model_pool = [m for m in model_pool if bool(m.get("home")) is want]
    if len(history) < min_len:
        return []
    # Only lines that are worth suggesting: high enough to mean something on an over,
    # tight enough on an under.
    floor = OVER_LINE_FLOOR.get(subject, 3)
    cap = UNDER_LINE_CAP.get(subject, 8)
    # AND THE LINE HAS TO BE DEMANDING FOR THIS TEAM, not merely inside a fixed rung.
    #
    # "UNDER 8 TEAM CORNERS IN 8 GAMES" was the complaint, and it is a true sentence that
    # says nothing: a side averaging five corners is under eight almost every week, so the
    # run is a description of the sport rather than of the team. The fixed caps cannot see
    # that — 8 is inside UNDER_LINE_CAP by one — because they are the same rung for a side
    # winning nine a game and a side winning three.
    #
    # The team's own average is the yardstick that adapts: an under may sit no more than
    # ONE above what this side usually produces.
    #
    # WHY THE ALLOWANCE OF ONE AND NOT A STRICT `line <= par`. A side conceding exactly one
    # corner a week has a par of 1, and "under 2" is the only sentence that describes it —
    # a strict test deletes the best defensive records on the board, which are precisely
    # the ones worth having. One rung of slack keeps those and still kills the complaint:
    # a side averaging five is allowed under 6, never under 8.
    #
    # UNDERS ONLY, AND THE ASYMMETRY IS THE REASON. The loop keeps the HIGHEST line that
    # held for an over, so a trivially low over is already outranked by a better one — but
    # it keeps the LOWEST for an under, and the lowest is forced UP by the biggest game in
    # the run. One seven-corner match and the tightest under that survives is 8, which is
    # exactly how a meaningless line reaches the panel.
    #
    # Applied to overs as well it did harm: ranking is (length, line), so an over a rung
    # below par is beaten only on the line and still wins on LENGTH. Cutting those turned
    # "over 10 in the match, 4 straight" into "over 11, 3 straight" — a shorter run for a
    # marginally harder line, which is not the trade a reader wants made for them.
    # OVER THE COVERED GAMES ONLY. A shot subject answers None for a game the provider
    # filed no shots for, and summing those as zero would drag the side's par down and
    # then let the under test wave through lines the team never actually stays below.
    vals = [v for v in (streak_value(m, subject) for m in model_pool) if v is not None]
    par = (sum(vals) / len(vals)) if vals else 0.0
    out = []
    for line in STREAK_LADDERS.get(subject, STREAK_LADDERS["team"]):
        if direction == "over" and line < floor:
            continue
        if direction == "under" and line > cap:
            continue
        if direction == "under" and line > par + 1:
            continue
        cur = streak_runs(streak_legs(history, line, direction, subject))["current"]
        if cur["status"] != "active" or cur["length"] < min_len:
            continue
        out.append({
            "subject": subject, "direction": direction, "line": line,
            "line_label": streak_line_label(line, direction, subject),
            "run": cur["length"], "since": cur["start_date"],
            "venue": venue, "games": len(history),
        })
    return out


def streak_rank(r: dict) -> tuple:
    """Longest first; where two lines run equally long, the more demanding one."""
    return (r["run"], r["line"] if r["direction"] == "over" else -r["line"])


def live_streak(team: dict, venue: str, subject: str, direction: str,
                min_len: int = MIN_STREAK_LEN) -> Optional[dict]:
    """The best run this team carries INTO its next game, on the venue it is playing.

    Reuses streak_legs/streak_runs rather than counting here — the streak board, the
    snapshot grading and this all have to agree about what a run is, and they only can if
    there is one implementation of it.

    VENUE-FILTERED, because that is what the run actually is: "9 in a row" over a team's
    home games is a claim about its home games, and mixing the aways in would quietly
    describe a different streak from the one the board shows.

    Keeps the BEST story: longest run first, and where two lines run equally long, the
    more demanding one. A 5-game run at 6+ is worth more than a 5-game run at 3+.

    A CALLER THAT HAS ITS OWN TEST OF WHAT IS WORTH SHOWING WANTS THE CANDIDATES, not
    this. Length dominating the rank is right for a panel describing a game you have
    already chosen — the longest story is the headline — but it hides a shorter run at a
    much bigger line, and a filter that then rejects the long trivial one never sees the
    short remarkable one. See _browse_streak, where that cost most of a board.
    """
    cands = live_streak_candidates(team, venue, subject, direction, min_len)
    return max(cands, key=streak_rank) if cands else None


FORM_WINDOW = 5
# A run only reads as a run once it is a few games long. Two unbeaten is a fortnight.
FORM_MIN_RUN = 3


def _match_result(m: dict) -> Optional[str]:
    """W/D/L for one game, or None where the score was never synced."""
    gf, ga = m.get("goals_for"), m.get("goals_against")
    if gf is None or ga is None:
        return None
    return "W" if gf > ga else ("D" if gf == ga else "L")


def team_form(team: dict, venue: str, window: int = FORM_WINDOW) -> Optional[dict]:
    """Recent W/D/L on the venue being played, and the run worth naming.

    GAME STATE IS THE POINT, not the football. A side unbeaten at home tends to play on
    the front foot and win corners; a side that cannot buy a win away tends to end up
    chasing, which also produces them. Both are worth knowing next to a corner line, and
    neither is visible in a corners average.

    VENUE-FILTERED WITHOUT A FALLBACK, unlike _venue_matches, which quietly returns the
    whole history when a venue pool is empty. That fallback is harmless for an average
    and a lie here: "unbeaten in 5 at home" has to be about home games or it is simply a
    false sentence.

    None where the scores were never synced — an unmeasured record must not read as a
    blank one.
    """
    rms = (team or {}).get("real_matches") or []
    if venue == "home":
        pool = [m for m in rms if m.get("home")]
    elif venue == "away":
        pool = [m for m in rms if not m.get("home")]
    else:
        pool = list(rms)
    pool = pool[-window:]
    marks = [_match_result(m) for m in pool]
    marks = [x for x in marks if x]
    if not marks:
        return None

    def run_of(ok):
        n = 0
        for x in reversed(marks):
            if not ok(x):
                break
            n += 1
        return n

    unbeaten = run_of(lambda x: x != "L")
    winless = run_of(lambda x: x != "W")
    w, d, l = marks.count("W"), marks.count("D"), marks.count("L")
    if unbeaten >= FORM_MIN_RUN:
        label = f"unbeaten in {unbeaten}"
    elif winless >= FORM_MIN_RUN:
        label = f"without a win in {winless}"
    else:
        label = f"{w}W {d}D {l}L"
    return {"games": len(marks), "wins": w, "draws": d, "losses": l,
            "unbeaten": unbeaten, "winless": winless, "venue": venue,
            "label": label, "marks": marks[::-1]}


def fixture_form(home: dict, away: dict, home_name: str, away_name: str) -> List[dict]:
    """Both sides' recent form, at the venue each is actually playing."""
    out = []
    for team, name, venue in ((home, home_name, "home"), (away, away_name, "away")):
        f = team_form(team, venue)
        if f:
            out.append({**f, "team": name})
    return out


# A SHARE IS NOT THE BOARD. The streak board shows anything alive from two games up,
# because on screen you can weigh a short run yourself. A post cannot be weighed — it is
# read once and scrolled — so only runs long enough to be worth someone's attention go
# out. Everything shorter stays on the site.
SHARE_MIN_RUN = 5

# MOVED UP FROM THE BOARD'S OWN BLOCK, which sits nine hundred lines below this and after the
# function that now defaults to it — a default argument is evaluated when the function is
# DEFINED, so leaving it there is an import-time NameError rather than a late surprise. One
# definition, above every use.
BOARD_MIN_RUN = 3                  # a streak must be a run; 2 is merely the floor for being one

# THE FIXTURE PANEL'S OWN FLOOR, and it is five now.
#
# This used to default to BOARD_MIN_RUN on the reasoning that a reader can weigh a
# three-game run themselves, where a post cannot be weighed. That was right when the panel
# held four or five rows. It now carries both directions, three subjects, both sides AND
# the overall pool beside each venue one, and a dozen rows of which half are three games
# long is not a richer panel — it is the useful ones buried in the rest.
#
# SEPARATE FROM BOARD_MIN_RUN rather than a change to it, because that constant has a
# second consumer: angle_is_strong, which decides what the BOARD will publish. Moving one
# number to fix a display would have quietly changed what gets posted.
PANEL_MIN_RUN = 5


# AND THE FIXTURE PANEL IS THE BOARD, NOT THE SHARE. This defaulted to SHARE_MIN_RUN, which
# applied a POST's threshold to an on-screen panel — the exact distinction the note above
# draws, pointed the wrong way. Five in a row at the same line on the same venue is rare, so
# most fixtures showed nothing and the CONCEDED runs, which are the newest and most useful
# subject here, almost never surfaced at all.
#
# On screen a reader can weigh a three-game run themselves; it carries its own length and the
# games it came from. The SHARE still cuts at five, in the share builder, so a post is
# unaffected — it is one payload read by two consumers with different standards, and the
# stricter one belongs where the reader cannot answer back.
def _venue_and_overall(venue_row: Optional[dict],
                       overall_row: Optional[dict]) -> List[dict]:
    """Both runs, unless they are literally the same games.

    THE FIRST VERSION OF THIS DROPPED FAR TOO MUCH. It removed the overall row whenever it
    was "strictly no better" — same line, no longer — on the reasoning that a subset is not
    a second piece of evidence. That was written when the two rows were INDISTINGUISHABLE on
    screen, and suppressing one was the only way to stop the panel reading as a duplicate.

    The rows carry a Home / Away / Overall badge now, so the reason is gone and the rule was
    only hiding things: a side 9-in-a-row at home whose overall run is 4 would show the home
    row alone, and "what has this team done lately across everything" — the question the
    overall run exists to answer — had no row on the panel.

    WHAT IS STILL DROPPED IS AN ACTUAL DUPLICATE, identified by the pool rather than by the
    claim. `games` is the size of the history each run was measured over, so when the two
    match, the venue pool IS the whole history — a side that has only played at one venue so
    far — and the two rows are the same games counted twice. Comparing pools rather than
    lines is also the honest test: two runs that happen to agree on a line are not the same
    finding, and the old rule could not tell those apart.
    """
    out = [r for r in (venue_row,) if r]
    if not overall_row:
        return out
    if venue_row and overall_row.get("games") == venue_row.get("games"):
        return out
    return out + [overall_row]


def fixture_streaks(home: dict, away: dict, home_name: str, away_name: str,
                    min_run: int = PANEL_MIN_RUN) -> List[dict]:
    """Every live run both sides bring into this fixture, best first.

    WHAT THIS IS FOR: a fixture is worth posting when something is ALREADY running into
    it. The streak board answers "which teams are on a run"; this answers the other half —
    "what is running into this game" — which is the question you have when you are looking
    at one fixture rather than a list.

    Both directions on both sides, plus the match total from each side's own games. Unders
    included because a side that keeps being kept quiet is the same kind of story as one
    that keeps winning corners, and leaving them out would only ever show half the game.
    """
    rows = []
    # CONCEDED CARRIES THE OPPONENT'S NAME, because the run belongs to one side and the
    # bet belongs to the other. Every other subject reads "<team> <line>"; this one has to
    # read "<opponent> <line>, against <team>", so the opponent travels with the row.
    for team, name, side, opp_name in ((home, home_name, "home", away_name),
                                       (away, away_name, "away", home_name)):
        for subject in ("team", "match", "conceded"):
            for direction in ("over", "under"):
                # THE VENUE RUN AND THE OVERALL RUN, because for most of a season only one
                # of them is worth anything and which one changes. In August a venue split
                # is three games and the overall run is the only one long enough to mean
                # anything; by April a side can be on a long home run that says nothing
                # about its form in general. Showing one and calling it "the streak" picks
                # the wrong half roughly half the time, and the panel gave no way to tell
                # which half you were looking at.
                #
                # Every row already carries `venue` from live_streak, so a reader can see
                # which it is rather than having to know.
                for r in _venue_and_overall(
                        live_streak(team, side, subject, direction, min_len=min_run),
                        live_streak(team, "overall", subject, direction, min_len=min_run)):
                    rows.append({**r, "team": name,
                                 **({"opponent": opp_name} if subject == "conceded" else {})})
    # Longest run first; the reader only wants the top few and they should be the best few.
    rows.sort(key=lambda r: (r["run"], r["line"] if r["direction"] == "over" else -r["line"]),
              reverse=True)
    return rows


def pick_streak_line(values: List[int], direction: str, subject: str, min_hits: int) -> int:
    """Best laddered line for this run: the highest line still cleared on an over,
    the tightest line still held on an under. Voids count towards min_hits (they are
    not misses) but a line carried entirely by voids is not a streak."""
    ladder = STREAK_LADDERS.get(subject, STREAK_LADDERS["team"])

    def qualifies(line: int) -> bool:
        legs = [settle_streak_leg(v, line, direction) for v in values]
        wins = legs.count(WIN)
        return wins >= 1 and wins + legs.count(VOID) >= min_hits

    hits = [x for x in ladder if qualifies(x)]
    if not hits:
        return 0
    return min(hits) if direction == "under" else max(hits)


def _streak_projection(team: dict, opp: Optional[dict], team_venue: str, opp_venue: str,
                       line: int, direction: str, subject: str, league_shots: float,
                       odds: Dict[str, float], league_blocked: float = 0.0) -> Optional[dict]:
    """Price the streak's own market on the team's next fixture.

    A whole-line under can push, so the fair price is taken over SETTLED outcomes
    (p_win / (p_win + p_loss)) and EV credits the void back at stake.

    NO PRICE FOR A SHOT SUBJECT, AND THAT IS NOT A GAP TO FILL LATER. Everything below
    this line is corners: _real_avg reads corners_for and corners_against, live_lambda is
    the corner lambda, nb_ge prices a corner count, and the market key looked up for the
    book price is `home_over_4.5` — a corner market. Handed a shots line of 13 it would
    return a confident fair price for "13+ corners" and an EV measured against a corner
    quote, which is the precise failure the `conceded` note below describes: a plausible
    number, a wrong fair price, and an edge computed against a different market entirely.
    There is also nothing to price it with — measure_features shows shots are an INPUT to
    the corner lambda, not something this app models an outcome for, and no shots market
    is fetched. So a shots row carries its run and its record and no projection, which is
    what it can honestly carry.
    """
    if subject in STREAK_SHOT_KEYS:
        return None
    t_for = _real_avg(team, team_venue, "corners_for")
    o_against = _real_avg(opp, opp_venue, "corners_against") if opp else None
    if t_for is None or o_against is None:
        return None
    lam = live_lambda((t_for + o_against) / 2, team, team_venue, league_shots, league_blocked)
    ge, pmf, group = nb_ge, nb_pmf, team_venue
    extra = {}
    if subject == "conceded":
        # A CONCEDED STREAK IS A BET ON THE OTHER SIDE, and that is the whole difficulty
        # of this subject. "Brighton have conceded 5+ in six straight" is a fact about
        # Brighton; the slip it produces is OPPONENT 5+ TEAM CORNERS. So every part of the
        # price has to move to the opponent:
        #
        #   - the lambda is built from the opponent's attack against this team's defence,
        #     not the other way round;
        #   - the intent adjustment comes from the OPPONENT, because they are the side
        #     taking the corners;
        #   - and the market key is the opponent's venue, because `home_over_4.5` and
        #     `away_over_4.5` are two different bets and the book price is looked up by
        #     that key.
        #
        # Get any of the three wrong and the row prices the streaking team's own corners:
        # a number that is plausible, a fair price that is wrong, and an EV computed
        # against a bookmaker's price for a different market entirely.
        o_for = _real_avg(opp, opp_venue, "corners_for")
        t_against = _real_avg(team, team_venue, "corners_against")
        if o_for is None or t_against is None:
            return None
        lam = live_lambda((o_for + t_against) / 2, opp, opp_venue, league_shots, league_blocked)
        group = opp_venue
        extra = {"opp_for": round(o_for, 2), "team_conceded": round(t_against, 2)}
    if subject == "match":
        o_for = _real_avg(opp, opp_venue, "corners_for")
        t_against = _real_avg(team, team_venue, "corners_against")
        if o_for is None or t_against is None:
            return None
        lam_opp = live_lambda((o_for + t_against) / 2, opp, opp_venue, league_shots, league_blocked)
        extra = {"opp_for": round(o_for, 2), "team_conceded": round(t_against, 2),
                 "lambda_team": lam, "lambda_opp": lam_opp}
        lam = round(lam + lam_opp, 2)
        ge, pmf, group = poisson_ge, poisson_pmf, "total"
    if direction == "under":
        p_void = pmf(line, lam)
        p = max(0.0, 1.0 - ge(line, lam))          # P(X <= line - 1)
        p_loss = max(0.0, 1.0 - p - p_void)
        settled = p + p_loss
        fo = fair_odds(p / settled) if settled > 0 else None
        mkey = f"{group}_under_{line}"
        book = odds.get(mkey)
        ev = round((book * p + p_void - 1) * 100, 2) if book else None
    else:
        p, p_void = ge(line, lam), 0.0
        fo = fair_odds(p)
        mkey = f"{group}_over_{line - 0.5}"
        book = odds.get(mkey)
        ev = round((book * p - 1) * 100, 2) if book else None
    # `team_for` AND `opp_conceded` ARE THE LAMBDA'S TWO INPUTS — the attacking side's
    # rate and the defence it is meeting — and on a conceded streak the attacking side is
    # the OPPONENT. Reporting the streaking team's own attack there would print two
    # numbers that do not average to the lambda beside them, which is the kind of
    # disagreement a reader checks once and then stops trusting the whole row.
    # `attacker` names whose corners are actually being priced, so the board can label it.
    if subject == "conceded":
        t_for, o_against = extra["opp_for"], extra["team_conceded"]
    # THE RUNGS ABOVE THE RUN'S OWN LINE, which is where the value usually is.
    #
    # A run is measured at the LOWEST line it never missed, so the line it is named for
    # is the one the market has least trouble pricing — a 3+ run gets quoted at 1.27 and
    # nobody posts that. What the run does not say, and what is sitting in the same
    # numbers, is how far clear the side actually lands: measured over 683 active runs
    # and the five games BEFORE each one (so the selection cannot flatter it), a side on
    # a run clears its line by one in 61% of games and by two in 47%, and that rises with
    # how far the run's own average already sits above its line — 67% and 53% once the
    # average is three clear.
    #
    # So the rung above travels with the row, priced. Nothing here recommends it: the
    # board prints the model's chance and the book's number beside the team's own record
    # at that line, and the reader decides whether the price is worth the drop in hit
    # rate. Over only — an under ladder would mean tightening the line, which is the
    # opposite bet and not what this is about.
    ladder = None
    if direction == "over":
        ladder = []
        for up in (line + 1, line + 2):
            p_up = ge(up, lam)
            key_up = f"{group}_over_{up - 0.5}"
            book_up = odds.get(key_up)
            ladder.append({
                "line": up, "label": f"{up}+", "market_key": key_up,
                "prob": round(p_up * 100, 1), "fair_odds": fair_odds(p_up),
                "book_odds": book_up,
                "ev": round((book_up * p_up - 1) * 100, 2) if book_up else None})
    return {"team_for": round(t_for, 2), "opp_conceded": round(o_against, 2), **extra,
            "ladder": ladder,
            "attacker": "opponent" if subject == "conceded" else "team",
            "lambda": lam, "line": line, "direction": direction, "subject": subject,
            "prob": round(p * 100, 1), "void_prob": round(p_void * 100, 1),
            "fair_odds": fo, "market_key": mkey, "book_odds": book, "ev": ev,
            "tier": tier_for_ev(ev) if ev is not None else None}


async def _league_changes(teams: Optional[list] = None) -> Dict[str, dict]:
    """Promoted / relegated / new-to-league sides, keyed by team_id. See league_change.py."""
    if teams is None:
        teams = await db.teams.find({"new_to_league": True},
                                    {"_id": 0, "team_id": 1, "league_id": 1,
                                     "api_team_id": 1, "new_to_league": 1}).to_list(2000)
    lgs = await db.leagues.find({}, {"_id": 0, "league_id": 1, "name": 1, "country": 1,
                                     "tier": 1, "prev_season_team_ids": 1}).to_list(200)
    return league_change.change_map(teams, lgs)


# The team-corner lines a post actually quotes a price at.
LADDER_LINES = (5, 6)

# THE REST OF THE FIXTURE. A streak row used to carry two rungs — the streaking side's own
# 5+ and 6+ — and nothing else, so every board and every post built from one could only
# ever offer that side's corners. A game where the backed team was quiet but the match was
# frantic had no angle to offer at all, even though the total landed comfortably: the
# ladder had never been shown a total to pick from.
#
# These are the other three things a corner bet can be on the same game:
TOTAL_LADDER_LINES = (9, 10, 11, 12)    # the match total; below 9 is near-certain, above 12 a lottery
BOTH_LADDER_LINES = (4, 5)              # both teams over, which is where "4 corners each" lives


def fixture_price_ladder(team: dict, opp: Optional[dict], team_venue: str, opp_venue: str,
                         league_shots: float, league_blocked: float,
                         odds: Dict[str, float], books: Dict[str, str],
                         lam_team: Optional[float] = None) -> List[dict]:
    """Every corner angle on this fixture, tagged with what each one is about.

    FOUR SUBJECTS, and a reader has to be able to tell them apart, because "6+" means a
    different bet in each: the streaking side's own corners, the OPPONENT's corners, the
    match total, and both teams clearing a line. A rung that did not say which would be
    worded wrong by whatever posts it — and "6+ corners" attached to the wrong subject is
    not a rounding error, it is a different bet at a different price.

    THE TEAM RUNGS COME FIRST and are identical to what team_price_ladder produced, so a
    caller that takes the ladder in order sees what it always saw.

    Returns [] rather than guessing when the opponent's record is missing: three of the
    four subjects need the opponent's lambda, and inventing one would price the match
    total off a single side.
    """
    out: List[dict] = []
    if lam_team is None:
        t_for = _real_avg(team, team_venue, "corners_for")
        o_against = _real_avg(opp, opp_venue, "corners_against") if opp else None
        if t_for is None or o_against is None:
            return []
        lam_team = live_lambda((t_for + o_against) / 2, team, team_venue,
                               league_shots, league_blocked)

    def rung(subject, line, label, key, p, about):
        book = odds.get(key)
        return {"subject": subject, "line": line, "label": label, "market_key": key,
                "about": about,
                "prob": round(p * 100, 1), "fair_odds": fair_odds(p),
                "book_odds": book, "book_name": books.get(key) if book else None,
                "ev": round((book * p - 1) * 100, 2) if book else None}

    team_name = (team or {}).get("name") or ""
    opp_name = (opp or {}).get("name") or ""
    for line in LADDER_LINES:
        out.append(rung("team", line, f"{line}+", f"{team_venue}_over_{line - 0.5}",
                        nb_ge(line, lam_team), team_name))

    # The opponent's own corners, the match total and both-teams all need the other side.
    o_for = _real_avg(opp, opp_venue, "corners_for") if opp else None
    t_against = _real_avg(team, team_venue, "corners_against")
    if o_for is None or t_against is None:
        return out
    lam_opp = live_lambda((o_for + t_against) / 2, opp, opp_venue,
                          league_shots, league_blocked)

    for line in LADDER_LINES:
        out.append(rung("opponent", line, f"{line}+", f"{opp_venue}_over_{line - 0.5}",
                        nb_ge(line, lam_opp), opp_name))

    # POISSON FOR THE TOTAL, negative binomial for a side — the same split the model uses
    # everywhere else. Pricing a match total with nb_ge is the mistake that put a 13+ line
    # fifteen points out once already.
    lam_total = lam_team + lam_opp
    for line in TOTAL_LADDER_LINES:
        out.append(rung("match", line, f"{line}+", f"total_over_{line - 0.5}",
                        poisson_ge(line, lam_total), "the match"))

    pairs = markets.pair_counts(team, opp)
    for line in BOTH_LADDER_LINES:
        dep = markets.dependence(pairs, line)
        p = markets.both_over_prob(line, lam_team, lam_opp, nb_ge,
                                   (dep or {}).get("factor", 1.0))
        r = rung("both", line, f"{line}+", f"both_over_{line - 0.5}", p, "both teams")
        r["dependence"] = dep
        out.append(r)
    return out


def team_price_ladder(lam, venue: str, odds: Dict[str, float], books: Dict[str, str],
                      lines=LADDER_LINES) -> List[dict]:
    """5+ and 6+ team corners for one side of a fixture: the book's price, who quoted it,
    and the model's chance and edge at that line.

    A streak's own line is often not the line worth betting. A side that has won 4+ in
    twenty straight is a 4+ fact, but 4+ is priced at 1.10 and nobody posts that; the post
    quotes the price at 5+ or 6+ against the run. So the ladder rides with the row and the
    composer picks from it, rather than the composer guessing a market key."""
    if not lam:
        return []
    out = []
    for line in lines:
        key = f"{venue}_over_{line - 0.5}"
        p = nb_ge(line, lam)
        book = odds.get(key)
        out.append({"line": line, "label": f"{line}+", "market_key": key,
                    "prob": round(p * 100, 1), "fair_odds": fair_odds(p),
                    "book_odds": book, "book_name": books.get(key) if book else None,
                    "ev": round((book * p - 1) * 100, 2) if book else None})
    return out


@api_router.get("/streaks")
async def streaks(league_id: Optional[str] = None, side: str = "overall", window: int = 5,
                  min_hits: int = 5, threshold: Optional[int] = None, min_line: int = 3,
                  within_days: Optional[int] = None, direction: str = "over",
                  subject: str = "team", max_line: Optional[int] = None,
                  min_streak: int = MIN_STREAK_LEN,
                  playing_only: bool = True,
                  response: Response = None,
                  user: dict = Depends(get_current_user)):
    """Teams that keep landing the same side of a corner line over recent REAL games —
    e.g. 4+ team corners in 5/5 home games, or the match total under 10 in 8 of the last 10.

    direction:  over (line+) | under (below the line, exact line voids)
    subject:    team (team corners) | match (match total corners)
    min_streak: shortest run that counts as a streak (default 2 — one game is not one)"""
    # ANY OF THE THREE VENUES, not just home. See STREAK_SCREENS: caching one tab and not
    # the other two meant Away and Overall quietly took the slow path, and so did the
    # endpoint's own default, which is `overall`.
    # `within_days` NO LONGER MISSES THE CACHE, and that one argument is why the daily
    # post stopped going.
    #
    # /api/share/rows asks for exactly the canonical board except `within_days=1`, so
    # every call rebuilt the whole walk live — and that request timed out at 120 seconds
    # on 25, 26, 27 and 28 November. The parameter is NOT part of the computation: the
    # walk, the records and the projections are identical, and `within_days` is applied
    # at the very end as a filter on each row's next fixture (see _rows_within_days,
    # which is that block moved and nothing else). So the cached board answers it.
    # EVERY PRESET AND BOTH CACHED METRICS, where this used to admit 5/5 team corners
    # alone. The floor still has to match what the board was built with, which follows
    # the subject — see _screen_streaks_for.
    _want_floor = 9 if subject in ("shots", "shots_conceded") else 3
    _screen_name = (_streak_screen_name(side, window, min_hits, subject)
                    if (league_id in (None, "all") and threshold is None
                        and min_line == _want_floor and direction == "over"
                        and max_line is None and min_streak == MIN_STREAK_LEN)
                    else None)
    if _cache_ok() and _screen_name:
        rows = await _screen(_screen_name)
        # THE SAME RULE THE WALK APPLIES, on the path that serves most readers.
        #
        # These boards are prebuilt, so a rebuild picks the rule up by itself — but not
        # until the next one, and this branch answers the page's default. Dropping a row
        # whose stored `next_fixture` is null closes that window immediately, and it
        # cannot disagree with the walk: the screens are built across every league, so a
        # side with only a European tie carries that tie in the field and stays.
        if playing_only:
            rows = [r for r in rows or [] if r.get("next_fixture")]
        if within_days is not None:
            rows = _rows_within_days(rows, within_days)
        return _preview(rows, user, response)
    q = {} if not league_id or league_id == "all" else {"league_id": league_id}
    # WITHOUT `matches`, WHICH THIS PATH NEVER READS.
    #
    # A team document carries THREE match arrays and the sync builds them from one set of
    # games: `history_matches` is the last forty, `real_matches` the last twenty of those,
    # and `matches` a copy of `real_matches` (padded with synthetic games only for a side
    # with fewer than five real ones). So two thirds of the match data on a team is a
    # duplicate, and this query was pulling all of it for every team in the database.
    #
    # The streak walk reads `history_matches`; `_real_avg`, `live_lambda` and the league
    # shot maps read `real_matches`. Nothing on this path touches `matches` — `_src`, the
    # one reader that falls back to it, is not called here — so it is excluded rather than
    # whitelisted, because an exclusion cannot silently drop a field somebody adds later.
    # test_streaks_projection drives the real handler with and without it and asserts the
    # two boards are identical, so this stops being true loudly rather than quietly.
    teams = await _teams_scan(q, {"_id": 0, "matches": 0}, TEAM_SCAN_CAP)
    teams_by_id = {t["team_id"]: t for t in teams}
    ls_map = _league_shots_map(teams)
    bl_map = _league_blocked_map(teams)
    leagues = {l["league_id"]: l["name"] for l in await db.leagues.find({}, {"_id": 0}).to_list(100)}

    # EARLIEST UPCOMING FIXTURE PER TEAM — the shared helper, not a copy of it.
    #
    # This block WAS a copy, and it was the copy minus two fields: `league_id` and
    # `cross_league`, which _next_fixtures carries specifically so that a cup tie can be
    # identified as one. Losing them here is what made the readable export file an
    # Arsenal v Bayern Champions League tie under "Premier League" — the team's league,
    # because the fixture's own competition was not in the row to read — and then report
    # the Champions League as having produced no qualifying streak at all.
    #
    # Nothing else used `fixtures`, so there is no second query and nothing to keep.
    # EVERY COMPETITION, NOT THIS BOARD'S LEAGUE, and that is a fix rather than a
    # widening. Scoped to `q`, a single-league board could only see domestic games, so a
    # side whose league has finished but who have a European tie read as having nothing
    # to play — and with the gate below that would have deleted them. The all-league
    # board, which is the page's default and every cached screen, has always passed an
    # empty query here, so this makes the narrow board agree with the wide one.
    next_fx = await _next_fixtures({})
    # WHO STILL HAS A GAME. Two index-covered id lists; the walk below drops anybody
    # missing from them. Asked separately rather than taken from `next_fx` because this
    # is a yes/no question about every team, and _next_fixtures is capped — a truncation
    # there would read as "no fixture" and quietly delete rows.
    playing = await _teams_playing() if playing_only else None
    # odds entered for the relevant upcoming fixtures (for live edge %)
    fx_ids = list({v["fixture_id"] for v in next_fx.values()})
    # BOTH PRICE STORES, merged per market with a hand-typed price winning. Reading only
    # db.odds here is what left this board's EV column blank on fixtures the feed had
    # already priced, while the Value page showed an edge on the very same market.
    priced = await _odds_for_many(fx_ids)
    odds_map = {fid: row["odds"] for fid, row in priced.items()}
    # Unmarked documents predate the stamp OR came from a seeder; either way they are not
    # known to be a real bookmaker's price, and "unknown" must not read as "real".
    odds_src = {fid: row["source"] for fid, row in priced.items()}
    books_map = {fid: row.get("books") or {} for fid, row in priced.items()}
    now = datetime.now(timezone.utc)

    direction = "under" if direction == "under" else "over"
    # WHITELISTED RATHER THAN NORMALISED TO A DEFAULT. This was `"match" if subject ==
    # "match" else "team"`, which silently answered a request for any other subject with
    # the team-corner board — so a new subject reaching this line before its ladder
    # existed would have returned a full, plausible board of the WRONG measurement under
    # the right heading. An unknown subject still falls back, but the known ones pass
    # through, and adding one means adding it here.
    subject = subject if subject in STREAK_LADDERS else "team"
    cap = max_line if max_line is not None else UNDER_LINE_CAP[subject]
    # never demand more wins than the window can supply, and never drop below 1
    floor = max(1, min(int(min_streak), min_hits))

    results = []
    for t in teams:
        # THE LONGER HISTORY where the sync has stored one: the window below still takes
        # only the last few games, but the run's length and start date can now reach back
        # 40 games instead of stopping at 20. Prices still come off the last 20.
        rms = t.get("history_matches") or t.get("real_matches") or []
        if side == "home":
            history = [m for m in rms if m["home"]]
        elif side == "away":
            history = [m for m in rms if not m["home"]]
        else:
            history = list(rms)
        pool = history[-window:]
        if len(pool) < window:
            continue
        values = [streak_value(m, subject) for m in pool]
        line = int(threshold) if threshold is not None else pick_streak_line(values, direction, subject, min_hits)
        if line <= 0:
            continue
        # An under is impressive when the line is LOW, an over when it is HIGH.
        if direction == "under":
            if line > cap:
                continue
        elif line < min_line:
            continue
        legs = streak_legs(pool, line, direction, subject)
        hits = sum(1 for lg in legs if lg["result"] == WIN)
        voids = sum(1 for lg in legs if lg["result"] == VOID)
        misses = len(legs) - hits - voids
        runs = streak_runs(streak_legs(history, line, direction, subject))
        if not streak_qualifies(hits, voids, runs["current"]["length"], min_hits, floor):
            continue
        spread = streak_spread(values)
        # `total` IS THE MATCH TOTAL OF THAT GAME, and it is here so a claim about the
        # match has evidence of its own. The ladder can now quote a total, and "11+ in the
        # game" backed by this side's own corner count would be the same mismatch the post
        # format was just fixed for — a record of one thing printed under a bet on another.
        recent = [{"corners": lg["value"], "value": lg["value"], "result": lg["result"],
                   "total": (m.get("corners_for", 0) + m.get("corners_against", 0))
                            if m.get("corners_for") is not None
                            and m.get("corners_against") is not None else None,
                   "opponent": m["opponent"], "home": m["home"], "date": m["date"]}
                  for m, lg in zip(reversed(pool), reversed(legs))]
        # THE SAME GAMES WITHOUT A VERDICT ATTACHED, and reaching further back than the
        # window the run is measured over.
        #
        # `recent` above is graded: each game already carries win or loss against THIS
        # row's line, which is right for a board about this line. A card is not about
        # this line — it leads with whichever rung the price and the evidence agree on,
        # and that is often a different one. Handing it a pre-graded list would make it
        # print green for a game that cleared 3+ beside a bet on 5+.
        #
        # So the raw counts travel, and whoever draws them grades against the line they
        # are drawn beside. Ten of them rather than five, because the window is what the
        # record is measured over and ten is what you look at to see whether five was a
        # fair sample — a side that went 5/5 after 0/5 is a different proposition from
        # one that has done it ten times.
        last = history[-STREAK_LAST_GAMES:]
        last_games = [{"value": streak_value(m, subject), "opponent": m["opponent"],
                       "home": m["home"]} for m in reversed(last)]
        nf = next_fx.get(t["team_id"])
        # A SIDE WITH NOTHING LEFT TO PLAY IS NOT A BET, however long its run.
        #
        # This gate used to sit inside `within_days`, so the board's own default — the
        # timeframe chip on "All", which sends no window at all — kept every team whose
        # season had finished. On 16 December that was 20 of 233 rows: fifteen MLS sides
        # and five from the Eliteserien, all showing a live-looking run with no fixture
        # to take it into. A run nobody can back is not a result on a board whose job is
        # finding bets.
        #
        # `playing` is asked of EVERY competition, not this board's league, so a side
        # whose domestic season has ended but who have a European tie still appear — and
        # that tie is the game the run is evidence for. See `_teams_playing`.
        if playing is not None and t["team_id"] not in playing:
            continue
        if within_days is not None:
            if not nf:
                continue
            try:
                dt = datetime.fromisoformat(nf["date"].replace("Z", "+00:00"))
            except Exception:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < now or dt > now + timedelta(days=within_days):
                continue
        projection = None
        if nf:
            opp = teams_by_id.get(nf["opponent_team_id"])
            team_venue = "home" if nf["is_home"] else "away"
            opp_venue = "away" if nf["is_home"] else "home"
            projection = _streak_projection(t, opp, team_venue, opp_venue, line, direction, subject,
                                            ls_map.get(t["league_id"], REF_SHOTS),
                                            odds_map.get(nf["fixture_id"], {}),
                                            bl_map.get(t["league_id"], 0.0))
            if projection is not None:
                projection["odds_source"] = odds_src.get(nf["fixture_id"])
                # WHAT THE OPPONENT ACTUALLY SHIPS AT THIS ROW'S OWN LINE.
                #
                # `opp_conceded` beside it is an AVERAGE, and an average cannot answer the
                # question a run invites: this side has cleared 5+ six times running, but
                # how often has the defence they are about to meet allowed it? A 5.8
                # average is consistent with conceding 5+ in nine of ten and with conceding
                # it in four — those are different bets and the average cannot tell them
                # apart.
                #
                # COUNTED AT `line`, NOT AT A LADDER'S FIXED RUNGS, so the number can never
                # describe a different bet from the one the row is about. corner_counts
                # answers a fixed set of lines and a row sitting between them would have to
                # be shown the nearest, which is the mismatch gameShare already carries a
                # scar for.
                #
                # TEAM OVERS ONLY. On a conceded run the bet is the OTHER side's corners
                # and "what the opponent ships" would name the wrong defence entirely; on a
                # match total neither side's conceding is the measurement.
                if direction == "over" and subject == "team" and opp:
                    rec = verified.record_at(
                        verified.venue_games(_src(opp), opp_venue == "home"),
                        line, "conceded")
                    if rec:
                        projection["opp_record"] = rec
                if direction == "over" and subject == "team":
                    # THE WHOLE FIXTURE, not just this side's own corners. The row used to
                    # carry two rungs and a post built from it could only ever offer those
                    # two; a quiet team in a frantic game had no angle at all. The team
                    # rungs are still first and unchanged.
                    projection["ladder"] = fixture_price_ladder(
                        t, opp, team_venue, opp_venue,
                        ls_map.get(t["league_id"], REF_SHOTS),
                        bl_map.get(t["league_id"], 0.0),
                        odds_map.get(nf["fixture_id"], {}),
                        books_map.get(nf["fixture_id"], {}),
                        lam_team=projection.get("lambda"))
        results.append({
            "team_id": t["team_id"], "name": t["name"], "league_id": t["league_id"],
            "league_name": leagues.get(t["league_id"], ""),
            "tier": (LEAGUE_META.get(t["league_id"]) or {}).get("tier"),
            "side": side, "window": window,
            "direction": direction, "subject": subject,
            "min_hits": min_hits, "hits": hits, "voids": voids, "misses": misses,
            "settled": hits + misses, "line": line,
            "line_label": streak_line_label(line, direction, subject),
            "hit_rate": round(hits / (hits + misses) * 100, 1) if (hits + misses) else 0.0,
            # OVER THE COVERED GAMES, via streak_spread — summing a list that holds a
            # None for an uncovered shots game raises and takes the whole board with it.
            "avg": spread["avg"], "min_won": spread["min"], "max_won": spread["max"],
            "covered": spread["covered"],
            "streak": runs["current"], "longest": runs["longest"],
            "real_samples": t.get("real_samples", 0),
            "history_samples": t.get("history_samples") or t.get("real_samples", 0),
            "recent": recent,
            "last_games": last_games,
            "next_fixture": nf, "projection": projection,
        })
    league_change.annotate(results, league_change.change_map(
        [t for t in teams if t.get("new_to_league")],
        await db.leagues.find({}, {"_id": 0}).to_list(200)))
    # tightest under / highest over first, then the most reliable and longest runs
    if direction == "under":
        results.sort(key=lambda x: (-x["line"], x["hits"], x["streak"]["length"], -(x["avg"] or 0)), reverse=True)
    else:
        results.sort(key=lambda x: (x["line"], x["hits"], x["streak"]["length"], x["avg"] or 0), reverse=True)
    return _preview(results, user, response)


@api_router.get("/features/coverage")
async def feature_coverage(league_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    """How much of the shot-volume data actually landed, per league.

    Providers cover these unevenly (dangerous attacks especially), so before reading
    anything into these features you need to know what fraction of fixtures carry them.
    Counts are over team-sides — two per cached fixture."""
    q = {} if not league_id or league_id == "all" else {"league_id": league_id}
    docs = await db.fixture_stats.find(q, {"_id": 0}).to_list(50000)
    leagues = {l["league_id"]: l["name"] for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}
    per_league = {}
    for d in docs:
        lid = d.get("league_id", "")
        row = per_league.setdefault(lid, {"league_id": lid, "league_name": leagues.get(lid, lid),
                                          "fixtures": 0, "sides": 0, "goal_events": 0,
                                          **{f: 0 for f in SHOT_FEATURES}})
        row["fixtures"] += 1
        row["sides"] += 2
        # goal detail is per FIXTURE, not per side — one events call fills both teams
        row["goal_events"] += 2 if d.get("events_at") else 0
        for f in SHOT_FEATURES:
            row[f] += sum(1 for side in ("home", "away") if d.get(f"{side}_{f}") is not None)
    cols = list(SHOT_FEATURES) + ["goal_events"]
    for row in per_league.values():
        row["pct"] = {f: round(row[f] / row["sides"] * 100, 1) if row["sides"] else 0.0
                      for f in cols}
    totals = {"fixtures": sum(r["fixtures"] for r in per_league.values()),
              "sides": sum(r["sides"] for r in per_league.values())}
    for f in cols:
        totals[f] = sum(r[f] for r in per_league.values())
    totals["pct"] = {f: round(totals[f] / totals["sides"] * 100, 1) if totals["sides"] else 0.0
                     for f in cols}
    return {"features": cols, "totals": totals,
            "leagues": sorted(per_league.values(), key=lambda r: r["league_name"])}


@api_router.get("/leagues/{league_id}/state-splits")
async def league_state_splits(league_id: str, split: str = "overall",
                              user: dict = Depends(get_current_user)):
    """Corners won/conceded per team, grouped by half-time state and by final result.

    CAVEAT worth repeating at every call site: API-Football reports corners for the
    whole match only, so these are full-match corners in games where the team was in
    that state — not corners won while in it. A chase effect that lives in the second
    half reads diluted here. See probe_corner_halves.py."""
    teams = await db.teams.find({"league_id": league_id}, {"_id": 0}).to_list(200)
    league = await db.leagues.find_one({"league_id": league_id}, {"_id": 0}) or {}
    rows = []
    for t in teams:
        rows.append({"team_id": t["team_id"], "name": t["name"],
                     "real_samples": t.get("real_samples", 0),
                     **team_state_splits(t.get("real_matches") or [], split)})
    # league baseline: every team-game pooled, so a team's bucket has something to beat
    pooled = [m for t in teams for m in (t.get("real_matches") or [])]
    rows.sort(key=lambda r: (r["ht"]["trailing"]["won"] or 0), reverse=True)
    return {"league_id": league_id, "league_name": league.get("name", league_id),
            "split": split, "league_baseline": team_state_splits(pooled, split),
            "teams": rows}


@api_router.get("/leagues/{league_id}/matchups")
async def matchups(league_id: str, side: str = "overall", user: dict = Depends(get_current_user)):
    """Top corner-winning teams in a league (by venue) with their next fixture + opponent-concede mismatch."""
    teams = await db.teams.find({"league_id": league_id}, {"_id": 0}).to_list(200)
    teams_by_id = {t["team_id"]: t for t in teams}
    ls = _league_shots_map(teams).get(league_id, REF_SHOTS)
    lb = _league_blocked_map(teams).get(league_id, 0.0)
    next_fx = await _next_fixtures({"league_id": league_id})
    all_won = [m["corners_for"] for t in teams for m in (_src(t))]
    avg = (sum(all_won) / len(all_won)) if all_won else 5.0
    out = []
    for t in teams:
        side_for = _real_avg(t, side, "corners_for") or 0
        overall_for = _real_avg(t, "overall", "corners_for") or 0
        overall_ag = _real_avg(t, "overall", "corners_against") or 0
        nf = next_fx.get(t["team_id"])
        projection, tier = None, "none"
        if nf:
            venue = "home" if nf["is_home"] else "away"
            opp_venue = "away" if nf["is_home"] else "home"
            team_for = _real_avg(t, venue, "corners_for") or overall_for
            opp = teams_by_id.get(nf["opponent_team_id"])
            opp_conc = (_real_avg(opp, opp_venue, "corners_against") if opp else None)
            if opp_conc is not None:
                lam = live_lambda((team_for + opp_conc) / 2, t, venue, ls, lb)
                line = max(3, round(lam) - 1)
                p = nb_ge(line, lam)
                projection = {"team_for": round(team_for, 2), "opp_conceded": round(opp_conc, 2),
                              "lambda": lam, "line": line, "prob": round(p * 100, 1), "fair_odds": fair_odds(p)}
                if team_for >= avg * 1.1 and opp_conc >= avg * 1.1:
                    tier = "strong"
                elif lam >= avg * 1.08:
                    tier = "decent"
        out.append({"team_id": t["team_id"], "name": t["name"], "side": side,
                    "side_for": round(side_for, 2), "overall_for": round(overall_for, 2),
                    "overall_against": round(overall_ag, 2), "real_samples": t.get("real_samples", 0),
                    "next_fixture": nf, "projection": projection, "tier": tier})
    out.sort(key=lambda x: x["side_for"], reverse=True)
    return {"league_avg_won": round(avg, 2), "teams": out}


@api_router.get("/trends")
async def trends(league_id: Optional[str] = None, window: int = 5, metric: str = "total",
                 side: str = "overall", response: Response = None,
                 user: dict = Depends(get_current_user)):
    """Teams currently averaging MORE corners than their season baseline (hot form), by venue.

    THE SLOWEST PAGE ON THE SITE UNTIL NOW, and for the reason #277 measured rather than
    anything this function computes: its own `db.teams.find({}, {"_id": 0})` pulled the
    whole 10.7MB team collection down a 120 KB/s link on EVERY request — 98 seconds, all
    leagues, every visit. The Streaks page opens on this board, so that was the first
    thing a visitor met.

    Two changes, both already proven elsewhere in this file:
      * the warmed, version-keyed memo instead of its own query (see _browse_base). Teams
        it holds are PROJECTED, so a side with no real games brings nothing here any more
        — the same trade #277 took on the browse filters, for the same reason: a trend
        drawn from synthetic games is not a trend.
      * a cached screen for the tab's own defaults, below, so first paint is a read.
    """
    if (_cache_ok() and (league_id in (None, "all")) and window == 5
            and metric == "total" and side == "overall"):
        return _preview(await _screen("trends"), user, response)
    q = {} if not league_id or league_id == "all" else {"league_id": league_id}
    base = await _browse_base()
    teams = [t for t in base["by_id"].values()
             if not q or t.get("league_id") == q["league_id"]]
    leagues = {lid: l.get("name", "") for lid, l in base["leagues"].items()}
    next_fx = await _next_fixtures(q)
    out = []
    for t in teams:
        src = _src(t)
        if side == "home":
            pool = [m for m in src if m["home"]]
        elif side == "away":
            pool = [m for m in src if not m["home"]]
        else:
            pool = src
        if len(pool) < window + 1:
            continue
        recent = pool[-window:]

        def mean(rows, fn):
            return round(sum(fn(m) for m in rows) / len(rows), 2)

        rec_total = mean(recent, lambda m: m["corners_for"] + m["corners_against"])
        season_total = mean(pool, lambda m: m["corners_for"] + m["corners_against"])
        rec_won = mean(recent, lambda m: m["corners_for"])
        season_won = mean(pool, lambda m: m["corners_for"])
        delta = round((rec_total - season_total) if metric == "total" else (rec_won - season_won), 2)
        if delta <= 0:
            continue
        out.append({"team_id": t["team_id"], "name": t["name"], "league_id": t["league_id"],
                    "league_name": leagues.get(t["league_id"], ""), "window": window, "side": side,
                    "recent_total": rec_total, "season_total": season_total,
                    "recent_won": rec_won, "season_won": season_won,
                    "delta": delta, "real_samples": t.get("real_samples", 0),
                    # The games the recent average is made of, newest first. A "+2.4" with
                    # nothing under it is an assertion; the opponents and scorelines are
                    # what let a reader tell a genuine surge from three games against
                    # sides that ship corners to everyone.
                    "recent": [{"date": m.get("date"), "opponent": m.get("opponent"),
                                "home": m.get("home"),
                                "corners_for": m["corners_for"],
                                "corners_against": m["corners_against"],
                                "goals_for": m.get("goals_for"),
                                "goals_against": m.get("goals_against")}
                               for m in reversed(recent)],
                    "next_fixture": next_fx.get(t["team_id"])})
    out.sort(key=lambda x: x["delta"], reverse=True)
    return _preview(out, user, response)


async def _all_mismatches(within_days: Optional[int] = None, limit: int = 20):
    teams = await _teams_scan({}, WIDE_TEAM_PROJECTION, TEAM_SCAN_CAP)
    teams_by_id = {t["team_id"]: t for t in teams}
    ls_map = _league_shots_map(teams)
    bl_map = _league_blocked_map(teams)
    leagues = {l["league_id"]: l["name"] for l in await db.leagues.find({}, {"_id": 0}).to_list(100)}
    next_fx = await _next_fixtures({})
    # per-league average corners won
    league_avgs = {}
    for t in teams:
        vals = [m["corners_for"] for m in _src(t)]
        league_avgs.setdefault(t["league_id"], []).extend(vals)
    league_avgs = {k: (sum(v) / len(v) if v else 5.0) for k, v in league_avgs.items()}
    now = datetime.now(timezone.utc)
    out = []
    for t in teams:
        nf = next_fx.get(t["team_id"])
        if not nf:
            continue
        if within_days is not None:
            try:
                dt = datetime.fromisoformat(nf["date"].replace("Z", "+00:00"))
            except Exception:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < now or dt > now + timedelta(days=within_days):
                continue
        venue = "home" if nf["is_home"] else "away"
        opp_venue = "away" if nf["is_home"] else "home"
        opp = teams_by_id.get(nf["opponent_team_id"])
        team_d = _real_avg_detail(t, venue, "corners_for")
        opp_d = _real_avg_detail(opp, opp_venue, "corners_against") if opp else None
        if team_d is None or opp_d is None:
            continue
        team_for, opp_conc = team_d["avg"], opp_d["avg"]
        avg = league_avgs.get(t["league_id"], 5.0)
        if not (team_for >= avg * 1.1 and opp_conc >= avg * 1.1):
            continue
        lam = live_lambda((team_for + opp_conc) / 2, t, venue,
                          ls_map.get(t["league_id"], REF_SHOTS), bl_map.get(t["league_id"], 0.0))
        line = max(3, round(lam) - 1)
        p = nb_ge(line, lam)
        out.append({"team_id": t["team_id"], "name": t["name"], "league_id": t["league_id"],
                    "league_name": leagues.get(t["league_id"], ""),
                    "tier": (LEAGUE_META.get(t["league_id"]) or {}).get("tier"),
                    "team_for": round(team_for, 2),
                    "opp_conceded": round(opp_conc, 2), "lambda": lam, "line": line,
                    "prob": round(p * 100, 1), "fair_odds": fair_odds(p),
                    "next_fixture": nf, "real_samples": t.get("real_samples", 0),
                    # What the two headline averages are actually made of — the sample
                    # behind each, and the recent games themselves. Shipped with the row
                    # rather than fetched on expand: it is a handful of integers, and a
                    # second round trip to justify a number already on screen is a
                    # spinner where an answer should be.
                    "evidence": {
                        "team": {"avg": round(team_d["avg"], 2), "games": team_d["games"],
                                 "venue_asked": team_d["venue_asked"],
                                 "venue_used": team_d["venue_used"], "recent": team_d["recent"]},
                        "opponent": {"avg": round(opp_d["avg"], 2), "games": opp_d["games"],
                                     "venue_asked": opp_d["venue_asked"],
                                     "venue_used": opp_d["venue_used"], "recent": opp_d["recent"]},
                    }})
    out.sort(key=lambda x: x["lambda"], reverse=True)
    out = out[:limit]
    league_change.annotate(out, await _league_changes(
        [t for t in teams if t.get("new_to_league")]))
    return out


@api_router.get("/top-mismatches")
async def top_mismatches(within_days: Optional[int] = None, limit: int = 20,
                         response: Response = None,
                         user: dict = Depends(get_current_user)):
    if _cache_ok() and within_days == 7 and limit == 30:
        return _preview(await _screen("mismatches"), user, response)
    return _preview(await _all_mismatches(within_days, limit), user, response)


# ----------------------------- Perfect games -----------------------------
# Where a RUN and a MATCHUP point at the same fixture.
#
# The two screens answer different questions and were never put side by side. Streaks
# ask what a team keeps doing: this side has cleared 4+ corners in each of its last five.
# Mismatches ask who they have drawn: this side wins corners at pace and the opponent
# leaks them. Either alone is a lead. A team that appears in BOTH lists for the SAME
# upcoming fixture is a team whose habit and whose opponent agree, which is the closest
# this data gets to a reason to look hard at a game.
#
# THEY ARE NOT INDEPENDENT, and the screen has to say so rather than selling agreement
# as confirmation. Both are driven partly by the same quantity — how many corners this
# team wins — so a strong corner side will tend to show up in both lists whoever it is
# playing. What is genuinely additional is the OPPONENT half of the mismatch: their
# concession rate is measured on their games, not on the streak team's. So the honest
# reading is "a good run, against someone who leaks", not "two models concurred".
#
# The two LINES can disagree, and both are returned rather than reconciled. The streak
# line is the one history keeps clearing; the mismatch line comes off the projection for
# this specific fixture. When the projection sits above the historical line, the matchup
# is doing the work; when it sits below, the run is carrying it and the fixture is the
# weaker half. Picking one to display would hide exactly that.

@api_router.get("/perfect-games")
async def perfect_games(within_days: int = 7, limit: int = 20, min_hits: int = 4,
                        window: int = 5, side: str = "overall",
                        min_opp_leak: int = 5,
                        response: Response = None,
                        user: dict = Depends(get_current_user)):
    """Fixtures where a corner streak, a corner mismatch AND a leaky opponent all agree.

    THE THIRD LEG IS THE OPPONENT'S OWN RECORD, and it was the one missing. A run plus a
    mismatch is still two views of the SAME team: how many corners it wins. Neither says
    how often the side it is about to play actually gives them up. `min_opp_leak` is how
    many of the opponent's last ten it must have conceded the streak's line in — the
    default of five means it has to have happened at least half the time.

    THE PAGE'S OWN FILTERS ARE PREBUILT — see PERFECT_PRESETS. Only `within_days` and
    `min_hits` are on the page, so the six boards cover every request it can make; a
    caller that changes `side`, `window` or `min_opp_leak` falls through to the live path,
    which is the 235-second one.

    A COUNT RATHER THAN THE AVERAGE, because `opp_conceded` already carried the average
    and an average hides the shape: a side conceding 9, 9, 1, 1 averages the same as one
    conceding 5 every week, and only the second is a fixture worth backing.

    An opponent we cannot measure — no id, no synced games — is DROPPED rather than
    waved through. This board's whole claim is that several things agree, so a leg that
    could not be checked is not a leg.
    """
    # THE PREBUILT BOARD ANSWERS THE PAGE. `limit` is applied at the very end of this
    # function and nowhere in the computation, so a board built at the cap of 100 serves
    # any limit below it — the same reasoning that lets one streak board answer every
    # `within_days`. The three arguments the page cannot change are checked against the
    # values the screens were built with rather than assumed.
    _screen_name = (_perfect_screen_name(within_days, min_hits)
                    if (side == "overall" and window == 5 and min_opp_leak == 5)
                    else None)
    if _cache_ok() and _screen_name:
        rows = await _screen(_screen_name)
        return _preview(rows[:max(1, min(limit, 100))], user, response)
    within = max(1, min(within_days, 60))
    runs = await streaks(league_id="all", side=side, window=window, min_hits=min_hits,
                         threshold=None, min_line=3, within_days=within, direction="over",
                         subject="team", max_line=None, min_streak=MIN_STREAK_LEN, user=user)
    # Unlimited on purpose: _all_mismatches sorts by lambda and truncates, so a small
    # limit here would silently drop the pairing rather than the weakest mismatch.
    mismatches = await _all_mismatches(within_days=within, limit=10000)

    def fx_of(row):
        return ((row.get("next_fixture") or {}).get("fixture_id"))

    by_team_fixture = {(m["team_id"], fx_of(m)): m for m in mismatches if fx_of(m)}

    # Every opponent in one lookup rather than one per row.
    opp_ids = list({(r.get("next_fixture") or {}).get("opponent_team_id") for r in runs} - {None})
    opps = {t["team_id"]: t for t in
            await db.teams.find({"team_id": {"$in": opp_ids}}, {"_id": 0}).to_list(2000)} if opp_ids else {}

    out = []
    for r in runs:
        fixture_id = fx_of(r)
        if not fixture_id:
            continue                       # no next game — nothing to pair against
        m = by_team_fixture.get((r["team_id"], fixture_id))
        if not m:
            continue                       # a run, but the matchup does not agree

        # The third leg: does the side they are playing actually give these up?
        nf = r.get("next_fixture") or {}
        opp = opps.get(nf.get("opponent_team_id"))
        if not opp:
            continue                       # unmeasurable, so unverified — not a perfect game
        # They concede at the venue OPPOSITE to ours: our team at home meets them away.
        leak = opp_leak(opp, "away" if nf.get("is_home") else "home")
        hits = leak_hits_at(leak, r["line"])
        if hits is None:
            # The streak line sits off the reported ladder — measure it directly rather
            # than dropping a fixture for a reason that is ours and not the opponent's.
            pool = _venue_matches(opp, "away" if nf.get("is_home") else "home")[-LEAK_WINDOW:]
            hits = sum(1 for x in pool if x.get("corners_against", 0) >= r["line"])
            leak = {**leak, "hits": {**leak["hits"], str(r["line"]): hits}}
        if leak["games"] < min_opp_leak or hits < min_opp_leak:
            continue
        proj = r.get("projection") or {}
        out.append({
            "team_id": r["team_id"], "name": r["name"],
            "league_id": r["league_id"], "league_name": r["league_name"], "tier": r.get("tier"),
            "next_fixture": r["next_fixture"],
            "real_samples": r.get("real_samples", 0),
            # the run
            "streak": {"line": r["line"], "line_label": r["line_label"],
                       "hits": r["hits"], "settled": r["settled"], "voids": r["voids"],
                       "length": (r.get("streak") or {}).get("length", 0),
                       "avg": r["avg"], "min_won": r["min_won"], "recent": r["recent"]},
            # the matchup — opp_conceded is the half that is genuinely new information
            "mismatch": {"team_for": m["team_for"], "opp_conceded": m["opp_conceded"],
                         "lambda": m["lambda"], "line": m["line"], "prob": m["prob"],
                         "fair_odds": m["fair_odds"]},
            # How often the opponent HAS shipped them, at the ladder and at our own line.
            "opp_leak": {**leak, "at_line": hits, "line": r["line"],
                         "opponent": nf.get("opponent")},
            "projection": proj,
        })

    # Best evidence first: the longer run wins ties on the bigger projection, because a
    # high lambda off two games is a smaller thing than a high lambda off ten.
    out.sort(key=lambda x: (x["mismatch"]["lambda"], x["streak"]["length"]), reverse=True)
    return _preview(out[:max(1, min(limit, 100))], user, response)


# ----------------------------- Combined board -----------------------------
# Quick Scan, Streaks and Perfect Games read together, one row per team and fixture,
# priced at 5+ and 6+ team corners. The merge itself lives in combined.py.

#: How long one combined board stands in for the next identical request.
#:
#: WHAT THIS IS FOR, AND IT IS NOT MICRO-OPTIMISATION. `_combined_rows` runs the streak
#: computation THREE times — once per venue — with `min_hits=4`, which is not the value
#: the screen cache holds, so all three take the slow path: every team document in the
#: database, all three of its match arrays, and the whole streak walk, on the event loop
#: of a single uvicorn worker. While that runs nothing else on the site is served, and it
#: is heavy enough to drop connections outright.
#:
#: The week card calls this on EVERY load (min_boards=1, within_days keyed to the day
#: asked for — never the cached screen's parameters), so opening the card three times in
#: a minute ran it three times. Measured against production: one such request took the
#: backend out for several minutes, with 502s and dropped connections across every
#: endpoint until it finished.
#:
#: FIVE MINUTES IS CHOSEN FOR WHAT CHANGES UNDERNEATH. The boards are rebuilt by the
#: nightly sync and the prices by a job that runs four times a day, so nothing here moves
#: on a five-minute scale — but a hand-typed price should still appear while somebody is
#: looking for it, which rules out an hour.
COMBINED_TTL_SECONDS = 300

#: {params: (built_at, rows)} and one lock per params.
#:
#: THE LOCK IS NOT BELT AND BRACES. Two page loads a second apart both miss an empty
#: cache, and both then run the computation that takes the site down — the failure this
#: is here to stop, doubled. The second waits and takes the first one's answer.
_combined_cache: Dict[tuple, tuple] = {}
_combined_locks: Dict[tuple, asyncio.Lock] = {}


async def _combined_rows(within_days: int = 7, min_samples: int = combined.DEFAULT_MIN_SAMPLES,
                         min_opp_games: int = combined.DEFAULT_MIN_OPP_GAMES,
                         min_boards: int = 2, user: dict = None):
    within = max(1, min(within_days, 14))
    user = user or {}
    # `user` IS NOT PART OF THE KEY, and that is checked rather than assumed: every board
    # this gathers is fetched with no `response`, and _preview returns the rows untouched
    # when there is no response to write headers on. So the result does not depend on who
    # asked, and two members and a guest share one computation.
    key = (within, min_samples, min_opp_games, min_boards)
    lock = _combined_locks.setdefault(key, asyncio.Lock())
    async with lock:
        hit = _combined_cache.get(key)
        if hit and (time.time() - hit[0]) < COMBINED_TTL_SECONDS:
            return hit[1]
        rows = await _combined_rows_uncached(within, min_samples, min_opp_games,
                                             min_boards, user)
        _combined_cache[key] = (time.time(), rows)
        return rows


async def _combined_rows_uncached(within_days: int, min_samples: int, min_opp_games: int,
                                  min_boards: int, user: dict):
    within = within_days
    # ONE SCAN PER PROJECTION FOR THE WHOLE GATHER. The five boards below scan the team
    # collection eight times between them — _all_mismatches, streaks once per venue, and
    # perfect_games, which calls streaks and _all_mismatches again internally. Inside this
    # scope the repeats are served from the first scan; see _teams_scan.
    with _teams_scope():
        return await _combined_rows_gather(within, min_samples, min_opp_games,
                                           min_boards, user)


async def _combined_rows_gather(within: int, min_samples: int, min_opp_games: int,
                                min_boards: int, user: dict):
    # Internal calls: no `response`, so each board comes back whole rather than trimmed.
    mismatches = await _all_mismatches(within_days=within, limit=10000)
    runs = []
    for side in ("overall", "home", "away"):
        runs.extend(await streaks(league_id="all", side=side, window=5, min_hits=4,
                                  threshold=None, min_line=3, within_days=within,
                                  direction="over", subject="team", max_line=None,
                                  min_streak=MIN_STREAK_LEN, user=user))
    perfect = await perfect_games(within_days=within, limit=100, min_hits=4, window=5,
                                  side="overall", min_opp_leak=5, user=user)
    teams = await _teams_scan({}, {"_id": 0, "team_id": 1, "real_samples": 1}, TEAM_SCAN_CAP)
    teams_by_id = {t["team_id"]: t for t in teams}
    fixture_ids = list({(r.get("next_fixture") or {}).get("fixture_id")
                        for r in [*mismatches, *runs, *perfect]} - {None})
    priced = await _odds_for_many(fixture_ids)
    odds_by_fixture = {fid: row["odds"] for fid, row in priced.items()}
    rows = combined.combine_boards(mismatches, runs, perfect, teams_by_id, odds_by_fixture,
                                   prob_ge=nb_ge, min_samples=min_samples,
                                   min_opp_games=min_opp_games, min_boards=min_boards)
    # THE SAME VERDICT THE VALUE BOARD CARRIES, for the reason ev_credibility exists: the
    # bot's card, the spreadsheet and the site must not each hold their own opinion about
    # which edges to believe. This board prices its own 5+/6+ angle from a stored book
    # price, so it can surface the identical misprice the value board now demotes — and
    # unflagged it would head this board too, because the sort puts the biggest edge on
    # top of the value group.
    #
    # NO SPREAD HERE, so the note falls back to "nothing to check it against". The other
    # books' quotes are per market key on the odds document and `combine_boards` is handed
    # only the merged price map; passing the whole document through a pure merge to reach
    # them is a bigger change than the flag is worth. The band is the part that gates a
    # post, and the band only needs the EV.
    for row in rows:
        best = row.get("best")
        cred = ev_credibility((best or {}).get("ev")) if best else None
        if cred:
            best["credibility"] = cred["band"]
            best["credibility_note"] = cred["note"]
    return rows


@api_router.get("/combined")
async def combined_board(within_days: int = 7, min_samples: int = combined.DEFAULT_MIN_SAMPLES,
                         min_opp_games: int = combined.DEFAULT_MIN_OPP_GAMES,
                         min_boards: int = 2, value_only: bool = False,
                         response: Response = None,
                         user: dict = Depends(get_current_user)):
    """Teams on two or more of Quick Scan, Streaks and Perfect Games for the same fixture,
    each priced at 5+ and 6+ team corners against the stored bookmaker price."""
    if (_cache_ok() and within_days == 7 and min_samples == combined.DEFAULT_MIN_SAMPLES
            and min_opp_games == combined.DEFAULT_MIN_OPP_GAMES and min_boards == 2):
        rows = await _screen("combined")
    else:
        rows = await _combined_rows(within_days, min_samples, min_opp_games, min_boards, user)
    if value_only:
        rows = [r for r in rows if r.get("value")]
    return _preview(rows, user, response)


# ----------------------------- The week card -----------------------------
# One card per fixture, both sides at once: the line to back, the price, the run behind
# it and whether that side will be chasing. The merge is in week_card.py; this gathers.

# ONE LONDON DAY PER REQUEST, not a horizon, and that is a deliberate narrowing.
# A week of fixtures is 300-odd games, the value board caps at 100 rows, and a card is
# three or four lines tall — a whole week in one response would be truncated by the cap
# and unreadable if it were not. A day is also the unit the card is actually used in:
# you sit down on Monday and write out Tuesday.
WEEK_CARD_MAX_AHEAD = 14


def _week_card_states(home: dict, away: dict, lg: dict, match_odds: Optional[dict]):
    """A `states_for(row, group)` for week_card.build_cards, bound to one fixture.

    _game_state_for takes the headline market and reads the side off its `group`, which
    is right for a board with one line per row and wrong here: this card shows BOTH
    sides, so each one needs its own verdict whatever the headline happens to be.

    THE ROW'S OWN VERDICT IS REUSED where it fits. value_board already computed one, for
    the side its headline line is on; recomputing that side would walk the same forty
    matches a second time on every card. Only the other side is new work.
    """
    def states_for(row, group):
        theirs = row.get("game_state")
        if theirs and (row.get("best") or {}).get("group") == group:
            return theirs
        return _game_state_for({"group": group}, home, away, lg, match_odds)
    return states_for


#: How many previous priced instances of a line to carry onto a card.
WEEK_CARD_HISTORY = 5

#: How many of each team's played games the WEEK CARD looks through, as against the 40
#: /line-history reads for one team.
#:
#: THE DIFFERENCE IS SIXTY TEAMS. /line-history answers about one, so 40 games costs 40
#: odds documents. The card asks about every side of every game on a day, so the same
#: depth is up to 2,400 — and an odds document carries every market on the fixture, so
#: that is tens of megabytes pulled into one request on a single-worker instance. The
#: walk stops after WEEK_CARD_HISTORY matches, so the only thing the extra depth buys is
#: a rarer history on a team whose line is seldom priced, at a cost paid on every load.
WEEK_CARD_HISTORY_SCAN = 12


def _history_targets(card: dict) -> List[tuple]:
    """Every pick on a card that can be given a history, paired with the team to ask about.

    Each side is asked about its own team; the match line is asked about the HOME team,
    because the history is a walk back through one team's played games and a fixture
    offers two. Picked here rather than at both call sites so the answer cannot differ
    between the query and the matching.
    """
    out = []
    home_id = (card.get("home") or {}).get("team_id")
    for slot in ("home", "away"):
        side = card.get(slot) or {}
        pick, tid = side.get("pick"), side.get("team_id")
        if pick and pick.get("key") and tid:
            out.append((pick, tid))
    total = card.get("total")
    if total and total.get("key") and home_id:
        out.append((total, home_id))
    return out


async def _attach_line_history(cards: List[dict]) -> int:
    """What each card's pick did the last few times that same line was priced.

    WHY THIS IS DONE HERE AND NOT PER ROW IN THE BROWSER. /line-history answers for one
    team and one key; a day is thirty cards and sixty sides, which is sixty requests to
    draw one line of text each. This is the same join in two queries — the played games
    for every team on the card, and the stored prices for those games — and then pure
    matching.

    THE EXACT KEY, NOT A SIMILAR ONE. home_over_4.5 and away_over_4.5 are different bets
    and a team is not always at home, so each side is asked about the key ITS OWN pick is
    on. A side whose pick is a match total or a both-teams line is asked about that key,
    which is right: the question is what this line has done, not what this team has done.

    THE MATCH LINE IS ASKED ABOUT THE HOME TEAM'S GAMES, because a history has to be
    scoped to somebody and the fixture gives two candidates. That makes "Match 11+ landed
    last time at 1.83" a fact about the home side's last games, which is a narrower claim
    than it looks — see `_history_targets`, where the choice is made once.

    Mutates the picks in place and returns how many got a history, so the caller can say
    so rather than a reader having to infer it from the rows.
    """
    wanted: Dict[str, set] = {}
    for c in cards:
        for pick, tid in _history_targets(c):
            wanted.setdefault(tid, set()).add(pick["key"])
    if not wanted:
        return 0

    ids = list(wanted)
    played = await db.fixtures_played.find(
        {"$or": [{"home_team_id": {"$in": ids}}, {"away_team_id": {"$in": ids}}]},
        {"_id": 0}).to_list(PLAYED_SCAN)
    if not played:
        return 0
    played.sort(key=lambda r: str(r.get("date") or ""), reverse=True)

    # NEWEST FEW PER TEAM, not every game ever played by sixty teams. The walk stops at
    # WEEK_CARD_HISTORY matches, so the only thing a longer list buys is a bigger odds
    # query — and that query is the expensive half of this, on the one endpoint that asks
    # it for sixty teams at once. See WEEK_CARD_HISTORY_SCAN.
    by_team: Dict[str, List[dict]] = {}
    for r in played:
        for tid in (r.get("home_team_id"), r.get("away_team_id")):
            if tid in wanted and len(by_team.setdefault(tid, [])) < WEEK_CARD_HISTORY_SCAN:
                by_team[tid].append(r)

    odds = await _odds_by_fixture(
        sorted({r["fixture_id"] for rows in by_team.values() for r in rows
                if r.get("fixture_id")}))
    by_team = {tid: [{**r, "odds": odds.get(r.get("fixture_id")) or {}} for r in rows]
               for tid, rows in by_team.items()}

    done = 0
    for c in cards:
        for pick, tid in _history_targets(c):
            games = by_team.get(tid) or []
            found, hits, rest = [], 0, list(games)
            while rest and len(found) < WEEK_CARD_HISTORY:
                got = price_review.last_time(pick["key"], rest)
                if not got:
                    break
                # WHICH SIDE OF THAT GAME THIS TEAM WAS ON, the same note /line-history
                # carries: a run of home_over_4.5 results is a run of HOME games, and a
                # reader comparing it with an away fixture has to be able to see that.
                got["was_home"] = next(
                    (g.get("home_team_id") == tid for g in rest
                     if g.get("fixture_id") == got["fixture_id"]), None)
                found.append(got)
                if got["result"] == price_review.WIN:
                    hits += 1
                # Continue from AFTER the game just matched, so the same one cannot be
                # reported twice and the walk always terminates.
                at = next((i for i, g in enumerate(rest)
                           if g.get("fixture_id") == got["fixture_id"]), None)
                rest = rest[at + 1:] if at is not None else []
            if found:
                pick["history"] = {"last": found[0], "games": found,
                                   "found": len(found), "landed": hits}
                done += 1
    return done


async def _played_cards(want_day: str, league_id: Optional[str],
                        board_rows: List[dict]) -> List[dict]:
    """Cards for the games on `want_day` that have already been played.

    Same shape as an upcoming card, plus `result` and a settled pick on each side, so one
    renderer draws both and a reader does not have to learn a second layout to find out
    what happened.

    THE LADDER IS REBUILT FROM THE STORED PRICES, not remembered. The prices survive
    kick-off; the model does not freeze, so the fair price beside a result is today's
    opinion of a line that was offered then. That is the right number for "does the model
    spot these" and the wrong one for "what did the board show" — the frozen snapshots
    answer that, and /results grades them.
    """
    now = datetime.now(timezone.utc)
    try:
        anchor = datetime.fromisoformat(want_day).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return []
    # A two-day window either side, then filtered on the LONDON day: a 23:30Z kick-off in
    # summer belongs to the next day in London and a UTC-prefix match would miss it.
    q: Dict[str, object] = {"date": {"$gte": (anchor - timedelta(days=2)).isoformat(),
                                     "$lte": (anchor + timedelta(days=2)).isoformat()}}
    if league_id and league_id != "all":
        q["league_id"] = league_id
    rows = [r for r in await db.fixtures_played.find(q, {"_id": 0}).to_list(PLAYED_SCAN)
            if local_day(r.get("date")) == want_day]
    if not rows:
        return []

    odds = await _odds_by_fixture([r["fixture_id"] for r in rows if r.get("fixture_id")])
    teams, leagues_by_id = {}, {}
    ids = {t for r in rows for t in (r.get("home_team_id"), r.get("away_team_id")) if t}
    if ids:
        for t in await db.teams.find({"team_id": {"$in": list(ids)}}, {"_id": 0}) \
                               .to_list(len(ids) + 100):
            teams[t["team_id"]] = t
    lids = {r.get("league_id") for r in rows if r.get("league_id")}
    if lids:
        for lg in await db.leagues.find({"league_id": {"$in": list(lids)}},
                                        {"_id": 0}).to_list(len(lids) + 100):
            leagues_by_id[lg["league_id"]] = lg

    out = []
    for r in rows:
        fid = r.get("fixture_id")
        home, away = teams.get(r.get("home_team_id")), teams.get(r.get("away_team_id"))
        ladder = []
        if home and away:
            try:
                built = fixture_model_from(home, away,
                                           leagues_by_id.get(r.get("league_id")) or {},
                                           odds.get(fid) or {})
                ladder = [{"key": m["key"], "group": m["group"],
                           "label": f"{m['group_label']} {m['label']}", "line": m["line"],
                           "book_odds": m.get("book_odds"), "fair_odds": m.get("fair_odds"),
                           "prob": m.get("prob"), "ev": m.get("ev"), "tier": m.get("tier")}
                          for m in built["markets"]]
            except Exception as e:        # one unplayable game must not take the day down
                logger.warning(f"week card could not price played {fid}: {e}")
        row = {"fixture_id": fid, "date": r.get("date"), "round": r.get("round"),
               "league_id": r.get("league_id"),
               "league_name": (leagues_by_id.get(r.get("league_id")) or {}).get("name", ""),
               "tier": (LEAGUE_META.get(r.get("league_id")) or {}).get("tier"),
               "home_name": r.get("home_name"), "away_name": r.get("away_name"),
               "home_team_id": r.get("home_team_id"), "away_team_id": r.get("away_team_id"),
               "status": "played", "note": "", "best": None, "ladder": ladder,
               "lambda_total": None, "confidence": None,
               "result": {
                   "home_goals": r.get("home_goals"), "away_goals": r.get("away_goals"),
                   "home_corners": r.get("home_corners"),
                   "away_corners": r.get("away_corners"),
                   "total_corners": r.get("total_corners"),
                   # NOT DECORATION: a fixture whose statistics were never fetched has no
                   # corner count, and 0-0 corners is a real result. The two must not
                   # render the same way.
                   "corners_known": bool(r.get("corners_known")),
                   "finished_as": r.get("finished_as")}}
        card = week_card.build_cards([row], board_rows, None, CREDIBILITY_ORDER)[0]
        hc, ac = r.get("home_corners"), r.get("away_corners")
        out.append(week_card.settle_card(
            card, lambda key, h=hc, a=ac: price_review.settle_key(key, h, a)))
    return out


@api_router.get("/week-card")
async def week_card_board(day: Optional[str] = None, league_id: Optional[str] = None,
                          min_run: int = 0, priced_only: bool = False,
                          response: Response = None,
                          user: dict = Depends(require_member)):
    """Every game on one day, both sides, with the bet and the evidence beside it.

    MEMBERS ONLY, for the reason /value-board is: the card's content is live prices the
    model disagrees with, on games that have not kicked off. That is the product, and a
    taste of it is the best three bets on the day rather than a sample of them.

    `day` is a London calendar date (YYYY-MM-DD); omitted, it is today in London. Not a
    `within_days` horizon — see the note above WEEK_CARD_MAX_AHEAD.

    `min_run` keeps only cards where a side has a run of at least that many settled
    hits behind it. `priced_only` drops cards where neither side has a bookmaker price.

    COST: this is the expensive board. The value board walks every priced fixture and the
    merged board walks every team three times over. It is one day's worth and it is not
    cached, so it is not something to poll.
    """
    today = local_day(datetime.now(timezone.utc).isoformat())
    want_day = (day or today or "")[:10]
    try:
        ahead = (datetime.fromisoformat(want_day).date()
                 - datetime.fromisoformat(today).date()).days
    except (TypeError, ValueError):
        raise HTTPException(status_code=400,
                            detail="day must be a date, as YYYY-MM-DD")
    # A DAY THAT HAS BEEN PLAYED IS STILL A CARD, and it used to be a 400. The day you
    # most want to look at a card is the day after it: the same games, the same lines, the
    # same prices, with the corner count beside each one. Reaching back as far as the
    # played store keeps, which is the furthest a result can be shown at all.
    if ahead < -PLAYED_KEEP_DAYS:
        raise HTTPException(
            status_code=400,
            detail=f"{want_day} is further back than the {PLAYED_KEEP_DAYS} days of "
                   "results kept")
    if ahead > WEEK_CARD_MAX_AHEAD:
        raise HTTPException(
            status_code=400,
            detail=f"{want_day} is more than {WEEK_CARD_MAX_AHEAD} days ahead")

    # The value board filtered to exactly this London day, carrying every rung — priced
    # or not — because a side's line is chosen from the whole ladder and an unquoted rung
    # still has the model's fair price on it.
    rows = await value_board(within_days=None, min_ev=0.0, day=want_day,
                             league_id=league_id, limit=100, ladder=True, user=user)
    rows = [r for r in rows if r.get("status") in ("ok", "below_floor")]

    # Board membership and the run. min_boards=1, because a side on the streak board
    # alone is still a side with a run behind it — the two-board bar is what makes the
    # COMBINED board a shortlist, and this is a diary, not a shortlist.
    # ONE HORIZON FOR EVERY DAY, not one per day asked for.
    #
    # This was `max(1, ahead + 1)`, so Thursday's card and Friday's card were two
    # different `within_days` and therefore two different computations — and that
    # computation is the one that takes the site down. The rows are filtered to
    # `want_day` three lines below either way, so a wider board costs nothing and every
    # day of the card now shares a single memoised answer.
    board_rows = await _combined_rows(within_days=WEEK_CARD_MAX_AHEAD + 1, min_boards=1,
                                      user=user) if ahead >= 0 else []
    board_rows = [b for b in board_rows
                  if local_day((b.get("next_fixture") or {}).get("date")) == want_day]

    # THE GAMES WITH A RUN BUT NO PRICE, which the value board cannot see at all.
    #
    # value_board is ODDS-DRIVEN — it walks stored prices, so a fixture nobody has
    # quoted produces no row however interesting the sides are. That is right for a
    # board of live edges and wrong for a card you research FROM: the games you want to
    # look up are precisely the ones that have a run on them and no price yet. They come
    # in here with an empty ladder, so every side reads "no price yet" beside its run.
    #
    # This is a union, not a widening: a fixture with neither a price nor a side on any
    # board never appears, which is what keeps a 118-game Saturday down to a card.
    have = {r.get("fixture_id") for r in rows}
    want_ids = {(b.get("next_fixture") or {}).get("fixture_id") for b in board_rows} - have
    want_ids.discard(None)
    if want_ids:
        now = datetime.now(timezone.utc)
        for fx in await db.fixtures.find({"fixture_id": {"$in": list(want_ids)}},
                                         {"_id": 0}).to_list(len(want_ids) + 100):
            if league_id and league_id != "all" and fx.get("league_id") != league_id:
                continue
            kicked = _iso_to_dt(fx.get("date"))
            if kicked and kicked < now:
                continue
            rows.append({"fixture_id": fx["fixture_id"], "date": fx.get("date"),
                         "round": fx.get("round"), "league_id": fx.get("league_id"),
                         "league_name": "", "tier": (LEAGUE_META.get(fx.get("league_id"))
                                                     or {}).get("tier"),
                         "home_name": fx.get("home_name"), "away_name": fx.get("away_name"),
                         "home_team_id": fx.get("home_team_id"),
                         "away_team_id": fx.get("away_team_id"),
                         "status": "no_price", "note": "No price stored for this game yet.",
                         "best": None, "ladder": [], "lambda_total": None,
                         "confidence": None})

    # BOTH IN BULK, one query each. A card needs the two teams' match history for the
    # game-state verdict and the league's shot reference to judge a blunt side; asking
    # per fixture is a few hundred round trips for a day's board.
    teams, leagues_by_id = {}, {}
    ids = {t for r in rows for t in (r.get("home_team_id"), r.get("away_team_id")) if t}
    if ids:
        for t in await db.teams.find({"team_id": {"$in": list(ids)}}, {"_id": 0}) \
                               .to_list(len(ids) + 100):
            teams[t["team_id"]] = t
    lids = {r.get("league_id") for r in rows if r.get("league_id")}
    if lids:
        for lg_doc in await db.leagues.find({"league_id": {"$in": list(lids)}},
                                            {"_id": 0}).to_list(len(lids) + 100):
            leagues_by_id[lg_doc["league_id"]] = lg_doc
    # The unpriced rows came from the fixtures collection, which carries an id and not a
    # name. Filled in here so every card is labelled the same way, whichever list it
    # arrived on — an unnamed league on half the cards reads as missing data.
    for r in rows:
        if not r.get("league_name"):
            r["league_name"] = (leagues_by_id.get(r.get("league_id")) or {}).get("name", "")

    # A MODEL LADDER FOR THE UNPRICED GAMES, so a research card says what the bet is
    # rather than "no line". The model does not need a book price to work one out — it
    # needs the two sides and the league — and the fair price is the answer to "what is
    # this worth", which is the question you open the game with. Every rung comes back
    # with book_odds None, so the card prints it as the model's number and never as one
    # anybody is offering.
    for r in rows:
        if r.get("status") != "no_price":
            continue
        home = teams.get(r.get("home_team_id"))
        away = teams.get(r.get("away_team_id"))
        if not home or not away:
            continue
        try:
            model = fixture_model_from(home, away,
                                       leagues_by_id.get(r.get("league_id")) or {}, {})
        except Exception as e:                   # one unpriceable game must not take the day
            logger.warning(f"week card model failed for {r.get('fixture_id')}: {e}")
            continue
        r["ladder"] = [{"key": m["key"], "group": m["group"],
                        "label": f"{m['group_label']} {m['label']}", "line": m["line"],
                        "book_odds": None, "fair_odds": m["fair_odds"],
                        "prob": m["prob"], "ev": None, "tier": m["tier"]}
                       for m in model["markets"]]
        r["lambda_total"] = model["lambdas"]["total"]
        r["confidence"] = model["confidence"]

    # ONLY the Match Winner consensus, not the whole price document. game_state uses it
    # for one thing — how short the opponent is — and the corner prices are already on
    # the rows. _merged_prices would re-merge two collections to hand back what the
    # ladder is carrying anyway.
    fids = [r["fixture_id"] for r in rows if r.get("fixture_id")]
    match_odds = {}
    if fids:
        for d in await db.odds_feed.find({"fixture_id": {"$in": fids}},
                                         {"_id": 0, "fixture_id": 1, "match_odds": 1}) \
                                   .to_list(len(fids) + 100):
            if d.get("match_odds"):
                match_odds[d["fixture_id"]] = d["match_odds"]

    cards = []
    for row in rows:
        home = teams.get(row.get("home_team_id")) or {}
        away = teams.get(row.get("away_team_id")) or {}
        lg = leagues_by_id.get(row.get("league_id")) or {}
        states_for = _week_card_states(home, away, lg,
                                       match_odds.get(row.get("fixture_id")))
        cards.extend(week_card.build_cards([row], board_rows, states_for,
                                           CREDIBILITY_ORDER))

    # --- the games that have been played, kept with what happened ----------------------
    #
    # A card used to be a forecast that vanished at kick-off. These rows come from the
    # played store, carry the final score and the corner count, and have every pick on
    # them settled — so the same page answers "what is on" and "what did it do", and a
    # week can be read back without a second screen.
    played_cards = await _played_cards(want_day, league_id, board_rows)
    have_ids = {c.get("fixture_id") for c in cards}
    cards.extend(c for c in played_cards if c.get("fixture_id") not in have_ids)

    cards.sort(key=week_card.card_sort_key)
    total = len(cards)
    if min_run > 0:
        cards = [c for c in cards
                 if any((c[s].get("run") or {}).get("settled", 0) and
                        (c[s]["run"].get("hits") or 0) >= min_run
                        for s in ("home", "away"))]
    if priced_only:
        cards = [c for c in cards
                 if any((c[s].get("pick") or {}).get("book_odds")
                        for s in ("home", "away")) or (c.get("total") or {}).get("book_odds")]

    # THE MEMORY ON EACH PRICE. A board showing "5+ @ 1.80" and nothing else has always
    # left the first question anybody asks — did this land last time, and at what —
    # answerable only from memory, while the site held the answer all along.
    with_history = await _attach_line_history(cards)

    settled = [c for c in cards if c.get("settled")]
    out = {"day": want_day, "cards": cards, "fixtures": len(cards),
           # WHAT WAS LEFT OUT, because a short list after a filter and a quiet day look
           # identical otherwise — the same reason the fixture board reports `scanned`.
           "considered": total,
           "with_runs": sum(1 for c in cards if c["run_count"]),
           # THE DAY'S OWN SCORE, once it has been played. Counted over picks that
           # settled, not over cards: a game with a result and no priced pick is a result
           # nobody could have backed.
           "played": sum(1 for c in cards if c.get("result")),
           "picks_settled": sum(c.get("settled") or 0 for c in settled),
           "picks_landed": sum(c.get("landed") or 0 for c in settled),
           "with_history": with_history,
           "max_ahead": WEEK_CARD_MAX_AHEAD, "keep_days": PLAYED_KEEP_DAYS}
    if response is not None:
        response.headers["X-Week-Cards"] = str(len(cards))
    return out


def _venue_matches(team, venue):
    rms = (team or {}).get("real_matches") or []
    if venue == "home":
        pool = [m for m in rms if m["home"]]
    elif venue == "away":
        pool = [m for m in rms if not m["home"]]
    else:
        pool = list(rms)
    return pool or rms


# The ladder the opponent's leakiness is reported on. These are the lines a corners-over
# is actually bought at, so "conceded 5+ in 8 of 10" answers the question being asked.
LEAK_LINES = (4, 5, 6)
LEAK_WINDOW = 10


def opp_leak(team: dict, venue: str, lines=LEAK_LINES, window: int = LEAK_WINDOW) -> dict:
    """How often this side has conceded 4+/5+/6+ in its recent games on this venue.

    A COUNT, NOT AN AVERAGE, and that is the whole point. "Concedes 5.4 a game" is one
    number hiding two very different sides: one that ships 5 every week, and one that
    ships 9, 9, 1, 1. Only the first is a matchup worth backing, and only a count can
    tell them apart.

    Venue-filtered, because a side is being met at one venue and not the other.
    """
    pool = _venue_matches(team, venue)[-window:]
    n = len(pool)
    hits = {str(l): sum(1 for m in pool if m.get("corners_against", 0) >= l) for l in lines}
    return {"games": n, "hits": hits,
            "avg": round(sum(m.get("corners_against", 0) for m in pool) / n, 2) if n else None}


def leak_hits_at(leak: dict, line: int) -> Optional[int]:
    """How many of those games the opponent conceded AT LEAST `line` corners in.

    None where the ladder does not carry that line, so a caller can tell "we did not
    measure this" apart from "it never happened" — the two would otherwise both read as
    a reason to reject the fixture.
    """
    return (leak.get("hits") or {}).get(str(line))


# ----------------------------- The posted pick -----------------------------
# A pick posted to the VIP channel quotes its evidence as COUNTS on a ladder — "won 4+ in
# 10/10, 5+ in 9/10, 6+ in 7/10" — which is the same shape opp_leak already reports the
# opponent's defending in, and for the same reason: an average hides the difference
# between a side that wins 6 every week and one that wins 12, 12, 1, 1.
#
# Ten games, because that is the denominator the posts already quote, and it is long
# enough to be evidence without reaching back into a squad that has since been sold.
CARD_WINDOW = LEAK_WINDOW
# Under this many games a venue split is too thin to quote, and the ladder falls back to
# all games AND SAYS WHICH — "6+ in 4/4 at home" invites a confidence four games cannot
# carry, and silently widening the pool would publish a home record that isn't one.
CARD_MIN_VENUE = 5


def _pool_at(team: dict, venue: str, window: int) -> List[dict]:
    """Recent games at this venue, WITHOUT the silent fallback _venue_matches applies.

    That helper ends `return pool or rms`, which is right for an average and wrong here:
    the caller has to be able to tell an empty venue pool from a full one, because the
    sentence it prints names the venue.
    """
    rms = (team or {}).get("real_matches") or []
    if venue == "home":
        pool = [m for m in rms if m.get("home")]
    elif venue == "away":
        pool = [m for m in rms if not m.get("home")]
    else:
        pool = list(rms)
    return pool[-window:] if window else pool


def corner_counts(team: dict, venue: str, key: str, lines=LEAK_LINES,
                  window: int = CARD_WINDOW, min_venue: int = CARD_MIN_VENUE) -> dict:
    """How often this side hit each rung of the ladder — won or conceded, per `key`.

    ONE FUNCTION FOR BOTH SIDES OF THE BALL. "Operario won 6+ in 7/10" and "CRB conceded
    6+ in 8/10" are the same measurement pointed in opposite directions, and two copies
    of it is how the two ladders end up on different windows.

    `scope` reports which pool actually got used, so the caller can name the venue only
    when the venue is what was measured.
    """
    pool = _pool_at(team, venue, window)
    scope = venue
    if len(pool) < min_venue:
        pool = _pool_at(team, "overall", window)
        scope = "overall"
    n = len(pool)
    if not n:
        return {"games": 0, "hits": {}, "avg": None, "scope": scope}
    return {"games": n, "scope": scope,
            "hits": {str(l): sum(1 for m in pool if m.get(key, 0) >= l) for l in lines},
            "avg": round(sum(m.get(key, 0) for m in pool) / n, 2)}


def fh_rate(team: dict, venue: str, window: int = CARD_WINDOW,
            min_venue: int = CARD_MIN_VENUE) -> dict:
    """How often this side scores in the first half — the chase catalyst, as a count.

    Reads `fh_goals_for`, which the ordinary sync stores per match. Deliberately NOT
    goal_profile, whose keys only exist on matches the goal backfill has reached: a card
    that silently reported 0/0 on an unbackfilled league would read as a side that never
    scores early, which is a different claim from "not measured".
    """
    pool = _pool_at(team, venue, window)
    scope = venue
    if len(pool) < min_venue:
        pool = _pool_at(team, "overall", window)
        scope = "overall"
    covered = [m for m in pool if m.get("fh_goals_for") is not None]
    if not covered:
        return {"games": 0, "hits": 0, "scope": scope}
    return {"games": len(covered), "scope": scope,
            "hits": sum(1 for m in covered if m["fh_goals_for"] >= 1)}


def fixture_card(home: dict, away: dict, home_name: str, away_name: str) -> dict:
    """The evidence a posted pick quotes, for whichever side turns out to be the pick.

    Both sides are computed because the pick is chosen after this is built — the page
    does not know which line gets posted until someone picks one, and a second round
    trip to fetch the other half would be a round trip to say something already loaded.

    Each side carries its own ladder and its OPPONENT's, at the venue that opponent is
    playing: the side backed for corners is met by a defence playing home or away, and
    which one it is changes the number.
    """
    out = {}
    for team, name, venue, opp, opp_name, opp_venue in (
            (home, home_name, "home", away, away_name, "away"),
            (away, away_name, "away", home, home_name, "home")):
        out[venue] = {
            "team": name, "venue": venue, "opponent": opp_name,
            "won": corner_counts(team, venue, "corners_for"),
            "opp_conceded": corner_counts(opp, opp_venue, "corners_against"),
            "opp_fh": fh_rate(opp, opp_venue),
        }
    return out


async def _chase_board(within_days: int = 7, limit: int = 25, league_id: Optional[str] = None):
    """Weekly shortlist of the best team-corner chase spots, ranked by a composite of:
    corner dominance (team corners won + opponent corners conceded), a CHASE CATALYST
    (opponent scores a first-half goal → our team likely trails and chases), and CONSISTENCY
    (how reliably the team hits the line on this venue). No book odds needed."""
    q = {} if not league_id or league_id == "all" else {"league_id": league_id}
    # Same scan as _all_mismatches asks for, so inside a scope the two share one — see
    # _teams_scan. /api/share/rows runs both in the same request.
    teams = await _teams_scan(q, WIDE_TEAM_PROJECTION, TEAM_SCAN_CAP)
    teams_by_id = {t["team_id"]: t for t in teams}
    ls_map = _league_shots_map(teams)
    bl_map = _league_blocked_map(teams)
    leagues = {l["league_id"]: l["name"] for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}
    next_fx = await _next_fixtures(q)
    league_avgs = {}
    for t in teams:
        league_avgs.setdefault(t["league_id"], []).extend(m["corners_for"] for m in _src(t))
    league_avgs = {k: (sum(v) / len(v) if v else 5.0) for k, v in league_avgs.items()}
    fx_ids = list({v["fixture_id"] for v in next_fx.values()})
    # Both stores, as in streaks above — perfect_games builds on these rows, so a price
    # missing here is a missing EV on the board the owner actually picks from.
    odds_map = {fid: row["odds"] for fid, row in (await _odds_for_many(fx_ids)).items()}
    now = datetime.now(timezone.utc)
    out = []
    for t in teams:
        nf = next_fx.get(t["team_id"])
        if not nf:
            continue
        try:
            dt = datetime.fromisoformat(nf["date"].replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < now or dt > now + timedelta(days=within_days):
            continue
        venue = "home" if nf["is_home"] else "away"
        opp_venue = "away" if nf["is_home"] else "home"
        pool = _venue_matches(t, venue)
        if len(pool) < 4:
            continue
        team_for = sum(m["corners_for"] for m in pool) / len(pool)
        opp = teams_by_id.get(nf["opponent_team_id"])
        opp_pool = _venue_matches(opp, opp_venue) if opp else []
        if len(opp_pool) < 4:
            continue
        opp_conc = sum(m["corners_against"] for m in opp_pool) / len(opp_pool)
        opp_fh = sum(1 for m in opp_pool if m.get("fh_goals_for", 0) >= 1) / len(opp_pool)
        lam = live_lambda((team_for + opp_conc) / 2, t, venue,
                          ls_map.get(t["league_id"], REF_SHOTS), bl_map.get(t["league_id"], 0.0))
        line = max(3, round(lam) - 1)
        last5 = pool[-5:]
        hit = sum(1 for m in last5 if m["corners_for"] >= line)
        consistency = hit / len(last5)
        p = nb_ge(line, lam)
        avg = league_avgs.get(t["league_id"], 5.0)
        corner_edge = round(lam / avg, 2) if avg else 1.0
        # MEASURED AND FOUND NOT TO RANK. measure_chase_board.py replays this board
        # walk-forward and scores each ordering by residual (actual hit rate minus the
        # model's own probability) — i.e. does the order find spots the model UNDERRATES:
        #     chase_score  +0.02      lambda_only  +0.01
        #     no_opp_fh    +0.03      RANDOM       flat  <- control passed
        # All four are the same number. The control coming out flat is what makes that
        # trustworthy: the harness is not manufacturing gradients. So this ordering
        # carries no information the model did not already have, and no_opp_fh scoring
        # highest is noise, NOT evidence that dropping the term helped.
        #
        # The opponent first-half term is gone anyway — five tests have now failed to
        # find any effect from it, and keeping a falsified hypothesis in production code
        # meant the board displayed "opp scores 1H 62%" as though it were a reason.
        # `opp_fh_rate` is still returned as CONTEXT; it just no longer moves the order.
        #
        # This is simplification, not improvement. Ordering is still descriptive: use the
        # board as a filter (spots that clear the line reliably), not as a ranking.
        chase_score = round(lam * (0.6 + 0.4 * consistency), 3)
        mkey = f"{venue}_over_{line - 0.5}"
        book = odds_map.get(nf["fixture_id"], {}).get(mkey)
        ev = round((book * p - 1) * 100, 2) if book else None
        out.append({
            "team_id": t["team_id"], "name": t["name"], "league_id": t["league_id"],
            "league_name": leagues.get(t["league_id"], ""),
            "team_for": round(team_for, 2), "opp_conceded": round(opp_conc, 2),
            "opp_fh_rate": round(opp_fh * 100), "lambda": lam, "line": line,
            "consistency": hit, "consistency_of": len(last5),
            "prob": round(p * 100, 1), "fair_odds": fair_odds(p),
            "book_odds": book, "ev": ev, "tier": tier_for_ev(ev) if ev is not None else None,
            "market_key": mkey, "corner_edge": corner_edge, "chase_score": chase_score,
            "real_samples": t.get("real_samples", 0), "next_fixture": nf,
        })
    out.sort(key=lambda x: x["chase_score"], reverse=True)
    return out[:limit]


@api_router.get("/chase-board")
async def chase_board(within_days: int = 7, limit: int = 25, league_id: Optional[str] = None,
                      response: Response = None,
                      user: dict = Depends(get_current_user)):
    if _cache_ok() and within_days == 7 and limit == 25 and league_id in (None, "all"):
        cached = await _screen("chase")
        # This one answers with a dict, so the list inside it is what gets trimmed — and
        # `count` keeps reporting the FULL number, which is exactly what the preview
        # wants to tell the reader.
        return {**cached, "board": _preview(cached.get("board", []), user, response)}
    board = await _chase_board(within_days, min(max(limit, 1), 100), league_id)
    return {"within_days": within_days, "count": len(board),
            "board": _preview(board, user, response)}


# ----------------------------- Fixture board (home page) -----------------------------
# Every other board on this site is TEAM-first: a row is a team, and the fixture rides
# along as `next_fixture`. That is the wrong shape for "what should I look at tonight",
# where the unit is the match. This one is fixture-first.
#
# HOW A FIXTURE IS RANKED, stated plainly because it matters:
#   - It must carry at least one live ANGLE (a chase spot or a streak). A big projected
#     total with nothing to bet on is not a pick, it is trivia.
#   - Those angles are then ordered by CORNER EDGE: the model's projected match total
#     divided by that league's actual average match total. Both halves are production
#     numbers — the projection is `expected_lambdas`, the same call the fixture page and
#     every price uses — so this ranks by model conviction, not by a new invented score.
#
# What it is NOT: a measured edge. Nothing here has been through the backtester as a
# ranking, so treat the order as triage — which matches to open first — and take the
# actual bet from the angle, which has been priced. `corner_edge` is also correlated
# with the chase board by construction (both are driven by the same lambda), so the
# angle count is corroboration, not independent confirmation.

FIXTURE_BOARD_PER_DAY = 5          # how many a day may show, IF they earn it
FIXTURE_BOARD_ANGLES = 6           # angles listed per fixture before it stops being readable

# The bar below is ABSOLUTE, and that is the whole point. `per_day` is a ceiling, not a
# quota: a quiet Tuesday with one fixture shows that fixture only if it would also have
# made a Saturday of ten. Ranking alone cannot do this — sort-and-take-N always promotes
# something, so the only game on gets crowned by default.
BOARD_MIN_GAMES = 6                # real matches behind EACH side before its numbers mean anything
# BOARD_MIN_RUN lives above fixture_streaks now — see the note there.
BOARD_MIN_CONSISTENCY = 0.8        # a chase spot must have hit 4 of its last 5
BOARD_MIN_EDGE = 1.0               # the model must expect an at-or-above-par corner game
# A mismatch is judged on SAMPLE, not on a run. It is a lambda comparison — a side that
# wins corners against a defence that concedes them — with no hit rate behind it at all,
# so the only thing that can make it solid is how many real games the two averages rest
# on. Same bar the Best Bets card already uses, so the two screens cannot disagree.
BOARD_MIN_MISMATCH_GAMES = 6
# A streak is judged on its run, and now also on how much history that run sits inside.
# Five of five from a side with exactly five games on file is not a run within a season —
# it IS the season, and the board was presenting the two identically. Same bar as the
# mismatch above, and as the fixture's own context hurdle, so one number means one thing.
BOARD_MIN_STREAK_GAMES = 6

# WHICH STREAK SCANS THE BOARD RUNS, as a table rather than a literal in the loop.
#
# It was four grids at a fixed 5 of 5. That is one shape of claim, and it made every
# streak on the board look alike: a side that had cleared its line in five straight and a
# side that had cleared it in nine of ten arrived as the same chip, and the second is much
# the stronger thing to know.
#
#   window 5, 4 hits   the short read — recent form, and it tolerates one miss, because a
#                      run that survived a blip is still a run and 5 of 5 was refusing to
#                      show it at all
#   window 10, 9 hits  the long read — only a side with ten games on file can produce one,
#                      so it carries its own sample requirement
#
# Both windows on the same grid is not double counting: dedupe_angles keeps ONE angle per
# team per quantity, ranked, so a side appearing in both shows whichever is the better
# claim and the other is dropped.
#
# MATCH TOTALS ARE NOT RUN AT TEN. Each row here is a full pass over every team, and the
# long window earns its cost on the two grids anyone bets — a team's own corners. Adding
# the other two would be two more scans for the rarest chips on the board.
STREAK_GRIDS = (
    # direction, subject, min_line, window, min_hits
    ("over", "team", 3, 5, 4),
    ("under", "team", 3, 5, 4),
    ("over", "match", 7, 5, 4),
    ("under", "match", 3, 5, 4),
    ("over", "team", 3, 10, 9),
    ("under", "team", 3, 10, 9),
)
# How far ahead the board may look. Was 14 while the UI offered a "Month" tab, so
# selecting Month silently returned a fortnight — no error, just fewer days than asked.
BOARD_MAX_DAYS = 30
# Both sides of a mismatch must be this far clear of what the league itself averages.
# Same 1.1 the mismatch screen uses, so the two cannot disagree about what qualifies.
MISMATCH_EDGE = 1.1


def mismatch_angle(team: dict, opp: dict, venue: str, league_for_avg: float,
                   league_shots: float, league_blocked: float) -> Optional[dict]:
    """A corners-winning side drawn against a defence that concedes them, for ONE fixture.

    Computed per fixture, and that is the point. Mismatches used to be borrowed from
    _all_mismatches, which reads _next_fixtures — a map holding only each team's FIRST
    upcoming game. So a mismatch could only ever attach to a team's very next match, and
    widening the board's window produced no extra ones at all: the fixtures appeared, and
    every one of them arrived with no mismatch attached. Looking a month ahead to find a
    strong side drawn against a leaky defence was impossible by construction.

    Doing the comparison here instead means it works at any horizon, for both sides of
    every fixture in the window.
    """
    opp_venue = "away" if venue == "home" else "home"
    team_for = _real_avg(team, venue, "corners_for")
    opp_conc = _real_avg(opp, opp_venue, "corners_against")
    if team_for is None or opp_conc is None:
        return None
    if not (team_for >= league_for_avg * MISMATCH_EDGE
            and opp_conc >= league_for_avg * MISMATCH_EDGE):
        return None
    lam = live_lambda((team_for + opp_conc) / 2, team, venue, league_shots, league_blocked)
    line = max(3, round(lam) - 1)
    p = nb_ge(line, lam)
    return {
        "kind": "mismatch", "team": team["name"], "label": f"{line}+ corners",
        "detail": f"wins {round(team_for, 2)}/g vs a defence conceding {round(opp_conc, 2)}/g"
                  f" · λ {lam} · {team.get('real_samples', 0)} games",
        "line": line, "hits": 0, "streak_len": 0,
        "team_for": round(team_for, 2), "opp_conceded": round(opp_conc, 2),
        "real_samples": team.get("real_samples", 0),
        "prob": round(p * 100, 1), "fair_odds": fair_odds(p), "ev": None,
    }


def _angle_rank(a: dict) -> tuple:
    """Best angle first: strong ones above weak, then longest live run, most hits,
    tighter line."""
    return (1 if a.get("strong") else 0, a.get("streak_len") or 0,
            a.get("hits") or 0, -(a.get("line") or 0))


def angle_is_strong(a: dict, min_run: int = BOARD_MIN_RUN,
                    min_consistency: float = BOARD_MIN_CONSISTENCY) -> bool:
    """Is this angle evidence, or just a row that cleared a minimum?

    A chase spot is judged on how reliably the team has actually hit the line — the
    game-state catalyst (opponent scoring first-half goals) is what put it on the chase
    board, but reliability is what makes it worth acting on. A streak is judged on the
    run that is ALIVE, not on the window's hit count, because a 4/5 whose most recent
    game was the miss is a broken streak wearing a good record."""
    if a.get("kind") == "chase":
        return (a.get("consistency_rate") or 0.0) >= min_consistency
    # A mismatch has no run and no hit rate to judge — see BOARD_MIN_MISMATCH_GAMES.
    if a.get("kind") == "mismatch":
        return (a.get("real_samples") or 0) >= BOARD_MIN_MISMATCH_GAMES
    # A RUN, AND ENOUGH SEASON FOR IT TO BE A RUN WITHIN. Three straight out of a side's
    # only four games on file is the whole record pointed at itself; the same three inside
    # a dozen games is form. `games` is absent on angles built before this was recorded,
    # and those are treated as passing rather than retroactively demoted — the bar applies
    # to what the board computes now, not to a field that did not exist.
    if (a.get("games") is not None) and a["games"] < BOARD_MIN_STREAK_GAMES:
        return False
    return (a.get("streak_len") or 0) >= min_run


# Explicit membership, not a suffix test: "mismatch" ENDS WITH "match", so
# endswith("match") files every mismatch as a match-total angle. That put a team's streak
# and its mismatch into different buckets, so they stopped deduping against each other.
MATCH_TOTAL_KINDS = frozenset({"over_match", "under_match"})


def angle_subject(kind) -> str:
    """Which quantity the angle is about: that team's own corners, or the match total."""
    return "match" if kind in MATCH_TOTAL_KINDS else "team"


def dedupe_angles(angles: List[dict]) -> List[dict]:
    """One angle per team per quantity — the best one.

    A fixture could show "Barnet 4+ corners" AND "Barnet under 6 corners" at the same
    time. Both are true: it is a side that reliably lands on four or five. But as two
    chips side by side it reads as the board recommending opposite bets on one team, which
    tells a reader nothing to back — and colouring them differently only made the
    contradiction easier to see, not easier to act on.

    So the row now carries at most one angle per (team, quantity). A fixture tops out at
    four chips — each side's own corners, and each side's read on the match total —
    instead of six that argue with each other.

    Which one survives is _angle_rank's existing order: strong before weak, then the
    longest live run, then most hits, then the tighter line. That means a real 12-game run
    beats a bracketing under, and a streak beats the mismatch that merely agrees with it —
    a mismatch is two averages pointed at each other with no hit rate behind it.

    Deliberately NOT collapsed: the two SIDES of a fixture. An over from one team's history
    and an under from the other's are different subjects, and that is the case the colours
    exist to keep legible.
    """
    best: Dict[tuple, dict] = {}
    for a in angles:
        key = (a.get("team"), angle_subject(a.get("kind")))
        if key not in best or _angle_rank(a) > _angle_rank(best[key]):
            best[key] = a
    # preserve input order; the caller sorts afterwards
    keep = {id(a) for a in best.values()}
    return [a for a in angles if id(a) in keep]


# What to tell the reader about why this fixture is on the board at all. Every fixture
# shown has cleared the EVIDENCE hurdle, so one of its angles is always the reason — this
# just names it, in words, instead of leaving the reader to infer it from six chips.
def board_reason(a: Optional[dict]) -> Optional[str]:
    if not a:
        return None
    team, line = a.get("team", "?"), a.get("line")
    kind = a.get("kind")
    if kind == "chase":
        pct = round((a.get("consistency_rate") or 0) * 100)
        return f"{team} has hit {line}+ in {pct}% of its recent games, and the opponent concedes first-half goals"
    if kind == "mismatch":
        return (f"{team} wins {a.get('team_for')} corners a game against a defence conceding "
                f"{a.get('opp_conceded')}, over {a.get('real_samples')} games")
    run, direction = a.get("streak_len") or 0, "over" if str(kind).startswith("over") else "under"
    what = "match total" if angle_subject(kind) == "match" else "team corners"
    side = "above" if direction == "over" else "below"
    return f"{team} has stayed {side} this {what} line {run} games running"


def fixture_qualifies(row: dict, min_games: int = BOARD_MIN_GAMES,
                      min_edge: float = BOARD_MIN_EDGE) -> bool:
    """Three hurdles, all absolute — nothing here depends on the rest of the day's card.

      CONTEXT    both sides have enough real matches for their averages to mean anything
      PROJECTION the model expects an at-or-above-par corner game for that league
      EVIDENCE   at least one angle that is actually strong, not merely present
    """
    if min(row.get("home_games", 0), row.get("away_games", 0)) < min_games:
        return False
    if (row.get("corner_edge") or 0) < min_edge:
        return False
    return any(a.get("strong") for a in row.get("angles") or [])


def fixture_rank(row: dict) -> tuple:
    """Which fixture is more worth looking at. A STATED rule, not a measured one.

    It was `(corner_edge, angle_count)`, which made the projection everything and the
    number of angles a tiebreak that almost never broke a tie — two sides both carrying
    live runs into a game lost to a fixture projecting 0.01 higher and holding one.

    A game where several things line up is a game with more to work out, and more ways to
    be right about it: two teams on runs, or a run and a mismatch, is a different prospect
    from one angle beside a big lambda. So the count of STRONG angles leads, and the
    projection orders within it.

    STRONG ONES ONLY. Counting every angle would reward a fixture for accumulating weak
    ones, which is the opposite of the intent — four chips that each failed the evidence
    bar is not four reasons.

    THIS IS NOT A CLAIM THAT MULTI-ANGLE FIXTURES WIN MORE, and it has not been measured.
    It is a claim about where attention is best spent, which is what this board is for.
    Anyone minded to turn it into the other thing should read DAILY_PICK_RULE first, where
    four candidate rankings were replayed walk-forward and every one came out flat.
    """
    return (row.get("strong_angles") or 0, row.get("corner_edge") or 0,
            row.get("angle_count") or 0)


def board_days(rows: List[dict], per_day: int) -> List[dict]:
    """Group scored fixtures by kickoff day, keep the best `per_day` of each, and read
    each day back in KICKOFF order rather than in score order.

    The cap is the whole point of this board, so it is pure and tested: dropping the
    wrong fixture is silent — you would just never see the game you wanted."""
    by_day: Dict[str, List[dict]] = defaultdict(list)
    for r in rows:
        by_day[(r.get("date") or "")[:10]].append(r)
    out = []
    for day in sorted(k for k in by_day if k):
        ranked = sorted(by_day[day], key=fixture_rank, reverse=True)
        picked = sorted(ranked[:per_day], key=lambda r: r.get("date") or "")
        out.append({"day": day, "considered": len(by_day[day]), "fixtures": picked})
    return out


async def _fixture_projections(days: int = 7, league_id: Optional[str] = None) -> Dict[str, dict]:
    """Every upcoming fixture with the model's projection on it, keyed by fixture id.

    SPLIT OUT OF `_fixture_board` RATHER THAN WRITTEN BESIDE IT. The board computes this
    for every game in the window and then throws most of it away — a fixture with no
    strong angle is dropped, and the whole bottom of the distribution with it. That is
    right for "what should I look at tonight" and wrong for "which of these games projects
    highest", which needs the games that did not qualify, including the quiet ones.

    A second implementation would be a second `expected_lambdas` call site to keep in step,
    and the number it produced would eventually disagree with the board's on the same
    fixture. So there is one, and both callers use it.

    NO FILTERING AT ALL beyond the date window: the caller decides what to keep. The
    mismatch angles are built here because they are per-fixture and cheap; the chase and
    streak angles are the board's own and stay there."""
    days = max(1, min(int(days), BOARD_MAX_DAYS))
    lid = league_id or "all"
    q = {} if lid == "all" else {"league_id": lid}

    # EVERY TEAM, WHATEVER LEAGUE WAS ASKED FOR — only the FIXTURES are filtered.
    #
    # A cup fixture's sides live in their domestic leagues, so filtering teams by the
    # requested id has two failure modes and both are silent. Asked for the cup, this map
    # would be empty and every one of its fixtures would fall out at the `if not home or
    # not away` guard below — a board that renders perfectly and shows nothing. Asked for
    # "all", the per-league averages built underneath have to cover both sides' leagues
    # anyway, which is the same requirement arriving from the other direction.
    teams = await _teams_scan({}, WIDE_TEAM_PROJECTION, TEAM_SCAN_CAP)
    teams_by_id = {t["team_id"]: t for t in teams}
    leagues = {l["league_id"]: l for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}
    # what a normal match in this league actually produces, to judge the projection against
    league_totals = defaultdict(list)
    league_for = defaultdict(list)
    for t in teams:
        for m in _src(t):
            league_totals[t["league_id"]].append(m["corners_for"] + m["corners_against"])
            league_for[t["league_id"]].append(m["corners_for"])
    league_avg = {k: (sum(v) / len(v) if v else 10.0) for k, v in league_totals.items()}
    # corners WON per team-game — what a mismatch is measured against, and a different
    # number from the match total above
    league_for_avg = {k: (sum(v) / len(v) if v else 5.0) for k, v in league_for.items()}
    # same shots/blocked source the mismatch screen uses, so a mismatch shown on the board
    # carries the same lambda it carries on Quick Scan
    ls_map = _league_shots_map(teams)
    bl_map = _league_blocked_map(teams)

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=days)
    fixtures = await db.fixtures.find(q, {"_id": 0}).to_list(5000)

    rows: Dict[str, dict] = {}
    for fx in fixtures:
        try:
            dt = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < now or dt > horizon:
            continue
        home, away = teams_by_id.get(fx["home_team_id"]), teams_by_id.get(fx["away_team_id"])
        if not home or not away:
            continue
        # EVERY LEAGUE REFERENCE BELOW KEYS OFF A TEAM, NOT OFF THE FIXTURE.
        #
        # They were identical for as long as both sides shared a league, which was every
        # fixture in the database until cups arrived. A cup's own league document holds no
        # averages at all — it has no teams to compute them from — so keying off the
        # fixture would hand `expected_lambdas` REF_SHOTS for both sides and hand the edge
        # calculation the hardcoded 10.0 below, producing a confident number with nothing
        # measured behind it. See cups.py.
        hl, al = home["league_id"], away["league_id"]
        lgh, lga = leagues.get(hl, {}), leagues.get(al, {})
        lam = expected_lambdas(home, away,
                               lgh.get("avg_shots") or REF_SHOTS,
                               lgh.get("avg_blocked") or 0.0,
                               lga.get("avg_shots") or REF_SHOTS,
                               lga.get("avg_blocked") or 0.0)
        # The yardstick for "is this game busy?". A tie between two leagues belongs to
        # neither, so it is judged against the midpoint — which IS the single league's
        # own average whenever the two sides share one. See cups.blend.
        avg = cups.blend(league_avg.get(hl), league_avg.get(al), 10.0)
        lg = leagues.get(fx["league_id"], {})
        crossed = cups.cross_league(home, away)
        rows[fx["fixture_id"]] = {
            "fixture_id": fx["fixture_id"], "date": fx["date"], "round": fx.get("round"),
            "league_id": fx["league_id"], "league_name": lg.get("name", fx["league_id"]),
            "home": fx["home_name"], "away": fx["away_name"],
            "lambda_home": lam["home"], "lambda_away": lam["away"], "lambda_total": lam["total"],
            "league_avg_total": round(avg, 2),
            "corner_edge": round(lam["total"] / avg, 3) if avg else 1.0,
            # sample behind each side — the CONTEXT hurdle, and shown so a thin row is
            # visibly thin rather than quietly thin
            "home_games": len(_src(home)), "away_games": len(_src(away)),
            # WHAT THE ROW IS, carried so the page can say it rather than a reader having
            # to infer it from the competition name. `cross_league` is false for an
            # all-English tie in Europe: the caveat is about two records earned against
            # different opposition, not about the badge on the fixture.
            "is_cup": cups.is_cup(fx["league_id"]),
            "cross_league": crossed,
            "home_league_name": (leagues.get(hl) or {}).get("name", hl),
            "away_league_name": (leagues.get(al) or {}).get("name", al),
            "transfer_note": cups.transfer_note(home, away),
            "angles": [],
        }
        # Both sides, every fixture in the window — see mismatch_angle for why this is
        # done here rather than borrowed from the next-fixture list.
        #
        # THE BAR IS BLENDED, THE LAMBDA IS NOT. Whether a side wins unusually many corners
        # is a question about the tie, so it is asked against both leagues' midpoint; the
        # shot references feeding that side's lambda are about the TEAM, so they come from
        # its own league. Using the midpoint for both would judge Bayern's shot volume
        # partly against the Premier League, which measures the competitions, not the team.
        _bar = cups.blend(league_for_avg.get(hl), league_for_avg.get(al), 5.0)
        for _t, _o, _v in ((home, away, "home"), (away, home, "away")):
            _tl = _t["league_id"]
            _mm = mismatch_angle(_t, _o, _v, _bar,
                                 ls_map.get(_tl, REF_SHOTS),
                                 bl_map.get(_tl, 0.0))
            if _mm:
                if crossed:
                    _mm["cross_league"] = True
                rows[fx["fixture_id"]]["angles"].append(_mm)
    return rows


async def _fixture_board(days: int = 7, per_day: int = FIXTURE_BOARD_PER_DAY,
                         league_id: Optional[str] = None, user: dict = None,
                         min_games: int = BOARD_MIN_GAMES, min_run: int = BOARD_MIN_RUN,
                         min_edge: float = BOARD_MIN_EDGE) -> dict:
    per_day = max(1, min(int(per_day), 20))
    days = max(1, min(int(days), BOARD_MAX_DAYS))
    min_games = max(0, min(int(min_games), 30))
    min_run = max(1, min(int(min_run), 20))
    min_edge = max(0.0, min(float(min_edge), 3.0))
    lid = league_id or "all"

    rows = await _fixture_projections(days, league_id)
    if not rows:
        return {"days": [], "per_day": per_day, "within_days": days, "fixtures": 0}

    def add(fid, angle):
        row = rows.get(fid)
        if row is not None:
            row["angles"].append(angle)

    # A CUP HAS NO TEAMS, so a streak or chase scan filtered by its id returns nothing and
    # the board comes back with fixtures and not one angle on them — which reads as "no
    # streaks are running into these games" rather than as "this filter cannot work".
    # Scanning everywhere costs nothing here: `add` only keeps an angle whose fixture is
    # already on this board, so the widening is self-limiting.
    angle_lid = "all" if cups.is_cup(lid) else lid

    for c in await _chase_board(within_days=days, limit=500, league_id=angle_lid):
        nf = c.get("next_fixture") or {}
        rate = (c["consistency"] / c["consistency_of"]) if c.get("consistency_of") else 0.0
        add(nf.get("fixture_id"), {
            "kind": "chase", "team": c["name"], "label": f"{c['line']}+ corners",
            "detail": f"λ {c['lambda']} · hit {c['consistency']}/{c['consistency_of']}"
                      f" · opp scores 1H {c['opp_fh_rate']}%",
            "line": c["line"], "hits": c["consistency"], "streak_len": 0,
            "consistency_rate": round(rate, 3), "opp_fh_rate": c["opp_fh_rate"],
            "prob": c["prob"], "fair_odds": c["fair_odds"], "ev": c.get("ev")})

    for direction, subject, min_line, window, min_hits in STREAK_GRIDS:
        for s in await streaks(league_id=angle_lid, side="overall", window=window,
                               min_hits=min_hits,
                               threshold=None, min_line=min_line, within_days=days,
                               direction=direction, subject=subject, user=user):
            nf = s.get("next_fixture") or {}
            run = (s.get("streak") or {}).get("length") or 0
            what = "match total" if subject == "match" else "corners"
            settled = s["settled"] or s["window"]
            add(nf.get("fixture_id"), {
                "kind": f"{direction}_{subject}", "team": s["name"],
                "label": f"{s['line_label']} {what}",
                "detail": f"{s['hits']}/{settled} · run {run}"
                          + (f" · {s['voids']} void" if s.get("voids") else ""),
                "line": s["line"], "hits": s["hits"], "streak_len": run,
                # THE DENOMINATOR TRAVELS WITH THE NUMERATOR. "4" on its own is not a
                # claim anyone can weigh, and the chip could only ever say "4" because
                # the window it came from stopped at the API boundary. Now a 9/10 is
                # visibly a different thing from a 4/5 on the row rather than in a
                # tooltip that a phone cannot show at all.
                "window": s["window"], "settled": settled, "voids": s.get("voids") or 0,
                # How much history the run is drawn from, which is the other half of
                # reading it: 5 of 5 from a side with exactly five games on file is its
                # entire season, not a run within one.
                "games": s.get("real_samples") or 0,
                "prob": (s.get("projection") or {}).get("prob"),
                "fair_odds": (s.get("projection") or {}).get("fair_odds"),
                "ev": (s.get("projection") or {}).get("ev")})

    for r in rows.values():
        for a in r["angles"]:
            a["strong"] = angle_is_strong(a, min_run, BOARD_MIN_CONSISTENCY)
        r["angles"] = dedupe_angles(r["angles"])
        r["angles"].sort(key=_angle_rank, reverse=True)
        r["angle_count"] = len(r["angles"])
        r["strong_angles"] = sum(1 for a in r["angles"] if a["strong"])
        r["angles"] = r["angles"][:FIXTURE_BOARD_ANGLES]
        r["best_angle"] = r["angles"][0] if r["angles"] else None
        # The reason comes from the best STRONG angle, never merely the best one: a
        # fixture qualifies on strong evidence, so the sentence has to name the thing
        # that actually cleared the bar, not the chip that happened to sort first.
        r["reason"] = board_reason(next((a for a in r["angles"] if a["strong"]), None))

    # The bar, applied BEFORE the per-day ceiling — so a thin day shows fewer games, or
    # none, rather than promoting whatever happened to be on.
    live = [r for r in rows.values() if fixture_qualifies(r, min_games, min_edge)]
    out_days = board_days(live, per_day)
    seen = {d["day"] for d in out_days}
    # days that had fixtures but nothing that cleared the bar are reported, not hidden:
    # "nothing qualified" is information, an absent day looks like missing data
    for r in rows.values():
        day = (r.get("date") or "")[:10]
        if day and day not in seen:
            out_days.append({"day": day, "considered": 0, "fixtures": []})
            seen.add(day)
    for d in out_days:
        d["scanned"] = sum(1 for r in rows.values() if (r.get("date") or "")[:10] == d["day"])
    out_days.sort(key=lambda d: d["day"])
    return {"days": out_days, "per_day": per_day, "within_days": days,
            "min_games": min_games, "min_run": min_run, "min_edge": min_edge,
            "fixtures": sum(len(d["fixtures"]) for d in out_days)}


@api_router.get("/fixture-board")
async def fixture_board(days: int = 7, per_day: int = FIXTURE_BOARD_PER_DAY,
                        league_id: Optional[str] = None,
                        min_games: int = BOARD_MIN_GAMES, min_run: int = BOARD_MIN_RUN,
                        min_edge: float = BOARD_MIN_EDGE,
                        user: dict = Depends(get_current_user)):
    """The best upcoming fixtures, grouped by kickoff day, fixture-first.

    Served from the precomputed screen when called with defaults (the home page's
    request); any tuned parameter set computes live.

    `per_day` is a CEILING, not a quota. Every fixture must clear an absolute bar first
    — sample behind both sides, an at-or-above-par projection, and at least one angle
    that is strong rather than merely present — so a day with one fixture on shows it
    only if it would have made a busy day too. A day where nothing clears comes back
    with an empty list rather than being dropped.

    min_games / min_run / min_edge loosen or tighten that bar. See the notes above
    `_fixture_board` for how "best" is decided, and for what it has NOT been shown to be."""
    if (_cache_ok() and days == 3 and per_day == FIXTURE_BOARD_PER_DAY
            and league_id in (None, "all") and min_games == BOARD_MIN_GAMES
            and min_run == BOARD_MIN_RUN and min_edge == BOARD_MIN_EDGE):
        return await _screen("fixture_board")
    return await _fixture_board(days, per_day, league_id, user, min_games, min_run, min_edge)


PROJECTION_SORTS = ("total", "edge", "home", "away")


# How many rows a projections request returns by default, and the most it will ever
# return. The page asks for a page at a time and says how many of the total it is showing.
PROJECTION_PAGE = 200
PROJECTION_MAX_ROWS = 2000


# ----------------------------- Browse, by country -----------------------------
#
# THE FRONT DOOR. Every other board here answers "what should I bet", which assumes the
# reader has already decided to be shown a selection. This answers the question somebody
# arriving actually has — "what is on, and where" — by the shape football is organised in:
# country, then competition, then games.
#
# ONE REQUEST FOR THE WHOLE TREE, because the page expands in place and a reader comparing
# England with Norway should not pay a round trip per country. The games ride along rather
# than being fetched per league: thirty-odd competitions over a week is a few hundred rows,
# which is smaller than the fixture board this page replaces as the landing screen.

# How far a team's recent rate has to have moved from its own season rate to count as
# trending. Measured in corners per game, against the team's OWN average rather than the
# league's — a side going from four to six has changed; a side that always wins six has not.
#
# TWO AND A HALF CORNERS A GAME, AND THAT NUMBER IS MEASURED. browse_audit sweeps this
# knob against the share of the card that survives, and the three windows agree closely:
#
#     >= 1.0   90%     >= 2.0   50%     >= 2.5   28%     >= 3.0   17%
#
# 1.5 was the original guess and left the filter near empty on the old narrow rule; 1.0
# was the overcorrection and kept nine games in ten, which is not a filter. 2.5 lands in
# the quarter-to-a-third band that browse_audit argues for, at all of 3, 7 and 14 days.
#
# It is a big move to ask for and it should be: a side going from five corners a game to
# seven and a half over three games has changed, and a side drifting by one has not.
BROWSE_TREND_MIN = 2.5
BROWSE_TREND_WINDOW = 3
# Below this there is no "recent" to compare against the rest: three of five games IS the
# season, and the delta would be noise with a direction printed on it.
BROWSE_TREND_MIN_GAMES = 6

# BOTH ENDS OF A TEAM, not just the corners they win. A side suddenly conceding two more
# corners a game is exactly as interesting as one suddenly winning them, and it is the half
# that finds the fixture — the trend belongs to the defence and the bet to their opponent.
# Leaving it out halved the list for no reason anybody could have defended.
BROWSE_TREND_SUBJECTS = (("team", "corners"), ("conceded", "corners conceded"))

# Every subject a browse row will flag a run on. The same three the fixture panel walks:
# this filter decides which game to open, and "the opponent has conceded 6+ in seven" is
# as good a reason to open one as anything a team's own attack has done.
BROWSE_SUBJECTS = ("team", "match", "conceded")

# The longest run the Streaks filter will let a reader ask for.
#
# WHY A CEILING AT ALL. Above about ten the filter stops being a filter and becomes a
# search for nothing: a run needs the games to exist, so asking for twelve in a row in
# September returns an empty page that looks exactly like a broken one. Ten is already
# most of a season's venue split.
#
# AND THE FLOOR IS PANEL_MIN_RUN, not 1. Below five a "run" is three games, which is
# what a side does by accident — the whole reason this board has a higher bar than the
# fixture panel is that the panel describes a game you have chosen and this one chooses
# the game for you.
BROWSE_MAX_MIN_RUN = 10

# How many runs a game carries for its preview panel. Six covers a fixture where both
# sides are running on several subjects at once; past that the panel is a page, and a
# reader who wants everything wants the fixture itself.
BROWSE_PREVIEW_RUNS = 6

# How far past its division's average a run's line has to sit to be worth a reader's
# time, in corners per game. MEASURED, not guessed — browse_audit sweeps it:
#
#     > 0.0   53%     > 0.75   37%     > 1.0   32%     > 1.25   26%     > 1.5   18%
#
# The first version used "strictly past the average" (> 0.0) and kept over half the card,
# which is a filter that has stopped selecting. A full corner clear of what the division
# does lands at 32%, consistently across 3, 7 and 14 days, and says something a reader
# can check: not "above average" but "a corner a game above average".
#
# RAISING THIS RATHER THAN THE MINIMUM RUN is deliberate. Both reach the same share — 6+
# alone gets to 31% — but raising the run deletes SHORT runs at remarkable lines, which
# are the rows worth having, while this deletes LONG runs at ordinary lines, which are
# the rows that were drowning them. The run is the reader's knob now; this is the floor.
BROWSE_MIN_MARGIN = 1.0


def _browse_margin(run: dict, par: Dict[str, float]) -> Optional[float]:
    """How far this run's line sits past what the division does, in corners — or None.

    THE BAR IS THE LEAGUE'S AVERAGE, NOT THE TEAM'S, and that is the second attempt. A
    team-relative bar looked right and let an ordinary side through: a run is reported at
    the HIGHEST line it held, which for a low-variance side is simply its floor — so
    "4+ in six straight" from a team that wins four or five every week cleared its own
    average and read as a streak. It is not one; it is a description of that team.

    AN UNDER IS MEASURED ON THE CEILING IT ACTUALLY HELD, which is one below its line:
    "under 6" wins at five or fewer and voids at six. Measuring the line itself would let
    "under 6" through in a division averaging five and a half, where keeping a side under
    six is the ordinary result rather than a finding.

    None means the run is not unusual for its division, whatever its length — which is the
    whole reason this exists, because every side in football is on some run at
    OVER_LINE_FLOOR and a filter that keeps everything has been turned off.
    """
    avg = par.get(run["subject"])
    if avg is None:
        return None
    margin = (run["line"] - avg) if run["direction"] == "over" else (avg - (run["line"] - 1))
    # CLEAR OF IT, NOT MERELY PAST IT. A line sitting on the division's average is the
    # ordinary result — "conceded 4+ in six" in a league that concedes four — and a line
    # a quarter of a corner past it is the same sentence with rounding. See the note on
    # BROWSE_MIN_MARGIN for the measurement that set the distance.
    return margin if margin >= BROWSE_MIN_MARGIN else None


# Everything the front door needs that does NOT depend on what was asked for, held
# between requests and thrown away when the data moves.
#
# WHY THIS EXISTS. Caching the landing request fixed the landing request and nothing else:
# the key is days=7 + show=all + no day + min_run=5, and every control on that page changes
# one of those. So the page loaded in two seconds and then died the moment anybody pressed
# Streaks, or 3 days, or a date — straight back to a sixty-second scan of every team.
#
# Caching each combination is not the answer: four windows times three filters times six
# run floors times a date chip per day is hundreds of payloads, most never asked for, all
# rebuilt on every sync. The answer is that the expensive half DOES NOT VARY. League par is
# a property of the stored seasons. A team's runs and trends depend on the team and on
# min_run, never on the window or the filter. Only the last step — which fixtures fall
# inside the window, and which survive `show` — depends on the request at all.
#
# So the invariant half is computed once per sync and every filter reuses it, and what a
# click costs is a filter over a few hundred fixtures rather than a full rebuild.
#
# KEYED ON data_version, which is the newest league sync timestamp — the same key the
# screen cache uses. A memo with no invalidation would serve yesterday's football forever,
# which is a worse failure than being slow because nothing about it looks wrong.
#
# A LOCK, because without one the first few visitors after a sync all miss together and
# each start the same full scan — the exact pile-up _screen's own lock exists to prevent.
_browse_memo: Dict[str, dict] = {}
_browse_lock = asyncio.Lock()


async def _browse_base() -> dict:
    version = await _data_version() or "none"
    memo = _browse_memo.get("current")
    if memo is not None and memo["version"] == version:
        return memo
    async with _browse_lock:
        memo = _browse_memo.get("current")
        if memo is not None and memo["version"] == version:
            return memo                      # built while this request waited
        # ONLY THE FOUR FIELDS THIS BOARD READS, and it halves the bill. Measured on the
        # live database: the team collection is 10.70MB and takes 90.9s to pull, of which
        # 5.31MB is `matches` — a second copy of the history that sync_real pads with
        # synthetic games for sparse sides and that _src never reaches while real_matches
        # has anything in it. Projected, the same query is 5.35MB and 45.6s.
        #
        # WHAT IT COSTS: the 16 teams (of 526) with no real matches at all lose their
        # synthetic fallback and so bring no runs or trends to a fixture. That is a change
        # in behaviour and, on balance, the right one — a streak drawn from invented games
        # is not a streak, and the board was quietly publishing them.
        #
        # `real_samples` joins the four because the hot-form board publishes it per row and
        # a scalar costs nothing next to the array beside it.
        teams = await db.teams.find({}, {"_id": 0, "team_id": 1, "name": 1,
                                         "league_id": 1, "real_samples": 1,
                                         "real_matches": 1}).to_list(5000)
        leagues = {l["league_id"]: l
                   for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}
        fixtures = await db.fixtures.find({}, {"_id": 0}).to_list(5000)

        # What each division does per game, per streak subject — the yardstick a run's line
        # has to beat to be worth putting a game in front of somebody. Corners won is the
        # same yardstick mismatch_angle measures a side against, so "unusual" means one
        # thing across the site; conceded and match totals are computed rather than
        # inferred from it because a league with partial data does not balance.
        by_league: Dict[str, Dict[str, list]] = defaultdict(lambda: defaultdict(list))
        for t in teams:
            for m in _src(t):
                for subject in BROWSE_SUBJECTS:
                    by_league[t["league_id"]][subject].append(streak_value(m, subject))
        league_par = {lid: {s: (sum(v) / len(v) if v else None) for s, v in subs.items()}
                      for lid, subs in by_league.items()}

        memo = {
            "version": version,
            "by_id": {t["team_id"]: t for t in teams},
            "leagues": leagues,
            "fixtures": fixtures,
            "league_par": league_par,
            # Filled in lazily by browse(), per min_run, for the sides actually playing.
            # Eagerly walking every team the model carries would pay for hundreds that are
            # not on this week — which is the cost this whole file is trying to avoid.
            "flags": {},
        }
        # ONE KEY, REPLACED WHOLE. Keying the dict by version would grow a new entry every
        # sync and keep every old one alive, and the things being held are the entire team
        # collection — a slow leak on a 512MB instance, which is the sort of thing that
        # looks like "it got slow again" a fortnight later.
        _browse_memo["current"] = memo
        return memo


def _browse_streak(team: dict, par: Dict[str, float], venue: str,
                   min_run: int = PANEL_MIN_RUN) -> Optional[dict]:
    """The best run this side brings to a game at `venue`, if any is worth opening it for.

    EVERY SUBJECT AND BOTH DIRECTIONS, which is the fix for a filter that came back nearly
    empty. It began as one slice — a team's own corners, over, overall — which is a sixth
    of what the fixture panel shows and under a third of what the streak board publishes,
    so "show me games with a streak" hid most of the streaks on the site. The panel's
    reasoning applies unchanged here: unders are the same kind of story as overs, and a
    defence being got at is the same kind of story as an attack getting at one.

    STILL STRICTER THAN THE PANEL, via _browse_margin. The panel says what is running into
    a game you have already chosen; this decides whether to put the game in front of you.

    EVERY CANDIDATE LINE, NOT live_streak's PICK, and this was the third thing wrong with
    this filter. live_streak ranks by run length first, which is right for a headline and
    wrong here: a side whose last nine read 2, 2, 2, 3, 9, 9, 9, 9, 9 is handed over as
    "3+ in six", the margin test correctly rejects 3+ in a division averaging seven, and
    the five-game run at 9+ — the only thing about that side worth a reader's time — is
    never looked at. The filter was discarding its best rows on behalf of a ranking rule
    written for a different screen.

    Best means longest, then furthest past the division's average — so of two six-game
    runs the reader is offered the more unusual one.
    """
    best, best_key = None, None
    for subject in BROWSE_SUBJECTS:
        for direction in ("over", "under"):
            for run in live_streak_candidates(team, venue, subject, direction,
                                              min_len=min_run):
                margin = _browse_margin(run, par)
                if margin is None:
                    continue
                key = (run["run"], margin)
                if best_key is None or key > best_key:
                    best, best_key = {**run, "margin": round(margin, 2)}, key
    return best


def _trends_of(team: dict) -> List[dict]:
    """Where this side's corner rates have been going lately, both ends of them."""
    out = []
    for subject, label in BROWSE_TREND_SUBJECTS:
        vals = [streak_value(m, subject) for m in _src(team)]
        if len(vals) < BROWSE_TREND_MIN_GAMES:
            continue
        recent = vals[-BROWSE_TREND_WINDOW:]
        delta = (sum(recent) / len(recent)) - (sum(vals) / len(vals))
        if abs(delta) < BROWSE_TREND_MIN:
            continue
        out.append({"subject": subject, "label": label,
                    "direction": "up" if delta > 0 else "down",
                    "recent": round(sum(recent) / len(recent), 2),
                    "season": round(sum(vals) / len(vals), 2)})
    return out


BROWSE_SHOWS = ("all", "streaks", "trends")


@api_router.get("/browse")
async def browse(days: int = 7, show: str = "all", day: Optional[str] = None,
                 min_run: int = PANEL_MIN_RUN,
                 user: dict = Depends(get_current_user)):
    """Countries, their competitions, and the games coming up in each.

    `show` FILTERS THE GAMES THEMSELVES, not just how they are drawn:

      all      every upcoming fixture
      streaks  only games with a live run of `min_run`+ going into them, at a line the
               division itself does not reach
      trends   only games where a side's corners won or conceded have moved from its norm

    `min_run` RAISES THE STREAK BAR without touching anything else. Five is a run; nine
    is a story, and on a busy weekend the difference between them is the difference
    between a list to read and a list to scan. It is clamped between PANEL_MIN_RUN and
    BROWSE_MAX_MIN_RUN — see the note there for why it has a ceiling as well as a floor.
    It does nothing on `all` or `trends`, which are not about runs.

    THE COUNTS FOLLOW THE FILTER. A league that reads "12 games" and opens to show two is
    worse than one that reads two — the number is what a reader decides to open on, so it
    has to be the number they will find.

    AND EMPTY LEAGUES ARE KEPT, with a count of zero. Dropping them would reshuffle the
    country list every time the filter changed, so the thing you were about to tap moves
    out from under you.

    `day` NARROWS TO ONE DATE inside that window, as YYYY-MM-DD in London time. A window
    answers "what is on this week"; a day answers "what is on Saturday", and the second is
    the question somebody has when they are actually going to bet. The same tree comes
    back either way so the page does not change shape when a day is picked.

    LONDON, NOT UTC. A 20:00 kick-off in Brazil is 23:00 UTC on the same day and a 01:30
    one is the NEXT day in UTC — so a reader tapping "Saturday" would lose half the South
    American card to a timezone they are not in. The site shows London times everywhere
    else; the day filter has to agree with the clock beside it.

    `calendar` RIDES ALONG WHATEVER IS PICKED: every day in the window with a count,
    computed after `show` and BEFORE `day`, so the chips say what is available rather than
    collapsing to the one that is selected.

    THE STREAK FLAG IS STRICTER THAN THE FIXTURE PANEL and _browse_margin says why: left
    at the panel's bar this filter would return the whole fixture list with a badge on it.
    It walks the same three subjects and both directions the panel does, though — see
    _browse_streak — because a narrower slice than that hid most of the site's streaks
    from the one filter whose job is to find them.
    """
    days = max(1, min(int(days), BOARD_MAX_DAYS))
    show = show if show in BROWSE_SHOWS else "all"
    day = (day or "").strip() or None
    min_run = max(PANEL_MIN_RUN, min(int(min_run), BROWSE_MAX_MIN_RUN))

    # THE CACHE, AND IT IS THE WHOLE FIX FOR A DEAD HOME PAGE. Everything below this line
    # fetches every team and walks every one of their matches before it looks at the date
    # window at all, so the cost does not depend on `days` and is paid again by every
    # visitor. On 14 Oct it stopped fitting inside sixty seconds and the front page simply
    # showed nothing, while /api/health answered db:true with every other screen fresh —
    # because every other heavy board has been served from a prebuilt payload for months
    # and this one never was.
    #
    # AFTER THE CLAMPING, DELIBERATELY. Compared against the raw arguments, `days=99` and
    # `days=28` are different cache keys for one payload, and `show="nonsense"` would miss
    # a cache it is going to be served from anyway once the line above rewrites it to
    # "all". Normalise first, then decide — otherwise the guard disagrees with the
    # function it guards.
    #
    # _cache_ok() IS WHAT STOPS THIS EATING ITSELF: _screen_browse calls this function to
    # build the payload, and without that flag the build would find the guard, ask for the
    # screen, and recurse until the stack gives out.
    if (_cache_ok() and days == 7 and show == "all" and day is None
            and min_run == PANEL_MIN_RUN):
        return await _screen("browse")

    base = await _browse_base()
    by_id, leagues, league_par = base["by_id"], base["leagues"], base["league_par"]

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=days)
    # Fixtures first, so the ladder walk below runs over the few hundred teams playing in
    # the window rather than every team the model carries. It is 18 runs per team now, and
    # on a three-day window most of the database is not playing.
    upcoming = []
    for fx in base["fixtures"]:
        try:
            dt = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
        except Exception:                                        # noqa: BLE001
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < now or dt > horizon:
            continue
        home, away = by_id.get(fx["home_team_id"]), by_id.get(fx["away_team_id"])
        if not home or not away:
            continue
        upcoming.append((fx, dt, home, away))

    # Computed once per team rather than once per fixture: a side plays at most a couple of
    # games in the window and the ladder walk is the expensive half. Both venues as well as
    # overall, because for most of a season only one of them is long enough to mean anything
    # and which one changes — fixture_streaks' note has the argument in full.
    # KEPT ACROSS REQUESTS, KEYED ON min_run — see _browse_base. A team's runs and trends
    # do not depend on the window or on which filter is showing, so the ladder walk that
    # used to be repeated on every click is now done once per side per min_run and reused
    # by every later request until the next sync.
    flags = base["flags"].setdefault(min_run, {})
    for _fx, _dt, *sides in upcoming:
        for t in sides:
            if t["team_id"] in flags:
                continue
            par = league_par.get(t["league_id"], {})
            flags[t["team_id"]] = {
                **{v: _browse_streak(t, par, v, min_run)
                   for v in ("overall", "home", "away")},
                "trends": _trends_of(t),
            }

    out: Dict[str, dict] = {}
    for fx, dt, home, away in upcoming:
        # EVERY RUN BOTH SIDES BRING IN, carrying WHOSE it is and at which venue — a row on
        # a filtered list has to say why it is there, not merely that it survived the
        # filter, and "4 in a row" without "at home" was the complaint that made the panel
        # label its venues in the first place.
        runs, trends = [], []
        for t, name, side in ((home, home["name"], "home"), (away, away["name"], "away")):
            f = flags.get(t["team_id"], {})
            for r in _venue_and_overall(f.get(side), f.get("overall")):
                runs.append({**r, "team": name})
            trends += [{**tr, "team": name} for tr in f.get("trends") or []]
        if show == "streaks" and not runs:
            continue
        if show == "trends" and not trends:
            continue
        lid = fx["league_id"]
        lg = leagues.get(lid, {})
        meta = LEAGUE_META.get(lid) or {}
        country = meta.get("country") or lg.get("country") or "Other"
        c = out.setdefault(country, {"country": country, "leagues": {}})
        l = c["leagues"].setdefault(lid, {
            "league_id": lid, "name": lg.get("name", lid),
            "tier": meta.get("tier"), "is_cup": cups.is_cup(lid), "games": [],
        })
        l["games"].append({
            "fixture_id": fx["fixture_id"], "date": fx["date"],
            "day": dt.astimezone(VALUE_PICK_TZ).date().isoformat(),
            "home": fx["home_name"], "away": fx["away_name"],
            # THE TEAM IDS, so a row can offer "follow this club" beside "save this game".
            # The two are different bookmarks — one is spent when the game kicks off and
            # the other is not — and the page cannot offer the second without an id.
            "home_team_id": home["team_id"], "away_team_id": away["team_id"],
            "round": fx.get("round"),
            # The best one on the row, and how many there are behind it. "+3 more" is the
            # difference between a game with one quirk and a game where everything lines
            # up, and the row has no space to print all four.
            "streak": max(runs, key=lambda r: (r["run"], r.get("margin") or 0)) if runs else None,
            "streak_count": len(runs),
            # AND THE REST OF THEM, so the row can be opened instead of navigated to.
            #
            # These were computed and thrown away. A reader who sees "+3 more" has been
            # told something exists and given no way to look at it short of loading the
            # whole fixture page — which is the trip this is meant to save. They are a
            # few hundred bytes a game and the alternative is a round trip per game.
            #
            # CAPPED, because a side can carry a dozen qualifying lines across three
            # subjects and two venues, and a preview that scrolls is a page.
            "streaks": sorted(runs, key=lambda r: (r["run"], r.get("margin") or 0),
                              reverse=True)[:BROWSE_PREVIEW_RUNS],
            "trends": trends,
        })

    # THE CALENDAR IS BUILT BEFORE THE DAY FILTER, so the chips keep saying what else is
    # on. Built after `show`, so the counts on them match what picking one will produce.
    tally = Counter(g["day"] for c in out.values()
                    for l in c["leagues"].values() for g in l["games"])
    calendar = [{"day": d, "count": n} for d, n in sorted(tally.items())]

    countries = []
    for c in out.values():
        ls = []
        for l in sorted(c["leagues"].values(),
                        key=lambda l: (l["is_cup"], l["tier"] or 99, l["name"])):
            if day:
                l["games"] = [g for g in l["games"] if g["day"] == day]
            l["games"].sort(key=lambda g: g["date"])
            l["count"] = len(l["games"])
            ls.append(l)
        # A COUNTRY WITH NOTHING ON THE CHOSEN DAY GOES, rather than sitting as a zero.
        # An empty LEAGUE inside an open country is information — "nothing here, look
        # elsewhere in England" — but an empty country is a row that can only be opened to
        # be disappointed, and on a single day most of them are empty.
        if day and not any(l["count"] for l in ls):
            continue
        countries.append({"country": c["country"], "leagues": ls,
                          "count": sum(l["count"] for l in ls)})
    countries.sort(key=lambda c: (-c["count"], c["country"]))
    return {"days": days, "show": show, "day": day, "calendar": calendar,
            "total": sum(c["count"] for c in countries), "countries": countries}


@api_router.get("/projections")
async def projections(days: int = 7, league_id: Optional[str] = None,
                      sort: str = "total", limit: int = PROJECTION_PAGE,
                      min_games: int = 0,
                      response: Response = None,
                      user: dict = Depends(get_current_user)):
    """EVERY upcoming fixture ranked by projected corners — both ends of the list.

    WHY THIS IS NOT THE FIXTURE BOARD. That board answers "what should I look at
    tonight": it requires a strong angle, applies an absolute quality bar, groups by day
    and caps each day. Three of those four make it structurally unable to answer this
    question. A game with a big projection and nothing to bet on is dropped as trivia,
    and the quiet end of the distribution — the games projecting LOWEST, which is what an
    under is bet on — can never appear at all. Same numbers, opposite job.

    TWO ORDERINGS, AND THEY ARE DIFFERENT QUESTIONS. Both ride on every row so they can
    be compared rather than chosen between:

      sort=total  the raw projection. "Will this game have a lot of corners?"
      sort=edge   the projection over what that league normally produces. "Is this game
                  busy FOR ITS LEAGUE?"

    RAW TOTALS DO NOT COMPARE ACROSS LEAGUES, which is the trap this endpoint has to be
    read with. A projected 10.5 in a league averaging 9.0 is a busy game; the same 10.5
    where the norm is 11.5 is a quiet one. Sorted by `total` the head of the list is
    largely a ranking of which competitions produce corners, not of which matches are
    unusual — so `league_avg_total` is on every row, and `corner_edge` is the ordering to
    use when the question is really "where does the model disagree with normal".

    NOT A PRICE AND NOT A BET. Lambda is an expected count; it says nothing about what a
    bookmaker is offering. A high projection with no price beside it is a lead to check,
    which is why nothing is filtered on it here.

    `min_games` is off by default so the list is complete. Raising it drops fixtures whose
    sides have thin records — the projection for a side with four games on file is mostly
    the league prior wearing a team's name."""
    # SIGNED OUT SEES NOTHING HERE. This board is one of the new ones, and the whole point
    # of it is the model's projection for a game that has not been played — which is the
    # product rather than an advert for it. A free account is the price of looking.
    if user.get("user_id") == PUBLIC_USER_ID:
        raise HTTPException(status_code=401, detail="Sign in to see projected corners")
    if sort not in PROJECTION_SORTS:
        raise HTTPException(status_code=400,
                            detail=f"sort must be one of: {', '.join(PROJECTION_SORTS)}")
    # CLAMPED, WHICH IT WAS NOT. `days` went straight into _fixture_projections, which
    # walks every team and every fixture in the window — so `?days=3650` was an open
    # invitation to scan the whole collection on a free-tier instance. The fixture board
    # has enforced this ceiling since it was written; this endpoint reaches the same
    # function and never did. Found when the Projected page gained 21- and 28-day options.
    days = max(1, min(int(days), BOARD_MAX_DAYS))
    key = {"total": "lambda_total", "edge": "corner_edge",
           "home": "lambda_home", "away": "lambda_away"}[sort]

    # THE PREBUILT WINDOW ANSWERS THE PAGE, AND ANSWERS ALL FOUR OF ITS SORTS.
    #
    # `_fixture_projections(7)` did not complete in 280 seconds on 18 December — see
    # PROJECTION_PRESETS. The scan depends on the WINDOW alone, and every sort key is
    # already a field on every row below, so a board built at sort="total" is re-sorted
    # here rather than rebuilt. `min_games` filters the same rows for the same reason: it
    # reads `home_games` and `away_games`, which the board carries.
    #
    # ONLY FOR THE WHOLE BOARD. The screens are built with league_id=None, so a request
    # narrowing to one league must fall through to the live path — serving it from the
    # cache would silently answer a different question. Same guard as perfect_games makes
    # on the three arguments its own page cannot change.
    _screen_name = (_projection_screen_name(days)
                    if (not league_id or league_id == "all") else None)
    cached = await _screen(_screen_name) if (_cache_ok() and _screen_name) else None
    if cached and cached.get("rows"):
        keep = [r for r in cached["rows"]
                if min(r.get("home_games") or 0,
                       r.get("away_games") or 0) >= max(0, int(min_games))]
        keep.sort(key=lambda r: (r.get(key) or 0, r.get("lambda_total") or 0), reverse=True)
        # RE-RANKED, NEVER REUSED. `rank` means "position in THIS ranking", so carrying the
        # cached board's numbers across a different sort would label the busiest game by
        # edge with its position by raw total — a wrong number that looks entirely normal.
        out = [{**r, "rank": i + 1}
               for i, r in enumerate(keep[:max(1, min(int(limit), PROJECTION_MAX_ROWS))])]
        if response is not None:
            response.headers["X-Total-Rows"] = str(len(keep))
        return {"sort": sort, "within_days": days,
                "scanned": cached.get("scanned", len(cached["rows"])),
                "returned": len(out), "total": len(keep),
                "rows": _preview(out, user, response)}

    rows = await _fixture_projections(days, league_id)
    keep = [r for r in rows.values()
            if min(r["home_games"], r["away_games"]) >= max(0, int(min_games))]
    keep.sort(key=lambda r: (r.get(key) or 0, r.get("lambda_total") or 0), reverse=True)

    out = []
    # THE CEILING WAS 500 AND THE BOARD ASKED FOR 200, so "every upcoming fixture ranked"
    # — which is this endpoint's first line — stopped being true at 200 and could never be
    # true past 500. Twenty-eight days across thirty-one competitions is well over a
    # thousand games. The cap exists to stop a runaway response, not to decide what the
    # reader may rank, so it sits above any real window rather than inside one.
    for i, r in enumerate(keep[:max(1, min(int(limit), PROJECTION_MAX_ROWS))]):
        out.append({
            "rank": i + 1,
            "fixture_id": r["fixture_id"], "date": r["date"],
            "league_id": r["league_id"], "league_name": r["league_name"],
            "home": r["home"], "away": r["away"],
            "lambda_total": r["lambda_total"], "lambda_home": r["lambda_home"],
            "lambda_away": r["lambda_away"],
            "league_avg_total": r["league_avg_total"], "corner_edge": r["corner_edge"],
            "home_games": r["home_games"], "away_games": r["away_games"],
            # Whether there is anything to actually bet, WITHOUT making it a condition of
            # appearing. The board's job is to hide these rows; this one's is to show them
            # and say which carry an angle.
            "angle_count": len(r.get("angles") or []),
        })
    # The full count rides along so a preview can say what it is a preview OF, and so a
    # member can tell "nothing else qualified" from "the list was cut".
    if response is not None:
        response.headers["X-Total-Rows"] = str(len(keep))
    return {"sort": sort, "within_days": days, "scanned": len(rows),
            "returned": len(out), "total": len(keep),
            # No explicit limit: the tier decides — every row for everyone, with the
            # model's numbers on them only for a member. Pinning a number here would have
            # capped a member too, which is the bug the note originally warned about.
            "rows": _preview(out, user, response)}


class ProjectionSnapshotBody(BaseModel):
    """Which projections went out, so they can be graded once the games are played."""
    tag: Optional[str] = None       # defaults to today
    days: int = 3                   # horizon to freeze
    limit: int = 250


def _threshold_probs(lam_home, lam_away, lam_total) -> Dict[str, float]:
    """P(side wins N+ corners) and P(match total N+), as percentages, for the snapshot.

    NOT A ROUTE. The /projections/snapshot decorator sat on this helper for eleven days,
    stranded here when the function was inserted beneath it, and the snapshot endpoint
    below was left with no decorator and no way in. See the route-identity tests in
    tests/test_snapshot_routes.py, which exist because of it.

    TEAM LINES THROUGH nb_ge AND TOTALS THROUGH poisson_ge, which is the same split the
    live screens use — the negative binomial is there because a single side's corner count
    has a fatter tail than Poisson allows, and the match total is the sum of two of them.
    Using one distribution for both would make half the table measure a model this site
    does not run.

    Percentages, not fractions, because that is how they are printed and compared, and a
    record stored in one unit and read in another is a bug that looks like overconfidence.
    """
    out: Dict[str, float] = {}
    for side, lam in (("home", lam_home), ("away", lam_away)):
        if lam is None:
            continue
        for line in calibration.TEAM_LINES:
            out[f"{side}_{line}"] = round(nb_ge(line, float(lam)) * 100.0, 2)
    if lam_total is not None:
        for line in calibration.MATCH_LINES:
            out[f"total_{line}"] = round(poisson_ge(line, float(lam_total)) * 100.0, 2)
    return out


@api_router.post("/projections/snapshot")
async def snapshot_projections(body: ProjectionSnapshotBody, token: Optional[str] = None,
                               user: dict = Depends(get_current_user)):
    """Freeze today's projections before the games are played.

    WITHOUT THIS THERE IS NO RECORD AND THERE CANNOT BE ONE LATER. A projection is a number
    about a fixture that has not happened; once it has happened the fixture leaves the
    upcoming window and the number is gone. Recomputing it afterwards would produce a
    projection made with the benefit of the result — every subsequent game the two sides
    played is now in the sample — so a record built that way would grade the model against
    a version of itself that knew more. Every day nobody snapshots is a day that can never
    be graded, which is the same argument snapshot_streaks makes and the reason it runs on
    a schedule rather than when somebody remembers.

    EVERY ROW, BOTH ENDS, NO QUALITY BAR. The board's whole purpose is showing the quiet
    games as well as the busy ones, and a snapshot that kept only the confident half would
    produce a record of the confident half. `limit` is a size guard, not a filter — rows
    are taken in the board's own order so what is frozen is what was shown.

    Idempotent per tag, and stale-data-refusing, for the reasons given on snapshot_streaks:
    a snapshot that could be rewritten after kick-off is not a snapshot, and one built from
    old numbers quietly becomes part of a published record.
    """
    _check_tools_token(token)
    tag = body.tag or datetime.now(timezone.utc).date().isoformat()
    existing = await db.projection_snapshots.find_one({"_id": tag}, {"_id": 0})
    if existing:
        return {"status": "exists", "tag": tag,
                "entries": len(existing.get("entries") or [])}

    now_ = datetime.now(timezone.utc)
    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    age_h = None
    if newest and newest[0].get("synced_at"):
        try:
            age_h = round((now_ - datetime.fromisoformat(newest[0]["synced_at"])).total_seconds() / 3600, 1)
        except Exception:
            age_h = None
    if age_h is None or age_h > SNAPSHOT_MAX_AGE_HOURS:
        return {"status": "stale", "tag": tag, "data_age_hours": age_h,
                "max_age_hours": SNAPSHOT_MAX_AGE_HOURS, "entries": 0}

    rows = await _fixture_projections(body.days)
    fixtures = {f["fixture_id"]: f for f in
                await db.fixtures.find({}, {"_id": 0}).to_list(5000)}
    keep = sorted(rows.values(), key=lambda r: r.get("lambda_total") or 0, reverse=True)
    entries = []
    for i, r in enumerate(keep[:max(1, min(body.limit, 500))]):
        fx = fixtures.get(r["fixture_id"]) or {}
        if not fx.get("home_team_id"):
            continue        # nothing to settle it against later
        entries.append({
            "fixture_id": r["fixture_id"], "kickoff": r["date"],
            "league_id": r["league_id"], "league_name": r["league_name"],
            "home": r["home"], "away": r["away"],
            # THE HOME SIDE'S ID AND THE AWAY SIDE'S NAME, which is the pair _grade_entries
            # settles on — the played match is found in the home team's own record and
            # matched by opponent. Storing the shape the existing grader already uses means
            # there is one way of identifying a played fixture on this codebase, not two.
            "team_id": fx["home_team_id"], "opponent": r["away"],
            "lambda_total": r["lambda_total"],
            "lambda_home": r["lambda_home"], "lambda_away": r["lambda_away"],
            "league_avg_total": r["league_avg_total"], "corner_edge": r["corner_edge"],
            "home_games": r["home_games"], "away_games": r["away_games"],
            "rank": i + 1,
            # THE THRESHOLD PROBABILITIES, FROZEN WITH THE LAMBDA THEY CAME FROM.
            #
            # The lambda alone was enough to grade a projection and is NOT enough to
            # grade a PROBABILITY. A probability derived later is today's distribution
            # applied to a frozen mean: still free of look-ahead bias, because the lambda
            # knew nothing about the result, but it is the model as it is now rather than
            # as it was. Retune NB_R and every such number silently changes, and a
            # calibration table would then be grading the current model against a record
            # it never made.
            #
            # `nb_r` RIDES ALONG so a reader can tell whether a stored probability and a
            # re-derivation would agree. Without it the two are indistinguishable and the
            # drift is invisible.
            "probs": _threshold_probs(r["lambda_home"], r["lambda_away"],
                                      r["lambda_total"]),
            "nb_r": NB_R,
        })
    doc = {"tag": tag, "created_at": now_.isoformat(), "days": body.days,
           "data_age_hours": age_h, "entries": entries}
    await db.projection_snapshots.insert_one({"_id": tag, **doc})
    return {"status": "created", "tag": tag, "entries": len(entries)}


async def _grade_projections(entries: List[dict]) -> List[dict]:
    """Attach the actual corner count to each snapshotted fixture.

    The played match is found in the home side's own record, matched on opponent AND on
    being at or after the kick-off we froze — so a repeat fixture earlier in the season
    cannot be graded in its place. Same rule as _grade_entries, for the same reason.
    """
    teams = await _teams_for(entries)
    out = []
    for e in entries:
        team = teams.get(e["team_id"]) or {}
        total = None
        for m in (team.get("real_matches") or []):
            if m.get("opponent") != e.get("opponent"):
                continue
            if e.get("kickoff") and (m.get("date") or "") < e["kickoff"][:10]:
                continue
            total = m.get("corners_for", 0) + m.get("corners_against", 0)
            break
        out.append(projection_record.grade(e, total))
    return out


@api_router.get("/projections/record")
async def projections_record(days: int = 30, token: Optional[str] = None,
                             user: dict = Depends(get_current_user)):
    """How the projections board has actually done.

    THE QUESTION IS NOT "how accurate is the model". It is the one somebody stands to act
    on: when this board calls a game quiet, does that game go under. So the record leads
    with the per-line hit rate split by the side the projection called, and reports the
    error second — a model can be two corners out on average and still land the right side
    of 9.5 four times in five, and only one of those facts settles a bet.

    Behind the same free account as the board itself. The record IS the board's claim to
    be worth reading, and the board is not public.
    """
    if not _has_tools_token(token) and user.get("user_id") == PUBLIC_USER_ID:
        raise HTTPException(status_code=401, detail="Sign in to see the projection record")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 365)))).date().isoformat()
    snaps = await db.projection_snapshots.find(
        {"tag": {"$gte": cutoff}}, {"_id": 0}).sort("tag", -1).to_list(400)
    # ONE ROW PER FIXTURE, newest snapshot wins. A fixture three days out is frozen again
    # the next day and the day after, and counting it three times would weight whichever
    # games sat longest in the window — a silent thumb on the scale that nothing in the
    # output would reveal.
    seen, entries = set(), []
    for s in snaps:
        for e in (s.get("entries") or []):
            if e["fixture_id"] in seen:
                continue
            seen.add(e["fixture_id"])
            entries.append({**e, "tag": s.get("tag")})
    rows = await _grade_projections(entries)
    summary = projection_record.summarise(rows)
    settled = [r for r in rows if r.get("settled")]
    settled.sort(key=lambda r: r.get("kickoff") or "", reverse=True)
    return {
        "days": days, "snapshots": len(snaps), **summary,
        # The settled games themselves, so a reader can check any line of the summary
        # against a match they remember rather than taking the percentage on trust.
        "rows": [{
            "fixture_id": r["fixture_id"], "kickoff": r.get("kickoff"),
            "league_id": r.get("league_id"), "league_name": r.get("league_name"),
            "home": r.get("home"), "away": r.get("away"),
            "projected": r.get("lambda_total"), "actual": r.get("actual_total"),
            "error": r.get("error"), "band": r.get("band"),
            "league_avg_total": r.get("league_avg_total"),
        } for r in settled[:200]],
    }


async def _calibration_actuals(entries: List[dict]) -> Dict[str, dict]:
    """What each snapshotted fixture actually produced, per side and in total.

    THE SAME MATCH LOOKUP _grade_projections USES, kept identical on purpose: the played
    game is found in the HOME side's own record, matched on opponent and on being at or
    after the kick-off that was frozen, so a repeat fixture earlier in the season cannot be
    graded in its place. Two different ways of deciding which match settles a snapshot is
    how two records on one site end up disagreeing about the same night.

    IT KEEPS BOTH SIDES, which is the only difference. The projection grader takes the
    total and discards `corners_for` and `corners_against` — but the record being built
    here is mostly about TEAM lines, and a team line cannot be settled against a match
    total. Because the entry's `team_id` is the home side, `corners_for` on that record is
    the home count and `corners_against` the away one; reading them the other way round
    would grade every claim against the opposition and still produce a full, plausible,
    completely wrong table.
    """
    teams = await _teams_for(entries)
    out: Dict[str, dict] = {}
    for e in entries:
        team = teams.get(e["team_id"]) or {}
        for m in (team.get("real_matches") or []):
            if m.get("opponent") != e.get("opponent"):
                continue
            if e.get("kickoff") and (m.get("date") or "") < e["kickoff"][:10]:
                continue
            home_c, away_c = m.get("corners_for"), m.get("corners_against")
            if home_c is None or away_c is None:
                break           # played, but the corner columns never arrived
            out[e["fixture_id"]] = {
                "home_corners": home_c, "away_corners": away_c,
                "total_corners": home_c + away_c,
            }
            break
    return out


@api_router.get("/calibration")
async def calibration_record(days: int = 90, user: dict = Depends(get_current_user)):
    """When the model says 65%, does it happen 65% of the time?

    PUBLIC, AND DELIBERATELY SO WHERE THE REST OF THE RECORD IS NOT. /results sits behind
    a free account because it lists the picks, and the picks are the product. This lists
    no picks: it is a table of how often the model's own stated percentages come true,
    which is evidence about the MODEL rather than a selection anybody could act on. A
    first-time visitor asking "why should I believe any of these numbers" is exactly who
    it is for, and evidence behind a login persuades nobody.

    IT CANNOT FLATTER ITSELF. Every probability is read from a snapshot frozen before
    kick-off by snapshot_projections, which takes every fixture in the window with no
    quality bar and both ends of the board — so there is no selection here to explain
    away, and no probability recomputed with the benefit of the result.

    THE CAVEATS ARE PART OF THE ANSWER, not a footnote, and the endpoint returns them so
    the page cannot quietly drop them: how many claims were DERIVED from a frozen lambda
    rather than stored at freeze time, how many fixtures could not be graded, and the
    fixture count beside the claim count — because the six team lines on one side all land
    together when a game goes to twelve corners, and a table reporting only claims
    overstates its own sample by about an order of magnitude.
    """
    days = max(1, min(int(days), 365))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    snaps = await db.projection_snapshots.find(
        {"tag": {"$gte": cutoff}}, {"_id": 0}).sort("tag", -1).to_list(400)
    # ONE ROW PER FIXTURE, newest freeze wins — the same rule projections_record keeps, so
    # the two records cannot disagree about which night's number counts. A fixture three
    # days out is frozen again each morning, and counting it three times would weight
    # whichever games sat longest in the window.
    seen, entries = set(), []
    for s in snaps:
        for e in (s.get("entries") or []):
            if e["fixture_id"] in seen:
                continue
            seen.add(e["fixture_id"])
            entries.append(e)

    actuals = await _calibration_actuals(entries)
    rows, ungraded = [], 0
    for e in entries:
        actual = actuals.get(e["fixture_id"])
        if not actual:
            ungraded += 1
            continue
        for c in calibration.claims_for(e, nb_ge, poisson_ge):
            hit = calibration.grade_claim(c, actual)
            if hit is None:
                continue
            rows.append({**c, "hit": hit})

    out = calibration.summarise(rows, ungraded=ungraded)
    return {
        "days": days,
        "snapshots": len(snaps),
        "fixtures_frozen": len(entries),
        "fixtures_graded": len(actuals),
        "nb_r": NB_R,
        **out,
    }


@api_router.get("/top-corner-teams")
async def top_corner_teams(side: str = "overall", window: int = 0, limit: int = 40,
                           league_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Best corner teams across leagues, ranked by average corners WON on a venue/window (real games)."""
    if (_cache_ok() and side == "overall" and window == 0 and limit == TOP_TEAMS_LIMIT
            and league_id in (None, "all")):
        return await _screen("top_teams")
    limit = min(max(limit, 1), 100)
    q = {} if not league_id or league_id == "all" else {"league_id": league_id}
    teams = await db.teams.find(q, {"_id": 0}).to_list(2000)
    leagues = {l["league_id"]: l["name"] for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}
    next_fx = await _next_fixtures(q)
    out = []
    for t in teams:
        s = team_split(_src(t), side, window)
        if s["played"] < 3:
            continue
        out.append({"team_id": t["team_id"], "name": t["name"], "league_id": t["league_id"],
                    "league_name": leagues.get(t["league_id"], ""),
                    "tier": (LEAGUE_META.get(t["league_id"]) or {}).get("tier"),
                    "side": side, "window": window,
                    "games": s["played"], "won_avg": s["for_avg"], "conceded_avg": s["against_avg"],
                    "total_avg": s["total_avg"], "real_samples": t.get("real_samples", 0),
                    "shots_for_avg": s["shots_for_avg"], "shots_against_avg": s["shots_against_avg"],
                    "shots_games": s["shots_games"],
                    "sot_for_avg": s["sot_for_avg"], "sot_against_avg": s["sot_against_avg"],
                    "sot_games": s["sot_games"],
                    "next_fixture": next_fx.get(t["team_id"])})
    out.sort(key=lambda x: x["won_avg"], reverse=True)
    return out[:limit]


@api_router.get("/oddities")
async def oddities_survey(user: dict = Depends(get_current_user), response: Response = None):
    """The strange things in the data — superlatives and freaks, with clubs named.

    WHAT IT IS FOR. The daily X post had five candidates and four were one sentence with
    the threshold moved, which is how an account teaches people to scroll past it. These
    are claims of different SHAPES — a single match, a season-long floor, a venue split,
    one league against another — so two of them cannot read as each other. The arithmetic
    and the reasoning are in oddities.py; this is the database half.

    PUBLIC, FOR THE SAME REASON /calibration IS. It lists no selections. Every record here
    is about matches already played, so there is nothing in it anybody could act on and
    nothing that gives away who is on Saturday's board — which is the thing people pay
    for. Naming clubs is safe precisely because none of these is a tip.

    SERVED FROM A SCREEN, ALWAYS. It walks every team's whole match record, which is the
    single most expensive shape of query on this site and the one that cost the home page
    a week of 90-second loads (#277). It is rebuilt twice a day with the other screens and
    read from cache the rest of the time; the records it reports change when the data does
    and not otherwise, so a cached answer is also the correct answer.

    THE TEAM MEMO IS PROJECTED AND THAT IS FINE HERE. _browse_base holds team_id, name,
    league_id and real_matches, which is exactly what every finding reads. A side with no
    real games brings nothing, which is the intended outcome — see rule 2 in oddities.py.
    """
    if _cache_ok():
        return await _screen("oddities")
    base = await _browse_base()
    leagues = {lid: l.get("name", "") for lid, l in base["leagues"].items()}
    meta = {lid: {"country": m.get("country", ""), "tier": m.get("tier"),
                  "name": m.get("name", "")}
            for lid, m in COMPETITION_META.items()}
    # THE CLUB OF THE DAY NEEDS A DAY, and it comes from the clock here rather than from
    # the browser so that the screen, the Telegram post and the X draft all name the same
    # club on the same date. An ordinal rather than a weekday: the pool runs to hundreds,
    # and anything that wrapped weekly would show seven clubs for ever.
    day_index = datetime.now(timezone.utc).date().toordinal()
    return oddities.survey(list(base["by_id"].values()), leagues, meta,
                           day_index=day_index)


@api_router.get("/best-bets")
async def best_bets(user: dict = Depends(get_current_user)):
    # takes no parameters and runs three full team scans, so it is always served cached
    if _cache_ok():
        return await _screen("best_bets")
    chase = await _chase_board(within_days=7, limit=1)
    strk = await streaks(league_id="all", side="overall", window=5, min_hits=5,
                         threshold=None, min_line=3, within_days=None, user=user)
    mism = await _all_mismatches(within_days=None, limit=1)
    return {"chase": chase[0] if chase else None,
            "streak": strk[0] if strk else None,
            "mismatch": mism[0] if mism else None}


# Rows per section in the full markdown report. The old 40/60 caps silently dropped
# whole leagues off the bottom of globally-sorted tables.
EXPORT_ROWS = 250


def _streak_line_label(row: dict) -> str:
    """How the angle reads on a betting slip.

    A match-total angle is derived from ONE team's recent games, not from this
    fixture, so the source team is named. Without it the same fixture can show an
    over and an under total — each true of a different side — and read as the model
    contradicting itself."""
    line = f"under {row['line']}" if row["direction"] == "under" else f"{row['line']}+"
    # A SHOTS RUN IS NOT A SLIP, so it does not get slip wording. Nothing here fetches a
    # shots market and _streak_projection refuses to price one, so naming a bet would
    # promise a wager this app cannot stand behind. It reads as the observation it is.
    if row["subject"] in STREAK_SHOT_KEYS:
        who = row.get("name") or "the side"
        if row["subject"] == "shots_match":
            return f"match total {line} shots (via {who}'s games)"
        faced = " faced" if row["subject"] == "shots_conceded" else ""
        return f"{who} {line} shots{faced}"
    if row["subject"] == "match":
        return f"match total {line} (via {row['name']}'s games)"
    if row["subject"] == "conceded":
        # THE SLIP NAMES THE OTHER TEAM, because that is the bet. The run belongs to the
        # defence and the wager belongs to whoever is playing them, and a label reading
        # "Brighton team corners 5+" off a Brighton CONCEDED streak would be the exact
        # opposite of the angle — backing the side that has been kept quiet.
        opp = row.get("opponent") or "opponent"
        return f"{opp} team corners {line} (vs {row['name']}, who keep conceding)"
    return f"{row['name']} team corners {line}"


def _streak_record(row: dict) -> str:
    voids = f" +{row['voids']} void" if row.get("voids") else ""
    return f"{row['hits']}/{row.get('settled', row['window'])}{voids}"


# A snapshot outlives the run that made it and is graded much later, so the tolerance
# is tighter than a screen's: a little over one sync cycle, not two.
SNAPSHOT_MAX_AGE_HOURS = 14


class StreakSnapshotBody(BaseModel):
    """Which streaks went out, so the results post afterwards can be honest."""
    tag: Optional[str] = None       # defaults to today; the label the results are read back by
    days: int = 3                   # horizon the posted board covered
    limit: int = 8
    # WHICH CARD THIS FREEZE IS FOR — "midweek" or "weekend". Given one, the window comes
    # from the card rather than from `days`, and `qualified` is set only for rows INSIDE it.
    #
    # Without this the snapshot and the card disagree about what was published: a Monday
    # freeze reaching four days ahead also sweeps up Monday evening's own fixtures, which
    # the midweek card (Tuesday to Thursday) never shows. Marking those qualified would put
    # picks in the record that no member ever saw.
    card: Optional[str] = None


@api_router.post("/streaks/snapshot")
async def snapshot_streaks(body: StreakSnapshotBody, token: Optional[str] = None,
                           user: dict = Depends(get_current_user)):
    """Freeze the streaks as posted, before the games are played.

    THIS IS WHAT MAKES A RESULTS POST HONEST, and it is not optional.

    A streak row only appears while the run is alive: a team that misses drops out of
    the board entirely. So settling "the streaks" against the board as it looks AFTER
    the weekend reads only the survivors, and would publish something like "5 of 5
    landed" every single week — not because the model is perfect, but because the
    losers are no longer in the list being counted. That is survivorship bias, and on a
    page selling a subscription it is the difference between a record and an
    advertisement.

    Snapshotting first is the same fix `_snapshot_daily_picks` applies to the daily
    picks, for the same reason: what was claimed has to be written down before the
    outcome is known, or the claim cannot be graded.

    Idempotent per tag. Re-running on the same day returns the existing snapshot rather
    than replacing it — a snapshot that could be rewritten after kick-off would be no
    snapshot at all.

    SELF-LIMITING on stale data, like /sync/if-stale: it refuses rather than freezing a
    board built from old numbers. A snapshot is graded weeks later by people who cannot
    see how fresh it was, so a stale one does not merely go unused — it quietly becomes
    part of a published record. Refusing is reported, not raised: the caller is a
    scheduled job, and a skipped Friday is a fact to log, not a crash.
    """
    _check_tools_token(token)
    tag = body.tag or datetime.now(timezone.utc).date().isoformat()
    existing = await db.streak_snapshots.find_one({"_id": tag}, {"_id": 0})
    if existing:
        return {"status": "exists", "tag": tag, **existing}

    now_ = datetime.now(timezone.utc)
    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    age_h = None
    if newest and newest[0].get("synced_at"):
        try:
            age_h = round((now_ - datetime.fromisoformat(newest[0]["synced_at"])).total_seconds() / 3600, 1)
        except Exception:
            age_h = None
    if age_h is None or age_h > SNAPSHOT_MAX_AGE_HOURS:
        return {"status": "stale", "tag": tag, "data_age_hours": age_h,
                "max_age_hours": SNAPSHOT_MAX_AGE_HOURS, "entries": []}

    # THE WHOLE BOARD IS STILL FROZEN, and each row now records whether the angle panel
    # would have published it. Two reasons it is done this way round rather than freezing
    # only the qualifiers:
    #
    #   The broad record does not break. It is the longest-running thing this site has and
    #   narrowing what gets written down would end it and start another.
    #
    #   The tightened rule becomes gradeable AT ALL. Its bar depends on how leaky the
    #   opponent was on the day, and that number moves every time the league plays — so it
    #   cannot be reconstructed afterwards without quietly using games that had not been
    #   played yet. Written down now or never knowable.
    # THE CARD'S OWN WINDOW WHEN ONE IS NAMED. A Monday freeze reaching Thursday also
    # sweeps up Monday evening's fixtures, which the midweek card never shows — so the
    # window decides `qualified`, and `days` only decides how far the scan looks.
    window = None
    if body.card in angle_of_day.CARDS:
        window = angle_of_day.card_window(
            body.card, datetime.fromisoformat(tag).date())
    rows = await _angle_rows(within_days=body.days)
    entries = []
    for r in rows[:max(1, min(body.limit, 25))]:
        nf = r.get("next_fixture") or {}
        if not nf.get("fixture_id"):
            continue        # nothing to grade it against later
        support = r.get("support") or {}
        entries.append({
            "team_id": r["team_id"], "name": r["name"], "league_id": r["league_id"],
            "line": r["line"], "direction": r["direction"], "subject": r["subject"],
            # HOW LONG IT HAD BEEN GOING, WRITTEN DOWN WITH THE CLAIM.
            #
            # `hits`/`window` were stored and the RUN was not, so the record could say the
            # site called 4+ and nothing about whether that rested on a side scraping four
            # of five or one that had cleared it nine straight. Those are different claims
            # and the record was presenting them identically.
            #
            # It has to be frozen here for the same reason everything else is: a run is
            # alive only until it breaks, so counting it back afterwards reads the run as
            # it ended rather than as it stood when the call was made.
            "hits": r["hits"], "window": r["window"],
            "settled": r.get("settled") or r["window"],
            "voids": r.get("voids") or 0,
            "streak_len": (r.get("streak") or {}).get("length") or 0,
            # How much season the run sits inside — five of five from a side with five
            # games on file is its whole record, not form within one.
            "games": r.get("real_samples") or 0,
            "fixture_id": nf["fixture_id"], "kickoff": nf.get("date"),
            "opponent": nf.get("opponent"), "is_home": nf.get("is_home"),
            # WHETHER THIS WAS A CUP TIE, FROZEN WITH THE CLAIM.
            #
            # A cross-league pick rests on weaker corroboration than a domestic one — the
            # opponent's conceded rate was measured in a different league — and whether
            # that costs anything is a question only the record can eventually answer. It
            # can only answer it if the flag was written down at the time: deriving it
            # afterwards from a fixture list that has since been resynced is exactly the
            # survivorship problem the whole snapshot exists to avoid. Top-level rather
            # than only inside `support`, so the split is one query rather than a scan.
            "cross_league": bool(nf.get("cross_league")),
            # The evidence as it stood BEFORE kick-off, and the verdict that followed from
            # it. `qualified` is stored rather than recomputed for the same reason the rest
            # of the snapshot is: a bar re-applied later is a bar applied to different data.
            "support": support,
            "prob": support.get("prob"),
            **_frozen_price(r),
            # ON THE CARD, which is a stricter question than clearing the bar: a row can
            # qualify and still fall outside the window this card covers, and a pick nobody
            # was shown is not a claim the site made.
            "qualified": angle_of_day.qualifies(r) and (
                window is None
                or (angle_of_day.london_day(nf.get("date")) or "") >= window[0].isoformat()
                and (angle_of_day.london_day(nf.get("date")) or "") <= window[1].isoformat()),
            "card": body.card,
            # WHICH ARGUMENT LET IT THROUGH. "10 in a row" and "6 in a row against a
            # defence conceding 7.1" are different claims, and a record that cannot tell
            # them apart cannot later say which kind of pick has been working. Frozen with
            # the row for the same reason the rest is: the route depends on numbers that
            # move every time the league plays.
            "route": angle_of_day.qualifying_route(r),
        })
    doc = {"tag": tag, "created_at": datetime.now(timezone.utc).isoformat(),
           "days": body.days, "entries": entries}
    await db.streak_snapshots.insert_one({"_id": tag, **doc})
    return {"status": "created", **doc}


def _grade_entries(entries: List[dict], teams: Dict[str, dict]) -> List[dict]:
    """Settle snapshot entries against synced match data.

    ONE IMPLEMENTATION, used by the private per-tag endpoint and the public record. Two
    copies of settlement would eventually disagree, and the disagreement would be between
    what the tools report and what the public page claims — the worst possible pair.
    """
    out = []
    for e in entries:
        team = teams.get(e["team_id"]) or {}
        played = None
        for m in (team.get("real_matches") or []):
            # The graded game is the one against the opponent that was upcoming. Matched
            # on opponent AND on being at or after the kick-off we recorded, so a repeat
            # fixture earlier in the season cannot be graded in its place.
            if m.get("opponent") != e.get("opponent"):
                continue
            if e.get("kickoff") and (m.get("date") or "") < e["kickoff"][:10]:
                continue
            played = m
            break
        if not played:
            out.append({**e, "result": "pending", "value": None})
            continue
        value = streak_value(played, e["subject"])
        out.append({**e, "result": settle_streak_leg(value, e["line"], e["direction"]),
                    "value": value, "played_at": played.get("date")})
    return out


def _tally(rows: List[dict]) -> dict:
    """Counts, and a hit rate that refuses to exist without settled games.

    `hit_rate` is None rather than 0 on an empty set. Zero would render as "0%" — a
    claim about a record that has not been made yet — and the page has to be able to
    tell "nothing settled" apart from "everything missed".
    """
    landed = sum(1 for r in rows if r["result"] == WIN)
    missed = sum(1 for r in rows if r["result"] == LOSS)
    settled = landed + missed

    # UNITS, AND ONLY OVER THE ROWS THAT CAN CARRY THEM.
    #
    # A win at an unknown price has no computable return, so settlement.pick_profit answers
    # None rather than 0 — counting it as zero would quietly understate a winning record,
    # and inventing a price would inflate it. Either way the number stops meaning anything.
    #
    # So `priced` and `unpriced` ride along beside `units`. A caller can then say "+6.7u
    # from 4 of 4" only when all four were priced, and otherwise say nothing about units
    # rather than publishing a total computed over some unstated subset. That distinction
    # is the entire reason this is safe to put on a graphic.
    units, priced, unpriced = 0.0, 0, 0
    for r in rows:
        if r["result"] not in (WIN, LOSS):
            continue
        # A PRICE IS REQUIRED FOR EITHER RESULT, and that asymmetry was the bug.
        #
        # pick_profit is right that a LOSS is price-independent: one lost bet is -1u
        # whatever the odds were. But that is a fact about a single bet, not about a
        # total. Aggregating it meant a set with no stored prices counted every loss at
        # -1u and discarded every win as unpriced — so `units` became "minus the number
        # of losses" and the ROI pinned at exactly -100%.
        #
        # Seen on the combined board's own history: 35 landed, 33 missed, and the report
        # printed -33.00u over 33 "priced" claims. The 33 were precisely the losses and
        # the 35 excluded were precisely the wins. Not one row carried a price. A reader
        # would have taken that as the board losing a third of a stake per bet.
        #
        # So the price gates both sides. A claim with no price is unpriced whatever
        # happened, `priced` counts only claims whose return is actually computable, and
        # a set with no prices reports units as None — which the callers already render
        # as "nothing to say about units" rather than as zero.
        if not r.get("price"):
            unpriced += 1
            continue
        p = settlement.pick_profit(
            settlement.WON if r["result"] == WIN else settlement.LOST, r.get("price"))
        if p is None:
            unpriced += 1
            continue
        units += p * float(r.get("stake") or 1.0)
        priced += 1
    return {
        "landed": landed, "missed": missed, "settled": settled,
        "voided": sum(1 for r in rows if r["result"] == VOID),
        "pending": sum(1 for r in rows if r["result"] == "pending"),
        "hit_rate": round(landed / settled * 100, 1) if settled else None,
        "units": round(units, 2) if priced else None,
        "priced": priced, "unpriced": unpriced,
    }


def claim_key(e: dict) -> tuple:
    """What makes two frozen entries the same claim.

    Lives here, beside _grade_entries and _tally, because the page, the per-board
    breakdown and history_export all have to agree about it. They did not: the export
    was written later, read the same collections, and counted per snapshot — see
    one_claim_per_fixture.
    """
    return (e.get("fixture_id"), e.get("team_id"), e.get("line"),
            e.get("direction"), e.get("subject"))


def one_claim_per_fixture(snaps: List[dict]) -> List[tuple]:
    """[(tag, entry)] with each claim kept once, from the NEWEST snapshot holding it.

    EVERY BOARD IS FROZEN DAILY OVER A MULTI-DAY HORIZON — seven days for the quick scan
    and perfect games, three for projections, and the streak card's own window — so the
    same fixture is written down again every morning until it kicks off. Counted once per
    snapshot, a Saturday game frozen from the Sunday before lands in the rate seven times.

    That is not a cosmetic double count. It weights whichever fixtures sat longest in the
    window, which are the ones frozen furthest ahead and not a random sample of anything,
    and no figure in the output would reveal it.

    NEWEST WINS: the claim as it last stood before kick-off is the one that was on screen
    when the game started, and an earlier freeze may carry a different line or a smaller
    sample.
    """
    seen, out = set(), []
    for s in sorted(snaps, key=lambda x: x.get("tag") or "", reverse=True):
        for e in (s.get("entries") or []):
            k = claim_key(e)
            if k in seen:
                continue
            seen.add(k)
            out.append((s.get("tag"), e))
    return out


async def _teams_for(entries: List[dict]) -> Dict[str, dict]:
    """The played games needed to settle these entries, and nothing else.

    WITHOUT THE OTHER TWO MATCH ARRAYS. A team document holds `history_matches` (forty),
    `real_matches` (the last twenty of those) and `matches` (a copy of the twenty), so
    two thirds of it is duplicate — and _grade_entries reads `real_matches` and nothing
    more. This was fetching all three for every team on every board, which is most of why
    the Results page answered 502: the one page that says whether a board is worth
    following could not be opened.
    """
    ids = [e.get("team_id") for e in entries if e.get("team_id")]
    ids = list(set(ids))
    if not ids:
        return {}
    return {t["team_id"]: t for t in
            await db.teams.find({"team_id": {"$in": ids}},
                                {"_id": 0, "team_id": 1,
                                 "real_matches": 1}).to_list(2000)}


class MismatchSnapshotBody(BaseModel):
    """Which mismatches the board was showing, so they can be graded later."""
    tag: Optional[str] = None       # defaults to today; the label results are read back by
    days: int = 7                   # horizon the board covered
    limit: int = 80


@api_router.post("/mismatches/snapshot")
async def snapshot_mismatches(body: MismatchSnapshotBody, token: Optional[str] = None,
                              user: dict = Depends(get_current_user)):
    """Freeze the mismatch board, which is the one board no record exists for.

    THE GAP THIS CLOSES IS NAMED IN history_export.py: "the mismatch board as a board.
    Its evidence survives per streak row; the board's own ranking does not." A board here
    is computed from the CURRENT team records, so once a fixture is played its row is
    gone and cannot be rebuilt — the averages behind it have moved, and the game being
    graded is now inside them.

    Until now the only thing that could be said about this board was a walk-forward
    REPLAY: what the filter would have shown, settled afterwards. That is a different and
    weaker claim than a record, for the reason measure_calibration.py already gives — a
    replay is large and is not what anybody was shown, and quoting one as the other is the
    mistake. From today there is a record instead.

    SAMPLE QUALITY IS FROZEN WITH THE ROW, and it has to be. _all_mismatches applies NO
    minimum game count, while BOARD_MIN_MISMATCH_GAMES gates the fixture-board angles at
    six — so this board ships a side whose "8.0 corners a game" is one match alongside one
    built on ten, and prints them identically. Which of those two kinds of row actually
    wins is a question only the record can answer, and only if the sample was written down
    while it was still true. Counting the games afterwards reads a pool that has since
    grown.

    THE LEAGUE AVERAGE TOO. Both sides of a mismatch must clear it by MISMATCH_EDGE, and
    it moves every time the league plays — so the margin a row qualified by is knowable
    now or never.

    Idempotent per tag, and stale-data-refusing, for the reasons given on
    snapshot_streaks: a snapshot that could be rewritten after kick-off would be no
    snapshot at all, and a stale one does not go unused, it quietly becomes part of a
    published record.

    `direction` and `subject` are stored on every entry although a mismatch is always a
    team over. That is what lets _grade_entries settle these with the SAME implementation
    the streak record uses, rather than a second copy that would eventually disagree with
    it about what a win is.
    """
    _check_tools_token(token)
    tag = body.tag or datetime.now(timezone.utc).date().isoformat()
    existing = await db.mismatch_snapshots.find_one({"_id": tag}, {"_id": 0})
    if existing:
        return {"status": "exists", "tag": tag, "entries": len(existing.get("entries") or [])}

    now_ = datetime.now(timezone.utc)
    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    age_h = None
    if newest and newest[0].get("synced_at"):
        try:
            age_h = round((now_ - datetime.fromisoformat(newest[0]["synced_at"])).total_seconds() / 3600, 1)
        except Exception:
            age_h = None
    if age_h is None or age_h > SNAPSHOT_MAX_AGE_HOURS:
        return {"status": "stale", "tag": tag, "data_age_hours": age_h,
                "max_age_hours": SNAPSHOT_MAX_AGE_HOURS, "entries": 0}

    rows = await _all_mismatches(within_days=body.days, limit=max(1, min(body.limit, 200)))
    entries = []
    for r in rows:
        nf = r.get("next_fixture") or {}
        if not nf.get("fixture_id"):
            continue        # nothing to grade it against later
        ev = r.get("evidence") or {}
        team_ev, opp_ev = ev.get("team") or {}, ev.get("opponent") or {}
        entries.append({
            "team_id": r["team_id"], "name": r["name"], "league_id": r["league_id"],
            "league_name": r.get("league_name"),
            # A mismatch is always a team over; stored so settlement is shared, not forked.
            "line": r["line"], "direction": "over", "subject": "team",
            "lambda": r["lambda"], "prob": r.get("prob"), "fair_odds": r.get("fair_odds"),
            **_frozen_price(r),
            "team_for": r.get("team_for"), "opp_conceded": r.get("opp_conceded"),
            # The sample each average rested on, and which venue pool it came from. A row
            # whose venue_used fell back to pooled is a weaker claim than one measured at
            # the venue it is about to be played at, and nothing could tell them apart.
            "team_games": team_ev.get("games"), "team_venue_used": team_ev.get("venue_used"),
            "team_recent": team_ev.get("recent") or [],
            "opp_games": opp_ev.get("games"), "opp_venue_used": opp_ev.get("venue_used"),
            "opp_recent": opp_ev.get("recent") or [],
            "games": r.get("real_samples") or 0,
            "fixture_id": nf["fixture_id"], "kickoff": nf.get("date"),
            "opponent": nf.get("opponent"), "is_home": nf.get("is_home"),
            "cross_league": bool(nf.get("cross_league")),
        })
    doc = {"tag": tag, "created_at": now_.isoformat(), "days": body.days,
           "entries": entries}
    await db.mismatch_snapshots.insert_one({"_id": tag, **doc})
    return {"status": "created", "tag": tag, "entries": len(entries)}


#: Which side of a fixture a value-board group is a claim about, and how to settle it.
#:
#: `total` SETTLES AS subject "match" ANCHORED ON THE HOME TEAM. _grade_entries finds the
#: played game inside one team's real_matches, so a match total still needs a team to look
#: in — and streak_value(m, "match") reads corners_for + corners_against off that row, so
#: either side gives the same number. Home is picked so the choice is not arbitrary per row.
VALUE_GROUP_SUBJECT = {"home": "team", "away": "team", "total": "match"}


def value_snapshot_entry(a: dict) -> Optional[dict]:
    """One qualifying value angle, frozen in the shape _grade_entries settles.

    THE PRICE IS FROZEN HERE AND NOWHERE ELSE IN THIS FAMILY. Every other snapshot stores
    the model's claim — a line, a probability, a fair price — and _tally reports `units`
    as unavailable because a win at an unknown price has no computable return. A value
    claim is different in kind: it is "this price is wrong", so the price IS the claim.
    Freezing it is what makes this the one board whose record can honestly carry units,
    and omitting it would leave a board whose entire premise could never be graded.

    THE LINE IS ALREADY THE PLUS-LINE AND MUST NOT BE CONVERTED AGAIN. build_markets holds
    4.5 and prices P(X >= 5), value_rows has already run plus_line over it, and
    settle_streak_leg compares `value >= line` — so 5 arrives here and 5 is what settles.
    Converting a second time would grade every claim one corner adrift, in the direction
    that flatters it. Hence the isinstance check: a float reaching this is the un-converted
    market line and is refused rather than rounded into a plausible-looking answer.
    """
    group = a.get("group")
    subject = VALUE_GROUP_SUBJECT.get(group)
    line = a.get("line")
    if subject is None or not isinstance(line, int) or isinstance(line, bool):
        return None
    home_id, away_id = a.get("home_team_id"), a.get("away_team_id")
    if group == "away":
        team_id, opponent, is_home = away_id, a.get("home_name"), False
    else:
        team_id, opponent, is_home = home_id, a.get("away_name"), True
    if not team_id or not a.get("fixture_id"):
        return None
    return {
        "team_id": team_id, "name": a.get("subject"),
        "league_id": a.get("league_id"), "league_name": a.get("league_name"),
        "line": line, "direction": "over", "subject": subject,
        "group": group, "market_key": a.get("key"),
        # the claim, as it stood
        "prob": a.get("prob"), "fair_odds": a.get("fair_odds"),
        "price": a.get("book_odds"), "ev": a.get("ev"),
        "price_source": a.get("odds_source"), "stake": 1.0,
        "fixture_id": a.get("fixture_id"), "kickoff": a.get("kickoff"),
        "opponent": opponent, "is_home": is_home,
        "match": a.get("match"),
    }


def value_entry_id(e: dict) -> str:
    """The identity a frozen claim is remembered by: one market on one fixture.

    Per MARKET, not per fixture, for the same reason `dedup_key` is: a game can carry a
    5+ claim and a match-total claim, and they win and lose separately. Keyed on
    `market_key` rather than on group and line because that is the string the price was
    actually read under, so a claim and the quote behind it cannot drift apart.
    """
    return f"{e.get('fixture_id')}:{e.get('market_key')}"


class ValueSnapshotBody(BaseModel):
    """Which positive-EV angles the board was showing, so they can be graded later.

    `days` AND `min_ev` DEFAULT TO None AND ARE RESOLVED IN THE ENDPOINT, not written here
    as BOT_VALUE_DAYS and BOT_VALUE_MIN_EV. A Pydantic class-body default is evaluated at
    IMPORT time, and both constants are defined several hundred lines below this — so
    naming them here is a NameError on module load, which takes the whole backend down on
    deploy rather than failing the one endpoint. CI caught exactly that: 90 collection
    errors and every server-importing test gone. Resolving at call time also keeps one
    source of truth for the numbers, which hardcoding them here would not.
    """
    tag: Optional[str] = None
    days: Optional[int] = None
    min_ev: Optional[float] = None
    limit: int = 60


@api_router.post("/value/snapshot")
async def snapshot_value(body: ValueSnapshotBody, token: Optional[str] = None,
                         user: dict = Depends(get_current_user)):
    """Freeze the positive-EV board — the fourth of four, and the one that most needed it.

    WHY THIS WAS THE GAP. Streaks, mismatches, perfect games and projections all freeze
    their claims before kick-off and are graded afterwards, which is what lets
    /results/boards say whether a kind of reasoning pays. The value board had none of it,
    so no positive-EV claim this site has ever made has been graded as a board claim —
    and it is the board whose output is about to be published.

    A RECORD THAT DEPENDS ON SOMEBODY REMEMBERING TO LOG EACH BET IS NOT A RECORD. That
    is what /angles/posted is for and it is the right tool for a bet actually placed, but
    it is a manual act: miss a loser and the published rate is wrong in the flattering
    direction, and no reader can tell that from discipline. Freezing the board removes the
    question — what was claimed is what was stored, before the games.

    IT CANNOT BE REPLAYED, and less so than any of the others. A value row exists only
    while the price does: prices move, FEED_PRICE_STALE_HOURS drops them after twelve
    hours, and the provider serves pre-match markets only — so once a game kicks off the
    number the claim was made against is gone for good. Written down now or not knowable.

    ONE ENTRY PER ANGLE, NOT PER FIXTURE, because a value claim is about a market and a
    game can carry several. The other boards freeze one row per team per fixture; here
    the same fixture legitimately produces a 5+ claim and a match-total claim, and they
    win and lose separately.

    IT ACCUMULATES THROUGH THE DAY RATHER THAN FREEZING ONCE, and this is the one place
    this family of endpoints deliberately differs. The other four freeze a model that is a
    function of synced data: it is the same board at 07:00 and at 19:00, so taking it twice
    would add nothing and the second call is correctly refused. This board is a function of
    PRICES, which arrive hourly — corner markets open through matchday, and a fetch at noon
    routinely prices fixtures that had no market at all that morning. A once-a-day freeze
    on a date tag would therefore have recorded whatever the first run of the day happened
    to see and locked the rest out: on the hourly odds cron that is the 00:17 pass, before
    a single book has opened.

    So a repeat call ADDS the claims that are new since the last one and never touches one
    already stored. Each claim is frozen at the price it was FIRST claimable at, which is
    the number somebody reading the message could have taken. Re-freezing at a better price
    later would flatter the record, and at a worse one would misreport the claim, so a
    stored entry is immutable — `VALUE_RESEND_EV_GAIN` governs whether an improved edge is
    worth MENTIONING again, not whether the record gets rewritten.

    A claim is never added for a game already under way: value_board marks those
    `kicked_off` and value_rows keeps only `ok`, so what accumulates is always pre-match.

    Stale-refusing for the reasons on snapshot_streaks. Not safe against two concurrent
    calls on a tag that does not exist yet — the odds workflow's `concurrency` group is
    what prevents that, as it does for the fetch it hangs off.
    """
    _check_tools_token(token)
    tag = body.tag or datetime.now(timezone.utc).date().isoformat()
    now_ = datetime.now(timezone.utc)
    existing = await db.value_snapshots.find_one({"_id": tag}, {"_id": 0})
    kept = list((existing or {}).get("entries") or [])
    seen = {value_entry_id(e) for e in kept}

    age_h = await _data_age_hours()
    if age_h is None or age_h > SNAPSHOT_MAX_AGE_HOURS:
        return {"status": "stale", "tag": tag, "data_age_hours": age_h,
                "max_age_hours": SNAPSHOT_MAX_AGE_HOURS,
                "entries": len(kept), "added": 0}

    floor = BOT_VALUE_MIN_EV if body.min_ev is None else float(body.min_ev)
    window = BOT_VALUE_DAYS if body.days is None else max(1, int(body.days))
    # A SNAPSHOT STATES ONE FLOOR, so it cannot be extended at another. The results
    # endpoint reports `min_ev` as the bar every claim in the tag cleared; adding rows at
    # 2% to a board stored as 5% would make that sentence false about half of them, and
    # nothing in the output would show it. Refused rather than blended or silently
    # restated — use a different tag for a different floor.
    if existing is not None and float(existing.get("min_ev", floor)) != floor:
        return {"status": "floor_mismatch", "tag": tag,
                "stored_min_ev": existing.get("min_ev"), "min_ev": floor,
                "entries": len(kept), "added": 0}

    rows = await value_board(within_days=window, min_ev=floor,
                             limit=max(1, min(body.limit, 200)), ladder=True,
                             response=None, user={})
    angles = [a for a in bot_cards.value_rows(rows, min_ev=floor)
              if not a.get("reference")]
    added, dropped, repeats = [], 0, 0
    for a in angles:
        e = value_snapshot_entry(a)
        if e is None:
            dropped += 1
            continue
        eid = value_entry_id(e)
        if eid in seen:
            repeats += 1
            continue
        seen.add(eid)
        # WHEN, not just what. On a board that fills up over a day, a claim frozen at
        # 07:00 and one frozen at 14:00 are different claims about different prices, and
        # the doc's single `created_at` cannot say which is which.
        e["seen_at"] = now_.isoformat()
        added.append(e)

    entries = kept + added
    if existing is None:
        await db.value_snapshots.insert_one(
            {"_id": tag, "tag": tag, "created_at": now_.isoformat(),
             "updated_at": now_.isoformat(),
             "days": window, "min_ev": floor, "entries": entries})
        status = "created"
    elif added:
        # $push rather than writing `entries` back wholesale: the stored claims are never
        # the thing being changed, and a full rewrite could lose one to a read that raced.
        await db.value_snapshots.update_one(
            {"_id": tag}, {"$push": {"entries": {"$each": added}},
                           # The WIDEST window any pass read, not the first one's: `days`
                           # describes how far ahead the stored claims can reach, and a
                           # later pass looking further makes the first number too small.
                           # (Unlike the floor, a wider reach adds games rather than
                           # lowering the bar, so it cannot make a stored claim untrue.)
                           "$set": {"updated_at": now_.isoformat(),
                                    "days": max(int(existing.get("days") or 0), window)}})
        status = "extended"
    else:
        status = "unchanged"
    priced = sum(1 for e in entries if isinstance(e.get("price"), (int, float)))
    return {"status": status, "tag": tag, "entries": len(entries),
            "added": len(added), "already_frozen": repeats,
            "priced": priced, "games": len({e["fixture_id"] for e in entries}),
            # A claim that could not be shaped for settlement is reported, not swallowed:
            # it would otherwise look identical to a board that found nothing there.
            "unshapeable": dropped}


@api_router.get("/value/snapshot/{tag}/results")
async def value_snapshot_results(tag: str, token: Optional[str] = None,
                                 user: dict = Depends(get_current_user)):
    """How the positive-EV claims in a snapshot actually landed.

    Same settlement as the rest, and the one tally in this family that can report `units`
    for every settled row, because the price was frozen with the claim.
    """
    _check_tools_token(token)
    snap = await db.value_snapshots.find_one({"_id": tag}, {"_id": 0})
    if not snap:
        raise HTTPException(status_code=404, detail=f"no value snapshot tagged {tag}")
    out = _grade_entries(snap["entries"], await _teams_for(snap["entries"]))
    return {"tag": tag, "created_at": snap.get("created_at"), "days": snap.get("days"),
            "min_ev": snap.get("min_ev"), "results": out, **_tally(out)}


class PerfectSnapshotBody(BaseModel):
    """Which perfect games the board was showing, so they can be graded later."""
    tag: Optional[str] = None
    days: int = 7
    limit: int = 60


@api_router.post("/perfect-games/snapshot")
async def snapshot_perfect(body: PerfectSnapshotBody, token: Optional[str] = None,
                           user: dict = Depends(get_current_user)):
    """Freeze the perfect-games board — the third of three, and the last with no record.

    THE SAME ARGUMENT AS THE OTHER TWO. A board here is computed from the current team
    records, so the moment a fixture kicks off its row is gone and cannot be rebuilt: the
    streak that qualified it has either continued or broken, the mismatch averages have
    moved, and the opponent's leak count now includes the game being graded.

    IT IS THE ONE THAT CAN LEAST AFFORD TO BE REPLAYED, because its whole claim is that
    THREE things agreed on the day — a run, a mismatch, and an opponent who actually
    gives that line up. Each leg rests on numbers that move every week, so a replay would
    be reconstructing three moving quantities at once and calling the result what the
    board said. Written down now or not knowable.

    Idempotent per tag and stale-refusing, for the reasons on snapshot_streaks.

    `direction` and `subject` ride on every entry so _grade_entries settles these with the
    same implementation the public record uses — a perfect game is a team over on the
    streak's own line, which is the leg that gets bet.
    """
    _check_tools_token(token)
    tag = body.tag or datetime.now(timezone.utc).date().isoformat()
    existing = await db.perfect_snapshots.find_one({"_id": tag}, {"_id": 0})
    if existing:
        return {"status": "exists", "tag": tag, "entries": len(existing.get("entries") or [])}

    now_ = datetime.now(timezone.utc)
    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    age_h = None
    if newest and newest[0].get("synced_at"):
        try:
            age_h = round((now_ - datetime.fromisoformat(newest[0]["synced_at"])).total_seconds() / 3600, 1)
        except Exception:
            age_h = None
    if age_h is None or age_h > SNAPSHOT_MAX_AGE_HOURS:
        return {"status": "stale", "tag": tag, "data_age_hours": age_h,
                "max_age_hours": SNAPSHOT_MAX_AGE_HOURS, "entries": 0}

    rows = await perfect_games(within_days=body.days,
                               limit=max(1, min(body.limit, 200)), user={})
    entries = []
    for r in (rows if isinstance(rows, list) else (rows.get("rows") or [])):
        nf = r.get("next_fixture") or {}
        if not nf.get("fixture_id"):
            continue
        st = r.get("streak") or {}
        mm = r.get("mismatch") or {}
        # `opp_leak` IS THE KEY perfect_games EMITS. This read guessed at "opponent" and
        # "leak", matched neither, and froze {} into the third leg on every row — which
        # is the one leg that cannot be recovered afterwards, because the opponent's leak
        # count now contains the game being graded. It failed silently and looked exactly
        # like a board with no leak evidence, so nothing downstream could notice.
        lk = r.get("opp_leak") or {}
        entries.append({
            "team_id": r["team_id"], "name": r["name"], "league_id": r.get("league_id"),
            "league_name": r.get("league_name"),
            "line": st.get("line") or r.get("line"),
            "direction": "over", "subject": "team",
            # all three legs as they stood, because the claim is that they AGREED
            "streak": st, "mismatch": mm, "opponent_leak": lk,
            "prob": (r.get("projection") or {}).get("prob"),
            "lambda": (r.get("projection") or {}).get("lambda"),
            "fair_odds": (r.get("projection") or {}).get("fair_odds"),
            **_frozen_price(r),
            "games": r.get("real_samples") or 0,
            "fixture_id": nf["fixture_id"], "kickoff": nf.get("date"),
            "opponent": nf.get("opponent"), "is_home": nf.get("is_home"),
            "cross_league": bool(nf.get("cross_league")),
        })
    await db.perfect_snapshots.insert_one(
        {"_id": tag, "tag": tag, "created_at": now_.isoformat(),
         "days": body.days, "entries": entries})
    return {"status": "created", "tag": tag, "entries": len(entries)}


@api_router.get("/perfect-games/snapshot/{tag}/results")
async def perfect_snapshot_results(tag: str, token: Optional[str] = None,
                                   user: dict = Depends(get_current_user)):
    """How the perfect games in a snapshot actually landed. Same settlement as the rest."""
    _check_tools_token(token)
    snap = await db.perfect_snapshots.find_one({"_id": tag}, {"_id": 0})
    if not snap:
        raise HTTPException(status_code=404, detail=f"no perfect-games snapshot tagged {tag}")
    out = _grade_entries(snap["entries"], await _teams_for(snap["entries"]))
    return {"tag": tag, "created_at": snap.get("created_at"), "days": snap.get("days"),
            "results": out, **_tally(out)}


@api_router.get("/mismatches/snapshot/{tag}/results")
async def mismatch_snapshot_results(tag: str, token: Optional[str] = None,
                                    user: dict = Depends(get_current_user)):
    """How the mismatches in a snapshot actually landed.

    Same settlement as the streak record — _grade_entries against synced match data, not
    a fresh scan of the board. An entry whose game has not been played, or not yet synced,
    comes back `pending` rather than being dropped, so a partial week reads as partial
    rather than as a shorter list of wins.
    """
    _check_tools_token(token)
    snap = await db.mismatch_snapshots.find_one({"_id": tag}, {"_id": 0})
    if not snap:
        raise HTTPException(status_code=404, detail=f"no mismatch snapshot tagged {tag}")
    out = _grade_entries(snap["entries"], await _teams_for(snap["entries"]))
    return {"tag": tag, "created_at": snap.get("created_at"), "days": snap.get("days"),
            "results": out, **_tally(out)}


class CombinedSnapshotBody(BaseModel):
    """Which combined rows the board was showing, so they can be graded later."""
    tag: Optional[str] = None
    days: int = 7


def _priced_entries(entries) -> int:
    """How many frozen claims carry a price — the test a re-freeze has to beat.

    BOTH KEYS, because snapshot_entries deliberately writes the same number twice:
    `book_odds` is what this board has always written and `price` is the name settlement
    looks for. Counting only one of them would misjudge which of two freezes is the
    better record, which is the single comparison this function exists to make.
    """
    return sum(1 for e in (entries or [])
               if isinstance(e.get("price") or e.get("book_odds"), (int, float)))


@api_router.post("/combined/snapshot")
async def snapshot_combined(body: CombinedSnapshotBody, token: Optional[str] = None,
                            user: dict = Depends(get_current_user)):
    """Freeze the combined board — the one screen nobody could look back at.

    SAME ARGUMENT AS THE THREE BOARDS IT IS BUILT FROM: the live board is computed from
    today's team records, so a weekend's rows are gone by Monday morning and nobody could
    say what it had shown. Written down now or not knowable.

    One entry per line (5+ and 6+), with the boards that agreed and the price as it stood.
    Stale-refusing, for the reasons on snapshot_streaks.

    IT RE-FREEZES WHEN THAT WOULD PRICE MORE CLAIMS, and this is the fix for a board that
    could not be judged at all. 182 of 226 settled claims between 10 Nov and 8 Dec carried
    no price, and the pattern was all-or-nothing by day: Saturday 6 December froze 22
    claims and not one of them had a price, while 7 December priced most of its own.

    The cause is upstream of this file. This endpoint was idempotent on a tag that is just
    the date, so the first freeze of a day was the only one — and the freeze runs inside
    sync.yml, whose schedule GitHub does not keep. Its runs over 5-8 December landed at
    00:40, 16:02, 00:48 and 20:23 UTC, nothing like the 07:00 and 19:00 the cron asks for.
    The odds fetch is dropped the same way: odds.yml's own note measured "22 scheduled
    runs, not 120 — the hourly cron is actually firing about every 4.6 hours". A freeze at
    00:40 captures a board whose prices have not been fetched yet, and the day's record
    was then sealed with nothing to measure.

    So a later run may replace an earlier one, but ONLY when the new board prices strictly
    more of its claims. Monotone on purpose: a re-freeze can only ever add prices, never
    remove them, so a run that happens to catch a thin board cannot overwrite a good one.

    That is consistent with how the record is read rather than a new idea —
    one_claim_per_fixture already takes the NEWEST freeze holding a claim, "the claim as
    it last stood before kick-off". This lets that rule see a second freeze on days when
    the first was too early to have a price.
    """
    _check_tools_token(token)
    tag = body.tag or datetime.now(timezone.utc).date().isoformat()
    existing = await db.combined_snapshots.find_one({"_id": tag}, {"_id": 0})

    now_ = datetime.now(timezone.utc)
    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    age_h = None
    if newest and newest[0].get("synced_at"):
        try:
            age_h = round((now_ - datetime.fromisoformat(newest[0]["synced_at"])).total_seconds() / 3600, 1)
        except Exception:
            age_h = None
    if age_h is None or age_h > SNAPSHOT_MAX_AGE_HOURS:
        return {"status": "stale", "tag": tag, "data_age_hours": age_h,
                "max_age_hours": SNAPSHOT_MAX_AGE_HOURS, "entries": 0}

    rows = await _combined_rows(within_days=max(1, min(body.days, 14)), user={})
    entries = combined.snapshot_entries(rows)
    doc = {"_id": tag, "tag": tag, "created_at": now_.isoformat(), "days": body.days,
           "rows": len(rows), "entries": entries}
    if existing is None:
        await db.combined_snapshots.insert_one(doc)
        return {"status": "created", "tag": tag, "rows": len(rows),
                "entries": len(entries), "priced": _priced_entries(entries)}

    was, now_priced = _priced_entries(existing.get("entries")), _priced_entries(entries)
    if now_priced <= was:
        # Nothing to gain. Said with both counts rather than a bare "exists", because
        # "already frozen" and "already frozen WITH prices" are the difference between a
        # day that can be graded and one that cannot, and the workflow log is where
        # anybody would notice the second kind.
        return {"status": "exists", "tag": tag,
                "entries": len(existing.get("entries") or []),
                "priced": was, "would_be_priced": now_priced}
    # The earlier freeze is kept, so replacing a day's snapshot never destroys what was on
    # screen at the time. It is evidence, and a fix for a coverage problem must not be the
    # thing that loses it.
    #
    # IN ITS OWN COLLECTION, not beside the live one under a suffixed id. one_claim_per_fixture
    # reads every combined snapshot and sorts on the tag, taking the newest — and "~" sorts
    # ABOVE every digit, so an archived "2026-12-06~00:40" would have outranked
    # "2026-12-06" and handed the history read the very snapshot this replaced.
    await db.combined_snapshots_archive.update_one(
        {"_id": f"{tag}@{(existing.get('created_at') or '')[11:16]}"},
        {"$setOnInsert": {**existing, "superseded_by": tag}}, upsert=True)
    await db.combined_snapshots.replace_one({"_id": tag}, doc)
    return {"status": "repriced", "tag": tag, "rows": len(rows),
            "entries": len(entries), "priced": now_priced, "was_priced": was}


@api_router.get("/combined/snapshot/{tag}/results")
async def combined_snapshot_results(tag: str, token: Optional[str] = None,
                                    user: dict = Depends(get_current_user)):
    """How the combined rows in a snapshot actually landed. Same settlement as the rest."""
    _check_tools_token(token)
    snap = await db.combined_snapshots.find_one({"_id": tag}, {"_id": 0})
    if not snap:
        raise HTTPException(status_code=404, detail=f"no combined snapshot tagged {tag}")
    out = _grade_entries(snap["entries"], await _teams_for(snap["entries"]))
    return {"tag": tag, "created_at": snap.get("created_at"), "days": snap.get("days"),
            "results": out, **_tally(out)}


@api_router.get("/combined/history")
async def combined_history(start: str, end: Optional[str] = None, token: Optional[str] = None,
                           user: dict = Depends(get_current_user)):
    """What the combined board showed for fixtures between `start` and `end`, and how it went.

    Two sources, said plainly in the answer:
      - `frozen`: the combined board's own daily snapshot, where one exists for those games.
      - `rebuilt`: for games before that snapshot existed, the team+fixture pairs that sat on
        two or more of the three boards' own frozen records. An approximation — the streak
        freeze is the posted card, not the full streak board — so it can miss a row the live
        screen showed, but it never invents one: every row was frozen before kick-off.
    Dates are ISO days (UTC kick-off date), inclusive.
    """
    _check_tools_token(token)
    end = end or start
    snaps = await db.combined_snapshots.find({}, {"_id": 0}).sort("tag", -1).to_list(60)
    frozen = [e for _, e in one_claim_per_fixture(snaps)
              if start <= (e.get("kickoff") or "")[:10] <= end]
    if frozen:
        source, entries = "frozen", frozen
    else:
        by_board = {}
        for board, coll in (("quick_scan", "mismatch_snapshots"),
                            ("streaks", "streak_snapshots"),
                            ("perfect_games", "perfect_snapshots")):
            s = await db[coll].find({}, {"_id": 0}).sort("tag", -1).to_list(30)
            by_board[board] = [e for _, e in one_claim_per_fixture(s)]
        source = "rebuilt"
        entries = combined.rebuild_from_snapshots(by_board, start, end)
    graded = _grade_entries(entries, await _teams_for(entries)) if entries else []
    return {"start": start, "end": end, "source": source,
            "results": graded, **_tally(graded)}


@api_router.get("/streaks/snapshot/{tag}/results")
async def snapshot_results(tag: str, token: Optional[str] = None,
                           user: dict = Depends(get_current_user)):
    """How the streaks in a snapshot actually landed.

    Graded off the SYNCED match data, not a fresh scan of the board — the whole point
    of the snapshot is that the list cannot change between the claim and the grading.
    An entry whose game has not been played, or not yet synced, comes back `pending`
    rather than being dropped, so a partial weekend reads as partial instead of as a
    shorter list of wins.
    """
    _check_tools_token(token)
    snap = await db.streak_snapshots.find_one({"_id": tag}, {"_id": 0})
    if not snap:
        raise HTTPException(status_code=404, detail=f"no streak snapshot tagged {tag}")

    out = _grade_entries(snap["entries"], await _teams_for(snap["entries"]))
    tally = _tally(out)
    return {
        "tag": tag, "created_at": snap.get("created_at"), "days": snap.get("days"),
        "results": out, **tally,
    }


# How many weeks of record the public page carries. Long enough to be a record rather
# than a highlight, short enough that one query stays one query.
# HOW MANY SNAPSHOTS THE RECORD READS BACK, and the unit changed under it.
#
# It was 12 when snapshots were weekly, so it meant twelve weeks. They are taken daily
# now, so twelve would have meant twelve DAYS — the record silently shortening from a
# season to a fortnight, with the page still captioned in weeks and nothing failing.
#
# Raised to cover the same real period: a snapshot a day, a year of them. The parameter
# keeps its name because the frontend and the Monday draft both pass it, and renaming an
# API field to fix a comment is how a working page breaks.
RESULTS_WEEKS = 400


class PostedAngleBody(BaseModel):
    """An angle posted by hand — to Instagram, X, wherever — so it can be graded too.

    The scheduled snapshot only ever freezes the STREAK BOARD. An angle picked off a
    fixture page and posted manually was evidence of nothing afterwards, because nothing
    had written down that it was ever claimed.
    """
    team: str                       # as the site spells it
    line: int
    direction: str = "over"         # over | under
    subject: str = "team"           # team | match
    opponent: str
    kickoff: str                    # ISO date or datetime of the game being called
    league_id: Optional[str] = None  # narrows the team lookup where two share a name
    is_home: Optional[bool] = None
    posted_to: str = "instagram"
    note: Optional[str] = None
    # WHAT THE POST ACTUALLY CLAIMED, kept so the result image can say "we called 5+ at
    # 63%" with the number that really went out. Recomputing it later would quietly show
    # a different percentage from the one people saw, which is the one thing a results
    # post must not do.
    prob: Optional[float] = None
    # WHAT IT WAS BACKED AT, and this is the field that decides whether a units figure can
    # ever be published. Without a price, a win has no computable return — settlement
    # .pick_profit answers None rather than 0 for exactly that reason — so a record stored
    # without prices can report a hit rate and nothing else. Optional, because an angle
    # posted without a price is still a claim worth grading; it just cannot carry a P/L.
    price: Optional[float] = None
    stake: Optional[float] = None      # units, flat 1u if not given


@api_router.post("/angles/posted")
async def log_posted_angle(body: PostedAngleBody, token: Optional[str] = None,
                           user: dict = Depends(get_current_user)):
    """Log an angle that was posted by hand, and stamp WHETHER IT WAS STILL A PREDICTION.

    `before_kickoff` is computed here from the clock — it is never sent by the caller and
    never editable. That single flag is the whole integrity mechanism: an angle logged
    while the game is still to play is a claim, and an angle logged afterwards is a
    memory. Both are worth showing. Only the first can be counted, because a record you
    can add winners to after the fact is not a record.

    Not silently rejected after the game, because refusing would just mean the honest
    ones never get recorded either — a post that really was made before kick-off, entered
    on Monday, is still true and still worth showing. It is admitted, marked, and kept
    out of the headline rate.

    Idempotent on the natural key, so entering the same angle twice does not double-count
    it and cannot be used to pad the list.
    """
    _check_tools_token(token)
    if body.direction not in ("over", "under"):
        raise HTTPException(status_code=400, detail="direction must be over or under")

    q = {"name": {"$regex": f"^{re.escape(body.team.strip())}$", "$options": "i"}}
    if body.league_id:
        q["league_id"] = body.league_id
    matches = await db.teams.find(q, {"_id": 0, "team_id": 1, "name": 1, "league_id": 1}).to_list(10)
    if not matches:
        raise HTTPException(status_code=404, detail=f"no team called {body.team!r}")
    if len(matches) > 1:
        # Refused rather than guessed: grading reads that team's match history, so the
        # wrong pick would settle a real game against the wrong side's corners.
        names = ", ".join(sorted({m["league_id"] for m in matches}))
        raise HTTPException(status_code=409,
                            detail=f"{body.team!r} exists in several leagues ({names}) — pass league_id")
    team = matches[0]

    now = datetime.now(timezone.utc)
    try:
        ko = datetime.fromisoformat(body.kickoff.replace("Z", "+00:00"))
        if ko.tzinfo is None:
            ko = ko.replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="kickoff must be an ISO date or datetime")

    doc = {
        "team_id": team["team_id"], "name": team["name"], "league_id": team["league_id"],
        "line": body.line, "direction": body.direction, "subject": body.subject,
        "opponent": body.opponent.strip(), "is_home": body.is_home,
        "kickoff": ko.isoformat(), "posted_to": body.posted_to, "note": body.note,
        "prob": body.prob,
        # Refused rather than stored when it is not a real price. 1.0 is how a blank field
        # submits and below evens is not a bet — either would compute a return.
        "price": body.price if (body.price or 0) > 1 else None,
        "stake": body.stake if (body.stake or 0) > 0 else None,
        "posted_at": now.isoformat(),
        # THE FLAG THAT CANNOT BE SET BY HAND.
        "before_kickoff": now < ko,
    }
    key = f"{team['team_id']}|{ko.date().isoformat()}|{body.line}|{body.direction}"
    existing = await db.posted_angles.find_one({"_id": key}, {"_id": 0})
    if existing:
        return {"status": "exists", **existing}
    await db.posted_angles.insert_one({"_id": key, **doc})
    return {"status": "created", **doc}


@api_router.get("/results")
async def public_results(weeks: int = RESULTS_WEEKS, token: Optional[str] = None,
                         user: dict = Depends(get_current_user)):
    """THE RECORD: every streak that went out, and how it landed.

    NO LONGER OPEN TO A SIGNED-OUT VISITOR. It was, and the reasoning was that evidence
    behind a login persuades nobody — a stranger could read it, check any row against the
    actual result, and decide. That is still true, and it is now an accepted cost: the
    record is a list of the picks this site made, and the owner's call is that the picks
    are the product rather than the advertisement for it.

    Signing in is free, so this is a door rather than a wall. What it stops is the record
    being readable by someone who has given nothing at all.

    THE TOOLS TOKEN STILL READS IT, and that is not a loophole — it is the reason the
    gate did not break the Monday post. tools/social_draft.mjs builds the weekly picks
    review from this endpoint and holds no session, so gating on a user alone would have
    made Monday silently fall down its fallback chain to results, then streaks, with
    nothing in the log to say why.

    IT CANNOT FLATTER ITSELF, and that is the entire design. Every row is read from a
    snapshot frozen BEFORE kick-off (see snapshot_streaks), so the list being graded is
    the list that was claimed. Grading the board as it looks afterwards would count only
    the survivors — a team that misses drops off the board — and would report a near
    perfect week every week.

    NOTHING IS DROPPED. Misses, pushes and games not yet settled are all counted and
    published. A record that shows only the settled winners is an advert with a
    percentage on it.

    A PROFIT FIGURE ONLY WHERE A PRICE WAS RECORDED. This used to publish none at all,
    because a snapshot stored the line and never the odds, and a P/L would have had to
    invent them. Replying to the angle menu with "3 @ 1.80 1.5u" now captures the price at
    the moment the angle is claimed, so the rows that carry one can be counted in units.

    The rows that DO NOT carry one are not quietly treated as zero. settlement.pick_profit
    answers None for a win at an unknown price rather than 0, and _tally publishes `priced`
    and `unpriced` alongside the units so the figure can be read for what it covers. A
    units number spanning rows whose odds nobody wrote down is the same invention in a
    different shape — every angle logged before the capture existed is one of those.
    """
    if not _has_tools_token(token) and user.get("user_id") == PUBLIC_USER_ID:
        raise HTTPException(status_code=401, detail="Sign in to see the record")
    # The ceiling moved with the unit. At 52 a daily snapshot gave seven weeks of record
    # while the default asked for a year, and the request would have been quietly cut to a
    # seventh of itself with the page still captioned in weeks.
    weeks = max(1, min(weeks, 400))
    snaps = await db.streak_snapshots.find({}, {"_id": 0}).sort("tag", -1).to_list(weeks)
    all_entries = [e for s in snaps for e in (s.get("entries") or [])]
    teams = await _teams_for(all_entries)     # one lookup for every week, not one per week

    # ONE CLAIM PER FIXTURE, NEWEST SNAPSHOT WINS.
    #
    # The snapshot used to run once a week, so no entry could appear twice and nothing
    # needed saying. It runs daily now, with a two-day horizon deliberately overlapping so
    # that one failed run does not lose a day — which means the same team, line and
    # fixture is frozen on consecutive days. Counted once per snapshot, as this did, a
    # Sunday game frozen on Friday and Saturday would land TWICE in the headline rate.
    #
    # That is not a cosmetic double count: it silently weights whichever fixtures sat
    # longest in the window, and nothing in the output would reveal it. The projections
    # record deduplicates for exactly the same reason — see /projections/record.
    #
    # Newest wins because snaps is sorted by tag descending, so what is graded is the
    # claim as it last stood before kick-off.
    seen = set()

    def _fresh(entries):
        out = []
        for e in entries:
            key = (e.get("fixture_id"), e.get("team_id"), e.get("line"),
                   e.get("direction"), e.get("subject"))
            if key in seen:
                continue
            seen.add(key)
            out.append(e)
        return out

    def _row(r):
        return {
            "name": r["name"], "league_id": r["league_id"],
            "line": r["line"], "direction": r["direction"],
            # Built here rather than in the browser so the page cannot label an under
            # as an over — the same rule the share text follows.
            "line_label": streak_line_label(r["line"], r["direction"],
                                             r.get("subject") or "team"),
            "subject": r["subject"], "opponent": r.get("opponent"),
            "is_home": r.get("is_home"), "kickoff": r.get("kickoff"),
            "result": r["result"], "value": r.get("value"),
            "price": r.get("price"), "stake": r.get("stake"),
            # THE RUN AS IT STOOD GOING IN. Without these the record reads "Cercle Brugge
            # 4+ — Landed" and says nothing about whether that was a side scraping four of
            # five or one that had cleared it nine straight. They are different claims and
            # the page was presenting them identically.
            #
            # `streak_len` and `games` are absent on rows frozen before they were recorded,
            # and the label degrades to the fraction rather than inventing a run. A zero
            # there would read as "no run at all", which is a claim about the team rather
            # than about what was written down.
            "hits": r.get("hits"), "window": r.get("window"),
            "settled": r.get("settled"), "voids": r.get("voids") or 0,
            "streak_len": r.get("streak_len"), "games": r.get("games"),
        }

    def _weeks(source):
        """Snapshots -> week blocks, and everything that counted, in one pass.

        ONE BLOCK PER WEEK, NOT PER SNAPSHOT. The snapshot went daily and each one became
        its own section, so a month of football arrived as thirty blocks under a heading
        that still said "week".
        """
        blocks, counted_rows = [], []
        for block in record_view.group_by_week(source):
            rows, held, tags = [], [], []
            for s in block["days"]:
                # WHAT THE SITE STOOD BEHIND. The snapshot freezes the top 25 every night,
                # which on a quiet Tuesday is the whole board including the bottom of it —
                # and the site published none of it. Counting those would record picks it
                # declined to make.
                pub, unpublished = record_view.split(_fresh(s.get("entries") or []))
                rows.extend(_grade_entries(pub, teams))
                held.extend(_grade_entries(unpublished, teams))
                tags.append(s.get("tag"))
            counted_rows.extend(rows)
            blocks.append({
                "tag": block["week"], "week": block["week"],
                "label": record_view.label(block["week"]),
                "days": len(block["days"]), "tags": tags,
                **_tally(rows),
                # Shown, never counted. The gap between these two numbers is the most
                # interesting thing on a quiet midweek: what was on the board, and what
                # the site was willing to put its name to.
                "held": {**_tally(held), "rows": [_row(r) for r in held]},
                "rows": [_row(r) for r in rows],
            })
        return blocks, counted_rows

    # ONE RECORD, ALL OF IT. This briefly split into eras — the corroborated rule in the
    # headline and everything before it in an archive — and that was the wrong fix to the
    # right complaint. What was wrong was a quiet Tuesday freezing twenty-five forced
    # streaks and all of them counting; it was never that the weeks before were picked
    # differently. Those calls were made before kick-off and they landed or they did not,
    # and moving them out of the number is hiding them however carefully it is labelled.
    #
    # The distinction that actually matters is per-row and is already made below: a row the
    # site published counts, and one the board carried but the site declined to publish
    # does not. That separates the forced night from the rest without discarding a month of
    # honest record to do it.
    weeks_out, everything = _weeks(snaps)

    # ANGLES POSTED BY HAND, split by whether they were logged while still a prediction.
    # The split is the point. Both lists are published — hiding the ones added afterwards
    # would be its own dishonesty — but only the ones that were on record BEFORE kick-off
    # can count towards the rate, because a rate you can add winners to is not a rate.
    posted = await db.posted_angles.find({}, {"_id": 0}).sort("kickoff", -1).to_list(400)
    posted_graded = _grade_entries(posted, await _teams_for(posted)) if posted else []
    claimed = [r for r in posted_graded if r.get("before_kickoff")]
    recalled = [r for r in posted_graded if not r.get("before_kickoff")]

    def public_row(r):
        return {
            "name": r["name"], "league_id": r["league_id"],
            "line": r["line"], "direction": r["direction"],
            "line_label": streak_line_label(r["line"], r["direction"],
                                             r.get("subject") or "team"),
            "subject": r["subject"], "opponent": r.get("opponent"),
            "is_home": r.get("is_home"), "kickoff": r.get("kickoff"),
            "result": r["result"], "value": r.get("value"),
            "posted_to": r.get("posted_to"), "posted_at": r.get("posted_at"),
            "prob": r.get("prob"),
            # What it was backed at, so a day card can report units rather than only a
            # hit rate. Absent on every angle logged before this was captured — which is
            # why _tally counts the unpriced rows instead of assuming a stake of zero.
            "price": r.get("price"), "stake": r.get("stake"),
            "before_kickoff": bool(r.get("before_kickoff")),
        }

    counted = everything + claimed
    return {
        # EVERY PUBLISHED CLAIM, WHENEVER IT WAS MADE. Hand-posted angles count for the
        # same reason snapshot rows do: a person made them in public before kick-off.
        "summary": {**_tally(counted), "weeks": len(weeks_out),
                    "since": weeks_out[-1]["tag"] if weeks_out else None},
        "weeks": weeks_out,
        "posted": {
            "claimed": {**_tally(claimed), "rows": [public_row(r) for r in claimed]},
            "recalled": {**_tally(recalled), "rows": [public_row(r) for r in recalled]},
        },
    }


# ----------------------------- The angle of the day -----------------------------
#
# ONE PANEL THAT EITHER MAKES A CALL OR SAYS THERE ISN'T ONE. The site had four boards and
# no answer to "what do you actually like today" — a reader had to form their own view from
# three screens, which is work, and work most people will not do before they decide the
# site is not for them.
#
# It publishes the streak board's own top rows among today's fixtures, because that is the
# technique with a graded record behind it. See angle_of_day for the full argument and for
# why the record is never allowed to choose the rule.
#
# AND IT IS ALLOWED TO PUBLISH NOTHING. A panel that always has five rows on it teaches its
# readers that five rows mean nothing. See the DEAD_ reasons — a quiet calendar and a bar
# nobody cleared are different facts and are reported as different facts.


async def _angle_record(count: int) -> dict:
    """What has actually happened, read back off the frozen snapshots — TWO records.

    THEY ARE TWO BECAUSE THE RULE CHANGED, and quoting one number for both would be the
    dishonest way to introduce that change.

      `rule`   only the rows that recorded clearing the corroboration bar. This is the
               record of what the panel publishes today. It necessarily starts EMPTY:
               `qualified` is written at freeze time, older snapshots do not carry it, and
               it cannot be backfilled because the bar depends on how leaky the opponent
               was on the day — a number that has moved every time the league has played
               since. Backfilling it would be scoring the new rule with games that had not
               been played when the call was made.

      `board`  the whole streak board, the long-running record the tightened rule filters.
               It is the larger sample and it is NOT this panel's record; the page labels
               it as what it is.

    Rank 1 gets its own number in both, because "the top angle of the day" is its own claim
    and should not borrow the group's.
    """
    snaps = await db.streak_snapshots.find({}, {"_id": 0}).sort("tag", -1).to_list(RESULTS_WEEKS)
    seen = set()
    board, board_top, rule, rule_top = [], [], [], []
    for s in snaps:
        # Deduplicated across days for the same reason public_results is: the snapshot runs
        # daily over an overlapping window, so one fixture is frozen on consecutive days
        # and would otherwise be counted once per day it sat in the window.
        rows = []
        for e in (s.get("entries") or []):
            key = (e.get("fixture_id"), e.get("team_id"), e.get("line"),
                   e.get("direction"), e.get("subject"))
            if key in seen:
                continue
            seen.add(key)
            rows.append(e)
        board.extend(angle_of_day.published(rows, count))
        board_top.extend(angle_of_day.published(rows, 1))
        # The panel's own order, reconstructed from what was frozen: qualifying rows only,
        # most probable first. `qualified` is READ, never recomputed — see the snapshot.
        kept = sorted([e for e in rows if e.get("qualified")],
                      key=angle_of_day.snapshot_order, reverse=True)
        rule.extend(kept[:count])
        rule_top.extend(kept[:1])

    everything = board + board_top + rule + rule_top
    teams = await _teams_for(everything)

    def tally(entries):
        return angle_of_day.gate(_tally(_grade_entries(entries, teams))) if entries \
            else angle_of_day.gate(None)

    return {
        "rule": {"shortlist": tally(rule), "top": tally(rule_top)},
        "board": {"shortlist": tally(board), "top": tally(board_top)},
        "days": len(snaps),
        "count": count,
        # So the page can say "the tightened rule has no record yet" in those words rather
        # than showing a confident-looking zero.
        "rule_days": sum(1 for s in snaps
                         if any(e.get("qualified") for e in (s.get("entries") or []))),
    }


# Which frozen collection each board on the site is graded from, and what to call it.
# The order is the order the Results page shows them in: the two the card is built from
# first, then the wider boards people browse.

#: The bookmaker's number, frozen with the claim that was made against it.
#:
#: WHY THE MODEL'S PRICE WAS NEVER ENOUGH. Streaks, Quick Scan and Perfect Games each
#: froze `prob` and `fair_odds` — the model's own opinion — so their record could say the
#: LINE LANDED and could never say the BET WON. Two boards with the same hit rate and
#: different prices are the same row in that record and opposite outcomes in a bank, and
#: a year of it cannot be re-derived afterwards: the price a book was offering on a
#: Tuesday is not in any store once the market has moved.
#:
#: Value Finder and Combined already did this, which is why they are the only two that
#: can report units. This is the same four fields, taken off whichever shape the board
#: hands over, so the other three stop being graded in a different currency.
#:
#: NULLS WHEN NOTHING WAS QUOTED, never a substituted fair price. "No book had priced
#: this when we called it" is a fact about the claim and belongs in the record; replacing
#: it with the model's number would turn an unbackable row into a settled winner.
def _frozen_price(row: dict) -> dict:
    src = (row or {}).get("projection") or (row or {}).get("best") or {}
    return {"market_key": src.get("market_key"),
            # `price`, NOT `book_odds`, and that one word is the whole feature. _tally
            # reads `r.get("price")` to turn a settled row into units, which is why Value
            # Finder reports a bank and the others report a hit rate — it was never a
            # missing calculation, only a missing field under the name the grader looks
            # for. Named to plug into the settlement that already exists rather than
            # teaching the settlement a second spelling.
            "price": src.get("book_odds"),
            "book_name": src.get("book_name"),
            "ev_at_freeze": src.get("ev")}


RESULT_BOARDS = (
    ("streaks", "Streaks", "streak_snapshots",
     "A run of clearances, and nothing about the opponent."),
    ("perfect", "Perfect games", "perfect_snapshots",
     "A run, a mismatch and a leaky opponent all agreeing."),
    ("mismatch", "Quick scan", "mismatch_snapshots",
     "This attack against THIS defence — about the fixture, not the form."),
    # THE ONE BOARD THAT WAS FROZEN AND THEN READ BY NOBODY. #373 gave the combined board
    # a daily snapshot and /combined/history, but the Results page is where the question
    # "is this worth following" is actually asked, and it listed three boards out of four.
    #
    # ITS DENOMINATOR IS NOT COMPARABLE WITH THE OTHERS AND THE PAGE MUST NOT IMPLY IT IS.
    # This board is a SHORTLIST of the three above it — a team is on it only by appearing
    # on two of them for the same fixture — so its rows are a subset of theirs, settled
    # again under a different name. A reader adding the four denominators together would
    # be counting the same games twice, which is why the blurb says so rather than a
    # footnote somewhere else saying it.
    ("combined", "Combined", "combined_snapshots",
     "Teams on two of the three boards above for the same game — a subset of them, "
     "not a fourth independent source."),
    # FROZEN NIGHTLY SINCE IT WAS BUILT AND SHOWN ON NO PAGE. value_snapshot_entry
    # freezes a claim in exactly the shape _grade_entries settles, price included, so the
    # one board that could always report a bank was the one board missing from the page
    # that compares banks.
    #
    # ITS DENOMINATOR IS NOT COMPARABLE WITH THE OTHERS EITHER, and for a different
    # reason from Combined's. This board is odds-driven: a claim exists only where a
    # price was stored, so a quiet week on the feed is a small denominator here and says
    # nothing about the model. The others are team-driven and have a row whether anybody
    # quoted the market or not.
    ("value", "Value Finder", "value_snapshots",
     "Positive-EV lines at a stored price — the only board whose claims all carry one, "
     "and counted only where a price existed."),
)


@api_router.get("/results/boards")
async def results_by_board(weeks: int = RESULTS_WEEKS, token: Optional[str] = None,
                           user: dict = Depends(get_current_user)):
    """The record split by which board made the claim.

    WHY THIS EXISTS. /results reads db.streak_snapshots and nothing else, so the Results
    page has always been the streak board's record presented as "the record". The other
    boards were frozen and then read by nobody: a reader asking "is the quick scan worth
    following" could not find out, and neither could the owner.

    THEY ARE DIFFERENT QUESTIONS AND THEY FAIL IN DIFFERENT WEATHER — a streak is a coin
    that has landed five heads, a mismatch is an opponent who might have signed a
    defender — so one blended percentage across all three would hide which kind of
    reasoning is actually paying, which is the only thing the split is for.

    ONE CLAIM PER FIXTURE, through the shared one_claim_per_fixture. These boards freeze
    daily over a seven-day horizon, so counting per snapshot would weight the fixtures
    frozen furthest ahead and inflate every denominator here several times over.

    EACH BOARD CARRIES ITS OWN DENOMINATOR AND ITS OWN INTERVAL. A hit rate on
    twenty-six settled games is not a result and must not be printed as though it were;
    the page needs the numbers to say so, not a footnote.

    Gated exactly like /results — free account or the tools token — because it is the
    same record cut a different way.
    """
    # Local, like the import in tools_history_csv: measure_calibration opens its own
    # database client at module scope, and importing it up here would give every server
    # start a second connection it never uses.
    from measure_calibration import wilson

    if not _has_tools_token(token) and user.get("user_id") == PUBLIC_USER_ID:
        raise HTTPException(status_code=401, detail="Sign in to see the record")
    weeks = max(1, min(weeks, 400))

    # EVERY BOARD'S ENTRIES FIRST, THEN ONE TEAM FETCH. This loaded the teams inside the
    # loop, so the same sides were fetched once per board — four times over, on a page
    # whose whole job is to compare the boards against each other and which therefore
    # always asks for all of them.
    per_board = []
    for key, label, coll_name, blurb in RESULT_BOARDS:
        snaps = await db[coll_name].find({}, {"_id": 0}).sort("tag", -1).to_list(weeks)
        entries = [e for _, e in one_claim_per_fixture(snaps)]
        per_board.append((key, label, blurb, entries))
    teams = await _teams_for([e for _, _, _, es in per_board for e in es])

    out = []
    for key, label, blurb, entries in per_board:
        graded = _grade_entries(entries, teams) if entries else []
        t = _tally(graded)
        lo, hi = wilson(t["landed"], t["settled"]) if t["settled"] else (None, None)
        # The board's own stated probability, over the SETTLED rows that carry one. The
        # residual against it is the result; the hit rate on its own says nothing about
        # whether the board was right, only about which games it happened to pick.
        pr = [g for g in graded if g.get("result") in (WIN, LOSS)
              and isinstance(g.get("prob"), (int, float))]
        mean_p = (sum(g["prob"] for g in pr) / len(pr)) if pr else None
        if mean_p is not None and mean_p <= 1.0:
            mean_p *= 100
        actual = (100.0 * sum(1 for g in pr if g["result"] == WIN) / len(pr)) \
            if pr else None
        out.append({
            "key": key, "label": label, "blurb": blurb,
            "snapshots": len(snaps),
            "frozen_rows": sum(len(s.get("entries") or []) for s in snaps),
            "claims": len(entries),
            "first_tag": min((s.get("tag") for s in snaps if s.get("tag")), default=None),
            "last_tag": max((s.get("tag") for s in snaps if s.get("tag")), default=None),
            **t,
            "lo": round(lo, 1) if lo is not None else None,
            "hi": round(hi, 1) if hi is not None else None,
            "priced_prob": len(pr),
            "mean_prob": round(mean_p, 1) if mean_p is not None else None,
            "residual": (round(actual - mean_p, 1)
                         if mean_p is not None and actual is not None else None),
        })
    return {"weeks": weeks, "boards": out}


@api_router.get("/angles/card")
async def angles_card(count: int = angle_of_day.COUNT, token: Optional[str] = None,
                      user: dict = Depends(get_current_user)):
    """The round ahead, the record behind the rule, or an honest nothing.

    TWO DROPS A WEEK RATHER THAN A DAILY RESET. Monday puts out the midweek — Tuesday to
    Thursday — and Wednesday puts out the weekend, Friday to Monday. Between them every day
    belongs to exactly one card: covered twice would be a fixture claimed twice, covered by
    neither would be a night this site never had a view on.

    Wednesday for the weekend is this site's own prior finding rather than a guess — that is
    roughly when the weekend's prices appear, so the card reaches a member while the price
    is still there to take. See the weekend-card note in social_draft.yml.

    GATED LIKE THE RECORD IT SITS ON. /api/results answers 401 to a guest because the picks
    are the product; this is the same picks, earlier, and leaving it open would be a side
    door into the thing the other endpoint gates.

    REFUSES ON STALE DATA rather than publishing off old form, on the same reasoning as the
    snapshot: a call read by someone who cannot see how fresh it was does not merely go
    unused — it becomes something they acted on.
    """
    if not _has_tools_token(token) and user.get("user_id") == PUBLIC_USER_ID:
        raise HTTPException(status_code=401, detail="Sign in to see the card")
    count = max(1, min(count, 10))
    now = datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo(angle_of_day.TZ)).date()
    card, published_on = angle_of_day.live_card(today)
    first, last = angle_of_day.card_window(card, published_on)

    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    age_h = None
    if newest and newest[0].get("synced_at"):
        try:
            age_h = round((now - datetime.fromisoformat(newest[0]["synced_at"])).total_seconds() / 3600, 1)
        except Exception:
            age_h = None
    stale = age_h is None or age_h > SNAPSHOT_MAX_AGE_HOURS

    # THE BOARD IS STILL READ WHEN THE DATA IS STALE, and then not published. Knowing that
    # four teams would have qualified is what makes a stale day distinguishable from a dead
    # one in the logs, and the panel says "not publishing" either way.
    rows = await _screen("angle_board") if _cache_ok() else await _screen_angle_board()
    live = angle_of_day.upcoming(rows, now.isoformat())
    angles = [] if stale else angle_of_day.shortlist(live, first, last, count)
    # THE ARGUMENT EACH ONE IS PUBLISHED ON, so the panel can say it. A long run and a
    # corroborated one are different claims and a reader who cannot tell which is which has
    # been handed a list rather than a reason.
    for a in angles:
        a["route"] = angle_of_day.qualifying_route(a)

    # FIXTURES IN THE CARD'S WINDOW, not today's. It is what separates "no football in this
    # round" from "football, and none of it clears the bar" — and on a card covering four
    # days those are very different admissions.
    fixtures = await db.fixtures.find({}, {"_id": 0, "date": 1}).to_list(5000)
    lo, hi = first.isoformat(), last.isoformat()
    in_window = sum(1 for f in fixtures
                    if (angle_of_day.london_day(f.get("date")) or "") >= lo
                    and (angle_of_day.london_day(f.get("date")) or "") <= hi)

    return {
        "card": card, "label": angle_of_day.CARDS[card]["label"],
        "published_on": published_on.isoformat(),
        "covers": {"first": lo, "last": hi},
        "rule": angle_of_day.RULE, "count": count,
        "data_age_hours": age_h,
        **angle_of_day.state(angles, in_window, stale),
        "top": angles[0] if angles else None,
        "angles": angles,
        "fixtures_today": in_window,
        "qualified": len(angle_of_day.shortlist(live, first, last, 99)),
        "record": await _angle_record(count),
    }


# Which boards `/share/rows` will assemble. Named rather than "everything, always",
# because three of the five walk every team in the database and the daily poster only ever
# needs the first two — see the `boards` parameter below.
SHARE_BOARDS = ("streaks", "fixtures", "mismatches", "chase", "value", "combined")
SHARE_BOARDS_DEFAULT = "streaks,fixtures"


# ----------------------------- The bot, inbound -----------------------------
# Everything above this point sends. This is the part that listens — see telegram_bot.py
# for the command routing and why step one answers only /start and /help.

TELEGRAM_UPDATE_KEEP = 500        # how many seen update ids stay on record
_tg_calls = defaultdict(deque)    # per-chat throttle, same shape as _explain_calls
TELEGRAM_PER_MINUTE = 20


SITE_URL = os.environ.get("SITE_URL", "https://thecornermodel.com").rstrip("/")


async def _telegram_pick(chat, pick: dict) -> str:
    """Answer a reply of "3", or "3 @ 1.80 1.5u", against the menu last sent to this chat.

    WHAT IT SENDS BACK IS A LINK, NOT THE POST. The VIP format lives in shareText.js and is
    the reason the draft job is Node in a Python repo; writing it again here would be the
    second copy that file exists to prevent, and the two would drift. The fixture page has
    the composer that renders it properly, so this hands over the numbers worth knowing and
    a tap to the thing that writes it.

    THE PRICE IS THE REAL POINT. Logging the angle with what it was backed at is what lets
    a results card report units at all — see _tally. Doing it from the message that was
    being sent anyway means the record fills itself in rather than depending on a second
    trip to a form that nobody makes.
    """
    doc = await db.telegram_menus.find_one({"_id": str(chat)}, {"_id": 0})
    if not doc or not doc.get("items"):
        return "I haven't sent you a menu yet — nothing to pick from."
    try:
        age = (datetime.now(timezone.utc)
               - datetime.fromisoformat(doc["sent_at"])).total_seconds() / 3600
    except Exception:
        age = 0
    if age > MENU_GOOD_FOR_HOURS:
        # Refused rather than answered, because the numbers belong to a board that has
        # moved on and acting on one would post about the wrong game.
        return (f"That menu is {round(age)}h old and the board has moved on. "
                "The next one is on its way — reply to that.")

    item = next((i for i in doc["items"] if i.get("n") == pick["n"]), None)
    if not item:
        return f"There's no {pick['n']} on that menu — it had {len(doc['items'])}."

    lines = [item.get("headline") or f"{item.get('team','')} {item.get('line','')}".strip()]
    if item.get("fixture_id"):
        lines.append(f"{SITE_URL}/fixture/{item['fixture_id']}")
        lines.append("Open it and use Post this pick — that writes the VIP format.")

    if pick.get("price"):
        logged = await _log_menu_pick(item, pick)
        lines.append("")
        lines.append(logged)
    else:
        lines.append("")
        lines.append("No price on that, so it is not logged yet. Send "
                     f"\"{pick['n']} @ 1.80 1.5u\" to record what you backed it at — "
                     "without a price the record can only ever report a hit rate.")
    return "\n".join(lines)


async def _log_menu_pick(item: dict, pick: dict) -> str:
    """Write the angle into db.posted_angles with its price, reusing the same endpoint the
    tools panel uses so `before_kickoff` is stamped by the same clock and the same rules."""
    if not item.get("kickoff") or not item.get("team"):
        return "Couldn't log it — that row arrived without a team or a kick-off."
    try:
        body = PostedAngleBody(
            team=item["team"], line=int(item.get("line") or 0),
            direction=item.get("direction") or "over",
            subject=item.get("subject") or "team",
            opponent=item.get("opponent") or "", kickoff=item["kickoff"],
            league_id=item.get("league_id"), is_home=item.get("is_home"),
            posted_to="telegram", prob=item.get("prob"),
            price=pick.get("price"), stake=pick.get("stake"))
        res = await log_posted_angle(body, token=TOOLS_TOKEN, user={})
    except HTTPException as e:
        return f"Couldn't log it — {e.detail}"
    except Exception:
        logger.exception("logging a menu pick failed")
        return "Couldn't log it — something went wrong writing it down."
    stake = pick.get("stake") or 1
    when = "before kick-off ✅" if res.get("before_kickoff") else "AFTER kick-off — it won't count towards the rate"
    if res.get("status") == "exists":
        return f"Already logged — left as it was."
    return (f"Logged at {pick['price']:.2f}, {stake}u, {when}")


# ----------------------------- What the bot answers from the database -----------------
#
# telegram_bot.reply_for is pure and synchronous on purpose — it is the half of the bot
# that can be tested without a database — so it cannot read a board. These are the
# commands that need one, and server.py dispatches them BEFORE reply_for.
#
# WHY THESE FIVE AND NOT THE CHASE BOARD. The owner finds games on three boards: perfect
# games, the EV+ rows off the mismatches, and the best league fixtures that week. The
# chase board is measured and does not rank (measure_chase_board: every ordering scores
# the same as random), so putting it in the bot would be offering a shortcut to something
# that has been shown not to be one.
#
# THE WINDOW ON /results IS WIDE ON PURPOSE. A fortnight of a board that freezes a couple
# of dozen claims a week is a denominator too small to say anything, and a card that
# prints it anyway invites exactly the wrong conclusion.
BOT_RESULT_WEEKS = 26
BOT_PERFECT_DAYS = 2
#: How far ahead the bot's value message looks.
#:
#: WAS 3, AND THAT HID A WHOLE WEEKEND. A window fetch on 10 November reached 50 fixtures
#: and priced 19 of them, storing 143 rungs — and the value message reported `games: 0`,
#: because at three days it could not see past Friday morning and every one of Saturday's
#: 46 fixtures sat outside it. The prices were fetched, stored and modelled, and the one
#: thing that reads them was not allowed to look that far.
#:
#: SEVEN, TO MATCH WHAT THE FETCHER CAN ACTUALLY REACH rather than a number chosen before
#: there was a feed at all.
#:
#: THIS IS NOT A LICENCE TO BET A WEEK OUT, and FEED_PRICE_STALE_HOURS is why it does not
#: become one: a fetched price goes stale after twelve hours and drops out of the merge.
#: So a wide window shows early value while the price behind it is fresh and empties again
#: when it is not, which is the correct behaviour — the alternative is ranking Saturday on
#: Tuesday's number.
BOT_VALUE_DAYS = 7
#: The same floor the value board's own default screen uses. A row that clears nothing is
#: not an edge, and a card listing every priced row would be a card of noise.
BOT_VALUE_MIN_EV = 5.0
#: THREE DAYS FOR THE COMBINED CARD, where the value card takes seven.
#:
#: They are shortlists of different kinds. The value card is priced bets, and a wide window
#: is safe there because a stale fetched price drops out of the merge on its own (see
#: BOT_VALUE_DAYS above) — so a week out either has a live price or shows nothing. The
#: combined card is a shortlist to go and PRICE UP, most of whose rows have no book price
#: yet, and nothing expires those. At seven days it becomes the same twenty teams every
#: morning; at one day it is empty most mornings, because two boards agreeing on a game
#: tomorrow is rare. Three days is long enough to get a price on and short enough that the
#: card changes.
BOT_COMBINED_DAYS = 3
#: How much better a bet's EV has to get before it is sent A SECOND time.
#:
#: The value send runs off the back of the odds fetch, so the same bet is looked at again
#: every time a price lands — several times on a matchday. Sending it each time would
#: reproduce the exact failure social_draft.yml's header is a post-mortem of: a stream of
#: messages nobody reads, with the useful one buried inside it. Saying nothing at all on a
#: re-look would be the opposite mistake, because a price drifting from +5% to +15% is new
#: information and the second message is the one worth acting on.
#:
#: Four points, which is wide enough that ordinary noise on a single book's price does not
#: clear it and narrow enough that a genuine move does.
VALUE_RESEND_EV_GAIN = 4.0

#: The free channel's price floor. Lower than the paid posts' 1.80 by the owner's call:
#: the free feed is every EV+ bet, and 1.60 is the shortest price worth putting a stake on.
#: Nothing below it is ever sent there.
FREE_MIN_ODDS = 1.60
BOT_WEEK_DAYS = 7
#: How many days of snapshots to read back when grading a single day. A snapshot freezes
#: daily over a seven-day horizon, so one day's claims appear in several of them.
BOT_SETTLED_LOOKBACK = 21


async def _bot_settled(day: str) -> List[dict]:
    """Every board's claims for one kick-off day, graded.

    GROUPED ON THE DAY IT WAS CLAIMED FOR, not the day the result arrived. `kickoff` is
    what the snapshot froze and what the post said; `played_at` comes from the synced
    match and can land on the next calendar day for a late kick-off. Grouping on the
    latter would file a Saturday night game under Sunday and quietly move a result
    between two cards.

    ONE CLAIM PER FIXTURE, through the shared helper, for the same reason
    /results/boards uses it: these boards freeze daily over a seven-day horizon, so
    counting per snapshot would multiply every denominator.
    """
    out = []
    for key, label, coll_name, _blurb in RESULT_BOARDS:
        snaps = await db[coll_name].find({}, {"_id": 0}).sort("tag", -1) \
            .to_list(BOT_SETTLED_LOOKBACK)
        entries = [e for _, e in one_claim_per_fixture(snaps)]
        graded = _grade_entries(entries, await _teams_for(entries)) if entries else []
        rows = [g for g in graded if (g.get("kickoff") or "")[:10] == day]
        if not rows:
            continue
        counted = [r for r in rows if r.get("result") in (WIN, LOSS)]
        out.append({"key": key, "label": label, "rows": rows,
                    "tally": _tally(counted)})
    return out


async def _bot_stats_reply(update: dict, name: str) -> Optional[str]:
    """Answer one of STATS_COMMANDS, or explain why not. Never None for a known name.

    IT ALWAYS RETURNS A STRING, because reply_for runs after this and would otherwise
    answer "I don't know /results yet" about a command listed in the menu — the exact
    wrong answer this bot already shipped once for a bare /pick.

    THE PAID BOARDS ANSWER IN A DIRECT MESSAGE ONLY. A member running /value in a group
    publishes the board to whoever is in the room, which is the scenario telegram_bot's
    is_private note was written for.

    EVERY CARD IS PREFIXED WITH THE AGE OF THE DATA WHEN IT IS STALE. Each of these is
    computed from the last sync, so a card built on three-day-old form is wrong in a way
    nothing on its face reveals.
    """
    private = telegram_bot.is_private(update)
    if name in telegram_bot.MEMBER_COMMANDS:
        if not private:
            return ("Send me that one in a direct message — it's a members' board and "
                    "this is a group.")
        gate = await telegram_bot.member_status(telegram_bot.sender_id(update))
        if not gate["allowed"]:
            # The reason is included because the two failures need different fixes: not
            # being a member is for the reader to act on, a missing VIP_CHAT_ID is for
            # the owner, and "it didn't work" is not a diagnosis of either.
            why = gate.get("error") or f"you are not in the channel (status: {gate.get('status')})"
            return ("That board is for VIP members.\n\n"
                    f"Why I can't show it: {why}\n\n"
                    "thecornermodel.com has the join link.")

    try:
        if name == "results":
            text = bot_cards.results_card(
                await results_by_board(weeks=BOT_RESULT_WEEKS, token=TOOLS_TOKEN, user={}))
        elif name == "perfect":
            text = bot_cards.perfect_card(
                await perfect_games(within_days=BOT_PERFECT_DAYS, limit=12,
                                    response=None, user={}))
        elif name == "value":
            rows = await value_board(within_days=BOT_VALUE_DAYS,
                                     min_ev=BOT_VALUE_MIN_EV, limit=60, ladder=True,
                                     response=None, user={})
            text = bot_cards.value_card(bot_cards.value_rows(rows, min_ev=BOT_VALUE_MIN_EV))
        elif name == "week":
            text = bot_cards.week_card(
                await _fixture_board(days=BOT_WEEK_DAYS, user={}))
        elif name == "settled":
            day = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
            text = bot_cards.settled_card(day, await _bot_settled(day))
        else:
            return None
    except Exception:
        logger.exception("telegram: /%s failed", name)
        return ("Couldn't build that one — something went wrong reading the board. "
                "It's logged.")

    warning = bot_cards.stale_warning(await _data_age_hours(), STALE_HOURS)
    return f"{warning}\n\n{text}" if warning else text


async def _telegram_reply(update: dict):
    """Work out the answer and send it. Runs AFTER the webhook has already returned 200 —
    see the endpoint below for why that ordering is not optional."""
    try:
        chat = telegram_bot.chat_id_of(update)
        if chat is None:
            return
        msg = (update.get("message") or {}).get("text") or ""
        # A NUMBER IS ONLY A PICK IN A DIRECT CHAT. In a group "3" is somebody talking, and
        # a bot that answers it is a bot that gets muted.
        pick = telegram_bot.parse_pick_reply(msg) if telegram_bot.is_private(update) else None
        cmd, _args = telegram_bot.parse_command(msg)
        if pick:
            text = await _telegram_pick(chat, pick)
        elif cmd in telegram_bot.STATS_COMMANDS:
            text = await _bot_stats_reply(update, cmd)
        else:
            text = telegram_bot.reply_for(update)
        if text:
            await telegram_bot.send(chat, text)
    except Exception:
        # A thrown task here is invisible: the webhook has already answered, so nothing
        # surfaces it. Logged rather than allowed to vanish.
        logger.exception("telegram reply failed")


@api_router.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    """Telegram delivering a message someone sent the bot.

    UNAUTHENTICATED BY NECESSITY, SECRET-VERIFIED WITHOUT EXCEPTION — the same shape as the
    Stripe webhook above. Telegram cannot present a session, and this URL is on the public
    internet, so the `secret_token` echoed in the header is the only thing between a real
    message and anyone who finds the address. Without it a stranger could forge updates and
    make the bot answer as though a person had typed.

    IT ANSWERS 200 BEFORE IT DOES THE WORK, and that is the whole reason for the background
    task. Telegram waits a short time for a response and REDELIVERS when it does not get
    one — and this runs on a free instance that sleeps, where a cold start is 30-60 seconds.
    Replying inside the request would therefore guarantee a retry, and the retry would
    arrive while the first one was still being handled: one message, two answers.

    DE-DUPLICATED ON `update_id` regardless, because "answers fast" is a mitigation and not
    a guarantee. The id is the document key, so a redelivery collides on insert and is
    dropped rather than answered twice.

    A BAD SECRET GETS 403 AND NOTHING ELSE. Not a hint about whether the secret is set,
    configured, or merely wrong — a forged request should learn nothing from being refused.
    """
    if not telegram_bot.configured():
        # 503, because this is a deployment that has not finished being set up rather than
        # a request that did anything wrong. The two need different fixes.
        raise HTTPException(status_code=503, detail="Bot is not configured")
    if not telegram_bot.verify(request.headers.get(telegram_bot.SECRET_HEADER)):
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        update = await request.json()
    except Exception:
        # Answer 200 on unreadable input. A 400 would be retried for as long as Telegram
        # keeps trying, and a body this end cannot parse will not parse next time either.
        return {"ok": True, "ignored": "unreadable body"}

    uid = update.get("update_id")
    if uid is not None:
        from pymongo.errors import DuplicateKeyError
        try:
            await db.telegram_updates.insert_one(
                {"_id": uid, "at": datetime.now(timezone.utc).isoformat()})
        except DuplicateKeyError:
            return {"ok": True, "duplicate": True}
        # Trimmed here rather than on a timer: this collection exists only to answer "have
        # I seen this id", and a few hundred is far past any redelivery window.
        old = await db.telegram_updates.find({}, {"_id": 1}).sort("at", -1)             .skip(TELEGRAM_UPDATE_KEEP).to_list(2000)
        if old:
            await db.telegram_updates.delete_many({"_id": {"$in": [o["_id"] for o in old]}})

    # A PER-CHAT CEILING, because this endpoint is reachable by anyone who finds the bot
    # and every reply costs an outbound request. Same deque the explainer uses. Silence
    # rather than a "slow down" message: telling a flooder they are being throttled just
    # gives them something else to trigger.
    chat = telegram_bot.chat_id_of(update)
    if chat is not None:
        now_ts = datetime.now(timezone.utc).timestamp()
        bucket = _tg_calls[chat]
        while bucket and now_ts - bucket[0] > 60:
            bucket.popleft()
        if len(bucket) >= TELEGRAM_PER_MINUTE:
            return {"ok": True, "throttled": True}
        bucket.append(now_ts)

    # A CHANNEL JOIN IS NOT A MESSAGE and must not go down the reply path — there is no
    # chat to answer and nothing was asked. It is handled here and the function returns,
    # so a join never reaches _telegram_reply to be parsed as a pick.
    if update.get("chat_member"):
        asyncio.create_task(_record_channel_join(update))
        return {"ok": True}

    asyncio.create_task(_telegram_reply(update))
    return {"ok": True}


class MenuItem(BaseModel):
    """One numbered row of the angle menu, flattened enough to be acted on later.

    The menu is BUILT IN NODE (frontend/src/lib/shareText.js, so the share format has one
    definition) and ACTED ON IN PYTHON, so the rows have to be handed over rather than
    recomputed. Recomputing would also be wrong: the board moves, and "3" has to mean the
    row that was numbered 3 in the message actually sent, not whatever is third now.
    """
    n: int
    kind: str = "streak"
    team: str = ""
    line: Optional[int] = None
    direction: str = "over"
    subject: str = "team"
    opponent: str = ""
    is_home: Optional[bool] = None
    kickoff: Optional[str] = None
    fixture_id: Optional[str] = None
    league_id: Optional[str] = None
    prob: Optional[float] = None
    headline: str = ""


class MenuBody(BaseModel):
    chat_id: str
    items: List[MenuItem]


@api_router.get("/telegram/vip-invite")
async def telegram_vip_invite(user: dict = Depends(require_member)):
    """The member's own single-use invite to the paid channel.

    THE MISSING HALF OF CHECKOUT. Paying unlocked the SITE and nothing handed anyone the
    Telegram channel — the part they are actually subscribing for. That was a manual add per
    person, and on a ten-day trial it is worse than it sounds: a signup at 11pm added the
    next afternoon has spent a tenth of the window that exists to convince them.

    MEMBERS ONLY, via require_member, which is what makes the link safe to hand out at all.
    `trialing` counts as a member — that is the point of the trial — so a trial subscriber
    gets in immediately and is removed with everybody else if they never convert.

    ISSUED ONCE AND REMEMBERED. Pressing the button twice must not mint a second link: each
    one is a seat in a paid room, and a member who generated five over a week would have
    four spare invites to give away. The stored one is returned instead.
    """
    if not telegram_bot.vip_configured():
        raise HTTPException(status_code=503,
                            detail="The channel invite is not set up yet — set "
                                   "TELEGRAM_VIP_CHAT_ID and make the bot an admin of it")
    existing = user.get("vip_invite_link")
    if existing:
        return {"invite_link": existing, "reused": True}
    link = await telegram_bot.create_invite(user)
    if not link:
        # 502 rather than 500: this end is fine and Telegram refused. The usual cause is
        # the bot not being an admin of the channel, which the log line names.
        raise HTTPException(status_code=502,
                            detail="Telegram would not create the invite — check the bot "
                                   "is an admin of the channel with permission to invite")
    await db.users.update_one({"user_id": user["user_id"]}, {"$set": {
        "vip_invite_link": link,
        "vip_invite_at": datetime.now(timezone.utc).isoformat()}})
    return {"invite_link": link, "reused": False}


async def _revoke_channel_access(user_id: str) -> dict:
    """A subscription ended. Take them out of the paid channel.

    CLOSING THE LEAK. Without this a lapsed member keeps channel access indefinitely, and
    on a ten-day trial that is not an edge case — every trial that does not convert is
    somebody sitting in the paid room for free, and they accumulate.

    THREE THINGS, AND THE ORDER MATTERS. The outstanding invite is revoked first, because a
    link issued to someone whose access has ended must not outlive it: a trial member who
    never opened theirs would otherwise be holding a working key. Then they are removed.
    Then the stored link is cleared, so a resubscribe later mints a fresh one rather than
    handing back the spent or revoked one — the endpoint returns the stored link when there
    is one, so leaving it would give a returning customer a dead button.

    NOT KNOWING WHO THEY ARE IS REPORTED, NEVER SWALLOWED. `telegram_user_id` is only set
    for somebody who joined through an issued link, so anybody added by hand or who joined
    before invites existed cannot be removed automatically. That is a real gap and the log
    line is the only thing standing between it and a channel that quietly fills up with
    people who stopped paying.
    """
    out = {"revoked": False, "removed": False, "known": False}
    try:
        account = await db.users.find_one({"user_id": user_id}, {"_id": 0})
        if not account:
            return out
        link = account.get("vip_invite_link")
        if link:
            out["revoked"] = await telegram_bot.revoke_invite(link)
        tg_id = account.get("telegram_user_id")
        out["known"] = bool(tg_id)
        if tg_id:
            out["removed"] = await telegram_bot.remove_member(tg_id)
            if not out["removed"]:
                logger.warning("telegram: could not remove %s (telegram %s) from the "
                               "channel — remove by hand", user_id, tg_id)
        elif link:
            # They were issued a link and never came through it, or joined some other way.
            logger.info("telegram: %s lapsed but never joined via an issued link — "
                        "nothing to remove", user_id)
        # Cleared whether or not the removal worked: the link is spent or revoked either
        # way, and keeping it would hand a resubscriber a dead button.
        await db.users.update_one(
            {"user_id": user_id},
            {"$unset": {"vip_invite_link": "", "vip_invite_at": ""}})
    except Exception:
        # Never allowed to fail the Stripe webhook. Stripe retries a non-2xx, and a retry
        # would re-run apply_subscription — which is idempotent — to reach this same
        # failure again, marking the endpoint unhealthy over a Telegram outage.
        logger.exception("revoking channel access for %s failed", user_id)
    return out


async def _record_channel_join(update: dict):
    """Somebody walked into the paid channel. Write down who, against which invite.

    THE ONLY THREAD BETWEEN THE TWO IDENTITIES. A person pays on the website as one account
    and appears in the channel as another, and nothing connects them except the link they
    came through. Recorded here, at the one moment both are visible in the same event.

    Without it a paid channel leaks by construction: subscriptions lapse, and there is no
    way to tell which Telegram member that was. Matching later by name is guesswork, and
    guessing wrong means removing somebody who paid.
    """
    try:
        link, tg_user = telegram_bot.joined_via(update)
        if not tg_user:
            return                      # not a join: a leave, a removal, a promotion
        if not link:
            # Added by hand in the Telegram app rather than through an issued link. Fine,
            # and worth a line: once invites are the normal route, an arrival nobody can
            # account for is the shape an unpaid member takes.
            logger.info("telegram: %s joined the channel with no invite link",
                        tg_user.get("id"))
            return
        res = await db.users.update_one(
            {"vip_invite_link": link},
            {"$set": {"telegram_user_id": tg_user.get("id"),
                      "telegram_username": tg_user.get("username"),
                      "vip_joined_at": datetime.now(timezone.utc).isoformat()}})
        if not res.matched_count:
            # Somebody joined through a link this site did not issue — an invite made by
            # hand in the Telegram app, which is fine and worth seeing rather than
            # swallowing, because it is also what an unpaid member looks like.
            logger.info("telegram: join via an unknown invite link (%s)", tg_user.get("id"))
    except Exception:
        logger.exception("recording a channel join failed")


@api_router.post("/telegram/menu")
async def telegram_menu(body: MenuBody, token: Optional[str] = None):
    """Remember the menu that was just sent, so a reply of "3" can resolve to a game.

    ONE MENU PER CHAT, replaced each time. A reply is always about the most recent message
    — nobody scrolls back two days to answer an old menu — and keeping a history would mean
    guessing which one "3" referred to. The stamp rides along so a stale reply can be
    refused rather than silently acted on.
    """
    _check_tools_token(token)
    # A BLANK CHAT IS REFUSED RATHER THAN STORED. Keyed to "", the row is one no reply can
    # ever match — chat_id_of always returns a real number — so it is written, accepted, and
    # answered with "I haven't sent you a menu yet". Failing here turns a silent dead end
    # into a warning in the job log that names the caller's missing configuration.
    chat = str(body.chat_id).strip()
    if not chat:
        raise HTTPException(400, "chat_id is required — a menu stored against no chat "
                                 "can never be replied to")
    await db.telegram_menus.update_one(
        {"_id": chat},
        {"$set": {"items": [i.model_dump() for i in body.items],
                  "sent_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"stored": len(body.items)}


# A reply this long after the menu is answering a board that has moved on.
MENU_GOOD_FOR_HOURS = 36


@api_router.post("/telegram/register")
async def telegram_register(request: Request, url: Optional[str] = None,
                            token: Optional[str] = None):
    """Point Telegram at this deployment. Run once, and again whenever the URL changes.

    TOOLS-TOKEN GATED, like every other operator action here. It is also why the bot token
    never has to leave the server: registering by hand means pasting the bot token into a
    curl, and a token in a shell history is a token that gets committed eventually.

    `url` defaults to this request's own origin, so the usual case is a POST with no body
    from wherever the backend is actually reachable — which is also the address least
    likely to be typed wrong."""
    _check_tools_token(token)
    if not telegram_bot.configured():
        raise HTTPException(status_code=503,
                            detail="Set TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET first")
    # An explicit url wins; then a configured one; then this request's own origin. The
    # scheme is FORCED to https rather than trusted: behind Render's proxy the app sees
    # plain http unless the forwarded headers are wired through, so deriving the origin
    # would otherwise hand Telegram an http:// address it refuses — and the error would
    # read as a Telegram problem rather than a proxy one.
    base = ((url or "").strip()
            or os.environ.get("PUBLIC_BASE_URL", "").strip()
            or str(request.base_url))
    base = re.sub(r"^http://", "https://", base.rstrip("/"))
    target = base if base.endswith("/api/telegram/webhook") else f"{base}/api/telegram/webhook"
    if not target.startswith("https://"):
        # Telegram refuses plain HTTP anyway; saying so here beats relaying its error.
        raise HTTPException(status_code=400, detail="The webhook URL must be https")
    try:
        res = await telegram_bot.set_webhook(target)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    # THE MENU GOES UP WITH THE WEBHOOK, because the two are one setup step in practice and
    # a separate command nobody remembers to run is a menu that never appears. A registered
    # webhook with no menu is the state this bot sat in for weeks.
    #
    # NOT FATAL. The webhook is what makes the bot work; the menu only makes it findable.
    # Failing the whole registration over the decoration would mean a bot that cannot hear
    # at all because its menu could not be set.
    menu = None
    try:
        menu = await telegram_bot.set_my_commands()
    except Exception:
        logger.exception("telegram setMyCommands failed during register")
    return {"registered": target, "telegram": res,
            "menu": (menu or {}).get("ok", False),
            "commands": [c["command"] for c in telegram_bot.COMMANDS]}


@api_router.post("/telegram/commands")
async def telegram_commands(token: Optional[str] = None):
    """Re-publish the menu on its own, without touching the webhook.

    SEPARATE FROM REGISTER because the two change for different reasons. The webhook URL
    moves when the deployment does — rarely. The command list moves whenever a command is
    added, which is exactly when nobody wants to re-point Telegram at a URL that was
    already correct.

    Answers with what Telegram reports as LIVE rather than with what was sent: setMyCommands
    returning ok means the call was accepted, which is not the same as the menu a person
    sees having changed.
    """
    _check_tools_token(token)
    if not telegram_bot.BOT_TOKEN:
        raise HTTPException(status_code=503, detail="TELEGRAM_BOT_TOKEN is not set")
    sent = await telegram_bot.set_my_commands()
    live = await telegram_bot.my_commands()
    return {"set": sent.get("ok", False), "live": live.get("result")}


@api_router.get("/telegram/chat")
async def telegram_chat_probe(chat_id: str, token: Optional[str] = None):
    """What the bot sees at a chat id it has NOT been configured with.

    TURNS SETTING TELEGRAM_VIP_CHAT_ID INTO A CONFIRMATION RATHER THAN A GUESS. Every
    attempt at it so far has run the same way round: paste a value, wait out a redeploy,
    read the result, discover it was wrong, repeat. Telegram will state in one call whether
    an id is the channel and whether the bot can mint invites there, and there is no reason
    that answer should cost a deploy.

    READ-ONLY, and the probe reaches getChat and getChatMember only. Creating, revoking and
    enforcing invites all stay pinned to the configured VIP_CHAT_ID, so nothing a probe says
    can route a real invite at a chat that was never set up.
    """
    _check_tools_token(token)
    if not telegram_bot.BOT_TOKEN:
        raise HTTPException(status_code=503, detail="TELEGRAM_BOT_TOKEN is not set")
    return await telegram_bot.vip_check(chat_id=chat_id)


# ----------------------------- The morning post, and the alarm -----------------------
#
# Both are PUSHED rather than waited for, which is the difference that matters. Every
# command above answers somebody who already thought to ask; these two reach the one
# person who would otherwise not know to.

#: How long the alarm stays quiet after firing. The scheduled caller runs far more often
#: than a broken sync needs announcing, and an alarm that arrives every ten minutes is an
#: alarm that gets muted — which is the same outcome as not having one.
ALARM_COOLDOWN_HOURS = 6


@api_router.post("/telegram/alarm")
async def telegram_alarm(token: Optional[str] = None, force: bool = False):
    """Tell the owner when the data behind every board has gone stale.

    THE FAILURE THIS EXISTS FOR, and it is not hypothetical. On 4 November the 07:00 sync
    failed on all 36 competitions, recorded `errors=36` honestly in db.sync_runs, and told
    nobody. The site kept serving boards built on the previous day's form for six hours,
    looking entirely normal, and it was caught because somebody happened to look.

    IT GOES TO THE OWNER, NOT THE CHANNEL. Subscribers cannot fix a sync, and a post
    telling them today's cards are stale devalues the cards without giving anyone a way to
    act. TELEGRAM_OWNER_CHAT_ID unset therefore means the alarm is OFF, and this says so
    rather than quietly falling back to the paid channel.

    NOTHING IS SENT WHEN THE DATA IS FINE, and that is what makes it safe to call on a
    schedule: the quiet case is the common case, and a channel that only ever carries real
    news is a channel that gets read.
    """
    _check_tools_token(token)
    age = await _data_age_hours()
    warning = bot_cards.stale_warning(age, STALE_HOURS)
    out = {"age_hours": age, "stale_after_hours": STALE_HOURS,
           "stale": warning is not None, "sent": False}
    if warning is None:
        out["note"] = "data is fresh — nothing to say"
        return out
    if not telegram_bot.OWNER_CHAT_ID:
        out["note"] = ("TELEGRAM_OWNER_CHAT_ID is not set, so there is nowhere to send "
                       "this. It is deliberately not sent to the VIP channel.")
        return out
    now = datetime.now(timezone.utc)
    last = await db.meta.find_one({"_id": "bot_alarm"})
    if last and last.get("sent_at") and not force:
        try:
            since = (now - datetime.fromisoformat(last["sent_at"])).total_seconds() / 3600
            if since < ALARM_COOLDOWN_HOURS:
                out["note"] = (f"already warned {since:.1f}h ago; quiet for "
                               f"{ALARM_COOLDOWN_HOURS}h")
                return out
        except Exception:
            pass
    out["sent"] = await telegram_bot.send(telegram_bot.OWNER_CHAT_ID, warning)
    if out["sent"]:
        await db.meta.update_one({"_id": "bot_alarm"},
                                 {"$set": {"sent_at": now.isoformat(),
                                           "age_hours": age}}, upsert=True)
    return out


@api_router.post("/telegram/digest")
async def telegram_digest(token: Optional[str] = None, to: str = "owner",
                          dry_run: bool = False):
    """The morning post: today's boards in one message.

    IT DEFAULTS TO THE OWNER, NOT THE CHANNEL. `to=channel` posts it to the VIP channel
    and is the explicit choice; without that it goes to the owner, who can read it and
    forward what is worth forwarding. The default is the cautious one because a scheduled
    job that posts to paying subscribers unattended is a different thing from one that
    sends a summary to one person, and the first should be switched on deliberately.

    `dry_run` BUILDS IT AND SENDS NOTHING, so the text can be checked before a schedule
    is pointed at it.

    THE STALENESS LINE RIDES ALONG AT THE TOP. A digest is the one message most likely to
    be read without anybody checking the site, so it is the worst place for old form to
    arrive looking current.
    """
    _check_tools_token(token)
    now = datetime.now(timezone.utc)
    yesterday = (now - timedelta(days=1)).date().isoformat()

    # EACH SECTION IS BUILT IN ITS OWN try. One board failing should cost its section,
    # not the whole post — a morning with no digest at all is indistinguishable from a
    # morning nobody looked at.
    sections = []
    try:
        sections.append(bot_cards.perfect_card(
            await perfect_games(within_days=1, limit=12, response=None, user={})))
    except Exception:
        logger.exception("digest: perfect games failed")
    try:
        rows = await value_board(within_days=BOT_VALUE_DAYS, min_ev=BOT_VALUE_MIN_EV,
                                 limit=60, ladder=True, response=None, user={})
        sections.append(bot_cards.value_card(bot_cards.value_rows(rows, min_ev=BOT_VALUE_MIN_EV)))
    except Exception:
        logger.exception("digest: value board failed")
    # AFTER THE VALUE CARD, because it answers a different question and the order says
    # which. The value card is the day's priced bets; this is the shortlist to go and
    # price up, so it reads as the follow-on rather than competing with it.
    try:
        sections.append(bot_cards.combined_card(
            await _combined_rows(within_days=BOT_COMBINED_DAYS, user={})))
    except Exception:
        logger.exception("digest: combined board failed")
    try:
        sections.append(bot_cards.settled_card(yesterday, await _bot_settled(yesterday)))
    except Exception:
        logger.exception("digest: settled failed")

    text = bot_cards.digest_card(
        now.strftime("%A %-d %B") if os.name != "nt" else now.strftime("%A %d %B"),
        sections, stale=bot_cards.stale_warning(await _data_age_hours(), STALE_HOURS))

    target = (telegram_bot.VIP_CHAT_ID if to == "channel"
              else telegram_bot.OWNER_CHAT_ID)
    out = {"to": to, "sections": len(sections), "chars": len(text), "sent": False,
           "text": text}
    if dry_run:
        out["note"] = "dry run — built and not sent"
        return out
    if not target:
        out["note"] = ("TELEGRAM_OWNER_CHAT_ID is not set" if to != "channel"
                       else "TELEGRAM_VIP_CHAT_ID is not set")
        return out
    out["sent"] = await telegram_bot.send(target, text)
    return out


def _value_ladders(rows, fresh, seen, floor):
    """Every rung of every qualifying fixture, and which of four reasons applies.

    WHY THIS EXISTS. "The 5+ is not showing" was diagnosed three times from reading the
    code and was wrong three times, because a rung can be absent for four unrelated
    reasons and all four look identical from outside this function:

      no price fetched            there is no market row at all, so no line and no note
      a price that fails the floor not a bet, and not a reference rung either BECAUSE it
                                  has a price — it falls between the two filters
      already sent, not improved  suppressed on purpose, by VALUE_RESEND_EV_GAIN
      dropped by a cap            four angles a game, ten a message

    Only the stored prices separate those, and nothing exposed them. Guessing between
    them cost more time than the feature took to build.
    """
    picked = {a["dedup_key"] for a in fresh}
    out = []
    for r in (rows or []):
        # EVERY PRICED FIXTURE, NOT JUST THE ONES WITH A BET ON THEM. Filtering to
        # `status == "ok"` answered "why is this rung missing" and could not answer "what
        # is on tonight and what is it worth" — which is the question anyone looking at a
        # board actually asks. A fixture whose whole ladder is bad value is a fact worth
        # seeing, and so is one dropped for having kicked off.
        if not r.get("best") and r.get("status") not in ("below_floor", "ok"):
            # no_fixture / no_teams / no_market carry no ladder to show
            out.append({"match": f"{r.get('home_name') or '?'} v {r.get('away_name') or '?'}",
                        "fixture_id": r.get("fixture_id"), "kickoff": r.get("date"),
                        "status": r.get("status"), "rungs": []})
            continue
        rungs = []
        for m in (r.get("ladder") or []):
            if not isinstance(m, dict):
                continue
            key = f"{r.get('fixture_id')}:{m.get('key')}"
            ev = m.get("ev")
            if m.get("book_odds") is None:
                why = "no price fetched"
            elif key in picked:
                why = "in this message"
            elif key in seen:
                why = "already sent, not improved"
            elif not isinstance(ev, (int, float)) or ev < floor:
                why = f"below the {floor}% floor"
            else:
                # REACHED BY ELIMINATION BEFORE, AND MISLABELLED AS "below the floor".
                # Torreense's 5+ printed that at +9.8% against a 5% floor, which is how a
                # diagnostic stops being evidence: the one rung being asked about was the
                # one it described wrongly. A rung that clears the floor and is still
                # absent was cut by a cap, and that is a different problem with a
                # different fix.
                why = "clears the floor, cut by a cap"
            rungs.append({"group": m.get("group"),
                          "plus": bot_cards.plus_line(m.get("line")),
                          "book": m.get("book_odds"), "fair": m.get("fair_odds"),
                          "prob": m.get("prob"), "ev": m.get("ev"), "why": why,
                          # WHO CHOSE THIS NUMBER, per market, which was the one thing
                          # this diagnostic could not answer. "Where did the site get
                          # these odds? I cannot find them at any bookmaker" is a
                          # question about provenance, and every field here described
                          # the price's VALUE instead of its ORIGIN — so the ladder could
                          # show a +119% edge and say nothing about whether a human typed
                          # it, a feed fetched it, or a seeder generated it from the
                          # model's own fair price. _merged_prices has carried
                          # `price_sources` per key all along and shape() already copies
                          # it onto every market as `price_source`; it simply never
                          # reached here. "demo" in this field means the number came from
                          # fair_odds * uniform(0.90, 1.15) and the EV beside it is the
                          # model reading its own noise.
                          "src": m.get("price_source"),
                          # Which book, for the same reason `src` is here: "I cannot find
                          # this price at my bookmaker" is answerable only if the row says
                          # whose price it is. The feed takes the best of 33 books, so the
                          # quote behind an edge is often not the one the reader can reach.
                          #
                          # NAMED book_name AND NOT book, WHICH IS HOW THIS BROKE. It was
                          # added as `book`, and `book` was already in this same dict
                          # literal holding book_odds — the PRICE. Python takes the last
                          # key silently, so every rung lost its price and carried a
                          # bookmaker name in the field named for the number. Nothing
                          # raised: the preview's `r["book"] is not None` filter passes on
                          # a string, and its `{...:<6}` format accepts one, so the column
                          # simply printed "1xBet" where "2.17" belonged and the price —
                          # the thing every EV is measured against, and the one figure a
                          # post has to quote — was unreadable from the diagnostic.
                          "book_name": m.get("book"),
                          # EVERY BOOK'S PRICE FOR THIS RUNG, best first, and how far
                          # clear the top one is. One price and one name answers "can I
                          # take this"; it does not answer "is this a market or one book
                          # out on its own", and that second question is what separates a
                          # real edge from a stale or mis-set line. The preview prints
                          # the spread because that is where these numbers get read.
                          "quotes": m.get("quotes") or [],
                          "spread": m.get("spread")})
        rungs.sort(key=lambda x: (str(x["group"]), x["plus"] or 0))
        out.append({"match": f"{r.get('home_name')} v {r.get('away_name')}",
                    "fixture_id": r.get("fixture_id"), "kickoff": r.get("date"),
                    "status": r.get("status"), "rungs": rungs,
                    # The fixture-level flag answers a different question from the
                    # per-rung one: "did a human touch this fixture at all".
                    "odds_source": r.get("odds_source"),
                    "priced_at": r.get("priced_at")})
    # Kick-off order, so the list reads as a night's football rather than as whatever
    # order the price documents happened to come back in.
    out.sort(key=lambda d: (d.get("kickoff") or "9999"))
    return out


@api_router.post("/telegram/value")
async def telegram_value(token: Optional[str] = None, to: str = "owner",
                         min_ev: Optional[float] = None, days: Optional[int] = None,
                         dry_run: bool = False, force: bool = False):
    """Send the bets where the model disagrees with a price that is actually on offer.

    THE MESSAGE THIS REPO HAS BEEN MISSING. social_draft.yml's header records the
    complaint it was built from — "the bot sends me so many messages that are not value,
    just a streak or fair price with no context" — and digest.yml's answer was to stop
    sending the other boards unasked. It could not put this one in their place: EV needs a
    BOOK price to disagree with, and until the odds feed landed there were none, so the
    value board had nothing to rank. Now there are, and this is the message that was the
    point of fetching them.

    IT IS SAFE TO CALL OFTEN, WHICH IS WHY IT IS BUILT THIS WAY. Corner markets open
    around matchday, so EV does not exist until a few hours before kick-off and then
    changes every time a price moves. A once-a-morning send would mostly find an empty
    board. So this is designed to be called from the odds job, every time prices land, on
    the same principle as /telegram/alarm: NOTHING IS SENT WHEN THERE IS NOTHING NEW. The
    quiet case is the common case, and a chat that only ever carries real news gets read.

    WHAT STOPS IT REPEATING ITSELF. Every bet sent is recorded by fixture and market, and
    a bet is only sent again if its EV has IMPROVED by VALUE_RESEND_EV_GAIN — see
    bot_cards.worth_sending. A shrinking edge is not re-announced; the first message
    already made that claim.

    IT DEFAULTS TO THE OWNER. `to=channel` is the explicit choice, for the reason
    /telegram/digest gives: a job that posts to paying subscribers unattended is a
    different thing from one that sends a summary to one person.

    NOTHING IS LOGGED AS A POSTED ANGLE HERE. /angles/posted is the record, and its whole
    integrity rests on `before_kickoff` marking a real claim — so it records that a post
    was MADE. Being told about a bet is not posting it, and writing these in would pad
    that record with claims nobody published.
    """
    _check_tools_token(token)
    if to not in ("owner", "channel", "free"):
        raise HTTPException(status_code=400, detail="to must be owner, channel or free")
    free = to == "free"
    floor = BOT_VALUE_MIN_EV if min_ev is None else float(min_ev)
    window = BOT_VALUE_DAYS if days is None else max(1, int(days))
    out = {"to": to, "min_ev": floor, "days": window, "sent": False}

    rows = await value_board(within_days=window, min_ev=floor, limit=60,
                             ladder=True, response=None, user={})
    # EVERY ANGLE THAT CLEARS THE FLOOR, not one per fixture. A game can be value at 6+
    # and at 7+, and sending only the single biggest edge hid the safer line on the same
    # match — which is the whole reason somebody would want the ladder rather than a tip.
    #
    # `with_ladder` ADDS THE SAFER RUNGS NOBODY QUOTED, as fair prices rather than bets.
    # Without it the message has a silent hole where an unpriced line should be: a 5+ the
    # model had at 69.6% went unmentioned while a 6+ at +12.4% was sent, because EV needs
    # a fetched price and no book in the feed quoted that rung.
    # THE FREE CHANNEL: 1.60 floor instead of 1.80, no unpriced reference rungs (a free
    # feed is a list of bets, nothing else), a stake on every bet, and its OWN memory of
    # what it has sent — keyed "free:..." — so a bet already sent to the owner or the VIP
    # channel is still sent here, and vice versa.
    angles = bot_cards.value_rows(
        rows, min_ev=floor, with_ladder=not free,
        min_odds=FREE_MIN_ODDS if free else bot_cards.POST_MIN_ODDS)
    if free:
        angles = [{**a, "dedup_key": f"free:{a['dedup_key']}",
                   "stake": bot_cards.free_stake(a.get("ev"), a.get("book_odds"))}
                  for a in angles if not a.get("reference")]
    bets = [a for a in angles if not a.get("reference")]
    out["priced"] = len(rows or [])
    out["clearing_floor"] = len(bets)
    out["reference_rungs"] = len(angles) - len(bets)
    out["games"] = len({a["match"] for a in bets})

    # WHAT HAS ALREADY BEEN SAID, read in one query rather than one per angle. Keyed per
    # MARKET, so two angles on the same fixture are remembered — and suppressed —
    # independently: a 6+ already sent does not silence a 7+ that has just become value.
    # BETS ONLY. A reference rung has no price and no EV, so it is nothing to remember —
    # and giving one a dedup key would suppress the real bet on that market if a price
    # ever arrived for it.
    keys = {a["dedup_key"] for a in bets}
    seen = {}
    if keys and not force:
        seen = {d["_id"]: d for d in
                await db.bot_value_sent.find({"_id": {"$in": sorted(keys)}}).to_list(400)}

    fresh = [a for a in bets
             if bot_cards.worth_sending(a.get("ev"),
                                        (seen.get(a["dedup_key"]) or {}).get("ev"),
                                        VALUE_RESEND_EV_GAIN)]
    out["new"] = len(fresh)
    out["repeats_suppressed"] = len(bets) - len(fresh)

    # BEFORE THE QUIET-RUN RETURN, NOT AFTER IT. Built after, this answered only the one
    # case that needs no explaining — a run with something new to send — and returned
    # nothing at all for "why is that rung not here", which is the only question it exists
    # to answer. The first preview printed a header and no ladder for exactly that reason.
    if dry_run:
        out["ladders"] = _value_ladders(rows, fresh, seen, floor)

    if not fresh:
        out["note"] = ("nothing new — either no price clears the floor, or every angle "
                       "that does has already been sent and has not improved since")
        return out

    # The reference rungs only for games a bet is actually going out on — a safer line on
    # a game nobody is being told about is a line with no context.
    live_games = {a["match"] for a in fresh}
    shown = fresh + [a for a in angles
                     if a.get("reference") and a.get("match") in live_games]
    text = bot_cards.value_card(shown)
    # EXACTLY WHAT THE MESSAGE CARRIES AS A BET, which is not always everything that
    # cleared the floor — the card caps angles per game and in total. Recording more than
    # it printed would suppress an angle nobody was ever shown, and value_plan drops the
    # reference rungs here because they are not bets. See bot_cards.value_plan.
    went_out = bot_cards.value_sent(shown)
    out["in_message"] = len(went_out)
    out["chars"] = len(text)
    if dry_run:
        out["text"] = text
        out["note"] = "dry run — built and not sent, and nothing recorded"
        return out

    target = {"channel": telegram_bot.VIP_CHAT_ID, "free": telegram_bot.FREE_CHAT_ID}.get(
        to, telegram_bot.OWNER_CHAT_ID)
    if not target:
        out["note"] = {"channel": "TELEGRAM_VIP_CHAT_ID is not set",
                       "free": "TELEGRAM_FREE_CHAT_ID is not set"}.get(
            to, "TELEGRAM_OWNER_CHAT_ID is not set")
        return out

    out["sent"] = await telegram_bot.send(target, text)
    # RECORDED ONLY ON A SEND THAT WORKED. Marking a bet as told-about when the message
    # never arrived would suppress it for good — the one failure mode worse than a
    # duplicate, because it is silent and permanent.
    if out["sent"]:
        now = datetime.now(timezone.utc).isoformat()
        for a in went_out:
            await db.bot_value_sent.update_one(
                {"_id": a["dedup_key"]},
                {"$set": {"ev": a.get("ev"), "sent_at": now, "to": to}}, upsert=True)
            # THE FREE RECORD: frozen at the price and stake it was SENT at, never
            # rewritten. A later, better price for the same bet is not re-recorded —
            # the record is what a reader could have taken.
            if free:
                e = value_snapshot_entry(a)
                if e is not None:
                    e.update({"stake": a.get("stake") or 1.0, "sent_at": now})
                    await db.free_picks.update_one(
                        {"_id": value_entry_id(e)}, {"$setOnInsert": e}, upsert=True)
    return out


def _free_tally(graded: List[dict]) -> dict:
    """_tally plus ROI on units actually staked, for the free channel's running total."""
    t = _tally(graded)
    staked = sum(float(r.get("stake") or 1.0) for r in graded
                 if r["result"] in (WIN, LOSS) and r.get("price"))
    t["staked"] = round(staked, 2)
    t["roi"] = round(t["units"] / staked * 100, 1) if staked and t["units"] is not None else None
    return t


@api_router.post("/telegram/free-results")
async def telegram_free_results(token: Optional[str] = None, day: Optional[str] = None,
                                dry_run: bool = False):
    """Settle one day of the free channel's bets and post the results there.

    `day` is the kick-off date (UTC), default yesterday. Every bet the free channel was
    sent for that day is graded from the synced corner counts — winners, losers, the
    day's P/L at the stakes it went out with, and the running total since the channel
    began. A bet whose game has not synced yet is listed as still to settle, not dropped.
    """
    _check_tools_token(token)
    day = day or (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    picks = await db.free_picks.find({}, {"_id": 0}).to_list(5000)
    graded = _grade_entries(picks, await _teams_for(picks))
    todays = [r for r in graded if str(r.get("kickoff") or "")[:10] == day]
    todays.sort(key=lambda r: str(r.get("kickoff") or ""))
    all_time = _free_tally(graded)
    try:
        label = datetime.fromisoformat(day).strftime("%a %-d %b")
    except ValueError:
        raise HTTPException(status_code=400, detail="day must be YYYY-MM-DD")
    text = bot_cards.free_results_card(label, todays, all_time)
    out = {"day": day, "bets": len(todays), "all_time": all_time, "sent": False}
    if dry_run:
        return {**out, "text": text}
    if not todays:
        # A quiet day posts nothing: "no bets" every morning is noise in a free channel.
        out["note"] = "no free-channel bets kicked off that day"
        return out
    if not telegram_bot.FREE_CHAT_ID:
        out["note"] = "TELEGRAM_FREE_CHAT_ID is not set"
        return out
    out["sent"] = await telegram_bot.send(telegram_bot.FREE_CHAT_ID, text)
    return out


async def _reconcile_billing() -> dict:
    """Bring every account's membership into line with Stripe, webhook or no webhook.

    WHY THIS HAS TO EXIST. Membership was granted by exactly one mechanism — an inbound
    webhook — with nothing behind it. That is a single point of failure on a path that
    decides whether somebody who has paid can use what they paid for, and it has now
    failed twice for different reasons: first every event 500'd on a library change, then
    none arrived at all. Meanwhile this backend runs on an instance that SLEEPS, so a cold
    start can outlast Stripe's delivery timeout — which makes missed webhooks a normal
    operating condition here rather than an incident.

    So Stripe is asked directly, on a schedule. A missed event stops being a person locked
    out of a channel they are paying for and becomes a few minutes' delay.

    IT STARTS FROM STRIPE, NOT FROM OUR USERS. The accounts needing it most are the ones
    no webhook ever reached: no stripe_customer_id, no subscription id, nothing pointing
    outward. Every subscription created through checkout carries `metadata.user_id`, so
    the sweep reads Stripe's list and matches back along that thread.

    APPLIES THE SAME FUNCTION THE WEBHOOK DOES. apply_subscription owns the revocation
    rule — comps and grandfathered accounts are never revoked by a Stripe event, `past_due`
    keeps access, and so on. Reimplementing any of that here would eventually disagree with
    the webhook about who is a member, and the disagreement would be silent.
    """
    if not billing.configured():
        return {"status": "not_configured", "checked": 0, "changed": 0}
    try:
        subs = await asyncio.to_thread(billing.list_subscriptions)
    except Exception as e:
        logger.exception("stripe: reconcile could not list subscriptions")
        return {"status": "error", "error": str(e), "checked": 0, "changed": 0}

    changed, granted, revoked = [], 0, 0
    for sub in subs:
        uid = (sub.get("metadata") or {}).get("user_id")
        before = None
        if uid:
            row = await db.users.find_one({"user_id": uid}, {"_id": 0, "member": 1})
            before = bool((row or {}).get("member"))
        try:
            result = await billing.apply_subscription(db, sub, user_id=uid)
        except Exception:
            logger.exception("stripe: reconcile failed on subscription %s", sub.get("id"))
            continue
        if not result.get("matched"):
            continue
        after = bool(result.get("member"))
        if before is not None and after != before:
            changed.append({"user_id": result["user_id"], "member": after,
                            "status": result.get("status")})
            granted += 1 if after else 0
            revoked += 0 if after else 1
        # A LAPSED MEMBER LEAVES THE CHANNEL HERE TOO, on the same rule the webhook uses.
        # Reconciling access on the site while leaving somebody in the paid channel would
        # fix half the problem and hide the other half.
        if after is False and before is True:
            await _revoke_channel_access(result["user_id"])
    out = {"status": "ok", "checked": len(subs), "changed": len(changed),
           "granted": granted, "revoked": revoked, "users": changed[:50]}
    if changed:
        logger.info("stripe: reconcile changed %d membership(s): %s", len(changed), changed)
    return out


@api_router.post("/billing/reconcile")
async def billing_reconcile(token: Optional[str] = None):
    """Ask Stripe who is actually subscribed, and make the site agree.

    Safe to run repeatedly: it is the same idempotent apply_subscription the webhook calls,
    so a run that finds nothing wrong changes nothing.
    """
    _check_tools_token(token)
    return await _reconcile_billing()


@api_router.get("/billing/status")
async def billing_status(token: Optional[str] = None):
    """Whether Stripe will actually take a payment, asked of Stripe rather than assumed.

    WHY THIS IS NOT /api/config's `stripe_ready`. That flag means "both variables are
    filled in", which is all a public endpoint on every page load can afford to mean, and
    it reported a healthy setup over a key that had been pasted with the secret missing.
    The first thing to tell anybody was a red toast on the join page, seen by the one
    visitor who happened to be the owner.

    Runs in a thread because the Stripe library is synchronous and this makes two round
    trips; blocking the event loop on someone else's API for a diagnostic would make a
    slow Stripe look like a dead site.
    """
    _check_tools_token(token)
    out = await asyncio.to_thread(billing.check)
    # Whether Stripe's events are actually reaching this backend — the half of "does
    # billing work" that a valid key and price say nothing about. None means no event has
    # ever been recorded, which after a real checkout is the loudest possible answer.
    out["last_webhook"] = await _last_webhook()
    # THE WEEK'S FREE-TRIAL ALLOWANCE, beside the thing that grants it. This is the one
    # URL anybody checks when billing looks wrong, and "why has the trial stopped being
    # offered" is now a question it can answer — the alternative is reading it off the
    # public config and working out whether `full` was the cause.
    out["trial_cap"] = await trial_cap.state(db)
    out["waitlist"] = await db.waitlist.count_documents({})
    return out


@api_router.get("/telegram/status")
async def telegram_status(token: Optional[str] = None):
    """What Telegram thinks the current wiring is — the URL it is delivering to, anything
    it is failing on, and how far behind it has fallen. `pending_update_count` sitting high
    with a `last_error_message` is the shape of a bot that looks alive and answers nobody."""
    _check_tools_token(token)
    out = {"bot_token_set": bool(telegram_bot.BOT_TOKEN),
           "webhook_secret_set": bool(telegram_bot.WEBHOOK_SECRET)}
    if not telegram_bot.BOT_TOKEN:
        return {**out, "note": "TELEGRAM_BOT_TOKEN is not set on this backend"}
    try:
        out["telegram"] = (await telegram_bot.webhook_info()).get("result")
    except Exception as e:
        out["error"] = str(e)
    # THE PAID CHANNEL, CHECKED RATHER THAN ASSUMED. Its setup has three parts and two are
    # invisible: the id is something you can see in the dashboard, but whether the bot is
    # actually IN the channel and whether it holds the invite-users right are not. If
    # either is missing the only symptom is an invite button that fails — for a paying
    # member, at the worst possible moment. Asking Telegram here turns that into a check
    # that can be run once, before anybody depends on it.
    out["vip_channel"] = await telegram_bot.vip_check()
    # Whether `chat_member` is actually being delivered. Telegram only sends it when asked
    # for by name, and a webhook registered before that was requested keeps working in
    # every other respect while silently never reporting a join — which is what records who
    # in the channel paid.
    allowed = (out.get("telegram") or {}).get("allowed_updates")
    out["member_updates"] = (
        "chat_member" in allowed if isinstance(allowed, list)
        else "unknown — re-register to be sure")
    out["menu"] = [c["command"] for c in telegram_bot.COMMANDS]
    return out


@api_router.get("/share/rows")
async def share_rows(days: int = 3, limit: int = 12, token: Optional[str] = None,
                     boards: str = SHARE_BOARDS_DEFAULT, streak_grid: bool = False):
    """The raw rows behind the shared boards, for the scheduled draft job.

    Returns ROWS, not rendered text, on purpose. The share format lives in the frontend
    (frontend/src/lib/shareText.js) and is used by both the share buttons and
    tools/social_draft.mjs, so that a scheduled post and one a person clicks out an hour
    earlier cannot look different. Rendering here would be a second copy of that format,
    and a second copy is how they drift.

    GATED with the tools token rather than left open, because the streak screen is the
    paid product — `/streaks` itself requires a member. This endpoint reaches the same
    data, so it gets the same protection the other automation endpoints get, and the
    workflow holds the token as a repo secret.

    `data_age_hours` rides along so the caller can refuse to draft from stale numbers:
    a post is public and permanent in a way a stale screen is not.

    `boards` NAMES WHAT TO BUILD, and defaults to the two the daily poster uses. The other
    three — mismatches, chase, value — exist for the angle MENU: a message that offers every
    kind of angle the site finds rather than only the one board a streak post happens to
    come from. A streak is one reading of a game and the weakest one on its own (five
    clears could be five coin flips); a mismatch is about the opponent, the chase board is
    about game state, and the value board is about a price. Handing over only streaks makes
    every post the same claim.

    They are OPT-IN because each walks the whole team collection, and making the Tuesday
    game post pay for three boards it will not read is how a free-tier backend times out.

    WHY THESE BYPASS THEIR OWN ROUTES' GATES. `/top-mismatches` and `/chase-board` trim to a
    preview for a non-member and `/value-board` refuses one outright. Those gates guard the
    BROWSER — they are what stops the paid product being read for free. This endpoint is
    already gated, by the tools token, on behalf of the one person who owns the data. Going
    through the browser-facing gates with a guest identity would hand the owner three rows
    of their own board."""
    _check_tools_token(token)
    want = {b.strip() for b in (boards or "").split(",") if b.strip()}
    unknown = want - set(SHARE_BOARDS)
    if unknown:
        # Named boards fail loudly. A typo'd board name silently returning nothing would
        # look identical to a quiet day, and the caller would post nothing and log success.
        raise HTTPException(status_code=400,
                            detail=f"unknown board(s): {', '.join(sorted(unknown))}; "
                                   f"known: {', '.join(SHARE_BOARDS)}")
    now = datetime.now(timezone.utc)
    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    age_h = None
    if newest and newest[0].get("synced_at"):
        try:
            age_h = round((now - datetime.fromisoformat(newest[0]["synced_at"])).total_seconds() / 3600, 1)
        except Exception:
            age_h = None

    out = {
        "generated_at": now.isoformat(),
        "data_age_hours": age_h,
        "within_days": days,
        "boards": sorted(want),
    }

    # HOW LONG EACH BOARD TOOK, because this endpoint stopped answering inside the
    # caller's 60-second timeout and nothing anywhere could say which part was slow.
    #
    # The docstring above already warns that each board walks the whole team collection,
    # so "it is heavy" was known and useless: the question is WHICH pass, and the
    # difference matters because `fixtures` alone runs a chase scan plus one full streak
    # scan per grid entry, while `streaks` is a single pass. Guessing between them means
    # optimising the wrong one and finding out a day later, from a post that did not go.
    #
    # Measured here rather than in the caller: the caller sees one number for the whole
    # request and cannot break it down, and the request is the thing that times out — so
    # when it does, the caller has nothing to report but the timeout it already knew about.
    timings: Dict[str, int] = {}

    async def timed(name, coro):
        t0 = time.perf_counter()
        try:
            return await coro
        finally:
            timings[name] = round((time.perf_counter() - t0) * 1000)

    # ONE SCAN OF THE TEAM COLLECTION FOR THE WHOLE ENDPOINT.
    #
    # This is the request that stopped the daily post. It gathers every board in one go —
    # a streak pass per grid entry, the fixture board, the mismatches, the chase board,
    # the combined board and the value board — and each of them scans the whole team
    # collection for itself. `_combined_rows` alone accounted for seven of those scans
    # before its own scope was added; the rest still paid separately.
    #
    # Scoped here rather than only inside _combined_rows because this handler is where
    # the repeats are worst and where the timeout actually bit: the draft job gave up at
    # 120 seconds on 25 and 26 November and the post simply did not go, two days running.
    #
    # Nothing is cached between requests — see _teams_scan — so every board still reads
    # what the database holds now.
    with _teams_scope():
        return await _share_rows_gather(want, days, limit, streak_grid, out, timed,
                                        timings)


async def _share_rows_gather(want, days, limit, streak_grid, out, timed, timings):
    if "streaks" in want and streak_grid:
        # ALL FOUR CUTS, the same grid /export/streaks builds.
        #
        # WHY THIS IS OPT-IN. The default below returns over/team only, and the daily X
        # draft depends on that: tweetStat's `counted` filters on direction but NOT on
        # subject, so a match-total row arriving in this list would be counted as a team
        # streak and the post would claim "N teams have won 9+ corners". Widening the
        # default would corrupt the one output nobody checks by hand.
        #
        # The spreadsheet wants all four, because the workbook this feeds was built by
        # hand with exactly these — 39 team overs, 62 team unders, 36 match unders in the
        # 2026-10-01 edition — and the generated one shipped with only the first kind.
        #
        # The match-over floor is 7, not 3: at 3 every fixture in the database qualifies.
        grid = (("over", "team", 3), ("under", "team", 3),
                ("over", "match", 7), ("under", "match", 3))
        rows = []
        for d, subj, floor in grid:
            got = await timed(f"streaks:{d}/{subj}", streaks(
                league_id="all", side="overall", window=5, min_hits=5,
                threshold=None, min_line=floor, within_days=days,
                direction=d, subject=subj, user={}))
            rows.extend(got[:limit])
        out["streaks"] = rows
    elif "streaks" in want:
        # The same grid the Streak Finder opens on, so the draft matches the screen the
        # numbers would be checked against.
        streaks_rows = await timed("streaks", streaks(
            league_id="all", side="overall", window=5, min_hits=5,
            threshold=None, min_line=3, within_days=days,
            direction="over", subject="team", user={}))
        out["streaks"] = streaks_rows[:limit]
    if "fixtures" in want:
        board = await timed("fixtures", _fixture_board(
            days=days, per_day=5, league_id="all", user={}))
        out["fixtures"] = [f for d in (board.get("days") or [])
                           for f in (d.get("fixtures") or [])][:limit]
    if "mismatches" in want:
        out["mismatches"] = await timed("mismatches", _all_mismatches(days, limit))
    if "chase" in want:
        out["chase"] = await timed("chase", _chase_board(days, limit))
    if "combined" in want:
        # AGREEMENT, which none of the others answer. streaks says a side keeps clearing a
        # line, mismatches says this attack meets that defence, chase says game state —
        # this is the same team and the same fixture turning up on more than one of them.
        #
        # ALREADY FILTERED FOR THE POSTER, like the value board below: an implausible band
        # is a price stored against the wrong line, and the daily post is the last place it
        # should surface. _combined_rows attaches the band; this drops it.
        rows = await timed("combined", _combined_rows(within_days=days, user={}))
        out["combined"] = [r for r in rows
                           if (r.get("best") or {}).get("credibility") != "implausible"][:limit]
    if "value" in want:
        # ONLY THE ROWS THAT ARE ACTUALLY BETS. The board deliberately keeps every price as
        # a row so nothing vanishes unexplained, and those `status` rows are the right
        # answer on a screen someone is debugging. In a menu of angles to post, a price on
        # a game that has kicked off is not an angle.
        rows = await timed("value", value_board(
            within_days=days, min_ev=0.0, limit=limit, user={}))
        out["value"] = [r for r in rows if r.get("status") == "ok"]
    out["timings_ms"] = timings
    return out


# ----------------------------- Stat picks -----------------------------
#
# WHAT A STAT PICK IS, AND WHY IT IS NOT THE VALUE BOARD AGAIN.
#
# The value board answers "where is the price wrong". This answers a different and far
# more postable question: "how often has this exact bet landed, and what is it paying".
# One is the model's opinion; the other is a COUNT, and a count is the thing a reader can
# check for themselves against the form table the site already publishes. The post that
# travels is the count, with the price next to it.
#
# BOTH NUMBERS OR NO ROW. A hit rate with no price is a stat, not a pick; a price with no
# hit rate is the value board. A row here carries the rate, its denominator, the price,
# the bookmaker that quoted it and the model's edge, or it does not exist.
#
# THE DENOMINATOR IS TEN, AND IT IS REPORTED RATHER THAN ASSUMED. corner_counts measures
# the last LEAK_WINDOW games. A post reading "(11/15)" over a number computed across ten
# games is the one mistake in this format nobody can argue their way out of afterwards, so
# `games` rides on every row and the caller prints what it is given.
#
# AND SO DOES THE SCOPE. corner_counts falls back from a venue pool to all games when the
# venue holds fewer than CARD_MIN_VENUE, and reports which it used. "8/10 at home" and
# "8/10" are different claims about different populations.

#: The plus-lines a stat pick may carry. Measured: 5+/6+ team corner lines returned
#: +48.47u over 90 settled bets, 4+ and below -12.90u over 29, and 7+ has 12 bets on it.
#: LEAK_LINES caps what can be counted at all, so 7+ is not reachable here in any case.
STAT_PICK_BAND = (5, 6)
#: Seven from ten. Lower bars put rows on the card whose rate is indistinguishable from
#: the line's own implied probability, which is not a stat pick, it is a coin toss.
STAT_PICK_MIN_HIT = 0.70
#: Below this the price is not worth a post whatever the rate.
STAT_PICK_MIN_ODDS = 1.50
STAT_PICK_MIN_EV = 0.0
#: TWO PER FIXTURE, NOT THREE. Fixtures published with three or more angles returned
#: -4.4% over 112u against +13.0% over 512.5u for those with one or two. The cap is a
#: parameter so it can be widened deliberately, and it defaults to what the ledger says.
STAT_PICK_PER_GAME = 2
#: THE SMALLEST DENOMINATOR THIS WILL PUBLISH, and the first live run is why it exists.
#: corner_counts answers on a VENUE pool and only widens below CARD_MIN_VENUE, which is 5
#: — so a side with six home games on record came back "(5/6 H)" and one with four came
#: back "(3/4)". Both cleared a 70% bar and neither is a stat pick: the card announces
#: itself as "landing 7+ from their last 10" and then showed a row that could not possibly
#: have done that. Below this floor the count is retaken over ALL games, which is the
#: deeper pool, and `scope` reports the change; a side still short of it after that has
#: not played enough football to make a claim about.
STAT_PICK_MIN_GAMES = 8

#: Mirrors frontend/src/lib/priceSource.js. `demo` and anything unrecognised are absent on
#: purpose: the seeders stamp their jitter as demo, and an edge measured against that is
#: the model finding value in its own noise.
REAL_PRICE_SOURCES = ("manual", odds_feed.SOURCE)


def stat_pick_fault(market: dict, hits: Optional[int], games: int, *,
                    band=STAT_PICK_BAND, min_hit: float = STAT_PICK_MIN_HIT,
                    min_odds: float = STAT_PICK_MIN_ODDS,
                    min_ev: float = STAT_PICK_MIN_EV,
                    min_games: int = STAT_PICK_MIN_GAMES) -> str:
    """Why this rung cannot be a stat pick, or "" when it can.

    A REASON RATHER THAN A BOOLEAN, for the same purpose value_board's `status` serves: a
    card that came back short has to be able to say whether nothing was priced, nothing
    cleared the rate, or nothing cleared the price — three different problems with three
    different fixes, which "no picks today" distinguishes not at all.
    """
    if not market:
        return "no_market"
    if market.get("group") not in ("home", "away"):
        return "not_a_team_line"
    line = market.get("line")
    if line is None:
        return "no_line"
    plus = int(line) + 1
    if plus not in band:
        return "outside_band"
    if market.get("price_source") not in REAL_PRICE_SOURCES:
        return "no_real_price"
    if not market.get("book"):
        # The feed takes the best of 33 books. An edge at a book the reader has no account
        # with is not a bet they can place, and quoting it unattributed implies they can.
        return "no_book"
    odds = market.get("book_odds")
    if odds is None or odds < min_odds:
        return "below_odds_floor"
    ev = market.get("ev")
    if ev is None or ev < min_ev:
        return "below_ev_floor"
    if not games:
        return "no_games"
    if games < min_games:
        # A RATE NEEDS A POPULATION. 3 from 4 clears a 70% bar and says almost nothing,
        # and printing it under a card headed "7+ from their last 10" is the card
        # contradicting its own rule in the same breath.
        return "too_few_games"
    if hits is None:
        return "line_not_counted"
    if hits / games < min_hit:
        return "below_hit_rate"
    return ""


def stat_pick_row(row: dict, market: dict, counts: dict, opp: dict) -> dict:
    """One postable row: the bet, the count behind it, and the price in front of it."""
    plus = int(market["line"]) + 1
    games = counts.get("games") or 0
    hits = (counts.get("hits") or {}).get(str(plus))
    side = "home" if market["group"] == "home" else "away"
    return {
        "fixture_id": row.get("fixture_id"),
        "league_id": row.get("league_id"), "league_name": row.get("league_name"),
        "kickoff": row.get("date"),
        "home_name": row.get("home_name"), "away_name": row.get("away_name"),
        "team": row.get("home_name") if side == "home" else row.get("away_name"),
        "side": side,
        "line": market["line"], "plus": plus,
        "price": market.get("book_odds"), "book": market.get("book"),
        "price_source": market.get("price_source"),
        "fair": market.get("fair_odds"), "prob": market.get("prob"),
        "ev": market.get("ev"),
        "hits": hits, "games": games,
        # Which pool the count came from, so the caller can name the venue only when the
        # venue is what was measured. See corner_counts.
        "scope": counts.get("scope"), "avg": counts.get("avg"),
        # The other half of the argument, carried but not required: how often the defence
        # it is meeting has shipped this many. A caller may print it or ignore it.
        "opp_hits": (opp.get("hits") or {}).get(str(plus)),
        "opp_games": opp.get("games") or 0,
        "opp_scope": opp.get("scope"),
        "market_key": market.get("key"),
    }


# ----------------------------- Per-fixture angle threads -----------------------------
#
# WHAT THIS SERVES THAT THE VALUE BOARD DOES NOT. The board is a shortlist ACROSS games —
# the best rung from each, ranked. This is the opposite cut: one side of one fixture, with
# EVERY rung of its ladder that clears the floor, in line order. Five rows reading 5+
# through 9+ with the edge widening is one argument about one team's corner distribution;
# the same five rows scattered across a board are five unrelated claims.
#
# AND IT CARRIES THE DISTRIBUTION, which is the reason the ladder has the shape it has.
# The clip that goes with the post draws it behind the rungs, so it has to come from the
# same request and the same lambdas — a curve fetched separately could be drawn off a
# model that had since been resynced, and the picture would disagree with the numbers in
# front of it.

#: Rungs under this are not part of the argument.
ANGLE_MIN_EV = 0.0
#: Below this many books behind a price, a rung is MARKED, never dropped. The long lines
#: carry the biggest edges and are the ones a single book most often has stale; which to
#: publish is the poster's judgement, and an endpoint that quietly removed them would be
#: editing the argument on their behalf.
ANGLE_THIN_BOOKS = 2


@api_router.get("/share/angles")
async def share_angles(token: Optional[str] = None, days: int = 3,
                       min_ev: float = ANGLE_MIN_EV, min_rungs: int = 2,
                       league_id: Optional[str] = None, limit: int = 20):
    """One side of one fixture, with its whole EV+ corner ladder and the model's curve.

    ROWS, NOT TEXT. The post format lives in frontend/src/lib/anglePost.js and is used by
    the share buttons as well as the scheduled job; rendering it here would be a second
    copy of the format, and two copies drift.

    GATED with the tools token like every other automation endpoint: the hit rates and the
    curve are public on each fixture page, but the prices and the edge are the product.
    """
    _check_tools_token(token)
    days = max(1, min(int(days), 14))

    rows = await value_board(within_days=days, min_ev=-1000.0, limit=200,
                             league_id=league_id, ladder=True, user={})
    ok = [r for r in rows if r.get("status") == "ok"]

    fixtures = {f["fixture_id"]: f for f in await db.fixtures.find(
        {"fixture_id": {"$in": [r["fixture_id"] for r in ok]}}, {"_id": 0}).to_list(5000)}
    team_ids = {tid for f in fixtures.values()
                for tid in (f.get("home_team_id"), f.get("away_team_id")) if tid}
    teams = {t["team_id"]: t for t in await db.teams.find(
        {"team_id": {"$in": list(team_ids)}}, {"_id": 0}).to_list(10000)}
    leagues = {l["league_id"]: l for l in await db.leagues.find({}, {"_id": 0}).to_list(200)}

    out, faults = [], {}
    for r in ok:
        fx = fixtures.get(r["fixture_id"])
        home = teams.get((fx or {}).get("home_team_id"))
        away = teams.get((fx or {}).get("away_team_id"))
        if not fx or not home or not away:
            faults["no_teams"] = faults.get("no_teams", 0) + 1
            continue

        # THE CURVE COMES FROM THE SAME CALL AS THE PRICES. Recomputed here rather than
        # carried on the board because value_board does not ask for a distribution, and a
        # second round trip for it is a second chance for the two to disagree.
        lg = leagues.get(fx.get("league_id"), {})
        doc = (await _odds_for_many([r["fixture_id"]])).get(r["fixture_id"]) or {}
        model = fixture_model_from(home, away, lg, doc.get("odds") or {},
                                   with_distribution=True)
        dists = model.get("distribution") or {}

        for group in ("home", "away"):
            rungs = []
            for m in (r.get("ladder") or []):
                if m.get("group") != group:
                    continue
                price, prob = m.get("book_odds"), m.get("prob")
                if price is None or prob is None:
                    continue
                if m.get("price_source") not in REAL_PRICE_SOURCES:
                    faults["no_real_price"] = faults.get("no_real_price", 0) + 1
                    continue
                # ev_percent is the app's own, so a rung here and the same rung on the
                # board cannot report two different edges.
                ev = ev_percent(price, prob / 100.0)
                if ev is None or ev < min_ev:
                    continue
                quotes = m.get("quotes") or []
                rungs.append({**m, "ev": round(ev, 1), "books": len(quotes)})
            if len(rungs) < max(1, min_rungs):
                if rungs:
                    faults["too_few_rungs"] = faults.get("too_few_rungs", 0) + 1
                continue
            rungs.sort(key=lambda x: x.get("line") or 0)
            out.append({
                "fixture_id": r["fixture_id"], "group": group,
                "league_id": r.get("league_id"), "league_name": r.get("league_name"),
                "date": r.get("date"),
                "home_name": r.get("home_name"), "away_name": r.get("away_name"),
                "lambda_total": r.get("lambda_total"),
                "lambda": (model.get("lambdas") or {}).get(group),
                # Only this side's curve: the clip is about one team's corner count, and
                # shipping both doubles the payload for a picture nobody draws.
                "dist": dists.get(group) or [],
                "ladder": rungs,
                "rungs": len(rungs),
                "best_ev": max(x["ev"] for x in rungs),
                "thin_rungs": sum(1 for x in rungs
                                  if 0 < x["books"] < ANGLE_THIN_BOOKS),
                "unquoted": sum(1 for x in rungs if not x["books"]),
            })

    # BIGGEST ARGUMENT FIRST, then kick-off. A thread is worth posting in proportion to
    # how far the ladder runs, not to how soon it kicks off.
    out.sort(key=lambda a: (-a["rungs"], -a["best_ev"], a.get("date") or ""))
    return {"angles": out[:max(1, min(limit, 60))], "faults": faults,
            "days": days, "min_ev": min_ev, "min_rungs": min_rungs,
            "thin_books": ANGLE_THIN_BOOKS,
            "generated_at": datetime.now(timezone.utc).isoformat()}


@api_router.get("/share/stat-picks")
async def share_stat_picks(token: Optional[str] = None, days: int = 2,
                           min_hit: float = STAT_PICK_MIN_HIT,
                           min_odds: float = STAT_PICK_MIN_ODDS,
                           min_ev: float = STAT_PICK_MIN_EV,
                           min_games: int = STAT_PICK_MIN_GAMES,
                           per_game: int = STAT_PICK_PER_GAME,
                           band: str = "5,6", limit: int = 40):
    """Priced corner lines that have also been landing, as rows for the X post.

    ROWS, NOT TEXT, for the reason /share/rows gives: the post format lives in the
    frontend and is used by the share buttons as well as the scheduled job, so rendering
    it here would be a second copy of the format and the two would drift.

    GATED with the tools token like every other automation endpoint. The hit rates are
    already public on each fixture page; the PRICES and the edge are not, and this joins
    them.
    """
    _check_tools_token(token)
    try:
        want = tuple(int(b) for b in (band or "").split(",") if b.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"band must be integers, got {band!r}")
    if not want:
        raise HTTPException(status_code=400, detail="band needs at least one plus-line")
    # Lines outside what corner_counts measures can never produce a rate, and silently
    # returning nothing for them would look like a quiet day rather than a bad request.
    unmeasurable = [b for b in want if b not in LEAK_LINES]
    if unmeasurable:
        raise HTTPException(
            status_code=400,
            detail=f"no hit rate is measured for {unmeasurable}; "
                   f"countable plus-lines are {list(LEAK_LINES)}")

    rows = await value_board(within_days=days, min_ev=-1000.0, limit=200, user={})
    ok = [r for r in rows if r.get("status") == "ok"]

    team_ids = set()
    fixtures = {f["fixture_id"]: f for f in
                await db.fixtures.find({"fixture_id": {"$in": [r["fixture_id"] for r in ok]}},
                                       {"_id": 0}).to_list(5000)}
    for f in fixtures.values():
        team_ids.update((f.get("home_team_id"), f.get("away_team_id")))
    teams = {t["team_id"]: t for t in
             await db.teams.find({"team_id": {"$in": [t for t in team_ids if t]}},
                                 {"_id": 0}).to_list(10000)}

    out, faults = [], {}
    for r in ok:
        fx = fixtures.get(r["fixture_id"])
        if not fx:
            faults["no_fixture"] = faults.get("no_fixture", 0) + 1
            continue
        home, away = teams.get(fx.get("home_team_id")), teams.get(fx.get("away_team_id"))
        if not home or not away:
            faults["no_teams"] = faults.get("no_teams", 0) + 1
            continue
        picks = []
        for m in [r.get("best"), *(r.get("alternatives") or [])]:
            if not m:
                continue
            side = m.get("group")
            if side == "home":
                team, venue, opp_t, opp_v = home, "home", away, "away"
            elif side == "away":
                team, venue, opp_t, opp_v = away, "away", home, "home"
            else:
                faults["not_a_team_line"] = faults.get("not_a_team_line", 0) + 1
                continue
            counts = corner_counts(team, venue, "corners_for")
            # THE VENUE POOL IS PREFERRED AND NOT INSISTED ON. corner_counts widens below
            # CARD_MIN_VENUE (5), which still leaves "(5/6 H)" publishable; this widens
            # again at the floor this card actually needs. `scope` changes with it, so the
            # post says "8/10" rather than "8/10 H" and the claim follows the population.
            if (counts.get("games") or 0) < min_games:
                counts = corner_counts(team, "overall", "corners_for")
            plus = int(m["line"]) + 1
            why = stat_pick_fault(m, (counts.get("hits") or {}).get(str(plus)),
                                  counts.get("games") or 0, band=want, min_hit=min_hit,
                                  min_odds=min_odds, min_ev=min_ev, min_games=min_games)
            if why:
                faults[why] = faults.get(why, 0) + 1
                continue
            opp_counts = corner_counts(opp_t, opp_v, "corners_against")
            if (opp_counts.get("games") or 0) < min_games:
                opp_counts = corner_counts(opp_t, "overall", "corners_against")
            picks.append(stat_pick_row(r, m, counts, opp_counts))
        # BEST RATE FIRST WITHIN A FIXTURE, then edge. The rate is what the post is about;
        # the edge decides ties, so two lines landing equally often are ordered by which
        # is better priced rather than by which the ladder happened to list first.
        picks.sort(key=lambda p: (-(p["hits"] / p["games"]), -(p["ev"] or 0)))
        if len(picks) > per_game:
            faults["over_per_game_cap"] = faults.get("over_per_game_cap", 0) \
                + len(picks) - per_game
        out.extend(picks[:max(0, per_game)])

    out.sort(key=lambda p: ((p.get("kickoff") or ""), -(p["hits"] / p["games"])))
    return {"picks": out[:max(1, limit)], "faults": faults,
            "window": LEAK_WINDOW, "min_hit": min_hit, "min_odds": min_odds,
            "min_ev": min_ev, "min_games": min_games,
            "per_game": per_game, "band": list(want),
            "days": days, "generated_at": datetime.now(timezone.utc).isoformat()}


@api_router.get("/share/bets")
async def share_bets(token: Optional[str] = None, day: Optional[str] = None,
                     min_ev: float = 0.0, freeze: bool = True,
                     count: int = VALUE_PICK_COUNT, settle: bool = True,
                     days: int = 1):
    """The day's priced bets, with whatever has been graded so far — the card's payload.

    FREEZE THEN READ, IN THAT ORDER AND IN ONE CALL. The morning run freezes the day's
    bets and draws them; the evening run freezes nothing new (every game has kicked off,
    and the shortlist drops those) and draws the same bets with their results. One
    endpoint rather than two means a card can only ever show rows that are on the
    ledger — there is no path by which something is published and not recorded.

    `freeze=false` reads without writing, for a preview that must not create a record.

    `days` LOOKS FORWARD ONLY WHEN TODAY IS EMPTY, and that order matters. Today's card is
    the one worth posting — its prices can still be taken — so a day with bets on it is
    never buried under tomorrow's. It is when today has nothing that the next few days are
    worth showing instead of silence, and each of those days gets its own card rather than
    being merged into one: they settle on different evenings, and a card that mixed them
    could not carry a day's result.

    AND LOOKING AHEAD STILL FREEZES. A bet shown for tomorrow is a published bet, recorded
    at the price that was there when it was shown — which is the price a reader could have
    taken when they read it. The alternative is a card nobody is accountable for.

    IT CAN COME BACK EMPTY AND THAT IS A REAL ANSWER. No odds stored, nothing clearing the
    floor, or a quiet window all produce no cards, and the caller is expected to post
    nothing rather than an empty one. `note` names which hurdle each price fell at,
    because "quiet day" and "the token is wrong" look identical from the outside.
    """
    _check_tools_token(token)
    day = day or value_pick_day()
    horizon = max(1, min(days, 7))
    # Every day already on the ledger for this window, so an evening run redraws what was
    # frozen this morning even though those games have now kicked off and no longer
    # qualify. The card is a record by then, not a shortlist.
    last = (date.fromisoformat(day) + timedelta(days=horizon - 1)).isoformat()
    known = {p["date"] for p in await db.picks.find(
        {**CARD_PICKS, "date": {"$gte": day, "$lte": last}},
        {"_id": 0, "date": 1}).to_list(500)}

    by_day, drops = await _value_day_map(day, horizon, min_ev, count)
    # Today first, then the days that have something — but only while today is empty.
    wanted = [day] if (day in by_day or day in known) else [d for d in sorted(by_day)][:horizon]
    frozen = 0
    if freeze:
        for d in wanted:
            frozen += (await _snapshot_value_picks(d, min_ev, count,
                                                   rows=by_day.get(d, [])))["inserted"]
    if settle:
        # Grade what can be graded. Idempotent and throttled to once a minute, so the
        # morning card does not pay for a settlement run that has nothing to do.
        await _run_settlement()

    cards = []
    for d in wanted:
        picks = await db.picks.find({**CARD_PICKS, "date": d}, {"_id": 0}).to_list(100)
        picks.sort(key=lambda p: (p.get("kickoff") or "", p.get("home") or ""))
        if not picks:
            continue
        cards.append({"day": d, "rows": [{**p, "profit": _pick_profit(p)} for p in picks],
                      "summary": _record(picks)})

    note = ""
    if not cards:
        stored = await db.odds.count_documents({})
        if not stored:
            note = "no prices stored at all — nothing can have an EV"
        else:
            # WHICH HURDLE THEY FELL AT. "Nothing cleared the floor" was true and useless:
            # a price typed for next week, a seeded price and a game already kicked off are
            # three different things to go and do something about.
            why = ", ".join(f"{n} {reason}" for reason, n in sorted(drops.items()))
            span = day if horizon == 1 else f"{day} and the {horizon - 1} days after it"
            note = (f"no priced bet cleared EV {min_ev:.0f}% for {span}"
                    + (f" — {why}" if why else " — no prices on a fixture in the window"))
    return {"day": day, "days": horizon, "min_ev": min_ev, "cards": cards,
            "note": note, "drops": drops, "frozen": frozen,
            "generated_at": datetime.now(timezone.utc).isoformat()}


@api_router.get("/export/streaks")
async def export_streaks(days: int = 7, window: int = 5, min_hits: int = 5,
                         side: str = "overall", league_id: Optional[str] = None,
                         include_quiet: bool = False,
                         user: dict = Depends(require_member)):
    """Every streak angle — overs and unders, team corners and match totals — on the
    fixtures kicking off in the next `days`, grouped by fixture. Markdown, built to be
    pasted straight into a chat.

    The main report (/api/export) also carries streak tables, but they are not tied to
    a fixture window and carry no kickoff or opponent, so you cannot tell which game an
    angle belongs to. This one is fixture-first."""
    from fastapi.responses import PlainTextResponse
    lid = league_id or "all"
    # match-total overs need a higher floor or every fixture qualifies at line 3
    grid = [("over", "team", 3), ("under", "team", 3),
            ("over", "match", 7), ("under", "match", 3)]
    by_fixture: Dict[str, dict] = {}
    counts = {f"{d}/{s}": 0 for d, s, _ in grid}
    # THE COMPETITION EACH FIXTURE IS ACTUALLY IN, read up front because the label below
    # needs it. A streak row carries the TEAM's league, which for a European tie is the
    # wrong answer twice over: it files the game under a domestic division, and which
    # division depends on whichever side's row reached the slot first.
    comp_names = {l["league_id"]: l.get("name", l["league_id"])
                  for l in await db.leagues.find({}, {"_id": 0}).to_list(500)}

    for direction, subject, min_line in grid:
        rows = await streaks(league_id=lid, side=side, window=window, min_hits=min_hits,
                             threshold=None, min_line=min_line, within_days=days,
                             direction=direction, subject=subject, user=user)
        for r in rows:
            nf = r.get("next_fixture")
            if not nf:
                continue
            counts[f"{direction}/{subject}"] += 1
            # The fixture's own competition, falling back to the team's league only
            # when the row predates next_fixture carrying one.
            comp_id = nf.get("league_id")
            slot = by_fixture.setdefault(nf["fixture_id"], {
                "date": nf["date"],
                "league": comp_names.get(comp_id) or r["league_name"],
                "league_id": comp_id or r.get("league_id"),
                # A cup tie is weaker evidence than a domestic one — a run earned in one
                # league meeting a defence measured in another — so the export says so
                # rather than leaving the reader to notice the competition name.
                "cross_league": bool(nf.get("cross_league")),
                "home": r["name"] if nf["is_home"] else nf["opponent"],
                "away": nf["opponent"] if nf["is_home"] else r["name"],
                "angles": [], "totals": []})
            entry = {**r, "is_home": nf["is_home"]}
            # a match total is the same bet from either team's side, so keep only the
            # strongest reading of it rather than printing two contradictory lines
            if subject == "match":
                slot["totals"].append(entry)
            else:
                slot["angles"].append(entry)

    for slot in by_fixture.values():
        best = {}
        for t in slot["totals"]:
            key = t["direction"]
            cur = best.get(key)
            better = cur is None or (
                (t["line"] < cur["line"]) if key == "under" else (t["line"] > cur["line"]))
            if better or (cur and t["line"] == cur["line"] and t["hits"] > cur["hits"]):
                best[key] = t
        slot["angles"] += list(best.values())
        slot["angles"].sort(key=lambda a: (a["subject"] != "team", a["direction"]))

    # FIXTURES WITH NO QUALIFYING STREAK, when asked for.
    #
    # WHY THIS IS WORTH HAVING. A European tie routinely has no live streak on either
    # side: the run has to be five from five at the floor, and a side that has played two
    # cup games and a league cup round in the window simply has not strung one together.
    # The game is still worth looking at — the model projects every fixture whether or not
    # a streak survived — and leaving it out means the one competition somebody explicitly
    # wants on the sheet is the one most likely to be absent from it.
    #
    # THEY ARE MARKED, NOT MIXED IN. A row with a streak behind it and a row with only a
    # projection are different strengths of evidence, and a sheet that presented them
    # identically would be the "confident number with nothing measured behind it" failure
    # this file warns about elsewhere. Each quiet fixture says so on its heading and
    # carries the projection rather than an angle list.
    quiet_rows = []
    if include_quiet:
        projected = await _fixture_projections(days=days, league_id=lid)
        for fid, pr in projected.items():
            if fid in by_fixture:
                continue
            quiet_rows.append({
                "date": pr["date"],
                "league": pr.get("league_name") or pr["league_id"],
                "league_id": pr["league_id"],
                "cross_league": bool(pr.get("cross_league")),
                "home": pr["home"], "away": pr["away"],
                "angles": [], "totals": [], "projection_only": pr})

    fixtures = sorted(list(by_fixture.values()) + quiet_rows, key=lambda f: f["date"])
    now = datetime.now(timezone.utc)
    out = [f"# Corner streaks — fixtures in the next {days} days",
           f"Generated {now.strftime('%Y-%m-%d %H:%M UTC')} · window {min_hits}/{window} · "
           f"side {side} · league {lid}"
           + (f" · including {len(quiet_rows)} fixtures with no live streak"
              if include_quiet else ""),
           "",
           "Every team/match angle whose streak is live going into the fixture. Model prices are "
           "this app's own (v3); book odds and edge appear only where odds have been pasted in.",
           "An UNDER line is a whole number — landing exactly on it is a void, which does not "
           "break the streak and is excluded from the hit count.",
           "A match-total angle comes from one team's own recent games, so a fixture can show "
           "both an over and an under total — they describe the two sides' different histories, "
           "not a contradiction. The team is named on each.",
           "",
           f"**{len(by_fixture)} fixtures with a live streak** · "
           + " · ".join(f"{k} {v}" for k, v in counts.items())
           + (f" · plus {len(quiet_rows)} projection-only" if quiet_rows else ""),
           ""]

    # Coverage, so "where are my other leagues?" is answerable from the export itself.
    # A league can be absent for two very different reasons and they need telling
    # apart: no fixtures stored in the window, or fixtures but nothing qualified.
    # Only the first is a data problem.
    all_leagues = dict(comp_names)
    all_fx = await db.fixtures.find({} if lid == "all" else {"league_id": lid},
                                    {"_id": 0}).to_list(NEXT_FIXTURE_SCAN)
    horizon = now + timedelta(days=days)
    fx_by_league = defaultdict(int)
    for f in all_fx:
        try:
            dt = datetime.fromisoformat(f["date"].replace("Z", "+00:00"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if now <= dt <= horizon:
            fx_by_league[f["league_id"]] += 1
    # KEYED ON COMPETITION ID, NOT ON THE DISPLAY NAME. Comparing names was the second
    # half of the Champions League false negative: the fixtures were counted under `ucl`
    # and the angles were labelled "Premier League", so the two sets could never meet and
    # every European competition was reported as having produced nothing.
    # ONLY FIXTURES THAT ACTUALLY CARRY AN ANGLE. With include_quiet on, `fixtures` also
    # holds projection-only rows, and counting those here would have the coverage line
    # report a competition as having produced a qualifying streak when what it produced
    # was a projection — re-introducing the false positive this check exists to prevent,
    # pointing the other way.
    with_angles = {f.get("league_id") for f in fixtures if f.get("angles")}
    quiet = sorted(all_leagues.get(k, k) for k in fx_by_league if k not in with_angles)
    none_stored = sorted(n for k, n in all_leagues.items() if not fx_by_league.get(k))
    out += [f"Coverage: {sum(fx_by_league.values())} fixtures in this window across "
            f"{len(fx_by_league)} leagues; angles found in {len(with_angles)} of them.", ""]
    if quiet:
        out.append(f"- Fixtures but no qualifying streak ({len(quiet)}): {', '.join(quiet)}")
    if none_stored:
        out.append(f"- No fixtures stored in this window ({len(none_stored)}): "
                   f"{', '.join(none_stored)}")
        out.append("  (a league playing this week that appears here has not synced — "
                   "run a refresh)")
    out.append("")
    if not fixtures:
        out.append("_No streaks match this window. Try more days, a lower min_hits, or a wider "
                   "window._")
        return PlainTextResponse("\n".join(out))

    day = None
    for fx in fixtures:
        d = fx["date"][:10]
        if d != day:
            day = d
            try:
                pretty = datetime.fromisoformat(fx["date"].replace("Z", "+00:00")).strftime("%a %d %b")
            except Exception:
                pretty = d
            out.append(f"\n## {pretty}")
        tie = " · cup tie, form from two leagues" if fx.get("cross_league") else ""
        quiet = " · NO LIVE STREAK — model projection only" if fx.get("projection_only") else ""
        out.append(f"\n### {fx['date'][11:16]} · {fx['league']} · "
                   f"{fx['home']} v {fx['away']}{tie}{quiet}")
        pr = fx.get("projection_only")
        if pr:
            # The projection, and the sample behind it, so a thin row reads as thin
            # rather than as a quiet one.
            out.append(f"- **projected corners** — {pr['home']} {pr['lambda_home']} · "
                       f"{pr['away']} {pr['lambda_away']} · total {pr['lambda_total']}")
            bits = [f"league par {pr['league_avg_total']}",
                    f"edge x{pr['corner_edge']}",
                    f"games {pr['home_games']}/{pr['away_games']}"]
            if pr.get("transfer_note"):
                bits.append(pr["transfer_note"])
            out.append(f"  {' · '.join(bits)}")
            for a in pr.get("angles") or []:
                out.append(f"- {a.get('label') or a.get('headline') or 'mismatch'}")
            continue
        for a in fx["angles"]:
            proj = a.get("projection") or {}
            bits = [f"{a['direction']}/{a['subject']}", _streak_record(a),
                    f"avg {a['avg']}",
                    f"streak {a['streak']['length']}" + (
                        f" since {a['streak']['start_date'][:10]}" if a['streak'].get('start_date') else ""),
                    f"best {a['longest']['length']}"]
            venue = "" if a["subject"] == "match" else f" ({'H' if a['is_home'] else 'A'})"
            out.append(f"- **{_streak_line_label(a)}**{venue} — " + " · ".join(bits))
            recent = ",".join(str(m["corners"]) for m in a["recent"])
            detail = [f"recent {recent}"]
            if proj.get("fair_odds"):
                detail.append(f"model {proj['fair_odds']} ({proj['prob']}%)")
            if proj.get("void_prob"):
                detail.append(f"void {proj['void_prob']}%")
            if proj.get("book_odds"):
                detail.append(f"book {proj['book_odds']} · edge {proj.get('ev')}%")
            if a["subject"] == "team" and proj.get("opp_conceded") is not None:
                detail.append(f"opp concedes {proj['opp_conceded']}")
            out.append(f"  {' · '.join(detail)}")
    return PlainTextResponse("\n".join(out))


@api_router.get("/export")
# MEMBERS ONLY, and it was not. The report and the streak export assemble the same
# boards the paid screens show — every streak, every mismatch, the whole chase board —
# and both were reachable by anyone, from an Export button sitting in the header on
# every page. Calling streaks() from inside another endpoint never runs its dependency,
# so gating the screen never gated the download; the paywall had a side door with a
# label on it.
async def export_report(user: dict = Depends(require_member)):
    from fastapi.responses import PlainTextResponse
    leagues = await db.leagues.find({}, {"_id": 0}).to_list(100)
    leagues.sort(key=lambda l: (l.get("country", ""), l.get("name", "")))
    now = datetime.now(timezone.utc)
    lines = []
    lines.append("# The Corner Model 2.0 — Full Data Export")
    lines.append(f"Generated: {now.strftime('%Y-%m-%d %H:%M UTC')}")
    lines.append("Corner stats are REAL (API-Football). Bookmaker odds are user-entered; model figures are the fair values.\n")

    for lg in leagues:
        lid = lg["league_id"]
        teams = await db.teams.find({"league_id": lid}, {"_id": 0}).to_list(200)
        teams_by_id = {t["team_id"]: t for t in teams}
        fixtures = await db.fixtures.find({"league_id": lid}, {"_id": 0}).to_list(200)
        fixtures.sort(key=lambda f: f["date"])
        all_won = [m["corners_for"] for t in teams for m in _src(t)]
        avg = round(sum(all_won) / len(all_won), 2) if all_won else 0
        lines.append(f"\n## {lg.get('country','')} — {lg.get('name','')} (season {lg.get('season','?')}, avg {avg} corners won/team/game)")

        # Upcoming fixtures with model projections
        lines.append("\n### Upcoming fixtures (model projections)")
        for fx in fixtures:
            h, a = teams_by_id.get(fx["home_team_id"]), teams_by_id.get(fx["away_team_id"])
            if not h or not a:
                continue
            lam = expected_lambdas(h, a)
            conf = confidence_for(h, a)
            d = fx["date"][:10]
            lines.append(f"- {d}  {fx['home_name']} vs {fx['away_name']}  | total λ {lam['total']} (home {lam['home']} / away {lam['away']}) | confidence {conf['label']} ({conf['score']})")

        # Team corner form (real games)
        rows = []
        for t in teams:
            gp = len(_src(t))
            ov = team_split(_src(t), "overall", 0)
            hm = team_split(_src(t), "home", 0)
            aw = team_split(_src(t), "away", 0)
            l5 = team_split(_src(t), "overall", 5)
            rows.append((ov["for_avg"], t["name"], gp, ov, hm, aw, l5, t.get("real_samples", 0)))
        rows.sort(key=lambda x: x[0], reverse=True)
        lines.append("\n### Team corner form — won/conceded per game (real games)")
        lines.append("| Team | GP(real) | Overall W/C | Home W/C | Away W/C | Last5 W/C | Total/g |")
        lines.append("|---|---|---|---|---|---|---|")
        for _, name, gp, ov, hm, aw, l5, rs in rows:
            lines.append(f"| {name} | {rs} | {ov['for_avg']}/{ov['against_avg']} | {hm['for_avg']}/{hm['against_avg']} | {aw['for_avg']}/{aw['against_avg']} | {l5['for_avg']}/{l5['against_avg']} | {ov['total_avg']} |")

    # Cross-league sections
    mism = await _all_mismatches(within_days=None, limit=EXPORT_ROWS)
    lines.append("\n\n## Top corner mismatches (strong team vs leaky defence, all leagues)")
    lines.append("| Team | League | Next | Team/g | Opp conc | Proj λ | Model line |")
    lines.append("|---|---|---|---|---|---|---|")
    for r in mism:
        nf = r.get("next_fixture") or {}
        vs = f"{'vs' if nf.get('is_home') else '@'} {nf.get('opponent','')}"
        lines.append(f"| {r['name']} | {r['league_name']} | {vs} {(nf.get('date') or '')[:10]} | {r['team_for']} | {r['opp_conceded']} | {r['lambda']} | {r['line']}+ @ {r['fair_odds']} |")

    trend = await trends(league_id="all", window=5, metric="total", side="overall", user=user)
    lines.append("\n## Hot form — averaging more total corners than season baseline (Last 5)")
    lines.append("| Team | League | Recent avg | Season avg | Δ |")
    lines.append("|---|---|---|---|---|")
    if len(trend) > EXPORT_ROWS:
        lines.append(f"_Showing the top {EXPORT_ROWS} of {len(trend)}._")
    for r in trend[:EXPORT_ROWS]:
        lines.append(f"| {r['name']} | {r['league_name']} | {r['recent_total']} | {r['season_total']} | +{r['delta']} |")

    strk = await streaks(league_id="all", side="overall", window=5, min_hits=5,
                         threshold=None, min_line=3, within_days=None, user=user)
    lines.append("\n## Consistency streaks — hit a team-corner line in all of last 5 games")
    lines.append("| Team | League | Line | Avg | Current | Longest | Recent (won) |")
    lines.append("|---|---|---|---|---|---|---|")
    if len(strk) > EXPORT_ROWS:
        lines.append(f"_Showing the top {EXPORT_ROWS} of {len(strk)}._")
    for r in strk[:EXPORT_ROWS]:
        rec = ",".join(str(m["corners"]) for m in r["recent"])
        lines.append(f"| {r['name']} | {r['league_name']} | {r['line']}+ (5/5) | {r['avg']} | "
                     f"{r['streak']['length']} | {r['longest']['length']} | {rec} |")

    for subj, title, unit in (("team", "team corners", "won"), ("match", "match total corners", "total")):
        unders = await streaks(league_id="all", side="overall", window=5, min_hits=5,
                               threshold=None, min_line=3, within_days=None,
                               direction="under", subject=subj, user=user)
        lines.append(f"\n## Under streaks — {title} stayed under the line in all of last 5 games")
        lines.append(f"| Team | League | Line | Avg | Current | Longest | Recent ({unit}) |")
        lines.append("|---|---|---|---|---|---|---|")
        if len(unders) > EXPORT_ROWS:
            lines.append(f"_Showing the top {EXPORT_ROWS} of {len(unders)}._")
        for r in unders[:EXPORT_ROWS]:
            rec = ",".join(str(m["corners"]) for m in r["recent"])
            voids = f" ({r['voids']} void)" if r["voids"] else ""
            lines.append(f"| {r['name']} | {r['league_name']} | under {r['line']} ({r['hits']}/{r['settled']}{voids}) | "
                         f"{r['avg']} | {r['streak']['length']} | {r['longest']['length']} | {rec} |")

    return PlainTextResponse("\n".join(lines))


# ----------------------------- Bet Tracking + Kelly -----------------------------

def kelly_fraction(prob: float, book_odds: float) -> float:
    b = book_odds - 1.0
    if b <= 0:
        return 0.0
    q = 1.0 - prob
    f = (b * prob - q) / b
    return max(0.0, round(f, 4))


# ----------------------------- Settling a slip -----------------------------
# A group board full of permanently "pending" rows is a dead board, and asking people to
# come back and mark their own bets is asking them to do the one thing nobody does. So a
# bet settles itself off the same synced match data everything else here is built on.
#
# THE RULES ARE THE STREAK RULES. `settle_streak_leg` already decides an over/under leg
# against a line, including the one that matters: an exact whole-number line on an UNDER
# is a push, not a loss. Reimplementing that here would eventually disagree with the
# streak boards about the same game, so it is called rather than copied.

def parse_market_key(key: str):
    """`home_over_5.5` -> ("home", "over", 5.5). None for anything unrecognised."""
    parts = str(key or "").split("_")
    if len(parts) < 3 or parts[0] not in ("home", "away", "total") or parts[1] not in ("over", "under"):
        return None
    try:
        return parts[0], parts[1], float(parts[-1])
    except ValueError:
        return None


def bet_outcome(bet: dict, home_corners: Optional[int], away_corners: Optional[int]):
    """How a slip landed, or None while it cannot be known yet.

    None means PENDING and is returned for every uncertainty — an unparseable market, a
    fixture with no corners synced, a side that is missing. Guessing here would invent a
    result on somebody's money."""
    parsed = parse_market_key(bet.get("market_key"))
    if parsed is None or home_corners is None or away_corners is None:
        return None
    group, direction, line = parsed
    value = (home_corners if group == "home"
             else away_corners if group == "away"
             else home_corners + away_corners)
    settled = settle_streak_leg(value, line, direction)
    return {WIN: "won", LOSS: "lost", VOID: "void"}[settled]


def _stats_key(value):
    """A fixture id as db.fixture_stats is actually keyed by it: the provider's int.

    THE TYPE IS THE BUG THIS EXISTS TO STOP. sync_real writes `_id: f["fixture"]["id"]`,
    and the provider sends that as a JSON number, so every cached fixture is keyed by an
    INT. Mongo's `$in` does not equate "12345" with 12345, so a string id matches nothing —
    silently, and in a place where "no match" is indistinguishable from "not played yet".

    A non-numeric id passes through unchanged. A synthesized fallback fixture has one, and
    it is supposed to match nothing: that is an invented pairing, not a real match.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    s = str(value).strip()
    if not s:
        return None
    return int(s) if s.isdigit() else s


def _api_fixture_id(bet: dict):
    """The provider's fixture id for a bet, from the bet itself, typed to match the cache.

    NEW BETS CARRY IT. Older ones do not, and they are recoverable because `fixture_id` is
    built as f"{league_id}-{api_id}" — so stripping the league prefix gives it back. Doing
    that here rather than in a migration keeps every slip gradeable without a one-off
    script that has to be remembered and run.

    AND THE RECOVERED ID IS NORMALISED, WHICH IS THE OTHER HALF OF THAT FIX. Stripping a
    prefix off a string leaves a STRING, while fixture_stats is keyed by an int — so the
    recovery path returned an id that could never match anything and every slip it applied
    to stayed pending for ever. The digits were right and the type was wrong, which looked
    exactly like the bug it was meant to have fixed. See _stats_key.

    Returns None rather than guessing when the shape does not match, and a synthesized
    fallback fixture's string id settles nothing, which is correct: those are invented
    pairings, not real matches.
    """
    if bet.get("api_fixture_id"):
        return _stats_key(bet["api_fixture_id"])
    fid, lid = str(bet.get("fixture_id") or ""), str(bet.get("league_id") or "")
    if lid and fid.startswith(lid + "-"):
        return _stats_key(fid[len(lid) + 1:])
    return None


async def settle_pending_bets(user_id: Optional[str] = None) -> dict:
    """Grade every pending bet whose fixture now has a result. Cheap and idempotent.

    IT NO LONGER READS db.fixtures, and that was the whole bug. The sync deletes every
    fixture in a league and re-inserts only the UPCOMING ones, so a match left that
    collection the moment it kicked off — before its corners were ever synced. Settlement
    joined through it, found nothing, returned None for the outcome, and skipped. Every
    slip stayed "pending" indefinitely, which made the Bets page a list of things nobody
    could tell you the result of.

    So the only thing it needs now is the provider's fixture id, which rides on the bet.
    """
    q = {"status": "pending"}
    if user_id:
        q["user_id"] = user_id
    pending = await db.bets.find(q, {"_id": 0}).to_list(2000)
    if not pending:
        return {"checked": 0, "settled": 0}
    # Results live on fixture_stats, keyed by the provider's fixture id. Straight from the
    # bets, so a fixture the sync has since removed settles exactly as well as a live one.
    by_bet = {b["bet_id"]: _api_fixture_id(b) for b in pending}
    api_ids = [i for i in set(by_bet.values()) if i is not None]
    # BOTH TYPES ARE ASKED FOR, AND THE LOOKUP IS NORMALISED. _api_fixture_id now returns
    # the int the cache is keyed by, which fixes the recovery path — but any document
    # written with a string _id by an older writer would then be the one that no longer
    # matches. Asking for both forms and keying the result through _stats_key costs one
    # longer $in list and makes the join independent of how either side was stored.
    wanted = api_ids + [str(i) for i in api_ids if isinstance(i, int)]
    stats = {_stats_key(c["_id"]): c for c in
             await db.fixture_stats.find({"_id": {"$in": wanted}}, {}).to_list(4000)} if wanted else {}
    settled = 0
    for b in pending:
        st = stats.get(by_bet.get(b["bet_id"])) or {}
        out = bet_outcome(b, st.get("home_corners"), st.get("away_corners"))
        if out is None:
            continue
        await db.bets.update_one(
            {"bet_id": b["bet_id"]},
            {"$set": {"status": out, "settled_at": datetime.now(timezone.utc).isoformat(),
                      "settled_by": "auto",
                      "result_corners": {"home": st.get("home_corners"),
                                         "away": st.get("away_corners")}}})
        settled += 1
    return {"checked": len(pending), "settled": settled}


def bet_profit(bet: dict) -> float:
    if bet["status"] == "won":
        return round(bet["stake"] * (bet["book_odds"] - 1.0), 2)
    if bet["status"] == "lost":
        return round(-bet["stake"], 2)
    return 0.0          # pending and VOID both return the stake, so neither is a result


class BankrollBody(BaseModel):
    bankroll: float


@api_router.get("/bankroll")
async def get_bankroll(user: dict = Depends(require_user)):
    return {"bankroll": user.get("bankroll", 1000.0)}


@api_router.put("/bankroll")
async def set_bankroll(body: BankrollBody, user: dict = Depends(require_user)):
    await db.users.update_one({"user_id": user["user_id"]}, {"$set": {"bankroll": round(body.bankroll, 2)}})
    return {"bankroll": round(body.bankroll, 2)}


class BetBody(BaseModel):
    fixture_id: str
    market_key: str
    # POINTS, NOT POUNDS. The group board already totals in units and deliberately never
    # collects cash, so logging in cash was the one place the denomination disagreed with
    # itself. A unit is whatever a unit means to you, which is the only stake size that
    # reads the same across a room betting very differently.
    stake: float
    # Whether this slip goes on the group board. Captured PER BET rather than only as an
    # account setting, so the choice is made at the moment the bet is placed and a single
    # private wager does not need the setting changed and changed back.
    shared: bool = True


# EVERY BET ROUTE REQUIRES A REAL ACCOUNT.
#
# They used to take `get_current_user`, which falls back to the shared PUBLIC user for
# anyone signed out — so every signed-out visitor would have written into, and read from,
# one communal slip list. Nothing had broken yet only because no screen ever called these.
# A wager is the one thing on this site that must belong to a person.
@api_router.post("/bets")
async def create_bet(body: BetBody, user: dict = Depends(require_user)):
    fx = await db.fixtures.find_one({"fixture_id": body.fixture_id}, {"_id": 0})
    if not fx:
        raise HTTPException(status_code=404, detail="Fixture not found")
    odds = await _odds_for(body.fixture_id)
    model = await get_fixture_model(fx, odds)
    market = next((m for m in model["markets"] if m["key"] == body.market_key), None)
    if not market or market["book_odds"] is None:
        raise HTTPException(status_code=400, detail="No book odds entered for this market")
    prob = market["prob"] / 100.0
    bet = {
        "bet_id": f"bet_{uuid.uuid4().hex[:12]}", "user_id": user["user_id"],
        "fixture_id": fx["fixture_id"], "league_id": fx["league_id"],
        # THE PROVIDER'S ID, COPIED ONTO THE BET, and this is what makes a bet settleable
        # at all. Settlement used to read it off db.fixtures — and the sync DELETES every
        # fixture in a league and re-inserts only the UPCOMING ones, so a match vanished
        # from that collection the moment it kicked off. By the time its corners were
        # synced there was nothing left to join through, the outcome came back None, and
        # every slip sat at "pending" for ever.
        #
        # Denormalised deliberately: a bet has to outlive the fixture row it was placed
        # against, the same way it already carries the team names and the kickoff.
        "api_fixture_id": fx.get("api_fixture_id"),
        "home_name": fx["home_name"], "away_name": fx["away_name"],
        "market_key": market["key"], "market_label": f"{market['group_label']} {market['label']}",
        "book_odds": market["book_odds"], "fair_odds": market["fair_odds"], "prob": market["prob"],
        "ev": market["ev"], "tier": market["tier"], "kelly_fraction": kelly_fraction(prob, market["book_odds"]),
        "stake": round(body.stake, 2),
        # Recorded rather than assumed. Nothing had ever written a bet before this, so in
        # practice every row is units — but a stake with no denomination on it is the kind
        # of thing that silently becomes wrong later.
        "stake_in": "units",
        "status": "pending",
        "shared": bool(body.shared),
        # Denormalised so the group board does not need a user lookup per row, and so a
        # later name change cannot silently rewrite who was shown to have placed what.
        "user_name": user.get("name") or "A member",
        "kickoff": fx.get("date"),
        "placed_at": datetime.now(timezone.utc).isoformat(), "settled_at": None,
    }
    await db.bets.insert_one(dict(bet))
    return {**bet, "profit": 0.0}


@api_router.get("/bets")
async def list_bets(user: dict = Depends(require_user)):
    # Grade first, so opening your slips shows results rather than a wall of "pending"
    # that only updates if you happen to hit some other endpoint. Scoped to this user and
    # idempotent, so it costs one query when there is nothing to settle.
    await settle_pending_bets(user["user_id"])
    bets = await db.bets.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)
    bets.sort(key=lambda b: b["placed_at"], reverse=True)
    return [{**b, "profit": bet_profit(b)} for b in bets]


BOARD_DAYS = 7


@api_router.get("/bets/week")
async def bets_this_week(days: int = BOARD_DAYS, user: dict = Depends(require_member)):
    """What the group backed, and how it went.

    MEMBERS ONLY. It is other people's betting, and the audience for it is the room that
    pays to be in it.

    NO CASH AMOUNTS, ever. What is useful to everyone else is WHAT was backed and AT WHAT
    PRICE — that is where the value was, and who got the best of it. How much someone
    staked is personal, varies entirely with their bankroll, and tells the reader nothing
    they can act on. So `stake` is not selected here, rather than selected and hidden in
    the UI: a field that never leaves the server cannot leak out of a component later.

    OPT-IN BY OMISSION. Only rows with `shared` true appear, and bets placed before the
    flag existed do not have it — so nothing anyone logged before there was a group board
    is retrospectively published to one."""
    await settle_pending_bets()
    since = (datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 31)))).isoformat()
    rows = await db.bets.find(
        {"shared": True, "placed_at": {"$gte": since}},
        {"_id": 0, "stake": 0, "user_id": 0, "kelly_fraction": 0},
    ).to_list(1000)
    rows.sort(key=lambda b: b["placed_at"], reverse=True)

    settled = [b for b in rows if b["status"] in ("won", "lost")]
    won = [b for b in settled if b["status"] == "won"]
    # Return per POINT staked, which is the only honest way to total bets whose stakes are
    # deliberately not collected here: every slip counts once, at the price it was taken.
    units = round(sum((b["book_odds"] - 1.0) for b in won) - len(settled) + len(won), 3)
    return {
        "days": days, "bets": rows,
        "summary": {
            "count": len(rows), "members": len({b["user_name"] for b in rows}),
            "settled": len(settled), "won": len(won),
            "pending": len([b for b in rows if b["status"] == "pending"]),
            "units": units,
            "avg_odds": round(sum(b["book_odds"] for b in rows) / len(rows), 2) if rows else None,
        },
    }


class BetStatusBody(BaseModel):
    status: str


@api_router.patch("/bets/{bet_id}")
async def update_bet(bet_id: str, body: BetStatusBody, user: dict = Depends(require_user)):
    if body.status not in ["pending", "won", "lost", "void"]:
        raise HTTPException(status_code=400, detail="Invalid status")
    bet = await db.bets.find_one({"bet_id": bet_id, "user_id": user["user_id"]}, {"_id": 0})
    if not bet:
        raise HTTPException(status_code=404, detail="Bet not found")
    settled = None if body.status == "pending" else datetime.now(timezone.utc).isoformat()
    await db.bets.update_one({"bet_id": bet_id, "user_id": user["user_id"]},
                             {"$set": {"status": body.status, "settled_at": settled}})
    bet["status"] = body.status
    bet["settled_at"] = settled
    return {**bet, "profit": bet_profit(bet)}


@api_router.delete("/bets/{bet_id}")
async def delete_bet(bet_id: str, user: dict = Depends(require_user)):
    res = await db.bets.delete_one({"bet_id": bet_id, "user_id": user["user_id"]})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Bet not found")
    return {"ok": True}


@api_router.get("/bets/stats")
async def bet_stats(user: dict = Depends(require_user)):
    bets = await db.bets.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(500)
    leagues = {l["league_id"]: l["name"] for l in await db.leagues.find({}, {"_id": 0}).to_list(100)}
    settled = [b for b in bets if b["status"] in ("won", "lost")]
    staked = round(sum(b["stake"] for b in settled), 2)
    profit = round(sum(bet_profit(b) for b in settled), 2)
    wins = len([b for b in settled if b["status"] == "won"])
    pending = [b for b in bets if b["status"] == "pending"]
    by_league = {}
    for b in settled:
        key = leagues.get(b["league_id"], b["league_id"])
        d = by_league.setdefault(key, {"league": key, "staked": 0.0, "profit": 0.0, "count": 0})
        d["staked"] = round(d["staked"] + b["stake"], 2)
        d["profit"] = round(d["profit"] + bet_profit(b), 2)
        d["count"] += 1
    for d in by_league.values():
        d["roi"] = round(d["profit"] / d["staked"] * 100, 1) if d["staked"] else 0.0
    return {
        "bankroll": user.get("bankroll", 1000.0),
        "total_bets": len(bets), "settled": len(settled), "pending": len(pending),
        "pending_stake": round(sum(b["stake"] for b in pending), 2),
        "staked": staked, "profit": profit,
        "roi": round(profit / staked * 100, 1) if staked else 0.0,
        "win_rate": round(wins / len(settled) * 100, 1) if settled else 0.0,
        "by_league": sorted(by_league.values(), key=lambda x: x["profit"], reverse=True),
    }


app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
    # The frontend is served from a different origin to this API, so a custom response
    # header is unreadable to it unless it is named here. Without this the preview
    # boards still trim correctly but cannot say how many rows are being held back,
    # which is the half that does the persuading.
    # X-Value-Trimmed rides here for the same reason the other two do: a header the
    # browser cannot read is a header that does not exist. Without it the board would be
    # trimmed silently and look complete, which is the failure this whole endpoint is
    # written against. X-Value-Ok is deliberately NOT exposed — nothing reads it.
    expose_headers=["X-Total-Rows", "X-Preview", "X-Value-Trimmed", "X-Value-Built-At"],
)


# Derived, never re-typed. This used to be a hand-copied duplicate of sync_real's
# LEAGUE_META, and the boot cleanup below DELETES any league not in this set — so a
# league added to the sync alone had its data wiped on every restart, silently.
from leagues_meta import (  # noqa: E402,F401
    COMPETITION_META, CUP_META, LEAGUE_META, MANAGED_LEAGUE_IDS,
)


# Data older than this triggers a refresh. MUST BE STRICTLY LESS than the gap between
# scheduled runs, and that is the whole reason it is 11 rather than 12.
#
# The schedule fires at 07:00 and 19:00 — twelve hours apart — and the threshold was also
# 12, so the two collided on the boundary. A sync launched at 07:02 finishes writing
# synced_at around 07:04; at the 19:02 tick the data is 11.97h old, which is NOT "older
# than 12", so if-stale answered "fresh" and the tick did nothing. The next tick 12h later
# saw ~24h and ran. The result was one sync a day while the schedule, the logs and the
# comments all said two — and it looked like the schedule failing rather than the
# threshold rejecting it.
#
# 11 leaves an hour of slack for a run that starts late (GitHub cron is best-effort) or
# takes a while, so both ticks clear the bar. The cost is that a visit landing in the hour
# before a tick can trigger the sync early; that is one incremental sync of a handful of
# calls, the lock below stops it stacking, and the tick it pre-empts then no-ops.
#
# test_sync_cadence.py reads the cron out of the workflow and fails if this ever creeps
# back up to meet it.
STALE_HOURS = 11
SYNC_LOCK_MINUTES = 20     # don't relaunch a sync if one started within this window


def run_sync_all(trigger="scheduled"):
    import subprocess, sys, os as _os
    logger.info("Sync (%s): launching sync_real.py for all leagues", trigger)
    subprocess.Popen([sys.executable, str(ROOT_DIR / "sync_real.py")], cwd=str(ROOT_DIR),
                     env={**_os.environ, "SYNC_TRIGGER": trigger})


def _synced_age_hours(newest: List[dict], now=None) -> Optional[float]:
    """Hours since the newest real league synced, or None when that cannot be known.

    ONE PARSER, because two of them drift. This was computed twice inside _sync_if_stale —
    once to decide staleness and once to report the age — and the bot's alarm needs the
    same number. Three copies would eventually have the alarm announcing an age the sync
    did not agree was stale.

    None rather than a large number when nothing has synced or the stamp will not parse:
    "we do not know how old this is" is not the same fact as "it is very old", and only
    the caller can decide what to do about it. _sync_if_stale treats None as stale, which
    is right for deciding to sync; the alarm stays quiet on it, which is right for a
    warning that names an age.
    """
    if not newest or not newest[0].get("synced_at"):
        return None
    try:
        last = datetime.fromisoformat(newest[0]["synced_at"])
    except Exception:
        return None
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return round(((now or datetime.now(timezone.utc)) - last).total_seconds() / 3600, 1)


async def _data_age_hours() -> Optional[float]:
    """How old the data behind every board is. Read-only; see _synced_age_hours."""
    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    return _synced_age_hours(newest)


async def _sync_if_stale(trigger: str) -> dict:
    """Sync ONLY when the data is actually old. Returns what it decided and why.

    Split out of the boot handler so the same self-limiting logic can be reached over
    HTTP. That is what makes `/api/sync/if-stale` safe to leave ungated: it cannot be
    made to spend credits on demand. Two independent brakes —
      - it does nothing unless the newest data is older than STALE_HOURS (11), so on a
        healthy site every call is a no-op;
      - a DB lock stops a second sync starting within SYNC_LOCK_MINUTES (20).
    So the worst an unlimited caller can achieve is the sync that was due anyway."""
    now = datetime.now(timezone.utc)
    real = await db.leagues.count_documents({"data_source": "real"})
    newest = await db.leagues.find({"data_source": "real"}, {"_id": 0, "synced_at": 1}) \
        .sort("synced_at", -1).limit(1).to_list(1)
    # An unreadable or missing stamp counts as stale HERE — deciding to sync on an unknown
    # age is the safe direction, and the sync is self-limiting anyway.
    age_h = _synced_age_hours(newest, now)
    stale = age_h is None or age_h > STALE_HOURS
    if real > 0 and not stale:
        return {"status": "fresh", "synced_hours_ago": age_h, "stale_after_hours": STALE_HOURS}
    lock = await db.meta.find_one({"_id": "sync_lock"})
    if lock and lock.get("started_at"):
        try:
            started = datetime.fromisoformat(lock["started_at"])
            if (now - started).total_seconds() < SYNC_LOCK_MINUTES * 60:
                logger.info("Sync skipped (%s) — one started %s", trigger, lock["started_at"])
                return {"status": "already_syncing", "started_at": lock["started_at"],
                        "synced_hours_ago": age_h}
        except Exception:
            pass
    await db.meta.update_one({"_id": "sync_lock"}, {"$set": {"started_at": now.isoformat()}}, upsert=True)
    logger.info("Sync (%s): real=%s stale=%s — launching API-Football sync", trigger, real, stale)
    run_sync_all(trigger)
    return {"status": "syncing", "trigger": trigger, "synced_hours_ago": age_h,
            "stale_after_hours": STALE_HOURS}


async def _maybe_sync_on_boot():
    """Startup hook. Thin wrapper so the boot path and the HTTP path cannot diverge."""
    await _sync_if_stale("boot")


async def _warm_browse():
    """Build the front door's invariant half in the background, at boot.

    THE PIECE THAT WAS MISSING, and without it the cache was theatre. _browse_base takes
    about ninety seconds against the live database, and nothing that can wait that long
    was ever asking for it: a browser gives up in thirty, so a visitor could never warm
    it, and every one of them paid the full cost and got nothing. The home page only
    worked at all because the nightly screens job happened to build that one payload.

    So something that is not in a hurry has to do it, and a boot task is that: no client,
    no timeout, and it runs exactly when the memo is guaranteed empty — a fresh process.

    DELIBERATELY NOT AWAITED BY STARTUP. Render's health check would see a port that has
    not opened for ninety seconds, call the deploy failed and restart it, forever. It is
    fired and forgotten; the site serves cached screens while it runs and starts serving
    live filters the moment it lands.
    """
    try:
        t0 = time.perf_counter()
        base = await _browse_base()
        logger.info("browse base warmed in %.1fs (%d teams, %d fixtures)",
                    time.perf_counter() - t0, len(base["by_id"]), len(base["fixtures"]))
    except Exception:                                         # noqa: BLE001
        # Loud, but never fatal: a cold memo is a slow board, not a broken process, and
        # the next request or the nightly screens job will try again.
        logger.exception("browse base warm failed — the filters will be slow until the "
                         "next rebuild")


@app.on_event("startup")
async def on_startup():
    # AGAIN, AND FIRST. Uvicorn configures its own loggers before it imports this module,
    # but a reload or a programmatic run can land the other way round — and `uvicorn.access`
    # carries `propagate=False`, so a handler this misses never gets filtered at all. That
    # is the logger the tools token appears on, in the query string. Idempotent.
    log_redact.install()
    # Protect everyone who already had access, before the billing webhook can act on
    # anyone. Idempotent; see billing.grandfather_existing_members for why it runs here
    # rather than as a script someone has to remember.
    try:
        await billing.grandfather_existing_members(db)
    except Exception:
        # A failure here must not stop the app booting — but it MUST be loud, because
        # until it succeeds a cancellation event could revoke a pre-existing member.
        logger.exception("billing: grandfathering failed — DO NOT enable the Stripe "
                         "webhook until this succeeds")
    # Trial eligibility moved off `stripe_customer_id` when that field started being
    # written at checkout rather than at payment. This stamps the accounts that earned it
    # under the old meaning, once, so no returning ex-subscriber is offered a free week
    # the checkout will refuse. See billing.backfill_had_subscription.
    try:
        await billing.backfill_had_subscription(db)
    except Exception:
        logger.exception("billing: had_subscription backfill failed — returning "
                         "customers may briefly be offered a trial checkout will refuse")
    # THE ONLY INDEXES THIS APP ASKS FOR, and they exist for one query: the head-to-head
    # panel looks up every stored meeting between two sides, which is an $or over
    # home_id/away_id in both orders. Without these it is a full scan of the results
    # cache on every fixture page load, and that cache is the one collection here that
    # only ever grows.
    #
    # BOTH ORDERS, because Mongo serves an $or by taking an index per branch: one
    # compound index would cover half the query and leave the other half scanning, which
    # performs like no index at all while looking like it is covered.
    #
    # Guarded, and idempotent — createIndex on an index that already exists is a no-op.
    # A failure here must never stop the app booting: the panel would simply be slow.
    try:
        await db.fixture_stats.create_index([("home_id", 1), ("away_id", 1)])
        await db.fixture_stats.create_index([("away_id", 1), ("home_id", 1)])
    except Exception:
        logger.exception("fixture_stats index creation failed — head-to-head lookups "
                         "will fall back to a collection scan")
    # THE PRICE STORE HAD NO INDEXES AT ALL, and every board reads it.
    #
    # `fetched_at` is what _merged_prices filters and sorts on, so without it the value
    # board sorted the whole collection in memory on every load. `fixture_id` is how
    # every other reader looks a price up — _odds_for, _odds_for_many, the fetcher's own
    # "has this been priced" scan — and that was a collection scan per call.
    #
    # Same guard as above: a failure here must never stop the app booting, it only makes
    # the boards slow, which is the state this is fixing rather than risking.
    try:
        await db.odds_feed.create_index([("fetched_at", -1)])
        await db.odds_feed.create_index([("fixture_id", 1)])
        await db.odds.create_index([("fixture_id", 1)])
        await db.odds.create_index([("updated_at", -1)])
    except Exception:
        logger.exception("odds index creation failed — price lookups will fall back to "
                         "collection scans")
    # remove any legacy / non-managed leagues (e.g. old mock leagues from an earlier deploy)
    stale = await db.leagues.find({"league_id": {"$nin": list(MANAGED_LEAGUE_IDS)}}, {"_id": 0, "league_id": 1}).to_list(100)
    stale_ids = [l["league_id"] for l in stale]
    if stale_ids:
        await db.leagues.delete_many({"league_id": {"$in": stale_ids}})
        await db.teams.delete_many({"league_id": {"$in": stale_ids}})
        await db.fixtures.delete_many({"league_id": {"$in": stale_ids}})
        # The played-fixture store is keyed by league_id the same way, so a competition
        # removed from CUP_META or LEAGUE_META has to lose its results too. Leaving them
        # would keep a deleted competition visible on the site for up to a month, with
        # no teams behind it to label the rows.
        await db.fixtures_played.delete_many({"league_id": {"$in": stale_ids}})
        logger.info("Removed stale leagues: %s", stale_ids)
    # Prices left pointing at fixtures that no longer exist. Harmless-looking, and they
    # silently starved the value board of every real price for a week — see the helper.
    try:
        gone = await purge_orphan_odds()
        if gone:
            logger.info("Removed %d orphaned odds documents", gone)
    except Exception:
        logger.exception("orphan odds purge failed")
    await _maybe_sync_on_boot()
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(run_sync_all, CronTrigger(hour="7,19", minute=0), id="sync_all", replace_existing=True)
    # THE DAILY 2 IS OFF. It selected two chase spots a day and wrote them to db.picks
    # with no price attached, so they carried no EV and no meaningful P/L — a ledger of
    # unpriced selections cannot be tracked even at a flat stake, which is exactly the
    # complaint. Removing the page alone would not have stopped this: the job wrote to
    # the database whether anything displayed it or not.
    #
    # The manual write path (POST /api/picks) is untouched. That one logs picks that were
    # actually sent, with the price taken, which is what a real record needs.
    # settle hourly — most fixtures finish well after the twice-daily sync
    scheduler.add_job(_run_settlement, CronTrigger(minute=20), id="settle", replace_existing=True)
    # MEMBERSHIP, RECONCILED AGAINST STRIPE EVERY 15 MINUTES. The webhook is the fast path
    # and this is the one that has to be right: this backend sleeps, so a cold start can
    # outlast Stripe's delivery timeout and a missed event is ordinary here, not an
    # incident. Without this, one missed delivery is somebody who has paid sitting in
    # front of a locked page with no way to tell you — which is exactly what happened.
    #
    # In-process, so it also runs on the instance that just woke, and cheap: one Stripe
    # list call, and apply_subscription changes nothing when nothing has changed.
    scheduler.add_job(_reconcile_billing, CronTrigger(minute="0,15,30,45"),
                      id="reconcile_billing", replace_existing=True)
    # warm the screen cache after each sync has had time to finish. This is only a
    # warm-up: a screen also rebuilds on read once its data_version no longer matches,
    # so a sync that overruns self-heals on the next request rather than serving stale.
    scheduler.add_job(_rebuild_screens, CronTrigger(hour="8,20", minute=15),
                      id="screens", replace_existing=True)
    scheduler.start()
    app.state.scheduler = scheduler
    logger.info("Auto-refresh scheduler started (07:00 & 19:00 UTC daily; Daily 2 lock-in 07:30 UTC)")
    # FIRE AND FORGET — see _warm_browse. Awaiting it here would hold the port shut for a
    # minute and a half and the platform would call the deploy dead.
    asyncio.create_task(_warm_browse())


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
