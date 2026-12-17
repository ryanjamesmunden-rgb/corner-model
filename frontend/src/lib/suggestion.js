// WHAT THIS FIXTURE IS WORTH, AT A GLANCE.
//
// The fixture page shows three corner ladders and a priced market for every rung on each.
// Finding out whether the game is worth anything meant scrolling all three and comparing
// EVs by eye, which is work the page should have done. So: one row per group saying
// whether that group has value and which line carries it, and a headline naming the
// single best of the three.
//
// RANKED ON MARGIN OVER BREAK-EVEN, NOT ON EV, and this is the whole design.
//
// EV grows with the price, so ranking a fixture's rungs on it always nominates the
// longest one. Over the 109 rungs on the board of 13 December:
//
//     price 1.30-1.80   avg weaker record 78.7%   avg EV  +8.9%
//     price 4.50+                         24.3%           +61.4%
//
// A suggestion panel ranked on EV would have put `Felgueiras 8+ @6.23, +159.6%` at the
// top of that fixture — a 2/7 record — above `6+ @2.36` on 5/7 and 7/9. The first number
// a reader sees should not be the one most likely to lose.
//
// So where a record is available the margin is measured against it, and EV is the
// fallback for a line with no games behind it. A rung with a record ALWAYS outranks one
// without, however big the EV on the latter.

/** A finite number, or null. Guards against "", NaN and booleans alike. */
const num = (v) =>
  typeof v === "number" && Number.isFinite(v) ? v
    : (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v)) ? Number(v) : null);

/** The win rate a price needs, in percentage points. 2.00 -> 50. */
export const breakEven = (price) => {
  const p = num(price);
  return p && p > 0 ? 100 / p : null;
};

//: Below this the suggestion is "no value" however pretty the EV looks. Matches the EV
//: channel's own floor, so the panel and the card agree about what counts.
export const MIN_EV = 5.0;

//: The shortest and longest price a suggestion may name, matching the posting rule. A
//: 1.04 with +6% EV is not a suggestion anyone can act on, and an 11.00 is a lottery
//: ticket whose EV is an artefact of the tail.
export const MIN_PRICE = 1.60;
export const MAX_PRICE = 7.00;

//: HOW OFTEN IT HAS TO HAVE LANDED, and this is what stops a long price leading the page.
//:
//: Margin over break-even alone is not enough, because break-even FALLS as the price
//: rises. `Over 13.5 @ 5.50` needs 18.2%, so a side clearing 14 corners in 4 of 20 games
//: — 20% — has a positive margin and a positive EV and leads the fixture. Arithmetically
//: it is value. As the first thing a reader sees it is indefensible: four times out of
//: five it loses, and the panel put it above lines that land.
//:
//: So a suggestion must also WIN MORE OFTEN THAN NOT at the weaker end. This refuses
//: rungs the margin rule admits, deliberately.
export const MIN_LAND_PCT = 50;

//: The two tiers above plain value. HOT is "landed in 8 of 10 or more", which is the
//: user-facing phrasing; STREAK_RUN is a CURRENT unbroken run, matching the (5,5) preset
//: the streak finder already offers, so the page and that tool cannot disagree about
//: what a streak is.
export const HOT_PCT = 80;
export const STREAK_RUN = 5;

/**
 * How often these games cleared the line, as a percentage, or null with no games.
 *
 * Takes the values the page already computes for its ladders, so the panel and the
 * ladder below it can never disagree about a record.
 */
export const recordPct = (values, line) => {
  const vals = (values || []).map(num).filter((v) => v !== null);
  const n = vals.length;
  if (!n) return null;
  return (vals.filter((v) => v >= line).length / n) * 100;
};

/**
 * One market's claim on being the suggestion.
 *
 * MEASURED ON THE WEAKER OF TWO ENDS, NOT ON THE BACKED SIDE ALONE.
 *
 * `values` is how often this side has reached the line; `against` is how often the
 * opponent has shipped it. A run plus a price is still one view of one team — it says
 * nothing about whether the side they are about to play actually gives those corners up.
 * Benfica v Braga, 14 December: Benfica cleared 9 corners in 53% of their home games and
 * the model made it +69%, while Braga had conceded 9+ in 0 of 10 away. Ranked on
 * Benfica's end alone that rung leads the page.
 *
 * So `margin` is the WEAKER end less break-even. `margin` is null where neither end can
 * be measured — never silently substituted with the model's own probability, because the
 * model is what produced the price being checked and the two agreeing proves nothing.
 */
/**
 * The CURRENT unbroken run at this line — how many of the most recent games cleared it
 * before one did not.
 *
 * `values` must be ordered most-recent-first, which is how the fixture payload builds
 * `recent` (it reverses the stored list) and how the page slices it. Ordered the other
 * way this returns the run that ended longest ago, which is not a streak.
 */
export const runOf = (values, line) => {
  const vals = (values || []).map(num).filter((v) => v !== null);
  let n = 0;
  for (const v of vals) {
    if (v >= line) n += 1;
    else break;
  }
  return n;
};

/**
 * The run that BOTH ends are currently on, or null where nothing can be measured.
 *
 * Same reasoning as the margin: one side's five-game run says nothing about whether the
 * side they are about to play is shipping those corners. A fire emoji on a rung where
 * the opponent's run is zero would be the Benfica 9+ mistake again, in a brighter
 * colour. So the run is the SMALLER of the two, and a group passing one sequence is
 * measured on that one.
 */
export const runAcross = (sequences, line) => {
  const runs = (sequences || [])
    .filter((s) => (s || []).length)
    .map((s) => runOf(s, line));
  return runs.length ? Math.min(...runs) : null;
};

export const score = (market, values, against, sequences) => {
  const price = num(market?.book_odds);
  const ev = num(market?.ev);
  const be = breakEven(price);
  const line = num(market?.line);
  const at = line === null ? null : Math.ceil(line);
  const pct = at === null ? null : recordPct(values, at);
  const oppPct = at === null ? null : recordPct(against, at);
  const ends = [pct, oppPct].filter((v) => v !== null);
  const weak = ends.length ? Math.min(...ends) : null;
  const r1 = (v) => (v === null ? null : Math.round(v * 10) / 10);
  // Where a group hands no explicit sequences, the two ends ARE the sequences. A match
  // total passes its own, because its `values` are two teams' games concatenated and a
  // run across that join is the first team's run wearing the fixture's name.
  const seqs = sequences || [values, against];
  const run = at === null ? null : runAcross(seqs, at);
  const w = r1(weak);
  const tier = w === null ? null
    : (run !== null && run >= STREAK_RUN) ? "streak"
      : (w >= HOT_PCT) ? "hot"
        : "value";
  return {
    price, ev, be,
    pct: r1(pct), oppPct: r1(oppPct), weak: w,
    margin: weak === null || be === null ? null : Math.round((weak - be) * 10) / 10,
    games: (values || []).length,
    oppGames: (against || []).length,
    run,
    // "streak" | "hot" | "value", or null with no record. The panel colours on this, so
    // the decision lives here where a test can pin it rather than in the component.
    tier,
  };
};

/** Priced, in band, and clearing the EV floor. Nothing else may be suggested. */
export const eligible = (market) => {
  const price = num(market?.book_odds);
  const ev = num(market?.ev);
  if (price === null || ev === null) return false;
  if (price < MIN_PRICE || price > MAX_PRICE) return false;
  return ev >= MIN_EV;
};

/**
 * The best rung in one group, or null when the group has nothing to suggest.
 *
 * A rung WITH a record always beats one without — `hasRecord` is the first sort key —
 * because an unmeasured 40% claim and a measured one are not comparable, and preferring
 * the unmeasured one is how a 2/7 ends up at the top of a page.
 */
//: streak beats hot beats value, and an unmeasured rung sits below all three. The panel
//: leads with the highest tier rather than the biggest margin, because the complaint
//: this ordering answers was about a number nobody should act on being first.
const TIER_RANK = { streak: 0, hot: 1, value: 2 };
const rank = (p) => (p.tier ? TIER_RANK[p.tier] : 3);

export const bestOf = (markets, values, against, sequences) => {
  const picks = (markets || [])
    .filter(eligible)
    .map((m) => ({ market: m, ...score(m, values, against, sequences) }))
    // A MEASURED MARGIN BELOW ZERO IS NOT A SUGGESTION. The rung clears the EV floor, so
    // the model likes it — but the record says it lands less often than the price needs,
    // and the record is the half that has been right this month. Badging that "value"
    // would put a green tick on `Benfica 9+ @4.60` against a side conceding 9+ in 0 of
    // 10 away. A rung with NO record is kept: unmeasured is not the same as refuted.
    .filter((p) => p.margin === null || p.margin >= 0)
    // AND IT HAS TO LAND MORE OFTEN THAN NOT. See MIN_LAND_PCT: break-even falls as the
    // price rises, so margin alone lets a 20% record lead a fixture at 5.50.
    .filter((p) => p.weak === null || p.weak >= MIN_LAND_PCT);
  if (!picks.length) return null;
  picks.sort((a, b) => {
    const ra = rank(a), rb = rank(b);
    if (ra !== rb) return ra - rb;
    // Inside a tier, the longer current run leads — it is the thing the tier is named
    // for, and two streaks are not equivalent.
    if (a.tier === "streak" && b.tier === "streak" && a.run !== b.run) return b.run - a.run;
    if (a.margin !== null && b.margin !== null && a.margin !== b.margin) return b.margin - a.margin;
    return (b.ev || 0) - (a.ev || 0);
  });
  return picks[0];
};

/**
 * EVERY priced rung in one group, scored, in line order — what the picker walks.
 *
 * NOT `bestOf`'s list. That one drops anything the floors refuse, which is right for a
 * suggestion and wrong for a picker: a reader moving the slider onto `9+` wants to be
 * TOLD it lands in 1 of 11, not to find the line missing with no explanation. So the
 * filters come off here and each rung carries `suggestable` instead, which is the same
 * three tests stated as a fact about the rung rather than used to hide it.
 *
 * `eligible` stays on, because an unpriced rung has no odds to show and a rung outside
 * 1.60-7.00 is outside what this site will ever suggest — those are not lines a reader
 * is choosing between, and putting them on the slider would make most of its travel
 * dead. Line order rather than rank order: a slider whose steps jump about by EV is not
 * a ladder, and the ladder is the thing being chosen from.
 */
export const ladderOf = (markets, values, against, sequences) => (markets || [])
  .filter(eligible)
  .map((m) => {
    const s = score(m, values, against, sequences);
    return {
      market: m,
      ...s,
      suggestable: (s.margin === null || s.margin >= 0)
        && (s.weak === null || s.weak >= MIN_LAND_PCT),
    };
  })
  .sort((a, b) => (num(a.market?.line) ?? 0) - (num(b.market?.line) ?? 0));

/**
 * The refused rung that comes closest, or null — where a group with no suggestion opens.
 *
 * RANKED ON HOW OFTEN IT LANDS, NOT ON THE SHORTFALL. Ranking on margin looks like the
 * obvious reading of "nearest" and is the same trap MIN_RECORD_WEAK was added to close:
 * break-even falls as the price rises, so on a 10% record a 6.50 is only 5.4pp short
 * while a 1.70 is 48.8pp short, and "nearest miss" by margin is the longest price on the
 * ladder every time. Found by a test fixture I had written backwards, which is the only
 * reason the two readings were ever compared.
 *
 * So the group opens on the line most likely to actually happen, with the shortfall
 * spelled out beside it. Margin breaks a tie, which is where it belongs.
 *
 * A rung with no record is an unknown rather than a near miss, so it only wins when the
 * group holds nothing measured at all.
 */
export const nearestMiss = (ladder = []) => {
  const measured = (ladder || []).filter((p) => p.weak !== null);
  const pool = measured.length ? measured : (ladder || []);
  if (!pool.length) return null;
  return [...pool].sort((a, b) => {
    const dw = (b.weak ?? -Infinity) - (a.weak ?? -Infinity);
    if (dw) return dw;
    return (b.margin ?? -Infinity) - (a.margin ?? -Infinity);
  })[0];
};

/**
 * The panel: one row per group, plus the single best as the headline.
 *
 * `groups` is [{ key, label, markets, values, against }], in the order they should be
 * shown. `against` is the opponent's concession record and is absent on a match total,
 * which has only one end to measure.
 * Every group gets a row whether or not it has value — "no value here" is the answer the
 * reader scrolled for, and a group that vanishes when it has nothing looks like a group
 * that failed to load.
 */
export const suggest = (groups = []) => {
  const rows = (groups || []).map((g) => {
    const best = bestOf(g.markets, g.values, g.against, g.sequences);
    const ladder = ladderOf(g.markets, g.values, g.against, g.sequences);
    return {
      key: g.key,
      label: g.label,
      // THE GAMES BEHIND `values`, CARRIED THROUGH. Scoring needs only the numbers, but a
      // shared picture needs to name the games, and the row is what the share builder is
      // handed. Passed straight along rather than recomputed, so the strip can never
      // disagree with the percentage scored from the same list.
      games: g.games || [],
      // THE GROUP'S RAW MARKETS, for the whole-line arithmetic. `ladder` is already
      // filtered to what this site will suggest, so the rung one step below a chosen line
      // is often not on it — and that rung's probability is exactly what pricing a push
      // needs. Taken from the group rather than the ladder for that reason.
      markets: g.markets || [],
      best,
      // THE WHOLE LADDER, for the line picker. `best` stays the default selection, so a
      // reader who touches nothing sees exactly what the panel showed before the picker
      // existed; moving it is an explicit act and the panel says when the chosen line is
      // not the suggested one.
      ladder,
      bestKey: best ? best.market?.key ?? null : null,
      // WHERE THE SLIDER OPENS. The suggestion when there is one; otherwise the NEAREST
      // MISS — the refused rung whose record comes closest to its price — rather than
      // whichever rung happens to be lowest. A group with nothing to suggest still has
      // something to say, and "here is the closest it gets, and by how much it falls
      // short" is more use than the shortest price on the ladder with the same warning
      // attached. `bestKey` stays null in that case, so the "best" reset link does not
      // appear and nothing on the row claims to be endorsed.
      startKey: (best ? best.market?.key : nearestMiss(ladder)?.market?.key) ?? null,
      // Lifted onto the row so the component colours without reaching into `best`.
      tier: best ? best.tier : null,
      // `value` is the single thing the eye lands on, so it is a boolean and not a scale.
      value: !!best,
      // Measured means a record stood behind it. An unmeasured suggestion is still shown
      // — it is a real price with real EV — but the panel says so rather than implying a
      // check that never happened.
      measured: !!(best && best.margin !== null),
    };
  });
  const withValue = rows.filter((r) => r.best);
  // The headline uses the SAME order as bestOf, so the group that leads the panel and
  // the rung that leads its group are chosen on one rule.
  withValue.sort((a, b) => {
    const ra = rank(a.best), rb = rank(b.best);
    if (ra !== rb) return ra - rb;
    if (a.best.tier === "streak" && b.best.tier === "streak" && a.best.run !== b.best.run) {
      return b.best.run - a.best.run;
    }
    if (a.best.margin !== null && b.best.margin !== null && a.best.margin !== b.best.margin) {
      return b.best.margin - a.best.margin;
    }
    return (b.best.ev || 0) - (a.best.ev || 0);
  });
  return {
    rows,
    main: withValue.length ? withValue[0] : null,
    // For the fixture list: one word for the whole game.
    verdict: withValue.length ? "value" : "none",
  };
};

/**
 * The sentence under a suggestion, or null.
 *
 * Says what was measured and what it was measured against, because "+54% EV" on its own
 * is the number that has been wrong most often this month.
 */
export const reason = (row) => {
  if (!row?.best) return null;
  const { pct, oppPct, be, games, oppGames, ev } = row.best;
  if (be === null || (pct === null && oppPct === null)) {
    return `+${(ev || 0).toFixed(0)}% against the model. No venue record at this line.`;
  }
  // BOTH ENDS, NAMED. The weaker one is what the margin was measured on, but printing
  // only that one hides which half is carrying the claim — and on this site the half
  // that has been wrong is almost always the opponent's.
  const parts = [];
  if (pct !== null) parts.push(`${pct.toFixed(0)}% in ${games}`);
  if (oppPct !== null) parts.push(`opponent ships it ${oppPct.toFixed(0)}% in ${oppGames}`);
  // The run is what the fire emoji is claiming, so it is spelled out rather than left
  // for the reader to infer from an icon.
  const run = row.best.run;
  const tail = run && run >= STREAK_RUN ? ` Both ends on a run of ${run}.` : "";
  // "— needs X%" USED TO CLOSE THIS LINE and was cut as a duplicate: the model line
  // directly above it already ends in `· needs X%`, from the same `be`. Printing it
  // twice cost a wrapped line on every row of a panel that was half a phone screen.
  // `be` is still required above, because a row with no break-even takes the other
  // branch entirely rather than printing a record with nothing to judge it against.
  return `${parts.join(", ")}.${tail}`;
};

// WHICH RUNG THE SLIDER SITS ON, and the fallback is `row.startKey`, never index 0.
//
// `findIndex` returns -1 for "not chosen yet", and clamping that to 0 put every slider on
// its ladder's LOWEST rung on first paint — so a panel whose whole job is to lead with the
// best line opened on `Over 5.5 @ 2.00 — lands in 38%, not a suggestion` for two of three
// groups on the first fixture it was pointed at. Caught in a browser, not by a test, which
// is why there is now a test.
//
// `startKey` is the suggestion where there is one and the nearest miss where there is not
// (see `nearestMiss`), so an untouched panel shows exactly what it showed before the picker
// existed, and a group with nothing to suggest still opens on its most informative rung.
export const pickIndex = (ladder = [], picked, startKey) => {
  const want = picked ?? startKey;
  const at = ladder.findIndex((p) => p.market?.key === want);
  return at >= 0 ? at : 0;
};

// HOW A RUNG IS NAMED ON A BUTTON: "10+", not "Over 9.5".
//
// The feed labels every rung `Over {line}` on a half line, but the ladder tables further
// down this page print `Math.ceil(line)` followed by a plus — "Over 9.5 is displayed as
// 10+, which is how it is said" — and it is how the reader says it too ("6+ Barnsley
// corners"). The picker sits directly above those tables, so it has to agree with them;
// a button reading 9.5 beside a row reading 10+ is two names for one bet.
//
// The line comes off the market where it exists and out of the key where it does not,
// which is the same fallback the total ladder uses, because an older cached payload can
// carry `total_over_9.5` with no `line` field.
export const rungPlus = (market) => {
  const line = num(market?.line)
    ?? num(String(market?.key || "").split("_").pop());
  return line === null ? null : Math.ceil(line);
};

// THE SAME BET WITH THE STAKE BACK ON THE EXACT NUMBER.
//
// Asked for directly: Bet365 and others quote corners on WHOLE lines, where a result that
// lands exactly on the line refunds the stake instead of losing it. Nothing in this feed
// is a whole line — all 53 markets on a live fixture are half lines, and the backend
// builds every one as an integer threshold minus 0.5 — so there is no Asian price here to
// switch to, and inventing one would be quoting a bet nobody offered.
//
// What IS derivable is what such a line is worth, from two rungs this ladder already
// holds. "10+" is Over 9.5 and wins on ten or more. Its refund-protected sibling is the
// whole line 9: same winning condition, stake back on exactly nine, lost only below that.
// So, writing p(n) for the chance of n or more:
//
//     win   = p(10)          -- this rung's own probability
//     push  = p(9) - p(10)   -- the rung one step down, minus this one
//     lose  = 1 - p(9)
//     fair  = 1 + lose/win   -- a push returns the stake, so it drops out of the EV
//
// The fair price comes out SHORTER than this rung's, which is the whole point: the reader
// can see what the refund is costing them and judge a real Asian quote against it.
//
// Null rather than a guess wherever the step below is missing or the two probabilities
// disagree about direction — p(9) can never be below p(10), and a payload that says so is
// one to stay quiet about rather than render a negative push from.
export const asianOf = (markets, line) => {
  const L = num(line);
  if (L === null) return null;
  const at = (want) => {
    const m = (markets || []).find((x) => num(x.line) === want);
    return m ? num(m.prob) : null;
  };
  const win = at(L);
  const below = at(L - 1);
  if (win === null || below === null || win <= 0 || below < win) return null;
  return {
    line: Math.floor(L),          // the whole line: Over 9.5 -> 9
    win,
    push: below - win,
    fair: 1 + (100 - below) / win,
  };
};

// A rung the reader picked that the panel would not have suggested. Said plainly, with
// WHICH test it fails, because "this is not the suggestion" on its own reads as a glitch.
export const whyNotSuggested = (pick) => {
  if (!pick || pick.suggestable) return null;
  if (pick.weak !== null && pick.weak < 50) {
    return `Lands in ${pick.weak.toFixed(0)}% of its games — under half. Not a suggestion.`;
  }
  if (pick.margin !== null && pick.margin < 0) {
    return `Record is ${Math.abs(pick.margin).toFixed(0)}pp short of what this price needs.`;
  }
  return "Below the panel's floor. Not a suggestion.";
};
