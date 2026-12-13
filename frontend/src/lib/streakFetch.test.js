import { streakParams, paramsKey, makeBoardCache } from "./streakFetch";
import { londonDay } from "./fixtureDay";

const now = new Date("2026-12-13T09:00:00Z");
const base = {
  preset: { window: 10, min_hits: 9 }, scope: "all", leagueId: "x", side: "overall",
  direction: "over", wire: "shots", minLine: 9, threshold: "auto", days: "all", day: "all", now,
};
const tomorrow = londonDay(new Date(now.getTime() + 86400000));

test("picking a day on the All timeframe does not change the request", () => {
  const all = paramsKey(streakParams(base));
  expect(paramsKey(streakParams({ ...base, day: londonDay(now) }))).toBe(all);
  expect(paramsKey(streakParams({ ...base, day: tomorrow }))).toBe(all);
  expect(streakParams({ ...base, day: tomorrow }).within_days).toBeUndefined();
});

test("a numeric window still widens to reach the picked day", () => {
  const p = streakParams({ ...base, days: "1", day: londonDay(new Date(now.getTime() + 5 * 86400000)) });
  expect(Number(p.within_days)).toBeGreaterThan(1);
});

test("unders carry no min_line, overs do", () => {
  expect(streakParams(base).min_line).toBe(9);
  expect(streakParams({ ...base, direction: "under" }).min_line).toBeUndefined();
});

test("key ignores property order", () => {
  expect(paramsKey({ a: 1, b: 2 })).toBe(paramsKey({ b: 2, a: 1 }));
});

test("cache serves within its ttl and forgets after", () => {
  let t = 0;
  const c = makeBoardCache(100, () => t);
  c.set("k", [1]);
  t = 50;
  expect(c.get("k")).toEqual([1]);
  t = 151;
  expect(c.get("k")).toBeUndefined();
});
