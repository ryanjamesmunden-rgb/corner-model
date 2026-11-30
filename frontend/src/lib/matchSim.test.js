/**
 * The scoreline model, tested on the things that would print a confident wrong number.
 *
 * A simulator does not crash when it is wrong — it renders a tidy "most likely 1-1, 23%"
 * and someone bets on it. The failures pinned here are the ones that look fine:
 *
 *   - A match with no first-half score counted as a goalless first half. That halves the
 *     half-time rate and turns "likely to be chasing" into "likely to be level".
 *   - A first-half rate above the full-time rate. The second half then has a negative
 *     expectancy and every grid built from it is nonsense.
 *   - Percentages that do not sum. The tail past MAX_GOALS is dropped, so anything the
 *     page prints as a set of three must be renormalised or it visibly fails to add up.
 *   - The home/away perspective flipped. Reading "trailing" for the side that is leading
 *     inverts the one conclusion the whole feature exists to support.
 *   - A thin sample treated as a rate. Goals are rarer than corners; five games is noise.
 */
import {
  MAX_GOALS, MIN_GOAL_GAMES, flipStates, goalRates, gridTotal, matchLambdas, observedStates,
  outcomes, poisson, scoreGrid, stateChances, topScorelines,
} from "./matchSim";

/** A played game: full-time and half-time scores, plus the corner fields it ships with. */
const g = (gf, ga, fhGf, fhGa, over = {}) => ({
  gf, ga, fh_gf: fhGf, fh_ga: fhGa, won: 5, conceded: 4, total: 9,
  date: "2026-09-01T15:00:00Z", opponent: "X", home: true,
  ht_state: fhGf > fhGa ? "leading" : fhGf === fhGa ? "level" : "trailing", ...over,
});

/** Ten games: 2 scored, 1 conceded, half of each by the break. */
const TEN = Array.from({ length: 10 }, () => g(2, 1, 1, 0.5));
/** Ten the other way round. */
const TEN_POOR = Array.from({ length: 10 }, () => g(1, 2, 0.5, 1));

describe("the rates the grid is built from", () => {
  test("a game with no first-half score is dropped, not read as nil-nil", () => {
    // THE BUG THIS PINS. Counting an unbackfilled row as 0-0 at the break drags the
    // first-half rate toward zero and makes every side look likelier to be level.
    const mixed = [...TEN, ...Array.from({ length: 10 }, () => g(2, 1, null, null))];
    expect(goalRates(mixed).n).toBe(10);
    expect(goalRates(mixed).fhGf).toBeCloseTo(1, 6);
  });

  test("a thin sample is no rate at all", () => {
    expect(goalRates(TEN.slice(0, MIN_GOAL_GAMES - 1))).toBe(null);
    expect(goalRates(TEN.slice(0, MIN_GOAL_GAMES))).not.toBe(null);
    expect(goalRates([])).toBe(null);
    expect(goalRates(undefined)).toBe(null);
  });

  test("each side's expectancy weighs its attack against the other's defence", () => {
    // Home scores 2 at home, away concedes 2 away -> 2. Away scores 1, home concedes 1 -> 1.
    const { full } = matchLambdas(TEN, TEN_POOR);
    expect(full.home).toBeCloseTo(2, 6);
    expect(full.away).toBeCloseTo(1, 6);
  });

  test("one side short of a sample means no model, rather than half of one", () => {
    expect(matchLambdas(TEN, TEN_POOR.slice(0, 3))).toBe(null);
  });

  test("a first-half rate can never exceed the full-time rate", () => {
    // A feed disagreeing with itself would otherwise give the second half a NEGATIVE
    // expectancy, and everything downstream of that is nonsense rendered as percentages.
    const odd = Array.from({ length: 10 }, () => g(1, 1, 3, 3));
    const { full, firstHalf } = matchLambdas(odd, odd);
    expect(firstHalf.home).toBeLessThanOrEqual(full.home);
    expect(firstHalf.away).toBeLessThanOrEqual(full.away);
  });
});

describe("the grid", () => {
  test("poisson is a distribution and sums to one", () => {
    let t = 0;
    for (let k = 0; k <= 30; k += 1) t += poisson(k, 1.4);
    expect(t).toBeCloseTo(1, 6);
  });

  test("a zero rate puts everything on nil", () => {
    expect(poisson(0, 0)).toBe(1);
    expect(poisson(1, 0)).toBe(0);
  });

  test("it loses only the far tail", () => {
    // The dropped tail is what every renormalisation below exists to correct for. If this
    // ever gets large, the page is printing scorelines from a grid that is mostly missing.
    expect(gridTotal(scoreGrid(1.6, 1.2))).toBeGreaterThan(0.999);
    expect(scoreGrid(1.6, 1.2)).toHaveLength(MAX_GOALS + 1);
  });
});

describe("who is chasing", () => {
  test("the three chances sum to 100 despite the dropped tail", () => {
    const s = stateChances(scoreGrid(1.9, 1.1));
    expect(s.leading + s.level + s.trailing).toBeCloseTo(1, 9);
  });

  test("the stronger side is likelier to be leading", () => {
    const s = stateChances(scoreGrid(1.8, 0.6));
    expect(s.leading).toBeGreaterThan(s.trailing);
  });

  test("evenly matched sides are symmetric", () => {
    const s = stateChances(scoreGrid(1.3, 1.3));
    expect(s.leading).toBeCloseTo(s.trailing, 9);
  });

  test("THE PERSPECTIVE: flipping swaps leading and trailing and leaves level alone", () => {
    // Reading the home grid as the away side inverts the one conclusion this supports.
    const s = stateChances(scoreGrid(1.8, 0.6));
    const f = flipStates(s);
    expect(f.trailing).toBe(s.leading);
    expect(f.leading).toBe(s.trailing);
    expect(f.level).toBe(s.level);
  });

  test("level is the likeliest state at realistic first-half rates", () => {
    // Sanity against reality rather than against a threshold: first-half goal rates sit
    // around 0.5-0.8 a side, and across that whole range being level at the break is the
    // single most likely outcome. An earlier version asserted level > 0.4, which lands
    // exactly on 0.400 at 0.7 v 0.6 — a true claim about the model pinned at the one
    // point where it is neither true nor false.
    [[0.5, 0.4], [0.6, 0.5], [0.7, 0.6], [0.8, 0.7]].forEach(([h, a]) => {
      const s = stateChances(scoreGrid(h, a));
      expect(s.level).toBeGreaterThan(s.leading);
      expect(s.level).toBeGreaterThan(s.trailing);
    });
  });
});

describe("what it prints", () => {
  test("the likeliest scorelines come back in order and renormalised", () => {
    const top = topScorelines(scoreGrid(1.4, 1.1), 5);
    expect(top).toHaveLength(5);
    expect(top[0].p).toBeGreaterThanOrEqual(top[4].p);
    expect(top[0]).toMatchObject({ home: expect.any(Number), away: expect.any(Number) });
    top.forEach((s) => expect(s.p).toBeLessThan(1));
  });

  test("result chances sum to 100", () => {
    const o = outcomes(scoreGrid(1.5, 1.2));
    expect(o.home + o.draw + o.away).toBeCloseTo(1, 9);
  });

  test("both-to-score and over 2.5 move the right way with the rates", () => {
    const low = outcomes(scoreGrid(0.6, 0.5));
    const high = outcomes(scoreGrid(2.2, 1.9));
    expect(high.btts).toBeGreaterThan(low.btts);
    expect(high.over25).toBeGreaterThan(low.over25);
  });
});

describe("what actually happened", () => {
  test("the record is counted from the stored state, not recomputed", () => {
    const o = observedStates([...TEN, ...TEN_POOR]);
    expect(o).toEqual({ n: 20, leading: 10, level: 0, trailing: 10 });
  });

  test("games with no stored state are not counted as level", () => {
    expect(observedStates([g(1, 1, 0, 0, { ht_state: null }), ...TEN]).n).toBe(10);
  });

  test("nothing stored is null rather than three zeroes", () => {
    expect(observedStates([])).toBe(null);
  });
});
