// WHY THE LINE DID NOT LAND, AND WHETHER THIS GAME LOOKS LIKE THOSE ONES.
//
// A record at a line — "6+ in 7 of 12" — says nothing about the five. Treated as noise
// they are noise; read properly they are usually the same two or three games happening
// over and over. A side three up by the hour does not need another corner and stops
// chasing one. A side pinned in its own half never gets near the byline. A game where
// nothing happened for anybody produces eight corners between the two teams and the line
// was never live.
//
// Those are different failures with different odds of repeating, and the panel could not
// tell them apart. Neither could the model: it prices a mean, so a side whose misses are
// all blowout wins and a side whose misses are spread evenly get the same number out of
// it, and only one of them is a problem when the market makes this game a coin flip.
//
// SO THE MISSES ARE CLASSIFIED FROM THE MATCH ITSELF, and the hit rate is also split by
// the state the side was in — which is the half that connects to the fixture in hand. The
// panel already projects the chance of each half-time state; put beside "they hit this
// line in 5 of 6 when level and 1 of 5 when ahead", that stops being trivia.
//
// WHAT THIS CANNOT DO, STATED SO IT IS NOT ASSUMED. It cannot say a miss came against a
// strong defence. A team's own match row carries the corners it won and the corners it
// conceded, and the opponent's corners-conceded IN THAT GAME is just this team's own
// count — the same number from the other end, so asking it whether the defence was good
// is circular. The opponent's actual record is a separate question and the panel already
// answers it elsewhere, from the opponent's own games. What is classified here is the
// SHAPE of the game: the margin, the balance of corners, and whether anything happened.

/** A miss needs this many goals of margin to count as settled rather than competitive. */
export const COMFORTABLE_MARGIN = 2;

/** Corners the opponent must win BY for the side to count as pinned back. */
export const PINNED_BY = 4;

/** At or under this many corners between the two teams, nothing was on for anyone. */
export const QUIET_TOTAL = 8;

export const REASONS = {
  comfortable: {
    key: "comfortable",
    label: "Won it comfortably",
    blurb: "Two or more goals clear — no reason left to chase a corner.",
  },
  chased_and_failed: {
    key: "chased_and_failed",
    label: "Chased and still missed",
    blurb: "Behind, with every reason to attack, and the corners still did not come.",
  },
  pinned: {
    key: "pinned",
    label: "Pinned back",
    blurb: "The opponent won the corner count heavily — this side never got going.",
  },
  quiet: {
    key: "quiet",
    label: "Nothing happened",
    blurb: "A low-corner game at both ends, so the line was never live.",
  },
  unexplained: {
    key: "unexplained",
    label: "No clear reason",
    blurb: "A normal game they simply did not win enough corners in.",
  },
};

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/**
 * Which of the five a single miss was.
 *
 * PRECEDENCE IS DELIBERATE AND NOT ALPHABETICAL. A 3-0 win with seven corners in it is
 * both comfortable and quiet, and the useful answer is the first: the margin explains the
 * quiet, not the other way round. Chasing-and-failing outranks the rest for the opposite
 * reason — it is the one shape with no excuse in it, and burying it under "pinned back"
 * would turn the panel's most honest row into its most flattering one.
 *
 * A game missing the fields to judge it is `unexplained` rather than quietly dropped. The
 * reasons have to add up to the misses or the breakdown is describing a different set of
 * games from the record above it.
 */
export function classifyMiss(match) {
  const gf = num(match?.gf), ga = num(match?.ga);
  const won = num(match?.won), conceded = num(match?.conceded);
  if (gf !== null && ga !== null) {
    if (gf - ga >= COMFORTABLE_MARGIN) return "comfortable";
    if (gf < ga) return "chased_and_failed";
  }
  if (won !== null && conceded !== null) {
    if (conceded - won >= PINNED_BY) return "pinned";
    if (won + conceded <= QUIET_TOTAL) return "quiet";
  }
  return "unexplained";
}

/**
 * The record at a line, with the misses broken down.
 *
 * Returns null below one game rather than a breakdown of nothing — the caller renders
 * nothing at all rather than a heading over an empty list.
 */
export function missBreakdown(games = [], line) {
  const usable = (games || []).filter((m) => num(m?.won) !== null);
  if (!usable.length || !line) return null;
  const hits = usable.filter((m) => m.won >= line);
  const misses = usable.filter((m) => m.won < line);
  const counts = {};
  misses.forEach((m) => {
    const key = classifyMiss(m);
    counts[key] = (counts[key] || 0) + 1;
  });
  const reasons = Object.keys(counts)
    .map((key) => ({ ...REASONS[key], n: counts[key] }))
    .sort((a, b) => b.n - a.n || a.key.localeCompare(b.key));
  return { n: usable.length, hits: hits.length, misses: misses.length, reasons };
}

/** The three half-time states, in the order a ladder reads. */
const STATES = ["trailing", "level", "leading"];

/**
 * How often the line landed from each half-time state.
 *
 * THIS IS THE HALF THAT BEARS ON THE FIXTURE IN HAND. The breakdown above explains the
 * past; this one can be compared against the chance of each state in the game being
 * priced, which is what turns a record into a reason.
 *
 * States with no games are returned with n: 0 rather than omitted, so the caller can show
 * the gap. "They have not trailed at the break all season" is a fact about this side, and
 * a row that silently disappears looks like the same thing as a row that was never there.
 */
export function hitsByState(games = [], line) {
  if (!line) return null;
  const usable = (games || []).filter((m) => num(m?.won) !== null && m?.ht_state);
  if (!usable.length) return null;
  return STATES.map((state) => {
    const rs = usable.filter((m) => m.ht_state === state);
    const hits = rs.filter((m) => m.won >= line).length;
    return { state, n: rs.length, hits, rate: rs.length ? hits / rs.length : null };
  });
}

/**
 * The one sentence worth putting under the split, or null.
 *
 * Fires only when the state this fixture is likeliest to produce is also one where this
 * side's record at this line is clearly better or clearly worse than its overall rate.
 * Two things have to line up for it to be worth saying, and when they do not, saying
 * something anyway is how a panel full of hedged sentences gets skipped entirely.
 */
export const STATE_EDGE = 0.15;
export const MIN_STATE_SAMPLE = 3;

export function stateVerdict(byState, overallRate, htStates) {
  if (!byState || !htStates || overallRate === null || overallRate === undefined) return null;
  const likely = STATES.reduce((a, b) => ((htStates[b] ?? 0) > (htStates[a] ?? 0) ? b : a));
  const row = byState.find((r) => r.state === likely);
  if (!row || row.n < MIN_STATE_SAMPLE || row.rate === null) return null;
  const gap = row.rate - overallRate;
  if (Math.abs(gap) < STATE_EDGE) return null;
  return {
    state: likely,
    chance: htStates[likely],
    hits: row.hits,
    n: row.n,
    rate: row.rate,
    direction: gap > 0 ? "better" : "worse",
  };
}
