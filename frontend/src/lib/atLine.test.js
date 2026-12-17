import { quoteAt, recordPrice, resultOf, whyOf, gamesAtLine, tallyAt } from "./atLine";

const mkt = (o = {}) => ({ group: "home", line: 4.5, label: "Over 4.5", book_odds: 2.0,
                           book_name: "Bet365", prob: 55, fair_odds: 1.82, ev: 10, ...o });
const game = (o = {}) => ({ date: "2026-12-01", opponent: "Barrow", home: true, won: 7,
                            conceded: 3, total: 10, gf: 2, ga: 0, ...o });

describe("quoteAt", () => {
  it("matches the N+ the page shows against the half line the feed stores", () => {
    // The whole bug this function exists to avoid: every rung is `4.5` underneath and
    // `5+` on screen, so looking for 5 finds nothing on a line a book is quoting.
    expect(quoteAt([mkt()], "home", 5)).toMatchObject({ price: 2.0, book: "Bet365" });
    expect(quoteAt([mkt()], "home", 4)).toBeNull();
  });

  it("stays inside its own group", () => {
    expect(quoteAt([mkt({ group: "away" })], "home", 5)).toBeNull();
    expect(quoteAt([mkt({ group: "total" })], "total", 5)).not.toBeNull();
  });

  it("never returns an under as if it were the over", () => {
    // Unders arrive as `home_under`, and one answering a request for `home` would print
    // the price of the opposite bet beside the over's probability.
    expect(quoteAt([mkt({ group: "home_under", label: "Under 4.5" })], "home", 5)).toBeNull();
  });

  it("flags a hand-typed price, and only when no book is named", () => {
    expect(quoteAt([mkt({ book_name: null, typed: true })], "home", 5).typed).toBe(true);
    expect(quoteAt([mkt({ typed: true })], "home", 5).typed).toBe(false);
  });

  it("reports an unpriced rung as null rather than guessing one", () => {
    expect(quoteAt([], "home", 5)).toBeNull();
    expect(quoteAt(null, "home", 5)).toBeNull();
    expect(quoteAt([mkt()], null, 5)).toBeNull();
    expect(quoteAt([mkt()], "home", null)).toBeNull();
  });

  it("survives a row with no line on it", () => {
    expect(quoteAt([{ group: "home" }, mkt()], "home", 5)).toMatchObject({ price: 2.0 });
  });
});

describe("recordPrice", () => {
  it("turns a hit rate into odds", () => {
    expect(recordPrice(6, 10)).toBeCloseTo(1.667, 2);
    expect(recordPrice(1, 4)).toBe(4);
  });

  it("refuses a clean sweep rather than printing 1.00", () => {
    // 4 from 4 is a sample that has not met a loss yet, not a price.
    expect(recordPrice(4, 4)).toBeNull();
    expect(recordPrice(10, 10)).toBeNull();
  });

  it("refuses nothing-from-n, and anything malformed", () => {
    expect(recordPrice(0, 10)).toBeNull();
    expect(recordPrice(3, 0)).toBeNull();
    expect(recordPrice(null, 10)).toBeNull();
    expect(recordPrice(3, undefined)).toBeNull();
  });
});

describe("resultOf", () => {
  it("reads the score", () => {
    expect(resultOf(game({ gf: 2, ga: 0 }))).toBe("W");
    expect(resultOf(game({ gf: 0, ga: 1 }))).toBe("L");
    expect(resultOf(game({ gf: 1, ga: 1 }))).toBe("D");
  });

  it("is null where the score is not on file, not a draw", () => {
    expect(resultOf(game({ gf: null, ga: null }))).toBeNull();
    expect(resultOf(game({ ga: undefined }))).toBeNull();
    expect(resultOf(null)).toBeNull();
  });
});

describe("whyOf", () => {
  it("gives the score and the state in one line", () => {
    expect(whyOf(game({ gf: 2, ga: 0, minutes_trailing: 0 })))
      .toBe("W 2-0 · never behind");
  });

  it("names a half-time deficit before guessing from minutes", () => {
    expect(whyOf(game({ gf: 1, ga: 2, ht_state: "trailing", minutes_trailing: 70 })))
      .toBe("L 1-2 · behind at half-time");
  });

  it("calls a long spell behind chasing, with the minutes", () => {
    expect(whyOf(game({ gf: 1, ga: 1, minutes_trailing: 44 })))
      .toBe("D 1-1 · chasing 44 min");
  });

  it("says nothing about state when the minutes are missing", () => {
    // Absent is not zero: a game with no timing on file must not read "never behind".
    expect(whyOf(game({ gf: 2, ga: 1, minutes_trailing: null }))).toBe("W 2-1");
  });

  it("is null for a row with nothing on it", () => {
    expect(whyOf({})).toBeNull();
    expect(whyOf(null)).toBeNull();
  });
});

describe("gamesAtLine", () => {
  const pick = (g) => g.won;

  it("marks each game against the line and names the opponent", () => {
    const rows = gamesAtLine(
      [game({ won: 7, opponent: "Barrow" }), game({ won: 3, opponent: "Swindon", home: false })],
      pick, 5);
    expect(rows).toHaveLength(2);
    expect(rows.find((r) => r.opponent === "Barrow"))
      .toMatchObject({ value: 7, hit: true, home: true });
    expect(rows.find((r) => r.opponent === "Swindon"))
      .toMatchObject({ value: 3, hit: false, home: false });
  });

  it("comes back oldest first, the direction every chart here draws", () => {
    // The rows arrive newest first. A tile strip in that order under a chart drawn the
    // other way puts the leftmost bar beside the rightmost name.
    const rows = gamesAtLine(
      [game({ opponent: "newest" }), game({ opponent: "middle" }), game({ opponent: "oldest" })],
      pick, 5);
    expect(rows.map((r) => r.opponent)).toEqual(["oldest", "middle", "newest"]);
  });

  it("treats the line as 'or more', the way the charts draw it", () => {
    expect(gamesAtLine([game({ won: 5 })], pick, 5)[0].hit).toBe(true);
  });

  it("drops a game the provider did not cover rather than counting it as a miss", () => {
    const rows = gamesAtLine([game({ won: null }), game({ won: 6 })], pick, 5);
    expect(rows).toHaveLength(1);
    expect(rows[0].value).toBe(6);
  });

  it("carries the prior-season flag through, so a stale game can be marked", () => {
    expect(gamesAtLine([game({ prior: true })], pick, 5)[0].prior).toBe(true);
  });

  it("serves whichever subject asked, not just corners won", () => {
    const rows = gamesAtLine([game({ won: 2, total: 11 })], (g) => g.total, 10);
    expect(rows[0]).toMatchObject({ value: 11, hit: true });
  });

  it("gives every row a distinct key, including rows with no date", () => {
    const rows = gamesAtLine([game({ date: null }), game({ date: null })], pick, 5);
    expect(new Set(rows.map((r) => r.key)).size).toBe(2);
  });

  it("is empty rather than throwing on bad input", () => {
    expect(gamesAtLine(null, pick, 5)).toEqual([]);
    expect(gamesAtLine([game()], null, 5)).toEqual([]);
    expect(gamesAtLine([game()], pick, null)).toEqual([]);
  });
});

describe("tallyAt", () => {
  it("counts the hits and their share", () => {
    const rows = gamesAtLine([game({ won: 7 }), game({ won: 6 }), game({ won: 2 })],
                             (g) => g.won, 5);
    expect(tallyAt(rows)).toEqual({ hits: 2, n: 3, pct: (2 / 3) * 100 });
  });

  it("has no percentage to report over no games", () => {
    expect(tallyAt([])).toEqual({ hits: 0, n: 0, pct: null });
    expect(tallyAt(null)).toEqual({ hits: 0, n: 0, pct: null });
  });
});
