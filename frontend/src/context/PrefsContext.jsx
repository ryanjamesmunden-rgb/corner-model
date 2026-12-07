// The reader's display choices, available anywhere without threading props.
//
// prefs.js holds what they are and why; this makes them live. The accent is applied on
// mount as well as on change, because it is the one preference that has to be on the
// document before anything paints — a reader who chose rose should not see a cyan flash.
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { DEFAULTS, applyAccent, load, save } from "@/lib/prefs";

const PrefsContext = createContext({
  prefs: DEFAULTS,
  setPref: () => {},
  reset: () => {},
});

export const usePrefs = () => useContext(PrefsContext);

export function PrefsProvider({ children }) {
  // Read once, synchronously, before the first paint: a useEffect here is what produces
  // the flash of the wrong accent.
  const [prefs, setPrefs] = useState(() => load());

  useEffect(() => { applyAccent(prefs.accent); }, [prefs.accent]);

  const setPref = useCallback((key, value) => {
    setPrefs((p) => {
      const next = { ...p, [key]: value };
      // Written through on every change rather than batched on unmount: a reader who
      // sets a stake and closes the tab has still set it.
      save(next);
      return next;
    });
  }, []);

  const reset = useCallback(() => {
    setPrefs(() => { save(DEFAULTS); return { ...DEFAULTS }; });
  }, []);

  const value = useMemo(() => ({ prefs, setPref, reset }), [prefs, setPref, reset]);
  return <PrefsContext.Provider value={value}>{children}</PrefsContext.Provider>;
}
