import {
  TRIAL_MS, WARN_AT_MS, STORAGE_KEY, MAX_TICK_MS,
  isCrawler, readUsed, writeUsed, clearUsed, trialState, shouldTick, formatRemaining,
} from "./visitClock";

/** A localStorage stand-in that can be made to misbehave the ways a real one does. */
const fakeStore = (initial = {}, { throwOnGet = false, throwOnSet = false,
                                   throwOnRemove = false } = {}) => {
  let data = { ...initial };
  return {
    getItem: (k) => { if (throwOnGet) throw new Error("blocked"); return k in data ? data[k] : null; },
    setItem: (k, v) => { if (throwOnSet) throw new Error("quota"); data[k] = v; },
    removeItem: (k) => { if (throwOnRemove) throw new Error("blocked"); delete data[k]; },
    _raw: () => data,
  };
};

const open = { signedIn: false, ready: true, usedMs: 0, ua: "Mozilla/5.0" };

describe("reading and writing the spent time", () => {
  it("reads back what was written", () => {
    const s = fakeStore();
    writeUsed(s, 60000);
    expect(readUsed(s)).toBe(60000);
  });

  it("is a fresh trial when nothing has been stored", () => {
    expect(readUsed(fakeStore())).toBe(0);
  });

  it("survives a storage that throws on read", () => {
    // A private window can throw on the getter itself. The gate wraps every free tool,
    // so an uncaught throw here is a blank site.
    expect(readUsed(fakeStore({}, { throwOnGet: true }))).toBe(0);
  });

  it("survives a storage that throws on write", () => {
    expect(writeUsed(fakeStore({}, { throwOnSet: true }), 1000)).toBe(false);
  });

  it("survives no storage at all", () => {
    expect(readUsed(undefined)).toBe(0);
    expect(writeUsed(undefined, 1000)).toBe(false);
    expect(clearUsed(undefined)).toBe(false);
  });

  it("treats unparseable contents as a fresh trial rather than throwing", () => {
    expect(readUsed(fakeStore({ [STORAGE_KEY]: "{not json" }))).toBe(0);
  });

  it("treats a corrupt number as a fresh trial, not a lockout", () => {
    // Wrong in the visitor's favour on purpose: one extra fifteen minutes beats a
    // permanent wall from a bad write.
    for (const bad of ["-5", "null", '"later"', "{}"]) {
      expect(readUsed(fakeStore({ [STORAGE_KEY]: `{"usedMs":${bad}}` }))).toBe(0);
    }
  });

  it("never reports more spent than the budget", () => {
    const s = fakeStore({ [STORAGE_KEY]: JSON.stringify({ usedMs: TRIAL_MS * 99 }) });
    expect(readUsed(s)).toBe(TRIAL_MS);
  });

  it("clears, so signing out and back in starts fresh", () => {
    const s = fakeStore();
    writeUsed(s, 60000);
    clearUsed(s);
    expect(readUsed(s)).toBe(0);
  });
});

describe("who is never on the clock", () => {
  it("a paying member is open the moment the session resolves", () => {
    const st = trialState({ ...open, signedIn: true, usedMs: TRIAL_MS });
    expect(st.status).toBe("open");
    expect(st.reason).toBe("signed-in");
  });

  it("nobody is locked while the session is still resolving", () => {
    // Everybody looks signed out for the first few hundred milliseconds. Showing a
    // sign-up wall to somebody who is already paying is the worst thing this can do.
    const st = trialState({ ...open, ready: false, usedMs: TRIAL_MS });
    expect(st.status).toBe("open");
    expect(st.reason).toBe("resolving");
  });

  it("signed-in beats unresolved, so a known member never flickers", () => {
    expect(trialState({ ...open, signedIn: true, ready: false }).reason).toBe("signed-in");
  });

  it("exempts the crawlers that index the open pages", () => {
    for (const ua of [
      "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
      "Mozilla/5.0 (compatible; bingbot/2.0)",
      "facebookexternalhit/1.1",
      "TelegramBot (like TwitterBot)",
      "Mozilla/5.0 Chrome-Lighthouse",
    ]) {
      expect(isCrawler(ua)).toBe(true);
      expect(trialState({ ...open, usedMs: TRIAL_MS, ua }).status).toBe("open");
    }
  });

  it("does not mistake an ordinary browser for a crawler", () => {
    for (const ua of [
      "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1",
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36",
      "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Firefox/121.0",
    ]) {
      expect(isCrawler(ua)).toBe(false);
    }
  });

  it("an absent user agent is a visitor, not a crawler", () => {
    expect(isCrawler(undefined)).toBe(false);
    expect(isCrawler("")).toBe(false);
  });
});

describe("the clock itself", () => {
  it("starts a new visitor on the full budget", () => {
    const st = trialState(open);
    expect(st.status).toBe("trial");
    expect(st.remainingMs).toBe(TRIAL_MS);
  });

  it("warns before it runs out rather than only at zero", () => {
    const st = trialState({ ...open, usedMs: TRIAL_MS - WARN_AT_MS + 1 });
    expect(st.status).toBe("warning");
  });

  it("is still a plain trial just above the warning line", () => {
    expect(trialState({ ...open, usedMs: TRIAL_MS - WARN_AT_MS - 1 }).status).toBe("trial");
  });

  it("expires exactly at the budget, not after it", () => {
    expect(trialState({ ...open, usedMs: TRIAL_MS }).status).toBe("expired");
    expect(trialState({ ...open, usedMs: TRIAL_MS + 99999 }).remainingMs).toBe(0);
  });

  it("never reports negative time left", () => {
    expect(trialState({ ...open, usedMs: TRIAL_MS * 10 }).remainingMs).toBe(0);
  });
});

describe("when the clock runs", () => {
  const live = { status: "trial", visible: true, onGatedPage: true };

  it("runs on a gated page in a visible tab", () => {
    expect(shouldTick(live)).toBe(true);
    expect(shouldTick({ ...live, status: "warning" })).toBe(true);
  });

  it("does not run on the pages that stayed open", () => {
    // A visitor reading a fixture page for twenty minutes has used none of the trial.
    // Charging for the open pages means the wall arrives for people who never opened a
    // tool, and it would be the first they had heard of it.
    expect(shouldTick({ ...live, onGatedPage: false })).toBe(false);
  });

  it("does not run in a background tab", () => {
    // Otherwise the commonest way to spend the budget is opening the site and going
    // to lunch.
    expect(shouldTick({ ...live, visible: false })).toBe(false);
  });

  it("stops once it has expired, and never runs for the exempt", () => {
    expect(shouldTick({ ...live, status: "expired" })).toBe(false);
    expect(shouldTick({ ...live, status: "open" })).toBe(false);
  });

  it("discards a gap too long to be someone sitting there", () => {
    // A laptop that sleeps for an hour with the tab open produces one enormous gap.
    // Capping it would still charge the maximum for time nobody spent, so the ticker
    // drops anything over MAX_TICK_MS entirely — this test pins the constant that the
    // ticker reads, so the two cannot drift apart silently.
    expect(MAX_TICK_MS).toBeLessThanOrEqual(10000);
    expect(MAX_TICK_MS).toBeGreaterThan(1000);
  });
});

describe("the countdown as it reads", () => {
  it("is mm:ss with a padded second", () => {
    expect(formatRemaining(15 * 60 * 1000)).toBe("15:00");
    expect(formatRemaining(61 * 1000)).toBe("1:01");
    expect(formatRemaining(9 * 1000)).toBe("0:09");
  });

  it("rounds up, so it never shows 0:00 while there is time left", () => {
    expect(formatRemaining(1)).toBe("0:01");
    expect(formatRemaining(999)).toBe("0:01");
  });

  it("shows 0:00 at zero and below", () => {
    expect(formatRemaining(0)).toBe("0:00");
    expect(formatRemaining(-5000)).toBe("0:00");
  });
});

describe("the budget is the one the owner asked for", () => {
  it("is fifteen minutes", () => {
    expect(TRIAL_MS).toBe(15 * 60 * 1000);
  });
});
