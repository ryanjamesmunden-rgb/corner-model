/**
 * The pure arithmetic behind the story cards.
 *
 * Most of storyImage.js is drawing, which is checked by rendering a card and reading it
 * back (tools/render_story.mjs). What CAN be pinned here is the maths the drawing rests
 * on, and a number that is wrong on a published graphic is wrong everywhere it was shared.
 */
import { recentRate, renderStatReel } from "./storyImage.js";


describe("the wide card's recency pills", () => {
  // The headline fraction says how often across the whole window; it cannot say whether
  // the run is still going. A 9/10 built on a streak that ended four games ago is a
  // different proposition from one that is live.
  const vals = [1, 1, 1, 9, 9, 9, 9, 9, 9, 9];   // oldest first: cold start, hot finish

  test("it counts the LAST n, not the first", () => {
    expect(recentRate(vals, 5, 5)).toEqual({ n: 5, hits: 5, pct: 100 });
    expect(recentRate(vals, 5, 10)).toEqual({ n: 10, hits: 7, pct: 70 });
  });

  test("a window the pool cannot fill is null, not a short answer", () => {
    // "L20" over twelve games would be a label making a claim the data cannot.
    expect(recentRate(vals, 5, 20)).toBeNull();
    expect(recentRate([], 5, 5)).toBeNull();
  });

  test("the line is the threshold, inclusive", () => {
    expect(recentRate([4, 4, 4, 4, 4], 4, 5).hits).toBe(5);
    expect(recentRate([3, 3, 3, 3, 3], 4, 5).hits).toBe(0);
  });

  test("nonsense in, null out", () => {
    expect(recentRate(null, 4, 5)).toBeNull();
    expect(recentRate([1, 2, 3], 4, 0)).toBeNull();
  });
});


// ---------------------------------------------------------------------------------------
// The daily fact reel.
//
// Drawing is checked by rendering (tools/render_story.mjs --kind fact), as everything else
// in this file is. What is pinned here is the ONE piece of arithmetic the drawing rests on
// — whether the hero counts or reveals — because getting it wrong is silent: a card whose
// hero is "15/15" would animate to "15" and then snap, and nobody reviewing a 4-second
// clip catches the frame where it did that.
describe("renderStatReel's hero", () => {
  /** A canvas that records what was drawn instead of drawing it. */
  const spyCanvas = () => {
    const drawn = [];
    const ctx = {
      drawn,
      fillStyle: "", font: "", textAlign: "", textBaseline: "", letterSpacing: "",
      globalAlpha: 1,
      fillRect: () => {},
      fillText: (t) => drawn.push(String(t)),
      measureText: (t) => ({ width: String(t).length * 18 }),
      createRadialGradient: () => ({ addColorStop: () => {} }),
      createLinearGradient: () => ({ addColorStop: () => {} }),
      beginPath: () => {}, arc: () => {}, fill: () => {}, moveTo: () => {},
      lineTo: () => {}, stroke: () => {}, closePath: () => {}, save: () => {},
      restore: () => {}, translate: () => {}, rotate: () => {}, scale: () => {},
    };
    return { width: 0, height: 0, getContext: () => ctx, _ctx: ctx };
  };

  const draw = (card, progress) => {
    const c = spyCanvas();
    const ok = renderStatReel(c, { card, progress });
    return { ok, drawn: c._ctx.drawn };
  };

  const haul = { hero: "8.7", unit: "corners a game", headline: "More than anyone",
                 detail: "Heracles", meta: ["17 games"], tone: "solid" };

  test("a bare number counts UP to itself and arrives exactly", () => {
    const mid = draw(haul, 0.35).drawn;
    const end = draw(haul, 1).drawn;
    // The final frame carries the real figure; a mid frame carries a smaller one.
    expect(end).toContain("8.7");
    expect(mid).not.toContain("8.7");
    const counting = mid.find((t) => /^\d+\.\d$/.test(t));
    expect(Number(counting)).toBeGreaterThan(0);
    expect(Number(counting)).toBeLessThan(8.7);
  });

  test("it keeps the decimal places the card chose, never its own", () => {
    // "21" must not count through "18.4" — the caption says 21 and the clip has to agree.
    const mid = draw({ ...haul, hero: "21" }, 0.4).drawn;
    expect(mid.some((t) => /^\d+$/.test(t) && t !== "21")).toBe(true);
    expect(mid.some((t) => /^\d+\.\d/.test(t))).toBe(false);
  });

  test("a hero that is NOT one number reveals whole, never half-counted", () => {
    // Counting "15/15" or "6.8 : 0.6" would animate one side of a comparison while the
    // other sat still, which reads as a rendering fault rather than as emphasis.
    for (const hero of ["15/15", "6.8 : 0.6", "+2.4"]) {
      for (const p of [0.2, 0.35, 0.6, 1]) {
        const { drawn } = draw({ ...haul, hero }, p);
        expect(drawn.filter((t) => t === hero).length).toBe(1);
      }
    }
  });

  test("the denominator is on the finished frame", () => {
    // A clip that drops the population makes a bigger claim than the post it came from,
    // and the last frame is the one people screenshot.
    expect(draw(haul, 1).drawn).toContain("17 games");
  });

  test("no card is false, not a blank clip", () => {
    expect(draw(null, 1).ok).toBe(false);
    expect(draw({ hero: "" }, 1).ok).toBe(false);
  });
});
