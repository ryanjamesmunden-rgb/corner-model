import { useEffect, useMemo, useState } from "react";
import { Target, Check, Minus, Video } from "lucide-react";
import { asianOf, pickIndex, reason, rungPlus, suggest, whyNotSuggested } from "@/lib/suggestion";
import { BackButton, BackPanel } from "@/components/BackBet";
import StoryButton from "@/components/StoryButton";
import { renderSuggestionStory, renderSuggestionWide } from "@/lib/storyImage";
import { canRecord, extFor, recordStoryVideo } from "@/lib/storyVideo";
import { suggestionThread } from "@/lib/suggestionShare";

// THE ANSWER, SAT WITH ITS WORKING.
//
// This panel used to open the page, above every ladder it was a verdict on. It now sits
// at the foot of the evidence instead: the ladders are above it and "Why it landed, or
// did not" is directly below, so a reader picks a line here and reads what happened at
// that line in the section underneath, without scrolling back. One row per group —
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
//
// THE LINE PICKER, AND WHY THE SUGGESTION IS STILL THE DEFAULT. Each row carries the whole
// priced ladder as one button per line — 4+, 5+, 6+ — so a reader can see which lines exist
// without touching anything and jump straight to the one they had in mind. The suggested
// line STARTS selected, so a reader who touches nothing sees what this panel showed before
// the picker existed; choosing another is an explicit act, and a line the floors would
// refuse says so in words rather than quietly keeping the tick.

const TONE = {
  streak: { text: "text-primary", chip: "bg-primary/15 border-primary/45 text-primary" },
  hot: { text: "text-primary", chip: "bg-primary/15 border-primary/45 text-primary" },
  value: { text: "text-tone-strong-fg",
           chip: "bg-tone-strong/20 border-tone-strong/45 text-tone-strong-fg" },
};
const tone = (tier) => TONE[tier] || TONE.value;

// ONE LINE'S BUTTON, COLOURED BY THAT LINE'S OWN VERDICT.
//
// Four states, because two facts are independent and the reader needs both: does this
// rung pass the floors, and is it the one being shown. Filled means shown; coloured
// means it passes. A rung the floors refuse is deliberately plain however large its EV —
// the same rule the tick above follows, so the picker cannot flatter a line the panel
// would warn about.
const rungClass = (p, here) => {
  if (!p.suggestable) {
    return here
      ? "bg-muted border-foreground/40 text-foreground font-semibold"
      : "border-border text-muted-foreground hover:bg-muted/50 hover:text-foreground";
  }
  const cyan = p.tier === "streak" || p.tier === "hot";
  if (here) {
    return cyan
      ? "bg-primary/25 border-primary text-primary font-semibold"
      : "bg-tone-strong/25 border-tone-strong text-tone-strong-fg font-semibold";
  }
  return cyan
    ? "border-primary/40 text-primary/80 hover:bg-primary/10"
    : "border-tone-strong/40 text-tone-strong-fg/80 hover:bg-tone-strong/10";
};

const Row = ({ row, dim, fixtureId, picked, onPick, backing, onBacking }) => {
  const ladder = row.ladder || [];
  // Resolved from the market key each render rather than held as an index, so a ladder
  // that changes length under us (a price arriving, a sync) cannot leave the slider
  // pointing at a different rung than the one named beside it.
  const at = pickIndex(ladder, picked, row.startKey);
  const pick = ladder[at] || row.best;
  const t = tone(pick?.tier || row.tier);
  const r = reason({ best: pick });
  const warn = whyNotSuggested(pick);
  const m = pick?.market;
  const asian = m ? asianOf(row.markets, m.line) : null;
  const isBacking = m && backing === m.key;

  return (
    <div data-testid={`suggestion-${row.key}`}
      className="py-1.5 border-t border-border/50 first:border-t-0">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            {pick?.tier === "streak"
              ? <span className="text-[13px] leading-none shrink-0" aria-hidden="true">🔥</span>
              : pick?.suggestable
                ? <Check className={`h-3.5 w-3.5 shrink-0 ${t.text}`} />
                : <Minus className="h-3.5 w-3.5 shrink-0 text-muted-foreground/50" />}
            <span className={`text-xs uppercase tracking-wider ${dim ? "text-muted-foreground/60" : "text-muted-foreground"}`}>
              {row.label}
            </span>
            {/* A GROUP WITH NOTHING SAYS SO BESIDE ITS NAME, not on a second line of its
                own. The row still exists — "nothing here" is a result, and a row that
                vanishes looks like one that broke — but it is one short line, not three
                the height of a priced one. */}
            {!pick && (
              <span className="text-[11px] text-muted-foreground/70 truncate">
                — nothing clears its price
              </span>
            )}
          </div>
          {pick ? (
            <>
              <p className="font-mono-data text-sm mt-1 ml-5">
                <span className="text-foreground">{m.label}</span>
                <span className="text-muted-foreground"> @ </span>
                <span className="text-foreground">{pick.price.toFixed(2)}</span>
                {m.book_name && (
                  <span className="text-muted-foreground text-xs"> {m.book_name}</span>
                )}
                {/* A HAND-TYPED PRICE SAYS SO HERE TOO. The ladder flags it further down,
                    but this panel is what a reader acts on, and the one that cost 1.69u
                    was a typed price nobody re-checked. */}
                {!m.book_name && m.typed && (
                  <span className="text-tone-streak-fg text-xs"> typed</span>
                )}
              </p>
              {/* THE MODEL'S OWN NUMBERS, ALONGSIDE. Asked for directly: the panel printed
                  the book price and an EV percentage, which is the conclusion without
                  either of the two figures it was computed from. */}
              {/* THE WHOLE-LINE VERSION OF THIS BET, where both rungs needed to price it
                  are here. Nothing in the feed is a whole line, so this is the model's
                  own answer to "what is the refund worth", not a quote: it says shorter
                  price, and by how much, so a real Asian price can be judged against it.
                  Hidden below a 1% push, where the refund is not a real difference.

                  IT SHARES THE MODEL'S LINE NOW, instead of owning a paragraph that ran
                  to two wrapped lines on a phone and said "stake back on exactly 9, 11%
                  of the time" where "11% push" says it. The sentence is kept in the
                  tooltip for anyone who has not met the term. */}
              <p className="font-mono-data text-[11px] text-muted-foreground mt-0.5 ml-5">
                Model: {m.fair_odds != null ? Number(m.fair_odds).toFixed(2) : "—"}
                {m.prob != null && ` (${Number(m.prob).toFixed(0)}%)`}
                {pick.be !== null && ` · needs ${pick.be.toFixed(0)}%`}
                {asian && asian.push >= 1 && (
                  <span data-testid={`suggestion-asian-${row.key}`}
                    className="text-muted-foreground/70"
                    title={`The whole line ${asian.line}, which no book here quotes.`
                      + ` Fair ${asian.fair.toFixed(2)}, and the stake comes back on`
                      + ` exactly ${asian.line} corners, ${asian.push.toFixed(0)}% of the time.`}>
                    {" "}· whole {asian.line} {asian.fair.toFixed(2)}, {asian.push.toFixed(0)}% push
                  </span>
                )}
              </p>
              {r && <p className="text-[11px] text-muted-foreground mt-0.5 ml-5 leading-snug">{r}</p>}
              {warn && (
                <p data-testid={`suggestion-warn-${row.key}`}
                  className="text-[11px] text-tone-streak-fg mt-0.5 ml-5 leading-snug">{warn}</p>
              )}
            </>
          ) : null}
        </div>
        {pick && (
          <div className="shrink-0 text-right">
            <div className={`font-mono-data text-sm ${pick.suggestable ? t.text : "text-muted-foreground"}`}>
              {pick.ev > 0 ? "+" : ""}{pick.ev.toFixed(0)}%
            </div>
            {pick.margin !== null && (
              // HOW OFTEN IT LANDS, not only how far it clears break-even. A reader asked
              // for "8/10 or more" in a colour, so the number behind the colour is here.
              <div className="font-mono-data text-[11px] text-muted-foreground">
                {pick.weak.toFixed(0)}% · {pick.margin >= 0 ? "+" : ""}{pick.margin.toFixed(0)}pp
              </div>
            )}
          </div>
        )}
      </div>

      {/* ONE BUTTON PER LINE, and only where there is more than one — a single-rung
          ladder needs no picker at all.

          WHY BUTTONS AND NOT A SLIDER. A slider says "somewhere on a range" and hides
          both ends: the reader could not see WHICH lines existed without dragging through
          them, and could not jump to the one they had in mind. The lines themselves are a
          short list of named bets, so they get named controls.

          AND THE COLOUR DOES REAL WORK HERE. Each button carries its own rung's verdict,
          so the whole group reads at a glance: which lines carry value, which the record
          refuses, and which one is currently shown. That is the "see it from the first
          glance" the panel exists for, applied to the ladder instead of one rung. */}
      {ladder.length > 1 && (
        <div className="flex flex-wrap items-center gap-1.5 mt-1.5 ml-5"
          role="group" aria-label={`Line for ${row.label}`}
          data-testid={`suggestion-line-${row.key}`}>
          {ladder.map((p, i) => {
            const plus = rungPlus(p.market);
            if (plus === null) return null;
            const here = i === at;
            return (
              <button key={p.market.key} onClick={() => onPick(p.market.key)}
                aria-pressed={here}
                title={`${p.market.label} @ ${p.price.toFixed(2)}`
                  + ` · ${p.ev > 0 ? "+" : ""}${p.ev.toFixed(0)}% EV`
                  + (p.weak !== null ? ` · lands ${p.weak.toFixed(0)}%` : "")}
                data-testid={`suggestion-rung-${row.key}-${plus}`}
                className={`font-mono-data text-xs px-2 py-0.5 rounded border transition-colors ${rungClass(p, here)}`}>
                {plus}+
              </button>
            );
          })}
          {row.bestKey && m?.key !== row.bestKey && (
            <button onClick={() => onPick(row.bestKey)}
              data-testid={`suggestion-reset-${row.key}`}
              className="font-mono-data text-[11px] text-muted-foreground underline underline-offset-2 decoration-dotted hover:text-foreground px-1">
              best
            </button>
          )}
          {m && (
            <BackButton market={m} open={!!isBacking}
              onToggle={() => onBacking(isBacking ? null : m.key)} />
          )}
        </div>
      )}
      {isBacking && (
        <div className="mt-2 ml-5">
          <BackPanel fixtureId={fixtureId} market={m} onDone={() => onBacking(null)} />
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
export default function FixtureSuggestion({ groups, fixture, fixtureId }) {
  const { rows, main } = suggest(groups);
  // Keyed by group, holding a MARKET KEY rather than an index — see `at` in Row.
  const [picked, setPicked] = useState({});
  const [backing, setBacking] = useState(null);
  // 9:16 for a story, 16:9 for X. Same toggle and the same two shapes as the form share
  // further down the page, so a reader learns it once.
  const [wide, setWide] = useState(false);
  const id = fixtureId || fixture?.fixture_id || null;

  // A different fixture is a different ladder, so a market key held from the last one
  // would resolve to index -1 and silently show that group's lowest rung.
  useEffect(() => { setPicked({}); setBacking(null); }, [id]);

  const chosen = useMemo(() => rows
    .map((row) => {
      const ladder = row.ladder || [];
      const at = pickIndex(ladder, picked[row.key], row.startKey);
      return { row, pick: ladder[at] || row.best };
    })
    .filter((x) => x.pick), [rows, picked]);

  const thread = useMemo(() => suggestionThread(fixture, chosen), [fixture, chosen]);
  const shapeKey = `sg-${id}-${chosen.map((c) => c.pick.market?.key).join("_")}-${wide ? "w" : "s"}`;

  if (!rows.length) return null;

  return (
    <div data-testid="fixture-suggestion"
      className="bg-card border border-border rounded-lg px-3.5 py-3 sm:px-5 sm:py-4">
      <div className="flex items-center gap-2 mb-1.5">
        <Target className="h-4 w-4 text-primary" />
        {/* THE RULE LIVES IN THE TOOLTIP, NOT UNDER THE PANEL. It was four lines of
            footnote — the price band, the EV floor, the record floor and the venue test —
            restating a filter that does not change between fixtures, on a panel that was
            535px of a 900px phone screen. What stays below is only what a reader needs
            to read the colours in front of them. */}
        <h2 className="font-head text-sm font-semibold tracking-tight"
          title="A line is suggested when it is priced 1.60-7.00, carries +5% EV or better, has landed in more than half its games, and its venue record is at or above what the price needs.">
          Suggestion
        </h2>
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
      {rows.map((row) => (
        <Row key={row.key} row={row} dim={!row.value} fixtureId={id}
          picked={picked[row.key]}
          onPick={(k) => setPicked((p) => ({ ...p, [row.key]: k }))}
          backing={backing} onBacking={setBacking} />
      ))}

      {/* SHARING WHAT IS ON SCREEN, not what the panel would have suggested. The share key
          carries every chosen market, so moving a slider and sharing again redraws rather
          than handing back the cached file for the lines you moved off. */}
      {thread && (
        <div className="flex items-center gap-2 flex-wrap mt-2 pt-2 border-t border-border/50">
          <div className="flex rounded-md bg-secondary p-0.5" data-testid="suggestion-shape">
            {[[false, "Story"], [true, "Wide"]].map(([v, label]) => (
              <button key={String(v)} onClick={() => setWide(v)}
                data-testid={`suggestion-shape-${v ? "wide" : "story"}`}
                title={v ? "16:9 for X — a portrait file gets pillarboxed there"
                         : "9:16 for a Telegram or Instagram story"}
                className={`text-[11px] px-2 py-1 rounded transition-colors ${
                  wide === v ? "bg-primary text-primary-foreground font-medium"
                             : "text-muted-foreground"}`}>
                {label}
              </button>
            ))}
          </div>
          <StoryButton
            days={[{ key: shapeKey }]}
            testId="suggestion-story"
            label="Image"
            title="A picture of these lines for Telegram or X"
            render={(canvas) => (wide ? renderSuggestionWide : renderSuggestionStory)(canvas, { thread })}
          />
          {canRecord() && (
            <StoryButton
              days={[{ key: shapeKey }]}
              testId="suggestion-video"
              icon={Video}
              label="Video"
              title="A 5-second video — the rows draw in one at a time"
              makeFile={async (day) => {
                const canvas = document.createElement("canvas");
                const draw = wide ? renderSuggestionWide : renderSuggestionStory;
                const { blob, mime, type, ext } = await recordStoryVideo(canvas, (p) =>
                  draw(canvas, { thread, progress: p }));
                // `type`, not `mime`: a file typed "video/mp4;codecs=avc1…" is refused by
                // the Android share sheet. Same reason the form share does this.
                const container = extFor(mime);
                return new File([blob], `corner-model-${day.key}.${ext || container}`,
                                { type: type || `video/${container}` });
              }}
            />
          )}
        </div>
      )}

      {/* THE LEGEND STAYS VISIBLE AND THE RULE DOES NOT. A key to two colours has to be
          on screen — a phone has no hover, so a tooltip legend is no legend at all —
          while the filter behind them is reference, and sits on the heading above. */}
      <p className="text-[10px] text-muted-foreground/70 mt-2 leading-snug">
        🔥 a run of 5 at both ends · cyan 8 in 10 or better · tap a line to reprice
      </p>
    </div>
  );
}
