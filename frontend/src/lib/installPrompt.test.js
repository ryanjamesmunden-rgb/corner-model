import {
  DISMISS_DAYS, DISMISS_KEY, IOS_STEPS, fire, isIOS, isInstalled, mode, remember, wasDismissed,
} from "./installPrompt";

const win = ({ standalone = false, matches = false } = {}) => ({
  matchMedia: () => ({ matches }),
  navigator: { standalone },
});

const store = () => {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    _map: m,
  };
};

describe("isInstalled", () => {
  it("is true in a standalone window", () => {
    expect(isInstalled(win({ matches: true }))).toBe(true);
  });

  it("is true for iOS, which reports it its own way", () => {
    expect(isInstalled(win({ standalone: true }))).toBe(true);
  });

  it("is false in an ordinary tab", () => {
    expect(isInstalled(win())).toBe(false);
  });

  it("survives a missing matchMedia rather than throwing", () => {
    expect(isInstalled({ navigator: {} })).toBe(false);
    expect(isInstalled(null)).toBe(false);
  });

  it("survives matchMedia throwing, as it does in some embedded views", () => {
    const bad = { matchMedia: () => { throw new Error("nope"); }, navigator: {} };
    expect(isInstalled(bad)).toBe(false);
  });
});

describe("isIOS", () => {
  it("spots iPhone and iPad", () => {
    expect(isIOS({ userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)" })).toBe(true);
    expect(isIOS({ userAgent: "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X)" })).toBe(true);
  });

  it("spots iPadOS 13+, which claims to be a Mac", () => {
    // the one that catches people out: only the touch-point count separates them
    const ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)";
    expect(isIOS({ userAgent: ua, maxTouchPoints: 5 })).toBe(true);
    expect(isIOS({ userAgent: ua, maxTouchPoints: 0 })).toBe(false);
  });

  it("is false on Android and desktop", () => {
    expect(isIOS({ userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8)" })).toBe(false);
    expect(isIOS({ userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" })).toBe(false);
    expect(isIOS(null)).toBe(false);
  });
});

describe("dismissal", () => {
  it("holds for the stated window and then lapses", () => {
    const s = store();
    const t0 = 1_700_000_000_000;
    remember(t0, s);
    expect(wasDismissed(t0 + 1000, s)).toBe(true);
    expect(wasDismissed(t0 + (DISMISS_DAYS - 1) * 86400000, s)).toBe(true);
    expect(wasDismissed(t0 + (DISMISS_DAYS + 1) * 86400000, s)).toBe(false);
  });

  it("is not dismissed when nothing was ever stored", () => {
    expect(wasDismissed(Date.now(), store())).toBe(false);
  });

  it("treats junk as not dismissed rather than hiding for ever", () => {
    const s = store();
    s.setItem(DISMISS_KEY, "not-a-number");
    expect(wasDismissed(Date.now(), s)).toBe(false);
  });

  it("fails open when storage throws, as in a private window", () => {
    const boom = {
      getItem: () => { throw new Error("blocked"); },
      setItem: () => { throw new Error("blocked"); },
    };
    expect(wasDismissed(Date.now(), boom)).toBe(false);
    expect(() => remember(Date.now(), boom)).not.toThrow();
  });

  it("copes with no storage object at all", () => {
    expect(wasDismissed(Date.now(), null)).toBe(false);
    expect(() => remember(Date.now(), null)).not.toThrow();
  });
});

describe("mode", () => {
  it("says nothing when the app is already installed", () => {
    expect(mode({ installed: true, ios: true, dismissed: false, hasEvent: true }))
      .toBe("hidden");
  });

  it("says nothing when it was recently declined", () => {
    expect(mode({ installed: false, ios: false, dismissed: true, hasEvent: true }))
      .toBe("hidden");
  });

  it("replays the captured event where there is one", () => {
    expect(mode({ installed: false, ios: false, dismissed: false, hasEvent: true }))
      .toBe("prompt");
  });

  it("shows the manual steps on iOS, which has no API", () => {
    expect(mode({ installed: false, ios: true, dismissed: false, hasEvent: false }))
      .toBe("ios");
  });

  it("hides on Android with no event rather than showing iOS steps", () => {
    // Chrome withholds the event when the site does not qualify or is already installed;
    // showing Safari's Share menu to an Android user is instructions for a menu they
    // do not have
    expect(mode({ installed: false, ios: false, dismissed: false, hasEvent: false }))
      .toBe("hidden");
  });
});

describe("fire", () => {
  it("reports an accepted install", async () => {
    const evt = { prompt: jest.fn().mockResolvedValue(), userChoice: Promise.resolve({ outcome: "accepted" }) };
    await expect(fire(evt)).resolves.toBe("accepted");
    expect(evt.prompt).toHaveBeenCalled();
  });

  it("reports a declined one", async () => {
    const evt = { prompt: jest.fn().mockResolvedValue(), userChoice: Promise.resolve({ outcome: "dismissed" }) };
    await expect(fire(evt)).resolves.toBe("dismissed");
  });

  it("is unavailable with no event, rather than throwing", async () => {
    await expect(fire(null)).resolves.toBe("unavailable");
    await expect(fire({})).resolves.toBe("unavailable");
  });

  it("is unavailable when the browser refuses the replay", async () => {
    // Chrome rejects a second prompt() on the same event
    const evt = { prompt: () => Promise.reject(new Error("already used")) };
    await expect(fire(evt)).resolves.toBe("unavailable");
  });
});

describe("the iOS steps", () => {
  it("name the Share button and the exact menu item", () => {
    expect(IOS_STEPS).toHaveLength(3);
    expect(IOS_STEPS[0]).toMatch(/share/i);
    expect(IOS_STEPS[1]).toMatch(/add to home screen/i);
  });
});
