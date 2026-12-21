import { projectionError, PROJECTION_ERRORS } from "./projectionError";
import { VALUE_ERRORS } from "./valueError";

const err = (status) => (status ? { response: { status } } : new Error("timeout of 45000ms"));

describe("which of the four it was", () => {
  it("calls a signed-out reader signed out", () => {
    expect(projectionError(err(401)).kind).toBe("signed_out");
  });

  it("calls a non-member a non-member", () => {
    expect(projectionError(err(402)).kind).toBe("not_member");
  });

  it("calls a timeout busy, not failed", () => {
    // THE CASE THIS EXISTS FOR. The 45s timeout now on api.projections produces an error
    // with no response at all, and it fires exactly when a window is being rebuilt. Told
    // "something went wrong" a reader retries into the same rebuild; told "it timed out
    // while building" they wait, which is the action that actually works.
    expect(projectionError(err()).kind).toBe("busy");
  });

  it.each([408, 502, 503, 504])("calls a %i busy", (status) => {
    expect(projectionError(err(status)).kind).toBe("busy");
  });

  it("calls a 500 failed", () => {
    expect(projectionError(err(500)).kind).toBe("failed");
  });
});

describe("what the reader is told", () => {
  it("gives every kind a title and a detail", () => {
    for (const kind of ["signed_out", "not_member", "busy", "failed"]) {
      expect(PROJECTION_ERRORS[kind].title.length).toBeGreaterThan(0);
      expect(PROJECTION_ERRORS[kind].detail.length).toBeGreaterThan(0);
    }
  });

  it("quotes the status where there is one worth quoting", () => {
    expect(projectionError(err(502)).detail).toContain("(HTTP 502)");
    expect(projectionError(err(500)).detail).toContain("(HTTP 500)");
  });

  it("quotes no status on a timeout, because there is none", () => {
    expect(projectionError(err()).detail).not.toContain("HTTP");
  });

  it("quotes no status for sign-in or membership", () => {
    // "Sign in to see projected corners (HTTP 401)" tells the reader nothing and reads
    // like a fault. The two kinds a reader can act on need no diagnostics.
    expect(projectionError(err(401)).detail).not.toContain("HTTP");
    expect(projectionError(err(402)).detail).not.toContain("HTTP");
  });

  it("never claims the reader's own prices are safe", () => {
    // THE REASON THE COPY IS NOT SHARED WITH THE VALUE BOARD. That board's `busy` message
    // reassures the reader that the prices they entered are stored. Nothing on this board
    // was entered by the reader — it is projected from match history — so borrowing the
    // sentence would answer a question nobody asked.
    for (const kind of Object.keys(PROJECTION_ERRORS)) {
      const text = `${PROJECTION_ERRORS[kind].title} ${PROJECTION_ERRORS[kind].detail}`;
      expect(text).not.toMatch(/your prices|you have priced|priced anything/i);
    }
  });

  it("says something different from the value board on every kind", () => {
    // If a kind's copy ever matches the value board's word for word, the two boards have
    // been merged by accident and one of them is now lying about what it holds.
    for (const kind of Object.keys(PROJECTION_ERRORS)) {
      expect(PROJECTION_ERRORS[kind].detail).not.toBe(VALUE_ERRORS[kind].detail);
    }
  });

  it("names projections, not 'the board', in every title", () => {
    for (const kind of Object.keys(PROJECTION_ERRORS)) {
      expect(PROJECTION_ERRORS[kind].title).toMatch(/project/i);
    }
  });
});
