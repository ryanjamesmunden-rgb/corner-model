/**
 * The day picker, tested on the cases that would quietly show the wrong games.
 *
 *   - A late kick-off filed under its UTC date. 23:30Z on Tuesday is 00:30 Wednesday in
 *     London; the games this moves are exactly the ones still being decided on when
 *     somebody looks at the board.
 *   - A chip for a day the fetch never reached. The screen goes blank and looks broken
 *     rather than empty, so the window has to follow the picker.
 *   - "All" quietly dropping rows with no fixture attached.
 */
import {
  dayChips, dayOfRow, daysNeededFor, kickedOff, londonDay, onDay, upcoming,
} from "./fixtureDay";

const row = (iso, name = "Team") => ({ name, next_fixture: iso ? { date: iso } : null });

describe("which day a kick-off belongs to", () => {
  test("a late kick-off belongs to the London day, not the UTC one", () => {
    // 23:30 UTC on the 1st is 23:30 in London in December — still the 1st.
    expect(dayOfRow(row("2026-12-01T23:30:00+00:00"))).toBe("2026-12-01");
    // In summer the same clock time is 00:30 the next day.
    expect(dayOfRow(row("2026-07-01T23:30:00+00:00"))).toBe("2026-07-02");
  });

  test("a normal evening kick-off is unambiguous", () => {
    expect(dayOfRow(row("2026-12-01T19:45:00+00:00"))).toBe("2026-12-01");
  });

  test("no fixture, or an unparseable date, is null rather than today", () => {
    expect(dayOfRow(row(null))).toBe(null);
    expect(dayOfRow(row("not a date"))).toBe(null);
    expect(dayOfRow(undefined)).toBe(null);
  });
});

describe("filtering to one day", () => {
  const rows = [
    row("2026-12-01T19:00:00+00:00", "A"),
    row("2026-12-01T19:45:00+00:00", "B"),
    row("2026-12-02T15:00:00+00:00", "C"),
    row(null, "D"),
  ];

  test("a day returns only that day's games", () => {
    const before = new Date("2026-11-30T12:00:00Z");
    expect(onDay(rows, "2026-12-01", before).map((r) => r.name)).toEqual(["A", "B"]);
    expect(onDay(rows, "2026-12-02", before).map((r) => r.name)).toEqual(["C"]);
  });

  test("'all' keeps everything still to come, rows with no fixture included", () => {
    const before = new Date("2026-11-30T12:00:00Z");
    expect(onDay(rows, "all", before)).toHaveLength(4);
    expect(onDay(rows, null, before)).toHaveLength(4);
  });

  test("a day nothing falls on is empty rather than an error", () => {
    expect(onDay(rows, "2026-12-09", new Date("2026-11-30T12:00:00Z"))).toEqual([]);
  });
});

describe("the chips", () => {
  const now = new Date("2026-12-01T10:00:00Z");
  const rows = [
    row("2026-12-01T19:00:00+00:00"), row("2026-12-01T19:45:00+00:00"),
    row("2026-12-03T15:00:00+00:00"),
  ];

  test("today and tomorrow are named, the rest are dated", () => {
    const c = dayChips(rows, now, 4);
    expect(c[0]).toMatchObject({ v: "all", n: 3 });
    expect(c[1]).toMatchObject({ v: "2026-12-01", label: "Today", n: 2 });
    expect(c[2]).toMatchObject({ v: "2026-12-02", label: "Tomorrow", n: 0 });
    expect(c[3].label).toMatch(/Thu/);
  });

  test("a day with no games still gets a chip, carrying a zero", () => {
    // Hiding it makes "nothing on" indistinguishable from "beyond the window".
    const c = dayChips(rows, now, 4);
    expect(c.find((x) => x.v === "2026-12-02").n).toBe(0);
    expect(c.find((x) => x.v === "2026-12-03").n).toBe(1);
  });
});

describe("the fetch window follows the picker", () => {
  const now = new Date("2026-12-01T10:00:00Z");

  test("THE BUG THIS PREVENTS: a chip beyond the loaded window", () => {
    // Without this the picker offers Friday, the request only fetched three days, and
    // the screen goes blank with nothing to say why.
    expect(daysNeededFor("2026-12-01", now)).toBe(1);
    expect(daysNeededFor("2026-12-02", now)).toBe(2);
    expect(daysNeededFor("2026-12-06", now)).toBe(6);
  });

  test("'all' leaves the timeframe control alone", () => {
    expect(daysNeededFor("all", now)).toBe(null);
    expect(daysNeededFor(null, now)).toBe(null);
  });

  test("a day in the past asks for one, never a negative window", () => {
    expect(daysNeededFor("2026-11-20", now)).toBe(1);
  });

  test("londonDay is stable across the day it names", () => {
    expect(londonDay(new Date("2026-12-01T00:30:00Z"))).toBe("2026-12-01");
    expect(londonDay(new Date("2026-12-01T23:30:00Z"))).toBe("2026-12-01");
  });
});


describe("games that have already started", () => {
  // THE BUG, as it appeared on 30 November: the unfiltered fetch still carried 54 rows
  // filed under "today" that had kicked off at 07:00, because the screen rebuilds on the
  // sync's clock rather than continuously. The chip said 61, tapping it showed 7, and the
  // difference was entirely games that had already been played.
  const now = new Date("2026-11-30T11:15:00Z");
  const rows = [
    row("2026-11-30T07:00:00+00:00", "played"),
    row("2026-11-30T19:30:00+00:00", "tonight"),
    row("2026-12-01T19:45:00+00:00", "tomorrow"),
  ];

  test("a kicked-off fixture is recognised", () => {
    expect(kickedOff(rows[0], now)).toBe(true);
    expect(kickedOff(rows[1], now)).toBe(false);
  });

  test("it is gone from the day's rows", () => {
    expect(onDay(rows, "2026-11-30", now).map((r) => r.name)).toEqual(["tonight"]);
  });

  test("and gone from 'All', which is where it looked most wrong", () => {
    expect(onDay(rows, "all", now).map((r) => r.name)).toEqual(["tonight", "tomorrow"]);
  });

  test("THE COUNT AND THE FILTER AGREE — which is the whole bug", () => {
    const chips = dayChips(rows, now, 2);
    const today = chips.find((c) => c.v === "2026-11-30");
    expect(today.n).toBe(onDay(rows, "2026-11-30", now).length);
    expect(chips[0].n).toBe(onDay(rows, "all", now).length);
  });

  test("a row with no fixture at all is not treated as started", () => {
    expect(kickedOff(row(null), now)).toBe(false);
    expect(upcoming([row(null)], now)).toHaveLength(1);
  });
});
