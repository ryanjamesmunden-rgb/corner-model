// WHAT A TEAM PAGE SAYS BEFORE THE READER SCROLLS.
//
// The page serves three venues × four windows of splits — twelve objects — and a reader
// who wanted "do they win corners at home" should not have to pick through a grid to find
// out. These two helpers turn that payload into one sentence and four tiles.
//
// WHY A SENTENCE AND NOT A NUMBER. An overall corner average is the one figure that tells
// a reader least: a side taking 9 at home and 4 away averages 6.5, which describes neither
// game they will ever bet. The headline always names the venue split, and says how many
// games it rests on, because 7.6 from four games and 7.6 from twenty are different claims.

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/**
 * Where a team name should link, or null when it should stay plain text.
 *
 * Kept here rather than inside the component so it can be tested: this project has no
 * component test harness, and "does this name become a link" is the part that matters.
 * Older fixture documents predate team ids, and a cursor that changes over something
 * inert is worse than text that never promised anything.
 */
export const teamHref = (teamId) => {
  const id = typeof teamId === "string" ? teamId.trim() : "";
  return id ? `/team/${encodeURIComponent(id)}` : null;
};

const one = (v) => {
  const n = num(v);
  return n === null ? null : n.toFixed(1);
};

/** The split a venue's figures should come from: the ten-game window, or all of them. */
const pick = (splits, venue) => {
  const v = (splits || {})[venue] || {};
  // The ten-game window is the one the boards use, so the page agrees with them. A side
  // with fewer than ten at a venue falls back to every game on file rather than showing
  // a 0 — early season is a thin sample, not an absent one.
  const ten = v["10"];
  if (ten && num(ten.played) && ten.played > 0) return ten;
  const all = v["0"];
  return all && num(all.played) && all.played > 0 ? all : null;
};

/**
 * One line a reader can act on: corners won at each venue, with the sample behind it.
 *
 * Returns null when there is nothing to say — a side with no played games on file gets
 * no sentence rather than a sentence full of dashes.
 */
export const teamHeadline = (data) => {
  const splits = (data || {}).splits || {};
  const home = pick(splits, "home");
  const away = pick(splits, "away");
  const name = (data || {}).name || "This side";

  const parts = [];
  if (home) parts.push(`${one(home.for_avg)} corners at home`);
  if (away) parts.push(`${one(away.for_avg)} away`);
  if (!parts.length) return null;

  const games = (home?.played || 0) + (away?.played || 0);
  let out = `${name} win ${parts.join(", ")}`;
  out += games ? ` — over ${games} game${games === 1 ? "" : "s"}.` : ".";

  // THE LEAGUE YARDSTICK, when the sync has written one. A number means nothing without
  // the pool it sits in: 7.6 is high in a league averaging 4.7 and ordinary in one
  // averaging 7.5. Absent rather than guessed when the league document has no average.
  const lg = num((data || {}).league_avg_corners);
  if (lg !== null && lg > 0) {
    out += ` The league averages ${one(lg)} a side.`;
  }
  return out;
};

/**
 * The four tiles under the headline: corners won and conceded at each venue.
 *
 * Conceded sits beside won on purpose — a side that wins 7 and concedes 6 plays a very
 * different game from one that wins 7 and concedes 2, and the match-total lines on every
 * board are built from both halves.
 */
export const venueRows = (data) => {
  const splits = (data || {}).splits || {};
  const rows = [];
  for (const [venue, label] of [["home", "Home"], ["away", "Away"]]) {
    const s = pick(splits, venue);
    const sub = s?.played ? `${s.played} game${s.played === 1 ? "" : "s"}` : "no games";
    rows.push({
      key: `${venue}-for`,
      label: `${label} won`,
      value: s ? one(s.for_avg) : null,
      sub,
    });
    rows.push({
      key: `${venue}-against`,
      label: `${label} conceded`,
      value: s ? one(s.against_avg) : null,
      sub,
    });
  }
  return rows;
};
