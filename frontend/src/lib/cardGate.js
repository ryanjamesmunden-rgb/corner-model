// CARDS AND REFEREES ONLY WHEN THIS LOOKS LIKE A CARD GAME.
//
// The "works against it" column was eight rows deep on an ordinary fixture and four of
// them were about discipline: the league's cards per match, each side's fouls against the
// league rate, and a sendings-off count that says in its own words it is "too few either
// way to turn into a rate". None of that is wrong. All of it fires on every game, so on
// the great majority of fixtures it is four rows of constant pushing the two or three
// rows about GOALS AND CORNERS — the thing being bet — off a phone screen.
//
// A column nobody finishes reading is a column that argues nothing, and the rows that get
// skipped are the ones further down, which is to say the measured ones.
//
// SO THE FAMILY IS GATED, NOT DELETED. A sending-off is still the biggest single swing
// in a corners market, and on the fixtures where that is live it should be loud. The gate
// asks whether anything about THIS game says cards, from numbers the backend now carries
// on the rows themselves:
//
//   - either side fouls enough above the league rate for the server to call it `hot`
//   - the last meeting between these two was a card game, or had a red in it
//   - a side has actually been sent off in its recent run
//
// None firing means a normal game between two disciplined sides, and on that fixture the
// cards rows say the same thing they would say about any other.
//
// THE LEAGUE IS DELIBERATELY NOT A GATE, though it is the most tempting one. It was one,
// briefly: a league averaging 4.5 cards a match opened the family. But a league rate is
// identical for every fixture in that league, so it cannot distinguish THIS game from the
// next — it would simply switch the four rows back on permanently across a whole
// competition, which is the always-on noise this exists to remove. The Premier League
// sits at 4.4 cards and a red in 24% of matches; gating on that would restore every row
// on every English top-flight fixture and change nothing. What the league rate is good
// for is CONTEXT once the gate is open, which is what the row itself provides.
//
// WHAT IS NOT HERE: a derby check. There is no club location, rivalry list or derby flag
// anywhere in the data, so "is this a derby" cannot be answered — only guessed at, and a
// guess would fire on the wrong fixtures while reading as a fact. The H2H gate below
// catches the derbies that actually produce cards, which is the property that matters
// here; a real derby list can be added later and dropped straight into `cardGameSignal`.

export const CARD_FAMILY = "cards";

/** Keys the server tagged before `family` existed, so a deploy in flight still gates. */
const LEGACY_KEYS = new Set([
  "card_climate", "discipline_team", "discipline_opp", "h2h_cards", "red_card",
]);

export const isCardFactor = (f) =>
  f?.family === CARD_FAMILY || LEGACY_KEYS.has(f?.key);

/** Cards in the last meeting at or above this, and the fixture has previous. */
export const H2H_CARD_BAR = 5;

/**
 * Sendings-off in a side's recent run before that counts as a card side.
 *
 * TWO, NOT ONE, AND THE SERVER SAYS WHY. The red_card row's own words are "too few either
 * way to turn into a rate — this is the count, not a claim about how likely the next one
 * is", and it is marked `risk` on any red at all. Gating on one therefore opened the whole
 * family on a side with a single red in fifteen games, on the strength of a number the row
 * itself disclaims. Caught on Oviedo v Celta de Vigo II, where exactly that happened.
 */
export const RED_RUN_BAR = 2;

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/**
 * Does anything about this fixture say cards?
 *
 * Reads the rows the server sent rather than their prose. Each clause is one of the four
 * listed above, and any one of them is enough — these are independent reasons, not
 * evidence to be accumulated, and requiring two would silence the single-red fixture that
 * is exactly the case worth showing.
 */
export function cardGameSignal(factors = []) {
  const rows = (factors || []).filter(isCardFactor);
  return rows.some((f) => {
    if (f.key === "discipline_team" || f.key === "discipline_opp") {
      // `hot` where the server sends it; otherwise a kind other than "watch" is what
      // being hot used to look like from out here.
      return f.hot === true || (f.hot === undefined && f.kind && f.kind !== "watch");
    }
    if (f.key === "h2h_cards") {
      return (num(f.cards) ?? 0) >= H2H_CARD_BAR || (num(f.reds) ?? 0) >= 1;
    }
    if (f.key === "red_card") return (num(f.reds) ?? 0) >= RED_RUN_BAR;
    // card_climate is league-wide and so cannot speak to this fixture — see the note at
    // the top. It is shown once the gate is open and never opens it.
    return false;
  });
}

/**
 * The key factors the panel should actually show.
 *
 * ORDER IS PRESERVED. The server ranks these, and re-sorting here would put the panel and
 * every other reader of the same payload into disagreement about which factor leads.
 */
export function visibleFactors(factors = []) {
  const rows = factors || [];
  if (cardGameSignal(rows)) return rows;
  return rows.filter((f) => !isCardFactor(f));
}

/** How many were held back, for the line that offers them. */
export const hiddenCardCount = (factors = []) =>
  cardGameSignal(factors) ? 0 : (factors || []).filter(isCardFactor).length;
