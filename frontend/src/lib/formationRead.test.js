import {
  MIN_COVERAGE_PCT, caveat, coverageNote, expectedLine, hasFormations, readout,
  settled, spread,
} from "./formationRead";

const row = (formation, corners_for, games, over = {}) => ({
  formation, corners_for, corners_against: 4.5, games, covered: games,
  thin: games < 8, last: "2026-11-01", ...over,
});

const data = (over = {}) => ({
  expected: { formation: "4-2-3-1", games: 4, of: 6, settled: true },
  usage: [row("4-2-3-1", 7.2, 12), row("3-4-3", 5.1, 9), row("5-3-2", 4.1, 5)],
  coverage: { games: 30, known: 26, pct: 86.7 },
  confounded: "Shape is chosen for the opponent, so a gap between two formations is partly a gap between the teams they were played against.",
  ...over,
});

describe("hasFormations", () => {
  it("is true for a well-covered record", () => {
    expect(hasFormations(data())).toBe(true);
  });

  it("is false when the backfill has barely started", () => {
    expect(hasFormations(data({ coverage: { games: 30, known: 2, pct: 6.7 } }))).toBe(false);
  });

  it("is false with no shapes at all", () => {
    expect(hasFormations(data({ usage: [], coverage: { games: 30, known: 0, pct: 0 } })))
      .toBe(false);
    expect(hasFormations(null)).toBe(false);
  });

  it("uses the stated coverage floor", () => {
    const just = data({ coverage: { games: 100, known: MIN_COVERAGE_PCT, pct: MIN_COVERAGE_PCT } });
    expect(hasFormations(just)).toBe(true);
    const under = data({ coverage: { games: 100, known: 1, pct: MIN_COVERAGE_PCT - 0.1 } });
    expect(hasFormations(under)).toBe(false);
  });
});

describe("expectedLine", () => {
  it("always gives the denominator", () => {
    expect(expectedLine(data())).toBe("4-2-3-1 in four of their last six"
      .replace("four", "4").replace("six", "6"));
  });

  it("marks an unsettled shape rather than asserting one", () => {
    const d = data({ expected: { formation: "4-4-2", games: 2, of: 6, settled: false } });
    expect(expectedLine(d)).toMatch(/no settled shape/);
    expect(settled(d)).toBe(false);
  });

  it("never reads as a team sheet", () => {
    for (const d of [data(), data({ expected: { formation: "4-4-2", games: 2, of: 6, settled: false } })]) {
      expect(expectedLine(d)).not.toMatch(/\bwill\b|\bstarting\b|\blines up today\b/i);
    }
  });

  it("is null with no expectation", () => {
    expect(expectedLine(data({ expected: null }))).toBeNull();
    expect(expectedLine(null)).toBeNull();
  });
});

describe("spread", () => {
  it("compares the best and worst shape", () => {
    const s = spread(data());
    expect(s.top.formation).toBe("4-2-3-1");
    expect(s.bottom.formation).toBe("5-3-2");
    expect(s.gap).toBeCloseTo(3.1, 2);
  });

  it("flags the comparison thin if either bucket is", () => {
    expect(spread(data()).thin).toBe(true);           // the 5-game 5-3-2
    const fat = data({ usage: [row("4-2-3-1", 7.2, 12), row("3-4-3", 5.1, 10)] });
    expect(spread(fat).thin).toBe(false);
  });

  it("is null without two comparable shapes", () => {
    expect(spread(data({ usage: [row("4-4-2", 6.0, 12)] }))).toBeNull();
    // a second shape with no average is not a comparison
    expect(spread(data({ usage: [row("4-4-2", 6.0, 12), row("3-5-2", null, 2)] }))).toBeNull();
    expect(spread(null)).toBeNull();
  });
});

describe("readout", () => {
  it("names both averages and both denominators", () => {
    const text = readout(data(), "West Ham");
    expect(text).toContain("West Ham");
    expect(text).toContain("7.2 corners in a 4-2-3-1 (12 games)");
    expect(text).toContain("4.1 in a 5-3-2 (5)");
    expect(text).toContain("gap of 3.1");
  });

  it("warns when the comparison rests on a small bucket", () => {
    expect(readout(data(), "West Ham")).toMatch(/treat the gap as a hint/i);
  });

  it("calls a small gap what it is rather than dressing it up", () => {
    const d = data({ usage: [row("4-2-3-1", 6.2, 12), row("3-4-3", 5.9, 10)] });
    expect(readout(d, "Spurs")).toMatch(/barely a difference/i);
  });

  it("says plainly when there is only one shape to go on", () => {
    const d = data({ usage: [row("4-4-2", 6.0, 14)] });
    expect(readout(d, "Spurs")).toMatch(/not enough games in a second shape/i);
  });

  it("is null with nothing at all", () => {
    expect(readout(data({ usage: [] }), "Spurs")).toBeNull();
  });

  it("never claims the formation caused the corners", () => {
    for (const name of ["West Ham", null]) {
      const text = readout(data(), name) || "";
      expect(text).not.toMatch(/because|causes|due to the shape|means they/i);
    }
  });
});

describe("coverageNote", () => {
  it("is silent when nearly everything is covered", () => {
    expect(coverageNote(data({ coverage: { games: 30, known: 29, pct: 96.7 } }))).toBeNull();
  });

  it("says how far the backfill got otherwise", () => {
    expect(coverageNote(data())).toBe("Lineups on file for 26 of the last 30 games.");
  });

  it("is null with no games", () => {
    expect(coverageNote(data({ coverage: { games: 0, known: 0, pct: 0 } }))).toBeNull();
  });
});

describe("caveat", () => {
  it("comes from the server so the page and a post quote the same warning", () => {
    expect(caveat(data())).toMatch(/chosen for the opponent/);
    expect(caveat({})).toBeNull();
  });
});
