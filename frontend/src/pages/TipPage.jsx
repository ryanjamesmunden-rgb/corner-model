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
// The amounts match billing.TIP_AMOUNTS. The backend refuses anything else, so a button
// added here without the list changing there would only ever show an error.
const AMOUNTS = [3, 5, 10, 20, 50, 100];

export default function TipPage() {
  const [params] = useSearchParams();
  const thanks = params.get("thanks") === "1";
  const [busy, setBusy] = useState(null);

  const tip = async (amount) => {
    if (busy) return;
    setBusy(amount);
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
