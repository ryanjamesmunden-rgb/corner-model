import {
  ANGLE_MIN_EV, ANGLE_MAX_PLUS, THIN_BOOKS,
  plusOf, evPercent, teamFor, rungLines, angleRungs, fixtureUrl,
  gamePost, ladderPost, angleThread, telegramAngle, telegramAngles,
  telegramDay, dayHeading, dayPicks,
} from "./anglePost";

// The real Leganes ladder, as the board returned it on 13 Nov.
const m = (line, book_odds, fair_odds, prob, over = {}) => ({
  key: `home_over_${line}`, group: "home", label: `Home Team Over ${line}`,
  line, book_odds, fair_odds, prob, ev: null,
  price_source: "api", book: "Betano",
  quotes: [{ book: "Betano", price: book_odds }, { book: "1xBet", price: book_odds - 0.03 }],
  ...over,
});

const row = (over = {}) => ({
  fixture_id: "lega1", status: "ok",
  league_id: "esp-2", league_name: "Segunda Division",
  date: "2026-11-13T19:30:00+00:00",
  home_name: "Leganes", away_name: "Burgos",
  best: m(5.5, 2.30, 2.11, 47.5),
  alternatives: [m(4.5, 1.72, 1.62, 61.6), m(6.5, 3.40, 2.88, 34.7)],
  ladder: [m(7.5, 5.00, 4.14, 24.1), m(8.5, 8.00, 6.23, 16.1),
           m(3.5, 1.31, 1.32, 75.5)],
  ...over,
});

describe("how a line is written on X", () => {
  it("uses the plus form, not the handicap", () => {
    // The Telegram post says "Over 9.5"; this account's X posts say "5+". Both are its
    // own, for different channels, and each is written once.
    expect(plusOf(4.5)).toBe(5);
    expect(plusOf(8.5)).toBe(9);
  });

  it("agrees with the backend on a whole line", () => {
    // build_markets settles on int(line) + 1, so "over 5" is the 6+ bet. Math.ceil would
    // say 5 and quote the wrong bet.
    expect(plusOf(5)).toBe(6);
    expect(plusOf(null)).toBeNull();
  });
});

describe("the edge", () => {
  it("is computed from the price being printed, not copied", () => {
    // The board's ev was computed against the price it stored. A human editing the price
    // — the normal case, since the best quote is often at a book they do not hold —
    // would otherwise leave an EV describing a number no longer on screen.
    expect(evPercent(2.30, 47.5)).toBe(9.3);
    expect(evPercent(1.72, 61.6)).toBe(6);
    expect(evPercent(3.40, 34.7)).toBe(18);
    expect(evPercent(5.00, 24.1)).toBe(20.5);
  });

  it("reads prob as the PERCENTAGE it is on the wire", () => {
    // Used as a fraction this reports an edge about a hundred times too big, which on a
    // public post is unrecoverable.
    expect(evPercent(2.0, 50)).toBe(0);
    expect(evPercent(2.0, 0.5)).toBe(-99);
  });

  it("answers null rather than guessing", () => {
    expect(evPercent(null, 50)).toBeNull();
    expect(evPercent(2.0, null)).toBeNull();
  });
});

describe("one rung, exactly as it is posted", () => {
  it("matches the pasted format line for line", () => {
    expect(rungLines({ team: "Leganes", line: 4.5, price: 1.72, fair: 1.62, prob: 61.6 }))
      .toEqual(["🚩 5+ Leganes [1.72]", "📊 Model: 1.62 (62%) EV: +6.0%"]);
  });

  it("uses no pipe, unlike the Telegram format", () => {
    // telegramPick writes "Model price: 1.76 (57%) | EV: +11.0%". This is a different
    // post for a different channel and must not borrow that line.
    const [, stat] = rungLines({ team: "Leganes", line: 5.5, price: 2.30,
                                 fair: 2.11, prob: 47.5 });
    expect(stat).toBe("📊 Model: 2.11 (48%) EV: +9.3%");
    expect(stat).not.toContain("|");
    expect(stat).not.toContain("Model price");
  });

  it("rounds the probability to a whole number the way the pasted post does", () => {
    const pairs = [[61.6, "62%"], [47.5, "48%"], [34.7, "35%"],
                   [24.1, "24%"], [16.1, "16%"]];
    for (const [prob, want] of pairs) {
      expect(rungLines({ team: "X", line: 4.5, price: 2, fair: 2, prob })[1])
        .toContain(`(${want})`);
    }
  });

  it("prints the price to two places, as a price is written", () => {
    expect(rungLines({ team: "X", line: 4.5, price: 8, fair: 6.23, prob: 16.1 })[0])
      .toBe("🚩 5+ X [8.00]");
  });

  it("leaves no trailing space on either line", () => {
    for (const l of rungLines({ team: "Leganes", line: 4.5, price: 1.72,
                                fair: 1.62, prob: 61.6 })) {
      expect(l).toBe(l.trimEnd());
    }
  });

  it("signs a negative edge rather than hiding it", () => {
    expect(rungLines({ team: "X", line: 4.5, price: 1.3, fair: 1.5, prob: 66.7 })[1])
      .toContain("EV: -13.3%");
  });

  it("is nothing at all without a line or a price", () => {
    expect(rungLines({ team: "X", price: 2 })).toEqual([]);
    expect(rungLines({ team: "X", line: 4.5 })).toEqual([]);
    expect(rungLines({})).toEqual([]);
  });
});

describe("which side the ladder is about", () => {
  it("names the team the group belongs to", () => {
    expect(teamFor("home", "Leganes", "Burgos")).toBe("Leganes");
    expect(teamFor("away", "Leganes", "Burgos")).toBe("Burgos");
    expect(teamFor("total", "Leganes", "Burgos")).toBe("");
  });
});

describe("collecting the ladder", () => {
  const rungs = angleRungs(row());

  it("takes every rung of that side from best, alternatives and the full ladder", () => {
    expect(rungs.map((r) => r.plus)).toEqual([5, 6, 7, 8, 9]);
  });

  it("orders it shortest line first, because the ladder IS the argument", () => {
    // 5+ through 9+ in order shows the edge widening as the line lengthens. Sorting by
    // edge would put 9+ on top and turn an argument into a leaderboard.
    expect(rungs.map((r) => r.ev)).toEqual([6, 9.3, 18, 20.5, 28.8]);
    expect(rungs[0].plus).toBeLessThan(rungs[rungs.length - 1].plus);
  });

  it("drops the rungs that do not clear the floor", () => {
    // 3.5 at 1.31 against a fair 1.32 is a negative edge and not part of the claim.
    expect(rungs.find((r) => r.plus === 4)).toBeUndefined();
  });

  it("never lists one rung twice when it appears in two of the lists", () => {
    const dupe = row({ alternatives: [m(4.5, 1.72, 1.62, 61.6)],
                       ladder: [m(4.5, 1.72, 1.62, 61.6)] });
    expect(angleRungs(dupe).filter((r) => r.plus === 5)).toHaveLength(1);
  });

  it("stays on one side of the fixture", () => {
    const both = row({ ladder: [m(4.5, 3.0, 2.0, 50, { group: "away",
                                                       key: "away_over_4.5" })] });
    expect(angleRungs(both, { group: "home" }).every((r) => r.group === "home")).toBe(true);
    expect(angleRungs(both, { group: "away" }).map((r) => r.team)).toEqual(["Burgos"]);
  });

  it("counts the books behind each price without dropping anything", () => {
    // The longest rungs carry the biggest edges and are the ones most often quoted by one
    // book alone. The post keeps them; nothing downstream should have to guess which.
    expect(rungs.every((r) => r.books === 2)).toBe(true);
    const lone = angleRungs(row({ best: m(5.5, 2.30, 2.11, 47.5,
                                          { quotes: [{ book: "Betano", price: 2.30 }] }) }));
    expect(lone.find((r) => r.plus === 6).books).toBe(1);
  });

  it("comes back empty rather than throwing for a row with nothing on it", () => {
    expect(angleRungs({})).toEqual([]);
    expect(angleRungs()).toEqual([]);
  });
});

describe("the fixture link", () => {
  it("points at the page the claim can be checked on", () => {
    expect(fixtureUrl("https://thecornermodel.com", "lega1"))
      .toBe("thecornermodel.com/fixture/lega1");
    expect(fixtureUrl("thecornermodel.com/", "lega1"))
      .toBe("thecornermodel.com/fixture/lega1");
  });

  it("is empty rather than broken when it cannot be built", () => {
    expect(fixtureUrl("", "lega1")).toBe("");
    expect(fixtureUrl("thecornermodel.com", "")).toBe("");
  });
});

describe("the two tweets", () => {
  const t = angleThread(row(), { site: "thecornermodel.com" });

  it("opens with the game, in the account's own three lines", () => {
    expect(t.game).toContain("📅 Friday 13th November");
    expect(t.game).toContain("Segunda Division @ 7:30pm");
    expect(t.game).toContain("🏟️ Leganes v Burgos");
  });

  it("puts the fixture link on the first tweet", () => {
    expect(t.game).toContain("thecornermodel.com/fixture/lega1");
  });

  it("writes the ladder exactly as it was pasted", () => {
    expect(t.ladder).toBe(
      "🚩 5+ Leganes [1.72]\n📊 Model: 1.62 (62%) EV: +6.0%\n\n"
      + "🚩 6+ Leganes [2.30]\n📊 Model: 2.11 (48%) EV: +9.3%\n\n"
      + "🚩 7+ Leganes [3.40]\n📊 Model: 2.88 (35%) EV: +18.0%\n\n"
      + "🚩 8+ Leganes [5.00]\n📊 Model: 4.14 (24%) EV: +20.5%\n\n"
      + "🚩 9+ Leganes [8.00]\n📊 Model: 6.23 (16%) EV: +28.8%");
  });

  it("leaves the link off the reply, where the tweet above already carries it", () => {
    expect(t.ladder).not.toContain("thecornermodel.com");
    // ...and puts it on when the ladder goes out alone.
    expect(ladderPost({ rungs: t.rungs, url: t.url })).toContain("thecornermodel.com/fixture/lega1");
  });

  it("reports the top of the ladder and how thin it is", () => {
    expect(t.n).toBe(5);
    expect(t.bestEv).toBe(28.8);
    expect(t.topLine).toBe(9);
    expect(t.thinRungs).toBe(0);
  });

  it("counts a ladder built on single quotes, so it is visible before it goes out", () => {
    const lone = row({ best: m(5.5, 2.30, 2.11, 47.5,
                               { quotes: [{ book: "Betano", price: 2.30 }] }) });
    expect(angleThread(lone, { site: "s.com" }).thinRungs).toBe(1);
    expect(THIN_BOOKS).toBe(2);
  });

  it("is null for a fixture with no angle on that side", () => {
    expect(angleThread(row({ best: null, alternatives: [], ladder: [] }))).toBeNull();
    expect(angleThread({}, { group: "home" })).toBeNull();
  });

  it("defaults to a floor of zero — every positive edge is part of the claim", () => {
    expect(ANGLE_MIN_EV).toBe(0);
    expect(angleThread(row(), { minEv: 20 }).n).toBe(2);
  });

  it("can be capped at a plus-line, and stops where the evidence stops", () => {
    // WHY A CAP EXISTS. On the first live run the edge rose monotonically with the line
    // on all six threads — Plymouth +1.8% at 3+ to +126.2% at 10+. Six markets
    // disagreeing in the same direction by an amount that grows with the line is one
    // model property, not six bookmaker errors. 5+/6+ is +48.47u over 90 settled; 7+ has
    // 12 bets; past that, nothing.
    expect(ANGLE_MAX_PLUS).toBe(6);
    const capped = angleThread(row(), { maxPlus: 6 });
    expect(capped.rungs.map((r) => r.plus)).toEqual([5, 6]);
    expect(capped.topLine).toBe(6);
  });

  it("can be floored at a plus-line too", () => {
    expect(angleRungs(row(), { minPlus: 7 }).map((r) => r.plus)).toEqual([7, 8, 9]);
  });

  it("is null when the cap leaves nothing", () => {
    expect(angleThread(row(), { maxPlus: 2 })).toBeNull();
  });
});

describe("the channel block", () => {
  // THE SHAPE IS COPIED FROM A POST THAT WENT OUT, not invented here. Anything that
  // changes spacing or wording changes what lands in the channel, so it is pinned
  // literally rather than asserted piece by piece.
  it("is one block: header, link, then the rungs, no blank lines", () => {
    const out = telegramAngle(row(), { site: "thecornermodel.com", minEv: 3 });
    expect(out).toBe(
      [
        "📅 Friday 13th November",
        "🇪🇸 Segunda Division @ 7:30pm",
        "🏟️ Leganes v Burgos",
        "thecornermodel.com/fixture/lega1",
        "🚩 5+ Leganes [1.72]",
        "📊 Model: 1.62 (62%) EV: +6.0%",
        "🚩 6+ Leganes [2.30]",
        "📊 Model: 2.11 (48%) EV: +9.3%",
      ].join("\n"));
  });

  it("stops at 6+ without being asked", () => {
    // A tool run is somebody choosing a ladder; this is a button. The 7+ and 8+ rungs in
    // the fixture carry the biggest edges and are exactly what the cap exists for.
    const out = telegramAngle(row(), { site: "thecornermodel.com" });
    expect(out).not.toMatch(/🚩 [789]\+/);
    expect(out).toMatch(/🚩 6\+/);
  });

  it("keeps the blank line BETWEEN games and not inside one", () => {
    const two = telegramAngles([row(), row({ fixture_id: "lega2" })],
                               { site: "thecornermodel.com", minEv: 3 });
    const blocks = two.split("\n\n");
    expect(blocks).toHaveLength(2);
    blocks.forEach((b) => expect(b.split("\n").length).toBeGreaterThan(4));
  });

  it("is empty rather than a bare header when nothing clears the floor", () => {
    // A header and a link with no rungs under it reads as a pick with the pick missing.
    expect(telegramAngle(row(), { minEv: 999 })).toBe("");
    expect(telegramAngles([row()], { minEv: 999 })).toBe("");
  });
});

// --- the day's card ------------------------------------------------------------------
//
// One message carrying a whole day. The things worth asserting are the ones you cannot
// see by eye in a pasted block: that a game appears once, that a flagged price never
// leaves the building, and that the order is the order the day is played in.

const dayRow = ({ id = "f1", home = "Barnsley", away = "Sheff Wed",
                  date = "2026-11-21T15:00:00Z", ladder = [],
                  credibility = "credible" } = {}) => ({
  fixture_id: id, home_name: home, away_name: away, date,
  league_id: "eng-l1", league_name: "League One",
  best: { credibility }, alternatives: [], ladder,
});

const rung = (group, line, book, prob) => ({
  key: `${group}_over_${line - 0.5}`, group, line: line - 0.5,
  book_odds: book, prob, fair_odds: Number((100 / prob).toFixed(2)), quotes: [],
});

describe("telegramDay", () => {
  it("takes ONE side of a fixture, the better one", () => {
    // Both teams clear the floor. Posting both reads as two bets on one game, which the
    // ledger prices at -4.4% over 112u against +13.0% for one or two.
    const row = dayRow({ ladder: [rung("home", 6, 1.90, 65), rung("away", 5, 2.60, 50)] });
    const text = telegramDay([row], { site: "x.com" });
    const flags = (text.match(/🚩/g) || []).length;
    expect(flags).toBe(1);
    // home: 65% against a 52.6% break-even, +12.4 points. away: 50% against 38.5%, +11.5.
    // The away side has the bigger EV and still loses: the ranking is on margin.
    expect(text).toContain("Barnsley [");
    expect(text).not.toContain("Sheff Wed [");
  });

  it("never posts a price the server called implausible", () => {
    const broken = dayRow({ id: "f9", home: "AC Milan", away: "Frosinone",
                            credibility: "implausible",
                            ladder: [rung("away", 5, 2.55, 71)] });
    expect(telegramDay([broken], { site: "x.com" })).toBe("");
  });

  it("still posts a stretch or an outlier — those say go and check", () => {
    for (const band of ["stretch", "outlier"]) {
      const row = dayRow({ credibility: band, ladder: [rung("home", 6, 1.90, 65)] });
      expect(telegramDay([row], { site: "x.com" })).toContain("🚩");
    }
  });

  it("runs in kick-off order, not in the order the board sent them", () => {
    const late = dayRow({ id: "late", home: "Late", away: "Game",
                          date: "2026-11-21T20:00:00Z",
                          ladder: [rung("home", 6, 1.90, 65)] });
    const early = dayRow({ id: "early", home: "Early", away: "Game",
                           date: "2026-11-21T12:30:00Z",
                           ladder: [rung("home", 6, 1.90, 65)] });
    const text = telegramDay([late, early], { site: "x.com" });
    expect(text.indexOf("Early")).toBeLessThan(text.indexOf("Late"));
  });

  it("carries the heading once, above everything", () => {
    const rows = [dayRow({ id: "a", ladder: [rung("home", 6, 1.90, 65)] }),
                  dayRow({ id: "b", home: "Reading", away: "Bromley",
                           date: "2026-11-21T12:30:00Z",
                           ladder: [rung("home", 6, 1.90, 65)] })];
    const text = telegramDay(rows, { site: "x.com", heading: "📅 Saturday" });
    expect(text.startsWith("📅 Saturday\n\n")).toBe(true);
    // ONCE. Each block opens with postHeader, whose first line is the same date — nine
    // copies of "Saturday 21st November" in a post about nine games. The heading says it
    // once and the per-block date line comes off; the league, time and fixture stay.
    expect((text.match(/📅/g) || []).length).toBe(1);
    expect(text).toContain("League One");
    expect(text).toContain("🏟️");
  });

  it("is empty when nothing clears, rather than a bare heading", () => {
    // A heading with no bets under it is a post that says the day was blank when what
    // happened is that nothing was priced.
    const row = dayRow({ ladder: [rung("home", 6, 1.40, 65)] });   // 1.40 * 0.65 = -9%
    expect(telegramDay([row], { site: "x.com", heading: "📅 Saturday" })).toBe("");
  });

  it("honours a floor", () => {
    const row = dayRow({ ladder: [rung("home", 6, 1.85, 56)] });   // +3.6%
    expect(telegramDay([row], { site: "x.com", minEv: 0 })).toContain("🚩");
    expect(telegramDay([row], { site: "x.com" })).toBe("");         // the 5% default
  });

  it("posts one line, the shortest price at 1.80 or more, however big the rest", () => {
    // Maritimo on 28 December, whose whole ladder went out before this rule.
    const row = dayRow({ ladder: [rung("home", 6, 5.10, 29.7), rung("home", 3, 1.62, 76.7),
                                  rung("home", 5, 3.10, 43.8), rung("home", 4, 2.25, 60.3)] });
    const text = telegramDay([row], { site: "x.com" });
    expect(text.match(/🚩/g)).toHaveLength(1);
    expect(text).toContain("🚩 4+ Barnsley [2.25]");
  });

  it("does not climb the ladder when that line misses the floor", () => {
    const row = dayRow({ ladder: [rung("home", 5, 1.90, 50), rung("home", 6, 3.00, 45)] });
    expect(telegramDay([row], { site: "x.com" })).toBe("");
  });

  it("stops at 4.00, past which there is no safe line", () => {
    expect(telegramDay([dayRow({ ladder: [rung("home", 6, 4.50, 40)] })])).toBe("");
  });

  it("carries the best three games of a busy day", () => {
    const rows = [60, 64, 58, 66, 62].map((p, i) =>
      dayRow({ id: `g${i}`, home: `Home${p}`, ladder: [rung("home", 5, 2.00, p)] }));
    expect(dayPicks(rows).map((x) => x.rung.prob)).toEqual([66, 64, 62]);
    expect(telegramDay(rows).match(/🏟️/g)).toHaveLength(3);
  });
});

describe("dayHeading", () => {
  it("is the channel's own date line", () => {
    expect(dayHeading("2026-11-21T15:00:00Z")).toBe("📅 Saturday 21st November");
  });
  it("is empty rather than a stray emoji when there is no date", () => {
    expect(dayHeading("")).toBe("");
    expect(dayHeading(undefined)).toBe("");
  });
});

// --- unders --------------------------------------------------------------------------
//
// Added on 22 December, when every EV+ line on the board was an under and Copy the day
// had nothing to copy. The channel writes them "under 3 Felgueiras": fewer than three.

const under = (group, line, book, prob) => ({
  key: `${group}_under_${line}`, group: `${group}_under`, line,
  book_odds: book, prob, fair_odds: Number((100 / prob).toFixed(2)), quotes: [],
});

describe("unders on the copy post", () => {
  it("writes an under in the channel's wording, line rounded up", () => {
    const [r] = angleRungs(dayRow({ ladder: [under("away", 2.5, 4.21, 31)] }),
                           { group: "away_under" });
    expect(rungLines(r)[0]).toBe("🚩 under 3 Sheff Wed [4.21]");
  });

  it("puts the shortest price first, which is the HIGHEST under line", () => {
    const rs = angleRungs(dayRow({ ladder: [under("away", 2.5, 4.21, 31),
                                            under("away", 4.5, 1.65, 66)] }),
                          { group: "away_under" });
    expect(rs.map((r) => r.line)).toEqual([4.5, 2.5]);
  });

  it("is not cut off by the 6+ cap that applies to overs", () => {
    const rs = angleRungs(dayRow({ ladder: [under("home", 7.5, 1.95, 57)] }),
                          { group: "home_under", maxPlus: ANGLE_MAX_PLUS });
    expect(rs).toHaveLength(1);
  });

  it("fills a day where the only value is on unders", () => {
    const text = telegramDay([dayRow({ ladder: [under("away", 3.5, 2.37, 49)] })],
                             { site: "x.com" });
    expect(text).toContain("🚩 under 4 Sheff Wed [2.37]");
  });

  it("still takes one side per game, the better one", () => {
    const text = telegramDay([dayRow({ ladder: [rung("home", 6, 1.90, 65),
                                                under("away", 3.5, 2.37, 49)] })],
                             { site: "x.com" });
    expect(text).toContain("6+ Barnsley");
    expect(text).not.toContain("under 4");
  });

  it("names the team for an under group", () => {
    expect(teamFor("home_under", "Leganes", "Burgos")).toBe("Leganes");
    expect(teamFor("away_under", "Leganes", "Burgos")).toBe("Burgos");
  });
});

// --- match totals ----------------------------------------------------------------------

const total = (line, book, prob, dir = "over") => ({
  key: `total_${dir}_${line}`, group: dir === "under" ? "total_under" : "total", line,
  book_odds: book, prob, fair_odds: Number((100 / prob).toFixed(2)), quotes: [],
});

describe("match totals on the copy post", () => {
  it("writes an over as \"11+ Match total\", past the 6+ team cap", () => {
    const [r] = angleRungs(dayRow({ ladder: [total(10.5, 1.67, 81)] }),
                           { group: "total", maxPlus: ANGLE_MAX_PLUS });
    expect(rungLines(r)[0]).toBe("🚩 11+ Match total [1.67]");
  });

  it("writes an under as \"under 10 Match total\"", () => {
    const [r] = angleRungs(dayRow({ ladder: [total(9.5, 2.0, 67, "under")] }),
                           { group: "total_under" });
    expect(rungLines(r)[0]).toBe("🚩 under 10 Match total [2.00]");
  });

  it("never takes a slot on the day's card", () => {
    const both = dayRow({ ladder: [total(10.5, 1.95, 81), total(12.5, 1.95, 81, "under"),
                                   rung("home", 6, 1.90, 65)] });
    const text = telegramDay([both], { site: "x.com" });
    expect(text).toContain("6+ Barnsley");
    expect(text).not.toContain("Match total");
    expect(telegramDay([dayRow({ ladder: [total(10.5, 1.95, 81)] })])).toBe("");
  });
});
