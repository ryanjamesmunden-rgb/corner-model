// What each plan costs, in the words the join page uses.
//
// THE PRICES COME FROM STRIPE NOW. They used to be constants in this bundle, with a
// comment on them warning that "a mismatch shows a visitor one number and charges
// another" — and then exactly that happened: the weekly price was set up at £7.99 and the
// page advertised £7. A number typed in two places will disagree, and the half that is
// wrong is the half nobody redeploys.
//
// So /api/config serves `plan_prices` straight from the price IDs checkout uses, and
// everything below is formatting. The fallbacks exist for one case only — Stripe
// unreadable — because blank prices on a payment page would be worse than slightly stale
// ones.

// LAST-RESORT COPY, used only when the backend could not read Stripe at all. Deliberately
// the monthly price alone: it is the one that has not moved, and inventing a weekly
// number here would recreate the bug this file exists to end.
export const FALLBACK = { monthly: "£20", weekly: "" };

const INTERVAL_WORD = { month: "month", week: "week", day: "day", year: "year" };

/** `{amount: 799, label: "£7.99"}` → `"£7.99"`. Trims a trailing `.00`, because "£20.00
 *  per month" reads like a form field and "£20 per month" reads like a price. */
export const priceLabel = (p = null, plan = "monthly") => {
  const raw = p?.label || "";
  if (!raw) return FALLBACK[plan] || "";
  return raw.endsWith(".00") ? raw.slice(0, -3) : raw;
};

/** "per month", "per week" — or "every 2 weeks" when Stripe says the interval repeats. */
export const periodLabel = (p = null, plan = "monthly") => {
  const word = INTERVAL_WORD[p?.interval] || (plan === "weekly" ? "week" : "month");
  const n = Number(p?.interval_count) || 1;
  return n > 1 ? `every ${n} ${word}s` : `per ${word}`;
};

/**
 * What a weekly plan works out at monthly, said out loud.
 *
 * FOUR WEEKS IS NOT A MONTH, and the old copy quietly used it: £7 × 4 was shown as "about
 * £30 a month" when the real annualised figure for £7.99 is nearer £35. A page selling the
 * dearer option must not round the comparison in its own favour, so this uses 52 weeks
 * over 12 months and rounds to the nearest pound.
 *
 * Returns "" when there is nothing solid to compute from — saying nothing beats guessing
 * on a payment page.
 */
export const weeklyAsMonthly = (p = null) => {
  const amount = Number(p?.amount);
  if (!Number.isFinite(amount) || amount <= 0 || p?.interval !== "week") return "";
  const n = Number(p?.interval_count) || 1;
  const perMonth = (amount / 100) * (52 / n) / 12;
  const symbol = { gbp: "£", usd: "$", eur: "€" }[p?.currency] || "£";
  return `about ${symbol}${Math.round(perMonth)} a month`;
};

/**
 * The sub-heading under a plan's price.
 *
 * Monthly leads on value because it is the cheaper way to buy a month; weekly leads on
 * what it really costs over a month, because that is the fact a reader would otherwise
 * have to work out for themselves.
 */
export const planNote = (p = null, plan = "monthly") => {
  if (String(plan).startsWith("premium")) return "cancel any time";
  if (plan !== "weekly") return "Best value · cancel any time";
  const monthly = weeklyAsMonthly(p);
  return monthly ? `${monthly} · cancel any week` : "cancel any week";
};

// EVERY PLAN NAMES ITSELF. The page asked only "is it weekly", so any other plan was
// headed Monthly — a premium card would have been sold as the standard one.
const PLAN_TITLE = {
  monthly: "Monthly", weekly: "Weekly", quarterly: "Quarterly", annual: "Season ticket",
  premium: "Premium", premium_annual: "Premium season ticket",
};

export const planTitle = (plan = "monthly") => PLAN_TITLE[plan] || "Membership";

/** "£20/month" from what Stripe charges; `amount/week` for weekly. */
export const perPeriod = (p = null, plan = "monthly") => {
  const period = periodLabel(p, plan);
  return period.startsWith("per ") ? `${priceLabel(p, plan)}/${period.slice(4)}`
    : `${priceLabel(p, plan)} ${period}`;
};

/** Which plans carry the free trial: the ones billing.PLANS marks `trial: True`. A page
 *  offering one that checkout will not grant is the bug lib/trialOffer exists to stop. */
export const hasTrial = (plan) => plan === "monthly" || plan === "premium";
