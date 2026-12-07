// UNITS, IN THE READER'S OWN MONEY.
//
// Every record on this site is in units at a flat 1u stake, which is the right way to
// compare bets of different sizes and the wrong way to feel anything. "+12.4u" is a
// number you have to translate before it means a week's work or a round of drinks, and
// most people never do — so a genuinely good month reads as abstract.
//
// UNITS STAY THE SOURCE OF TRUTH, exactly as decimal does for odds. Nothing here is
// stored, settled or compared in money; this converts for display at a stake the reader
// sets, and if they never set one they keep seeing units.
//
// THE STAKE IS THE READER'S, NOT A GUESS. There is no default pound value, because
// inventing one would put a number on the screen that looks like a claim about their
// bankroll. Money appears only once somebody has said what a unit is worth to them.

export const CURRENCIES = [
  { code: "GBP", symbol: "£", label: "Pound" },
  { code: "EUR", symbol: "€", label: "Euro" },
  { code: "USD", symbol: "$", label: "US dollar" },
  { code: "CAD", symbol: "C$", label: "Canadian dollar" },
  { code: "AUD", symbol: "A$", label: "Australian dollar" },
  { code: "NGN", symbol: "₦", label: "Naira" },
  { code: "INR", symbol: "₹", label: "Rupee" },
  { code: "BRL", symbol: "R$", label: "Real" },
  { code: "ZAR", symbol: "R", label: "Rand" },
];

export const symbolFor = (code) =>
  CURRENCIES.find((c) => c.code === code)?.symbol || "";

const num = (v) => {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

/**
 * Is money switched on?
 *
 * BOTH a currency and a stake above zero. A currency with no stake cannot convert
 * anything, and a stake with no currency would print a bare number that could be pounds
 * or naira — which is worse than units, because units at least say what they are.
 */
export const moneyOn = (prefs) =>
  !!prefs?.currency && (num(prefs?.unitStake) || 0) > 0;

/**
 * Units as money, or null when money is off.
 *
 * NO EXCHANGE RATE ANYWHERE. The stake is denominated in whatever the reader chose, so
 * 1u at a £25 stake is £25 and the site never needs to know what a pound is worth. A
 * conversion rate would be a live number this site does not have and would go stale
 * silently, which on a P/L figure is the worst kind of wrong.
 */
export function unitsToMoney(units, prefs) {
  const u = num(units);
  if (u === null || !moneyOn(prefs)) return null;
  return u * num(prefs.unitStake);
}

/**
 * A money figure as text.
 *
 * SIGNED BY DEFAULT, because almost every number this converts is a profit or loss and a
 * bare "£25" beside a losing month is a misread waiting to happen. Whole currency units
 * for anything from ten up — nobody needs the pence on a +£412.50 month, and the extra
 * two digits make a column of figures harder to scan — and two places below that, where
 * they are the difference between a result and nothing.
 */
export function formatMoney(value, prefs, { sign = true, places } = {}) {
  const v = num(value);
  if (v === null || !prefs?.currency) return null;
  const sym = symbolFor(prefs.currency);
  const abs = Math.abs(v);
  const dp = places !== undefined ? places : abs >= 10 ? 0 : 2;
  const body = abs.toLocaleString(undefined, {
    minimumFractionDigits: dp, maximumFractionDigits: dp,
  });
  const lead = !sign ? "" : v > 0 ? "+" : v < 0 ? "−" : "";
  return `${lead}${sym}${body}`;
}

/** "+12.4u" — the units figure itself, which never goes away. */
export function formatUnits(units, { sign = true, places = 2 } = {}) {
  const u = num(units);
  if (u === null) return null;
  const trimmed = Number(u.toFixed(places));
  const lead = !sign ? "" : trimmed > 0 ? "+" : trimmed < 0 ? "−" : "";
  return `${lead}${Math.abs(trimmed)}u`;
}

/**
 * The pair, as the boards print it: units first, money after.
 *
 * UNITS LEAD DELIBERATELY. They are what the record is kept in and what another reader's
 * figure can be compared against; the money is the translation, so it sits in brackets
 * rather than replacing the thing it translates. Returns just the units when money is off.
 */
export function unitsWithMoney(units, prefs, opts = {}) {
  const u = formatUnits(units, opts);
  if (u === null) return null;
  const m = formatMoney(unitsToMoney(units, prefs), prefs, opts);
  return m ? `${u} (${m})` : u;
}

/**
 * Places for an EXACT amount — one bet's stake or its returns.
 *
 * The rounding rule above is for summaries, where nobody needs the pence on a +£412.50
 * month and two extra digits make a column harder to scan. It is wrong here: "returns
 * £48" when the slip will pay £47.75 is a figure somebody could check against their
 * account and find wrong. So pence appear whenever there are any, and not when there
 * are not — £75, not £75.00.
 */
const exactPlaces = (v) => (Number.isInteger(Number(v)) ? 0 : 2);

/**
 * What a stake of N units costs, for a slip or a pick card.
 *
 * Unsigned: a stake is not a profit and a leading + on it reads as a win.
 */
export function stakeCost(units, prefs) {
  const v = unitsToMoney(units, prefs);
  return formatMoney(v, prefs, { sign: false, places: exactPlaces(v) });
}

/** The returns a winning bet at these odds and stake would pay back, stake included. */
export function returnsAt(units, odds, prefs) {
  const o = num(odds);
  const u = num(units);
  if (o === null || u === null || o <= 1) return null;
  const v = unitsToMoney(u * o, prefs);
  return formatMoney(v, prefs, { sign: false, places: exactPlaces(v) });
}
