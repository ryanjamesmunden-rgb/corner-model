/**
 * The retry that turns a sleeping backend into a slow page instead of a blank one.
 *
 * A trialist reported "can't view anything, no games" on a page whose shell rendered
 * perfectly: empty league selector, empty boards, no error. The backend was asleep, the
 * first requests answered 502, and six components swallow their own fetch error — so the
 * failure had nowhere to show. These pin which refusals are worth waiting out and which
 * are answers that must not be repeated.
 */
import axios from "axios";
import { API } from "./api.js";

// The interceptor is registered by importing api.js. Driving it means handing axios'
// error path a config and seeing whether it is retried.
const handler = () => {
  const h = axios.interceptors.response.handlers.filter(Boolean);
  // The rejected-handler of the last registered interceptor.
  return h[h.length - 1].rejected;
};

const err = ({ status, method = "get", url = `${API}/streaks`, tries }) => ({
  config: { method, url, ...(tries ? { __wakeTries: tries } : {}) },
  ...(status === undefined ? {} : { response: { status } }),
});

describe("waiting out a cold start", () => {
  let calls;
  beforeEach(() => {
    calls = 0;
    jest.spyOn(axios, "request").mockImplementation(() => { calls += 1; });
    // axios(cfg) is callable; in this build it routes through the same module object.
  });
  afterEach(() => jest.restoreAllMocks());

  const retried = async (e) => {
    try {
      await handler()(e);
      return true;
    } catch {
      return false;
    }
  };

  test.each([502, 503, 504])("a %i is waited out, not surfaced", async (status) => {
    // 502/503/504 all mean "not ready yet" from a platform that is booting.
    expect(await retried(err({ status }))).toBe(true);
  });

  test("a network error with no response at all is waited out", async () => {
    expect(await retried(err({ status: undefined }))).toBe(true);
  });

  test.each([400, 401, 403, 404, 409, 422])(
    "a %i is an ANSWER and is surfaced immediately", async (status) => {
      // Gated, missing, refused. Retrying turns one honest refusal into four.
      expect(await retried(err({ status }))).toBe(false);
    });

  test("a 500 is surfaced — a handler bug reproduces identically", async () => {
    expect(await retried(err({ status: 500 }))).toBe(false);
  });

  test("A POST IS NEVER RETRIED, even on a 502", async () => {
    // A POST that times out may well have been received. Retrying would subscribe
    // somebody twice or freeze two snapshots.
    for (const method of ["post", "put", "patch", "delete"]) {
      expect(await retried(err({ status: 502, method }))).toBe(false);
    }
  });

  test("it gives up rather than retrying for ever", async () => {
    expect(await retried(err({ status: 502, tries: 4 }))).toBe(false);
  });

  test("a call to somewhere other than our API is left alone", async () => {
    expect(await retried(err({ status: 502, url: "https://example.com/x" }))).toBe(false);
  });
});
