// THE TIP JAR, WHICH MOST PEOPLE SHOULD NEVER SEE.
//
// donate.js holds who is asked and why. The short version: the box does not exist unless
// the owner sets DONATE_URL, and even then it is not shown to paying members by default,
// because somebody already on £20 a month being asked for a tip reads as double-dipping
// and quietly cheapens the subscription.
//
// IT ASKS ONCE AND DOES NOT NAG. No modal, no interstitial, no banner that follows you
// between pages — a card at the bottom of the account page, which is where somebody has
// gone to think about what this site is worth to them anyway.
import { Heart } from "lucide-react";
import { note, url } from "@/lib/donate";

export default function DonateBox({ config, className = "" }) {
  const href = url(config);
  if (!href) return null;

  return (
    <div className={`bg-card border border-border rounded-lg p-4 ${className}`}
      data-testid="donate-box">
      <div className="flex items-start gap-3">
        <Heart className="h-4 w-4 text-primary mt-0.5 shrink-0" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h3 className="font-head font-semibold text-sm">Tip jar</h3>
          <p className="text-[11px] text-muted-foreground mt-0.5">{note(config)}</p>
        </div>
        <a
          href={href}
          target="_blank"
          rel="noreferrer noopener"
          data-testid="donate-link"
          className="shrink-0 px-3 py-1.5 rounded-md border border-border text-xs
            font-medium hover:bg-white/5 hover:text-foreground transition-colors
            text-muted-foreground">
          Open
        </a>
      </div>
      {/* SAID OUT LOUD, because a tip jar on a site that already charges needs to be
          unambiguous about what it does not buy. */}
      <p className="text-[10px] text-muted-foreground/70 mt-2">
        Entirely optional and buys nothing — no picks, no access, no priority. The boards
        are the same either way.
      </p>
    </div>
  );
}
