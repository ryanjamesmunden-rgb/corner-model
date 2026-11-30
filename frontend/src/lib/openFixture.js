// OPENING A GAME WITHOUT LOSING THE SEARCH THAT FOUND IT.
//
// Every board here navigates with `onClick={() => navigate(`/fixture/${id}`)}`, and a
// div with an onClick is not a link. The browser has no idea it leads anywhere, so none
// of the things a reader expects from a link work on it: ctrl-click and cmd-click do
// nothing, the middle mouse button does nothing, long-press on a phone offers no "open
// in new tab", and the status bar shows no URL on hover.
//
// That is a real cost on the screens this site is actually used on. Picking games off the
// streaks board means setting a league, a line, a window and a day — and then every game
// you look at throws all four away, because the only way in is a navigation that replaces
// the page. Back restores it, but "back, re-scroll, find my place" on every candidate is
// what makes a shortlist take twenty minutes instead of five.
//
// THE FIX IS TO MAKE THE ROW AN ACTUAL LINK, not to add a second button. `rowLinkProps`
// returns an href and a click handler: the href is what gives the browser every native
// behaviour for free, and the handler keeps plain left-clicks as in-app navigation so the
// single-page app does not do a full reload on the common path.
//
// WHICH CLICKS ARE LEFT TO THE BROWSER, and why each one:
//   - ctrl / cmd      the explicit "new tab" gesture on Windows/Linux and macOS
//   - shift           "new window"
//   - alt             "download the target" on some setups; never ours to intercept
//   - any button but the primary one   middle-click is the other half of "new tab", and
//     right-click must reach the context menu or "Open link in new tab" is not there
//
// Intercepting any of those turns a deliberate gesture into a page replacement, which is
// the exact thing this exists to stop.

/** Where a fixture lives. One place, so a route change cannot half-land. */
export const fixtureHref = (fixtureId) =>
  fixtureId ? `/fixture/${fixtureId}` : undefined;

/** True when the browser should handle this click itself. */
export const opensElsewhere = (e) =>
  !!e && (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey
          || (e.button !== undefined && e.button !== 0));

/**
 * Props that make any element behave like a real link to a fixture.
 *
 * Spread onto an `<a>`: the href does the work, and the handler only takes over for a
 * plain left-click. A row with no fixture gets no href and no handler, so it is inert
 * rather than a link to nowhere.
 */
export function rowLinkProps(fixtureId, navigate, onNavigate) {
  const href = fixtureHref(fixtureId);
  if (!href) return {};
  return {
    href,
    onClick: (e) => {
      if (opensElsewhere(e)) return;      // let the browser open it its own way
      e.preventDefault();
      if (onNavigate) onNavigate(e);
      navigate(href);
    },
  };
}


/**
 * The same behaviour for something that cannot be an anchor.
 *
 * A `<tr>` is not allowed to be a link, and wrapping each cell in one breaks the table
 * layout — so a row gets this instead: a click handler that opens a new tab for exactly
 * the gestures a link would have, and the in-app navigation for a plain click.
 *
 * `onAuxClick` is listed separately because a middle click fires no `click` event at all
 * in Chrome and Safari. Handling only `onClick` here would make middle-click work on
 * every board that uses anchors and silently fail on every board that uses tables, which
 * is the kind of inconsistency that reads as the site being broken rather than as a
 * limitation.
 *
 * `noopener` on the opened window: without it the new tab gets a handle back to this one
 * through `window.opener`, and a tab that can navigate its parent is a tab that can take
 * a reader somewhere they did not ask to go.
 */
export function rowOpenProps(fixtureId, navigate, onNavigate) {
  const href = fixtureHref(fixtureId);
  if (!href) return {};
  const elsewhere = (e) => {
    e.preventDefault();
    // A row is not a link, so the browser will not open the tab itself; this is the
    // same outcome by hand rather than a different behaviour.
    window.open(href, "_blank", "noopener");
  };
  return {
    onClick: (e) => {
      if (opensElsewhere(e)) return elsewhere(e);
      if (onNavigate) onNavigate(e);
      navigate(href);
    },
    onAuxClick: (e) => {
      if (e.button === 1) elsewhere(e);
    },
  };
}
