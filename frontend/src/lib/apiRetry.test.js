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
    // THIS ONLY INTERCEPTS BECAUSE THE INTERCEPTOR CALLS THE NAMED METHOD.
    //
    // The comment here used to claim that `axios(cfg)` "routes through the same module
    // object". It does not: the axios instance is its own `request` bound at creation, so
    // a spy installed on the property afterwards never sees a call made through the
    // callable. The retry therefore issued a REAL request, failed, re-entered the
    // interceptor and walked the full backoff ladder — 20 seconds against jest's 5 second
    // default — and the four waited-out cases below had been failing on every run.
    //
    // api.js now calls `axios.request(cfg)`, which is the same call and is spyable. If
    // these four ever start timing out again, check that first.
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

// A TIMEOUT MUST NOT WALK THE WAKE LADDER. Added 12 December: a timeout arrives with no
// response, so `status === undefined` swept it in with the cold starts. The two want
// opposite treatment — a 502 from a waking instance answers in a second once it is up, a
// timeout means the request was being served and did not finish, and four more attempts
// only multiply the wait and put five copies of the slowest query on the instance.
describe("a timeout is not a cold start", () => {
  const rejected = () => {
    const h = axios.interceptors.response.handlers.filter(Boolean);
    return h[h.length - 1].rejected;
  };
  const cfg = { method: "get", url: `${API}/streaks` };

  it("rethrows an axios timeout instead of retrying it", async () => {
    const err = { config: { ...cfg }, code: "ECONNABORTED",
                  message: "timeout of 45000ms exceeded" };
    await expect(rejected()(err)).rejects.toBe(err);
    // Untouched: the ladder marks every attempt it makes.
    expect(err.config.__wakeTries).toBeUndefined();
  });

  it("rethrows ETIMEDOUT too", async () => {
    const err = { config: { ...cfg }, code: "ETIMEDOUT", message: "socket hang up" };
    await expect(rejected()(err)).rejects.toBe(err);
  });

  it("still retries a 502, which is what the ladder is for", async () => {
    const spy = jest.spyOn(axios, "request").mockResolvedValue({ data: [] });
    const err = { config: { ...cfg }, response: { status: 502 } };
    await rejected()(err);
    expect(spy).toHaveBeenCalled();
    spy.mockRestore();
  });
});
