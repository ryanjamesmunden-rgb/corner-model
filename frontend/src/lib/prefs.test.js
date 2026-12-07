import { ACCENTS, DEFAULTS, applyAccent, isDefault, load, normalise, save } from "./prefs";
import {
  FORMATS, formatOdds, oddsTitle, toAmerican, toFraction,
} from "./oddsFormat";
import {
  CURRENCIES, formatMoney, formatUnits, moneyOn, returnsAt, stakeCost, symbolFor,
  unitsToMoney, unitsWithMoney,
} from "./money";

const store = () => {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
  };
};

// ───────────────────────────── odds format ─────────────────────────────
describe("odds format", () => {
  it("leaves decimal alone, because decimal is the source of truth", () => {
    expect(formatOdds(1.91)).toBe("1.91");
    expect(formatOdds(2, "decimal")).toBe("2.00");
  });

  it("converts the prices a board actually shows", () => {
    expect(formatOdds(1.5, "fractional")).toBe("1/2");
    expect(formatOdds(2, "fractional")).toBe("1/1");
    expect(formatOdds(3, "fractional")).toBe("2/1");
    expect(formatOdds(1.91, "fractional")).toBe("10/11");
  });

  it("snaps to the printed ladder rather than inventing a fraction", () => {
    // 2.47 is 147/100 exactly, which is arithmetically right and a price nobody quotes
    const f = toFraction(2.47);
    expect(f.text).toBe("3/2");
    expect(f.exact).toBe(false);
  });

  it("knows when a fraction is exact and does not hedge it", () => {
    expect(toFraction(1.5).exact).toBe(true);
    expect(toFraction(3).exact).toBe(true);
  });

  it("says the decimal in the title when the fraction was snapped", () => {
    expect(oddsTitle(2.47, "fractional")).toMatch(/2\.47 decimal/);
    expect(oddsTitle(2.47, "fractional")).toMatch(/nearest printed fraction/);
    // an exact one needs no apology
    expect(oddsTitle(1.5, "fractional")).not.toMatch(/nearest/);
    // and decimal needs no title at all
    expect(oddsTitle(1.91, "decimal")).toBe("");
  });

  it("converts American, with evens on the underdog side by convention", () => {
    expect(toAmerican(2)).toBe("+100");
    expect(toAmerican(3)).toBe("+200");
    expect(toAmerican(1.5)).toBe("-200");
    expect(toAmerican(1.91)).toBe("-110");
  });

  it("gives a slot something to hold for junk rather than NaN", () => {
    for (const f of FORMATS) {
      for (const bad of [null, undefined, "", "abc", 0, 1, -2, NaN]) {
        expect(formatOdds(bad, f)).toBe("—");
      }
    }
  });

  it("round-trips every ladder rung back to its own fraction", () => {
    // the property that matters: a price written as a fraction must not drift when the
    // reader switches format and back
    for (const [n, d] of [[1, 2], [8, 15], [4, 5], [1, 1], [11, 8], [2, 1], [5, 1]]) {
      const dec = n / d + 1;
      expect(toFraction(dec).text).toBe(`${n}/${d}`);
      expect(toFraction(dec).exact).toBe(true);
    }
  });
});

// ───────────────────────────── money ─────────────────────────────
describe("units in money", () => {
  const prefs = { currency: "GBP", unitStake: "25" };

  it("is off until there is both a currency and a stake", () => {
    expect(moneyOn({ currency: "GBP", unitStake: "" })).toBe(false);
    expect(moneyOn({ currency: "", unitStake: "25" })).toBe(false);
    expect(moneyOn({ currency: "GBP", unitStake: "0" })).toBe(false);
    expect(moneyOn({ currency: "GBP", unitStake: "-5" })).toBe(false);
    expect(moneyOn(prefs)).toBe(true);
    expect(moneyOn(null)).toBe(false);
  });

  it("multiplies by the reader's own stake with no exchange rate anywhere", () => {
    expect(unitsToMoney(2, prefs)).toBe(50);
    expect(unitsToMoney(-1.5, prefs)).toBe(-37.5);
  });

  it("is null rather than zero when money is off", () => {
    expect(unitsToMoney(2, { currency: "", unitStake: "" })).toBeNull();
  });

  it("signs the figure, because most of them are a profit or a loss", () => {
    expect(formatMoney(50, prefs)).toBe("+£50");
    expect(formatMoney(-37.5, prefs)).toBe("−£38");   // a summary figure rounds
    expect(formatMoney(0, prefs)).toBe("£0.00");
  });

  it("keeps the pence on an EXACT amount, where rounding would be checkably wrong", () => {
    // "returns £48" on a slip that pays £47.75 is a figure somebody can hold against
    // their account statement and find wrong
    expect(returnsAt(1, 1.91, prefs)).toBe("£47.75");
    // ...and drops them when there are none, rather than printing £75.00
    expect(stakeCost(3, prefs)).toBe("£75");
  });

  it("drops the pence on a big figure and keeps them on a small one", () => {
    expect(formatMoney(412.5, prefs)).toBe("+£413");
    expect(formatMoney(4.25, prefs)).toBe("+£4.25");
  });

  it("leads with units and puts money in brackets", () => {
    expect(unitsWithMoney(12.4, prefs)).toBe("+12.4u (+£310)");
  });

  it("shows units alone when money is off", () => {
    expect(unitsWithMoney(12.4, { currency: "", unitStake: "" })).toBe("+12.4u");
  });

  it("does not sign a stake, which is not a profit", () => {
    expect(stakeCost(3, prefs)).toBe("£75");
  });

  it("refuses a return it cannot work out", () => {
    expect(returnsAt(1, 1, prefs)).toBeNull();
    expect(returnsAt(1, null, prefs)).toBeNull();
    expect(returnsAt(null, 1.91, prefs)).toBeNull();
  });

  it("formats units on their own", () => {
    expect(formatUnits(12.4)).toBe("+12.4u");
    expect(formatUnits(-3)).toBe("−3u");
    expect(formatUnits(0)).toBe("0u");
    expect(formatUnits(null)).toBeNull();
  });

  it("knows every currency it offers", () => {
    for (const c of CURRENCIES) expect(symbolFor(c.code)).toBeTruthy();
    expect(symbolFor("XXX")).toBe("");
  });
});

// ───────────────────────────── the store ─────────────────────────────
describe("preferences", () => {
  it("round-trips through storage", () => {
    const s = store();
    save({ oddsFormat: "fractional", currency: "EUR", unitStake: "10", accent: "rose" }, s);
    expect(load(s)).toEqual({
      oddsFormat: "fractional", currency: "EUR", unitStake: "10", accent: "rose",
    });
  });

  it("falls back to the defaults for anything storage should not be trusted with", () => {
    // storage survives deploys, so it holds whatever older builds wrote
    expect(normalise({ oddsFormat: "runes" }).oddsFormat).toBe("decimal");
    expect(normalise({ accent: "chartreuse" }).accent).toBe("cyan");
    expect(normalise({ unitStake: "-5" }).unitStake).toBe("");
    expect(normalise({ unitStake: "abc" }).unitStake).toBe("");
    expect(normalise({ unitStake: "0" }).unitStake).toBe("");
    expect(normalise(null)).toEqual(DEFAULTS);
    expect(normalise("nonsense")).toEqual(DEFAULTS);
  });

  it("never invents a stake, because a guess looks like a claim about a bankroll", () => {
    expect(DEFAULTS.unitStake).toBe("");
    expect(DEFAULTS.currency).toBe("");
    expect(moneyOn(DEFAULTS)).toBe(false);
  });

  it("survives corrupt stored JSON", () => {
    const s = store();
    s.setItem("cm_prefs", "{not json");
    expect(load(s)).toEqual(DEFAULTS);
  });

  it("survives storage throwing, as in a private window", () => {
    const boom = {
      getItem: () => { throw new Error("blocked"); },
      setItem: () => { throw new Error("blocked"); },
    };
    expect(load(boom)).toEqual(DEFAULTS);
    expect(save(DEFAULTS, boom)).toBe(false);
    expect(load(null)).toEqual(DEFAULTS);
  });

  it("knows whether anything was changed", () => {
    expect(isDefault(DEFAULTS)).toBe(true);
    expect(isDefault({ ...DEFAULTS, accent: "rose" })).toBe(false);
  });
});

describe("the accent", () => {
  it("writes one variable, which is the whole mechanism", () => {
    const set = jest.fn();
    const doc = { documentElement: { style: { setProperty: set } } };
    applyAccent("rose", doc);
    expect(set).toHaveBeenCalledWith("--primary", "347 89% 61%");
    // the focus ring follows, which is the tell when a theme is done by hand
    expect(set).toHaveBeenCalledWith("--ring", "347 89% 61%");
  });

  it("falls back to the brand colour for an unknown accent", () => {
    const set = jest.fn();
    applyAccent("chartreuse", { documentElement: { style: { setProperty: set } } });
    expect(set).toHaveBeenCalledWith("--primary", ACCENTS[0].hsl);
  });

  it("does not throw without a document", () => {
    expect(applyAccent("cyan", null)).toBe(false);
    expect(applyAccent("cyan", {})).toBe(false);
  });

  it("offers accents that are all distinct and well formed", () => {
    const ids = ACCENTS.map((a) => a.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const a of ACCENTS) expect(a.hsl).toMatch(/^\d+ \d+% \d+%$/);
  });
});
