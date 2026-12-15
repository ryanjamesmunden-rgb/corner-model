// WHEN BOTH DEFENCES SUPPRESS CORNERS, AND NEITHER SIDE'S OWN RECORD SAYS SO.
//
// THE GAME THIS COMES FROM. Benfica v Braga, 14 December. Benfica's home record is as
// strong as a corner record gets — 9.7 corners a game, clearing their line in 16 of 19
// home games — and the model made 9+ worth +69%. At half-time it was 1-1 on corners.
//
// Nothing in either side's attacking record predicted that. What did was the other
// column, which no panel on the site was reading:
//
//     league average, corners won per side     4.71
//     Benfica concede AT HOME                  2.90      62% of the league
//     Braga concede AWAY                       3.80      81% of the league
//
// Both defences give up fewer corners than the league does, at the exact venues they are
// about to play. A side that takes 9.7 a game at home meets a side that has allowed 3.8
// a game away, and the result lands nearer the second number than the first. Shots say
// the same: Benfica face 7.4 at home, Braga 9.8 away.
//
// WHY THE SUGGESTION PANEL DOES NOT ALREADY COVER THIS. That panel checks both ends OF A
// RUNG — how often this side reached the line, how often that side shipped it — and
// refuses a rung the opponent's record contradicts. It is per-line and it bites late: it
// kills 9+ and leaves 4+ alone. This is the fixture-level version, and it is a NOTE
// rather than a veto, because a suppressed game still has lines worth taking. They sit
// lower down the ladder than either side's own record suggests.
//
// READS THE SPLITS, NOT THE GAME LIST. `recent` rows carry corners but no shots, so the
// averages come off `splits[venue][window]`, which the fixture payload already computes:
// `against_avg` over `played` games, `shots_against_avg` over `shots_games` (a separate
// count, because the provider's shot coverage has gaps and the split keeps the two
// denominators apart rather than dragging an average toward zero).

const num = (v) =>
  typeof v === "number" && Number.isFinite(v) ? v
    : (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v)) ? Number(v) : null);

//: How far below the league a side has to sit before it counts as suppressing. 0.85 is
//: the ratio game_state.py uses for a "tight" opponent, so the chip on the value board
//: and this note cannot call the same defence different things.
export const TIGHT_RATIO = 0.85;

//: Fewer games than this and a venue average is not an average. Five is the floor the
//: rest of the site uses for a venue record (PROFILE_MIN_GAMES).
export const MIN_GAMES = 5;

/**
 * One side's defensive record at the venue it is about to play.
 *
 * `split` is a `splits[venue][window]` object. Corners and shots are measured against
 * their own game counts, and either half can be missing without taking the other with it.
 */
export const defence = (split, leagueCorners, leagueShots) => {
  const s = split || {};
  const corners = num(s.against_avg);
  const shots = num(s.shots_against_avg);
  const games = num(s.played) ?? 0;
  const shotGames = num(s.shots_games) ?? 0;
  const lc = num(leagueCorners);
  const ls = num(leagueShots);
  return {
    games,
    shotGames,
    corners,
    shots,
    // A ratio against the league, or null where either half is missing. A zero league
    // average means the data is absent, not that the league plays goalless — so it reads
    // as unmeasurable rather than as every team being tight. Same for a zero game count:
    // team_split returns against_avg 0 on an empty pool, which is not a tight defence.
    cornerRatio: corners === null || !lc || games < 1 ? null : corners / lc,
    shotRatio: shots === null || !ls || shotGames < 1 ? null : shots / ls,
  };
};

/** Is this side's venue defence tight on corners? Null where it cannot be measured. */
export const tight = (d) =>
  !d || d.games < MIN_GAMES || d.cornerRatio === null ? null : d.cornerRatio <= TIGHT_RATIO;

/** The same question for shots, which needs its own game count. */
export const tightShots = (d) =>
  !d || d.shotGames < MIN_GAMES || d.shotRatio === null ? null : d.shotRatio <= TIGHT_RATIO;

const one = (v) => (v === null ? "?" : v.toFixed(1));

/**
 * The note, or null when there is nothing to say.
 *
 * Fires only when BOTH sides are tight on corners — one tight defence is an ordinary
 * matchup, and flagging it would put a caution on half the fixtures on the site. Shots
 * are reported when they agree and left out when they do not, rather than argued around:
 * corners are what this page is about, and a side that concedes few corners while
 * shipping plenty of shots is a different animal, not worth describing in one sentence.
 */
export const suppression = ({ home, away, leagueCorners, leagueShots,
                              homeName = "Home", awayName = "Away" } = {}) => {
  const h = defence(home, leagueCorners, leagueShots);
  const a = defence(away, leagueCorners, leagueShots);
  if (tight(h) !== true || tight(a) !== true) return null;

  const bothShots = tightShots(h) === true && tightShots(a) === true;
  const lc = num(leagueCorners);
  const ls = num(leagueShots);

  return {
    home: h,
    away: a,
    leagueCorners: lc,
    leagueShots: ls,
    shots: bothShots,
    // The sentence is built here so no component can phrase it a second way.
    title: bothShots
      ? "Both defences suppress corners and shots"
      : "Both defences suppress corners",
    detail:
      `${homeName} concede ${one(h.corners)} corners at home and ${awayName} concede `
      + `${one(a.corners)} away, against a league average of ${one(lc)}`
      + (bothShots
        ? `. Both also face fewer shots than the league's ${one(ls)} — `
          + `${one(h.shots)} and ${one(a.shots)}.`
        : ".")
      + " Each side's own corner record was built against defences that give up more"
      + " than this one will, so expect the count nearer the lower end of the ladder.",
  };
};
