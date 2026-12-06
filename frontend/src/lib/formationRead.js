// READING THE FORMATION PANEL OUT LOUD.
//
// formations.py has the method and the caveats. The two that govern every sentence here:
//
//   1. THE SHAPE IS NOT PUBLISHED YET for the game being looked at. The provider gives a
//      lineup twenty to forty minutes before kick-off, so everything on this panel is a
//      side's RECORD and an expectation drawn from it. No sentence may read as a team
//      sheet, and `expectedLine` always says what it is based on.
//   2. THE SPLIT IS CONFOUNDED. A manager picks a back three away at the leaders and a
//      front-loaded shape at home to the bottom club, so "fewer corners in a 5-3-2" is
//      substantially "played better teams, away" under another name. Hence `caveat`,
//      which the panel prints rather than tucking in a tooltip.

/** Enough of the record carrying a shape for the panel to be worth drawing at all. */
export const MIN_COVERAGE_PCT = 25;

export function hasFormations(data) {
  const cov = data?.coverage;
  if (!cov || !cov.known) return false;
  return cov.pct >= MIN_COVERAGE_PCT && (data.usage || []).length > 0;
}

/**
 * "4-2-3-1 in four of their last six."
 *
 * Never "they will play 4-2-3-1". The denominator is the point: four of six is an
 * expectation, two of six is a coin toss between three shapes and must not read the same.
 */
export function expectedLine(data) {
  const e = data?.expected;
  if (!e) return null;
  const base = `${e.formation} in ${e.games} of their last ${e.of}`;
  return e.settled ? base : `${base} — no settled shape`;
}

/** Whether to draw the expectation as firm or hedged. */
export function settled(data) {
  return !!data?.expected?.settled;
}

/**
 * The gap between the best and worst shape the side has enough games in.
 *
 * Returned with both denominators because the gap is the number somebody will quote, and
 * quoting it without "9 games against 4" is how a four-game bucket becomes a fact.
 * Returns null unless at least two shapes cleared the reporting floor — a single bucket
 * has nothing to be a gap from.
 */
export function spread(data) {
  const rows = (data?.usage || []).filter((r) => typeof r.corners_for === "number");
  if (rows.length < 2) return null;
  const sorted = [...rows].sort((a, b) => b.corners_for - a.corners_for);
  const top = sorted[0];
  const bottom = sorted[sorted.length - 1];
  return {
    top, bottom,
    gap: Math.round((top.corners_for - bottom.corners_for) * 100) / 100,
    // Any bucket in the comparison being thin makes the whole comparison thin.
    thin: !!(top.thin || bottom.thin),
  };
}

/** The sentence under the rows, or null when there is nothing honest to say. */
export function readout(data, teamName) {
  const s = spread(data);
  const who = teamName || "This side";
  if (!s) {
    const rows = data?.usage || [];
    if (!rows.length) return null;
    return `${who} have lined up ${rows[0].formation} in ${rows[0].games} of the games on file. Not enough games in a second shape to compare.`;
  }
  const head = `${who} averaged ${s.top.corners_for} corners in a ${s.top.formation} (${s.top.covered} games) and ${s.bottom.corners_for} in a ${s.bottom.formation} (${s.bottom.covered})`;
  if (s.gap < 1) return `${head} — barely a difference.`;
  return `${head} — a gap of ${s.gap.toFixed(1)}.${s.thin ? " One of those buckets is small, so treat the gap as a hint rather than a number." : ""}`;
}

/** How much of the record the backfill has actually reached. */
export function coverageNote(data) {
  const c = data?.coverage;
  if (!c || !c.games) return null;
  if (c.pct >= 90) return null;
  return `Lineups on file for ${c.known} of the last ${c.games} games.`;
}

export const caveat = (data) => data?.confounded || null;
