import { bestOf, breakEven, eligible, reason, recordPct, score, suggest } from "./suggestion";

const mk = (over) => ({ key: "home_over_4.5", group: "home", line: 4.5, label: "Over 4.5",
                        prob: 60, fair_odds: 1.67, book_odds: 2.00, ev: 20, ...over });

describe("break-even", () => {
  it("turns a price into the rate it needs", () => {
    expect(breakEven(2.00)).toBe(50);
    expect(breakEven(1.25)).toBe(80);
  });
  it("refuses a missing or impossible price", () => {
    expect(breakEven(null)).toBeNull();
    expect(breakEven(0)).toBeNull();
    expect(breakEven("")).toBeNull();
  });
});

describe("the record behind a line", () => {
  it("counts the games that cleared it", () => {
    expect(recordPct([6, 3, 8, 9, 6, 6], 5)).toBeCloseTo(83.3, 1);
  });
  it("is null with no games, not zero", () => {
    // Zero would read as "never happened", which is a claim. No games is not a claim.
    expect(recordPct([], 5)).toBeNull();
    expect(recordPct(null, 5)).toBeNull();
  });
  it("ignores junk values rather than counting them as misses", () => {
    expect(recordPct([6, null, "x", 8], 5)).toBe(100);
  });
});

describe("what may be suggested at all", () => {
  it("takes a priced line inside the band with enough EV", () => {
    expect(eligible(mk())).toBe(true);
  });
  it("refuses an unpriced line", () => {
    expect(eligible(mk({ book_odds: null, ev: null }))).toBe(false);
  });
  it("refuses a price below the floor", () => {
    // 1.04 at +6% is not a suggestion anyone can act on.
    expect(eligible(mk({ book_odds: 1.04 }))).toBe(false);
  });
  it("refuses a price above the ceiling", () => {
    expect(eligible(mk({ book_odds: 9.50 }))).toBe(false);
  });
  it("refuses EV under the floor", () => {
    expect(eligible(mk({ ev: 2.0 }))).toBe(false);
    expect(eligible(mk({ ev: -10 }))).toBe(false);
  });
  it("takes EV exactly at the floor", () => {
    expect(eligible(mk({ ev: 5.0 }))).toBe(true);
  });
});

describe("picking the best rung in a group", () => {
  // THE BUG THIS EXISTS TO STOP, from the board of 14 December: ranked on EV, Felgueiras
  // 8+ @6.23 (+159.6%, record 2/7) leads the fixture, above 6+ @2.36 (+54.3%, 5/7).
  const felgueiras = [
    mk({ line: 5.5, label: "Over 5.5", book_odds: 2.36, ev: 54.3 }),
    mk({ line: 7.5, label: "Over 7.5", book_odds: 6.23, ev: 159.6 }),
  ];
  const games = [9, 6, 6, 4, 5, 8, 6];   // 5/7 clear 6, 2/7 clear 8 — Felgueiras at home

  it("prefers the measured margin over the bigger EV", () => {
    const best = bestOf(felgueiras, games);
    expect(best.market.book_odds).toBe(2.36);
    expect(best.ev).toBe(54.3);
  });

  it("reports the record it ranked on", () => {
    const best = bestOf(felgueiras, games);
    expect(best.pct).toBeCloseTo(71.4, 1);
    expect(best.margin).toBeCloseTo(29.0, 0);
    expect(best.games).toBe(7);
  });

  it("falls back to EV when nothing has a record", () => {
    const best = bestOf(felgueiras, []);
    expect(best.market.book_odds).toBe(6.23);
    expect(best.margin).toBeNull();
  });

  it("a rung with a record beats one without, whatever the EV", () => {
    // The unmeasured rung carries three times the EV and must still lose.
    const markets = [
      mk({ line: 4.5, book_odds: 2.00, ev: 20 }),
      mk({ line: 99.5, book_odds: 6.00, ev: 300 }),
    ];
    const best = bestOf(markets, [5, 5, 5, 5]);
    expect(best.market.book_odds).toBe(2.00);
  });

  it("is null when the group has nothing eligible", () => {
    expect(bestOf([mk({ ev: 1 })], [5, 5])).toBeNull();
    expect(bestOf([], [5, 5])).toBeNull();
    expect(bestOf(null, null)).toBeNull();
  });
});

describe("the panel", () => {
  const groups = [
    { key: "total", label: "Match total",
      markets: [mk({ group: "total", line: 9.5, book_odds: 1.91, ev: 12 })], values: [12, 9, 14, 17, 13, 12] },
    // Benfica 9+ @4.60 at +69% EV, on a record that clears 9 once in six. The real shape
    // of 14 December: the model's biggest number on this fixture, against a side that had
    // conceded 9+ in 0 of 10 away.
    { key: "home", label: "Benfica",
      markets: [mk({ line: 8.5, book_odds: 4.60, ev: 69 })], values: [10, 5, 4, 6, 8, 5] },
    { key: "away", label: "SC Braga", markets: [], values: [2, 3, 1, 4] },
  ];

  it("gives every group a row, including one with nothing", () => {
    // A group that disappears when it has no value looks like a group that failed.
    const { rows } = suggest(groups);
    expect(rows.map((r) => r.key)).toEqual(["total", "home", "away"]);
    expect(rows[2].value).toBe(false);
    expect(rows[2].best).toBeNull();
  });

  it("names one main line, the best measured one", () => {
    const { main } = suggest(groups);
    // Match total: 5/6 clear 10, needs 52.4% -> +31.0pp.
    // Benfica 9+: 1/6 clear 9 = 16.7%, needs 21.7% -> -5.0pp, so it is refused outright
    // despite carrying nearly six times the EV.
    expect(main.key).toBe("total");
  });

  it("refuses a rung the record contradicts, however big its EV", () => {
    const { rows } = suggest(groups);
    const benfica = rows.find((r) => r.key === "home");
    expect(benfica.value).toBe(false);
    expect(benfica.best).toBeNull();
  });

  it("keeps an unmeasured rung, because unmeasured is not refuted", () => {
    const { rows } = suggest([{ key: "home", label: "X",
      markets: [mk({ line: 8.5, book_odds: 4.60, ev: 69 })], values: [] }]);
    expect(rows[0].value).toBe(true);
    expect(rows[0].measured).toBe(false);
  });

  it("says there is no main line when no group has value", () => {
    const flat = groups.map((g) => ({ ...g, markets: [] }));
    const { main, verdict } = suggest(flat);
    expect(main).toBeNull();
    expect(verdict).toBe("none");
  });

  it("marks a suggestion with no record as unmeasured rather than hiding it", () => {
    const { rows } = suggest([{ key: "home", label: "X", markets: [mk()], values: [] }]);
    expect(rows[0].value).toBe(true);
    expect(rows[0].measured).toBe(false);
  });

  it("survives being handed nothing", () => {
    expect(suggest().rows).toEqual([]);
    expect(suggest().main).toBeNull();
    expect(suggest([]).verdict).toBe("none");
  });
});

describe("the sentence under a suggestion", () => {
  it("quotes the record and what the price needs", () => {
    const { rows } = suggest([{ key: "home", label: "X",
      markets: [mk({ line: 4.5, book_odds: 2.00, ev: 20 })], values: [6, 6, 6, 3] }]);
    expect(reason(rows[0])).toBe("75% in 4 — needs 50%.");
  });

  it("says so plainly when there is no record", () => {
    const { rows } = suggest([{ key: "home", label: "X", markets: [mk()], values: [] }]);
    expect(reason(rows[0])).toContain("No venue record at this line.");
  });

  it("is null for a group with no suggestion", () => {
    expect(reason({ best: null })).toBeNull();
    expect(reason(null)).toBeNull();
  });
});

describe("score", () => {
  it("rounds a half-line up to the integer the record is counted at", () => {
    // "Over 4.5" is cleared by 5, so the record must be measured at 5 and not at 4.
    expect(score(mk({ line: 4.5 }), [5, 4, 5, 4]).pct).toBe(50);
  });
});

// --- the opponent's end -----------------------------------------------------------
//
// Benfica v Braga, 14 December, is the case this whole block is about: Benfica cleared 9
// corners in 53% of their home games, the model made the rung +69%, and Braga had
// conceded 9+ in 0 of 10 away. One end says back it, the other says it cannot happen.
describe("measuring both ends", () => {
  const rung = mk({ line: 8.5, label: "Over 8.5", book_odds: 4.60, ev: 69 });
  const benficaHome = [10, 9, 14, 11, 8, 9, 12, 9, 10, 8];   // 8/10 clear 9
  const bragaShipped = [2, 3, 1, 4, 2, 3, 5, 2, 4, 3];       // 0/10 clear 9

  it("ranks on the weaker end, not the backed side", () => {
    const s = score(rung, benficaHome, bragaShipped);
    expect(s.pct).toBe(80);
    expect(s.oppPct).toBe(0);
    expect(s.weak).toBe(0);
    // Needs 21.7%. The weaker end is 0, so the margin is deeply negative.
    expect(s.margin).toBeLessThan(0);
  });

  it("refuses the rung outright once the opponent end is known", () => {
    expect(bestOf([rung], benficaHome, bragaShipped)).toBeNull();
    // And would have suggested it on the backed side alone.
    expect(bestOf([rung], benficaHome)).not.toBeNull();
  });

  it("names both ends in the sentence", () => {
    const { rows } = suggest([{ key: "home", label: "X", markets: [mk({ line: 4.5, book_odds: 2.00, ev: 20 })],
                               values: [6, 6, 6, 3], against: [5, 5, 2, 6] }]);
    expect(reason(rows[0])).toBe("75% in 4, opponent ships it 75% in 4 — needs 50%.");
  });

  it("works with only the backed side, as a match total does", () => {
    const s = score(rung, benficaHome);
    expect(s.oppPct).toBeNull();
    expect(s.weak).toBe(80);
  });

  it("works with only the opponent end", () => {
    const s = score(rung, [], bragaShipped);
    expect(s.pct).toBeNull();
    expect(s.weak).toBe(0);
  });
});
