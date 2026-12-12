import { boardErrorText, emptyReason, isTimeout } from "./boardError";

// The three things a reader has to be able to tell apart, and which the old
// `.catch(() => setRows([]))` collapsed into one sentence about their filters.
describe("a failed board is not an empty board", () => {
  it("puts a failure ahead of anything about matching", () => {
    // The old behaviour, as a regression: a request that failed used to produce the
    // "nothing matches this streak" screen, pointing the reader at the wrong control.
    expect(emptyReason({ failed: { status: 502 }, fetched: 0, shown: 0 })).toBe("failed");
  });

  it("blames the client-side filter when that is what cut the rows", () => {
    expect(emptyReason({ failed: null, fetched: 40, shown: 0 })).toBe("filtered");
  });

  it("says nothing matched only when nothing matched", () => {
    expect(emptyReason({ failed: null, fetched: 0, shown: 0 })).toBe("none");
  });

  it("is null when there is something to show", () => {
    expect(emptyReason({ failed: null, fetched: 40, shown: 12 })).toBeNull();
  });

  it("treats a failure as a failure even when rows were fetched earlier", () => {
    // Rows are cleared on failure, but the reason must not depend on that having
    // happened: leaving the previous filter's board under the new filter's heading is
    // the worse bug, and this ordering is what stops it reading as an answer.
    expect(emptyReason({ failed: { status: 500 }, fetched: 99, shown: 99 })).toBe("failed");
  });
});

describe("what a reader is told", () => {
  it("says nothing when nothing went wrong", () => {
    expect(boardErrorText(null)).toBeNull();
    expect(boardErrorText(undefined)).toBeNull();
  });

  it("repeats the server's own sentence when it sent one", () => {
    const err = { response: { status: 503, data: { detail: "combined is being rebuilt; try again in 4 min" } } };
    expect(boardErrorText(err)).toBe("combined is being rebuilt; try again in 4 min");
  });

  it("ignores a blank or non-string detail rather than printing it", () => {
    for (const detail of ["", "   ", null, 7, { nested: "no" }, []]) {
      expect(boardErrorText({ response: { status: 500, data: { detail } } }))
        .toBe("The server answered 500.");
    }
  });

  it("names a timeout as a timeout", () => {
    // What a 45s cap on an uncached scan produces, and the commonest failure on this
    // endpoint by far.
    expect(boardErrorText({ code: "ECONNABORTED", message: "timeout of 45000ms exceeded" }))
      .toBe("The request timed out before the server answered.");
  });

  it("separates signed out from unpaid", () => {
    expect(boardErrorText({ response: { status: 401 } })).toBe("Sign in to see this board.");
    expect(boardErrorText({ response: { status: 402 } })).toBe("This board is for members.");
  });

  it("explains a dead worker as unreachable rather than as a CORS problem", () => {
    // A browser reports a response with no Access-Control-Allow-Origin as a CORS error,
    // and Render's own 502 page carries no such header — so an outage arrives looking
    // like a misconfiguration. From the client there is no response at all.
    expect(boardErrorText({ message: "Network Error" })).toBe("Could not reach the server.");
  });

  it("never leaks the transport's own wording", () => {
    const axiosish = { message: "Request failed with status code 502",
                       response: { status: 502, data: {} } };
    const text = boardErrorText(axiosish);
    expect(text).not.toMatch(/axios|status code|XMLHttpRequest|stack/i);
    expect(text).toBe("The server answered 502.");
  });
});

describe("isTimeout", () => {
  it("recognises the codes axios actually sets", () => {
    expect(isTimeout({ code: "ECONNABORTED" })).toBe(true);
    expect(isTimeout({ code: "ETIMEDOUT" })).toBe(true);
    expect(isTimeout({ message: "timeout of 45000ms exceeded" })).toBe(true);
  });

  it("does not call an ordinary refusal a timeout", () => {
    expect(isTimeout({ response: { status: 502 }, message: "Request failed" })).toBe(false);
    expect(isTimeout({})).toBe(false);
    expect(isTimeout(null)).toBe(false);
  });
});
