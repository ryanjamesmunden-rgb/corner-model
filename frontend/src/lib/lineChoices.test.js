/**
 * The rung picker, tested on the things that would be wrong without anyone noticing.
 *
 * A picker that renders is not a picker that works. The failures worth pinning here all
 * produce a panel that looks right:
 *
 *   - A rung surviving a side switch onto a side that does not price it. Every row below
 *     then argues about a bet the page is not offering, and reads as evidence.
 *   - The default moving. The panel opened on the rung nearest the projection before the
 *     picker existed, and a reader who never touches the control must see what they always
 *     saw.
 *   - Two markets rounding to one bet. "6+" twice in a row of buttons is a control nobody
 *     can use, and whichever of the two wins decides whether a price is shown at all.
 *   - A rung with no market behind it. It would have no price, no fair odds and no EV, so
 *     the panel would build a case for a bet the page cannot quote.
 */
import { defaultLine, lineChoices, resolveLine, rungOf } from "./lineChoices";

const m = (group, line, over = {}) => ({
  group, line, key: `${group}_over_${line}`, label: `${Math.ceil(line)}+`,
  prob: 60, fair_odds: 1.67, book_odds: 1.8, ev: 8, ...over,
});

/** Home runs to 8+, away stops at 6+ — the asymmetry the component has to survive. */
const MARKETS = [
  m("home", 4.5), m("home", 5.5), m("home", 6.5), m("home", 7.5),
  m("away", 4.5), m("away", 5.5),
  m("total", 9.5),
];

describe("which rungs are on offer", () => {
  test("only this side's, in ladder order", () => {
    expect(lineChoices(MARKETS, "home").map((c) => c.rung)).toEqual([5, 6, 7, 8]);
    expect(lineChoices(MARKETS, "away").map((c) => c.rung)).toEqual([5, 6]);
  });

  test("a line of 5.5 is the 6+ bet, not the 5+ one", () => {
    // An off-by-one here relabels every button on the control and silently argues about
    // the rung below the one the reader tapped.
    expect(rungOf(5.5)).toBe(6);
    expect(lineChoices([m("home", 5.5)], "home")[0].label).toBe("6+");
  });

  test("THE LABEL IS THE RUNG, not the bookmaker's wording on the market", () => {
    // Seen in the browser: the live feed labels this market "Over 4.5", so the buttons read
    // "Over 4.5" under a heading reading "Does 5+ land?" — the control looked like it was
    // offering a different bet from the one it selected.
    const choices = lineChoices([m("home", 4.5, { label: "Over 4.5" })], "home");
    expect(choices[0].label).toBe("5+");
  });

  test("two markets that round to one bet give one button, and the priced one wins", () => {
    const choices = lineChoices(
      [m("home", 5.5, { book_odds: null, key: "unpriced" }), m("home", 5.6, { key: "priced" })],
      "home");
    expect(choices).toHaveLength(1);
    expect(choices[0].market.key).toBe("priced");
  });

  test("a market with no line at all is not a rung", () => {
    expect(lineChoices([m("home", null), m("home", 5.5)], "home").map((c) => c.rung))
      .toEqual([6]);
  });

  test("no markets is no choices rather than a crash", () => {
    expect(lineChoices([], "home")).toEqual([]);
    expect(lineChoices(undefined, "home")).toEqual([]);
  });
});

describe("the rung it opens on", () => {
  test("the one nearest the projection — what the panel did before the picker", () => {
    const choices = lineChoices(MARKETS, "home");
    expect(defaultLine(choices, 7.4)).toBe(7);
    expect(defaultLine(choices, 5.1)).toBe(5);
  });

  test("a tie opens on the safer rung", () => {
    // 6.5 sits exactly between 6 and 7. Opening on the longer one would quietly raise the
    // risk of the bet the page leads with.
    expect(defaultLine(lineChoices(MARKETS, "home"), 6.5)).toBe(6);
  });

  test("no projection falls back to the shortest rung, not to nothing", () => {
    expect(defaultLine(lineChoices(MARKETS, "home"), undefined)).toBe(5);
    expect(defaultLine(lineChoices(MARKETS, "home"), 0)).toBe(5);
  });

  test("no choices is null, which the panel renders as 'it'", () => {
    expect(defaultLine([], 6)).toBe(null);
  });
});

describe("what happens to the reader's pick when the side changes", () => {
  const home = lineChoices(MARKETS, "home");
  const away = lineChoices(MARKETS, "away");

  test("a rung the new side prices is kept", () => {
    expect(resolveLine(away, 6, 5.2)).toBe(6);
  });

  test("THE BUG: a rung the new side does not price cannot survive", () => {
    // 8+ exists on home and not on away. Held in plain state it would stay at 8 and every
    // row in the panel would be computed against a bet the away side is not offering.
    expect(resolveLine(home, 8, 7.4)).toBe(8);
    expect(resolveLine(away, 8, 5.2)).toBe(5);        // away's own default, not 8
    expect(resolveLine(away, 8, 5.2)).toBe(defaultLine(away, 5.2));
  });

  test("an untouched picker resolves to the default", () => {
    expect(resolveLine(home, null, 7.4)).toBe(7);
    expect(resolveLine(home, undefined, 5.1)).toBe(5);
  });

  test("a rung of 0 is a real request and not treated as absent", () => {
    // `wanted || default` would throw this away; the check is against null, not falsiness.
    expect(resolveLine([{ rung: 0, label: "0+", market: m("home", 0) }], 0, 6)).toBe(0);
  });
});
