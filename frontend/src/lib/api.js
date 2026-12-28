import axios from "axios";

// Falls back to the deployed backend so a missing build-time env var can't
// ship a bundle that requests "undefined/api". Not a secret — the URL is
// baked into the client bundle either way.
const BACKEND = process.env.REACT_APP_BACKEND_URL || "https://corner-model.onrender.com";

export const API = `${BACKEND}/api`;

// SESSION TOKEN. Kept in localStorage rather than a cookie because the frontend and the
// backend are on different origins (Vercel and Render), which makes a cookie need
// SameSite=None, Secure and CORS credentials on every call — three things to get wrong
// for no gain here. A bearer header is simpler and does the same job.
const TOKEN_KEY = "cm2_session";
export const getToken = () => { try { return localStorage.getItem(TOKEN_KEY); } catch { return null; } };
export const setToken = (t) => { try { t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY); } catch { /* private mode */ } };

// Attach the session to every call. Signed out simply sends nothing, and the backend
// answers as the guest — the site is public, so that is an ordinary request, not a
// refused one.
axios.interceptors.request.use((cfg) => {
  const t = getToken();
  if (t && String(cfg.url || "").startsWith(API)) {
    cfg.headers = { ...(cfg.headers || {}), Authorization: `Bearer ${t}` };
  }
  return cfg;
});

// THE BACKEND SLEEPS, AND A SLEEPING BACKEND LOOKED LIKE A BROKEN SITE.
//
// Render's free tier spins the instance down after about fifteen minutes idle, and the
// first request back answers 502 for roughly a minute while it boots — measured at five
// refusals over about 75 seconds. Nothing retried, so the first visitor after a quiet hour
// got a page that rendered its shell and nothing else: an empty league selector, empty
// boards, no error anywhere. A trialist reported it as "can't view anything, no games",
// and the morning before — when the instance happened to be awake — the same page had
// worked. The backend was never broken on any of those occasions.
//
// WHY A RETRY HERE AND NOT AT THE CALL SITES. Six components swallow their own fetch error
// with `.catch(() => {})`, which is reasonable on its own terms — a board that cannot load
// should not blow up the page — but it means a cold start renders as blank furniture with
// nothing to explain it. Patching six call sites would leave the seventh, and the one
// added next month. One interceptor fixes every call that exists and every call that ever
// will.
//
// ONLY THE REFUSALS THAT MEAN "NOT READY YET": 502, 503, 504 and a network error with no
// response at all. A 4xx is an answer — gated, missing, refused — and retrying it would
// turn one honest refusal into four. A 500 is a bug in a handler that will reproduce
// identically, so retrying buys nothing and delays the error by a minute.
//
// GET ONLY. A POST that times out may well have been received, and a retry would subscribe
// somebody twice or freeze two snapshots. Reads are the ones that are safe to repeat, and
// reads are what a blank page is made of.
const WAKE_RETRIES = 4;
const WAKE_BACKOFF_MS = [1200, 3000, 6000, 10000];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

axios.interceptors.response.use(undefined, async (err) => {
  const cfg = err?.config;
  const status = err?.response?.status;
  const method = String(cfg?.method || "get").toLowerCase();
  // A TIMEOUT IS NOT A SLEEPING BACKEND, and retrying one makes everything worse.
  //
  // A timeout arrives with no response, so `status === undefined` swept it in here with
  // the cold starts — and the two want opposite treatment. A 502 from a waking instance
  // is answered in a second once it is up, which is what the ladder below is for. A
  // timeout means the request was being SERVED and did not finish in time, which on this
  // endpoint means an uncached streak scan: four more attempts cannot make that scan
  // faster, they multiply the wait by five (45s became up to 245s the moment a timeout
  // was added) and they put five copies of the slowest query in the repo onto an instance
  // that is already falling over. Measured 12 December: one failure already costs five
  // requests and 21s before the reader is told anything.
  const timedOut = err?.code === "ECONNABORTED" || err?.code === "ETIMEDOUT"
                   || /timeout/i.test(err?.message || "");
  const waking = !timedOut
    && (status === undefined || status === 502 || status === 503 || status === 504);
  if (!cfg || method !== "get" || !String(cfg.url || "").startsWith(API) || !waking) {
    throw err;
  }
  cfg.__wakeTries = (cfg.__wakeTries || 0) + 1;
  // A PER-REQUEST BUDGET, because the ladder is right for a cold start and wrong for a
  // request the backend is choking on. Four retries of /api/streaks costs four cheap
  // reads of a cache; four retries of /value-board costs four more full rebuilds of the
  // board that just failed to build once. A caller that knows its request is expensive
  // sets `__wakeBudget` and keeps only the attempts that a waking instance needs.
  const budget = Number.isFinite(cfg.__wakeBudget) ? cfg.__wakeBudget : WAKE_RETRIES;
  if (cfg.__wakeTries > budget) throw err;
  await sleep(WAKE_BACKOFF_MS[cfg.__wakeTries - 1] ?? 10000);
  // `axios.request(cfg)`, NOT `axios(cfg)`, AND THE DIFFERENCE IS ONLY VISIBLE IN A TEST.
  // They are the same call — the axios instance IS its bound `request` — but the callable
  // is bound at creation, so `jest.spyOn(axios, "request")` does not intercept it.
  // apiRetry.test.js mocked `request` and assumed the callable routed through it; it did
  // not, so every retry in that suite issued a REAL network request, failed, re-entered
  // this interceptor and walked the whole backoff ladder — 20 seconds against a 5 second
  // timeout, which is why four of its tests had been failing. Calling the named method
  // changes nothing at runtime and makes the retry observable.
  return axios.request(cfg);
});

// Preview metadata rides on the RESPONSE HEADERS, not in the body.
//
// The paid boards return a list, and half a dozen components already destructure that
// list. Wrapping it in {rows, preview, total} to carry two extra facts would have meant
// touching every one of them, so the facts travel beside the body and are attached to it
// here: `.length`, `.map` and every existing read keep working, and a component that
// does not care never notices.
//
// `total` is how many rows a MEMBER would have got. When the headers are missing — an
// older backend, or a CORS policy that has not caught up — this falls back to "not a
// preview", which shows whatever arrived rather than inventing a wall over real data.
const withPreview = (r) => {
  const body = r.data;
  if (body && typeof body === "object") {
    const total = Number(r.headers?.["x-total-rows"]);
    body.preview = r.headers?.["x-preview"] === "true";
    body.total = Number.isFinite(total) ? total : undefined;
    // How many priced fixtures the request did not reach. Absent on every endpoint but
    // the value board, and `undefined` rather than 0 there too on an older backend — the
    // board shows the warning only on a number it was actually given.
    const trimmed = Number(r.headers?.["x-value-trimmed"]);
    body.trimmed = Number.isFinite(trimmed) ? trimmed : undefined;
    // WHEN A PREBUILT BOARD'S PRICES WERE READ. Present only when the value board was
    // served from its screen; absent on a live build, which is current by definition.
    // Age is not cosmetic here — an edge is a claim about a price, and a price from this
    // morning is a different claim from a price from a minute ago.
    const built = r.headers?.["x-value-built-at"];
    body.builtAt = typeof built === "string" && built ? built : undefined;
  }
  return body;
};

export const api = {
  config: () => axios.get(`${API}/config`).then((r) => r.data),
  signInWithGoogle: (credential) =>
    axios.post(`${API}/auth/google`, { credential }).then((r) => r.data),
  me: () => axios.get(`${API}/auth/me`).then((r) => r.data),
  redeemCode: (code) => axios.post(`${API}/membership/redeem`, { code }).then((r) => r.data),
  // Billing. Both return a Stripe-hosted URL to send the browser to — checkout starts a
  // subscription, portal is where cancelling actually happens.
  // `plan` is omitted for monthly rather than sent explicitly, so a build that
  // predates weekly keeps calling the endpoint exactly as it always did.
  // `expectTrial` is what the BUTTON PROMISED, not a request for a trial. The backend
  // refuses rather than charging when it cannot honour it — see the cap check in
  // billing_checkout. Sending it only when true keeps the old URL byte-identical for
  // every call that promised nothing.
  // A one-off tip. Returns {url}, a Stripe-hosted page to send the browser to.
  tipCheckout: (amount) =>
    axios.post(`${API}/tip/checkout?amount=${encodeURIComponent(amount)}`).then((r) => r.data),
  billingCheckout: (plan, expectTrial = false) => {
    const q = new URLSearchParams();
    if (plan && plan !== "monthly") q.set("plan", plan);
    if (expectTrial) q.set("expect_trial", "true");
    const qs = q.toString();
    return axios.post(`${API}/billing/checkout${qs ? `?${qs}` : ""}`).then((r) => r.data);
  },
  // The waiting list, for when the week's free trials have gone.
  // The calendar feed. These two hand out and revoke a URL that stands in for signing
  // in, so both are members-only — the .ics endpoint itself is fetched by Google and
  // carries the token instead.
  calendarFeed: () => axios.get(`${API}/calendar/feed`).then((r) => r.data),
  calendarFeedReset: () => axios.post(`${API}/calendar/feed/reset`).then((r) => r.data),
  // FEEDBACK. Signed-in only on the backend, which is about being able to reply rather
  // than gatekeeping — an anonymous note about a wrong number cannot be chased.
  sendFeedback: (body) => axios.post(`${API}/feedback`, body).then((r) => r.data),
  waitlist: () => axios.get(`${API}/waitlist`).then((r) => r.data),
  waitlistJoin: () => axios.post(`${API}/waitlist`).then((r) => r.data),
  waitlistLeave: () => axios.delete(`${API}/waitlist`).then((r) => r.data),
  // A Stripe page that shows the exact charge and asks; nothing changes until they confirm.
  billingUpgrade: () => axios.post(`${API}/billing/upgrade`).then((r) => r.data),
  billingRefresh: () => axios.post(`${API}/billing/refresh`).then((r) => r.data),
  billingPortal: () => axios.post(`${API}/billing/portal`).then((r) => r.data),
  vipInvite: () => axios.get(`${API}/telegram/vip-invite`).then((r) => r.data),
  // cancel:false resumes a subscription that was set to end.
  billingCancel: (cancel = true) => axios.post(`${API}/billing/cancel`, { cancel }).then((r) => r.data),
  favourites: () => axios.get(`${API}/favourites`).then((r) => r.data),
  addFavourite: (fixtureId) => axios.post(`${API}/favourites/${fixtureId}`).then((r) => r.data),
  removeFavourite: (fixtureId) => axios.delete(`${API}/favourites/${fixtureId}`).then((r) => r.data),
  // One side on its own page: venue splits, last games, and what is coming up. No prices
  // — a price belongs to a fixture and a bookmaker, not to a team — so no gate either.
  team: (teamId, withinDays) =>
    axios.get(`${API}/team/${teamId}`, { params: { within_days: withinDays } })
      .then((r) => r.data),
  // One competition on its own page: its corner level, its sides ranked, and what is next.
  // NOT /leagues/{id}/fixtures, which prices every game through the model and takes
  // seconds a fixture — this answers from stored documents, so it opens.
  league: (leagueId, withinDays) =>
    axios.get(`${API}/league/${leagueId}`, { params: { within_days: withinDays } })
      .then((r) => r.data),
  // Ask a question and get it answered from this site's own numbers. Members only and
  // capped per member per month, so a 402 here means the allowance, not the plan — the
  // page has to tell those apart or a member reads "subscribe" while already subscribed.
  ask: (question, history = []) =>
    axios.post(`${API}/assistant`, { question, history }).then((r) => r.data),
  askAllowance: () => axios.get(`${API}/assistant/allowance`).then((r) => r.data),
  // Followed TEAMS, separate from starred fixtures: a fixture star is spent once the
  // game kicks off, a team follow is meant to outlive seasons.
  favouriteTeams: (withinDays = 30) =>
    axios.get(`${API}/favourites/teams`, { params: { within_days: withinDays } }).then((r) => r.data),
  addFavouriteTeam: (teamId) => axios.post(`${API}/favourites/teams/${teamId}`).then((r) => r.data),
  removeFavouriteTeam: (teamId) => axios.delete(`${API}/favourites/teams/${teamId}`).then((r) => r.data),
  // The month grid, with your games picked out. `month` omitted means the current one,
  // and the backend decides which that is — it buckets kick-offs by UK day, so letting
  // the browser pick the month would disagree with the squares for anyone abroad.
  calendar: ({ source = "all", month = "", leagueId = "" } = {}) =>
    axios.get(`${API}/calendar`, {
      params: { source, ...(month ? { month } : {}), ...(leagueId ? { league_id: leagueId } : {}) },
    }).then((r) => r.data),
  // PLAYED GAMES, WITH THE PRICES STILL ON THEM. A fixture used to vanish at kick-off and
  // its stored lines went with it, so "which of the edges we published landed, and at what
  // price" had nothing to read. Members only, like the value board it reviews.
  review: ({ days = 7, leagueId = "", minEv = 0 } = {}) =>
    axios.get(`${API}/review`, {
      params: { days, ...(leagueId ? { league_id: leagueId } : {}),
                ...(minEv ? { min_ev: minEv } : {}) },
    }).then((r) => r.data),
  // WHAT THIS EXACT LINE DID LAST TIME IT WAS PRICED on this team. The key is the market
  // key — home_over_4.5 — because a team is not always at home and the two sides are
  // different bets.
  lineHistory: ({ teamId, key, limit = 6 } = {}) =>
    axios.get(`${API}/line-history`, { params: { team_id: teamId, key, limit } })
      .then((r) => r.data),
  // ONE DAY'S GAMES, both sides of each, with the line, the price and the run behind it.
  // `day` is a UK calendar date (YYYY-MM-DD) and not a horizon — the backend's own note
  // says why. Members only, like the value board, because the content is live prices.
  weekCard: ({ day = "", leagueId = "", minRun = 0, pricedOnly = false } = {}) =>
    axios.get(`${API}/week-card`, {
      params: { ...(day ? { day } : {}), ...(leagueId ? { league_id: leagueId } : {}),
                ...(minRun ? { min_run: minRun } : {}),
                ...(pricedOnly ? { priced_only: true } : {}) },
    }).then((r) => r.data),
  // TRACKED teams: a trial list. Keep an eye on a side without following it; promote it
  // to favourites once it has proven itself.
  trackedTeams: () => axios.get(`${API}/tracking/teams`).then((r) => r.data),
  addTrackedTeam: (teamId) => axios.post(`${API}/tracking/teams/${teamId}`).then((r) => r.data),
  removeTrackedTeam: (teamId) => axios.delete(`${API}/tracking/teams/${teamId}`).then((r) => r.data),
  promoteTrackedTeam: (teamId) => axios.post(`${API}/tracking/teams/${teamId}/promote`).then((r) => r.data),
  // Teams in form with soft fixtures ahead (worth tracking), and a fixtures-ahead flag for
  // the teams you already track or follow.
  trackingSuggestions: (withinDays = 21) =>
    axios.get(`${API}/tracking/suggestions`, { params: { within_days: withinDays } }).then((r) => r.data),
  // BOTH LISTS AT ONCE, ranked, with each side's next games. Favourites and tracking are
  // separate stores on purpose — promoting a team is a decision, not a side effect — but
  // "which of mine is in the best shape" is a question about all of them together.
  // Returns `teams` (one row per side, ranked) and `fixtures` (the same games flattened
  // into kick-off order), so the page can switch views without a second request.
  myTeams: ({ sort = "form", source = "all", withinDays = 21, fixtures = 4 } = {}) =>
    axios.get(`${API}/my-teams`, {
      params: { sort, source, within_days: withinDays, fixtures },
    }).then((r) => r.data),
  // Last-20 corner form for many teams at once (source: favourites | tracking | league).
  teamForm: (source, leagueId) =>
    axios.get(`${API}/team-form`, { params: { source, league_id: leagueId || undefined } }).then((r) => r.data),
  leagues: () => axios.get(`${API}/leagues`).then((r) => r.data),
  // The front door: countries, their competitions and the games coming up, in one tree.
  // One request because the page expands in place — a reader comparing two countries
  // should not pay a round trip per country.
  browse: (params) => axios.get(`${API}/browse`, { params }).then((r) => r.data),
  teams: (id, split, window) => axios.get(`${API}/leagues/${id}/teams`, { params: { split, window } }).then((r) => r.data),
  fixtures: (id) => axios.get(`${API}/leagues/${id}/fixtures`).then((r) => r.data),
  fixture: (id) => axios.get(`${API}/fixtures/${id}`).then((r) => r.data),
  // FIND SIMILAR GAMES. Deliberately NOT folded into `fixture` above, which every
  // fixture page calls on mount: the first request after a cold cache walks every stored
  // match of every team to build the neighbour corpus, and this backend has a tenth of a
  // CPU. Hanging that off every page load would make the slowest page on the site the
  // one people open most. Fetched when the panel is opened instead.
  similar: (id, params) => axios.get(`${API}/similar/${id}`, { params }).then((r) => r.data),
  setOdds: (id, odds) => axios.post(`${API}/fixtures/${id}/odds`, { odds }).then((r) => r.data),
  scanner: (params) => axios.get(`${API}/scanner`, { params }).then((r) => r.data),
  // THE BOARD HAD NO TIMEOUT AND NO RETRY BUDGET, which is the whole of "it never loads".
  //
  // Measured 18 December against production. /value-board builds a FULL MODEL for every
  // priced fixture inside the window before it sorts or applies `limit` — the cap is the
  // last line of the endpoint, so asking for 40 rows still pays for every fixture. The
  // page's own defaults are `days: "all"` and `floor: "-100"`, which send no day and no
  // floor, so the FIRST LOAD is the most expensive request the endpoint can be given.
  // /api/verified over the same shape of work took 96.8s for three days; this is seven.
  //
  // With no `timeout` axios waits for ever, so a reader sat on the spinner rather than on
  // valueError's "the board timed out" — a message that exists, is correct, and could
  // never fire. And when the gateway did give up with a 502, the wake interceptor read it
  // as a cold start and retried FOUR MORE TIMES: five copies of the heaviest query in the
  // repo, queued onto the one worker that was already failing to answer the first.
  //
  // `__wakeBudget: 1` keeps the retry that a genuine cold start needs and drops the three
  // that only deepen the hole. The number is per request, so nothing else changes.
  //
  // 120s, NOT 45. A 45-second timeout against a board that takes 90 is not a safeguard,
  // it is a guarantee of failure, and that is what it became: measured against production
  // on 19 December, the same per-fixture modelling answered in 66.2s over one day and
  // 95.0s over seven, and the page's own first load is the seven-day one. Every single
  // load reported "the board timed out" — the fix for the hang had replaced it with a
  // board that could never answer at all. VALUE_MODEL_CAP is what brings the work inside
  // this; the number here is the free tier's cold start on top of it.
  valueBoard: (params) =>
    axios.get(`${API}/value-board`, { params, timeout: 120000, __wakeBudget: 1 })
      .then(withPreview),
  // WHICH BOOKMAKER IS WORTH AN ACCOUNT, over every price currently on file.
  // Its own call rather than part of the board payload: the board is fetched on
  // every filter change and this answer does not move between them.
  bookTable: (params) => axios.get(`${API}/books/table`, { params }).then((r) => r.data),
  // A TIMEOUT, BECAUSE WITHOUT ONE A HANG IS INDISTINGUISHABLE FROM SLOWNESS. axios
  // waits for ever by default, so a scan that never finishes never reaches a `.catch`
  // and the table sits on "Scanning…" until the reader gives up and calls the page
  // broken. That is what it is: /api/streaks serves exactly one prebuilt board — 5/5,
  // over, team corners, every league — and any other filter runs a live walk of every
  // team document. Measured on 12 December: the cached board 12.7s cold, and the shots
  // scan still had not sent a byte at 200s.
  //
  // 45s is chosen to clear the slowest LEGITIMATE answer and nothing beyond it. The
  // number belongs here rather than on the axios default: the fixture page honestly
  // takes 8s on this instance, and a global cap tight enough to help here would break it.
  streaks: (params) => axios.get(`${API}/streaks`, { params, timeout: 45000 })
    .then(withPreview),
  matchups: (id, side) => axios.get(`${API}/leagues/${id}/matchups`, { params: { side } }).then((r) => r.data),
  cornerTable: (id) => axios.get(`${API}/leagues/${id}/corner-table`).then((r) => r.data),
  trends: (params) => axios.get(`${API}/trends`, { params }).then(withPreview),
  bestBets: () => axios.get(`${API}/best-bets`).then((r) => r.data),
  // Wagers. Every one of these needs a signed-in account — see the note on create_bet.
  bets: () => axios.get(`${API}/bets`).then((r) => r.data),
  placeBet: (body) => axios.post(`${API}/bets`, body).then((r) => r.data),
  deleteBet: (id) => axios.delete(`${API}/bets/${id}`).then((r) => r.data),
  betsWeek: (days) => axios.get(`${API}/bets/week`, { params: { days } }).then((r) => r.data),
  chaseBoard: (params) => axios.get(`${API}/chase-board`, { params }).then(withPreview),
  // The boards this fixture is near the top of. Its own call rather than a field on the
  // fixture payload: that payload is the slowest request on the site, and this is a
  // decoration for it. 20s because a badge is never worth holding a page open for.
  placements: (id) =>
    axios.get(`${API}/fixtures/${id}/placements`, { timeout: 20000 }).then((r) => r.data),
  fixtureBoard: (params) => axios.get(`${API}/fixture-board`, { params }).then((r) => r.data),
  // Every upcoming game ranked by projected corners — including the ones the fixture
  // board drops, which is the whole point. See the note on /api/projections.
  // 45s and one wake, for the same reason perfectGames has them: /api/fixture-board,
  // which runs the identical _fixture_projections scan, did not answer in 280 seconds
  // on a cold worker. With no timeout axios waits forever, so the page sat on
  // "Projecting every fixture…" with no error to show — which is exactly what
  // "projected corners isn't loading" looked like from the outside. The window presets
  // are prebuilt now (PROJECTION_PRESETS), so this only runs long while one rebuilds.
  projections: (params) =>
    axios.get(`${API}/projections`, { params, timeout: 45000, __wakeBudget: 1 })
      .then(withPreview),
  // How the board above has actually done. Same gate as the board itself — the record is
  // the board's claim to be worth reading, and the board is not public.
  projectionRecord: (params) => axios.get(`${API}/projections/record`, { params }).then((r) => r.data),
  // PUBLIC, unlike the record above, and the difference is what each one contains. The
  // record lists the picks and the picks are the product; this lists no pick and names no
  // team — it is how often the model's own stated percentages come true. That is the one
  // piece of evidence worth showing someone who has given nothing yet.
  calibration: (params) => axios.get(`${API}/calibration`, { params }).then((r) => r.data),
  topCornerTeams: (params) => axios.get(`${API}/top-corner-teams`, { params }).then((r) => r.data),
  // 45s, matching streaks. WITHOUT A TIMEOUT THERE IS NO ERROR TO SHOW: axios waits
  // forever by default, so a slow board left the page on its loading row indefinitely —
  // which is what "Perfect games isn't loading" looked like from the outside. The board
  // is prebuilt now (see PERFECT_PRESETS), so this only fires while a screen rebuilds.
  perfectGames: (params) =>
    axios.get(`${API}/perfect-games`, { params, timeout: 45000 }).then(withPreview),
  // Quick Scan + Streaks + Perfect Games merged per team and fixture, priced at 5+/6+.
  combined: (params) => axios.get(`${API}/combined`, { params }).then(withPreview),
  // Every priced +EV rung ahead, graded against both sides' own venue records.
  // Ranked on the margin over break-even rather than on EV — see Verified.jsx.
  verified: (params) => axios.get(`${API}/verified`, { params }).then((r) => r.data),
  topMismatches: (params) => axios.get(`${API}/top-mismatches`, { params }).then(withPreview),
  exportMarkdown: () => axios.get(`${API}/export`, { responseType: "text" }).then((r) => r.data),
  exportStreaks: (days = 7) => axios.get(`${API}/export/streaks`, { params: { days }, responseType: "text" }).then((r) => r.data),
  exportCsv: (type) => axios.get(`${API}/export/csv`, { params: { type }, responseType: "text" }).then((r) => r.data),
  // The projected corners list, priced at every line. Book odds and EV columns ride along
  // only for a member — the backend decides that, not this call.
  exportProjections: (days = 7) =>
    axios.get(`${API}/export/projections.csv`, { params: { days }, responseType: "text" }).then((r) => r.data),
  // One row per graded claim, for the questions that need a season: CLV, claims per
  // fixture, day concentration, calibration by band.
  // Per team, per line: hits in the window, hits in ten, and the current run. Members
  // only — these are the streak board's own numbers.
  exportForm: (window = 5) =>
    axios.get(`${API}/export/form.csv`, { params: { window }, responseType: "text" }).then((r) => r.data),
  exportTracking: (weeks = 52) =>
    axios.get(`${API}/export/tracking.csv`, { params: { weeks }, responseType: "text" }).then((r) => r.data),
  // Token-gated, unconditional. The scheduled workflow uses /sync/if-stale instead,
  // which needs no token because it only acts when the data is actually old.
  toolSyncNow: (token) => axios.post(`${API}/sync/refresh-all`, null, { params: { token } }).then((r) => r.data),
  syncRuns: (limit = 8) => axios.get(`${API}/sync/runs`, { params: { limit } }).then((r) => r.data),
  // No UI calls these since the Picks page was removed. Kept because the manual pick
  // path is how /join eventually publishes a record built from settled results rather
  // than typed figures — see the note at the top of Join.jsx.
  picks: () => axios.get(`${API}/picks`).then((r) => r.data),
  settlePicks: () => axios.post(`${API}/picks/settle`).then((r) => r.data),
  // BEHIND A FREE ACCOUNT. This was open, on the reasoning that the record is the argument
  // for paying and an argument nobody can read persuades nobody. That reasoning still
  // holds; the trade was made anyway, because the record IS the list of picks and the
  // picks are the product — see public_results, which answers 401 to a guest. Signing in
  // costs nothing, so it is a door and not a wall, and the share card carries the number
  // to people who have not come through it.
  results: (weeks) => axios.get(`${API}/results`, { params: { weeks } }).then((r) => r.data),
  // THE SAME RECORD CUT BY WHICH BOARD MADE THE CLAIM. /results reads streak_snapshots
  // and nothing else, so the page's headline has always been the streak board's record
  // presented as the record — the quick scan and perfect games were frozen and read by
  // nobody. Gated identically; see results_by_board.
  resultBoards: (weeks) =>
    axios.get(`${API}/results/boards`, { params: { weeks } }).then((r) => r.data),
  // The round ahead — midweek from Monday, the weekend from Wednesday — and the record of
  // the rule that picked it. Gated the same way and for the same reason as the record:
  // this is the same picks, earlier.
  anglesCard: (count) => axios.get(`${API}/angles/card`, { params: { count } }).then((r) => r.data),
  // Token-gated write. The backend stamps before_kickoff from its own clock — the caller
  // cannot send it, which is what keeps the public rate honest.
  logPostedAngle: (token, body) => axios.post(`${API}/angles/posted`, body, { params: { token } }).then((r) => r.data),
  ledger: () => axios.get(`${API}/ledger`).then((r) => r.data),
  snapshotLedger: () => axios.post(`${API}/ledger/snapshot`).then((r) => r.data),
  backtest: (leagueId = "all", model = "v1") => axios.get(`${API}/backtest`, { params: { league_id: leagueId, model } }).then((r) => r.data),
  explain: (payload) => axios.post(`${API}/explain`, payload).then((r) => r.data),
  toolRuns: (token, script) => axios.get(`${API}/tools/runs`, { params: { token, script } }).then((r) => r.data),
  toolMeasure: (token, mode, leagueId) => axios.post(`${API}/tools/measure`, null, { params: { token, mode, league_id: leagueId } }).then((r) => r.data),
  toolBackfill: (token, { limit, leagueId, project_only } = {}) => axios.post(`${API}/tools/backfill-shots`, null, { params: { token, limit, league_id: leagueId, project_only } }).then((r) => r.data),
  toolBackfillGoals: (token, { limit, leagueId, project_only } = {}) => axios.post(`${API}/tools/backfill-goals`, null, { params: { token, limit, league_id: leagueId, project_only } }).then((r) => r.data),
  toolProbeHalves: (token) => axios.post(`${API}/tools/probe-halves`, null, { params: { token } }).then((r) => r.data),
  toolProbeStatTypes: (token) => axios.post(`${API}/tools/probe-stat-types`, null, { params: { token } }).then((r) => r.data),
  toolProbeLeagues: (token, leagueId, country) => axios.post(`${API}/tools/probe-leagues`, null, { params: { token, league_id: leagueId, country } }).then((r) => r.data),
};

export const tierMeta = {
  strong: { label: "Strong Value", dot: "bg-emerald-500", text: "text-emerald-400", chip: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30" },
  small: { label: "Small Edge", dot: "bg-amber-500", text: "text-amber-400", chip: "bg-amber-500/15 text-amber-400 border-amber-500/30" },
  none: { label: "No Edge", dot: "bg-red-500", text: "text-red-400", chip: "bg-red-500/15 text-red-400 border-red-500/30" },
};

export const confMeta = {
  High: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  Medium: "bg-amber-500/15 text-amber-400 border-amber-500/30",
  Low: "bg-zinc-500/15 text-zinc-400 border-zinc-500/30",
};
