import { recordPrice, tallyAt } from "@/lib/atLine";
import { whyItHit } from "@/lib/whyItHit";

// WHAT A PICKED LINE IS WORTH, AND WHAT IT IS MADE OF.
//
// Both charts above this let a reader move the line and both answered with one number.
// This answers with the three a decision needs: what a book pays at that exact line, what
// the line is worth from the model and from the record, and which games the record is.
//
// IT IS NOT SHOWN UNTIL THE READER PICKS. Every chart opens on a line nobody chose -- the
// one nearest the projection -- and putting a price under it would be the page suggesting
// a bet off a default. So the panel is staggered behind a deliberate tap, and the charts
// pass `shown` only once their own line state has been set by hand.
//
// THE RECORD PRICE IS A HIT RATE IN ODDS, not a forecast, and it is printed with its
// denominator every time. 1/(6/10) is 1.67 over ten games; over four it is a number with
// a confident face and nothing behind it, which is why `recordPrice` refuses a sweep.

const f2 = (v) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(2) : null);

/** One figure with its name under it, greyed where there is nothing to report. */
const Fig = ({ label, value, sub, tone = "", testId, title }) => (
  <div className="min-w-0" data-testid={testId} title={title}>
    <p className={`font-mono-data text-base leading-none truncate ${tone || "text-foreground"}`}>
      {value ?? <span className="text-muted-foreground/60">—</span>}
    </p>
    <p className="text-[10px] text-muted-foreground mt-1 truncate">{sub || label}</p>
  </div>
);

export default function AtThisLine({ shown, line, noun = "corners", subjectLabel,
                                    quote, modelFair, modelProb, games, raw, why = true,
                                    testId = "at-this-line" }) {
  if (!shown || line == null) return null;
  const rows = games || [];
  const { hits, n } = tallyAt(rows);
  if (!n) return null;

  const rec = recordPrice(hits, n);
  // `whyItHit` reads a side's OWN corners off each row, so it is only asked where that is
  // the subject in view. On a match total or a conceded chart its sentences would be about
  // a different number than the one the bars draw.
  // It reads the ORIGINAL rows, not the mapped tiles: it needs `shots_for` and
  // `ht_state`, which the tiles do not carry.
  const reasons = why ? whyItHit(raw || [], line).slice(0, 2) : [];

  return (
    <div className="mt-4 pt-3 border-t border-border" data-testid={testId}>
      <div className="flex items-baseline gap-2 flex-wrap mb-2.5">
        <span className="font-mono-data text-sm text-foreground">{line}+ {noun}</span>
        {subjectLabel && (
          <span className="text-[11px] text-muted-foreground truncate">{subjectLabel}</span>
        )}
      </div>

      {/* THE THREE PRICES SIDE BY SIDE, which is the whole point of showing them at all:
          a book at 2.00 against a model at 1.60 and a record at 1.67 is a bet, and the
          same book against a model at 2.40 is not. Reading that off three sections of the
          page was the work this replaces. */}
      <div className="grid grid-cols-3 gap-3">
        <Fig
          testId={`${testId}-book`}
          value={quote?.price ? f2(quote.price) : null}
          sub={quote?.price
            ? (quote.book || (quote.typed ? "typed in" : "no book named"))
            : quote ? "nobody quoting it" : "no line here"}
          tone={quote?.price ? "text-foreground" : ""}
          title={quote?.price
            ? `What a book is paying for ${line}+ ${noun}.`
            : quote
              // THE TWO EMPTY CASES ARE NOT THE SAME, and collapsing them hid which one
              // this was: a rung the model prices that no book has quoted still has a
              // fair price worth seeing, and a rung off the ladder entirely has nothing.
              ? `The model prices ${line}+ ${noun}, but no bookmaker row carries a price `
                + "for it. What is beside this is the model's and the record's, not a quote."
              : `${line}+ ${noun} is not on the ladder for this fixture, so there is `
                + "neither a quote nor a model price for it."} />
        <Fig
          testId={`${testId}-fair`}
          value={f2(modelFair)}
          sub={modelProb != null ? `model · ${Math.round(modelProb)}%` : "model"}
          tone="text-primary"
          title="The model's own price: 1 divided by its probability, before any margin." />
        <Fig
          testId={`${testId}-record`}
          value={f2(rec)}
          sub={`record · ${hits} of ${n}`}
          title={rec
            ? `${hits} of the last ${n} reached ${line}+, which is ${f2(rec)} as a price.`
            : hits >= n
              ? `Every one of the last ${n} reached ${line}+. That is not a price of 1.00 — `
                + "it is a run that has not met a loss yet."
              : `None of the last ${n} reached ${line}+.`} />
      </div>

      {/* WHO IT HAPPENED AGAINST. The fraction's denominator, named. Each tile is one
          game: whether it cleared the line, what it produced, and who it was against,
          with the score and the state in the tooltip rather than a fourth line of text. */}
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-x-3 gap-y-1 mt-3"
        data-testid={`${testId}-games`}>
        {rows.map((r) => (
          <div key={r.key} title={r.why || undefined}
            data-hit={r.hit ? "1" : "0"}
            className="flex items-baseline gap-1.5 min-w-0 text-[11px]">
            <span className={`font-mono-data shrink-0 ${r.hit ? "text-primary" : "text-muted-foreground/60"}`}>
              {r.hit ? "✓" : "·"} {r.value}
            </span>
            <span className={`truncate ${r.prior ? "text-muted-foreground/60 italic" : "text-muted-foreground"}`}>
              {r.home ? "v" : "@"} {r.opponent}
            </span>
          </div>
        ))}
      </div>

      {/* AND WHY, where the games can carry it. These compare the group that cleared the
          line against the group that did not, with both denominators in the sentence --
          never a per-game cause, which over ten games is a story rather than a finding. */}
      {reasons.map((r) => (
        <p key={r.key} className="text-[11px] text-muted-foreground mt-2.5 leading-snug"
          data-testid={`${testId}-why-${r.key}`}>
          <span className="text-foreground">{r.title}.</span> {r.detail}
        </p>
      ))}
    </div>
  );
}
