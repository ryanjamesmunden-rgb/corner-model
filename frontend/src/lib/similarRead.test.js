import {
  THIN, TOO_THIN, auditRows, emptyReason, focusLine, hasTable, headline,
  likeness, priceCheck, sideState,
} from "./similarRead";

const side = (over = {}) => ({
  team: "West Ham",
  basis: { enough: true, subject_games: 9, opponent_games: 8, league_avg: 5.1 },
  summary: {
    n: 80, mean_corners: 6.4, leagues: 3,
    distance: { min: 0.05, median: 0.4, max: 0.95 },
    span: { first: "2025-08-10T19:00:00+00:00", last: "2026-11-30T15:00:00+00:00" },
  },
  table: [
    { line: 3, label: "3+", hits: 80, n: 80, pct: 100.0, lo: 95.4, hi: 100.0, break_even: 1.0 },
    { line: 4, label: "4+", hits: 70, n: 80, pct: 87.5, lo: 78.5, hi: 93.1, break_even: 1.14 },
    { line: 5, label: "5+", hits: 55, n: 80, pct: 68.8, lo: 57.9, hi: 77.8, break_even: 1.45 },
    { line: 6, label: "6+", hits: 40, n: 80, pct: 50.0, lo: 39.3, hi: 60.7, break_even: 2.0 },
    { line: 7, label: "7+", hits: 20, n: 80, pct: 25.0, lo: 16.9, hi: 35.5, break_even: 4.0 },
    { line: 8, label: "8+", hits: 0, n: 80, pct: 0.0, lo: 0.0, hi: 4.6, break_even: null },
  ],
  rows: Array.from({ length: 25 }, (_, i) => ({
    date: `2026-0${(i % 9) + 1}-15T15:00:00+00:00`, team: `T${i}`,
    opponent: "Someone", corners: 5 + (i % 4), distance: 0.1 + i / 100, league_id: "eng-pl",
  })),
  reason: null,
  ...over,
});

describe("sideState", () => {
  it("reports a healthy side as ok", () => {
    expect(sideState(side())).toBe("ok");
  });

  it("distinguishes no history from no analogues", () => {
    // the distinction that matters to a reader, and the backend's own `reason` blurs it
    expect(sideState(side({ basis: { enough: false, subject_games: 3, opponent_games: 9 } })))
      .toBe("no_basis");
    expect(sideState(side({ summary: { n: 0 } }))).toBe("no_matches");
  });

  it("flags a thin but usable set", () => {
    expect(sideState(side({ summary: { ...side().summary, n: THIN - 1 } }))).toBe("thin");
  });

  it("treats a handful of neighbours as not worth a table", () => {
    expect(sideState(side({ summary: { ...side().summary, n: TOO_THIN - 1 } })))
      .toBe("no_matches");
  });

  it("handles a missing side", () => {
    expect(sideState(null)).toBe("missing");
    expect(sideState(undefined)).toBe("missing");
  });
});

describe("hasTable", () => {
  it("is true for ok and thin, false for everything else", () => {
    expect(hasTable(side())).toBe(true);
    expect(hasTable(side({ summary: { ...side().summary, n: THIN - 1 } }))).toBe(true);
    expect(hasTable(side({ summary: { n: 2 } }))).toBe(false);
    expect(hasTable(side({ basis: { enough: false } }))).toBe(false);
    expect(hasTable(null)).toBe(false);
  });
});

describe("emptyReason", () => {
  it("names both denominators when there is no basis", () => {
    const text = emptyReason(side({
      basis: { enough: false, subject_games: 3, opponent_games: 2 },
    }));
    expect(text).toContain("3 game(s)");
    expect(text).toContain("2 for the opponent");
  });

  it("treats no analogues as a finding, not a failure", () => {
    const text = emptyReason(side({ summary: { n: 0 } }));
    expect(text).toMatch(/result in itself/i);
    expect(text).toMatch(/unusual matchup/i);
  });

  it("says plainly when the side did not load", () => {
    expect(emptyReason(null)).toMatch(/couldn't load/i);
  });

  it("is null when there is a table to draw", () => {
    expect(emptyReason(side())).toBeNull();
  });
});

describe("headline", () => {
  it("gives the count, the spread of leagues, the dates and the mean", () => {
    const text = headline(side());
    expect(text).toContain("80 past games");
    expect(text).toContain("across 3 leagues");
    expect(text).toContain("2025-08-10");
    expect(text).toContain("2026-11-30");
    expect(text).toContain("6.4 corners");
  });

  it("says nothing about leagues when they are all one", () => {
    expect(headline(side({ summary: { ...side().summary, leagues: 1 } })))
      .not.toMatch(/across/);
  });

  it("is null with no table", () => {
    expect(headline(side({ summary: { n: 0 } }))).toBeNull();
  });

  it("never claims anything about this fixture's outcome", () => {
    expect(headline(side())).not.toMatch(/\bwill\b|\bexpect\b|\bprobability\b/i);
  });
});

describe("likeness", () => {
  it("labels a tight set close and a capped one loose", () => {
    expect(likeness(side(), 2.0).label).toBe("close");          // median 0.4 of 2.0
    const loose = side({ summary: { ...side().summary, distance: { median: 1.9, max: 2.0 } } });
    expect(likeness(loose, 2.0).label).toBe("loose");
    const fair = side({ summary: { ...side().summary, distance: { median: 1.2, max: 2.0 } } });
    expect(likeness(fair, 2.0).label).toBe("fair");
  });

  it("is unknown without a cap to compare against", () => {
    expect(likeness(side(), null).label).toBe("unknown");
    expect(likeness(side(), 0).label).toBe("unknown");
  });

  it("is null with no distances at all", () => {
    expect(likeness(side({ summary: { n: 5 } }), 2.0)).toBeNull();
    expect(likeness(null, 2.0)).toBeNull();
  });
});

describe("focusLine", () => {
  it("picks the rung nearest a coin flip, not the highest percentage", () => {
    // "3+ landed in 100% of similar games" is true and worth nothing
    expect(focusLine(side().table).line).toBe(6);
  });

  it("ignores rungs with no sample", () => {
    const table = [
      { line: 4, pct: null, n: 0 },
      { line: 5, pct: 52.0, n: 30, break_even: 1.92 },
    ];
    expect(focusLine(table).line).toBe(5);
  });

  it("is null for an empty table", () => {
    expect(focusLine([])).toBeNull();
    expect(focusLine(null)).toBeNull();
  });
});

describe("priceCheck", () => {
  const row = side().table[2];   // 5+, 68.8%, break-even 1.45, interval 57.9-77.8

  it("says whether a price beats the break-even", () => {
    const good = priceCheck(row, 1.9);
    expect(good.clears).toBe(true);
    expect(good.breakEven).toBe(1.45);
    expect(good.gap).toBeCloseTo(0.45, 2);
  });

  it("marks a price under the break-even as not clearing", () => {
    expect(priceCheck(row, 1.3).clears).toBe(false);
  });

  it("holds the price against the pessimistic end of the interval too", () => {
    // 57.9% implies 1.73; 1.90 beats it, 1.60 does not
    expect(priceCheck(row, 1.9).clearsWorstCase).toBe(true);
    expect(priceCheck(row, 1.6).clearsWorstCase).toBe(false);
    expect(priceCheck(row, 1.9).breakEvenWorstCase).toBeCloseTo(1.73, 2);
  });

  it("refuses rather than guessing without a usable price", () => {
    expect(priceCheck(row, null)).toBeNull();
    expect(priceCheck(row, "")).toBeNull();
    expect(priceCheck(row, 0.5)).toBeNull();
    expect(priceCheck(row, 1)).toBeNull();
    expect(priceCheck(row, "abc")).toBeNull();
  });

  it("refuses a rung nothing cleared rather than dividing by zero", () => {
    const none = side().table[5];     // 8+, 0 hits, break_even null
    expect(priceCheck(none, 5.0)).toBeNull();
  });

  it("accepts a numeric string, since that is what an input gives", () => {
    expect(priceCheck(row, "1.90").clears).toBe(true);
  });
});

describe("auditRows", () => {
  it("trims the dates and caps the list", () => {
    const rows = auditRows(side(), 5);
    expect(rows).toHaveLength(5);
    expect(rows[0].when).toBe("2026-01-15");
  });

  it("is empty rather than undefined with no rows", () => {
    expect(auditRows(null)).toEqual([]);
    expect(auditRows(side({ rows: undefined }))).toEqual([]);
  });
});
