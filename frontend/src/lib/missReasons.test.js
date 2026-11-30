/**
 * Classifying a miss, tested on the cases that would quietly flatter the side.
 *
 * This feature exists to say WHY a line failed, and every way of getting it wrong makes
 * a team look better than it was:
 *
 *   - Reasons that do not add up to the misses. The breakdown then describes a different
 *     set of games from the record printed directly above it, and the two cannot both be
 *     read.
 *   - "Chased and still missed" absorbed into "pinned back". It is the one shape with no
 *     excuse in it, and losing it turns the panel's most honest row into its most
 *     flattering one.
 *   - A comfortable win read as a quiet game. Both are true of a 3-0 with seven corners;
 *     only one of them explains the other.
 *   - A state split that hides the states with no games. "They have not trailed at the
 *     break all season" is a fact, and a row that vanishes reads like one never asked for.
 *   - A verdict fired off two games, or off a gap of one percentage point.
 */
import {
  COMFORTABLE_MARGIN, MIN_STATE_SAMPLE, PINNED_BY, QUIET_TOTAL, REASONS, STATE_EDGE,
  classifyMiss, hitsByState, missBreakdown, stateVerdict,
} from "./missReasons";

/** A played game. `won` is corners for this side, `conceded` the opponent's. */
const g = (won, conceded, gf, ga, ht_state = "level") =>
  ({ won, conceded, total: won + conceded, gf, ga, ht_state });

describe("why one game missed", () => {
  test("a comfortable win is the reason, even when the game was also quiet", () => {
    // 3-0 with seven corners in it is both. The margin explains the quiet, not the other
    // way round, so precedence has to put it first.
    expect(classifyMiss(g(3, 4, 3, 0))).toBe("comfortable");
    expect(3 + 4).toBeLessThanOrEqual(QUIET_TOTAL);
  });

  test("the margin threshold is two goals, not one", () => {
    expect(classifyMiss(g(3, 5, 2, 0))).toBe("comfortable");
    expect(classifyMiss(g(3, 5, 1, 0))).not.toBe("comfortable");
    expect(COMFORTABLE_MARGIN).toBe(2);
  });

  test("THE HONEST ONE: behind and still short of corners is never 'pinned back'", () => {
    // A side that was losing had every reason to attack. Letting the corner count
    // reclassify that as being pinned would excuse the one miss that has no excuse.
    const losingAndPinned = g(2, 9, 0, 2);
    expect(losingAndPinned.conceded - losingAndPinned.won).toBeGreaterThanOrEqual(PINNED_BY);
    expect(classifyMiss(losingAndPinned)).toBe("chased_and_failed");
  });

  test("pinned back needs the corner count to be lopsided, not merely lost", () => {
    expect(classifyMiss(g(4, 8, 1, 1))).toBe("pinned");
    expect(classifyMiss(g(4, 7, 1, 1))).not.toBe("pinned");
  });

  test("a level, balanced, low-corner game is nothing happening", () => {
    expect(classifyMiss(g(4, 4, 1, 1))).toBe("quiet");
  });

  test("a normal game they just lost the corner count in has no excuse offered", () => {
    expect(classifyMiss(g(4, 7, 1, 1))).toBe("unexplained");
  });

  test("a game missing its fields is unexplained rather than dropped", () => {
    expect(classifyMiss({ won: 3 })).toBe("unexplained");
    expect(classifyMiss({})).toBe("unexplained");
    expect(classifyMiss(null)).toBe("unexplained");
  });
});

describe("the breakdown under the record", () => {
  const GAMES = [
    g(7, 3, 1, 1), g(8, 4, 2, 1), g(6, 5, 0, 0),      // three hits at 6+
    g(3, 4, 3, 0),                                     // comfortable
    g(2, 9, 0, 2),                                     // chased and failed
    g(4, 8, 1, 1),                                     // pinned
    g(4, 4, 1, 1),                                     // quiet
  ];

  test("hits and misses match the line asked for", () => {
    expect(missBreakdown(GAMES, 6)).toMatchObject({ n: 7, hits: 3, misses: 4 });
    // Corners for, in order: 7, 8, 6, 3, 2, 4, 4 — so 4+ clears five of the seven.
    expect(missBreakdown(GAMES, 4)).toMatchObject({ n: 7, hits: 5, misses: 2 });
  });

  test("THE REASONS ADD UP TO THE MISSES, always", () => {
    // If these ever diverge the breakdown is describing a different set of games from
    // the record directly above it, and a reader cannot tell which to believe.
    [3, 4, 5, 6, 7, 8].forEach((line) => {
      const b = missBreakdown(GAMES, line);
      expect(b.reasons.reduce((t, r) => t + r.n, 0)).toBe(b.misses);
      expect(b.hits + b.misses).toBe(b.n);
    });
  });

  test("the commonest reason leads", () => {
    const b = missBreakdown([...GAMES, g(2, 3, 4, 0), g(1, 2, 3, 1)], 6);
    expect(b.reasons[0].key).toBe("comfortable");
    expect(b.reasons[0].n).toBe(3);
  });

  test("every reason carries words a reader can act on", () => {
    missBreakdown(GAMES, 6).reasons.forEach((r) => {
      expect(r.label).toBeTruthy();
      expect(r.blurb).toBeTruthy();
      expect(REASONS[r.key]).toBeTruthy();
    });
  });

  test("no games, or no line, is nothing rather than an empty heading", () => {
    expect(missBreakdown([], 6)).toBe(null);
    expect(missBreakdown(GAMES, null)).toBe(null);
    expect(missBreakdown(undefined, 6)).toBe(null);
  });
});

describe("the record split by half-time state", () => {
  const GAMES = [
    g(8, 3, 1, 1, "trailing"), g(7, 4, 0, 1, "trailing"), g(7, 2, 1, 2, "trailing"),
    g(6, 5, 1, 1, "level"), g(3, 4, 1, 1, "level"),
    g(2, 5, 3, 0, "leading"), g(3, 3, 2, 0, "leading"), g(4, 4, 2, 0, "leading"),
  ];

  test("it splits the way the games actually fell", () => {
    const by = hitsByState(GAMES, 6);
    expect(by.find((r) => r.state === "trailing")).toMatchObject({ n: 3, hits: 3 });
    expect(by.find((r) => r.state === "level")).toMatchObject({ n: 2, hits: 1 });
    expect(by.find((r) => r.state === "leading")).toMatchObject({ n: 3, hits: 0 });
  });

  test("a state with no games is kept, at n: 0", () => {
    // "They have not trailed at the break all season" is a fact about this side. A row
    // that silently disappears looks exactly like one nobody asked for.
    const by = hitsByState(GAMES.filter((m) => m.ht_state !== "trailing"), 6);
    expect(by.find((r) => r.state === "trailing")).toMatchObject({ n: 0, rate: null });
    expect(by).toHaveLength(3);
  });

  test("games with no stored state are left out of every row", () => {
    const by = hitsByState([...GAMES, g(9, 1, 1, 0, null)], 6);
    expect(by.reduce((t, r) => t + r.n, 0)).toBe(GAMES.length);
  });

  test("no usable games is null", () => {
    expect(hitsByState([], 6)).toBe(null);
    expect(hitsByState(GAMES, null)).toBe(null);
  });
});

describe("the sentence that ties it to this fixture", () => {
  const by = hitsByState([
    { won: 8, conceded: 3, gf: 1, ga: 1, ht_state: "trailing" },
    { won: 7, conceded: 4, gf: 0, ga: 1, ht_state: "trailing" },
    { won: 7, conceded: 2, gf: 1, ga: 2, ht_state: "trailing" },
    { won: 2, conceded: 5, gf: 3, ga: 0, ht_state: "leading" },
    { won: 3, conceded: 3, gf: 2, ga: 0, ht_state: "leading" },
    { won: 4, conceded: 4, gf: 2, ga: 0, ht_state: "leading" },
  ], 6);

  test("it fires when the likely state is where this side is strong", () => {
    const v = stateVerdict(by, 0.5, { trailing: 0.5, level: 0.3, leading: 0.2 });
    expect(v).toMatchObject({ state: "trailing", hits: 3, n: 3, direction: "better" });
  });

  test("and when it is where they are weak", () => {
    const v = stateVerdict(by, 0.5, { trailing: 0.2, level: 0.3, leading: 0.5 });
    expect(v).toMatchObject({ state: "leading", direction: "worse" });
  });

  test("it stays quiet when the gap is small", () => {
    // Overall 0.5, trailing 1.0 — but if the side's overall rate were also near 1.0 there
    // would be nothing to say. A panel of hedged sentences gets skipped entirely.
    expect(stateVerdict(by, 0.95, { trailing: 0.6, level: 0.2, leading: 0.2 })).toBe(null);
    expect(STATE_EDGE).toBe(0.15);
  });

  test("it stays quiet on a sample too thin to carry a rate", () => {
    const thin = hitsByState([
      { won: 9, conceded: 2, gf: 0, ga: 1, ht_state: "trailing" },
      { won: 8, conceded: 2, gf: 0, ga: 1, ht_state: "trailing" },
    ], 6);
    expect(stateVerdict(thin, 0.3, { trailing: 0.9, level: 0.05, leading: 0.05 })).toBe(null);
    expect(MIN_STATE_SAMPLE).toBe(3);
  });

  test("no projection, no split, or no rate is null rather than a guess", () => {
    expect(stateVerdict(by, 0.5, null)).toBe(null);
    expect(stateVerdict(null, 0.5, { trailing: 1 })).toBe(null);
    expect(stateVerdict(by, null, { trailing: 1 })).toBe(null);
  });
});
