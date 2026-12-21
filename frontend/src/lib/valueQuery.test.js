import { dayOptions, boardParams, dayOf, londonDay, ALL_UPCOMING_DAYS } from "./valueQuery";

// The control that decides WHICH DAY the channel card is about. Getting it wrong does not
// break anything on screen — it posts the wrong games under the right heading.

describe("londonDay", () => {
  it("files a late kick-off under the London day, not the UTC one", () => {
    // 23:30 UTC on 21 June is 00:30 on the 22nd in London. The first ten characters of
    // the timestamp say the 21st; the day the game belongs to is the 22nd.
    expect(londonDay(new Date("2026-06-21T23:30:00Z"))).toBe("2026-06-22");
    // And in winter, when London is UTC, the two agree.
    expect(londonDay(new Date("2026-11-21T23:30:00Z"))).toBe("2026-11-21");
  });
});

describe("dayOptions", () => {
  const now = new Date("2026-11-19T10:00:00Z");   // a Thursday

  it("opens on all upcoming and names the next seven days", () => {
    const o = dayOptions(now);
    expect(o[0]).toEqual({ v: "all", l: "All upcoming" });
    expect(o[1].l).toBe("Today");
    expect(o[2].l).toBe("Tomorrow");
    expect(o.at(-1)).toEqual({ v: "w:7", l: "Next 7 days" });
    expect(o).toHaveLength(9);
  });

  it("carries the real dates, so Today is today", () => {
    const o = dayOptions(now);
    expect(o[1].v).toBe("d:2026-11-19");
    expect(o[2].v).toBe("d:2026-11-20");
    expect(o[3].v).toBe("d:2026-11-21");
  });

  it("names the days past tomorrow rather than counting them", () => {
    // "Sat 21 Nov" is readable next to a fixture list; "in 2 days" is not.
    expect(dayOptions(now)[3].l).toMatch(/Sat/);
    expect(dayOptions(now)[4].l).toMatch(/Sun/);
  });
});

describe("boardParams", () => {
  it("sends a day for a day", () => {
    expect(boardParams("d:2026-11-21", "5"))
      .toEqual({ day: "2026-11-21", min_ev: 5, limit: 40 });
  });

  it("sends a horizon for a range", () => {
    expect(boardParams("w:7", "0")).toEqual({ within_days: 7, min_ev: 0, limit: 40 });
  });

  it("asks for the whole board on all upcoming, not a silent seven days", () => {
    // THIS TEST USED TO ASSERT THE BUG. It required `within_days` to be absent, on the
    // stated reasoning that leaving it out switches the horizon off. It does not:
    // `within_days: Optional[int] = 7` on the server, so omitting it asked for SEVEN days
    // under a label promising everything, and a price entered for a game nine days out
    // could not be reached from any setting the page offered. Sending 0 is not the fix —
    // that reads as a zero-day horizon and returns nothing.
    const p = boardParams("all", "-100");
    expect(p).toEqual({ min_ev: -100, limit: 40, within_days: ALL_UPCOMING_DAYS });
    expect(p.day).toBeUndefined();
  });

  it("asks for a wider window on all upcoming than any named range offers", () => {
    // The range option tops out at 7. If "all upcoming" ever asked for the same or less,
    // the label would be false again and nothing would say so.
    expect(ALL_UPCOMING_DAYS).toBeGreaterThan(boardParams("w:7", "0").within_days);
  });

  it("passes extras through, which is how the card asks for the ladder", () => {
    expect(boardParams("d:2026-11-21", "5", { ladder: true }).ladder).toBe(true);
  });
});

describe("dayOf", () => {
  it("is the day, or nothing for a range", () => {
    expect(dayOf("d:2026-11-21")).toBe("2026-11-21");
    expect(dayOf("w:7")).toBe("");
    expect(dayOf("all")).toBe("");
    expect(dayOf(undefined)).toBe("");
  });
});
