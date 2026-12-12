// Will the side this line is on be CHASING? The server's game-state verdict, as a badge.
//
// The verdict is worked out in backend/game_state.py, so the board, the bot and the
// spreadsheet cannot disagree about it; this only decides how it looks.
//
// `neutral` GETS NO BADGE, for the same reason `credible` gets none on the edge: marking
// the normal case marks every row, and a board where everything wears a label has said
// nothing.
//
// UNMEASURED, AND THE BADGE SAYS SO on hover. measure_chase_filter replays these rules
// against every stored match; until that shows them separating, the label sits beside
// the price and does not move it — the board is not sorted on it.

export const GAME_STATE = {
  chase_spot: {
    label: "chase spot",
    cls: "text-emerald-400 border-emerald-400/40",
    note: "text-emerald-400/80",
  },
  caution: {
    label: "sits on a lead",
    cls: "text-amber-400 border-amber-400/40",
    note: "text-amber-400/80",
  },
  avoid: {
    label: "avoid",
    cls: "text-red-400 border-red-400/40",
    note: "text-red-400/80",
  },
};

export const UNMEASURED_HINT =
  "Game-state label — how this side's corners move when it trails or leads, and how "
  + "much stronger the opponent is. Not yet backtested: read it beside the price, "
  + "the board is not sorted on it.";

// The badge for a row, or null for neutral / a total line / an older server.
export function gameStateBadge(row) {
  const gs = row?.game_state;
  if (!gs) return null;
  const meta = GAME_STATE[gs.verdict];
  return meta ? { verdict: gs.verdict, ...meta } : null;
}

// The sentences to print under the row: the reasons the verdict rests on, capped so a
// phone screen is not mostly caveats. Neutral rows still say a reason when one exists —
// a market that makes the opponent odds-on is worth knowing with no verdict attached.
export function gameStateReasons(row, max = 2) {
  const reasons = row?.game_state?.reasons;
  return Array.isArray(reasons) ? reasons.slice(0, max) : [];
}

// ---------------------------------------------------------------------------------
// HOW BIG A FAVOURITE, AND HOW LEAKY THE OPPONENT
//
// Asked for by a reader: "Performance as clear fav, slight fav, 50-50 game and slight
// dog, clear dog. Further Corner rating of opponent (high/mid/low)."
//
// THESE TWO ARE MEASURED AND THE BADGE ABOVE IS NOT, which is the whole reason they are
// worth their own chips rather than another line of reasons. measure_chase_filter, over
// 19,738 team-matches, found the chase and park traits flat inside the random band while
// the strength gap separated monotonically — so the composite `verdict` blends a real
// signal with two that are noise, and comes out pointing the wrong way: `chase_spot` is
// the second-worst bucket and `caution` the best. The server sends the gap on its own in
// `favouritism`, with the measured bias attached.
//
// COLOUR MEANS WHAT IT MEANS EVERYWHERE ELSE HERE: green is the side of the bet with the
// edge, amber is caution, and the strength chip is deliberately NEUTRAL at both ends —
// being a big favourite is not good news or bad news on its own, it is a fact about the
// game, and colouring it would read as a verdict the data does not support.

export const FAVOURITISM = {
  clear_fav:  { label: "Clear fav",    cls: "text-sky-300 border-sky-300/40" },
  slight_fav: { label: "Slight fav",   cls: "text-sky-300/80 border-sky-300/25" },
  even:       { label: "50-50",        cls: "text-muted-foreground border-border" },
  slight_dog: { label: "Slight dog",   cls: "text-violet-300/80 border-violet-300/25" },
  clear_dog:  { label: "Clear dog",    cls: "text-violet-300 border-violet-300/40" },
};

// High / mid / low, and `mid` gets no chip for the same reason `neutral` gets no badge:
// marking the ordinary case marks every row.
export const OPP_CORNERS = {
  high: { label: "Leaky opponent", cls: "text-emerald-400 border-emerald-400/40" },
  low:  { label: "Tight opponent", cls: "text-amber-400 border-amber-400/40" },
};

/** The favouritism chip for a row, or null when there is not enough history. */
export function favouritismChip(row) {
  const f = row?.game_state?.favouritism;
  if (!f) return null;
  const meta = FAVOURITISM[f.band];
  if (!meta) return null;
  return {
    band: f.band, ...meta,
    // The gap signed the way a reader reads it: POSITIVE means this side is the better
    // one. The server's `gap` is the opponent minus us, so it is negated here — getting
    // this backwards would print "Clear fav, +2.0 goals a game worse".
    edge: typeof f.gap === "number" ? -f.gap : null,
    bias: f.corner_bias,
    title: `${f.label}. ${f.note}`,
  };
}

/** The opponent's corner rating, or null for mid / missing league data. */
export function oppCornersChip(row) {
  const o = row?.game_state?.opponent_corners;
  if (!o) return null;
  const meta = OPP_CORNERS[o.rating];
  if (!meta) return null;
  return {
    rating: o.rating, ...meta,
    title: `${o.label}: ${o.conceded} corners conceded a game against a league average `
           + `of ${o.league_avg}.`,
  };
}
