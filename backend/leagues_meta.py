"""The league list, in ONE place.

This used to live in `sync_real.py` with a hand-copied set of the same ids in
`server.py` as `MANAGED_LEAGUE_IDS`. That pairing was a trap: boot-time cleanup deletes
any league not in the server's set, so adding a league to the sync alone meant its data
was wiped on every restart — silently, and only visible as "that league never appears".

Kept free of imports and env vars on purpose. `sync_real.py` reads API_FOOTBALL_KEY at
import time, so `server.py` cannot import it; both can import this.
"""

LEAGUE_META = {
    "eng-pl":  {"api": 39,  "name": "Premier League",  "country": "England", "tier": 1},
    "eng-ch":  {"api": 40,  "name": "Championship",     "country": "England", "tier": 2},
    "eng-l1":  {"api": 41,  "name": "League One",       "country": "England", "tier": 3},
    "eng-l2":  {"api": 42,  "name": "League Two",       "country": "England", "tier": 4},
    # NO eng-nl (National League, api 43) ON PURPOSE, and NOT because the id is wrong —
    # the provider agrees 43 is England / National League. It files no corner data for it.
    # probe_leagues.py, 2026-09-29: season 2026, 120 finished games, ~10 per team,
    # 432 upcoming — and corners=0/4, shots=0/4, blocked=0/4. Coverage, not sample size.
    #
    # IT WAS NOT SHOWING AS EMPTY, WHICH IS WHY IT SURVIVED SO LONG. Every team carried a
    # corner average and every fixture a lambda, all of it seeded rather than measured:
    # the data export prints `real_samples` per team, and for this league alone it read 0
    # for every side while the neighbouring tiers read 9-11. Synthetic numbers on a board
    # that sells measured ones are worse than a visible gap.
    #
    # Removing the key is also what deletes the rows: boot cleanup drops every league,
    # team and fixture whose league_id is not in MANAGED_LEAGUE_IDS, and the orphan-odds
    # purge that runs straight after clears any price left pointing at them.
    #
    # RE-PROBED 29 DEC 2026, THREE MONTHS ON, BECAUSE THE OWNER ASKED FOR THIS LEAGUE BY
    # NAME. Unchanged: provider still confirms 43 as England / National League, season
    # 2026 now has FT=287 and 263 upcoming — a DEEPER record than most leagues here — and
    # corners=0/4 shots=0/4 blocked=0/4. Depth was never the problem and still is not.
    # Coverage can start, so this is worth re-probing a season from now, not sooner.
    "aus-al":  {"api": 188, "name": "A-League",         "country": "Australia", "tier": 1},
    # NO ICELAND, AND THE IDS ARE RIGHT — this is the eng-nl finding again, in a country
    # that looked like the most obvious addition on the list.
    #
    # probe_leagues.py, 2026-10-19: id 164 is confirmed as Iceland / Úrvalsdeild, season
    # 2026, FT=155, ~25.8 games a team — a deeper record than most leagues here — and
    # corners=0/4 shots=0/4 blocked=0/4. id 165 is confirmed as Iceland / 1. Deild,
    # FT=136, ~22.7 a team, and the same three zeros.
    #
    # So the provider files NO match statistics at all for Icelandic football, at either
    # tier. Not thin coverage: none. A corner model cannot price a competition whose
    # corners are not recorded, however many games it has played, and the depth of the
    # fixture list is exactly what makes this one tempting to re-add from the league
    # table alone. The country listing (ids 164-166, plus six cups) is in that run.
    "nor-el":  {"api": 103, "name": "Eliteserien",      "country": "Norway", "tier": 1},
    # Norway's tiers are confusingly named: the SECOND level is called "1. divisjon"
    # (sponsored name OBOS-ligaen), and "2. divisjon" is the THIRD level.
    # 104 is CONFIRMED by probe_leagues.py — the provider agrees it is Norway, and the
    # last four finished games carried Corner Kicks 4/4.
    "nor-d1":  {"api": 104, "name": "1. divisjon (OBOS-ligaen)", "country": "Norway", "tier": 2},
    # NO nor-d2 ENTRY ON PURPOSE. It was added as api 105 from memory and the probe came
    # back MISMATCH — 105 is not Norway's 2. divisjon. Rather than ship an id that would
    # sync some other competition under a Norwegian name, the league is out until the
    # probe's country listing names the real one. Run: Tools -> "List leagues by country".
    "ned-ere": {"api": 88,  "name": "Eredivisie",       "country": "Netherlands", "tier": 1},
    "ned-ed":  {"api": 89,  "name": "Eerste Divisie",   "country": "Netherlands", "tier": 2},
    "bra-sa":  {"api": 71,  "name": "Série A",          "country": "Brazil", "tier": 1},
    "bra-sb":  {"api": 72,  "name": "Série B",          "country": "Brazil", "tier": 2},
    "ita-sa":  {"api": 135, "name": "Serie A",          "country": "Italy", "tier": 1},
    # THE THREE SECOND TIERS BELOW ARE THE esp-s2 DECISION AGAIN, taken for the same
    # reason and recorded here so it does not have to be re-argued a fourth time.
    #
    # probe_leagues.py, 2026-10-19, all three ids confirmed by the provider's own name:
    #
    #   136  Italy / Serie B        FT= 70  ~7.0 a team  310 upcoming  corners 4/4
    #   62   France / Ligue 2       FT= 80  ~8.9 a team  226 upcoming  corners 4/4
    #   95   Portugal / Segunda Liga FT=63  ~7.0 a team  243 upcoming  corners 4/4
    #
    # Every one came back SKIP, and every one for the SAME single reason: "only ~7 games
    # a team, too thin to price". Not one of them was short of corner data — shots and
    # blocked shots were 4/4 as well, so v3 prices them properly rather than falling back
    # to the v2 shots intent.
    #
    # THAT FLOOR MEASURES THE CURRENT SEASON ALONE, and it is not the pool these get
    # priced from. sync_real tops up from `season - 1` whenever the current season has
    # produced fewer than STATS_CAP finished games — 70, 80 and 63 are all far under 250
    # — so every team arrives with last season behind it rather than with seven games.
    # The probe cannot see that: it samples one season to answer "does this competition
    # file corner data", and on that question all three answered yes four times from four.
    #
    # The numbers are almost identical to esp-s2's own qualifying run (FT=81, ~7.4 a
    # team, 380 upcoming, 4/4), which is the precedent. What would keep one of these out
    # is the Iceland and eng-nl finding — corners=0/4 — and this is its opposite.
    "ita-sb":  {"api": 136, "name": "Serie B",          "country": "Italy", "tier": 2},
    "fra-l1":  {"api": 61,  "name": "Ligue 1",          "country": "France", "tier": 1},
    "fra-l2":  {"api": 62,  "name": "Ligue 2",          "country": "France", "tier": 2},
    "esp-ll":  {"api": 140, "name": "La Liga",          "country": "Spain", "tier": 1},
    # ADDED ON A PROBE THAT SAID SKIP, and the reason is worth writing down because the
    # verdict and the decision disagree on purpose.
    #
    # probe_leagues.py, 2026-10-03: Spain / Segunda División, season 2026, FT=81,
    # ~7.4 games a team, 380 upcoming, corners=4/4 shots=4/4 blocked=4/4. The verdict was
    # SKIP, and its only reason was "~7 games a team, too thin to price".
    #
    # THAT FLOOR MEASURES THE CURRENT SEASON ALONE, which is not the pool this league gets
    # priced from. sync_real tops up from `season - 1` whenever the current season has
    # produced fewer than STATS_CAP finished games — 81 is far under 250 — so every team
    # arrives with last season behind it rather than with seven games. The probe cannot see
    # that: it samples one season to answer "does this competition file corner data", and
    # on that question it answered yes four times out of four.
    #
    # WHAT WOULD HAVE KEPT IT OUT is the eng-nl finding — corners=0/4 — and this is its
    # opposite. Corners, shots AND blocked shots are all present, so v3 prices it properly
    # rather than falling back.
    #
    # AND THE FIRST PROBE OF THIS ID SAID THE OPPOSITE. On 2026-10-02 it read FT=0,
    # corners=0/0 and "no corner data — the whole model needs it", which was a lapsed
    # API-Football plan refusing a season-2026 request, not a fact about the league. A
    # control probe of La Liga printed the identical line. See probe_leagues.py, which no
    # longer lets a refused request masquerade as a verdict.
    "esp-s2":  {"api": 141, "name": "Segunda División", "country": "Spain", "tier": 2},
    "ger-bl":  {"api": 78,  "name": "Bundesliga",       "country": "Germany", "tier": 1},
    "ger-bl2": {"api": 79,  "name": "2. Bundesliga",    "country": "Germany", "tier": 2},
    # ADDED 29 DEC 2026, PROBED FIRST. probe_leagues.py: provider confirms 80 as
    # Germany / 3. Liga, season 2026, FT=180, ~18.0 games a team, 200 upcoming, and
    # corners=4/4 shots=4/4 blocked=4/4 => QUALIFY. The record is as deep as the two
    # tiers above it and the statistics block is complete, which is the whole test.
    "ger-l3":  {"api": 80,  "name": "3. Liga",          "country": "Germany", "tier": 3},
    "por-pl":  {"api": 94,  "name": "Primeira Liga",    "country": "Portugal", "tier": 1},
    "por-l2":  {"api": 95,  "name": "Segunda Liga",     "country": "Portugal", "tier": 2},
    "bel-pl":  {"api": 144, "name": "Jupiler Pro League","country": "Belgium", "tier": 1},
    # ADDED 29 DEC 2026, PROBED FIRST. Provider confirms 145 as Belgium / Challenger Pro
    # League, season 2026, FT=105, ~14.0 games a team, 105 upcoming, corners=4/4
    # shots=4/4 blocked=4/4 => QUALIFY. The shallowest record of the three added that
    # day — 14 games a side against 18 — so its venue splits will take longer to carry
    # ten games each, and the board's "Landed" column is the honest check until they do.
    "bel-cpl": {"api": 145, "name": "Challenger Pro League", "country": "Belgium", "tier": 2},
    "sco-pl":  {"api": 179, "name": "Premiership",      "country": "Scotland", "tier": 1},
    "tur-sl":  {"api": 203, "name": "Süper Lig",        "country": "Turkey", "tier": 1},
    "usa-ml":  {"api": 253, "name": "MLS",              "country": "USA", "tier": 1},
    "den-sl":  {"api": 119, "name": "Superliga",        "country": "Denmark", "tier": 1},
    # NO den-d1, AND THE TOP FLIGHT ABOVE IS THE REASON IT LOOKED SAFE. Coverage is per
    # COMPETITION, not per country: the Superliga files corners and the tier below it
    # does not, so "Denmark works" is not an argument about Danish football generally.
    #
    # probe_leagues.py, 2026-10-19: id 120 confirmed as Denmark / 1. Division, season
    # 2026, FT=66, ~11.0 games a team — past the probe's own depth bar — 66 upcoming, and
    # corners=0/4 shots=0/4 blocked=0/4. It is the only one of the six probed that day to
    # fail on data rather than on sample size.
    # SWEDEN, BOTH TIERS, AND THE CLEANEST PROBE OF THE SIX. No override argued, no
    # sample-size caveat: these qualified outright on the probe's own verdict.
    #
    # probe_leagues.py, 2026-10-19, both ids confirmed by the provider's own name:
    #
    #   113  Sweden / Allsvenskan  FT=191  ~23.9 a team  49 upcoming  corners 4/4  QUALIFY
    #   114  Sweden / Superettan   FT=214  ~26.8 a team  26 upcoming  corners 4/4  QUALIFY
    #
    # Shots and blocked shots were 4/4 as well, so both price on v3 rather than falling
    # back. The records are DEEPER than most of this list — 24 and 27 games a team against
    # the ~7 the European second tiers are showing in October — because the Nordic calendar
    # runs March to November, so these two are near the END of a season while everything
    # else here is near the start of one.
    #
    # WHICH IS ALSO THE THING TO KNOW ABOUT THEM: from late November until March they will
    # have history and no upcoming fixtures, so they contribute to the records and the
    # oddities and nothing to the boards. That is a real gap and it is seasonal, not a
    # fault — Norway, already here, does exactly the same thing. Iceland was rejected for
    # a different reason entirely; see the note above aus-al.
    #
    # `swe-al` DELIBERATELY REUSES THE MOCK SEED'S ID. server.py's LEAGUES list carries a
    # synthetic "swe-al" / Allsvenskan for anyone running without a provider key, and
    # seed_data() only fires on an empty database — so there is no collision, and giving
    # the real league a different key would leave two Swedish ids meaning one competition.
    "swe-al":  {"api": 113, "name": "Allsvenskan",      "country": "Sweden", "tier": 1},
    "swe-su":  {"api": 114, "name": "Superettan",       "country": "Sweden", "tier": 2},
    "sui-sl":  {"api": 207, "name": "Super League",     "country": "Switzerland", "tier": 1},
    "aut-bl":  {"api": 218, "name": "Bundesliga",       "country": "Austria", "tier": 1},
    "gre-sl":  {"api": 197, "name": "Super League",     "country": "Greece", "tier": 1},
    # ADDED 29 DEC 2026, PROBED FIRST. Provider confirms 106 as Poland / Ekstraklasa,
    # season 2026, FT=162, ~18.0 games a team, 144 upcoming, corners=4/4 shots=4/4
    # blocked=4/4 => QUALIFY. First Polish competition here, so `pol` is also new to the
    # flag maps — test_share_flags.py fails on a league added without one, which is how
    # a new country prefix is caught rather than shipped as a blank where a flag goes.
    "pol-ek":  {"api": 106, "name": "Ekstraklasa",      "country": "Poland", "tier": 1},
    "jpn-j1":  {"api": 98,  "name": "J1 League",        "country": "Japan", "tier": 1},
    "arg-lp":  {"api": 128, "name": "Liga Profesional", "country": "Argentina", "tier": 1},
}

# CUPS ARE FIXTURES, NOT LEAGUES, AND THAT DISTINCTION IS THE WHOLE DESIGN.
#
# The obvious way to add the Champions League is to put it in LEAGUE_META with api 2 and
# let the sync run. That breaks quietly and badly, for three reasons:
#
#   1. A TEAM'S PRIMARY KEY CONTAINS ITS LEAGUE. `team_id = f"{league_id}-{api_id}"`, so
#      syncing UCL as a league creates a SECOND Arsenal — `ucl-42`, with six or eight
#      matches on file, three of them at home — that never merges with `eng-pl-42`. Every
#      streak, every average, every projection would be computed from a fragment of the
#      season, and the board would show both rows side by side as if they were two clubs.
#   2. THE STREAK BARS ASSUME A SEASON. BOARD_MIN_STREAK_GAMES is 6 and the angle card's
#      MIN_RUN is 5. A competition where nobody has played more than eight games hands
#      both of them "5 from 5" runs that are the side's entire record pointed at itself.
#   3. THE LEAGUE AVERAGE WOULD BE A HARDCODED DEFAULT. `league_avg.get(fx["league_id"])
#      or 10.0` keys off the FIXTURE's league, so a competition with no teams of its own
#      silently prices every game against 10.0 total corners and 5.0 won — not measured,
#      not flagged, and wrong in a different direction for every tie.
#
# So a cup stores ONLY fixtures, and each side resolves to the team document it already
# has in its domestic league. Arsenal v Bayern uses Arsenal's Premier League form and
# Bayern's Bundesliga form. `api_team_id` is stored on every team, which is the hook that
# makes the resolution possible at all.
#
# WHAT THIS BUYS AND WHAT IT DOES NOT. It buys real, deep form on both sides from the
# first matchday. It does not fix the two things no amount of code can: form earned
# against Brentford transfers imperfectly to a tie with Bayern, and cup weeks are when
# managers rest players. Both are labelled on the row rather than modelled away — see
# cups.py.
# NO api id HERE IS TAKEN ON TRUST. `probe_leagues.py` exists because an id added from
# memory once made it in (see the nor-d2 note above), so sync_cup re-verifies each of
# these against the provider's own name for the competition on EVERY run, before it
# writes anything. A wrong id fails the sync loudly instead of syncing some other
# tournament under a European label.
#
# THE THREE `verify_name` VALUES ARE MUTUALLY EXCLUSIVE, and that is the property that
# matters now there is more than one of them. These three competitions have confusingly
# overlapping names — the third was "Europa Conference League" until UEFA dropped the
# "Europa" in 2024 — so a check loose enough to survive a rename has to stay tight enough
# that one of them cannot pass as another. "europa league" is NOT a substring of
# "uefa europa conference league", and "conference league" is not a substring of
# "uefa europa league", so ids 3 and 848 cannot be swapped without the sync refusing both.
# test_cups pins this against every name each competition is known by.
CUP_META = {
    "ucl":  {"api": 2,   "name": "Champions League", "country": "Europe",
             "verify_name": "champions league", "verify_type": "cup"},
    "uel":  {"api": 3,   "name": "Europa League", "country": "Europe",
             "verify_name": "europa league", "verify_type": "cup"},
    # Named "Conference League" rather than "Europa Conference League": UEFA dropped the
    # Europa in 2024, and the shorter name is also what fits a fixture row on a phone.
    "uecl": {"api": 848, "name": "Conference League", "country": "Europe",
             "verify_name": "conference league", "verify_type": "cup"},
    # THE PROBE SAYS SKIP AND IT IS STILL IN, which needs saying because every other
    # competition here was added or refused on that verdict.
    #
    # probe_leagues.py, 2026-11-10, raw id 46: provider confirms England / EFL Trophy,
    # type Cup, season 2026. FT=55, upcoming=23, corners=4/4 shots=4/4 blocked=4/4 —
    # SKIP, "only ~2 games a team, too thin to price".
    #
    # That verdict is calibrated for a LEAGUE, where a team's own fixtures in the
    # competition ARE its form. It is the wrong test for a cup, and the Champions League
    # would fail it just as hard — six to eight games a side. What a cup needs from the
    # provider is corner data on the fixtures so they can be priced and graded, and that
    # came back 4/4. The thinness is exactly what CUP_META exists to route around.
    #
    # WHAT IS DIFFERENT HERE, AND IT IS NOT SMALL. The other three cups are played by
    # clubs this app syncs on both sides. The EFL Trophy is 64 teams: 48 League One and
    # League Two clubs, which resolve, and 16 Premier League and Championship UNDER-21
    # academy sides, which have no team document anywhere because they are in no synced
    # league. resolve_tie returns "unknown_side" for those and drops the tie — both sides
    # or neither — so roughly half the group stage will not be stored. That is the design
    # working, not failing: the alternative is pricing a side with no record. The count
    # comes back in sync_cup's `skipped`, so a short round is visible rather than guessed.
    # The 61 teams implied by the probe's FT=55 at ~1.8 games a team matches a 64-team
    # field, which is the arithmetic behind that split.
    #
    # AND THE ROTATION CAVEAT IS STRONGER THAN ANYWHERE ELSE IN THIS DICT. cups.py warns
    # that cup weeks bring rotation; in this competition rotation is the format — clubs
    # field reserves by design. A side's League Two corner rate is being used to price a
    # game its League Two team may not play in. Labelled on the row by transfer_note, not
    # modelled away, and the frozen value snapshot is what will eventually say whether it
    # prices at all.
    #
    # "efl trophy" AS THE CHECK, NOT "trophy". England also files FA Trophy (id 47) one
    # id along, and "trophy" alone would accept it. The competition is sponsor-named in
    # real life (Bristol Street Motors Trophy, formerly Papa John's, formerly
    # Checkatrade); the provider does not use those, and if it ever starts, this refuses
    # the sync loudly instead of storing some other tournament under the name.
    "eflt": {"api": 46, "name": "EFL Trophy", "country": "England",
             "verify_name": "efl trophy", "verify_type": "cup"},
}

# Leagues the app owns. Anything else in the DB is a leftover and gets cleaned up on
# boot — which is exactly why this is derived rather than typed out a second time.
# TIER is the level within its own COUNTRY: 1 = top flight, 2 = second tier, and so on.
#
# It exists because this app ranks teams ACROSS leagues — the homepage board sorts every
# side in the database by corners won, so a League Two team sits directly above a Premier
# League one with nothing to tell them apart. Six corners a game is not the same
# achievement in the fourth tier as in the first, and the board could not say so.
#
# WHAT IT IS NOT: a strength score comparable between countries. England's Championship
# is a stronger league than several of the top flights here, so tier 2 does not mean
# "weaker than" any tier 1 elsewhere. It answers "what level is this, at home?" and
# nothing more. Anything claiming to compare a Danish first tier with a Brazilian one
# needs data this app does not have (coefficients, squad values), and inventing it from
# corner counts would be a number with a confident face and no evidence behind it.

# CUPS ARE IN THE MANAGED SET, and they have to be. Boot cleanup deletes every league
# document — and every fixture carrying its id — that is not in here, so leaving the cups
# out would mean the sync populated them and the next restart wiped them: exactly the
# failure the note at the top of this file describes, reintroduced by the back door.
MANAGED_LEAGUE_IDS = set(LEAGUE_META) | set(CUP_META)

# The ids that are cups. Named separately because the two are managed identically and
# SYNCED completely differently — sync_real dispatches on this.
CUP_IDS = frozenset(CUP_META)

# EVERYTHING WITH AN API-FOOTBALL ID BEHIND IT, for the code that only needs to turn one of
# our ids into the provider's.
#
# Settlement is the caller that matters. It looks a pick's competition up to fetch the
# fixture window it was played in, and a lookup that knew only about leagues would return
# nothing for a cup pick — which does NOT fail: it logs "no league meta" and leaves the
# pick pending for ever. A bet that silently never settles is worse than one that errors,
# because the record simply shows fewer games than were actually posted.
#
# Distinct from MANAGED_LEAGUE_IDS, which answers "may this id own rows in the database",
# and from LEAGUE_META, which is what the per-league syncs and backfills iterate.
COMPETITION_META = {**LEAGUE_META, **CUP_META}
