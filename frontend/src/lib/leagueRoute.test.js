/**
 * The league page is only reachable if every link in the chain actually exists.
 *
 * WHY THIS IS A SOURCE-READING TEST. The feature is four files that have to agree —
 * a route in App.js, an `api.league` method, a `LeagueLink` component, and the places
 * that render it — and every one of those agreements is invisible to a unit test of a
 * pure function. The failure mode is not a wrong number: it is a name that looks like a
 * link, goes to a route nobody registered, and renders the app's not-found page. That
 * shipped once already as `api(...)` instead of `api.foo(...)` (see api.contract.test.js),
 * passed 1681 tests, and took three rounds of fixes downstream of a line that always threw.
 *
 * It reads source rather than importing the pages, because importing them pulls in JSX,
 * axios and the whole component tree — the weight this kind of file exists to avoid.
 */
import fs from "fs";
import path from "path";

const SRC = path.join(__dirname, "..");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

it("registers the /league/:id route and loads the page behind it", () => {
  const app = read("App.js");
  expect(app).toMatch(/<Route\s+path="\/league\/:id"/);
  expect(app).toMatch(/import\(\s*"@\/pages\/LeagueDetail"\s*\)/);
});

it("the page the route names exists and calls api.league", () => {
  const page = read("pages/LeagueDetail.jsx");
  expect(page).toContain("api.league(");
});

it("api.league exists and points at /league/", () => {
  // The route the backend serves is /api/league/{id}, singular, NOT the older
  // /api/leagues/{id}/... family — one of which prices every fixture through the model
  // and would hang this page.
  const api = read("lib/api.js");
  expect(api).toMatch(/league:\s*\(leagueId/);
  expect(api).toMatch(/\$\{API\}\/league\/\$\{leagueId\}/);
});

it("LeagueLink builds its href from leagueHref, not a hand-written string", () => {
  // A second spelling of the path is how one of them goes stale: leagueHref is also what
  // decides a blank id stays plain text, and a bypass loses that too.
  const link = read("components/LeagueLink.jsx");
  expect(link).toMatch(/leagueHref/);
  expect(link).not.toMatch(/to=\{\s*`\/league\//);
});

it("every place that shows a league name renders the link", () => {
  // The three sites the reader meets a competition's name: a fixture's header, the band
  // in the layout, and a team's subtitle. A name left as plain text in any of them is the
  // one dead link on that page, which is the whole bug this feature fixes.
  for (const rel of ["pages/FixtureDetail.jsx", "components/Layout.jsx",
                     "pages/TeamDetail.jsx"]) {
    expect(read(rel)).toContain("<LeagueLink");
    expect(read(rel)).toMatch(/import LeagueLink from "@\/components\/LeagueLink";/);
  }
});
