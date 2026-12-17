import { asianOf, bestOf, breakEven, eligible, ladderOf, reason, recordPct, rungPlus, runAcross,
         runOf, score, suggest } from "./suggestion";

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
  it("quotes the record, with its denominator", () => {
    const { rows } = suggest([{ key: "home", label: "X",
      markets: [mk({ line: 4.5, book_odds: 2.00, ev: 20 })], values: [6, 6, 6, 3] }]);
    expect(reason(rows[0])).toBe("75% in 4.");
  });

  it("leaves what the price needs to the model line directly above it", () => {
    // It was printed in both places, from the same `be`, and cost a wrapped line on
    // every row of a panel that filled more than half a phone screen.
    const { rows } = suggest([{ key: "home", label: "X",
      markets: [mk({ line: 4.5, book_odds: 2.00, ev: 20 })], values: [6, 6, 6, 3] }]);
    expect(reason(rows[0])).not.toContain("needs");
  });

  it("still refuses to print a record with no break-even to judge it against", () => {
    // The cut was to the wording, not to the requirement: a row with no `be` takes the
    // other branch entirely rather than quoting a hit rate against nothing.
    expect(reason({ best: { pct: 75, oppPct: null, be: null, games: 4, oppGames: 0, ev: 20 } }))
      .toContain("No venue record at this line.");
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
    expect(reason(rows[0])).toBe("75% in 4, opponent ships it 75% in 4.");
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

// ─────────────────── THE LANDING FLOOR AND THE THREE TIERS ───────────────────
//
// Added after a reader found `Over 13.5 @ 5.50` leading a fixture page. Arithmetically
// it was value: 13.5 at that price needs 18.2%, and a side clearing 14 corners in 4 of
// 20 games has a positive margin and a positive EV. As the first thing on the page it
// loses four times in five.

const mkt = (over) => ({ key: "k", label: "Over 9.5", group: "total", line: 9.5,
                         book_odds: 2.00, ev: 20, ...over });

describe("MIN_LAND_PCT", () => {
  it("refuses the long line that started this — positive margin, 20% record", () => {
    // 14+ in 4 of 20. At 5.50 break-even is 18.2%, so margin is +1.8 and EV is positive.
    const values = [...Array(4).fill(15), ...Array(16).fill(8)];
    const m = mkt({ label: "Over 13.5", line: 13.5, book_odds: 5.50, ev: 10 });
    const s = score(m, values, undefined, [values]);
    expect(s.weak).toBe(20);
    expect(s.margin).toBeGreaterThan(0);        // the old rule admitted it
    expect(bestOf([m], values, undefined, [values])).toBe(null);
  });

  it("admits the same shape once it lands more often than not", () => {
    const values = [...Array(11).fill(15), ...Array(9).fill(8)];   // 55%
    const m = mkt({ label: "Over 13.5", line: 13.5, book_odds: 5.50, ev: 10 });
    expect(bestOf([m], values, undefined, [values])).not.toBe(null);
  });

  it("holds the boundary at the floor itself", () => {
    const at = [...Array(10).fill(12), ...Array(10).fill(2)];      // exactly 50%
    const under = [...Array(9).fill(12), ...Array(11).fill(2)];    // 45%
    const m = mkt();
    expect(bestOf([m], at, undefined, [at])).not.toBe(null);
    expect(bestOf([m], under, undefined, [under])).toBe(null);
  });

  it("still allows an unmeasured rung, which is not the same as a refuted one", () => {
    expect(bestOf([mkt()], [], undefined, [])).not.toBe(null);
  });
});

describe("runOf", () => {
  it("counts the CURRENT run, from the most recent game", () => {
    expect(runOf([12, 12, 12, 4, 12, 12], 10)).toBe(3);
  });

  it("is zero when the most recent game missed", () => {
    // A side that cleared the line six times then missed last week is not on a run.
    expect(runOf([4, 12, 12, 12, 12, 12, 12], 10)).toBe(0);
  });

  it("counts them all when none missed", () => {
    expect(runOf([12, 12, 12], 10)).toBe(3);
  });

  it("has no run with no games", () => {
    expect(runOf([], 10)).toBe(0);
    expect(runOf(undefined, 10)).toBe(0);
  });
});

describe("runAcross", () => {
  it("takes the shorter of the two ends", () => {
    // One side on 8, the opponent on 2. The fire emoji may not claim 8.
    expect(runAcross([[12, 12, 12, 12, 12, 12, 12, 12], [12, 12, 3]], 10)).toBe(2);
  });

  it("ignores an empty sequence rather than scoring it zero", () => {
    expect(runAcross([[12, 12, 12, 12, 12, 12], []], 10)).toBe(6);
  });

  it("is null when nothing can be measured", () => {
    expect(runAcross([[], []], 10)).toBe(null);
    expect(runAcross(undefined, 10)).toBe(null);
  });
});

describe("tiers", () => {
  const hot = [...Array(9).fill(12), 2];                 // 90%, run of 9
  const warm = [2, ...Array(9).fill(12)];                // 90%, run of 0
  const ok = [2, ...Array(6).fill(12), 2, 2, 2];         // 60%, run of 0

  it("calls a current run of 5 at both ends a streak", () => {
    expect(score(mkt(), hot, hot, [hot, hot]).tier).toBe("streak");
  });

  it("calls 8 in 10 without a current run hot, not a streak", () => {
    const s = score(mkt(), warm, warm, [warm, warm]);
    expect(s.weak).toBe(90);
    expect(s.run).toBe(0);
    expect(s.tier).toBe("hot");
  });

  it("calls an ordinary winner value", () => {
    expect(score(mkt(), ok, undefined, [ok]).tier).toBe("value");
  });

  it("will not call it a streak when the opponent's run is short", () => {
    // The Benfica 9+ mistake in a brighter colour: one side on 9, the other on 1.
    const opp = [12, 2, 12, 12, 12, 12, 12, 12, 12, 12];
    const s = score(mkt(), hot, opp, [hot, opp]);
    expect(s.run).toBe(1);
    expect(s.tier).not.toBe("streak");
  });

  it("has no tier with no record", () => {
    expect(score(mkt(), [], undefined, []).tier).toBe(null);
  });
});

describe("the headline leads with the strongest tier", () => {
  const streaky = [...Array(10).fill(12)];                // 100%, run of 10
  const thin = [2, ...Array(11).fill(12), ...Array(8).fill(2)]; // 55%, run of 0

  it("puts a streak above a bigger margin that is only value", () => {
    const groups = [
      { key: "total", label: "Match total",
        markets: [mkt({ label: "Over 9.5", book_odds: 3.00, ev: 60 })],
        values: thin, sequences: [thin] },
      { key: "home", label: "Home",
        markets: [mkt({ label: "Over 9.5", book_odds: 1.80, ev: 10 })],
        values: streaky, against: streaky, sequences: [streaky, streaky] },
    ];
    const { main } = suggest(groups);
    expect(main.key).toBe("home");
    expect(main.tier).toBe("streak");
  });

  it("puts the longer run first when both are streaks", () => {
    const five = [...Array(5).fill(12), 2, 12, 12, 12, 12];
    const groups = [
      { key: "total", label: "Match total", markets: [mkt()],
        values: five, sequences: [five] },
      { key: "home", label: "Home", markets: [mkt()],
        values: streaky, sequences: [streaky] },
    ];
    expect(suggest(groups).main.key).toBe("home");
  });

  it("carries the tier onto every row for the colour", () => {
    const { rows } = suggest([{ key: "home", label: "Home", markets: [mkt()],
                               values: streaky, sequences: [streaky] }]);
    expect(rows[0].tier).toBe("streak");
  });
});

describe("the reason names the run", () => {
  it("spells out what the fire emoji is claiming", () => {
    const streaky = [...Array(10).fill(12)];
    const row = { best: score(mkt(), streaky, streaky, [streaky, streaky]) };
    expect(reason(row)).toContain("run of 10");
  });

  it("says nothing about a run when there is not one", () => {
    const ok = [2, ...Array(6).fill(12), 2, 2, 2];   // 60%, most recent missed
    expect(reason({ best: score(mkt(), ok, undefined, [ok]) })).not.toContain("run of");
  });
});

describe("ladderOf — what the line picker may reach", () => {
  const weak = [12, 2, 2, 2, 2, 2, 2, 2, 2, 2];       // 10%, nowhere near any floor
  const good = [...Array(8).fill(12), 2, 2];          // 80%

  it("keeps a rung the floors refuse, flagged, rather than hiding it", () => {
    // THE WHOLE REASON THIS IS NOT bestOf's LIST. A reader dragging the slider onto a bad
    // line wants to be TOLD it lands in 10% of games. Dropping the rung leaves a gap in
    // the ladder with no explanation, which reads as a broken control.
    const l = ladderOf([mk()], weak, weak, [weak, weak]);
    expect(l).toHaveLength(1);
    expect(l[0].suggestable).toBe(false);
    expect(l[0].weak).toBe(10);
  });

  it("marks a rung that clears both floors as suggestable", () => {
    const l = ladderOf([mk()], good, good, [good, good]);
    expect(l[0].suggestable).toBe(true);
  });

  it("still drops a rung with no price — there are no odds to show", () => {
    expect(ladderOf([mk({ book_odds: null })], good, good)).toHaveLength(0);
  });

  it("still drops a rung outside 1.60-7.00, which this site never suggests", () => {
    expect(ladderOf([mk({ book_odds: 1.2 })], good, good)).toHaveLength(0);
    expect(ladderOf([mk({ book_odds: 9.5, ev: 200 })], good, good)).toHaveLength(0);
  });

  it("is in LINE order, not rank order — a slider has to be a ladder", () => {
    const ms = [mk({ key: "c", line: 6.5, label: "Over 6.5", book_odds: 4.0, ev: 60 }),
                mk({ key: "a", line: 4.5, label: "Over 4.5", book_odds: 1.7, ev: 6 }),
                mk({ key: "b", line: 5.5, label: "Over 5.5", book_odds: 2.5, ev: 30 })];
    expect(ladderOf(ms, good, good).map((p) => p.market.key)).toEqual(["a", "b", "c"]);
  });

  it("gives suggest() a ladder and the key of its best rung", () => {
    const ms = [mk({ key: "a", line: 4.5, book_odds: 1.7, ev: 10 }),
                mk({ key: "b", line: 5.5, book_odds: 2.5, ev: 30 })];
    const { rows } = suggest([{ key: "home", label: "Home", markets: ms,
                               values: good, against: good, sequences: [good, good] }]);
    expect(rows[0].ladder.map((p) => p.market.key)).toEqual(["a", "b"]);
    expect(rows[0].bestKey).toBe(bestOf(ms, good, good, [good, good]).market.key);
  });

  it("gives a group with nothing priced an empty ladder and no bestKey", () => {
    const { rows } = suggest([{ key: "away", label: "Away",
                               markets: [mk({ book_odds: null })], values: good }]);
    expect(rows[0].ladder).toEqual([]);
    expect(rows[0].bestKey).toBeNull();
  });
});

// THE NAME ON A LINE'S BUTTON. The picker sits directly above the ladder tables, which
// print Math.ceil(line) and a plus, so the two have to agree: a button reading 9.5 beside
// a table row reading 10+ is two names for one bet.
describe("rungPlus", () => {
  it("names a half line the way the page says it", () => {
    expect(rungPlus({ line: 9.5, key: "total_over_9.5" })).toBe(10);
    expect(rungPlus({ line: 3.5, key: "home_over_3.5" })).toBe(4);
  });

  it("reads the line out of the key when the field is missing", () => {
    // An older cached payload carries the key and no `line`. The total ladder already
    // falls back this way; the picker has to match it or the two disagree on one rung.
    expect(rungPlus({ key: "total_over_10.5" })).toBe(11);
  });

  it("prefers the field over the key, because the key is a label and the field is data", () => {
    expect(rungPlus({ line: 4.5, key: "home_over_9.5" })).toBe(5);
  });

  it("is null where there is no line at all, so the button is skipped not mislabelled", () => {
    expect(rungPlus({})).toBeNull();
    expect(rungPlus(null)).toBeNull();
    expect(rungPlus({ key: "home_over_x" })).toBeNull();
    expect(rungPlus({ line: "", key: "" })).toBeNull();
  });

  it("leaves a whole line alone rather than pushing it up one", () => {
    // No whole line exists in the feed today — every rung is a half line — but an Asian
    // line arriving later must not be renamed 11+ when it is 10.
    expect(rungPlus({ line: 10, key: "total_over_10" })).toBe(10);
  });
});

// PRICING THE WHOLE LINE NOBODY QUOTES. Every rung in this feed is a half line, so the
// Asian version of a bet has to be derived from two of them. The numbers below are a
// clean ladder: p(>=9) = 68%, p(>=10) = 56.4%, p(>=11) = 42%.
describe("asianOf", () => {
  const ladder = [
    { line: 7.5, prob: 85 },
    { line: 8.5, prob: 68 },
    { line: 9.5, prob: 56.4 },
    { line: 10.5, prob: 42 },
  ];

  it("names the whole line below the half line, which is the one that pushes", () => {
    // "10+" is Over 9.5 and wins on ten or more. Its refund-protected sibling is the
    // whole line 9: same winning condition, stake back on exactly nine.
    expect(asianOf(ladder, 9.5).line).toBe(9);
  });

  it("prices the push out of the two rungs", () => {
    const a = asianOf(ladder, 9.5);
    expect(a.win).toBeCloseTo(56.4, 5);
    expect(a.push).toBeCloseTo(11.6, 5);          // p(>=9) - p(>=10)
    expect(a.fair).toBeCloseTo(1 + 32 / 56.4, 5); // lose = 1 - p(>=9)
  });

  it("comes out SHORTER than the half line it protects, which is the whole point", () => {
    // A bet that cannot lose on exactly nine is worth less than one that can, so its fair
    // price has to be below 1/0.564. A version that priced it longer would be telling the
    // reader the refund pays them.
    const a = asianOf(ladder, 9.5);
    expect(a.fair).toBeLessThan(100 / 56.4);
  });

  it("is null where the step below is not in the markets", () => {
    // The lowest rung has nothing under it to measure a push against.
    expect(asianOf(ladder, 7.5)).toBeNull();
    expect(asianOf([], 9.5)).toBeNull();
    expect(asianOf(ladder, null)).toBeNull();
  });

  it("stays quiet when the two probabilities disagree about direction", () => {
    // p(>=9) can never be below p(>=10). A payload that says so would render a negative
    // push, which is worse than showing nothing.
    const broken = [{ line: 8.5, prob: 40 }, { line: 9.5, prob: 56.4 }];
    expect(asianOf(broken, 9.5)).toBeNull();
  });

  it("is null on a zero-chance rung rather than dividing by it", () => {
    const dead = [{ line: 8.5, prob: 10 }, { line: 9.5, prob: 0 }];
    expect(asianOf(dead, 9.5)).toBeNull();
  });
});
