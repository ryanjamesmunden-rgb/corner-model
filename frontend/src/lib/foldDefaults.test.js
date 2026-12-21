/**
 * EVERY DEFAULT-OPEN SECTION HAS TO BE A SECTION.
 *
 * WHAT HAPPENED. `OPEN_BY_DEFAULT` shipped as `["ladders"]`, chosen while the restructure
 * still planned to fold the corner ladders. It did not: the ladders render in full and no
 * `<FoldSection>` carries that id. So the list named nothing, every fold on the page
 * started closed, and the thirteen tests around `isOpen` all passed — they assert on the
 * list's own contents, which is a tautology if the contents are fictional.
 *
 * The bug was found by looking at the page, not by running the suite. This is the cheap
 * guard that would have caught it: read the page's source, collect the ids it actually
 * declares, and require the defaults to be among them.
 *
 * It cannot tell whether a section renders — a guarded fold is absent on most fixtures —
 * only that the id exists. That is the failure it is for.
 */
const fs = require("fs");
const path = require("path");
const { OPEN_BY_DEFAULT } = require("./fold");

const PAGE = path.join(__dirname, "..", "pages", "FixtureDetail.jsx");

/** Every `<FoldSection id="...">` the page declares. */
const declaredIds = () => {
  const src = fs.readFileSync(PAGE, "utf8");
  return [...src.matchAll(/<FoldSection\s+id="([^"]+)"/g)].map((m) => m[1]);
};

describe("OPEN_BY_DEFAULT", () => {
  it("names only sections the page actually declares", () => {
    const ids = declaredIds();
    // Guard the guard: a regex that matched nothing would make this pass vacuously.
    expect(ids.length).toBeGreaterThan(5);
    for (const id of OPEN_BY_DEFAULT) expect(ids).toContain(id);
  });

  it("opens the forecast, which leads the page", () => {
    // Not merely "something is open": this specific section is the one a first-time
    // visitor reads, and burying it behind a tap was the point of the change.
    expect(OPEN_BY_DEFAULT).toContain("chance");
  });

  it("leaves most of the page closed, which is the whole reason folds exist", () => {
    // A default that opened everything would restore the 13-screen page it replaced.
    expect(OPEN_BY_DEFAULT.length).toBeLessThan(declaredIds().length / 2);
  });

  it("declares no id twice, which would make two sections share one preference", () => {
    // `team-detail` is the deliberate exception and is rendered once in source, twice at
    // runtime, so source-level duplicates are always a mistake.
    const ids = declaredIds();
    expect(new Set(ids).size).toBe(ids.length);
  });
});
