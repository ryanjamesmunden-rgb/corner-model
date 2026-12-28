// What each plan costs, in the words the join page uses.
//
// THE BUG THESE EXIST FOR, in full: the page carried the weekly price as a constant
// reading "£7" while Stripe was set up to charge £7.99, and advertised "about £30 a
// month" when the real figure is nearer £35. Both numbers were typed by hand in a bundle
// that only changes on a redeploy. Every test here is about a figure on a payment page
// matching the one that takes the money.
import {
  hasTrial, perPeriod, planTitle,
  priceLabel, periodLabel, weeklyAsMonthly, planNote, FALLBACK,
} from "./planPrice.js";

// Exactly the shape backend/billing.plan_prices serves.
const weekly = (o = {}) => ({
  amount: 799, currency: "gbp", label: "£7.99", interval: "week", interval_count: 1, ...o,
});
const monthly = (o = {}) => ({
  amount: 2000, currency: "gbp", label: "£20.00", interval: "month", interval_count: 1, ...o,
});

describe("priceLabel", () => {
  it("shows the real weekly price, pence and all", () => {
    // THE ORIGINAL BUG. £7.99 in Stripe must not render as £7 on the page.
    expect(priceLabel(weekly(), "weekly")).toBe("£7.99");
  });

  it("drops a trailing .00, because £20.00 reads like a form field", () => {
    expect(priceLabel(monthly(), "monthly")).toBe("£20");
  });

  it("falls back to its own copy only when Stripe could not be read", () => {
    expect(priceLabel(null, "monthly")).toBe("£20");
    expect(priceLabel(undefined, "monthly")).toBe("£20");
  });

  it("invents no weekly price when Stripe is unreadable", () => {
    // Guessing a weekly figure here is how the bug happened in the first place. Empty is
    // the honest answer; the card renders the plan without a number rather than a wrong
    // one over a payment button.
    expect(FALLBACK.weekly).toBe("");
    expect(priceLabel(null, "weekly")).toBe("");
  });

  it("carries a non-sterling symbol through from Stripe", () => {
    expect(priceLabel({ label: "$9.99" }, "weekly")).toBe("$9.99");
  });
});

describe("periodLabel", () => {
  it("names the interval Stripe actually holds", () => {
    expect(periodLabel(weekly(), "weekly")).toBe("per week");
    expect(periodLabel(monthly(), "monthly")).toBe("per month");
  });

  it("says so when the interval repeats", () => {
    // A fortnightly price exists in Stripe as interval=week, interval_count=2. Rendering
    // that as "per week" would halve the advertised price.
    expect(periodLabel(weekly({ interval_count: 2 }), "weekly")).toBe("every 2 weeks");
  });

  it("guesses from the plan name when Stripe is unreadable", () => {
    expect(periodLabel(null, "weekly")).toBe("per week");
    expect(periodLabel(null, "monthly")).toBe("per month");
  });
});

describe("weeklyAsMonthly", () => {
  it("uses 52 weeks over 12 months, not four weeks", () => {
    // £7.99 x 52 / 12 = £34.62. The old copy said "about £30", which was four weeks
    // dressed up as a month — a page selling the dearer option rounding the comparison
    // in its own favour.
    expect(weeklyAsMonthly(weekly())).toBe("about £35 a month");
  });

  it("handles a fortnightly price", () => {
    // £7.99 every two weeks is half the monthly rate of a weekly one.
    expect(weeklyAsMonthly(weekly({ interval_count: 2 }))).toBe("about £17 a month");
  });

  it("says nothing rather than guessing", () => {
    expect(weeklyAsMonthly(null)).toBe("");
    expect(weeklyAsMonthly(monthly())).toBe("");          // not a weekly price
    expect(weeklyAsMonthly(weekly({ amount: 0 }))).toBe("");
    expect(weeklyAsMonthly(weekly({ amount: "lots" }))).toBe("");
  });

  it("follows the currency Stripe reports", () => {
    expect(weeklyAsMonthly(weekly({ currency: "usd", amount: 999 })))
      .toBe("about $43 a month");
  });
});

describe("planNote", () => {
  it("tells a weekly reader what it costs over a month", () => {
    expect(planNote(weekly(), "weekly")).toBe("about £35 a month · cancel any week");
  });

  it("drops the comparison rather than inventing one", () => {
    expect(planNote(null, "weekly")).toBe("cancel any week");
  });

  it("leads on value for monthly", () => {
    expect(planNote(monthly(), "monthly")).toBe("Best value · cancel any time");
  });
});

describe("a premium card is sold as premium", () => {
  const premium = { label: "£35.00", interval: "month", interval_count: 1 };

  it("is not headed Monthly, and quotes its own price", () => {
    expect(planTitle("premium")).toBe("Premium");
    expect(perPeriod(premium, "premium")).toBe("£35/month");
    expect(planNote(premium, "premium")).toBe("cancel any time");
  });

  it("leaves the plans already on sale reading as they did", () => {
    expect(planTitle("monthly")).toBe("Monthly");
    expect(planTitle("weekly")).toBe("Weekly");
    expect(perPeriod(null, "monthly")).toBe("£20/month");
    expect(perPeriod({ label: "£7.99", interval: "week" }, "weekly")).toBe("£7.99/week");
  });

  it("offers the trial only where checkout grants one", () => {
    expect(["monthly", "premium"].every(hasTrial)).toBe(true);
    expect(["weekly", "quarterly", "annual", "premium_annual"].some(hasTrial)).toBe(false);
  });
});
