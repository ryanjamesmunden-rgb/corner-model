import {
  cornerRows,
  fixtureDays,
  leagueAverage,
  leagueHeadline,
  leagueHref,
} from "./leaguePage";

describe("leagueHref", () => {
  it("links a real id", () => {
    expect(leagueHref("eng-pl")).toBe("/league/eng-pl");
  });

  it("returns null for anything that is not an id, so the name stays plain text", () => {
    expect(leagueHref("")).toBeNull();
    expect(leagueHref("   ")).toBeNull();
    expect(leagueHref(null)).toBeNull();
    expect(leagueHref(undefined)).toBeNull();
    expect(leagueHref(42)).toBeNull();
  });

  it("encodes an id so a stray character cannot break the route", () => {
    expect(leagueHref("a b/c")).toBe("/league/a%20b%2Fc");
  });
});

describe("leagueHeadline", () => {
  it("reads as one line", () => {
    expect(leagueHeadline({
      country: "Netherlands", tier: 2, season: 2026, avg_corners: 5.32,
    })).toBe("Netherlands · Tier 2 · 2026 season · 5.3 corners a side");
  });

  it("says a side, because the stored figure is per team and not per match", () => {
    expect(leagueHeadline({ avg_corners: 4.7 })).toContain("corners a side");
  });

  it("gives a cup no tier and labels it", () => {
    // Tier is a level within one country; a competition whose entrants come from twenty
    // of them has none, and the backend sends none.
    const out = leagueHeadline({ country: "Europe", is_cup: true, avg_corners: 5.1 });
    expect(out).toContain("Cup");
    expect(out).not.toContain("Tier");
  });

  it("drops an average the sync has not written rather than printing a dash", () => {
    expect(leagueHeadline({ country: "Norway", season: 2026 }))
      .toBe("Norway · 2026 season");
    expect(leagueHeadline({ country: "Norway", avg_corners: null }))
      .toBe("Norway");
  });

  it("gives an unsynced competition its country alone, not null", () => {
    expect(leagueHeadline({ country: "Greece" })).toBe("Greece");
  });

  it("returns null only when there is genuinely nothing to say", () => {
    expect(leagueHeadline({})).toBeNull();
    expect(leagueHeadline(null)).toBeNull();
  });

  it("ignores a zero or negative tier instead of printing Tier 0", () => {
    expect(leagueHeadline({ country: "X", tier: 0 })).toBe("X");
    expect(leagueHeadline({ country: "X", tier: -1 })).toBe("X");
  });
});

const team = (name, over = {}) => ({
  team_id: name.toLowerCase(),
  name,
  played: 10,
  for_avg: 5,
  against_avg: 4,
  total_avg: 9,
  home: { played: 5, for_avg: 6, against_avg: 3, total_avg: 9 },
  away: { played: 5, for_avg: 4, against_avg: 5, total_avg: 9 },
  ...over,
});

describe("cornerRows", () => {
  it("ranks on corners won, most first", () => {
    const rows = cornerRows({ teams: [
      team("Low", { for_avg: 3 }),
      team("High", { for_avg: 8 }),
      team("Mid", { for_avg: 5 }),
    ] });
    expect(rows.map((r) => r.name)).toEqual(["High", "Mid", "Low"]);
  });

  it("breaks a tie on the name, so two sides cannot swap between renders", () => {
    const rows = cornerRows({ teams: [team("Zeta"), team("Alpha")] });
    expect(rows.map((r) => r.name)).toEqual(["Alpha", "Zeta"]);
  });

  it("re-sorts for a venue rather than trusting the payload's overall order", () => {
    // THE BUG THIS CATCHES. The backend ranks on the overall average, so switching to
    // "home" while keeping that order shows a table whose numbers descend out of order.
    const rows = cornerRows({ teams: [
      team("A", { for_avg: 9, home: { played: 5, for_avg: 2, against_avg: 1, total_avg: 3 } }),
      team("B", { for_avg: 1, home: { played: 5, for_avg: 7, against_avg: 1, total_avg: 8 } }),
    ] }, "home");
    expect(rows.map((r) => r.name)).toEqual(["B", "A"]);
    expect(rows[0].forAvg).toBe(7);
  });

  it("drops a side with no games, so a fresh league is not twenty rows of dashes", () => {
    const rows = cornerRows({ teams: [
      team("Played"),
      team("Fresh", { played: 0, for_avg: 0, against_avg: 0, total_avg: 0 }),
    ] });
    expect(rows.map((r) => r.name)).toEqual(["Played"]);
  });

  it("drops a side with no games at the chosen venue", () => {
    const rows = cornerRows({ teams: [
      team("Away only", { home: { played: 0, for_avg: 0, against_avg: 0, total_avg: 0 } }),
    ] }, "home");
    expect(rows).toEqual([]);
  });

  it("carries conceded and total through, not just corners won", () => {
    const [row] = cornerRows({ teams: [team("One")] });
    expect(row.againstAvg).toBe(4);
    expect(row.totalAvg).toBe(9);
    expect(row.played).toBe(10);
    expect(row.teamId).toBe("one");
  });

  it("keeps a row whose team id is missing, with a null id so the name stays text", () => {
    const rows = cornerRows({ teams: [team("No id", { team_id: undefined })] });
    expect(rows[0].teamId).toBeNull();
    expect(rows[0].key).toBe("No id");
  });

  it("is an empty list for an empty payload, not a throw", () => {
    expect(cornerRows({})).toEqual([]);
    expect(cornerRows(null)).toEqual([]);
    expect(cornerRows({ teams: [] })).toEqual([]);
  });
});

describe("leagueAverage", () => {
  it("prefers the league's own stated average", () => {
    const rows = cornerRows({ teams: [team("A", { for_avg: 9 })] });
    expect(leagueAverage({ avg_corners: 4.7 }, rows)).toBe(4.7);
  });

  it("falls back to the mean of the rows on screen when the sync wrote none", () => {
    const rows = cornerRows({ teams: [
      team("A", { for_avg: 4 }), team("B", { for_avg: 6 }),
    ] });
    expect(leagueAverage({}, rows)).toBe(5);
  });

  it("returns null when there is neither an average nor a row", () => {
    expect(leagueAverage({}, [])).toBeNull();
    expect(leagueAverage(null, null)).toBeNull();
  });

  it("treats a stored zero as absent, since no league averages no corners", () => {
    const rows = cornerRows({ teams: [team("A", { for_avg: 6 })] });
    expect(leagueAverage({ avg_corners: 0 }, rows)).toBe(6);
  });
});

const fx = (id, date) => ({ fixture_id: id, date, home_name: "A", away_name: "B" });

describe("fixtureDays", () => {
  it("groups a day's fixtures together and keeps the days in order", () => {
    const days = fixtureDays({ fixtures: [
      fx("a", "2026-12-19T15:00:00+00:00"),
      fx("b", "2026-12-19T17:30:00+00:00"),
      fx("c", "2026-12-20T14:00:00+00:00"),
    ] });
    expect(days).toHaveLength(2);
    expect(days[0].fixtures.map((f) => f.fixture_id)).toEqual(["a", "b"]);
    expect(days[1].fixtures.map((f) => f.fixture_id)).toEqual(["c"]);
  });

  it("groups on the local date, so the header matches the time printed beside it", () => {
    // Two kick-offs an hour apart either side of local midnight belong to different days
    // however the UTC date falls, and the component renders both from the same Date.
    const days = fixtureDays({ fixtures: [
      fx("late", "2026-12-19T23:30:00+00:00"),
      fx("early", "2026-12-20T00:30:00+00:00"),
    ] });
    const local = (iso) => {
      const d = new Date(iso);
      return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
    };
    const expected = new Set([local("2026-12-19T23:30:00+00:00"),
                              local("2026-12-20T00:30:00+00:00")]);
    expect(days.map((d) => d.key).sort()).toEqual([...expected].sort());
  });

  it("drops a fixture whose date will not parse rather than opening a blank day", () => {
    const days = fixtureDays({ fixtures: [
      fx("junk", "not a date"), fx("none", null), fx("ok", "2026-12-19T15:00:00+00:00"),
    ] });
    expect(days).toHaveLength(1);
    expect(days[0].fixtures.map((f) => f.fixture_id)).toEqual(["ok"]);
  });

  it("is an empty list for a competition with nothing scheduled", () => {
    expect(fixtureDays({ fixtures: [] })).toEqual([]);
    expect(fixtureDays({})).toEqual([]);
    expect(fixtureDays(null)).toEqual([]);
  });
});
