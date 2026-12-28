import { perPeriod } from "./planPrice";

/**
 * What to offer this account about premium, from /api/config and the signed-in user.
 *
 *   "none"     not on sale, already on it, or not a member (who joins rather than upgrades)
 *   "button"   a Stripe subscriber, who can switch themselves
 *   "message"  a member without a Stripe subscription. They may still pay through the old
 *              link, so a self-serve purchase could bill them twice.
 */
export const upgradeOffer = ({ config, user }) => {
  const tiers = config?.plan_tiers || {};
  const plans = (config?.plans || []).filter((p) => tiers[p] === "premium");
  if (!plans.length || !user?.member || user.tier === "premium") return { kind: "none" };
  if (user.member_source !== "stripe") return { kind: "message" };
  // The same choice billing.premium_plan makes: monthly when it is on sale.
  const plan = plans.includes("premium") ? "premium" : plans[0];
  const price = config?.plan_prices?.[plan];
  return { kind: "button", plan, price: price ? perPeriod(price, plan) : "",
           trialing: user.subscription_status === "trialing" };
};
