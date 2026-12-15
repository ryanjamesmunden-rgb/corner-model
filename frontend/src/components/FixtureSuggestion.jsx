import { Target, Check, Minus } from "lucide-react";
import { reason, suggest } from "@/lib/suggestion";

// WHETHER THIS GAME IS WORTH ANYTHING, BEFORE THE READER SCROLLS.
//
// The ladders below this panel are the evidence; this is the answer. One row per group —
// match total, home side, away side — each saying whether it carries value and which line
// does, with the single best named at the top. A group with nothing still gets a row,
// because "nothing here" is a result and a row that disappears looks like one that broke.
//
// WHAT THE TICK MEANS, EXACTLY. The line is priced inside 1.60-7.00, clears the EV floor,
// its venue record is at or above what the price needs, AND it has landed more often than
// not. A line the record contradicts gets no tick however large its EV — those rules are
// in lib/suggestion.js with the reasons.
//
// THE THREE TIERS, and why they are coloured and not just ranked. A reader scanning the
// page should be able to tell a run from a priced guess without reading a percentage:
//
//     streak   fire, cyan    both ends on a current run of 5 or more
//     hot      cyan          the weaker end has landed in 8 of 10 or more
//     value    green         priced, +EV, and lands more often than not
//
// Cyan is the site's own accent (--primary), so the strongest claim wears the brand
// colour and the ordinary one wears the green that means "edge" everywhere else here.
// The tier itself is decided in lib/suggestion.js; this file only paints it.

const TONE = {
  streak: { text: "text-primary", chip: "bg-primary/15 border-primary/45 text-primary" },
  hot: { text: "text-primary", chip: "bg-primary/15 border-primary/45 text-primary" },
  value: { text: "text-tone-strong-fg",
           chip: "bg-tone-strong/20 border-tone-strong/45 text-tone-strong-fg" },
};
const tone = (tier) => TONE[tier] || TONE.value;

const Row = ({ row, dim }) => {
  const r = reason(row);
  const t = tone(row.tier);
  return (
    <div data-testid={`suggestion-${row.key}`}
      className="flex items-start justify-between gap-3 py-2 border-t border-border/50 first:border-t-0">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          {row.tier === "streak"
            ? <span className="text-[13px] leading-none shrink-0" aria-hidden="true">🔥</span>
            : row.value
              ? <Check className={`h-3.5 w-3.5 shrink-0 ${t.text}`} />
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
          <div className={`font-mono-data text-sm ${t.text}`}>
            {row.best.ev > 0 ? "+" : ""}{row.best.ev.toFixed(0)}%
          </div>
          {row.measured && (
            // HOW OFTEN IT LANDS, not only how far it clears break-even. A reader asked
            // for "8/10 or more" in a colour, so the number behind the colour is here.
            <div className="font-mono-data text-[11px] text-muted-foreground">
              {row.best.weak.toFixed(0)}% · +{row.best.margin.toFixed(0)}pp
            </div>
          )}
        </div>
      )}
    </div>
  );
};

// A "BOTH DEFENCES ARE TIGHT" NOTE USED TO SIT UNDER THESE ROWS. measure_suppression
// took it out: across 549 such fixtures the total came in at 9.67 against a model
// expecting 9.49, so they land ABOVE the price, not below, and the over-9 gap (+6.0)
// is the random control's (+6.0) to one decimal place. The model already reads tight
// defences -- lambda is built from corners conceded -- so the note was repeating the
// price back and then pointing the wrong way on top of it. Do not re-add it without
// re-running that harness.
export default function FixtureSuggestion({ groups }) {
  const { rows, main } = suggest(groups);
  if (!rows.length) return null;

  return (
    <div data-testid="fixture-suggestion"
      className="bg-card border border-border rounded-lg px-3.5 py-3 sm:px-5 sm:py-4">
      <div className="flex items-center gap-2 mb-2">
        <Target className="h-4 w-4 text-primary" />
        <h2 className="font-head text-sm font-semibold tracking-tight">Suggestion</h2>
        {main ? (
          <span data-testid="suggestion-headline" data-tier={main.tier}
            className={`font-mono-data text-xs px-2 py-0.5 rounded border ${tone(main.tier).chip}`}>
            {main.tier === "streak" ? "🔥 " : ""}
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
      <p className="text-[11px] text-muted-foreground/70 mt-2.5 leading-snug">
        Priced 1.60–7.00, +5% EV or better, landed in more than half its games, and the
        venue record at or above what the price needs. 🔥 is a current run of 5 at both
        ends; cyan is 8 in 10 or better. The ladders below are the evidence this reads.
      </p>
    </div>
  );
}
