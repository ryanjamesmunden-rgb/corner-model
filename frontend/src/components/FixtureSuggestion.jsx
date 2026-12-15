import { Target, Check, Minus, ShieldAlert } from "lucide-react";
import { reason, suggest } from "@/lib/suggestion";
import { suppression } from "@/lib/suppression";

// WHETHER THIS GAME IS WORTH ANYTHING, BEFORE THE READER SCROLLS.
//
// The ladders below this panel are the evidence; this is the answer. One row per group —
// match total, home side, away side — each saying whether it carries value and which line
// does, with the single best named at the top. A group with nothing still gets a row,
// because "nothing here" is a result and a row that disappears looks like one that broke.
//
// WHAT THE TICK MEANS, EXACTLY. The line is priced inside 1.60-7.00, clears the EV floor,
// AND its venue record is at or above what the price needs. A line the record contradicts
// gets no tick however large its EV — that rule is in lib/suggestion.js with the reason.

const Row = ({ row, dim }) => {
  const r = reason(row);
  return (
    <div data-testid={`suggestion-${row.key}`}
      className="flex items-start justify-between gap-3 py-2 border-t border-border/50 first:border-t-0">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          {row.value
            ? <Check className="h-3.5 w-3.5 shrink-0 text-tone-strong-fg" />
            : <Minus className="h-3.5 w-3.5 shrink-0 text-muted-foreground/50" />}
          <span className={`text-xs uppercase tracking-wider ${dim ? "text-muted-foreground/60" : "text-muted-foreground"}`}>
            {row.label}
          </span>
        </div>
        {row.value ? (
          <>
            <p className="font-mono-data text-sm mt-1 ml-5">
              <span className="text-foreground">{row.best.market.label}</span>
              <span className="text-muted-foreground"> @ </span>
              <span className="text-foreground">{row.best.price.toFixed(2)}</span>
              {row.best.market.book_name && (
                <span className="text-muted-foreground text-xs"> {row.best.market.book_name}</span>
              )}
              {/* A HAND-TYPED PRICE SAYS SO HERE TOO. The ladder flags it further down,
                  but this panel is what a reader acts on, and the one that cost 1.69u
                  was a typed price nobody re-checked. */}
              {!row.best.market.book_name && row.best.market.typed && (
                <span className="text-tone-streak-fg text-xs"> typed</span>
              )}
            </p>
            {r && <p className="text-[11px] text-muted-foreground mt-0.5 ml-5 leading-snug">{r}</p>}
          </>
        ) : (
          <p className="text-[11px] text-muted-foreground/70 mt-1 ml-5 leading-snug">
            No line here clears the price it needs.
          </p>
        )}
      </div>
      {row.value && (
        <div className="shrink-0 text-right">
          <div className="font-mono-data text-sm text-tone-strong-fg">
            {row.best.ev > 0 ? "+" : ""}{row.best.ev.toFixed(0)}%
          </div>
          {row.measured && (
            <div className="font-mono-data text-[11px] text-muted-foreground">
              +{row.best.margin.toFixed(0)}pp
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default function FixtureSuggestion({ groups, defences }) {
  const { rows, main } = suggest(groups);
  // A CAUTION, NOT A VETO. It sits under the rows rather than replacing them, because a
  // suppressed game still has lines worth taking — lower down the ladder than either
  // side's own record suggests. See lib/suppression.js for the game that prompted it.
  const quiet = suppression(defences || {});
  if (!rows.length) return null;

  return (
    <div data-testid="fixture-suggestion"
      className="bg-card border border-border rounded-lg px-3.5 py-3 sm:px-5 sm:py-4">
      <div className="flex items-center gap-2 mb-2">
        <Target className="h-4 w-4 text-primary" />
        <h2 className="font-head text-sm font-semibold tracking-tight">Suggestion</h2>
        {main ? (
          <span data-testid="suggestion-headline"
            className="font-mono-data text-xs px-2 py-0.5 rounded border bg-tone-strong/20 border-tone-strong/45 text-tone-strong-fg">
            {main.label} · {main.best.market.label} @ {main.best.price.toFixed(2)}
          </span>
        ) : (
          <span data-testid="suggestion-headline"
            className="font-mono-data text-xs px-2 py-0.5 rounded border border-border/60 text-muted-foreground">
            No value
          </span>
        )}
      </div>
      {rows.map((row) => <Row key={row.key} row={row} dim={!row.value} />)}
      {quiet && (
        <div data-testid="suggestion-suppression"
          className="flex items-start gap-2 mt-2.5 rounded border bg-tone-streak/15 border-tone-streak/40 px-2.5 py-2">
          <ShieldAlert className="h-3.5 w-3.5 shrink-0 mt-0.5 text-tone-streak-fg" />
          <div className="min-w-0">
            <p className="text-xs text-tone-streak-fg font-medium">{quiet.title}</p>
            <p className="text-[11px] text-muted-foreground mt-0.5 leading-snug">{quiet.detail}</p>
          </div>
        </div>
      )}
      <p className="text-[11px] text-muted-foreground/70 mt-2.5 leading-snug">
        Priced 1.60–7.00, +5% EV or better, and the venue record at or above what the price
        needs. The ladders below are the evidence this reads.
      </p>
    </div>
  );
}
