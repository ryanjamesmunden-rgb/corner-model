// WHAT THE READER GETS TO DECIDE, AND WHERE IT IS KEPT.
//
// Three things, chosen because each one changes whether a number on this site means
// anything to the person reading it:
//
//   ODDS FORMAT. Every price here is decimal. Plenty of people who bet corners in England
//   read fractions and do not convert 1.91 in their head while comparing four rungs.
//
//   UNITS IN MONEY. The record is kept in units at a flat 1u stake, which is the right way
//   to compare and the wrong way to feel anything. "+12.4u" is abstract until it is the
//   reader's own stake.
//
//   ACCENT. Cosmetic, and the cheapest thing on this list to offer — the whole palette
//   already runs off CSS variables.
//
// LOCAL, NOT ON THE ACCOUNT, and that is a deliberate limit rather than an oversight.
// These are display choices, they want to apply instantly with no round trip, and they
// should work for a signed-out reader too. The cost is that they do not follow somebody
// to a second device, which is the honest trade and is stated in the panel.
//
// EVERY READ AND WRITE IS WRAPPED. localStorage throws in a private window, and a
// preferences system that can take the site down is worse than no preferences system.

export const STORAGE_KEY = "cm_prefs";

/**
 * The accents on offer.
 *
 * `h s l` as three numbers, because index.css defines every colour as `hsl(var(--x))` and
 * the variable holds the triple. Keeping that shape means setting an accent is one
 * property write and no colour maths.
 */
export const ACCENTS = [
  { id: "cyan", label: "Cyan", hsl: "186 95% 52%" },
  { id: "emerald", label: "Emerald", hsl: "158 64% 52%" },
  { id: "amber", label: "Amber", hsl: "38 92% 55%" },
  { id: "violet", label: "Violet", hsl: "258 90% 66%" },
  { id: "rose", label: "Rose", hsl: "347 89% 61%" },
  { id: "sky", label: "Sky", hsl: "199 89% 56%" },
];

export const DEFAULTS = {
  oddsFormat: "decimal",
  currency: "",       // empty means units only — see money.moneyOn
  unitStake: "",      // never defaulted: a guess here looks like a claim about a bankroll
  accent: "cyan",     // the brand colour, so the default is the site as it was
};

const VALID_FORMATS = new Set(["decimal", "fractional", "american"]);

/**
 * Clean whatever came out of storage.
 *
 * STORAGE IS NOT TRUSTED. It survives deploys, so it holds values written by older builds
 * and by whatever a reader typed into a stake box three months ago. An unknown accent or
 * a negative stake has to fall back rather than reach a style property or a multiplication.
 */
export function normalise(raw) {
  const p = raw && typeof raw === "object" ? raw : {};
  const stake = Number(p.unitStake);
  return {
    oddsFormat: VALID_FORMATS.has(p.oddsFormat) ? p.oddsFormat : DEFAULTS.oddsFormat,
    currency: typeof p.currency === "string" ? p.currency : DEFAULTS.currency,
    // Kept as the string the reader typed so the input does not fight them mid-edit;
    // money.js is what coerces it, and refuses anything that is not a positive number.
    unitStake: Number.isFinite(stake) && stake > 0 ? String(p.unitStake) : DEFAULTS.unitStake,
    accent: ACCENTS.some((a) => a.id === p.accent) ? p.accent : DEFAULTS.accent,
  };
}

export function load(storage = safeStorage()) {
  try {
    const raw = storage?.getItem(STORAGE_KEY);
    return normalise(raw ? JSON.parse(raw) : null);
  } catch {
    // Corrupt JSON, a private window, a blocked origin: the defaults are a working site.
    return { ...DEFAULTS };
  }
}

export function save(prefs, storage = safeStorage()) {
  try {
    storage?.setItem(STORAGE_KEY, JSON.stringify(normalise(prefs)));
    return true;
  } catch {
    return false;
  }
}

function safeStorage() {
  try {
    return typeof localStorage !== "undefined" ? localStorage : null;
  } catch {
    return null;
  }
}

/**
 * Push the accent into the document.
 *
 * ONE VARIABLE, not a stylesheet swap. `--primary` is what every accented thing on the
 * site already resolves through, so this is the entire mechanism — and it means a new
 * accent needs no CSS at all, just a row in ACCENTS.
 *
 * `--ring` follows it so focus outlines match; leaving it behind is the tell that a theme
 * was done by hand.
 */
export function applyAccent(accentId, doc = typeof document !== "undefined" ? document : null) {
  if (!doc?.documentElement) return false;
  const a = ACCENTS.find((x) => x.id === accentId) || ACCENTS[0];
  try {
    doc.documentElement.style.setProperty("--primary", a.hsl);
    doc.documentElement.style.setProperty("--ring", a.hsl);
    return true;
  } catch {
    return false;
  }
}

/** Has the reader changed anything, or are they on the shipped defaults? */
export const isDefault = (prefs) => {
  const p = normalise(prefs);
  return Object.keys(DEFAULTS).every((k) => p[k] === DEFAULTS[k]);
};
