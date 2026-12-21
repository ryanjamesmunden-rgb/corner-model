// WHAT PICKING A LINE IS SUPPOSED TO TELL YOU.
//
// Both charts on the fixture page let a reader move the line, and both then changed one
// number: the forecast's "50% · 1.98 break-even", the record's "6/10". Neither said what
// a book would pay for it, and neither said WHICH games the fraction was made of — so
// "6 of 10" was a claim with its evidence one fold away and its price nowhere.
//
// This resolves the three things a picked line needs, from data already on the page:
//
//   the quote   what a book is actually paying at this exact line, and which book
//   the fair    1/p, from the model and again from the record, so the gap is visible
//   the games   every game behind the fraction, named, with what happened in it
//
// NOTHING HERE FORECASTS. The record price is 1/(hits/n) over a handful of games and is
// printed as what it is: a hit rate turned into odds, with its denominator beside it, so
// nobody reads "1.67" off four games as a price worth taking.

/** A finite number, or null. Shared with the rest of the fixture page's helpers. */
const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/**
 * The quoted market at exactly this line, or null where no book priced it.
 *
 * THE LINE IS THE "N+" THE PAGE SAYS, NOT THE FEED'S HALF LINE. Every rung is stored as
 * `line: 4.5` and displayed as `5+`, so a chart offering `5+` has to match 4.5 — matching
 * on 5 finds nothing and the panel reports "not priced" on a line Bet365 is quoting.
 *
 * Unders are excluded by the group test: they arrive as `home_under`, never `home`.
 */
export const quoteAt = (markets, group, line) => {
  const want = num(line);
  if (want === null || !group) return null;
  const row = (markets || []).find(
    (m) => m && m.group === group && num(m.line) !== null && Math.ceil(m.line) === want);
  if (!row) return null;
  const price = num(row.book_odds);
  return {
    price,
    book: row.book_name || null,
    typed: !!row.typed && !row.book_name,
    prob: num(row.prob),
    fair: num(row.fair_odds),
    ev: num(row.ev),
    label: row.label || null,
  };
};

/**
 * A hit rate as odds, or null.
 *
 * Returns null on a clean sweep rather than Infinity: 4 from 4 is not a price of 1.00,
 * it is a sample that has not met a loss yet, and printing 1.00 would be the single most
 * misleading number this page could show.
 */
export const recordPrice = (hits, n) => {
  const h = num(hits);
  const g = num(n);
  if (h === null || g === null || g <= 0 || h <= 0 || h >= g) return null;
  return g / h;
};

/** W, D or L from the goals on a row, or null where the score is not on file. */
export const resultOf = (g) => {
  const f = num(g?.gf);
  const a = num(g?.ga);
  if (f === null || a === null) return null;
  return f > a ? "W" : f < a ? "L" : "D";
};

/**
 * One line of context per game: the score, and whether they spent the game chasing.
 *
 * "WHY" AT THE LEVEL OF ONE GAME IS A DESCRIPTION, NOT A CAUSE. A side that took nine
 * corners while two down was chasing; that it was chasing is a fact about the game, and
 * whether chasing CAUSED the nine is a question whyItHit answers across the group, with
 * a denominator. So this says what happened and leaves the inference there.
 */
export const whyOf = (g) => {
  const parts = [];
  const r = resultOf(g);
  if (r) parts.push(`${r} ${g.gf}-${g.ga}`);
  const trailing = num(g?.minutes_trailing);
  if (g?.ht_state === "trailing") parts.push("behind at half-time");
  else if (trailing !== null && trailing >= 30) parts.push(`chasing ${Math.round(trailing)} min`);
  else if (trailing === 0) parts.push("never behind");
  return parts.join(" · ") || null;
};

/**
 * The games behind the fraction, OLDEST FIRST, each said in full.
 *
 * Oldest first because every chart on this page draws its bars that way, and a tile strip
 * running the other direction under one of them would put the leftmost bar beside the
 * rightmost name. The source rows arrive newest first, so this reverses them.
 *
 * `pick` is the subject's accessor — corners won, conceded or the match total — so the
 * same list serves whichever chart asked. A game the provider did not cover is dropped
 * rather than counted as a miss, which is the same rule `hitsAt` applies to the bars.
 */
export const gamesAtLine = (games, pick, line) => {
  const want = num(line);
  if (want === null || typeof pick !== "function") return [];
  return (games || []).map((g, i) => {
    const value = num(pick(g || {}));
    if (value === null) return null;
    return {
      key: g?.date ? `${g.date}-${i}` : `g${i}`,
      value,
      hit: value >= want,
      opponent: g?.opponent || "?",
      home: !!g?.home,
      prior: !!g?.prior,
      why: whyOf(g),
    };
  }).filter(Boolean).reverse();
};

/** "6 of 10", and the share of them, for a list from `gamesAtLine`. */
export const tallyAt = (rows) => {
  const n = (rows || []).length;
  const hits = (rows || []).filter((r) => r.hit).length;
  return { hits, n, pct: n ? (hits / n) * 100 : null };
};
