/**
 * Telling four different failures apart, because the board spent three reports telling
 * none of them apart.
 *
 * The one that matters most is the timeout. A board that outruns the gateway comes back
 * with no `response` on the error at all, and the old code turned that into "You haven't
 * priced anything yet" — a confident, specific, wrong statement about the reader's own
 * data. Every assertion here is ultimately about not saying that.
 */
import { VALUE_ERRORS, valueErrorMessage, valueErrorOf } from "./valueError";

const err = (status) => (status ? { response: { status } } : new Error("Network Error"));

describe("which failure it was", () => {
  test("401 is a sign-in problem", () => {
    expect(valueErrorOf(err(401))).toBe("signed_out");
  });

  test("402 is a membership problem", () => {
    expect(valueErrorOf(err(402))).toBe("not_member");
  });

  test("a gateway giving up is `busy`, not a broken board", () => {
    [408, 502, 503, 504].forEach((s) => expect(valueErrorOf(err(s))).toBe("busy"));
  });

  test("THE CASE THAT CAUSED THIS: no response at all reads as busy", () => {
    // A request that outlives the gateway arrives with no status. Treating it as a
    // generic failure would be defensible; treating it as an empty board was not, and
    // `busy` is the only one of the four whose wording promises the prices are still
    // there.
    expect(valueErrorOf(err(null))).toBe("busy");
    expect(valueErrorOf(undefined)).toBe("busy");
    expect(VALUE_ERRORS.busy.detail).toContain("they are stored");
  });

  test("anything else is a plain failure", () => {
    expect(valueErrorOf(err(400))).toBe("failed");
    expect(valueErrorOf(err(500))).toBe("failed");
  });

  test("no kind claims the reader has priced nothing", () => {
    // The sentence that was wrong. It belongs to the genuinely-empty state and must never
    // be reachable from an error.
    Object.values(VALUE_ERRORS).forEach((e) => {
      expect(`${e.title} ${e.detail}`).not.toMatch(/priced anything yet/i);
    });
  });
});

describe("what it says", () => {
  test("a status worth quoting is quoted", () => {
    expect(valueErrorMessage(err(502)).detail).toContain("HTTP 502");
  });

  test("but not on the two the reader can act on themselves", () => {
    // "Sign in (HTTP 401)" helps nobody; the ask is the whole message.
    expect(valueErrorMessage(err(401)).detail).not.toContain("HTTP");
    expect(valueErrorMessage(err(402)).detail).not.toContain("HTTP");
  });

  test("a timeout with no status still produces a usable message", () => {
    const m = valueErrorMessage(err(null));
    expect(m.kind).toBe("busy");
    expect(m.title).toBe("The board timed out");
    expect(m.detail).not.toContain("HTTP");
  });
});
