// PICKING A DAY, NOT A WINDOW.
//
// The streaks board already had a timeframe control, and it asks a different question from
// the one people actually have. "Within 3 days" is CUMULATIVE — today and tomorrow and the
// day after — which is the right shape for "what is coming up" and the wrong one for
// "what am I betting tonight". Sitting down to pick Tuesday's games off a board that also
// holds Wednesday's and Thursday's means doing the filtering by eye, on every row, every
// time.
//
// So this adds a day picker on top: one tap for today, tomorrow, or any date ahead.
//
// LONDON, NOT UTC, AND THAT IS NOT A DETAIL. A 20:00 UTC kick-off in summer is 21:00 in
// London and still Tuesday; a 23:30 UTC one is 00:30 Wednesday. Filing a game under the
// first ten characters of its timestamp puts some of them on the wrong day, and the ones
// it moves are the late kick-offs — which is to say the ones somebody is most likely to
// still be deciding on when they look.
//
// THE WINDOW FOLLOWS THE DAY. The board fetches `within_days` from the server, so a date
// outside that window simply has no rows to filter and the screen would go empty with no
// explanation. `daysNeededFor` works out how far ahead the request has to reach, and the
// component widens it to match — the picker can never ask for a day the fetch did not get.

/** 'YYYY-MM-DD' for a Date, in London — the day a kick-off belongs to. */
export const londonDay = (d) =>
  new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/London" }).format(d);

const parse = (value) => {
  const d = new Date(String(value || ""));
  return Number.isNaN(d.getTime()) ? null : d;
};

/** The London day a row's next fixture falls on, or null when it has none. */
export const dayOfRow = (row) => {
  const d = parse(row?.next_fixture?.date);
  return d ? londonDay(d) : null;
};

/**
 * Has this one already started?
 *
 * THE BUG THIS FIXES, caught by driving the picker rather than by a test. The board's
 * unfiltered fetch still carries fixtures that kicked off hours ago — on 30 November, 54
 * of the 61 rows filed under "today" had started at 07:00 — because the screen is rebuilt
 * on the sync's clock, not continuously. The server's own `within_days` filter drops them,
 * so the chip promised 61 and tapping it delivered 7, which reads as a broken filter
 * rather than as a stale count.
 *
 * A board you pick bets off should not offer a game that has started, so these are gone
 * from the counts and from every day including "All".
 */
export const kickedOff = (row, now = new Date()) => {
  const d = parse(row?.next_fixture?.date);
  return d ? d.getTime() <= now.getTime() : false;
};

/** Rows still to kick off — what any of this should ever be counting. */
export const upcoming = (rows = [], now = new Date()) =>
  (rows || []).filter((r) => !kickedOff(r, now));

/**
 * The chips to offer: All, then one per day from today forward.
 *
 * `counts` comes from the rows actually loaded, so a day with nothing on it can be shown
 * as empty rather than looking identical to a day that is simply beyond the window. A
 * chip that leads to a blank screen is worse than no chip.
 */
export function dayChips(rows = [], now = new Date(), ahead = 7) {
  const live = upcoming(rows, now);
  const counts = {};
  live.forEach((r) => {
    const d = dayOfRow(r);
    if (d) counts[d] = (counts[d] || 0) + 1;
  });
  const out = [{ v: "all", label: "All", n: live.length }];
  for (let i = 0; i < ahead; i += 1) {
    const d = new Date(now.getTime() + i * 86400000);
    const key = londonDay(d);
    out.push({
      v: key,
      label: i === 0 ? "Today" : i === 1 ? "Tomorrow"
        : new Intl.DateTimeFormat("en-GB", {
            timeZone: "Europe/London", weekday: "short", day: "numeric",
          }).format(d),
      n: counts[key] || 0,
    });
  }
  return out;
}

/** Rows whose next fixture is on `day`; "all" passes everything through. */
export function onDay(rows = [], day, now = new Date()) {
  const live = upcoming(rows, now);
  if (!day || day === "all") return live;
  return live.filter((r) => dayOfRow(r) === day);
}

/**
 * How many days ahead the API request has to reach to contain `day`.
 *
 * Returns null for "all" — the caller keeps whatever window the timeframe control set.
 * A day in the past asks for 1, because the server counts from now and a negative window
 * would be refused rather than empty.
 */
export function daysNeededFor(day, now = new Date()) {
  if (!day || day === "all") return null;
  const today = londonDay(now);
  const a = Date.parse(`${today}T00:00:00Z`);
  const b = Date.parse(`${day}T00:00:00Z`);
  if (Number.isNaN(a) || Number.isNaN(b)) return null;
  return Math.max(1, Math.round((b - a) / 86400000) + 1);
}
