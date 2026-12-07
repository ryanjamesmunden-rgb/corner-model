// Which three destinations reach the phone's tab bar.
//
// WAS FOUR. The header is three tools now (siteNav.js has the reasoning) and the bar
// mirrors it, because a bar that disagrees with the header about what the main screens
// are teaches neither. The fourth button is More, which is how everything else is reached.
//
// The site has eighteen destinations and the bar holds three, so most of them are always
// in the sheet — that is the design, not a shortfall. The failures worth testing for are a
// bar with a hole in it, contents that shuffle as somebody signs in, and a destination
// that appears in neither half and is therefore unreachable on a phone.

import { splitNav } from "./mobileNav.js";

const icon = () => null;
const item = (to, label) => ({ to, label, icon });

const SIGNED_OUT = [
  item("/scanner", "Value Finder"), item("/quick-scan", "Quick Scan"),
  item("/dashboard", "Leagues"), item("/streaks", "Streaks"),
  item("/saved", "Saved"), item("/bets", "Bets"),
];
const SIGNED_IN = [
  item("/scanner", "Value Finder"), item("/quick-scan", "Quick Scan"),
  item("/dashboard", "Leagues"), item("/streaks", "Streaks"),
  item("/projections", "Projected"), item("/saved", "Saved"),
  item("/bets", "Bets"), item("/results", "Results"),
];
// A NINTH ITEM, NOT A REAL ROUTE. Members used to have one extra screen (/prices, the
// bulk price paste), and that page is gone. The property this guards is about the SHAPE of
// the list rather than about any particular page: a list longer than the bar must overflow
// into More instead of pushing a daily screen out of it. So the extra item is a stand-in,
// and stays one, for whenever a ninth screen is next added.
const WITH_EXTRA = [...SIGNED_IN, item("/extra", "Extra")];

const paths = (rows) => rows.map((r) => r.to);

describe("what reaches the bar", () => {
  test("the three primary tools, and the same three signed in or out", () => {
    // Stated rather than taken from list order, and identical for both readers: a bar
    // whose contents change as somebody signs in is a bar nobody learns.
    expect(paths(splitNav(SIGNED_IN).bar))
      .toEqual(["/scanner", "/streaks", "/quick-scan"]);
    expect(paths(splitNav(SIGNED_OUT).bar))
      .toEqual(["/scanner", "/streaks", "/quick-scan"]);
  });

  test("and the rest go to More, in nav order", () => {
    expect(paths(splitNav(SIGNED_IN).rest))
      .toEqual(["/dashboard", "/projections", "/saved", "/bets", "/results"]);
  });

  test("an extra screen lands in More rather than displacing a primary one", () => {
    const { bar, rest } = splitNav(WITH_EXTRA);
    expect(paths(bar)).toEqual(["/scanner", "/streaks", "/quick-scan"]);
    expect(paths(rest)).toContain("/extra");
  });
});

describe("when a primary destination is not there at all", () => {
  test("the bar is topped up rather than left with a gap", () => {
    // A three-slot bar showing two and a space reads as broken, not as personalised.
    // None of the three primary tools is gated any more, so this needs a list that is
    // genuinely missing one rather than a signed-out one.
    const missing = SIGNED_OUT.filter((i) => i.to !== "/quick-scan");
    const { bar } = splitNav(missing);
    expect(bar).toHaveLength(3);
    expect(paths(bar)).toEqual(["/scanner", "/streaks", "/dashboard"]);
  });

  test("nothing is lost between the two", () => {
    // Every destination is reachable from one place or the other. A route that appears in
    // neither is unreachable on a phone, and nothing would say so.
    for (const nav of [SIGNED_OUT, SIGNED_IN, WITH_EXTRA]) {
      const { bar, rest } = splitNav(nav);
      expect([...paths(bar), ...paths(rest)].sort()).toEqual(paths(nav).sort());
    }
  });

  test("and nothing is in both", () => {
    for (const nav of [SIGNED_OUT, SIGNED_IN, WITH_EXTRA]) {
      const { bar, rest } = splitNav(nav);
      expect(paths(bar).filter((p) => paths(rest).includes(p))).toEqual([]);
    }
  });
});

describe("edges", () => {
  test("a nav shorter than the bar does not invent slots", () => {
    const { bar, rest } = splitNav([item("/scanner", "Value Finder")]);
    expect(paths(bar)).toEqual(["/scanner"]);
    expect(rest).toEqual([]);
  });

  test("an empty nav is empty rather than a crash", () => {
    expect(splitNav([])).toEqual({ bar: [], rest: [] });
  });
});
