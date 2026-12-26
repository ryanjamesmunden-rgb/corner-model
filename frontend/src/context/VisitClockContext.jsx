import {
  createContext, useContext, useState, useEffect, useRef, useCallback, useMemo,
} from "react";
import { useAuth } from "@/context/AuthContext";
import {
  TRIAL_MS, MAX_TICK_MS, readUsed, writeUsed, clearUsed, trialState, shouldTick,
} from "@/lib/visitClock";

// The ticker behind the free look at the tools. All of the rules live in lib/visitClock;
// this only runs the clock and remembers where it got to.
//
// WHAT IT COUNTS. Time a signed-out visitor spends with a GATED PAGE in a VISIBLE TAB,
// and nothing else. Not time on a fixture page, because those stayed open; not time in a
// background tab, because that is not a visit. Those two exclusions are the difference
// between a trial and a fifteen-minute timer that runs out while you are at lunch.
//
// The gated pages register themselves by mounting a VisitGate, so the list of what is
// gated lives in the router next to the routes, not in a second list here that would have
// to be kept in step with it.

const Ctx = createContext({
  status: "open", remainingMs: null, holdGate: () => () => {},
});

// How often the spent time is written down. Not every tick: localStorage writes are
// synchronous and this would do 300 of them in a quarter of an hour for no benefit. On a
// ten-second cadence the worst case is a visitor who force-quits and gets back up to ten
// seconds they already used, which nobody will ever notice.
const SAVE_EVERY_MS = 10000;
const TICK_MS = 1000;

const store = () => {
  try { return window.localStorage; } catch { return null; }
};

export function VisitClockProvider({ children }) {
  const { user, ready } = useAuth();
  const signedIn = !!user;

  const [usedMs, setUsedMs] = useState(() => readUsed(store()));
  // A COUNT, NOT A BOOLEAN. Two gated boards can be on screen at once (a page that wraps
  // itself and a panel inside it), and with a boolean the inner one's unmount would stop
  // the clock while the outer one is still showing.
  const [gateCount, setGateCount] = useState(0);
  const [visible, setVisible] = useState(
    () => (typeof document === "undefined" ? true : !document.hidden),
  );

  const ua = typeof navigator === "undefined" ? "" : navigator.userAgent;

  const state = useMemo(
    () => trialState({ signedIn, ready, usedMs, ua }),
    [signedIn, ready, usedMs, ua],
  );

  // SIGNING IN WIPES THE CLOCK. Not just "ignore it while signed in" — the stored value
  // goes, so somebody who signs out later gets a fresh fifteen minutes rather than
  // walking straight into the wall they escaped by signing up. Signing up is supposed to
  // be the thing that fixes this, and a wall immediately afterwards reads as a bait.
  useEffect(() => {
    if (!signedIn) return;
    clearUsed(store());
    setUsedMs(0);
  }, [signedIn]);

  useEffect(() => {
    if (typeof document === "undefined") return undefined;
    const onVis = () => setVisible(!document.hidden);
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, []);

  const running = shouldTick({
    status: state.status, visible, onGatedPage: gateCount > 0,
  });

  // The accumulator is a ref, not state: it is written every second and only the whole
  // seconds need to re-render.
  const lastTick = useRef(0);
  const lastSave = useRef(0);

  useEffect(() => {
    if (!running) { lastTick.current = 0; return undefined; }
    lastTick.current = Date.now();
    lastSave.current = Date.now();

    const id = setInterval(() => {
      const now = Date.now();
      const gap = now - (lastTick.current || now);
      lastTick.current = now;

      // THE GAP IS MEASURED, NOT ASSUMED TO BE THE INTERVAL. A throttled timer in a
      // backgrounded tab fires late, a sleeping laptop fires once after an hour, and
      // counting TICK_MS per fire would under-charge the first and the visibility
      // handler alone would not catch the second. Anything longer than MAX_TICK_MS is a
      // machine that was not being used, so it is DISCARDED rather than capped — capping
      // would still charge the maximum for time nobody spent.
      if (gap <= 0 || gap > MAX_TICK_MS) return;

      setUsedMs((prev) => {
        const next = Math.min(TRIAL_MS, prev + gap);
        if (now - lastSave.current >= SAVE_EVERY_MS || next >= TRIAL_MS) {
          lastSave.current = now;
          writeUsed(store(), next);
        }
        return next;
      });
    }, TICK_MS);

    return () => clearInterval(id);
  }, [running]);

  // WRITE ON THE WAY OUT TOO. The ten-second cadence above is the common path; this
  // catches the tab being hidden or closed, which is how most visits actually end. Both
  // events, because `beforeunload` does not fire reliably on mobile Safari and
  // `visibilitychange` is the one that does.
  const usedRef = useRef(usedMs);
  usedRef.current = usedMs;
  useEffect(() => {
    if (signedIn) return undefined;
    const flush = () => writeUsed(store(), usedRef.current);
    const onVis = () => { if (document.hidden) flush(); };
    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("pagehide", flush);
    return () => {
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("pagehide", flush);
      flush();
    };
  }, [signedIn]);

  /** A gated board calls this on mount and calls the result on unmount. */
  const holdGate = useCallback(() => {
    setGateCount((n) => n + 1);
    return () => setGateCount((n) => Math.max(0, n - 1));
  }, []);

  const value = useMemo(
    () => ({ status: state.status, remainingMs: state.remainingMs, holdGate }),
    [state.status, state.remainingMs, holdGate],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useVisitClock = () => useContext(Ctx);
