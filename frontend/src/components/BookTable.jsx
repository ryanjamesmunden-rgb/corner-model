// WHICH BOOKMAKER IS WORTH AN ACCOUNT.
//
// The board already names the best price on every row and BookOdds opens to show what
// the rest quoted. This answers the question those cannot: across every price on file,
// which books keep turning up on top, which keep turning up at the bottom, and what it
// costs to hold only one account. book_table.py has the method, bookTable.js the wording.
//
// LOADS ON OPEN, NOT ON MOUNT. The board is re-fetched on every filter change and this
// answer does not move between them, so it is a separate call made once when somebody
// actually opens the section.
//
// NOT SORTED ON TIMES-BEST, and that is the whole point of the table. A book can top the
// market twice in forty and be the one account worth holding, because the other
// thirty-eight times it was a tick behind. The order is cost.
import { useState } from "react";
import { Landmark } from "lucide-react";
import { api } from "@/lib/api";
import {
  caveat, costTone, hasTable, headline, ranked, spreadCost, thin, worstLine,
} from "@/lib/bookTable";

const TONE = {
  good: "text-emerald-400",
  fair: "text-amber-400",
  poor: "text-red-400",
  muted: "text-muted-foreground",
};

function Row({ r, rank }) {
  const tone = TONE[costTone(r.cost_vs_best)];
  return (
    <tr className="border-t border-border/60" data-testid={`book-row-${r.book}`}>
      <td className="py-1.5 pr-2 text-muted-foreground tabular-nums">{rank ?? "—"}</td>
      <td className="py-1.5 pr-2 font-medium">{r.book}</td>
      <td className={`py-1.5 pr-2 text-right font-mono-data font-semibold ${tone}`}>
        {typeof r.cost_vs_best === "number" ? `${r.cost_vs_best.toFixed(2)}%` : "—"}
      </td>
      <td className="py-1.5 pr-2 text-right font-mono-data text-muted-foreground">
        {r.best_pct != null ? `${r.best_pct.toFixed(0)}%` : "—"}
      </td>
      <td className="py-1.5 pr-2 text-right font-mono-data text-muted-foreground">
        {r.worst_pct != null ? `${r.worst_pct.toFixed(0)}%` : "—"}
      </td>
      {/* THE DENOMINATOR, ALWAYS. A book seen 40 times and one seen 1,200 are not the
          same evidence once both are a percentage. */}
      <td className="py-1.5 text-right font-mono-data text-muted-foreground/70">
        {r.markets?.toLocaleString?.() ?? r.markets}
      </td>
    </tr>
  );
}

export default function BookTable() {
  const [state, setState] = useState({ status: "idle", data: null });

  const load = () => {
    if (state.status !== "idle") return;
    setState({ status: "loading", data: null });
    api.bookTable()
      .then((data) => setState({ status: "ready", data }))
      .catch(() => setState({ status: "error", data: null }));
  };

  const d = state.data;
  const gap = spreadCost(d);

  return (
    <details className="bg-card border border-border rounded-lg" data-testid="book-table"
      onToggle={(e) => { if (e.currentTarget.open) load(); }}>
      <summary className="px-4 py-3 cursor-pointer list-none flex items-center gap-2 text-sm
                          font-head font-semibold hover:text-primary transition-colors
                          [&::-webkit-details-marker]:hidden">
        <Landmark className="h-4 w-4 text-muted-foreground" />
        Best &amp; worst bookmakers
        <span className="font-sans font-normal text-xs text-muted-foreground ml-1">
          — which account actually pays
        </span>
      </summary>

      <div className="px-4 pb-4 space-y-3">
        {state.status === "loading" && (
          <p className="text-[11px] text-muted-foreground" data-testid="book-table-loading">
            Comparing every book's price across the prices on file…
          </p>
        )}
        {state.status === "error" && (
          <p className="text-[11px] text-red-400" data-testid="book-table-error">
            Couldn't load the bookmaker comparison just now. Try again in a moment.
          </p>
        )}
        {state.status === "ready" && !hasTable(d) && (
          <p className="text-[11px] text-muted-foreground" data-testid="book-table-empty">
            Not enough priced markets yet to compare bookmakers. This fills in as the
            odds feed runs.
          </p>
        )}
        {state.status === "ready" && hasTable(d) && (
          <>
            <p className="text-[11px] text-muted-foreground">{headline(d)}</p>
            {gap !== null && (
              <div className="rounded-md border border-border bg-secondary/50 px-3 py-2"
                data-testid="book-table-gap">
                <div className="text-[10px] uppercase tracking-wider text-muted-foreground">
                  Cost of the wrong account
                </div>
                <div className="font-mono-data text-xl font-semibold text-foreground">
                  {gap.toFixed(1)}%
                </div>
                <p className="text-[11px] text-muted-foreground mt-0.5">{worstLine(d)}</p>
              </div>
            )}

            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-muted-foreground text-[10px] uppercase tracking-wider">
                    <th className="text-left font-medium pb-1 pr-2">#</th>
                    <th className="text-left font-medium pb-1 pr-2">Book</th>
                    <th className="text-right font-medium pb-1 pr-2"
                      title="Average amount given up by taking this book's price instead of the best available">
                      Gives up
                    </th>
                    <th className="text-right font-medium pb-1 pr-2">Top price</th>
                    <th className="text-right font-medium pb-1 pr-2">Bottom</th>
                    <th className="text-right font-medium pb-1">Markets</th>
                  </tr>
                </thead>
                <tbody>
                  {ranked(d.rows).map((r, i) => <Row key={r.book} r={r} rank={i + 1} />)}
                  {/* LISTED BUT NOT RANKED. "We barely see this book" is worth knowing,
                      and leaving them out entirely would make the table look complete
                      when it is not. */}
                  {thin(d.rows).map((r) => <Row key={r.book} r={r} rank={null} />)}
                </tbody>
              </table>
            </div>

            <p className="text-[10px] text-muted-foreground/70" data-testid="book-table-caveat">
              {caveat(d)}
            </p>
          </>
        )}
      </div>
    </details>
  );
}
