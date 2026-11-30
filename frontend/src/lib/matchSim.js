// WHAT THE SCORE IS LIKELY TO DO, AND THEREFORE WHO IS LIKELY TO BE CHASING.
//
// The fixture page could already tell you what a side's corners do when it trails at
// half-time — state_splits has carried that for months. What it could never tell you was
// whether this side is LIKELY TO BE TRAILING. The most useful row on the panel,
// "they fade when behind", was conditional on a state nobody had put a number on.
//
// So this puts a number on it, out of the first-half scores the API now carries.
//
// THE MODEL, AND ITS ASSUMPTIONS, STATED PLAINLY. Each side gets two goal rates from its
// own games at this venue: one for the first half and one for the match. Both halves are
// treated as independent Poissons, which is the standard simplification and is wrong in
// the usual way — a side two down at the break plays a different second half from a side
// level, and this does not know that. It is good enough to separate "will probably be
// chasing" from "will probably be protecting a lead", which is all it is asked to do.
//
// IT DOES NOT TOUCH THE PRICE. Nothing here feeds a corner projection, a fair price or an
// EV. The site already has a rule for an unbacktested signal — game_state wears a badge
// that says so and the board is not sorted on it — and this is held to it. These are
// numbers to read beside the price, and the panel says so in words.
//
// WHY VENUE GAMES AND NOT ALL OF THEM. A side's home scoring rate and its away scoring
// rate are different quantities, and the corner model, the ladder and the chart on the
// same page are all venue-split already. A simulator pooling both would disagree with
// every other number on the screen about which games it means.

/**
 * Below this a rate is not a rate. Deliberately higher than the corner side's floor of 5:
 * goals are rarer than corners, so a goals-per-game average off five games moves further
 * on one result than a corners-per-game average does.
 */
export const MIN_GOAL_GAMES = 6;

/** Largest number of goals either side is modelled as scoring. */
export const MAX_GOALS = 8;

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/**
 * Mean goals for and against, at full time and at the break, over games that carry a
 * first-half score.
 *
 * ROWS WITHOUT ONE ARE DROPPED, not counted as nil-nil. The backfill has reached every
 * match on the fixtures checked so far, but a league it has not reached would otherwise
 * read as a run of goalless first halves and halve the first-half rate.
 */
export function goalRates(games = []) {
  const usable = (games || []).filter(
    (m) => num(m?.gf) !== null && num(m?.ga) !== null
        && num(m?.fh_gf) !== null && num(m?.fh_ga) !== null);
  if (usable.length < MIN_GOAL_GAMES) return null;
  const mean = (pick) => usable.reduce((t, m) => t + m[pick], 0) / usable.length;
  return {
    n: usable.length,
    gf: mean("gf"), ga: mean("ga"),
    fhGf: mean("fh_gf"), fhGa: mean("fh_ga"),
  };
}

/**
 * The four rates the grids are built from.
 *
 * Each side's expectancy is the average of what IT does and what the opponent ALLOWS —
 * the attack and the defence weighted equally. A pure attacking rate makes every good side
 * favourite against everyone; a pure defensive one makes every poor defence leak the same
 * goals to everyone.
 *
 * A first-half rate is clamped to the full-time rate. They are measured over the same
 * games so it cannot normally exceed it, but a feed that disagreed with itself would
 * otherwise give the second half a negative expectancy and a grid of nonsense.
 */
export function matchLambdas(homeGames, awayGames) {
  const h = goalRates(homeGames);
  const a = goalRates(awayGames);
  if (!h || !a) return null;
  const full = { home: (h.gf + a.ga) / 2, away: (a.gf + h.ga) / 2 };
  const firstHalf = {
    home: Math.min((h.fhGf + a.fhGa) / 2, full.home),
    away: Math.min((a.fhGf + h.fhGa) / 2, full.away),
  };
  return { full, firstHalf, games: { home: h.n, away: a.n } };
}

/** Poisson probability of exactly k, guarded against a non-positive mean. */
export function poisson(k, lambda) {
  if (!(lambda > 0)) return k === 0 ? 1 : 0;
  let p = Math.exp(-lambda);
  for (let i = 1; i <= k; i += 1) p *= lambda / i;
  return p;
}

/**
 * Joint distribution over scorelines, home goals down the rows.
 *
 * The tail past MAX_GOALS is dropped rather than folded into the last cell: a 9-0 belongs
 * nowhere on this grid and adding it to 8-0 would overstate a scoreline the page then
 * prints as likely. The loss is a fraction of a percent at any realistic rate, and
 * `gridTotal` exposes it so a caller can check rather than assume.
 */
export function scoreGrid(lambdaHome, lambdaAway, max = MAX_GOALS) {
  const rows = [];
  for (let i = 0; i <= max; i += 1) {
    const row = [];
    for (let j = 0; j <= max; j += 1) row.push(poisson(i, lambdaHome) * poisson(j, lambdaAway));
    rows.push(row);
  }
  return rows;
}

export const gridTotal = (grid) =>
  grid.reduce((t, row) => t + row.reduce((s, p) => s + p, 0), 0);

/**
 * Chance each side leads, is level, or trails — from the HOME side's point of view.
 *
 * Renormalised by the grid's own total so the three add to 100 even though the tail past
 * MAX_GOALS was dropped. Without it the three percentages printed on the page would
 * silently fail to sum, which is the kind of thing a reader notices and rightly distrusts.
 */
export function stateChances(grid) {
  const total = gridTotal(grid) || 1;
  let leading = 0, level = 0, trailing = 0;
  grid.forEach((row, i) => row.forEach((p, j) => {
    if (i > j) leading += p; else if (i === j) level += p; else trailing += p;
  }));
  return { leading: leading / total, level: level / total, trailing: trailing / total };
}

/** The same three, as the AWAY side sees them. */
export const flipStates = (s) =>
  ({ leading: s.trailing, level: s.level, trailing: s.leading });

/** The likeliest scorelines, most likely first. */
export function topScorelines(grid, n = 5) {
  const total = gridTotal(grid) || 1;
  const all = [];
  grid.forEach((row, i) => row.forEach((p, j) => all.push({ home: i, away: j, p: p / total })));
  return all.sort((a, b) => b.p - a.p).slice(0, n);
}

/** Result and goals markets off the same grid. */
export function outcomes(grid) {
  const total = gridTotal(grid) || 1;
  let home = 0, draw = 0, away = 0, btts = 0, over25 = 0;
  grid.forEach((row, i) => row.forEach((p, j) => {
    if (i > j) home += p; else if (i === j) draw += p; else away += p;
    if (i >= 1 && j >= 1) btts += p;
    if (i + j >= 3) over25 += p;
  }));
  return { home: home / total, draw: draw / total, away: away / total,
           btts: btts / total, over25: over25 / total };
}

/**
 * How often this side was ACTUALLY in each state at the break.
 *
 * The counterpart to `stateChances`, and the reason both exist: a model that says a side
 * trails 31% of the time is worth little next to a record showing it trailed in 3 of its
 * last 40. Where the two disagree the disagreement is the finding, so the panel prints
 * both rather than choosing.
 */
export function observedStates(games = []) {
  const seen = (games || []).filter((m) => m?.ht_state);
  if (!seen.length) return null;
  const count = (s) => seen.filter((m) => m.ht_state === s).length;
  return { n: seen.length, leading: count("leading"),
           level: count("level"), trailing: count("trailing") };
}
