import { kickLabel, shareRow, suggestionThread, shareGames, byResult } from "./suggestionShare";

// A scored pick, as lib/suggestion's `ladderOf` hands one over.
const pick = (over = {}) => ({
  market: { key: "home_over_4.5", label: "5+", line: 4.5, book_odds: 1.53,
            book_name: "Sky Bet", typed: false, fair_odds: 1.3, prob: 77,
            ...(over.market || {}) },
  price: 1.53, ev: 17.7, be: 65.4, weak: 77.8, margin: 12.4, run: 3,
  tier: "value", suggestable: true,
  ...over,
});

describe("shareRow", () => {
  it("carries the record and the margin, not only the EV", () => {
    const r = shareRow("Home side", pick());
    // THE POINT OF THE TEST. A clip that keeps the EV and drops the record is the exact
    // thing the record floor was added to stop, and a clip is read by people who cannot
    // see the page it came from.
    expect(r.ev).toBe(17.7);
    expect(r.weak).toBe(77.8);
    expect(r.margin).toBe(12.4);
    expect(r.be).toBe(65.4);
    expect(r.fair).toBe(1.3);
    expect(r.prob).toBe(77);
  });

  it("flags a typed price, which has no bookmaker to name", () => {
    const r = shareRow("Home side", pick({
      market: { key: "k", label: "5+", book_odds: 1.53, book_name: null, typed: true },
    }));
    expect(r.book).toBeNull();
    expect(r.typed).toBe(true);
  });

  it("does not call a price typed when a bookmaker named it", () => {
    expect(shareRow("Home side", pick()).typed).toBe(false);
  });

  it("marks a rung the panel would not suggest as not ok", () => {
    const r = shareRow("Home side", pick({ suggestable: false, weak: 22, margin: -14 }));
    expect(r.ok).toBe(false);
  });

  it("is null for a pick with no market", () => {
    expect(shareRow("Home side", { price: 2 })).toBeNull();
    expect(shareRow("Home side", null)).toBeNull();
  });
});

describe("suggestionThread", () => {
  const fixture = { home_name: "Barnsley", away_name: "Milton Keynes Dons",
                    league_name: "League One", league_id: "eng-l1",
                    date: "2026-12-15T19:45:00+00:00" };

  it("names the fixture and keeps the rows in the order given", () => {
    const t = suggestionThread(fixture, [
      { row: { label: "Match total" }, pick: pick({ market: { key: "t", label: "10+" } }) },
      { row: { label: "Home side" }, pick: pick() },
    ]);
    expect(t.match).toBe("Barnsley v Milton Keynes Dons");
    expect(t.league).toBe("League One");
    expect(t.leagueId).toBe("eng-l1");
    expect(t.rows.map((r) => r.group)).toEqual(["Match total", "Home side"]);
  });

  it("is null when nothing is priced, so the share button can hide", () => {
    expect(suggestionThread(fixture, [])).toBeNull();
    expect(suggestionThread(fixture, [{ row: { label: "x" }, pick: null }])).toBeNull();
  });

  it("leads with the best row ON THE CLIP, by margin", () => {
    const t = suggestionThread(fixture, [
      { row: { label: "Match total" }, pick: pick({ market: { key: "t", label: "10+" }, margin: 4 }) },
      { row: { label: "Home side" }, pick: pick({ margin: 19 }) },
    ]);
    expect(t.lead.group).toBe("Home side");
  });

  it("never leads with a row the floors refuse, however big its margin", () => {
    // A reader can drag onto a refused line and share it. The clip may show it; it may
    // not headline with it, because the headline is the nearest thing to an endorsement.
    const t = suggestionThread(fixture, [
      { row: { label: "Away side" }, pick: pick({ suggestable: false, margin: 40 }) },
      { row: { label: "Home side" }, pick: pick({ margin: 6 }) },
    ]);
    expect(t.lead.group).toBe("Home side");
  });

  it("has no lead at all when every shown row is refused", () => {
    const t = suggestionThread(fixture, [
      { row: { label: "Away side" }, pick: pick({ suggestable: false, margin: 40 }) },
    ]);
    expect(t.rows).toHaveLength(1);
    expect(t.lead).toBeNull();
  });

  it("survives a fixture with no kickoff rather than printing Invalid Date", () => {
    const t = suggestionThread({ home_name: "A", away_name: "B" },
                               [{ row: { label: "Home side" }, pick: pick() }]);
    expect(t.day).toBeNull();
    expect(t.time).toBeNull();
  });
});

describe("kickLabel", () => {
  it("is null for nothing and for nonsense", () => {
    expect(kickLabel(null)).toBeNull();
    expect(kickLabel("not a date")).toBeNull();
  });

  it("gives a day and a time for a real kickoff", () => {
    const k = kickLabel("2026-12-15T19:45:00+00:00");
    expect(k.day).toEqual(expect.any(String));
    expect(k.time).toMatch(/\d/);
  });
});

describe("shareGames", () => {
  const g = (v, opponent, gf, ga, home = true) => ({ v, opponent, gf, ga, home });

  it("grades each game at ceil(line), the same rule the percentage uses", () => {
    // A strip that disagreed with the percentage above it is worse than no strip.
    const out = shareGames([g(6, "Wigan", 2, 1), g(5, "Bolton", 0, 0)], 5.5);
    expect(out.map((r) => r.hit)).toEqual([true, false]);
  });

  it("keeps the count so a near miss reads as a near miss", () => {
    const out = shareGames([g(5, "Wigan", 1, 0)], 5.5);
    expect(out[0]).toMatchObject({ v: 5, hit: false, opponent: "Wigan" });
  });

  it("derives W/D/L from the listed side's goals", () => {
    const out = shareGames([g(7, "A", 2, 1), g(7, "B", 1, 1), g(7, "C", 0, 2)], 5.5);
    expect(out.map((r) => r.result)).toEqual(["W", "D", "L"]);
  });

  it("leaves the result null when goals are not on record, never guessing", () => {
    const out = shareGames([{ v: 7, opponent: "A", gf: null, ga: null }], 5.5);
    expect(out[0].result).toBeNull();
    expect(out[0].hit).toBe(true);
  });

  it("caps at ten and keeps the most recent", () => {
    const many = Array.from({ length: 20 }, (_, i) => g(i, `T${i}`, 1, 0));
    const out = shareGames(many, 0.5);
    expect(out).toHaveLength(10);
    expect(out[0].opponent).toBe("T0");
  });

  it("is empty for a line that is not a number", () => {
    expect(shareGames([g(7, "A", 1, 0)], null)).toEqual([]);
    expect(shareGames(null, 5.5)).toEqual([]);
  });

  it("marks home and away so a strip can say v or at", () => {
    const out = shareGames([g(7, "A", 1, 0, false)], 5.5);
    expect(out[0].home).toBe(false);
  });
});

describe("byResult", () => {
  const row = (hit, result) => ({ hit, result });

  it("splits hits by result, which is the chasing question", () => {
    const out = byResult([row(true, "W"), row(false, "W"), row(true, "L"), row(true, "D")]);
    expect(out.W).toEqual({ hit: 1, n: 2 });
    expect(out.L).toEqual({ hit: 1, n: 1 });
    expect(out.D).toEqual({ hit: 1, n: 1 });
  });

  it("ignores games with no result rather than filing them as draws", () => {
    const out = byResult([row(true, null), row(true, "W")]);
    expect(out.D).toEqual({ hit: 0, n: 0 });
    expect(out.W).toEqual({ hit: 1, n: 1 });
  });

  it("ignores an ungraded game", () => {
    expect(byResult([row(null, "W")]).W).toEqual({ hit: 0, n: 0 });
  });
});
