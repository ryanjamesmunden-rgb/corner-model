import {
  driftState, driftArrow, driftText, driftMeaning, driftClass, showDrift,
} from "./drift";

// THE ONE THING THESE EXIST TO STOP: a row claiming a price has not moved when nothing
// has ever been compared.
//
// Every price document written before the history existed has no earlier snapshot, and so
// does every line a book has only just opened. The backend answers those by OMITTING the
// field. If the UI reads a missing field as "unchanged" — which is what `d?.direction ===
// "up" ? ... : "unchanged"` would do — then for days after this ships most of the board
// would carry a confident "no movement" on prices with no history at all. That is the same
// distinction clv_percent and the record floors already draw, one screen along.

describe("driftState", () => {
  it("reads the three real answers", () => {
    expect(driftState({ direction: "up" })).toBe("up");
    expect(driftState({ direction: "down" })).toBe("down");
    expect(driftState({ direction: "flat" })).toBe("flat");
  });

  it("calls a missing comparison unknown, never flat", () => {
    expect(driftState(undefined)).toBe("unknown");
    expect(driftState(null)).toBe("unknown");
    expect(driftState({})).toBe("unknown");
  });

  it("does not trust a direction it does not recognise", () => {
    // A future backend adding a fourth word must read as "nothing to show" rather than
    // falling through to one of the arrows.
    expect(driftState({ direction: "sideways" })).toBe("unknown");
  });
});

describe("driftArrow", () => {
  it("points the way the NUMBER went", () => {
    expect(driftArrow({ direction: "up" })).toBe("↑");
    expect(driftArrow({ direction: "down" })).toBe("↓");
  });

  it("draws nothing at all when there is nothing to compare", () => {
    expect(driftArrow({})).toBe("");
    expect(driftArrow(undefined)).toBe("");
  });

  it("marks a price that held without using an arrow for it", () => {
    // An arrow implies a move. A price that was checked and held is a different fact and
    // gets a different mark.
    expect(driftArrow({ direction: "flat" })).toBe("=");
  });
});

describe("driftText", () => {
  it("shows the old price, not only the percentage", () => {
    // A reader checking this against their bookmaker needs the number they would have
    // seen last time. "+10%" does not give it to them.
    expect(driftText({ direction: "up", from: 2, to: 2.2, pct: 10 }))
      .toBe("2.00 → 2.20");
  });

  it("formats both ends to two places, as every price on the site is", () => {
    expect(driftText({ direction: "down", from: 1.9, to: 1.7, pct: -10.53 }))
      .toBe("1.90 → 1.70");
  });

  it("says a flat price held, and names the price it held at", () => {
    expect(driftText({ direction: "flat", from: 1.91, to: 1.92, pct: 0.52 }))
      .toBe("held at 1.92");
  });

  it("says nothing when there is nothing stored", () => {
    expect(driftText({})).toBe("");
  });

  it("says nothing when a price will not parse", () => {
    // THE CASE THAT CAUGHT A REAL BUG HERE. `Number(null)` is 0, not NaN, so coercing
    // first and checking isFinite after rendered "0.00 → 2.20" — a price no book has
    // ever offered, on a row whose current price is fine. `Number("")` is 0 too.
    expect(driftText({ direction: "up", from: null, to: 2.2 })).toBe("");
    expect(driftText({ direction: "up", from: "", to: 2.2 })).toBe("");
    expect(driftText({ direction: "up", from: 2, to: "n/a" })).toBe("");
    // A numeric string is not trusted either: it means the shape changed upstream, and
    // guessing at it is how a wrong price reaches a screen quietly.
    expect(driftText({ direction: "up", from: "2.00", to: 2.2 })).toBe("");
  });
});

describe("driftMeaning", () => {
  it("reads a longer price as better value AND as a market opinion", () => {
    // Both halves, because a drift is as often the market knowing something as it is a
    // gift, and a line that only said "better price" would be selling the reader a view.
    const text = driftMeaning({ direction: "up" });
    expect(text).toMatch(/better price/i);
    expect(text).toMatch(/likes it less|market/i);
  });

  it("reads a shorter price as the edge closing", () => {
    expect(driftMeaning({ direction: "down" })).toMatch(/shortened|edge is smaller/i);
  });

  it("offers no opinion where there is no comparison", () => {
    expect(driftMeaning({})).toBe("");
  });
});

describe("driftClass", () => {
  it("never paints a drifting price in the site's edge colour", () => {
    // Green on this site means "an edge worth taking". A price that has drifted may be a
    // market that knows something; the board's own footnote makes this argument about big
    // EV numbers, and the same reasoning applies to a big move.
    expect(driftClass({ direction: "up" })).not.toMatch(/green|emerald/);
    expect(driftClass({ direction: "down" })).not.toMatch(/red|rose/);
  });

  it("gives the two directions different colours", () => {
    expect(driftClass({ direction: "up" })).not.toBe(driftClass({ direction: "down" }));
  });

  it("gives an unknown state no class, so nothing can be styled into existence", () => {
    expect(driftClass({})).toBe("");
  });
});

describe("showDrift", () => {
  it("hides an unknown move everywhere", () => {
    expect(showDrift({}, true)).toBe(false);
    expect(showDrift({}, false)).toBe(false);
  });

  it("shows a real move everywhere, dense or not", () => {
    expect(showDrift({ direction: "up" }, true)).toBe(true);
    expect(showDrift({ direction: "down" }, false)).toBe(true);
  });

  it("keeps 'it held' off the dense board and on the fixture page", () => {
    // True, and mostly not worth a line of a phone screen in a list of forty rows.
    expect(showDrift({ direction: "flat" }, true)).toBe(false);
    expect(showDrift({ direction: "flat" }, false)).toBe(true);
  });
});
