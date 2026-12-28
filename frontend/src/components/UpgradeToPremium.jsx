import { useState } from "react";
import { ArrowUpRight, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { upgradeOffer } from "@/lib/upgrade";

// The way up for somebody who already subscribes. The amount is left to Stripe's page
// because only Stripe knows it: it depends on how much of the current plan is unused.
export default function UpgradeToPremium({ config }) {
  const { user, setAccount } = useAuth();
  const [busy, setBusy] = useState(false);
  const offer = upgradeOffer({ config, user });

  if (offer.kind === "none") return null;
  if (offer.kind === "message") {
    return (
      <p className="text-sm text-muted-foreground" data-testid="upgrade-message">
        To move to Premium, message us in the channel and we'll switch you over.
      </p>
    );
  }

  const go = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const { url, already } = await api.billingUpgrade();
      if (url) { window.location.href = url; return; }
      if (already) setAccount((await api.me()).user);
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't open the upgrade page. You haven't been charged.");
    }
    setBusy(false);
  };

  return (
    <div data-testid="upgrade-offer">
      <button onClick={go} disabled={busy} data-testid="upgrade-button"
        className="w-full inline-flex items-center justify-center gap-2 px-4 py-3 rounded-md bg-primary text-black font-semibold hover:opacity-90 transition-opacity disabled:opacity-50">
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUpRight className="h-4 w-4" />}
        Upgrade to Premium{offer.price ? ` — ${offer.price}` : ""}
      </button>
      <p className="mt-2 text-xs text-muted-foreground leading-relaxed">
        {offer.trialing
          ? "Your free trial carries on. When it ends you pay the Premium price instead."
          : "The time left on your current plan comes off the price. Stripe shows the exact amount, and you pay nothing until you confirm it there."}
      </p>
    </div>
  );
}
