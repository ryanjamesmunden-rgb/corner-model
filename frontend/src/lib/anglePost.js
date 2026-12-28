// The two-tweet ladder post: the game, then every EV+ rung on one team's corners.
//
// THE FORMAT IS THE ACCOUNT'S OWN, pasted by its owner:
//
//   🚩 5+ Leganes [1.72]
//   📊 Model: 1.62 (62%) EV: +6.0%
//
//   🚩 6+ Leganes [2.30]
//   📊 Model: 2.11 (48%) EV: +9.3%
//
// AND IT IS NOT THE TELEGRAM ONE. telegramPick writes "📊 Model price: 1.76 (57%) | EV:
// +11.0%" — a different label and a pipe. Two near-identical formats is exactly how one
// of them drifts, so each is written once, here and there, and neither borrows the
// other's line.
//
// WHY THE EV IS RECOMPUTED RATHER THAN COPIED. The board carries an `ev` computed against
// the price it stored, and this post prints a price. If a human edits the price — which
// is the normal case, since the board's best quote is often at a book they do not hold —
// a copied EV would describe a number that is no longer on the screen. ev_percent is four
// characters of arithmetic and it cannot go stale.
//
// THE WHOLE LADDER GOES OUT, NOT A SHORTLIST. That is what was asked for and it is a
// defensible post: a reader seeing 5+ through 9+ can see the edge GROW with the line,
// which is the actual claim — the model thinks this team's corner distribution has a
// fatter tail than the book does. A single rung asserts; the ladder shows. What it also
// does is publish the longest rungs, which are the ones most often quoted by one book
// alone, so `books` rides on every row and `thinRungs` counts them.
import { postHeader, postDate, postTime } from "./shareText.js";

/** Rungs under this edge are not part of the claim. */
export const ANGLE_MIN_EV = 0.0;

/**
 * The plus-lines worth posting, and why a cap exists at all.
 *
 * THE FIRST LIVE RUN IS THE ARGUMENT FOR THIS. Six threads, six fixtures, six different
 * bookmakers — and on every single one the edge rose monotonically with the line. Plymouth
 * went +1.8% at 3+ to +126.2% at 10+; Oviedo, the mildest of them, went +4.9% at 5+ to
 * +28.7% at 10+. At the short rungs the model and the market agree within a few percent;
 * at the long ones the model claims roughly twice the book's implied probability.
 *
 * Six independent markets disagreeing in the SAME DIRECTION by an amount that grows with
 * the line is not six bookmakers being wrong. It is one property of the model — its tail
 * is fatter than the market's — and every long rung inherits it.
 *
 * The ledger says the same thing from the other end: 5+ and 6+ team lines are +48.47u
 * over 90 settled bets, 7+ has 12 bets on it, and nothing past that has been tested at
 * all. So the default stops where the evidence stops, and widening it is something
 * somebody has to type.
 */
export const ANGLE_MAX_PLUS = 6;
/** Below this many books behind a price, the rung is flagged rather than dropped. */
export const THIN_BOOKS = 2;

const num = (v) => {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

/** 4.5 -> "5+". How the line is said on X, where the account posts the plus form. */
export const plusOf = (line) => {
  const n = num(line);
  return n === null ? null : Math.trunc(n) + 1;
};

/**
 * The edge, in percent: `price * prob - 100`.
 *
 * `prob` is a PERCENTAGE on the wire and that is the first trap: used as a fraction it
 * reports an edge about a hundred times too big, which on a public post is unrecoverable.
 *
 * THE SECOND TRAP IS BINARY FLOATING POINT, AND REORDERING DOES NOT FIX IT. 2.30 * 47.5
 * is exactly 109.25 in decimal and 109.24999999999999 in a double, so a figure that
 * should read +9.3% comes out +9.2% — on the account's own pasted example. A price has
 * two decimals and a probability one, so their product has at most three of real
 * precision; snapping it to six clears the noise without touching any value that was
 * genuinely there.
 *
 * AND THE HALF ROUNDS AWAY FROM ZERO, BOTH WAYS. Math.round sends -13.25 to -13.2,
 * because it breaks ties towards +∞ — so a losing rung would be written a tenth kinder
 * than a winning one of the same size.
 */
const roundTo = (x, places) => {
  const f = 10 ** places;
  const v = x * f;
  return (v < 0 ? -Math.round(-v) : Math.round(v)) / f;
};

export const evPercent = (price, prob) => {
  const b = num(price);
  const p = num(prob);
  if (b === null || p === null) return null;
  return roundTo(roundTo(b * p, 6) - 100, 1);
};

/** The side of the fixture a market group belongs to. "home_under" is still the home side. */
export const teamFor = (group, homeName = "", awayName = "") => {
  const side = String(group || "").replace(/_under$/, "");
  return side === "home" ? homeName : side === "away" ? awayName : "";
};

/** Is this an UNDER group — "home_under", "away_under" or "total_under"? */
export const isUnder = (group) => /^(home|away|total)_under$/.test(String(group || ""));

/** Is this a match-total group, over or under? */
export const isTotal = (group) => /^total(_under)?$/.test(String(group || ""));

/** Whose corners a post line is about: a team's, or "Match total". */
export const subjectFor = (group, homeName = "", awayName = "") =>
  (isTotal(group) ? "Match total" : teamFor(group, homeName, awayName));

/**
 * The sides a game's post can be built from: each team's overs, then each team's unders.
 *
 * UNDERS WERE ADDED ON 22 DECEMBER, when the only value on the board was on unders and
 * Copy the day had nothing to copy. They go out in the channel's own wording, "under 3
 * Felgueiras" meaning two corners or fewer, the same as the posts typed by hand. They
 * compete with the overs for the one side each game gets, on the same best-edge rule.
 */
//
// MATCH TOTALS WERE ADDED THE SAME DAY, as "11+ Match total" and "under 10 Match total",
// the wording the channel already used by hand. Each direction of the total is a side
// of its own and competes on the same rule, so a game still posts one ladder.
export const POST_SIDES = ["home", "away", "home_under", "away_under", "total", "total_under"];

/**
 * One rung, as the post prints it.
 *
 * Two lines, no trailing spaces: the pasted original had one after the "]" and a trailing
 * space is invisible, unreproducible and stripped by every client anyway.
 */
export const rungLines = (r = {}) => {
  const plus = plusOf(r.line);
  const price = num(r.price);
  const fair = num(r.fair);
  const prob = num(r.prob);
  if (plus === null || price === null) return [];
  const ev = r.ev === undefined ? evPercent(price, prob) : num(r.ev);
  // "under 2.5" goes out as "under 3" (fewer than three), the same off-by-one as 5+.
  const said = r.under ? `under ${plus} ${r.team}` : `${plus}+ ${r.team}`;
  const out = [`🚩 ${said} [${price.toFixed(2)}]`];
  const bits = [];
  if (fair !== null) bits.push(`Model: ${fair.toFixed(2)}`);
  if (prob !== null) bits.push(`(${Math.round(prob)}%)`);
  if (ev !== null) bits.push(`EV: ${ev > 0 ? "+" : ""}${ev.toFixed(1)}%`);
  if (bits.length) out.push(`📊 ${bits.join(" ")}`);
  return out;
};

/**
 * Every rung of one side's ladder that clears the floor, shortest line first.
 *
 * SHORTEST FIRST AND NOT BY EDGE. The ladder is the argument — 5+ through 9+ in order
 * shows the edge widening as the line lengthens, which is the thing being claimed.
 * Sorting by edge would put 9+ on top and turn an argument into a leaderboard.
 */
export const angleRungs = (row = {}, { group = "home", minEv = ANGLE_MIN_EV,
                                      minPlus = null, maxPlus = null } = {}) => {
  const home = row.home_name || "";
  const away = row.away_name || "";
  const team = subjectFor(group, home, away);
  // Unders and totals are not capped by line: the 6+ ceiling is about the model's long
  // tail on ONE TEAM's overs (a match total starts at 10+), and for an under it is the
  // price, not the number, that says how likely it is.
  const under = isUnder(group);
  const uncapped = under || isTotal(group);
  const all = [row.best, ...(row.alternatives || []), ...(row.ladder || [])];
  const seen = new Set();
  const rows = [];
  for (const m of all) {
    if (!m || m.group !== group) continue;
    const key = m.key || `${m.group}_over_${m.line}`;
    if (seen.has(key)) continue;
    const price = num(m.book_odds);
    const prob = num(m.prob);
    if (price === null || prob === null) continue;
    const ev = evPercent(price, prob);
    if (ev === null || ev < minEv) continue;
    const plus = plusOf(m.line);
    if (!uncapped && minPlus !== null && (plus === null || plus < minPlus)) continue;
    if (!uncapped && maxPlus !== null && (plus === null || plus > maxPlus)) continue;
    seen.add(key);
    const quotes = m.quotes || [];
    rows.push({
      key,
      team,
      group,
      under,
      line: num(m.line),
      plus: plusOf(m.line),
      price,
      prob,
      fair: num(m.fair_odds),
      ev,
      book: m.book || "",
      source: m.price_source || "",
      // HOW MANY BOOKS STAND BEHIND IT. The longest rungs carry the biggest edges and are
      // the ones most often quoted by a single book; the post does not drop them, but
      // nothing downstream should have to guess which they are.
      books: quotes.length,
      quotes,
    });
  }
  // Shortest price first either way: the lowest over line, but the HIGHEST under line.
  rows.sort((a, b) => (under ? -1 : 1) * ((a.line ?? 0) - (b.line ?? 0)));
  return rows;
};

/** "thecornermodel.com/fixture/abc123" — where the claim can be checked. */
export const fixtureUrl = (site = "", fixtureId = "") => {
  const host = String(site || "").replace(/^https?:\/\//, "").replace(/\/$/, "");
  if (!host || !fixtureId) return "";
  return `${host}/fixture/${fixtureId}`;
};

/**
 * Tweet one: the game.
 *
 * postHeader is reused rather than rewritten so the day, the flag and the clock agree
 * with every other post the app sends — see its own note on why two copies of three lines
 * is a bug waiting to happen.
 */
export const gamePost = ({ row = {}, site = "", heading = "" } = {}) => {
  if (!row || !row.fixture_id) return "";
  const head = postHeader({
    fixture: { date: row.date, league_id: row.league_id, league_name: row.league_name,
               home_name: row.home_name, away_name: row.away_name },
  });
  const url = fixtureUrl(site, row.fixture_id);
  return [heading, ...head, "", url].filter((l) => l !== null && l !== undefined)
    .join("\n").replace(/\n{3,}/g, "\n\n").trim();
};

/**
 * Tweet two: the ladder, in the account's exact format.
 *
 * `url` is OPTIONAL here because this is the reply in a thread — the fixture link is
 * already on the tweet above it, and repeating it in a reply costs characters that the
 * rungs need. Passed when the post is going out on its own.
 */
export const ladderPost = ({ rungs = [], url = "" } = {}) => {
  const blocks = (rungs || []).map(rungLines).filter((b) => b.length);
  if (!blocks.length) return "";
  const text = blocks.map((b) => b.join("\n")).join("\n\n");
  return url ? `${text}\n\n${url}` : text;
};

/**
 * The same angle as ONE pasteable block, in the channel's own shape.
 *
 * NOT THE THREAD. angleThread splits this material into two tweets because that is how X
 * carries it — the game, then the ladder as a reply. A channel post is a single message,
 * so the link sits directly above the first rung and nothing is repeated.
 *
 * NO BLANK LINES, which is the difference you actually see when you paste it. The tweet
 * builders space their blocks out because a tweet is read on its own; a channel post is
 * one of twenty in a scroll, and the gaps are what make it look like three posts.
 *
 * CAPPED AT 6+ BY DEFAULT, where angleThread leaves the cap to its caller. A tool run is
 * somebody choosing a ladder; this is a button, and the person pressing it should not
 * have to know that the model's tail is fatter than the market's. The cap's own note has
 * the evidence: every long rung came back monotonically bigger, six fixtures and six
 * books agreeing at the short end, and the ledger has twelve settled bets past 6+.
 */
export const telegramAngle = (row = {}, { group = "home", site = "",
                                          minEv = ANGLE_MIN_EV, minPlus = null,
                                          maxPlus = ANGLE_MAX_PLUS } = {}) => {
  const rungs = angleRungs(row, { group, minEv, minPlus, maxPlus });
  if (!rungs.length) return "";
  // postHeader, not three lines written again here: the day, the flag and the clock then
  // agree with every other post the app produces.
  const head = postHeader({
    fixture: { date: row.date, league_id: row.league_id, league_name: row.league_name,
               home_name: row.home_name, away_name: row.away_name },
  });
  const url = fixtureUrl(site, row.fixture_id);
  return [...head, url, ...rungs.flatMap(rungLines)].filter(Boolean).join("\n");
};

/**
 * Every angle on the board as one message, newest-kicking-off first.
 *
 * SEPARATED BY A BLANK LINE AND NOTHING ELSE. A divider row looks tidy in a preview and
 * then has to be deleted out of the paste, because the channel already separates posts.
 */
export const telegramAngles = (rows = [], opts = {}) =>
  (rows || [])
    .flatMap((row) => ["home", "away"].map((group) => telegramAngle(row, { ...opts, group })))
    .filter(Boolean)
    .join("\n\n");

/**
 * Both tweets for one side of one fixture, or null when there is no angle on it.
 *
 * ONE SIDE PER THREAD. A fixture where both teams clear the floor is two separate
 * arguments about two different corner distributions, and running them down one tweet
 * would read as five picks on one game — which the ledger prices at -4.4% over 112u
 * against +13.0% for one or two.
 */
export const angleThread = (row = {}, { group = "home", site = "", minEv = ANGLE_MIN_EV,
                                        minPlus = null, maxPlus = null,
                                        heading = "" } = {}) => {
  const rungs = angleRungs(row, { group, minEv, minPlus, maxPlus });
  if (!rungs.length) return null;
  const url = fixtureUrl(site, row.fixture_id);
  const best = rungs.reduce((a, b) => (b.ev > a.ev ? b : a), rungs[0]);
  return {
    fixtureId: row.fixture_id,
    team: rungs[0].team,
    group,
    match: [row.home_name, row.away_name].filter(Boolean).join(" v "),
    league: row.league_name || "",
    leagueId: row.league_id || "",
    kickoff: row.date || null,
    day: postDate(row.date),
    time: postTime(row.date),
    rungs,
    n: rungs.length,
    bestEv: best.ev,
    topLine: best.plus,
    // Rungs whose price nobody else quoted. Not a filter — a count, so the caller can
    // decide, and so a thread made entirely of them is visible before it goes out.
    thinRungs: rungs.filter((r) => r.books > 0 && r.books < THIN_BOOKS).length,
    unquoted: rungs.filter((r) => !r.books).length,
    url,
    game: gamePost({ row, site, heading }),
    ladder: ladderPost({ rungs }),
  };
};

/** The +EV channel's day: this many games, one line on each. */
export const DAY_PICKS = 3;
/** The posting rule's price band and floor. Same figures as bot_cards.POST_MIN_ODDS,
 *  POST_MAX_ODDS and server.BOT_VALUE_MIN_EV. */
export const DAY_MIN_ODDS = 1.80;
export const DAY_MAX_ODDS = 4.00;
export const DAY_MIN_EV = 5.0;
/** A match total never takes one of the day's slots: by 27 December the public ledger had
 *  them at -13.1u over 86 bets, against +2.0u over 203 for team overs. */
export const DAY_SIDES = POST_SIDES.filter((g) => !isTotal(g));

/** Win chance minus what the price needs, in percentage points. */
const marginOf = (r) => r.prob - 100 / r.price;

/**
 * The few bets a day's card carries: one line on each of the best `perDay` games.
 *
 * THE LINE IS THE POSTING RULE'S, bot_cards.posting_rungs: on each side the shortest price
 * at DAY_MIN_ODDS or more, and only if THAT line clears the floor. The ladder is never
 * climbed for a bigger edge, because the biggest edge is nearly always the longest price.
 *
 * SIDES AND GAMES ARE RANKED ON MARGIN OVER BREAK-EVEN, NOT ON EV, as daily_card does: EV
 * grows with the price, so ranking on it leads with the longest shot.
 *
 * A FLAGGED PRICE NEVER GOES OUT. value_board calls a row implausible when the price sits
 * past the hard cap — stored against the wrong line, or long stale — and that would rank
 * first here, on the one post you cannot take back. `stretch` and `outlier` still go:
 * those say go and check, and the person pressing the button has the board in front of
 * them.
 */
export const dayPicks = (rows = [], { minEv = DAY_MIN_EV, maxPlus = ANGLE_MAX_PLUS,
                                      perDay = DAY_PICKS } = {}) =>
  (rows || [])
    .filter((row) => row && row.best?.credibility !== "implausible")
    .map((row) => DAY_SIDES
      .map((group) => angleRungs(row, { group, minEv: -Infinity, maxPlus })
        .find((r) => r.price >= DAY_MIN_ODDS))
      .filter((r) => r && r.price <= DAY_MAX_ODDS && r.ev >= minEv)
      .map((rung) => ({ row, rung, margin: marginOf(rung) }))
      .sort((a, b) => b.margin - a.margin)[0])
    .filter(Boolean)
    .sort((a, b) => b.margin - a.margin)
    .slice(0, perDay);

/**
 * The day's picks as one message.
 *
 * ORDERED BY KICK-OFF, not by edge. The reader is working down a day, and a card that
 * opens with the 20:00 game and buries the 12:30 one is unusable by the time they reach
 * it.
 */
export const telegramDay = (rows = [], { site = "", heading = "", ...opts } = {}) => {
  const blocks = dayPicks(rows, opts)
    .sort((a, b) => String(a.row.date || "").localeCompare(String(b.row.date || "")))
    .map(({ row, rung }) => {
      const head = postHeader({
        fixture: { date: row.date, league_id: row.league_id, league_name: row.league_name,
                   home_name: row.home_name, away_name: row.away_name },
      });
      const text = [...head, fixtureUrl(site, row.fixture_id), ...rungLines(rung)]
        .filter(Boolean).join("\n");
      // THE DATE LINE COMES OFF EACH BLOCK WHEN THE CARD CARRIES ONE. The heading says
      // the day once; every block keeps its own league, kick-off time and fixture.
      return heading ? text.replace(/^📅[^\n]*\n/, "") : text;
    });
  if (!blocks.length) return "";
  return [heading, ...blocks].filter(Boolean).join("\n\n");
};

/** "📅 Saturday 21st November" — the line a day's card opens with. */
export const dayHeading = (iso) => {
  const day = postDate(iso);
  return day ? `📅 ${day}` : "";
};
