import { OPEN_BY_DEFAULT, isOpen, readFolds, writeFold } from "./fold";

/** A localStorage stand-in that can be made to misbehave the ways a real one does. */
const fakeStore = (initial = {}, { throwOnGet = false, throwOnSet = false } = {}) => {
  let data = { ...initial };
  return {
    getItem: (k) => { if (throwOnGet) throw new Error("blocked"); return k in data ? data[k] : null; },
    setItem: (k, v) => { if (throwOnSet) throw new Error("quota"); data[k] = v; },
    _raw: () => data,
  };
};

describe("readFolds", () => {
  it("reads back what was written", () => {
    const s = fakeStore();
    writeFold("mismatch", true, s);
    expect(readFolds(s)).toEqual({ mismatch: true });
  });

  it("is empty when nothing has been stored", () => {
    expect(readFolds(fakeStore())).toEqual({});
  });

  it("survives storage that throws, which a private window does", () => {
    // A fixture page must not fail over a layout preference.
    expect(readFolds(fakeStore({}, { throwOnGet: true }))).toEqual({});
  });

  it("ignores a stored value of the wrong shape", () => {
    // `folds[id]` on a string would silently return characters, and "t" is truthy.
    expect(readFolds(fakeStore({ "cm.fixture.folds": '"nonsense"' }))).toEqual({});
    expect(readFolds(fakeStore({ "cm.fixture.folds": "[1,2]" }))).toEqual({});
    expect(readFolds(fakeStore({ "cm.fixture.folds": "not json" }))).toEqual({});
  });
});

describe("writeFold", () => {
  it("keeps the other sections", () => {
    const s = fakeStore();
    writeFold("a", true, s);
    writeFold("b", false, s);
    expect(readFolds(s)).toEqual({ a: true, b: false });
  });

  it("stores a boolean, whatever it was handed", () => {
    const s = fakeStore();
    writeFold("a", "yes", s);
    expect(readFolds(s)).toEqual({ a: true });
  });

  it("still returns the new state when storage refuses to save it", () => {
    // Storage full or blocked: the fold works for this page view, it just is not
    // remembered. Refusing to open the section would be the bigger failure.
    const s = fakeStore({}, { throwOnSet: true });
    expect(writeFold("a", true, s)).toEqual({ a: true });
  });
});

describe("isOpen", () => {
  it("opens the sections that lead the page", () => {
    expect(isOpen("ladders", {})).toBe(true);
    expect(OPEN_BY_DEFAULT).toContain("ladders");
  });

  it("keeps everything else shut for a reader who has touched nothing", () => {
    expect(isOpen("mismatch", {})).toBe(false);
    expect(isOpen("does-it-land", {})).toBe(false);
  });

  it("remembers an opened section", () => {
    // The layout learns: a heavy user is back at the page they had within a few games.
    expect(isOpen("mismatch", { mismatch: true })).toBe(true);
  });

  it("remembers a CLOSED default too, rather than arguing with the reader", () => {
    // Reopening something they deliberately shut on every subsequent fixture is the
    // page overruling them.
    expect(isOpen("ladders", { ladders: false })).toBe(false);
  });

  it("is unaffected by a stored value that is not a boolean", () => {
    expect(isOpen("ladders", { ladders: "no" })).toBe(true);
    expect(isOpen("mismatch", { mismatch: 1 })).toBe(false);
  });

  it("copes with no stored map at all", () => {
    expect(isOpen("ladders", null)).toBe(true);
    expect(isOpen("mismatch", undefined)).toBe(false);
  });
});
