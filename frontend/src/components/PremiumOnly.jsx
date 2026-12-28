import { Lock } from "lucide-react";

// The wall for somebody who already pays, on a board their plan does not include.
//
// NOT MembersOnly, whose asks are "sign in", "enter your code" and "not a member yet" —
// all three wrong for a paying member. It has no buy button either: checkout refuses an
// account that already has a subscription, so a button here would lead to an error.
export default function PremiumOnly() {
  return (
    <div className="bg-card border border-border rounded-lg p-6 sm:p-10 text-center" data-testid="premium-only">
      <div className="h-10 w-10 rounded-full bg-secondary border border-border grid place-items-center mx-auto">
        <Lock className="h-4 w-4 text-muted-foreground" />
      </div>
      <h2 className="font-head font-semibold text-xl mt-4">The combined board is on Premium</h2>
      <p className="text-sm text-muted-foreground mt-2 max-w-md mx-auto leading-relaxed">
        Your membership covers the Value Finder, the week card and the Bets board. This shortlist is on the Premium
        plan. To move up, message us in the channel and we'll switch you over.
      </p>
    </div>
  );
}
