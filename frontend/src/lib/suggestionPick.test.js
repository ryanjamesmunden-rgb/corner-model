import { nearestMiss, pickIndex, suggest, whyNotSuggested } from "./suggestion";

const mkp = (over) => ({ key: "home_over_4.5", group: "home", line: 4.5,
                         label: "Over 4.5", prob: 60, fair_odds: 1.67,
                         book_odds: 2.0, ev: 20, ...over });

const rung = (key) => ({ market: { key } });

describe("pickIndex — where the slider starts", () => {
  const ladder = [rung("a"), rung("b"), rung("c"), rung("d")];

  it("starts on the SUGGESTED rung, not the ladder's lowest", () => {
    // FOUND IN A BROWSER, NOT IN A TEST. Clamping findIndex's -1 to 0 opened two of three
    // groups on `Over 5.5 @ 2.00 — lands in 38%, not a suggestion`, on a panel whose
    // entire job is to lead with the best line.
    expect(pickIndex(ladder, undefined, "c")).toBe(2);
    expect(pickIndex(ladder, null, "d")).toBe(3);
  });

  it("follows the reader once they have chosen", () => {
    expect(pickIndex(ladder, "a", "c")).toBe(0);
  });

  it("falls back to the first rung when nothing can be resolved", () => {
    // A group with no suggestion has no bestKey, and the slider still has to sit
    // somewhere. The lowest rung is the right somewhere: it is the shortest price.
    expect(pickIndex(ladder, undefined, null)).toBe(0);
    expect(pickIndex(ladder, "gone", null)).toBe(0);
  });

  it("is 0 for an empty ladder rather than -1", () => {
    expect(pickIndex([], undefined, "a")).toBe(0);
    expect(pickIndex(undefined, undefined, "a")).toBe(0);
  });
});

describe("whyNotSuggested", () => {
  it("says nothing about a rung the panel stands behind", () => {
    expect(whyNotSuggested({ suggestable: true, weak: 80, margin: 12 })).toBeNull();
    expect(whyNotSuggested(null)).toBeNull();
  });

  it("names the under-half test when that is what failed", () => {
    expect(whyNotSuggested({ suggestable: false, weak: 38, margin: -13 }))
      .toContain("38%");
  });

  it("names the margin when the record merely falls short of the price", () => {
    // Lands often enough to be worth considering, just not at this price. Different
    // sentence, because it is a different objection and the reader may want the shorter
    // rung rather than nothing.
    const s = whyNotSuggested({ suggestable: false, weak: 50, margin: -9 });
    expect(s).toContain("9pp");
    expect(s).not.toContain("under half");
  });

  it("still says something when neither number is known", () => {
    expect(whyNotSuggested({ suggestable: false, weak: null, margin: null }))
      .toMatch(/not a suggestion/i);
  });
});

describe("nearestMiss — where a group with no suggestion opens", () => {
  const r = (key, weak, margin) => ({ market: { key }, weak, margin });

  it("is the rung that LANDS most often, not the one with the smallest shortfall", () => {
    // THE WHOLE POINT, and the thing a backwards test fixture caught. Break-even falls as
    // the price rises, so on a 10% record a 6.50 is 5.4pp short and a 1.70 is 48.8pp
    // short — "nearest" by margin is the longest price on the ladder every single time,
    // which is the bias MIN_RECORD_WEAK exists to remove.
    const l = [r("long", 10, -5.4), r("short", 55, -20)];
    expect(nearestMiss(l).market.key).toBe("short");
  });

  it("breaks a tie on landing rate with the margin", () => {
    expect(nearestMiss([r("a", 50, -22), r("b", 50, -4)]).market.key).toBe("b");
  });

  it("prefers a measured rung over an unmeasured one", () => {
    // An unmeasured rung is an unknown, not a near miss. Ranking it alongside a real
    // record would open the group on a line nobody has checked.
    expect(nearestMiss([r("measured", 40, -9), r("unknown", null, null)]).market.key)
      .toBe("measured");
  });

  it("falls back to an unmeasured rung when nothing is measured", () => {
    expect(nearestMiss([r("a", null, null), r("b", null, null)]).market.key).toBe("a");
  });

  it("is null for an empty ladder", () => {
    expect(nearestMiss([])).toBeNull();
    expect(nearestMiss()).toBeNull();
  });
});

describe("startKey on a row", () => {
  const good = [...Array(8).fill(12), 2, 2];

  it("is the suggestion when the group has one, and bestKey matches", () => {
    const ms = [mkp({ key: "a", line: 4.5, book_odds: 1.7, ev: 10 }),
                mkp({ key: "b", line: 5.5, book_odds: 2.5, ev: 30 })];
    const { rows } = suggest([{ key: "home", label: "Home", markets: ms,
                               values: good, against: good, sequences: [good, good] }]);
    expect(rows[0].startKey).toBe(rows[0].bestKey);
  });

  it("is the nearest miss when the group has none, and bestKey stays null", () => {
    // bestKey null is what hides the "best" reset link, so nothing on a refused row
    // claims the site endorsed it. `lands` clears 5 in 4 of 10 (40%) and 6 in 2 of 10
    // (20%), so neither rung reaches MIN_LAND_PCT and the 4.5 is the one that comes
    // closest to actually happening.
    const lands = [12, 12, 5, 5, 2, 2, 2, 2, 2, 2];
    const ms = [mkp({ key: "shorter", line: 4.5, book_odds: 6.5, ev: 40 }),
                mkp({ key: "longer", line: 5.5, book_odds: 6.9, ev: 45 })];
    const { rows } = suggest([{ key: "home", label: "Home", markets: ms, values: lands,
                               against: lands, sequences: [lands, lands] }]);
    expect(rows[0].bestKey).toBeNull();
    expect(rows[0].startKey).toBe("shorter");
  });
});
