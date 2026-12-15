// The suggestion panel, as data a canvas can draw.
//
// WHY THIS IS A SEPARATE MODULE FROM THE RENDERERS. storyImage.js is 4,800 lines of
// canvas work and nothing in it can be tested without a 2D context; what goes ON the
// clip — which rows, in which order, carrying which numbers, and what the clip is
// allowed to claim — is a product decision that should be pinned by a plain test. So
// the shaping lives here and the drawing lives there.
//
// WHAT IT SHARES IS WHAT IS ON SCREEN. The panel has a line picker now, so the clip is
// built from the rows the reader is actually looking at rather than from the panel's own
// suggestions. A reader who drags to `9+` and taps share gets a clip about `9+`.

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** "Sat 14:30" in the viewer's own clock, or null. Kickoffs are stored in UTC. */
export const kickLabel = (iso) => {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return {
    day: d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }),
    time: d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }),
  };
};

/**
 * One row of the clip, from a scored pick.
 *
 * EVERY NUMBER THE PANEL SHOWS, and no number it does not. The clip carries the book
 * price, the model's fair price and probability, the EV, the weaker record and the
 * margin — the same six the row prints — because a shared image that drops the record
 * and keeps the EV is the exact thing the record floor exists to prevent. A clip is
 * read by people who cannot see the page it came from.
 */
export const shareRow = (label, pick) => {
  if (!pick?.market) return null;
  const m = pick.market;
  return {
    group: label,
    label: m.label || "",
    line: num(m.line),
    price: num(pick.price),
    book: m.book_name || null,
    // A typed price travels with the warning attached. The panel flags it on screen and
    // a clip is MORE likely to be acted on than the page, not less.
    typed: !m.book_name && !!m.typed,
    fair: num(m.fair_odds),
    prob: num(m.prob),
    ev: num(pick.ev),
    be: num(pick.be),
    weak: num(pick.weak),
    margin: num(pick.margin),
    run: num(pick.run),
    tier: pick.tier || null,
    // Whether the panel would have suggested this line. Drawn as the tick or its absence,
    // so a clip of a line the floors refuse cannot read as an endorsement.
    ok: !!pick.suggestable,
  };
};

/**
 * The thread for `renderSuggestionStory` / `renderSuggestionWide`, or null.
 *
 * Null rather than an empty thread when there is nothing priced: the share buttons key
 * off this, and a button that produces a clip of three dashes is worse than no button.
 */
export const suggestionThread = (fixture, chosen = []) => {
  const rows = (chosen || [])
    .map((c) => shareRow(c?.row?.label, c?.pick))
    .filter(Boolean);
  if (!rows.length) return null;
  const when = kickLabel(fixture?.date || fixture?.kickoff);
  const home = fixture?.home_name || "";
  const away = fixture?.away_name || "";
  return {
    match: [home, away].filter(Boolean).join(" v "),
    home,
    away,
    league: fixture?.league_name || "",
    leagueId: fixture?.league_id || null,
    day: when?.day || null,
    time: when?.time || null,
    rows,
    // THE CLIP'S OWN HEADLINE: the best row ON THE CLIP, not the panel's. They are the
    // same until a slider moves, and once one has, the clip should lead with what it
    // actually shows.
    lead: rows.filter((r) => r.ok)
      .sort((a, b) => (b.margin ?? -999) - (a.margin ?? -999))[0] || null,
  };
};
