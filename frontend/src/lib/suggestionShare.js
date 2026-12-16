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
/**
 * The games behind the hit rate, graded against THIS line.
 *
 * WHY THE GAMES AND NOT JUST THE PERCENTAGE. "Lands in 70%" is a claim; the ten games it
 * came from are the evidence, and a reader deciding in a Telegram scroll has no way to
 * check the first. It is also the honest direction to fail in: a 7-of-10 made of three
 * blowouts and seven near-misses looks very different written out than it does rounded.
 *
 * GRADED AT `ceil(line)`, the same rule `score()` uses, because a strip that disagreed
 * with the percentage printed above it would be worse than no strip at all.
 *
 * `result` is the match result from the listed side's point of view, so a reader can see
 * whether the line only lands when they are chasing. Null where goals are not on record
 * rather than guessed from the corner count.
 */
export const shareGames = (games, line, limit = 10) => {
  const at = num(line) === null ? null : Math.ceil(num(line));
  if (at === null) return [];
  return (games || []).slice(0, limit).map((g) => {
    const v = num(g?.v);
    const gf = num(g?.gf);
    const ga = num(g?.ga);
    return {
      v,
      hit: v === null ? null : v >= at,
      opponent: g?.opponent || "",
      home: !!g?.home,
      result: gf === null || ga === null ? null
        : (gf > ga ? "W" : gf < ga ? "L" : "D"),
      gf,
      ga,
    };
  });
};

/** `{W: {hit, n}, D: …, L: …}` — did the line only land when they were chasing? */
export const byResult = (games = []) => {
  const out = { W: { hit: 0, n: 0 }, D: { hit: 0, n: 0 }, L: { hit: 0, n: 0 } };
  for (const g of games) {
    if (!g?.result || !out[g.result] || g.hit === null) continue;
    out[g.result].n += 1;
    if (g.hit) out[g.result].hit += 1;
  }
  return out;
};

export const shareRow = (label, pick, games = []) => {
  if (!pick?.market) return null;
  const m = pick.market;
  const played = shareGames(games, m.line);
  return {
    games: played,
    byResult: byResult(played),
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
    .map((c) => shareRow(c?.row?.label, c?.pick, c?.row?.games))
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
