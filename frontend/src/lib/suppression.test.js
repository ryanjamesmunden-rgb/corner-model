import { MIN_GAMES, TIGHT_RATIO, defence, suppression, tight, tightShots } from "./suppression";

// THE FIXTURE THIS WAS BUILT FROM. Benfica v Braga, 14 December, from the live payload
// for por-pl-1575564. The corner figures and the league corner average are measured;
// LEAGUE_SHOTS is an assumed yardstick, since league_avg_shots was added alongside this
// module and is not in a deployed payload yet.
const BENFICA_HOME = { played: 10, against_avg: 2.90, shots_against_avg: 7.40, shots_games: 10 };
const BRAGA_AWAY = { played: 10, against_avg: 3.80, shots_against_avg: 9.80, shots_games: 10 };
const LEAGUE_CORNERS = 4.71;
const LEAGUE_SHOTS = 10.9;

const fixture = (over = {}) => ({
  home: BENFICA_HOME, away: BRAGA_AWAY,
  leagueCorners: LEAGUE_CORNERS, leagueShots: LEAGUE_SHOTS,
  homeName: "Benfica", awayName: "SC Braga",
  ...over,
});

describe("defence", () => {
  it("measures a side against the league at both ends", () => {
    const d = defence(BENFICA_HOME, LEAGUE_CORNERS, LEAGUE_SHOTS);
    expect(d.corners).toBe(2.90);
    expect(d.shots).toBe(7.40);
    expect(d.games).toBe(10);
    expect(d.cornerRatio).toBeCloseTo(0.616, 3);   // 62% of the league
    expect(d.shotRatio).toBeCloseTo(0.679, 3);
  });

  it("keeps the two denominators apart, because shot coverage has gaps", () => {
    // Ten games played, shots recorded in four of them. The corner half is readable and
    // the shot half is not, and neither answer may borrow the other's game count.
    const d = defence({ played: 10, against_avg: 2.9, shots_against_avg: 6.0, shots_games: 4 },
                      LEAGUE_CORNERS, LEAGUE_SHOTS);
    expect(tight(d)).toBe(true);
    expect(tightShots(d)).toBe(null);
  });

  it("reads an absent league average as unmeasurable, not as every team being tight", () => {
    const d = defence(BENFICA_HOME, 0, 0);
    expect(d.cornerRatio).toBe(null);
    expect(d.shotRatio).toBe(null);
    expect(tight(d)).toBe(null);
  });

  it("reads an empty split as unmeasurable, not as a perfect defence", () => {
    // team_split returns against_avg 0 on an empty pool. Zero conceded in zero games is
    // the tightest ratio arithmetic can produce and the least informative.
    const d = defence({ played: 0, against_avg: 0, shots_against_avg: null, shots_games: 0 },
                      LEAGUE_CORNERS, LEAGUE_SHOTS);
    expect(d.cornerRatio).toBe(null);
    expect(tight(d)).toBe(null);
  });

  it("survives a missing split entirely", () => {
    const d = defence(undefined, LEAGUE_CORNERS, LEAGUE_SHOTS);
    expect(d.corners).toBe(null);
    expect(d.games).toBe(0);
    expect(tight(d)).toBe(null);
  });

  it("accepts numeric strings, since JSON has carried both", () => {
    const d = defence({ played: "10", against_avg: "2.9", shots_against_avg: "7.4", shots_games: "10" },
                      LEAGUE_CORNERS, LEAGUE_SHOTS);
    expect(d.corners).toBe(2.9);
    expect(tight(d)).toBe(true);
  });
});

describe("tight", () => {
  it("refuses a venue record thinner than the floor", () => {
    const d = defence({ played: MIN_GAMES - 1, against_avg: 1.0, shots_against_avg: 4.0, shots_games: 4 },
                      LEAGUE_CORNERS, LEAGUE_SHOTS);
    expect(tight(d)).toBe(null);
  });

  it("holds the boundary at the ratio itself", () => {
    const at = defence({ played: 10, against_avg: LEAGUE_CORNERS * TIGHT_RATIO },
                       LEAGUE_CORNERS, LEAGUE_SHOTS);
    const just = defence({ played: 10, against_avg: LEAGUE_CORNERS * TIGHT_RATIO + 0.01 },
                         LEAGUE_CORNERS, LEAGUE_SHOTS);
    expect(tight(at)).toBe(true);
    expect(tight(just)).toBe(false);
  });
});

describe("suppression", () => {
  it("fires on Benfica v Braga, the game it was built from", () => {
    const s = suppression(fixture());
    expect(s).not.toBe(null);
    expect(s.detail).toContain("Benfica concede 2.9 corners at home");
    expect(s.detail).toContain("SC Braga concede 3.8 away");
    expect(s.detail).toContain("league average of 4.7");
  });

  it("does NOT claim shots on that fixture, because only one side is tight on them", () => {
    // Worth pinning, because the game was reported as both sides "averaging less shots".
    // Measured, Benfica face 7.4 at home (68% of the league) but Braga face 9.8 away,
    // which is 90% — ordinary. The corner suppression is real; the shot half is not, and
    // the note must not borrow confidence from a number that does not support it.
    const s = suppression(fixture());
    expect(s.shots).toBe(false);
    expect(s.title).toBe("Both defences suppress corners");
    expect(s.detail).not.toContain("shots");
  });

  it("claims both when both shot records really are tight", () => {
    const quiet = { played: 10, against_avg: 3.80, shots_against_avg: 8.20, shots_games: 10 };
    const s = suppression(fixture({ away: quiet }));
    expect(s.shots).toBe(true);
    expect(s.title).toBe("Both defences suppress corners and shots");
    expect(s.detail).toContain("fewer shots than the league's 10.9");
    expect(s.detail).toContain("7.4 and 8.2");
  });

  it("stays quiet when only one defence is tight", () => {
    // One tight defence is an ordinary matchup. Flagging it would put a caution on half
    // the fixtures on the site, which is the same as flagging none of them.
    const leaky = { played: 10, against_avg: 5.60, shots_against_avg: 12.0, shots_games: 10 };
    expect(suppression(fixture({ away: leaky }))).toBe(null);
    expect(suppression(fixture({ home: leaky }))).toBe(null);
  });

  it("stays quiet when either side's record is too thin to read", () => {
    const thin = { played: 3, against_avg: 2.0, shots_against_avg: 6.0, shots_games: 3 };
    expect(suppression(fixture({ home: thin }))).toBe(null);
    expect(suppression(fixture({ away: thin }))).toBe(null);
  });

  it("stays quiet with no league yardstick", () => {
    expect(suppression(fixture({ leagueCorners: 0 }))).toBe(null);
    expect(suppression(fixture({ leagueCorners: null }))).toBe(null);
  });

  it("reports corners alone when the shots do not agree", () => {
    // Tight on corners, ordinary on shots. A side conceding few corners while shipping
    // plenty of shots is a different animal — so the sentence does not claim both.
    const shotHeavy = { played: 10, against_avg: 3.80, shots_against_avg: 13.5, shots_games: 10 };
    const s = suppression(fixture({ away: shotHeavy }));
    expect(s).not.toBe(null);
    expect(s.shots).toBe(false);
    expect(s.title).toBe("Both defences suppress corners");
    expect(s.detail).not.toContain("shots");
    expect(s.detail).toContain("league average of 4.7");
  });

  it("reports corners alone when shot coverage is missing", () => {
    const noShots = { played: 10, against_avg: 3.80, shots_against_avg: null, shots_games: 0 };
    const s = suppression(fixture({ away: noShots }));
    expect(s.shots).toBe(false);
    expect(s.title).toBe("Both defences suppress corners");
  });

  it("says what to expect, rather than only what is unusual", () => {
    // The note exists because Benfica 9+ read +69% on a game that finished 1-1 at the
    // break. A reader who takes nothing from it but "interesting" is no better off.
    const s = suppression(fixture());
    expect(s.detail).toContain("lower end of the ladder");
  });

  it("survives being called with nothing", () => {
    expect(suppression()).toBe(null);
    expect(suppression({})).toBe(null);
  });

  it("carries both sides' measurements for the component to show", () => {
    const s = suppression(fixture());
    expect(s.home.corners).toBe(2.90);
    expect(s.away.corners).toBe(3.80);
    expect(s.leagueCorners).toBe(4.71);
    expect(s.leagueShots).toBe(10.9);
  });
});
