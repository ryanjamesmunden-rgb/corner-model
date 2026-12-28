import { useEffect, useState } from "react";
import { Lock } from "lucide-react";
import { api } from "@/lib/api";
import UpgradeToPremium from "@/components/UpgradeToPremium";

// The wall for somebody who already pays, on a board their plan does not include.
//
// NOT MembersOnly, whose asks are "sign in", "enter your code" and "not a member yet" —
// all three wrong for a paying member.
export default function PremiumOnly() {
  const [config, setConfig] = useState(null);
  useEffect(() => { api.config().then(setConfig).catch(() => setConfig({})); }, []);
  return (
    <div className="bg-card border border-border rounded-lg p-6 sm:p-10 text-center" data-testid="premium-only">
      <div className="h-10 w-10 rounded-full bg-secondary border border-border grid place-items-center mx-auto">
        <Lock className="h-4 w-4 text-muted-foreground" />
      </div>
      <h2 className="font-head font-semibold text-xl mt-4">The combined board is on Premium</h2>
      <p className="text-sm text-muted-foreground mt-2 max-w-md mx-auto leading-relaxed">
        Premium is everything you have now, plus this shortlist: only teams that two or more of our boards agree on for
        the same game.
      </p>
      <div className="mt-6 max-w-sm mx-auto"><UpgradeToPremium config={config} /></div>
    </div>
  );
}
