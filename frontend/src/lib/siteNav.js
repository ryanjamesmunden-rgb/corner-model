// WHAT GOES IN THE NAV, AND WHAT STOPPED GOING IN IT.
//
// The header carried sixteen entries. On a laptop that is a wall of equally-weighted
// choices with no hierarchy; on a phone the bottom bar could show four of them and the
// other twelve were unreachable without typing a URL. Sixteen equal options is the same
// as none — the three screens people actually open were no easier to find than the
// evidence page.
//
// SO THERE ARE THREE PRIMARY TOOLS AND EVERYTHING ELSE IS FILED. Value Finder, Streaks
// and Quick Scan stay in the header. The rest splits by a rule that can be stated in one
// sentence: a TOOL that works the same for everybody goes under More, and anything that
// is about YOU — your teams, your saved games, your record, your account — goes in the
// account menu top right.
//
// NOTHING IS REMOVED. Every route that existed still exists and every page is still
// reachable; this file only decides what is on top. A route disappearing from the nav is
// a navigation change, a route disappearing is a deletion, and the second needs asking
// about first.
//
// SIGNED-OUT ENTRIES ARE DROPPED, NOT DISABLED, exactly as the old list did it: a nav
// item that always leads to a wall teaches people the nav is lying.

/** The three that stay in the header. Order is the order they render. */
export const PRIMARY = [
  { to: "/scanner", label: "Value Finder", icon: "Radar" },
  { to: "/streaks", label: "Streaks", icon: "Flame" },
  { to: "/quick-scan", label: "Quick Scan", icon: "Zap" },
];

/**
 * Tools that work the same for everybody, behind More.
 *
 * `note` is the one line the menu prints under the label. A menu of twelve bare words is
 * the wall this change exists to remove — the note is what makes a reader able to choose
 * without opening three of them.
 */
export const TOOLS = [
  { to: "/", label: "Fixtures", icon: "Globe",
    note: "Every game on the board, by day" },
  { to: "/combined", label: "Combined", icon: "Layers",
    note: "Where our boards agree · paid" },
  { to: "/verified", label: "Verified", icon: "ShieldCheck",
    note: "The model's edge against what both sides actually did" },
  { to: "/dashboard", label: "Leagues", icon: "LayoutDashboard",
    note: "One league's teams, ranked" },
  { to: "/form", label: "Form", icon: "Activity",
    note: "Corner form as a line chart" },
  { to: "/evidence", label: "Evidence", icon: "ShieldCheck",
    note: "How often the model's stated percentages come true" },
];

/**
 * Yours: the account menu, top right.
 *
 * `member` marks an entry that needs a signed-in account. The old list gated these inline
 * with a spread; doing it as data means the rule is testable and the component has no
 * branch in it.
 */
export const YOURS = [
  // MEMBERS ONLY, AND IN "YOURS" RATHER THAN THE TOOLS. Each answer costs real money and
  // is capped per member per month, so it is a thing the reader spends rather than a
  // board they browse — and a tool-row entry a signed-out visitor taps into a paywall
  // teaches them the site is gated, where this teaches them what membership buys.
  { to: "/ask", label: "Ask the model", icon: "MessageSquare", member: true,
    note: "Ask a question, answered from this site's numbers" },
  { to: "/account", label: "Account", icon: "User", member: true,
    note: "Membership, billing and preferences" },
  { to: "/saved", label: "Saved", icon: "Star", member: false,
    note: "Games you starred" },
  { to: "/my-teams", label: "My Teams", icon: "Bell", member: true,
    note: "Favourites and the teams you track" },
  { to: "/calendar", label: "Calendar", icon: "CalendarDays", member: true,
    note: "Your teams' month, and the +EV feed" },
  { to: "/projections", label: "Projected", icon: "TrendingUp", member: true,
    note: "The model's call on games not yet played" },
  { to: "/week-card", label: "Week Card", icon: "Layers", member: true,
    note: "One day's games, both sides, priced" },
  { to: "/review", label: "Review", icon: "History", member: true,
    note: "Settled games with their prices still on them" },
  { to: "/results", label: "Results", icon: "Trophy", member: true,
    note: "Every pick this site has made" },
  { to: "/bets", label: "Bets", icon: "Receipt", member: false,
    note: "Your own logged bets and P/L" },
];

/** The entries a signed-out visitor should actually be offered. */
export const visible = (items, user) =>
  (items || []).filter((i) => !i.member || !!user);

/** Everything reachable from the chrome, for the "is anything orphaned" check. */
export const allNavRoutes = (user) => [
  ...PRIMARY.map((i) => i.to),
  ...TOOLS.map((i) => i.to),
  ...visible(YOURS, user).map((i) => i.to),
];

/**
 * Is this path one of the three primary tools?
 *
 * Exact match, not startsWith: "/" would prefix-match every route on the site, which is
 * how a nav ends up with two things highlighted at once.
 */
export const isPrimary = (path) => PRIMARY.some((i) => i.to === path);

/**
 * Should More render as active?
 *
 * True when the current page is filed under it, so a reader on /combined can see where
 * they are rather than looking at a header with nothing lit.
 */
export const inTools = (path) => TOOLS.some((i) => i.to === path);

export const inYours = (path) => YOURS.some((i) => i.to === path);

/**
 * The four slots on the phone's bottom bar.
 *
 * The three tools plus More, which opens the same sheet the desktop menu does. The old
 * bar took the first four of sixteen and the remaining twelve had no route in at all.
 */
export const MOBILE_SLOTS = 4;
