// Which destinations reach the phone's tab bar, and which go behind More.
//
// PURE AND ON ITS OWN, because it is the only decision in the mobile nav worth testing
// without a browser — and because the component it serves imports react-router, which
// this project's test runner cannot load.
//
// The header carried every destination as a 16px icon in a row: nine of them at 390px,
// beside Join, an account chip, a truncated league selector and an export button. It fit,
// in the sense that nothing overlapped. Nobody could hit any of it.
//
// THREE PLUS MORE, down from four. The header's own list is three tools now (siteNav.js
// has the reasoning), and the bar mirrors it rather than keeping a fourth slot filled by
// whatever happened to be next — a bar that disagrees with the header about what the
// main screens are teaches neither.
//
// WHICH THREE IS NOT DERIVED FROM LIST ORDER: siteNav.PRIMARY names them, and this tops
// up from the rest of the nav only if one is somehow missing, because a bar with a hole
// in it looks broken rather than personalised.
//
// THE SHEET IS NOT A MENU OF EVERYTHING — it holds the destinations that did not make the
// bar. It now carries considerably more of them, which is the point: twelve entries used
// to have no route in on a phone at all.
import { PRIMARY as PRIMARY_ITEMS } from "./siteNav";

//: Taken from siteNav rather than restated, so the bar and the header cannot drift apart.
const PRIMARY = PRIMARY_ITEMS.map((i) => i.to);

export function splitNav(nav, slots = PRIMARY.length) {
  // Primary first, in PRIMARY's order rather than nav's, then topped up from the rest so
  // the bar is always full. Pure, and exported, because "which four" is the one decision
  // here worth being able to test without a browser.
  const byPath = new Map(nav.map((n) => [n.to, n]));
  const bar = PRIMARY.map((p) => byPath.get(p)).filter(Boolean);
  const rest = nav.filter((n) => !bar.includes(n));
  while (bar.length < slots && rest.length) bar.push(rest.shift());
  return { bar: bar.slice(0, slots), rest: [...rest, ...bar.slice(slots)] };
}

