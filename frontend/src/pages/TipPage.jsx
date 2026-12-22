import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CornerDownRight, Heart, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";

// THE TIP JAR, AS A PAGE OF ITS OWN: thecornermodel.com/tip.
//
// Built so a tip can be taken through the Stripe account the subscriptions already use,
// without anyone making a Payment Link in the dashboard. Pick an amount, pay on Stripe's
// own page, come back here to a thank-you. Nothing about a membership changes: see
// billing.create_tip_session.
//
// Outside the app chrome, like /join and /faq: the link is posted in the channels and the
// person opening it wants to pay and go, not a league switcher.
//
// The buttons match billing.TIP_AMOUNTS, and a typed amount must sit in TIP_MIN..TIP_MAX,
// whole pounds. The backend checks the same range, so these are a courtesy, not the guard.
const AMOUNTS = [3, 5, 10, 20, 50, 100];
const MIN = 2;
const MAX = 500;

/** A typed amount as whole pounds, or null when it is not one the backend will take. */
export const parseTip = (raw) => {
  const t = String(raw ?? "").trim().replace(/^£/, "");
  if (!/^\d+$/.test(t)) return null;
  const n = Number(t);
  return n >= MIN && n <= MAX ? n : null;
};

export default function TipPage() {
  const [params] = useSearchParams();
  const thanks = params.get("thanks") === "1";
  // Which control is working: an amount for a button, "custom" for the typed one, so a
  // typed £5 does not set the £5 button spinning as well.
  const [busy, setBusy] = useState(null);
  const [custom, setCustom] = useState("");
  const customAmount = parseTip(custom);

  const tip = async (amount, key = amount) => {
    if (busy) return;
    setBusy(key);
    try {
      const { url } = await api.tipCheckout(amount);
      window.location.assign(url);
    } catch (e) {
      // The backend's own sentence when it has one: "Tips are not set up yet" is more
      // use than a generic failure.
      toast.error(e?.response?.data?.detail || "Couldn't open the payment page — try again");
      setBusy(null);
    }
  };

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-border">
        <div className="max-w-3xl mx-auto px-5 py-4 flex items-center gap-2">
          <CornerDownRight className="h-4 w-4 text-primary" />
          <Link to="/scanner" className="font-head font-bold">Corner Model</Link>
        </div>
      </header>

      <main className="max-w-xl mx-auto px-5 py-12 space-y-8">
        {thanks ? (
          <div className="space-y-3" data-testid="tip-thanks">
            <Heart className="h-8 w-8 text-primary" />
            <h1 className="font-head text-3xl font-bold tracking-tight">Thank you 🙏</h1>
            <p className="text-muted-foreground">
              Your tip has gone through. It goes straight back into the model: the odds
              data, the site and the hours behind the board. It means a lot.
            </p>
            <Link to="/scanner"
              className="inline-flex items-center text-sm font-semibold px-4 py-2.5 rounded-md bg-primary text-black hover:opacity-90 transition-opacity">
              Back to the board
            </Link>
          </div>
        ) : (
          <>
            <div className="space-y-3">
              <h1 className="font-head text-3xl font-bold tracking-tight">Tip jar</h1>
              <p className="text-muted-foreground">
                If the picks have been good to you and you'd like to say thanks, pick an
                amount below. It goes back into the odds data, the site and the time behind
                the board.
              </p>
              <p className="text-muted-foreground text-sm">
                Completely optional. VIP stays the same price, and everyone gets the same
                picks whether they tip or not.
              </p>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3" data-testid="tip-amounts">
              {AMOUNTS.map((a) => (
                <button key={a} type="button" onClick={() => tip(a)} disabled={!!busy}
                  data-testid={`tip-${a}`}
                  className="h-16 rounded-lg border border-primary/40 bg-card font-head text-2xl font-bold
                             hover:bg-primary hover:text-black transition-colors disabled:opacity-50
                             inline-flex items-center justify-center">
                  {busy === a ? <Loader2 className="h-5 w-5 animate-spin" /> : `£${a}`}
                </button>
              ))}
            </div>

            <form className="flex gap-3" data-testid="tip-custom"
              onSubmit={(e) => { e.preventDefault(); if (customAmount) tip(customAmount, "custom"); }}>
              <label className="flex-1 min-w-0 flex items-center h-14 rounded-lg border border-border bg-card px-4
                                focus-within:border-primary/60">
                <span className="font-head text-xl font-bold text-muted-foreground mr-1">£</span>
                <input value={custom} onChange={(e) => setCustom(e.target.value)}
                  inputMode="numeric" pattern="[0-9]*" placeholder="Other amount"
                  aria-label="Other amount in pounds" data-testid="tip-custom-input"
                  className="flex-1 min-w-0 w-full bg-transparent outline-none font-head text-xl font-bold
                             placeholder:text-muted-foreground/60 placeholder:font-sans placeholder:text-base placeholder:font-normal" />
              </label>
              <button type="submit" disabled={!customAmount || !!busy} data-testid="tip-custom-go"
                className="h-14 px-5 rounded-lg bg-primary text-black font-semibold hover:opacity-90
                           transition-opacity disabled:opacity-40 inline-flex items-center justify-center shrink-0 min-w-[96px]">
                {busy === "custom" ? <Loader2 className="h-5 w-5 animate-spin" />
                  : customAmount ? `Tip £${customAmount}` : "Tip"}
              </button>
            </form>
            {custom.trim() && !customAmount && (
              <p className="text-xs text-amber-400 -mt-5" data-testid="tip-custom-hint">
                Whole pounds from £{MIN} to £{MAX}.
              </p>
            )}

            <p className="text-xs text-muted-foreground">
              You'll pay on Stripe's secure page. Card details never touch this site.
            </p>
          </>
        )}

        <p className="text-xs text-muted-foreground/70 pt-4 border-t border-border">
          18+. Please gamble responsibly —{" "}
          <a href="https://www.begambleaware.org" target="_blank" rel="noopener noreferrer"
            className="underline hover:text-foreground">BeGambleAware.org</a>
        </p>
      </main>
    </div>
  );
}
