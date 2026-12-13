// WHAT THE STREAKS BOARD ASKS THE SERVER FOR, AND WHEN IT NEED NOT ASK AGAIN.
//
// Reported 13 December as "it used to be INSTANT — surely the data is already loaded and
// the filters should perform quicker?". Two things made it slow, and both lived here:
//
// 1. TAPPING A DAY CHIP STARTED A NEW REQUEST. The day picker filters rows that are
//    already on the page (onDay in fixtureDay.js), but `day` sat in the fetch's
//    dependency list and was turned into `within_days`, so Today / Tomorrow threw the
//    board away and asked the server again. On any filter that is not a prebuilt board
//    that is a full live scan, which is how a tap on "Tomorrow" became a timeout. With
//    the timeframe on "All", the board already holds every upcoming day, so the chip
//    needs no request at all. Only a NUMERIC window shorter than the chosen day still
//    has to be widened.
//
// 2. NOTHING WAS REMEMBERED. Going 9/10 -> 8/10 -> back to 9/10 scanned 9/10 twice. The
//    answers are now kept for the session (BOARD_TTL_MS), so a board already seen comes
//    back at once.

import { daysNeededFor } from "./fixtureDay";

/** How long an answer is reused. Boards are rebuilt twice a day, so a few minutes is safe. */
export const BOARD_TTL_MS = 10 * 60 * 1000;

/**
 * The request params for one combination of controls.
 *
 * `day` affects the request only when a numeric timeframe would not reach it. On "All"
 * the request is identical whatever day is picked — which is the whole point.
 */
export function streakParams({ preset, scope, leagueId, side, direction, wire,
                               minLine, threshold, days, day, now = new Date() }) {
  const params = {
    league_id: scope === "current" ? leagueId : "all",
    side, window: preset.window, min_hits: preset.min_hits, direction, subject: wire,
  };
  if (direction !== "under") params.min_line = minLine;
  if (threshold !== "auto") params.threshold = threshold;
  if (days !== "all") {
    params.within_days = days;
    const need = daysNeededFor(day, now);
    if (need !== null) params.within_days = Math.max(need, Number(days) || 0);
  }
  return params;
}

/** A stable key for a params object, independent of property order. */
export const paramsKey = (params) =>
  JSON.stringify(Object.keys(params).sort().map((k) => [k, String(params[k])]));

/** A small in-memory answer cache. One per page load; nothing is persisted. */
export function makeBoardCache(ttl = BOARD_TTL_MS, clock = () => Date.now()) {
  const store = new Map();
  return {
    get(key) {
      const hit = store.get(key);
      if (!hit) return undefined;
      if (clock() - hit.at > ttl) { store.delete(key); return undefined; }
      return hit.value;
    },
    set(key, value) { store.set(key, { value, at: clock() }); },
    clear() { store.clear(); },
  };
}

/** The cache the streaks board shares across mounts, so leaving the page and coming back is free too. */
export const streakBoardCache = makeBoardCache();
