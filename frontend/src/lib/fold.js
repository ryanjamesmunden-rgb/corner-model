// WHICH SECTIONS OF A FIXTURE PAGE ARE OPEN, and remembering it per reader.
//
// The page measured 11,763px at phone width — 13.1 screens — and 31% of it was the two
// corner ladders, of which only 821px was actual ladder. A first-time reader met eight
// sections before reaching the one that said whether the game was worth their time.
//
// So everything below the ladders folds, and this holds the rule for what starts open.
//
// THE RISK THIS IS BUILT AROUND. The person who knows this page knows it by scroll
// position, and folding it changes their page more than anyone's. So a section the
// reader opens STAYS open on every fixture afterwards: the layout learns rather than
// resetting, and a heavy user ends up back at the page they had within a few games.

const KEY = "cm.fixture.folds";

/**
 * Sections that start open for a reader who has never touched one.
 *
 * "chance" is the forecast and the record, side by side. It leads the page and it opens
 * on arrival: it is the one section a visitor who has never used the site can read, so
 * making them tap to see it is making them tap to find out what the site is.
 *
 * This list held "ladders" until that was checked against the page. No section has that
 * id — the corner ladders were never folded, they render in full — so the default was
 * naming nothing and every fold on the page started closed.
 */
export const OPEN_BY_DEFAULT = Object.freeze(["chance"]);

/**
 * The remembered choices, or {} where storage is unavailable or unreadable.
 *
 * Every access is guarded: a private window, cleared site data, or a quota error all
 * throw here, and a fixture page must not fail over a layout preference.
 */
export const readFolds = (store) => {
  try {
    const raw = (store || window.localStorage).getItem(KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    // A stored value of the wrong shape is ignored rather than spread into state, where
    // `folds[id]` on a string would silently return characters.
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
};

/** Persist one section's state. Returns the new map so callers need not re-read. */
export const writeFold = (id, open, store) => {
  const next = { ...readFolds(store), [id]: !!open };
  try {
    (store || window.localStorage).setItem(KEY, JSON.stringify(next));
  } catch {
    // Storage full or blocked. The fold still works for this page view; it just will not
    // be remembered, which is a smaller failure than refusing to open the section.
  }
  return next;
};

/**
 * Whether a section should render open.
 *
 * An explicit remembered choice wins over the default in BOTH directions — a reader who
 * closed the ladders meant it, and reopening them on the next fixture would be the page
 * arguing with them.
 */
export const isOpen = (id, folds, defaults = OPEN_BY_DEFAULT) => {
  const remembered = (folds || {})[id];
  if (typeof remembered === "boolean") return remembered;
  return (defaults || []).includes(id);
};
