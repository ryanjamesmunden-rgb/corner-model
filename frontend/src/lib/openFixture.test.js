/**
 * Making a row a real link, tested on the gestures that were being swallowed.
 *
 * Every board navigated from a div's onClick, so the browser did not know the row led
 * anywhere: ctrl-click, cmd-click, middle-click and long-press-to-open-in-new-tab all did
 * nothing, and picking games off the streaks board threw away the league, line, window
 * and day on every candidate.
 *
 * The way to get this wrong is to intercept a gesture the reader made deliberately. Each
 * test below is one of those gestures.
 */
import {
  fixtureHref, opensElsewhere, rowLinkProps, rowOpenProps,
} from "./openFixture";

const ev = (over = {}) => ({
  button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false,
  preventDefault: jest.fn(), ...over,
});

describe("where a fixture lives", () => {
  test("one place, so a route change cannot half-land", () => {
    expect(fixtureHref("eng-l1-1564445")).toBe("/fixture/eng-l1-1564445");
  });

  test("no id is no link rather than a link to nowhere", () => {
    expect(fixtureHref(null)).toBeUndefined();
    expect(fixtureHref("")).toBeUndefined();
    expect(rowLinkProps(null, jest.fn())).toEqual({});
  });
});

describe("clicks the browser must be allowed to handle", () => {
  test("ctrl and cmd — the explicit new-tab gesture", () => {
    expect(opensElsewhere(ev({ ctrlKey: true }))).toBe(true);
    expect(opensElsewhere(ev({ metaKey: true }))).toBe(true);
  });

  test("shift opens a window, alt may download — neither is ours to take", () => {
    expect(opensElsewhere(ev({ shiftKey: true }))).toBe(true);
    expect(opensElsewhere(ev({ altKey: true }))).toBe(true);
  });

  test("MIDDLE CLICK, which is the other half of 'open in a new tab'", () => {
    expect(opensElsewhere(ev({ button: 1 }))).toBe(true);
  });

  test("right click, or the context menu has no 'open in new tab' in it", () => {
    expect(opensElsewhere(ev({ button: 2 }))).toBe(true);
  });

  test("a plain left click is ours", () => {
    expect(opensElsewhere(ev())).toBe(false);
  });
});

describe("what the row does with each", () => {
  test("a plain click navigates in-app and does not reload the page", () => {
    const navigate = jest.fn();
    const e = ev();
    rowLinkProps("eng-l1-1", navigate).onClick(e);
    expect(e.preventDefault).toHaveBeenCalled();
    expect(navigate).toHaveBeenCalledWith("/fixture/eng-l1-1");
  });

  test("A MODIFIED CLICK IS LEFT ALONE ENTIRELY", () => {
    // Not merely "also navigates": preventDefault must NOT be called, or the browser
    // never gets the chance to open the tab the reader asked for.
    const navigate = jest.fn();
    const e = ev({ metaKey: true });
    rowLinkProps("eng-l1-1", navigate).onClick(e);
    expect(e.preventDefault).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  test("the href is always present, which is what makes all of the above work", () => {
    expect(rowLinkProps("eng-l1-1", jest.fn()).href).toBe("/fixture/eng-l1-1");
  });

  test("a side effect runs on the in-app path only", () => {
    // Boards that record a click should not record one for a tab the reader opened to
    // read later — and definitely not twice.
    const onNavigate = jest.fn();
    const props = rowLinkProps("eng-l1-1", jest.fn(), onNavigate);
    props.onClick(ev());
    expect(onNavigate).toHaveBeenCalledTimes(1);
    props.onClick(ev({ ctrlKey: true }));
    expect(onNavigate).toHaveBeenCalledTimes(1);
  });
});


describe("a table row, which cannot be an anchor", () => {
  const origOpen = window.open;
  beforeEach(() => { window.open = jest.fn(); });
  afterEach(() => { window.open = origOpen; });

  test("a plain click still navigates in-app", () => {
    const navigate = jest.fn();
    rowOpenProps("eng-l1-1", navigate).onClick(ev());
    expect(navigate).toHaveBeenCalledWith("/fixture/eng-l1-1");
    expect(window.open).not.toHaveBeenCalled();
  });

  test("a modified click opens a tab by hand, because no href will do it", () => {
    const navigate = jest.fn();
    rowOpenProps("eng-l1-1", navigate).onClick(ev({ ctrlKey: true }));
    expect(navigate).not.toHaveBeenCalled();
    expect(window.open).toHaveBeenCalledWith("/fixture/eng-l1-1", "_blank", "noopener");
  });

  test("MIDDLE CLICK FIRES NO CLICK EVENT, so it needs its own handler", () => {
    // Chrome and Safari emit auxclick and no click for button 1. Handling only onClick
    // would make middle-click work on the anchor boards and silently fail on the table
    // ones, which reads as the site being broken rather than as a limitation.
    const props = rowOpenProps("eng-l1-1", jest.fn());
    props.onAuxClick(ev({ button: 1 }));
    expect(window.open).toHaveBeenCalledWith("/fixture/eng-l1-1", "_blank", "noopener");
  });

  test("a right click is not an open", () => {
    rowOpenProps("eng-l1-1", jest.fn()).onAuxClick(ev({ button: 2 }));
    expect(window.open).not.toHaveBeenCalled();
  });

  test("noopener, so the new tab cannot navigate the one it came from", () => {
    rowOpenProps("eng-l1-1", jest.fn()).onClick(ev({ metaKey: true }));
    expect(window.open.mock.calls[0][2]).toContain("noopener");
  });

  test("no fixture is an inert row, not a handler that throws", () => {
    expect(rowOpenProps(null, jest.fn())).toEqual({});
  });
});
