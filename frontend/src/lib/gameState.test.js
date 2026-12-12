import { gameStateBadge, gameStateReasons, GAME_STATE, favouritismChip, oppCornersChip } from "./gameState";

const row = (gs) => ({ fixture_id: "f1", game_state: gs });

describe("the badge", () => {
  test("a chase spot, a parker and an avoid each get one", () => {
    for (const v of ["chase_spot", "caution", "avoid"]) {
      const b = gameStateBadge(row({ verdict: v, reasons: [] }));
      expect(b.verdict).toBe(v);
      expect(b.label).toBe(GAME_STATE[v].label);
    }
  });

  test("neutral gets none — marking the normal case marks every row", () => {
    expect(gameStateBadge(row({ verdict: "neutral", reasons: [] }))).toBeNull();
  });

  test("a total line, and a server from before the label, get none", () => {
    expect(gameStateBadge(row(null))).toBeNull();
    expect(gameStateBadge({ fixture_id: "f1" })).toBeNull();
  });
});

describe("the reasons", () => {
  test("capped so a phone is not mostly caveats", () => {
    const r = row({ verdict: "avoid", reasons: ["a", "b", "c"] });
    expect(gameStateReasons(r)).toEqual(["a", "b"]);
  });

  test("nothing to say is an empty list, not a crash", () => {
    expect(gameStateReasons(row(null))).toEqual([]);
    expect(gameStateReasons(row({ verdict: "neutral" }))).toEqual([]);
  });
});

// The reader's request: "clear fav, slight fav, 50-50 game and slight dog, clear dog.
// Further Corner rating of opponent (high/mid/low)."
describe("favouritism chip", () => {
  const row = (band, gap, bias = 0) => ({
    game_state: { favouritism: { band, gap, corner_bias: bias, label: band, note: "n" } },
  });

  it("shows a chip for each of the five bands", () => {
    for (const b of ["clear_fav", "slight_fav", "even", "slight_dog", "clear_dog"]) {
      expect(favouritismChip(row(b, 0))).not.toBeNull();
    }
  });

  it("flips the sign so positive means THIS side is better", () => {
    // The server sends opponent-minus-us. Printing it raw would label a clear favourite
    // "+2.0 goals a game worse", which is the feature inverted on screen.
    expect(favouritismChip(row("clear_fav", -2.0)).edge).toBe(2.0);
    expect(favouritismChip(row("clear_dog", 2.0)).edge).toBe(-2.0);
  });

  it("is null when the server could not work out a gap", () => {
    expect(favouritismChip({ game_state: {} })).toBeNull();
    expect(favouritismChip({})).toBeNull();
    expect(favouritismChip(null)).toBeNull();
  });

  it("does not colour the strength chip as good or bad news", () => {
    // Being a big favourite is a fact about the game, not a verdict on the bet. Green
    // and amber mean edge and caution everywhere else here.
    for (const b of ["clear_fav", "clear_dog"]) {
      expect(favouritismChip(row(b, 0)).cls).not.toMatch(/emerald|amber|red/);
    }
  });
});

describe("opponent corner rating", () => {
  const row = (rating) => ({
    game_state: { opponent_corners: { rating, label: "l", conceded: 6, league_avg: 5 } },
  });

  it("marks a leaky and a tight opponent", () => {
    expect(oppCornersChip(row("high")).label).toMatch(/leaky/i);
    expect(oppCornersChip(row("low")).label).toMatch(/tight/i);
  });

  it("says nothing about an average one", () => {
    // Marking the ordinary case marks every row.
    expect(oppCornersChip(row("mid"))).toBeNull();
  });

  it("is null before the league average has been synced", () => {
    expect(oppCornersChip({ game_state: { opponent_corners: null } })).toBeNull();
  });

  it("shows the two numbers it compared", () => {
    expect(oppCornersChip(row("high")).title).toContain("6");
    expect(oppCornersChip(row("high")).title).toContain("5");
  });
});
