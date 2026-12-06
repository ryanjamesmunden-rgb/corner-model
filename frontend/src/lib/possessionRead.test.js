import {
  BANDS, delta, hasSplit, readout, shapeChip, unratedNote,
} from "./possessionRead";

const split = (over = {}) => ({
  split: "away", games: 12, unrated: 0,
  strong: { games: 4, covered: 4, possession: 38.0, corners_for: 6.0, enough: true },
  middle: { games: 4, covered: 4, possession: 50.0, corners_for: 6.0, enough: true },
  weak: { games: 4, covered: 4, possession: 62.0, corners_for: 6.0, enough: true },
  delta: -24.0, shape: "cedes_the_ball",
  ...over,
});

describe("hasSplit", () => {
  it("is false for nothing at all", () => {
    expect(hasSplit(null)).toBe(false);
    expect(hasSplit(undefined)).toBe(false);
  });

  it("is false when the shape is well-formed but every bucket is empty", () => {
    // the case that matters: the request succeeded and there is still nothing to say
    expect(hasSplit({
      games: 9, unrated: 9, delta: null, shape: "unknown",
      strong: { games: 0, covered: 0, possession: null },
      middle: { games: 0, covered: 0, possession: null },
      weak: { games: 0, covered: 0, possession: null },
    })).toBe(false);
  });

  it("is false when games were played but none carried possession", () => {
    expect(hasSplit(split({
      strong: { games: 6, covered: 0, possession: null },
      middle: { games: 6, covered: 0, possession: null },
      weak: { games: 6, covered: 0, possession: null },
    }))).toBe(false);
  });

  it("is true as soon as one bucket has a covered game", () => {
    expect(hasSplit(split())).toBe(true);
  });
});

describe("delta", () => {
  it("passes a real number through", () => {
    expect(delta(split())).toBe(-24.0);
  });

  it("refuses anything that is not a finite number", () => {
    expect(delta(split({ delta: null }))).toBeNull();
    expect(delta(split({ delta: undefined }))).toBeNull();
    expect(delta(split({ delta: NaN }))).toBeNull();
    expect(delta(split({ delta: Infinity }))).toBeNull();
    expect(delta(split({ delta: "-24" }))).toBeNull();
  });
});

describe("readout", () => {
  it("says there is nothing to compare when the delta is missing", () => {
    const text = readout(split({ delta: null, shape: "unknown" }), { teamName: "West Ham" });
    expect(text).toMatch(/not enough games/i);
    expect(text).toContain("West Ham");
  });

  it("names both figures and the gap", () => {
    const text = readout(split(), { teamName: "West Ham" });
    expect(text).toContain("38.0%");
    expect(text).toContain("62.0%");
    expect(text).toContain("24.0 points less");
  });

  it("calls a collapsing side a counter-attacker", () => {
    expect(readout(split())).toMatch(/counter-attack/i);
  });

  it("calls a side that holds up what it is", () => {
    const text = readout(split({ strong: { possession: 54.0, covered: 5 }, delta: -3.0, shape: "holds_the_ball" }));
    expect(text).toMatch(/keeps the ball whoever it plays/i);
    expect(text).toContain("3.0 points less");
  });

  it("flags a positive delta as unusual rather than asserting it", () => {
    // more of the ball against better teams is nearly always a sampling artefact, and
    // the sentence must not read as a compliment to the team
    const text = readout(split({ strong: { possession: 56.0, covered: 4 }, delta: 2.0, shape: "holds_the_ball" }));
    expect(text).toMatch(/unusual/i);
    expect(text).not.toMatch(/points less/);
  });

  it("describes an ordinary drop-off as ordinary", () => {
    const text = readout(split({ delta: -18.0, shape: "normal" }));
    expect(text).toMatch(/ordinary pattern/i);
  });

  it("falls back to a neutral subject with no team name", () => {
    expect(readout(split())).toMatch(/^This side/);
  });

  it("never phrases any case as a prediction", () => {
    const cases = [
      split(), split({ delta: -3.0, shape: "holds_the_ball" }),
      split({ delta: -18.0, shape: "normal" }), split({ delta: null, shape: "unknown" }),
    ];
    for (const c of cases) {
      const text = readout(c, { teamName: "Spurs" });
      expect(text).not.toMatch(/\bwill\b|\bexpect\b|\bshould win\b|\blikely to win\b/i);
    }
  });
});

describe("shapeChip", () => {
  it("maps each shape to a chip", () => {
    expect(shapeChip(split()).label).toBe("counters");
    expect(shapeChip(split({ shape: "holds_the_ball" })).label).toBe("holds the ball");
    expect(shapeChip(split({ shape: "normal" })).label).toBe("normal drop-off");
  });

  it("has no chip for an unknown shape", () => {
    expect(shapeChip(split({ shape: "unknown" }))).toBeNull();
    expect(shapeChip(null)).toBeNull();
  });
});

describe("unratedNote", () => {
  it("is silent when every opponent was rated", () => {
    expect(unratedNote(split())).toBeNull();
  });

  it("says where the missing games went", () => {
    const text = unratedNote(split({ unrated: 7, games: 19 }));
    expect(text).toContain("7 of 19");
    expect(text).toMatch(/left out of both buckets/i);
  });
});

describe("BANDS", () => {
  it("runs strongest opposition first", () => {
    expect(BANDS.map(([k]) => k)).toEqual(["strong", "middle", "weak"]);
  });
});
