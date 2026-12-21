import { buttonOptions, MIN_WIDTH, MAX_WIDTH } from "./signInButton";

/**
 * THE BUG THIS PINS. The checkout step's sign-in button rendered as a bare circular G on
 * any screen under 640px, because the variant was chosen from the viewport alone and the
 * icon treatment was written for the header. A giveaway winner hit it on a phone:
 * "Nothing there says to click that button, so it took me a min."
 *
 * The invariant is one line — a labelled button is never icon-only — and it is the one
 * that has to survive somebody later re-reading the header comment and deciding the
 * viewport should decide again.
 */

describe("a labelled button is never icon-only", () => {
  test("not on a phone", () => {
    const o = buttonOptions({ labelled: true, narrow: true });
    expect(o.type).toBeUndefined();
    expect(o.text).toBe("continue_with");
  });

  test("not at any width", () => {
    for (const width of [0, 120, 320, 390, 1200]) {
      const o = buttonOptions({ labelled: true, narrow: true, width });
      expect(o.type).toBeUndefined();
    }
  });

  test("and it is the larger size, because it is a primary action", () => {
    expect(buttonOptions({ labelled: true }).size).toBe("large");
  });
});

describe("the header keeps the treatment it was designed for", () => {
  test("icon-only on a narrow screen", () => {
    const o = buttonOptions({ narrow: true });
    expect(o.type).toBe("icon");
    expect(o.text).toBeUndefined();
  });

  test("worded when there is room", () => {
    const o = buttonOptions({ narrow: false });
    expect(o.text).toBe("continue_with");
    expect(o.type).toBeUndefined();
  });

  test("and is never stretched to a column width it does not have", () => {
    expect(buttonOptions({ narrow: true, width: 320 }).width).toBeUndefined();
    expect(buttonOptions({ narrow: false, width: 320 }).width).toBeUndefined();
  });
});

describe("width is clamped to what Google will accept", () => {
  test("a wide container is capped", () => {
    expect(buttonOptions({ labelled: true, width: 1200 }).width).toBe(MAX_WIDTH);
  });

  test("a narrow one is floored rather than drawn unusably small", () => {
    expect(buttonOptions({ labelled: true, width: 40 }).width).toBe(MIN_WIDTH);
  });

  test("a measurable width is used as given, rounded", () => {
    expect(buttonOptions({ labelled: true, width: 327.4 }).width).toBe(327);
  });

  test("an unmeasured container asks for no width at all", () => {
    // clientWidth is 0 before layout; sending 0 would render a button of no width.
    expect(buttonOptions({ labelled: true, width: 0 }).width).toBeUndefined();
  });
});

test("every variant carries the theme and shape the site uses", () => {
  for (const args of [{}, { narrow: true }, { labelled: true },
                      { labelled: true, narrow: true, width: 300 }]) {
    const o = buttonOptions(args);
    expect(o.theme).toBe("filled_black");
    expect(o.shape).toBe("pill");
  }
});

test("called with nothing it is the header button, not a broken one", () => {
  const o = buttonOptions();
  expect(o.text).toBe("continue_with");
  expect(o.size).toBe("medium");
});
