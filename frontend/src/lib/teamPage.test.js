import { teamHeadline, venueRows, teamHref } from "./teamPage";

describe("teamHref", () => {
  it("builds the team route from an id", () => {
    expect(teamHref("nor-el-331")).toBe("/team/nor-el-331");
  });

  it("returns null for a missing or blank id, so the name stays plain text", () => {
    // Older fixture documents carry no team id. A dead link is worse than text.
    expect(teamHref(null)).toBeNull();
    expect(teamHref(undefined)).toBeNull();
    expect(teamHref("")).toBeNull();
    expect(teamHref("   ")).toBeNull();
  });

  it("returns null for a non-string id rather than coercing it", () => {
    expect(teamHref(42)).toBeNull();
    expect(teamHref({})).toBeNull();
  });

  it("escapes an id that would otherwise break the route", () => {
    expect(teamHref("a/b")).toBe("/team/a%2Fb");
  });
});

const split = (played, forAvg, againstAvg) => ({
  played, for_avg: forAvg, against_avg: againstAvg,
  total_avg: forAvg + againstAvg,
});

const data = (over) => ({
  name: "Brann",
  league_avg_corners: 4.7,
  splits: {
    home: { 3: split(3, 9, 3), 5: split(5, 8.6, 3.2), 10: split(10, 7.6, 3.4), 0: split(14, 7.1, 3.6) },
    away: { 3: split(3, 4, 6), 5: split(5, 4.4, 5.8), 10: split(10, 5.1, 5.6), 0: split(13, 5.0, 5.5) },
    overall: { 3: split(3, 6.5, 4.5), 5: split(5, 6.5, 4.5), 10: split(10, 6.35, 4.5), 0: split(27, 6.1, 4.5) },
  },
  ...over,
});

describe("teamHeadline", () => {
  it("names both venues, the sample and the league yardstick", () => {
    const h = teamHeadline(data());
    expect(h).toContain("7.6 corners at home");
    expect(h).toContain("5.1 away");
    expect(h).toContain("20 games");
    expect(h).toContain("league averages 4.7");
  });

  it("reads from the ten-game window, not the three", () => {
    // The boards use ten. A headline quoting the last three would disagree with every
    // record on the site and look like a different team.
    expect(teamHeadline(data())).not.toContain("9.0 corners at home");
  });

  it("falls back to every game when a venue has fewer than ten", () => {
    const d = data();
    d.splits.home["10"] = split(0, 0, 0);
    d.splits.home["0"] = split(4, 6.25, 2.5);
    const h = teamHeadline(d);
    expect(h).toContain("6.3 corners at home");
    expect(h).toContain("14 games");   // 4 home + 10 away
  });

  it("omits the yardstick when the league has no average on file", () => {
    // avg_corners is written at sync time and a league that has not synced since the
    // field was added has none. Absent beats invented.
    const h = teamHeadline(data({ league_avg_corners: null }));
    expect(h).toContain("7.6 corners at home");
    expect(h).not.toContain("league averages");
  });

  it("returns null when no venue has a played game", () => {
    const h = teamHeadline({
      name: "Nobody",
      splits: { home: { 10: split(0, 0, 0), 0: split(0, 0, 0) },
                away: { 10: split(0, 0, 0), 0: split(0, 0, 0) } },
    });
    expect(h).toBeNull();
  });

  it("survives a payload with no splits at all", () => {
    expect(teamHeadline({ name: "X" })).toBeNull();
    expect(teamHeadline(null)).toBeNull();
  });

  it("says just one venue when the other is empty", () => {
    const d = data();
    d.splits.away = { 10: split(0, 0, 0), 0: split(0, 0, 0) };
    const h = teamHeadline(d);
    expect(h).toContain("7.6 corners at home");
    expect(h).not.toContain("away");
    expect(h).toContain("10 games");
  });
});

describe("venueRows", () => {
  it("gives won and conceded for each venue with the sample", () => {
    const rows = venueRows(data());
    expect(rows.map((r) => r.key)).toEqual([
      "home-for", "home-against", "away-for", "away-against",
    ]);
    expect(rows[0]).toMatchObject({ label: "Home won", value: "7.6", sub: "10 games" });
    expect(rows[1]).toMatchObject({ label: "Home conceded", value: "3.4" });
    expect(rows[3]).toMatchObject({ label: "Away conceded", value: "5.6" });
  });

  it("marks an empty venue rather than printing a zero", () => {
    // 0.0 corners conceded away is a claim; "no games" is the truth.
    const d = data();
    d.splits.away = { 10: split(0, 0, 0), 0: split(0, 0, 0) };
    const rows = venueRows(d);
    expect(rows[2]).toMatchObject({ value: null, sub: "no games" });
  });

  it("always returns four rows so the grid does not reflow", () => {
    expect(venueRows({}).length).toBe(4);
    expect(venueRows(null).length).toBe(4);
  });

  it("singularises a one-game sample", () => {
    const d = data();
    d.splits.home["10"] = split(1, 5, 2);
    expect(venueRows(d)[0].sub).toBe("1 game");
  });
});
