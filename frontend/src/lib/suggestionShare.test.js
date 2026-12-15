import { kickLabel, shareRow, suggestionThread } from "./suggestionShare";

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
