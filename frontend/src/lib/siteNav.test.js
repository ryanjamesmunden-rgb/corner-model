import {
  MOBILE_SLOTS, PRIMARY, TOOLS, YOURS, allNavRoutes, inTools, inYours, isPrimary, visible,
} from "./siteNav";

// Every route App.js serves that a person is meant to navigate to. Kept here so that
// adding a page and forgetting to file it anywhere fails a test instead of shipping a
// page nobody can reach.
const ROUTES = [
  "/", "/dashboard", "/scanner", "/quick-scan", "/combined", "/verified", "/streaks",
  "/saved", "/form", "/my-teams", "/calendar", "/week-card", "/review", "/bets",
  "/ask",
  "/results", "/evidence", "/projections", "/account",
];

describe("the three primary tools", () => {
  it("is exactly Value Finder, Streaks and Quick Scan", () => {
    expect(PRIMARY.map((i) => i.to)).toEqual(["/scanner", "/streaks", "/quick-scan"]);
  });

  it("leaves one slot for More on the phone bar", () => {
    expect(PRIMARY.length).toBe(MOBILE_SLOTS - 1);
  });

  it("is never gated — these are the pages the site is for", () => {
    expect(PRIMARY.every((i) => !i.member)).toBe(true);
    expect(visible(PRIMARY, null)).toHaveLength(PRIMARY.length);
  });
});

describe("nothing is orphaned", () => {
  it("files every navigable route somewhere", () => {
    const filed = new Set(allNavRoutes({ email: "x" }));
    const missing = ROUTES.filter((r) => !filed.has(r));
    expect(missing).toEqual([]);
  });

  it("files each route exactly once", () => {
    const all = allNavRoutes({ email: "x" });
    expect(all.length).toBe(new Set(all).size);
  });

  it("puts nothing in the nav that is not a real route", () => {
    const extra = allNavRoutes({ email: "x" }).filter((r) => !ROUTES.includes(r));
    expect(extra).toEqual([]);
  });
});

describe("signed out", () => {
  it("drops the entries that would only lead to a wall", () => {
    const shown = visible(YOURS, null).map((i) => i.to);
    expect(shown).not.toContain("/account");
    expect(shown).not.toContain("/my-teams");
    expect(shown).not.toContain("/results");
  });

  it("keeps the ones that work without an account", () => {
    const shown = visible(YOURS, null).map((i) => i.to);
    expect(shown).toContain("/saved");
    expect(shown).toContain("/bets");
  });

  it("still offers every tool", () => {
    expect(visible(TOOLS, null)).toHaveLength(TOOLS.length);
  });

  it("shows everything again once signed in", () => {
    expect(visible(YOURS, { email: "a@b" })).toHaveLength(YOURS.length);
  });
});

describe("which section is active", () => {
  it("lights a primary tool on its own path only", () => {
    expect(isPrimary("/scanner")).toBe(true);
    expect(isPrimary("/combined")).toBe(false);
  });

  it("does not let / prefix-match the whole site", () => {
    // the classic bug: "/" startsWith-matching every route and lighting two at once
    expect(isPrimary("/")).toBe(false);
    expect(inTools("/")).toBe(true);
    expect(inTools("/scanner")).toBe(false);
  });

  it("lights More when the page is filed under it", () => {
    expect(inTools("/combined")).toBe(true);
    expect(inTools("/evidence")).toBe(true);
    expect(inTools("/account")).toBe(false);
  });

  it("lights the account menu when the page is one of yours", () => {
    expect(inYours("/account")).toBe(true);
    expect(inYours("/saved")).toBe(true);
    expect(inYours("/streaks")).toBe(false);
  });

  it("lights nothing for a page that is in no menu", () => {
    for (const p of ["/fixture/abc", "/join", "/faq"]) {
      expect(isPrimary(p) || inTools(p) || inYours(p)).toBe(false);
    }
  });
});

describe("the menus are readable", () => {
  it("gives every filed entry a note, because a list of bare words is the wall this replaces", () => {
    for (const i of [...TOOLS, ...YOURS]) {
      expect(typeof i.note).toBe("string");
      expect(i.note.length).toBeGreaterThan(8);
    }
  });

  it("gives everything a label and an icon", () => {
    for (const i of [...PRIMARY, ...TOOLS, ...YOURS]) {
      expect(i.label).toBeTruthy();
      expect(i.icon).toBeTruthy();
      expect(i.to.startsWith("/")).toBe(true);
    }
  });

  it("keeps the header short enough to have a hierarchy", () => {
    // the whole point: three plus More, not sixteen
    expect(PRIMARY.length).toBeLessThanOrEqual(3);
  });
});


it("every icon a nav entry names is actually registered", () => {
  // NavMenu falls back to Globe for an unknown name, so a typo or a new entry whose icon
  // nobody imported renders as a globe and nothing fails. Read the registry from source
  // rather than importing NavMenu, which pulls in react-router.
  const fs = require("fs");
  const path = require("path");
  const src = fs.readFileSync(
    path.join(__dirname, "..", "components", "NavMenu.jsx"), "utf8");
  const block = src.match(/const ICONS = \{([^}]+)\}/)[1];
  const registered = new Set(block.split(",").map((s) => s.trim()).filter(Boolean));
  for (const item of [...PRIMARY, ...TOOLS, ...YOURS]) {
    expect(registered.has(item.icon)).toBe(true);
  }
});
