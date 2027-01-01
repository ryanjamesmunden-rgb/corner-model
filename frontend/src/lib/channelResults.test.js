// THE PUBLISHED LIST ITSELF, not the arithmetic over it — resultsSummary.test.js covers
// that. What this guards is the shape of the claim on the join page.
//
// The list is typed in by hand each month, and the two ways a hand-edited results table
// goes wrong are both silent: a month gets missed, or a losing one gets dropped. Neither
// throws, neither fails a build, and both turn a record into a selection.

import { CHANNEL_RESULTS, SOURCE_NOTE, recentPeriods } from "./channelResults";
import { summarise } from "./resultsSummary";

describe("the published monthly record", () => {
  it("runs unbroken to the most recent closed month", () => {
    // A gap is the failure that cannot be seen by reading the page: October to December
    // with November missing looks like a table, not like an omission.
    const periods = CHANNEL_RESULTS.map((r) => r.period);
    expect(periods).toEqual([
      "June - July", "August", "September", "October", "November",
    ]);
  });

  it("keeps the losing months", () => {
    // September and November both closed down. They are the rows that make the winning
    // ones worth anything, and the first thing a tidy-up would remove.
    const losing = CHANNEL_RESULTS.filter((r) => r.units < 0).map((r) => r.period);
    expect(losing).toEqual(["September", "November"]);
  });

  it("carries a figure on every row", () => {
    for (const r of CHANNEL_RESULTS) {
      expect(Number.isFinite(r.units)).toBe(true);
      expect(typeof r.period).toBe("string");
      expect(r.period.length).toBeGreaterThan(0);
    }
  });

  it("names each period once", () => {
    const periods = CHANNEL_RESULTS.map((r) => r.period);
    expect(new Set(periods).size).toBe(periods.length);
  });

  it("totals to the sum of its own rows, to the penny", () => {
    // The total is summed from the stored figures, never from the rounded ones the table
    // renders — October is held at 48.698 and shown as +48.70 for exactly this reason.
    const byHand = CHANNEL_RESULTS.reduce((a, r) => a + r.units, 0);
    expect(summarise(CHANNEL_RESULTS).total).toBeCloseTo(byHand, 2);
    expect(summarise(CHANNEL_RESULTS).total).toBeCloseTo(55.11, 2);
  });

  it("marks nothing as still running once a month has closed", () => {
    // A closed month left with `partial: true` labels the whole total as provisional.
    expect(summarise(CHANNEL_RESULTS).partial).toBe(false);
  });

  it("says where the figures came from, because the site cannot check them", () => {
    expect(SOURCE_NOTE).toMatch(/as recorded in the channel/i);
  });

  it("hands a review card the newest months first", () => {
    expect(recentPeriods(3).map((r) => r.period)).toEqual(["November", "October", "September"]);
  });
});

describe("the staked VIP month", () => {
  it("stays out of the flat 1-point table", () => {
    expect(CHANNEL_RESULTS.map((r) => r.period)).not.toContain("December");
  });
});
