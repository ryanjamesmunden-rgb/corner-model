// HOW A PLACEMENT READS, as a sentence rather than a code.
//
// The backend answers with {board, label, rank, of, strong, href}. Turning that into
// "2nd of 41 on projected corners" is presentation, so it lives here where it can be
// tested without a browser -- the ordinal rule in particular is the kind of thing that
// looks right until the 11th, 12th and 13th arrive.

/** 1 -> "1st", 2 -> "2nd", 11 -> "11th". */
export const ordinal = (n) => {
  const v = Number(n);
  if (!Number.isFinite(v) || v < 1) return "";
  const i = Math.floor(v);
  // The teens are the exception that catches every naive implementation: 11, 12 and 13
  // take "th" despite ending in 1, 2 and 3.
  const teen = i % 100;
  if (teen >= 11 && teen <= 13) return `${i}th`;
  return `${i}${({ 1: "st", 2: "nd", 3: "rd" })[i % 10] || "th"}`;
};

/** "2nd of 41 on projected corners", or "" when there is nothing to say. */
export const placementText = (p) => {
  const r = ordinal(p?.rank);
  if (!r || !p?.label) return "";
  const of = Number(p.of);
  return Number.isFinite(of) && of > 0
    ? `${r} of ${of} on ${p.label}`
    : `${r} on ${p.label}`;
};

/**
 * The placements worth showing, best first and at most `limit`.
 *
 * CAPPED, BECAUSE THE POINT IS TO SHORTEN THE PAGE. A fixture near the top of all four
 * boards with four chips at the top has replaced one scroll with another; three is the
 * most that reads as a headline rather than a list, and the rest are below anyway.
 */
export const topPlacements = (list, limit = 3) =>
  [...(list || [])]
    .filter((p) => p && Number.isFinite(Number(p.rank)) && p.label)
    .sort((a, b) => (a.rank - b.rank) || String(a.board).localeCompare(String(b.board)))
    .slice(0, limit);

/**
 * One line summarising why this page is worth reading, or "" when nothing stands out.
 *
 * Deliberately not a count of chips: "on 3 boards" is a fact about the site, and the
 * reader wants a fact about the game.
 */
export const placementHeadline = (list) => {
  const top = topPlacements(list, 1)[0];
  return top ? placementText(top) : "";
};
