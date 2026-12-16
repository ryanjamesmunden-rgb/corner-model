import { ordinal, placementHeadline, placementText, topPlacements } from "./placements";

describe("ordinal", () => {
  it("handles the ordinary endings", () => {
    expect(ordinal(1)).toBe("1st");
    expect(ordinal(2)).toBe("2nd");
    expect(ordinal(3)).toBe("3rd");
    expect(ordinal(4)).toBe("4th");
  });

  it("handles the teens, which every naive version gets wrong", () => {
    expect(ordinal(11)).toBe("11th");
    expect(ordinal(12)).toBe("12th");
    expect(ordinal(13)).toBe("13th");
  });

  it("handles the twenties, where the endings come back", () => {
    expect(ordinal(21)).toBe("21st");
    expect(ordinal(22)).toBe("22nd");
    expect(ordinal(112)).toBe("112th");
    expect(ordinal(121)).toBe("121st");
  });

  it("is empty rather than wrong on a non-rank", () => {
    expect(ordinal(0)).toBe("");
    expect(ordinal(-1)).toBe("");
    expect(ordinal(null)).toBe("");
    expect(ordinal("x")).toBe("");
  });
});

describe("placementText", () => {
  it("reads as a sentence", () => {
    expect(placementText({ rank: 2, of: 41, label: "projected corners" }))
      .toBe("2nd of 41 on projected corners");
  });

  it("drops the denominator rather than printing a nonsense one", () => {
    expect(placementText({ rank: 2, of: 0, label: "streaks" })).toBe("2nd on streaks");
    expect(placementText({ rank: 2, label: "streaks" })).toBe("2nd on streaks");
  });

  it("is empty with nothing to say", () => {
    expect(placementText(null)).toBe("");
    expect(placementText({ rank: 2 })).toBe("");
    expect(placementText({ label: "streaks" })).toBe("");
  });
});

describe("topPlacements", () => {
  const list = [
    { board: "streak", label: "streaks", rank: 7, of: 40 },
    { board: "projected", label: "projected corners", rank: 2, of: 41 },
    { board: "perfect", label: "perfect games", rank: 4, of: 23 },
    { board: "mismatch", label: "mismatches", rank: 9, of: 30 },
  ];

  it("puts the strongest claim first", () => {
    expect(topPlacements(list).map((p) => p.board)).toEqual(["projected", "perfect", "streak"]);
  });

  it("caps the list, because the point is to shorten the page", () => {
    // Four chips at the top has replaced one scroll with another.
    expect(topPlacements(list)).toHaveLength(3);
    expect(topPlacements(list, 1)).toHaveLength(1);
  });

  it("drops entries with no rank or no label rather than rendering a blank chip", () => {
    expect(topPlacements([{ board: "x" }, { rank: 3 }, { rank: "n", label: "y" }])).toEqual([]);
  });

  it("does not mutate what it was given", () => {
    const original = [...list];
    topPlacements(list);
    expect(list).toEqual(original);
  });

  it("is empty on nothing", () => {
    expect(topPlacements(null)).toEqual([]);
    expect(topPlacements([])).toEqual([]);
  });
});

describe("placementHeadline", () => {
  it("is the single best claim, not a count of boards", () => {
    // "on 3 boards" is a fact about the site; the reader wants one about the game.
    expect(placementHeadline([{ board: "s", label: "streaks", rank: 7, of: 40 },
                              { board: "p", label: "projected corners", rank: 2, of: 41 }]))
      .toBe("2nd of 41 on projected corners");
  });

  it("is empty when the game is on nothing, which is most games", () => {
    expect(placementHeadline([])).toBe("");
    expect(placementHeadline(null)).toBe("");
  });
});
