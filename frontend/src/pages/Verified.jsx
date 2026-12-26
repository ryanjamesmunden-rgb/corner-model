// EVERY PRICED +EV RUNG AHEAD, CHECKED AGAINST BOTH SIDES' OWN RECORDS.
//
// WHY THIS PAGE EXISTS. Every other board here ranks by EV, and EV is the model's opinion
// of the price — so when the model is wrong the EV is wrong the same way, and the top of
// the board is its worst mistakes. Not a worry: the thing it actually does. Peterborough
// 6+ at 2.20 led a day's card on +41% EV with the model calling it 64%, against four of
// their last nineteen away games. Twenty-one per cent.
//
// So this ranks on the one number the model has no say in: how often each side has
// actually done it, at this venue, against the rate the price needs.
//
// FAILURES ARE SHOWN WITH THEIR REASON, NOT HIDDEN. Half the point of the screen is
// seeing the biggest number on the other boards sitting here with its record beside it.
// A card that quietly dropped them would be making the same judgement in private that
// the EV ranking makes in public.
//
// MEMBERS ONLY, AS OF 26 DECEMBER, and it was open to anonymous readers before that. The
// owner's instruction is what changed, not the design — this is the board the +EV channel
// is drawn from, and the channel is now part of what people pay for. Worth knowing if you
// are considering opening it again: it was deliberately public for five days because it
// is the one page that shows a sceptic the EV numbers are real before they pay. The gate
// is MembersOnly rather than the fifteen-minute VisitGate because this is paid product
// and a paywall that only hides what the browser already downloaded is not a paywall.
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ShieldCheck, ArrowRight } from "lucide-react";
import { api } from "@/lib/api";
import { rowLinkProps } from "@/lib/openFixture";
import MembersOnly from "@/components/MembersOnly";

const DAYS = [
  { v: 1, l: "Today" }, { v: 2, l: "2 days" }, { v: 3, l: "3 days" },
  { v: 5, l: "5 days" }, { v: 7, l: "7 days" },
];

const kickoff = (iso) => {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: "Europe/London", weekday: "short", hour: "2-digit", minute: "2-digit",
    }).format(new Date(iso));
  } catch { return ""; }
};

/** One side of the join: its count, its rate, and whether it clears the price. */
function Side({ s, breakEven }) {
  if (!s || s.games === undefined) return null;
  // A thin sample prints its COUNT and no rate. Four of four is not 100%, it is four
  // games, and showing it as a percentage invites it to be read as the other thing.
  const clears = s.pct !== null && breakEven !== null && s.pct >= breakEven;
  return (
    <span className="text-[11px] whitespace-nowrap">
      <span className="text-muted-foreground">{s.label} </span>
      <span className="font-mono-data text-foreground">{s.hits}/{s.games}</span>
      {s.pct !== null && (
        <span className={`font-mono-data ml-1 ${clears ? "text-tone-strong-fg" : "text-tone-under-fg"}`}>
          {s.pct}%
        </span>
      )}
      {s.pct === null && <span className="ml-1 text-muted-foreground">too few</span>}
    </span>
  );
}

function Row({ r, navigate }) {
  const tone = r.passes === true ? "border-l-tone-strong"
    : r.passes === false ? "border-l-tone-under" : "border-l-border";
  return (
    // A REAL ANCHOR, not a div with a click handler. The href is what gives the row every
    // native behaviour for nothing: ctrl-click and cmd-click for a new tab, middle-click,
    // long-press on a phone, and the URL in the status bar on hover. Picking games off a
    // board means keeping the board — see openFixture.js.
    <a className={`block border-l-2 ${tone} border-b border-border/50 px-3 py-2.5 cursor-pointer hover:bg-white/5 transition-colors no-underline text-inherit`}
       data-testid="verified-row"
       {...rowLinkProps(r.fixture_id, navigate)}>
      <div className="flex items-baseline gap-2 flex-wrap">
        <span className="text-sm text-foreground font-medium">{r.about} {r.label}</span>
        <span className="font-mono-data text-sm text-foreground">{r.price?.toFixed(2)}</span>
        {r.book_name && <span className="text-[10px] text-muted-foreground">{r.book_name}</span>}
        {/* A price you entered has no bookmaker on purpose — feed_book_names keeps only
            what the feed quoted, so a number nobody offered is never attributed to one.
            Saying "yours" rather than leaving the slot empty is the difference between
            "nobody has this" and "this is the number you typed last week". */}
        {/* A LONGER PRICE ON THE FEED, when there is one. A typed price never expires,
            so without this it sits here suppressing a better quote indefinitely and the
            board says nothing. The EV above is still computed against the price you
            actually have — the nudge reports, it does not reprice. */}
        {r.feed_price && (
          <span className="text-[10px] text-tone-strong-fg"
                title="The feed is quoting more than the price on this row">
            feed {r.feed_price.toFixed(2)}
          </span>
        )}
        {!r.book_name && r.typed && (
          <span className="text-[10px] text-muted-foreground/70"
                title="You entered this price — the feed did not quote this market">yours</span>
        )}
        {/* THE MARGIN, NOT THE EV, is the headline — it is what the row is sorted on and
            what the page exists to say. EV is kept, smaller, because it is what the
            other boards show and a reader comparing screens needs to find it. */}
        {r.margin !== null && (
          <span className={`ml-auto font-mono-data text-sm ${
            r.passes ? "text-tone-strong-fg" : "text-tone-under-fg"}`}>
            {r.margin > 0 ? "+" : ""}{r.margin}
          </span>
        )}
      </div>
      <div className="flex items-baseline gap-2 flex-wrap mt-0.5 text-[11px] text-muted-foreground">
        <span className="truncate">{r.home_name} v {r.away_name}</span>
        <span>{kickoff(r.kickoff)}</span>
        <span className="truncate">{r.league_name}</span>
        <span className="font-mono-data ml-auto">EV {r.ev > 0 ? "+" : ""}{r.ev?.toFixed(0)}%</span>
      </div>
      <div className="flex items-baseline gap-3 flex-wrap mt-1.5">
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
          needs {r.break_even}%
        </span>
        {(r.sides || []).map((s) => <Side key={s.label} s={s} breakEven={r.break_even} />)}
      </div>
      {/* THE BLOWOUT COLUMN. A team total is a bet against its own side winning
          comfortably and nothing on a price says so; on a match rung the same number
          points the other way, because one side going clear makes the other chase. */}
      {r.blowout && r.blowout.own_other !== null && (
        <p className="mt-1 text-[11px] text-muted-foreground">
          Winning by 2+: <span className="font-mono-data text-foreground">
            {r.subject === "match" ? r.blowout.total : r.blowout.own}
          </span> {r.subject === "match" ? "total corners" : "corners"} over {r.blowout.games},
          against <span className="font-mono-data">
            {r.subject === "match" ? r.blowout.total_other : r.blowout.own_other}
          </span> in the other {r.blowout.other_games}.
        </p>
      )}
    </a>
  );
}

export default function Verified() {
  const navigate = useNavigate();
  const [days, setDays] = useState(3);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [showFails, setShowFails] = useState(false);

  useEffect(() => {
    setLoading(true);
    api.verified({ within_days: days, min_ev: 5 })
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false));
  }, [days]);

  const rows = (data?.rows || []).filter((r) => showFails || r.passes !== false);

  return (
    <MembersOnly
      title="The EV board is part of the membership"
      blurb="Every priced positive-EV rung in the next few days, each one ranked by how far
             both sides' own venue records beat the rate the price needs — and the failures
             shown with their reason, so you can see which of the big EV numbers elsewhere
             are built on four games out of nineteen."
    >
    <div className="space-y-3 sm:space-y-6" data-testid="verified-page">
      <div>
        <div className="hidden sm:flex items-center gap-2 text-primary mb-1">
          <ShieldCheck className="h-4 w-4" />
          <span className="font-mono-data text-xs tracking-widest uppercase">Checked against the record</span>
        </div>
        <h1 className="font-head text-xl sm:text-4xl font-bold tracking-tight">Verified</h1>
        <p className="hidden sm:block text-muted-foreground text-sm mt-1">
          Every priced positive-EV rung ahead, ranked by how far each side's own venue
          record beats the rate the price needs — not by the model's edge, which is the
          model marking its own homework.
        </p>
      </div>

      <section className="bg-card border border-border rounded-lg overflow-hidden">
        <div className="px-3 py-2.5 border-b border-border flex items-center gap-2 flex-wrap">
          <div className="flex rounded-md bg-secondary p-0.5">
            {DAYS.map((d) => (
              <button key={d.v} data-testid={`verified-days-${d.v}`} onClick={() => setDays(d.v)}
                className={`text-[11px] px-2 py-1 rounded transition-colors ${
                  days === d.v ? "bg-primary text-primary-foreground font-medium"
                               : "text-muted-foreground"}`}>
                {d.l}
              </button>
            ))}
          </div>
          {data && (
            <span className="text-[11px] text-muted-foreground font-mono-data ml-auto">
              {data.passing} pass · {data.failing} fail · {data.unknown} thin
            </span>
          )}
        </div>

        {data && data.failing > 0 && (
          <button onClick={() => setShowFails((v) => !v)} data-testid="verified-toggle-fails"
            className="w-full px-3 py-2 text-[11px] text-left text-muted-foreground border-b border-border hover:text-foreground transition-colors">
            {showFails ? "Hide" : "Show"} the {data.failing} that fail their own record
            {!showFails && " — usually the biggest EVs on the other boards"}
          </button>
        )}

        {loading ? (
          <p className="px-4 py-12 text-center text-muted-foreground animate-pulse font-mono-data text-sm">
            Checking every price against the record…
          </p>
        ) : !data ? (
          <p className="px-4 py-12 text-center text-sm text-muted-foreground" data-testid="verified-error">
            Could not load the card. This is not a statement about what is priced.
          </p>
        ) : rows.length === 0 ? (
          <p className="px-4 py-12 text-center text-sm text-muted-foreground" data-testid="verified-empty">
            {data.checked === 0
              ? "Nothing priced with a positive edge in this window yet."
              : `Nothing clears its own record in the next ${data.within_days} day(s). `
                + `${data.checked} rung(s) were checked.`}
          </p>
        ) : (
          <div>{rows.map((r) => (
            <Row key={`${r.fixture_id}-${r.market_key}`} r={r} navigate={navigate} />
          ))}</div>
        )}

        <p className="px-3 py-2.5 text-[11px] text-muted-foreground border-t border-border">
          Counts of played games, nothing modelled. Both ends have to clear the price —
          a rung where only the attack clears is a bet with a hole in it, and the hole is
          what settles it. <ArrowRight className="h-3 w-3 inline" /> tap a row for the
          fixture.
        </p>
      </section>
    </div>
    </MembersOnly>
  );
}
