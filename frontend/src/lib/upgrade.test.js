import { upgradeOffer } from "./upgrade";

const config = {
  plans: ["monthly", "premium_annual", "premium"],
  plan_tiers: { monthly: "standard", premium: "premium", premium_annual: "premium" },
  plan_prices: { premium: { label: "£35.00", interval: "month" } },
};
const paying = { member: true, member_source: "stripe", tier: "standard" };

describe("who is offered the upgrade", () => {
  it("gives a Stripe subscriber the button, with Stripe's price", () => {
    expect(upgradeOffer({ config, user: paying }))
      .toEqual({ kind: "button", plan: "premium", price: "£35/month", trialing: false });
  });

  it("offers nothing until premium is on sale", () => {
    const now = { plans: ["monthly", "weekly"], plan_tiers: { monthly: "standard", weekly: "standard" } };
    expect(upgradeOffer({ config: now, user: paying }).kind).toBe("none");
    expect(upgradeOffer({ config: null, user: paying }).kind).toBe("none");
  });

  it("never offers it to somebody who has it, or who is not a member", () => {
    expect(upgradeOffer({ config, user: { ...paying, tier: "premium" } }).kind).toBe("none");
    expect(upgradeOffer({ config, user: { member: false } }).kind).toBe("none");
    expect(upgradeOffer({ config, user: null }).kind).toBe("none");
  });

  it("sends a member without a Stripe subscription to a person, not a second bill", () => {
    expect(upgradeOffer({ config, user: { ...paying, member_source: "code" } }).kind).toBe("message");
    expect(upgradeOffer({ config, user: { ...paying, member_source: "legacy" } }).kind).toBe("message");
  });
});
