import {
  caveat, costTone, hasTable, headline, ranked, spreadCost, thin, worstLine,
} from "./bookTable";

const row = (book, cost, over = {}) => ({
  book, cost_vs_best: cost, markets: 40, best: 10, worst: 4,
  best_pct: 25.0, worst_pct: 10.0, thin: false, ...over,
});

const data = (over = {}) => ({
  rows: [row("Pinnacle", 0.8), row("Bet365", 2.1), row("William Hill", 6.4),
         row("Tiny", 0.1, { markets: 3, thin: true })],
  summary: {
    books: 4, ranked: 3, markets: 1284,
    best_account: { book: "Pinnacle", cost_vs_best: 0.8, best_pct: 41.0, markets: 1180 },
    worst_account: { book: "William Hill", cost_vs_best: 6.4, worst_pct: 38.0, markets: 1150 },
    spread_cost: 5.6,
  },
  window_hours: 12, fixtures: 96, min_markets: 20,
  ...over,
});

describe("ranked and thin", () => {
  it("splits on the backend's coverage flag", () => {
    expect(ranked(data().rows).map((r) => r.book))
      .toEqual(["Pinnacle", "Bet365", "William Hill"]);
    expect(thin(data().rows).map((r) => r.book)).toEqual(["Tiny"]);
  });

  it("copes with nothing", () => {
    expect(ranked([])).toEqual([]);
    expect(ranked(undefined)).toEqual([]);
    expect(thin(null)).toEqual([]);
  });
});

describe("hasTable", () => {
  it("needs two ranked books to be worth drawing", () => {
    expect(hasTable(data())).toBe(true);
    expect(hasTable({ rows: [row("Only", 1.0)] })).toBe(false);
    // a pile of thin books is not a table
    expect(hasTable({ rows: [row("a", 1, { thin: true }), row("b", 2, { thin: true })] }))
      .toBe(false);
    expect(hasTable(null)).toBe(false);
  });
});

describe("headline", () => {
  it("leads on what the cheapest account costs, not on how often it wins", () => {
    const text = headline(data());
    expect(text).toContain("Pinnacle");
    expect(text).toContain("0.8%");
    expect(text).toContain("1,284 priced markets");
    // the point of the module: times-best must not be the headline claim
    expect(text).not.toContain("41");
  });

  it("is null with nothing ranked", () => {
    expect(headline({ rows: [] })).toBeNull();
    expect(headline(null)).toBeNull();
  });

  it("never predicts", () => {
    expect(headline(data())).not.toMatch(/\bwill be\b|\bexpect\b|\bgoing to\b/i);
  });
});

describe("spreadCost", () => {
  it("is the gap between cheapest and dearest", () => {
    expect(spreadCost(data())).toBe(5.6);
  });

  it("refuses anything that is not a finite number", () => {
    expect(spreadCost({ summary: { spread_cost: null } })).toBeNull();
    expect(spreadCost({ summary: { spread_cost: NaN } })).toBeNull();
    expect(spreadCost({ summary: {} })).toBeNull();
    expect(spreadCost(null)).toBeNull();
  });
});

describe("worstLine", () => {
  it("names the dearest ranked book and both its figures", () => {
    const text = worstLine(data());
    expect(text).toContain("William Hill");
    expect(text).toContain("6.4%");
    expect(text).toContain("38%");
  });

  it("is null with nothing to rank", () => {
    expect(worstLine({ rows: [] })).toBeNull();
  });
});

describe("costTone", () => {
  it("bands the cost column", () => {
    expect(costTone(0.5)).toBe("good");
    expect(costTone(2)).toBe("good");
    expect(costTone(2.1)).toBe("fair");
    expect(costTone(5)).toBe("fair");
    expect(costTone(5.1)).toBe("poor");
    expect(costTone(null)).toBe("muted");
    expect(costTone(undefined)).toBe("muted");
  });
});

describe("caveat", () => {
  it("always says it is a record rather than a forecast", () => {
    expect(caveat(data())).toMatch(/not a forecast/i);
  });

  it("carries the sample it was measured over", () => {
    const text = caveat(data());
    expect(text).toContain("1,284 markets");
    expect(text).toContain("96 fixtures");
    expect(text).toContain("last 12h");
  });

  it("explains why some books are unranked", () => {
    expect(caveat(data())).toContain("fewer than 20 markets");
  });

  it("still says the important part with no sample figures", () => {
    expect(caveat({})).toMatch(/not a forecast/i);
  });
});
