// WHAT A LEAGUE PAGE SAYS BEFORE THE READER SCROLLS.
//
// A league's own corner level is the yardstick every other number on this site is read
// against — 7.6 a side is high in a league averaging 4.7 and ordinary in one averaging
// 7.5 — and until now that figure appeared only as a half-sentence on a team page. These
// helpers turn the payload into one headline, a ranked table, and fixtures grouped by day.
//
// NO PRICES HERE, same rule as the team page: a price belongs to a fixture and a
// bookmaker, and every fixture row is one tap from its own page where the pricing lives.

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

const one = (v) => {
  const n = num(v);
  return n === null ? null : n.toFixed(1);
};

/**
 * Where a league name should link, or null when it should stay plain text.
 *
 * Mirrors `teamHref`, and exists for the same reason: this project has no component test
 * harness, so "does this name become a link" has to be testable on its own. A board row
 * can carry a blank league id, and a cursor that changes over something inert is worse
 * than text that never promised anything.
 */
export const leagueHref = (leagueId) => {
  const id = typeof leagueId === "string" ? leagueId.trim() : "";
  return id ? `/league/${encodeURIComponent(id)}` : null;
};

/**
 * The line under the title: what this competition is, and how many corners it produces.
 *
 * Returns null only when there is genuinely nothing to say. A competition in the metadata
 * that has not synced yet has a country and no average, and gets the country alone rather
 * than a sentence full of dashes.
 */
export const leagueHeadline = (data) => {
  const d = data || {};
  const parts = [];

  if (d.country) parts.push(d.country);
  // TIER IS A COUNTRY'S LEVEL, so a cup — whose entrants come from twenty of them — has
  // none, and the backend sends none. Printed as "Tier 2" rather than a bare number,
  // which beside a corner average would read as another statistic.
  const tier = num(d.tier);
  if (tier !== null && tier > 0) parts.push(`Tier ${tier}`);
  if (d.is_cup) parts.push("Cup");
  if (d.season) parts.push(`${d.season} season`);

  const avg = one(d.avg_corners);
  // A SIDE, NOT A MATCH. The stored figure is corners per team per game and a reader who
  // takes it for a match total halves every expectation on the page, so the unit is said
  // every time it appears.
  if (avg) parts.push(`${avg} corners a side`);

  return parts.length ? parts.join(" · ") : null;
};

/**
 * The corner table, as rows a component can render without reaching into the payload.
 *
 * SIDES WITH NO GAMES ARE DROPPED. A newly synced league carries its full squad list
 * before any match data lands, and twenty rows of dashes under a heading that says
 * "corners won" reads as the league producing none.
 */
export const cornerRows = (data, venue = "overall") => {
  const teams = (data || {}).teams || [];
  const out = [];
  for (const t of teams) {
    const src = venue === "overall" ? t : t[venue];
    const played = num(src?.played);
    if (!played) continue;
    out.push({
      key: t.team_id || t.name,
      teamId: t.team_id || null,
      name: t.name || "",
      played,
      forAvg: num(src.for_avg),
      againstAvg: num(src.against_avg),
      totalAvg: num(src.total_avg),
    });
  }
  // Re-sorted here rather than trusting the payload's order, because the backend ranks on
  // the OVERALL average and this view can be a venue. The name breaks ties so two sides on
  // the same figure cannot swap places between renders.
  out.sort((a, b) => (b.forAvg || 0) - (a.forAvg || 0) || a.name.localeCompare(b.name));
  return out;
};

/**
 * Where a league's own average sits against the rows on screen, or null.
 *
 * The table is a ranking and a ranking has no middle without one: this is the line a
 * reader draws to tell "wins a lot of corners" from "wins a lot for this league".
 */
export const leagueAverage = (data, rows) => {
  const stated = num((data || {}).avg_corners);
  if (stated !== null && stated > 0) return stated;
  // FALLEN BACK TO THE ROWS ON SCREEN, not left blank, when the sync has not written an
  // average yet — the mean of what is shown is a worse number than the league's own but a
  // far better one than nothing, and it cannot disagree with the table it sits in.
  const vals = (rows || []).map((r) => r.forAvg).filter((v) => num(v) !== null);
  if (!vals.length) return null;
  return vals.reduce((a, b) => a + b, 0) / vals.length;
};

/**
 * Fixtures grouped into days, in order, each day keyed by its own local date.
 *
 * A fortnight of league fixtures is three or four clusters with nothing between them, and
 * a flat list of twenty rows hides where one round ends and the next begins. Grouping is
 * done on the reader's LOCAL date, because that is the day they mean when they say
 * "Saturday" — a 20:00 UTC kick-off is still Saturday in London and already Sunday in
 * Auckland, and the group header has to match the time printed beside it.
 */
export const fixtureDays = (data) => {
  const days = [];
  const byKey = new Map();
  for (const f of (data || {}).fixtures || []) {
    // `new Date(null)` is the EPOCH, not an invalid date, so a row with no kick-off would
    // open a January 1970 group and sort to the top of a list headed "what is on". The
    // string check has to come before the parse; NaN alone does not catch it.
    if (typeof f?.date !== "string" || !f.date) continue;
    const d = new Date(f.date);
    if (Number.isNaN(d.getTime())) continue;
    const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
    if (!byKey.has(key)) {
      const day = { key, date: f.date, fixtures: [] };
      byKey.set(key, day);
      days.push(day);
    }
    byKey.get(key).fixtures.push(f);
  }
  return days;
};
