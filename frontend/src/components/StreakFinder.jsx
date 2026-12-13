import { useState, useEffect, useRef } from "react";
import { rowOpenProps } from "@/lib/openFixture";
import { useNavigate } from "react-router-dom";
import { Flame, ArrowRight, Target, TrendingDown, History, SlidersHorizontal, ChevronDown } from "lucide-react";
import { api } from "@/lib/api";
import { boardErrorText } from "@/lib/boardError";
import TeamStar from "@/components/TeamStar";
import ShareButtons from "@/components/ShareButtons";
import { withFlag } from "@/lib/countryFlag";
import { kickoffLabel } from "@/lib/kickoff";
import { streakShare } from "@/lib/shareText";
import { COMFORT, comfortFilter, tightestWin, lastMargin } from "@/lib/cushion";
import { bestRung, ladderOf, rungText } from "@/lib/ladder";
import { dayChips, onDay, londonDay } from "@/lib/fixtureDay";
import { streakParams, paramsKey, streakBoardCache } from "@/lib/streakFetch";
import TierBadge from "@/components/TierBadge";
import PreviewWall from "@/components/PreviewWall";
import { lockClass, lockCounts } from "@/lib/locked";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  METRICS, SUBJECTS, wireSubject, SUBJECT_LABEL, LADDERS, MIN_LINE, lineLabel,
} from "@/lib/streakMetrics";

const SIDES = [{ v: "home", l: "Home" }, { v: "away", l: "Away" }, { v: "overall", l: "Overall" }];
// One model, two directions: overs clear the line, unders stay below it (exact line = void).
const DIRECTIONS = [{ v: "over", l: "Over" }, { v: "under", l: "Under" }];
// CONCEDED IS A SUBJECT, NOT A DIRECTION. "Conceded 5+" is not the under of "won 5+" —
// it counts the corners going the other way, so it finds a leaky defence rather than a
// quiet attack. It is the fastest route to the angle this board could not express:
// a side that keeps shipping corners, and whoever is playing them next.
//
// THE BET IS THE OTHER TEAM'S. The run belongs to the defence; the slip is the opponent's
// team corners, which is why every label for this subject names both sides.
const PRESETS = [
  { v: "4-5", l: "4 / 5", window: 5, min_hits: 4 },
  { v: "5-5", l: "5 / 5", window: 5, min_hits: 5 },
  { v: "7-10", l: "7 / 10", window: 10, min_hits: 7 },
  { v: "8-10", l: "8 / 10", window: 10, min_hits: 8 },
  { v: "9-10", l: "9 / 10", window: 10, min_hits: 9 },
  { v: "10-10", l: "10 / 10", window: 10, min_hits: 10 },
  { v: "11-15", l: "11 / 15", window: 15, min_hits: 11 },
  { v: "15-20", l: "15 / 20", window: 20, min_hits: 15 },
];

const TIMEFRAMES = [
  { v: "all", l: "Any upcoming" },
  { v: "3", l: "Next 3 days" },
  { v: "7", l: "Next 7 days" },
  { v: "14", l: "Next 14 days" },
  { v: "21", l: "Next 21 days" },
  { v: "30", l: "Next 30 days" },
];

const presetLabelOf = (v) => PRESETS.find((p) => p.v === v)?.l || v;
const fmtDate = (d) => (d ? new Date(d).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "");

// Global cross-league corner streak finder: overs and unders, team corners or match totals.
/**
 * The rung above the run: its price, and this side's own record at it.
 *
 * WHAT IT IS ARGUING. The run's own line is the one the market prices most easily, so
 * the row beside this one is usually a short price on something everybody can see. The
 * same ten games say how far clear the side actually lands, and the rung above is where
 * that is worth money.
 *
 * GREEN MEANS THE PRICE BEATS THE SIDE'S OWN RECORD, with the record shrunk before it is
 * turned into a price — ten from ten is not a certainty and must not price at 1.00. See
 * lib/ladder. Everything else is drawn plain: a rung is information, and only the one
 * the side's own games pay for is an argument.
 *
 * THE TOOLTIP CARRIES THE HALF THAT MATTERS. "9 of 10" where five of those nine are the
 * games that DEFINED the run is a different claim from one that holds either side of it,
 * so the five before the run are counted separately and said out loud.
 */
// WHAT A PHONE GETS INSTEAD OF TWELVE COLUMNS.
//
// The streaks table is twelve columns wide and scrolls sideways on a phone, so the three
// things a pick is actually made on — how long the run is, who it is against, and what it
// pays — all sat past the right-hand edge, with the ladder price clipped mid-digit. Every
// column but the team is now desktop-only and this carries those three instead.
//
// ONE LINE, AND IT MUST STAY ONE LINE. The point of the change is density: the rows were
// four lines tall and about eleven fit on a screen. Anything that wraps here puts that
// straight back, so the opponent truncates and nothing else is allowed to grow.
/**
 * The last five, as corner counts rather than dots.
 *
 * NUMBERS, NOT A WIN/LOSS SHAPE, and the extra width is the point. "4 4 11 5 7" says the
 * run is lumpy and one blowout is carrying it; five green dots say nothing a hit rate has
 * not already said. The desktop column prints the same counts for the same reason — this
 * is that column shrunk, not a different idea.
 *
 * IT RIDES ON THE NAME LINE, which was empty to the right of the flag. Putting it on a
 * line of its own would take every row from two lines to three and cut what fits on a
 * screenshot by a third, which is the one thing this panel is not allowed to cost.
 */
function MobileForm({ recent }) {
  const games = (recent || []).slice(0, 5);
  if (!games.length) return null;
  const tone = { win: "text-emerald-400", void: "text-zinc-400", loss: "text-red-400/80" };
  return (
    <span className="md:hidden shrink-0 ml-auto flex items-center gap-1 font-mono-data text-[10px]"
          data-testid="streak-mobile-form"
          title="Corners in the last five, newest first">
      {games.map((m, i) => (
        <span key={i} className={tone[m.result] || tone.loss}>{m.corners}</span>
      ))}
    </span>
  );
}

function MobileLine({ row, isUnder, wire, solid }) {
  const rungs = ladderOf(row);
  const best = bestRung(row);
  // The same rung the desktop Ladder column leads with, so the two never disagree about
  // which bet the row is offering.
  const show = best || rungs[0] || null;
  const nf = row.next_fixture;
  // THE EDGE IS THE SHOWN RUNG'S, NOT THE ROW'S. row.projection.ev belongs to the line the
  // RUN is on, and the price beside it is the rung ABOVE that — so reading the row's edge
  // here would print one bet's number against another bet's price, which is the mismatch
  // isOwnRung already exists to stop one level down.
  const ev = show?.ev;
  return (
    <div className="md:hidden flex items-center gap-1.5 text-[11px] font-sans whitespace-nowrap overflow-hidden"
         data-testid="streak-mobile-line">
      <span className={`shrink-0 font-mono-data ${solid ? "text-emerald-400" : "text-muted-foreground"}`}>
        {lineLabel(row.line, row.direction, wire)}
      </span>
      {row.streak?.length > 0 && (
        <span className="shrink-0 text-muted-foreground" title="Games the run is standing on">
          <span className="text-foreground font-mono-data">{row.streak.length}</span> run
        </span>
      )}
      {nf && (
        // THE ONLY THING ALLOWED TO SHRINK. Everything else on this line is a number that
        // means nothing truncated; an opponent reading "Peterboro…" still reads.
        <span className="text-muted-foreground truncate min-w-0">
          {nf.is_home ? "v" : "@"} {nf.opponent}
        </span>
      )}
      {show && (
        <span className="shrink-0 ml-auto flex items-baseline gap-1 font-mono-data">
          <span className={best ? "text-emerald-400 font-semibold" : "text-foreground"}>
            {show.label}{" "}
            {/* A dash, never a zero: "no price yet" and "priced at nothing" must not look
                the same on the one column a phone reader gets. */}
            {show.book === null ? <span className="text-muted-foreground">—</span> : show.book.toFixed(2)}
          </span>
          {/* THE MODEL'S PRICE, next to the book's, because an edge is a comparison and a
              reader cannot check one half of it. Muted and smaller: it is the reference,
              not the number being offered.
              ON AN UNPRICED RUNG IT CARRIES THE WORD "fair", and that is not decoration.
              Dropped in bare it rendered as "5+ — 1.59", where the dash says no bookmaker
              quotes this and the number beside it reads as the one that does — which is
              the exact confusion the dash above exists to prevent, reintroduced one span
              to the right. Seen on a phone screenshot, not in a test. */}
          {show.fair != null && (
            <span className="text-[10px] text-muted-foreground/70"
                  title={show.book === null
                    ? "No bookmaker price yet — this is the model's own"
                    : "The model's own price"}>
              {show.book === null ? `fair ${show.fair.toFixed(2)}` : show.fair.toFixed(2)}
            </span>
          )}
          {ev != null && (
            <span className={`text-[10px] ${ev >= 5 ? "text-emerald-400"
              : ev >= 0 ? "text-amber-400" : "text-red-400/80"}`}
              title={`Edge over the book's price at ${show.label}`}>
              {ev > 0 ? "+" : ""}{ev.toFixed(0)}%
            </span>
          )}
        </span>
      )}
    </div>
  );
}


function LadderCell({ row }) {
  const best = bestRung(row);
  const rungs = ladderOf(row);
  if (!rungs.length) return <span className="text-muted-foreground">—</span>;
  const show = best || rungs[0];
  if (show.book === null) {
    return (
      <span className="text-muted-foreground text-xs"
        title={`No book price at ${show.label} yet — the model makes it ${show.fair?.toFixed(2)}`}>
        {show.label} —
      </span>
    );
  }
  return (
    <span className={best ? "font-semibold text-emerald-400" : "text-foreground"}
      title={rungs.map(rungText).join("\n")
        + (best ? `\n\nGreen: ${best.book.toFixed(2)} beats the ${best.implied.toFixed(2)} `
                  + "this side's own record implies (shrunk for the sample)" : "")}>
      {show.label} {show.book.toFixed(2)}
      {show.whole && (
        <span className="ml-1 text-[10px] font-normal text-muted-foreground">
          {show.whole.hits}/{show.whole.games}
        </span>
      )}
    </span>
  );
}

export default function StreakFinder({ leagueId }) {
  const navigate = useNavigate();
  const [scope, setScope] = useState("all");
  // OPENS ON OVERALL AND TODAY, the question people arrive with ("what is on tonight,
  // whatever the venue"). Both are free: overall is a prebuilt board, and the day is
  // filtered on the phone from the rows already loaded (see lib/streakFetch).
  const [side, setSide] = useState("overall");
  const [direction, setDirection] = useState("over");
  const [metric, setMetric] = useState("corners");
  const [subject, setSubject] = useState("team");
  const [preset, setPreset] = useState("5-5");
  const [threshold, setThreshold] = useState("auto");
  const [days, setDays] = useState("all");
  // WHICH DAY, as opposed to how many days ahead. See fixtureDay.js: the
  // timeframe control answers "what is coming up" and this answers "what am I
  // betting tonight", which is the question people actually sit down with.
  const [day, setDay] = useState(() => londonDay(new Date()));
  // Applied on the client: the margin of every leg is already in each row, so
  // narrowing by it costs nothing and does not need the scan re-run.
  const [comfort, setComfort] = useState("any");
  // Eight controls is a sensible toolbar on a desktop and most of a phone screen
  // spent on knobs before any football appears. Collapsed below lg, with a line
  // saying what is currently applied so the state is never hidden — only the
  // controls are.
  const [showFilters, setShowFilters] = useState(false);
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  // Set by the API when the server trimmed the board for a non-member.
  const [preview, setPreview] = useState(null);
  // WHY A FAILED REQUEST NEEDED ITS OWN STATE. This used to be `.catch(() => setRows([]))`,
  // so a 502, a timeout and a board with genuinely nothing on it all produced the same
  // screen — and that screen says "No teams match this streak. Try a lower line or a
  // wider window." The page was blaming the reader's filters for its own failure, and it
  // did so on exactly the filters that are slowest: only 5/5 over team corners is served
  // from a cached board, so every other combination runs a live scan that can take tens
  // of seconds and then not arrive. Reported as "the 5/5 streaks come up and nothing
  // else does", which is a precise description of a cache boundary and reads as a broken
  // filter.
  const [failed, setFailed] = useState(null);
  // Bumped by the retry button. In the dependency list below, so pressing it re-runs the
  // same fetch rather than needing the reader to jiggle a filter to provoke one.
  const [attempt, setAttempt] = useState(0);

  // THE API SUBJECT, composed from the two controls. Every ladder, floor and cap —
  // here and on the server — is keyed on this one string.
  const wire = wireSubject(metric, subject);
  const ladder = LADDERS[`${direction}-${wire}`] || [];
  const isUnder = direction === "under";
  // The line menu names what is being counted: a shots ladder read "10+ corners".
  const unit = metric === "shots" ? "shots" : "corners";

  // a line from the previous ladder is meaningless on the new one
  const switchTo = (setter) => (v) => { setter(v); setThreshold("auto"); };

  // THE REQUEST, built in lib/streakFetch where it is tested. `day` only reaches it when
  // a numeric timeframe is too short for the picked day; on "All" the day chips filter
  // the rows already loaded and never go back to the server.
  const fetchParams = streakParams({
    preset: PRESETS.find((x) => x.v === preset), scope, leagueId, side, direction, wire,
    minLine: MIN_LINE[wire], threshold, days, day,
  });
  const fetchKey = paramsKey(fetchParams);
  const lastAttempt = useRef(attempt);

  useEffect(() => {
    // A RETRY BYPASSES THE CACHE, otherwise every other board seen this session comes
    // straight back from memory.
    const retrying = lastAttempt.current !== attempt;
    lastAttempt.current = attempt;
    const hit = retrying ? undefined : streakBoardCache.get(fetchKey);
    if (hit) {
      setRows(hit);
      setPreview(hit?.preview ? { total: hit.total } : null);
      setFailed(null);
      setLoading(false);
      return undefined;
    }
    // A slower answer to an OLDER filter must not land on top of the current one.
    let current = true;
    setLoading(true);
    setFailed(null);
    api.streaks(fetchParams)
      .then((d) => {
        streakBoardCache.set(fetchKey, d);
        if (!current) return;
        setRows(d); setPreview(d?.preview ? { total: d.total } : null);
      })
      .catch((e) => {
        if (!current) return;
        // THE ROWS ARE CLEARED TOO, because leaving the previous filter's board on screen
        // under the new filter's heading is the worse failure of the two: it reads as an
        // answer. What replaces them is a message that says the request failed.
        setRows([]);
        setPreview(null);
        // THE WORDING LIVES IN lib/boardError, WHERE IT IS TESTED.
        setFailed({ status: e?.response?.status, detail: boardErrorText(e) });
      })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
    // fetchParams is fully described by fetchKey.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fetchKey, attempt]);

  // COLOUR MEANS QUALITY, NOT DIRECTION — matching the fixture board and Best Bets.
  // Every row used to be the same colour whether it was 5/5 or 5/10, because the colour
  // encoded over-vs-under, which the toggle and the icon already tell you. Green now
  // means the record is solid; muted means it is thin and scrolled past.
  const SOLID = "bg-emerald-500/15 text-emerald-400 border-emerald-500/30";
  const THIN = "border-border/60 text-muted-foreground/70";
  // Solid = landed in at least 4 of every 5 SETTLED games (voids are stake-back, so they
  // are excluded from the denominator rather than counted as either).
  const isSolid = (r) => {
    const settled = r.settled ?? r.window;
    return settled > 0 && r.hits / settled >= 0.8;
  };
  const resultChip = {
    win: "bg-emerald-500/20 text-emerald-400",
    void: "bg-zinc-500/20 text-zinc-400",
    loss: "bg-red-500/15 text-red-400",
  };

  // NARROWED BEFORE ANYTHING ELSE READS IT, the count and the share text included. A
  // post built from the unfiltered rows would advertise teams the screen is no longer
  // showing, which is the drift lib/shareText exists to prevent.
  const shown = onDay(rows.filter(comfortFilter(comfort)), day);
  // Counted off the comfort-filtered rows, so a chip's number is what tapping it
  // will actually show rather than what the raw fetch happened to contain.
  const chips = dayChips(rows.filter(comfortFilter(comfort)));
  const comfortMeta = COMFORT.find((c) => c.v === comfort) || COMFORT[0];

  // What is applied, in words. Only the four that change what you are looking AT are
  // spelled out; the rest are counted, because a summary as long as the toolbar it
  // replaces has not saved anybody anything.
  const extras = [
    threshold !== "auto", days !== "all", scope !== "all", comfort !== "any",
  ].filter(Boolean).length;
  const filterSummary = [
    isUnder ? "Under" : "Over",
    SUBJECT_LABEL[wire] || SUBJECT_LABEL.team,
    SIDES.find((x) => x.v === side)?.l,
    presetLabelOf(preset),
  ].filter(Boolean).join(" · ") + (extras ? ` · +${extras}` : "");

  // A postable summary of what's on screen — the same builder tools/social_draft.mjs
  // uses for the scheduled post, so the two can't drift. See lib/shareText.
  const SHARE_ROWS = 6;
  const buildShare = streakShare({ rows: shown, subject: wire, side });

  return (
    <section className="bg-card border border-border rounded-lg" data-testid="streak-finder">
      <div className="flex flex-col lg:flex-row lg:items-center gap-3 px-2 py-2 sm:px-4 sm:py-3 border-b border-border">
        <div className="flex items-center gap-2">
          <Flame className="h-4 w-4 text-primary" />
          <h2 className="font-head font-semibold text-lg">Corner Streak Finder</h2>
          <span className="text-xs text-muted-foreground hidden sm:inline">
            {isUnder
              ? "teams staying under the line (exact line = void, streak survives)"
              : "consistent corner-winners (real games only)"}
          </span>
          {shown.length > 0 && (
            <span className="font-mono-data text-[10px] text-muted-foreground ml-1" data-testid="streak-count">
              {shown.length} shown
              {shown.length !== rows.length && (
                <span className="text-muted-foreground/60"> of {rows.length}</span>
              )}
            </span>
          )}
        </div>
        {shown.length > 0 && (
          <ShareButtons text={buildShare(SHARE_ROWS)} buildX={buildShare} className="lg:ml-2" />
        )}
        {/* MOBILE ONLY. Below lg the controls fold away behind this, and the line under
            it says what is applied — hiding a knob is fine, hiding the setting is not. */}
        <button
          onClick={() => setShowFilters((v) => !v)}
          data-testid="streak-filters-toggle"
          aria-expanded={showFilters}
          className="lg:hidden flex items-center gap-2 text-xs px-2.5 py-1.5 rounded-md bg-secondary border border-border text-muted-foreground hover:text-foreground transition-colors"
        >
          <SlidersHorizontal className="h-3.5 w-3.5 shrink-0" />
          <span className="text-foreground/80 truncate">{filterSummary}</span>
          <ChevronDown className={`h-3.5 w-3.5 shrink-0 ml-auto transition-transform duration-150 ${showFilters ? "rotate-180" : ""}`} />
        </button>

        <div className={`${showFilters ? "flex" : "hidden"} lg:flex lg:ml-auto flex-wrap items-center gap-2`}>
          <Tabs value={direction} onValueChange={switchTo(setDirection)}>
            <TabsList className="bg-secondary h-8">
              {DIRECTIONS.map((d) => (
                <TabsTrigger key={d.v} value={d.v} data-testid={`streak-direction-${d.v}`} className="text-xs px-2.5 h-6">{d.l}</TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
          <Select value={metric} onValueChange={switchTo(setMetric)}>
            <SelectTrigger data-testid="streak-metric" className="w-full sm:w-[110px] bg-[#121212] border-border text-xs h-8"><SelectValue /></SelectTrigger>
            <SelectContent className="bg-[#121212] border-border">
              {METRICS.map((o) => <SelectItem key={o.v} value={o.v} className="text-xs">{o.l}</SelectItem>)}
            </SelectContent>
          </Select>
          <Select value={subject} onValueChange={switchTo(setSubject)}>
            <SelectTrigger data-testid="streak-subject" className="w-full sm:w-[140px] bg-[#121212] border-border text-xs h-8"><SelectValue /></SelectTrigger>
            <SelectContent className="bg-[#121212] border-border">
              {SUBJECTS.map((o) => <SelectItem key={o.v} value={o.v} className="text-xs">{o.l}</SelectItem>)}
            </SelectContent>
          </Select>
          <Tabs value={side} onValueChange={setSide}>
            <TabsList className="bg-secondary h-8">
              {SIDES.map((s) => <TabsTrigger key={s.v} value={s.v} data-testid={`streak-side-${s.v}`} className="text-xs px-2.5 h-6">{s.l}</TabsTrigger>)}
            </TabsList>
          </Tabs>
          {/* Eight presets in one un-wrapping inline-flex row ran off the right edge of a
              phone, taking the last two windows with it — 11/15 and 15/20 could not be
              reached at all. Wraps now, and the height follows the rows rather than
              being pinned at h-8 (the same trap that had the page's own tab strip
              printing over the panel below it). */}
          <Tabs value={preset} onValueChange={setPreset} className="max-w-full">
            <TabsList className="bg-secondary h-auto flex-wrap justify-start gap-0.5 p-1">
              {PRESETS.map((p) => <TabsTrigger key={p.v} value={p.v} data-testid={`streak-preset-${p.v}`} className="text-xs px-2 h-6 font-mono-data">{p.l}</TabsTrigger>)}
            </TabsList>
          </Tabs>
          <Select value={threshold} onValueChange={setThreshold}>
            <SelectTrigger data-testid="streak-threshold" className="w-full sm:w-[150px] bg-[#121212] border-border text-xs h-8"><SelectValue /></SelectTrigger>
            <SelectContent className="bg-[#121212] border-border">
              <SelectItem value="auto" className="text-xs">Best line (auto)</SelectItem>
              {ladder.map((l) => (
                <SelectItem key={l} value={String(l)} className="text-xs">
                  {isUnder ? `Under ${l} ${unit}` : `${l}+ ${unit}`}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={comfort} onValueChange={setComfort}>
            <SelectTrigger data-testid="streak-comfort" className="w-full sm:w-[170px] bg-[#121212] border-border text-xs h-8"><SelectValue /></SelectTrigger>
            <SelectContent className="bg-[#121212] border-border">
              {COMFORT.map((o) => (
                <SelectItem key={o.v} value={o.v} className="text-xs" title={o.hint}>{o.l}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={days} onValueChange={setDays}>
            <SelectTrigger data-testid="streak-timeframe" className="w-full sm:w-[140px] bg-[#121212] border-border text-xs h-8"><SelectValue /></SelectTrigger>
            <SelectContent className="bg-[#121212] border-border">
              {TIMEFRAMES.map((o) => <SelectItem key={o.v} value={o.v} className="text-xs">{o.l}</SelectItem>)}
            </SelectContent>
          </Select>
          <Select value={scope} onValueChange={setScope}>
            <SelectTrigger data-testid="streak-scope" className="w-full sm:w-[130px] bg-[#121212] border-border text-xs h-8"><SelectValue /></SelectTrigger>
            <SelectContent className="bg-[#121212] border-border">
              <SelectItem value="all" className="text-xs">All Leagues</SelectItem>
              <SelectItem value="current" className="text-xs">This League</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* THE DAY PICKER. One tap per date, scrolling sideways on a phone where seven
          chips will not fit — the only thing on this page allowed to scroll sideways,
          because it is a single row of short labels rather than a twelve-column table.
          Each chip carries its own count, so a day with nothing on it reads as empty
          rather than as a tap that broke the screen. */}
      <div className="flex gap-1.5 overflow-x-auto px-2 py-2 sm:px-4 border-b border-border"
           data-testid="streak-days">
        {chips.map((c) => (
          <button key={c.v} data-testid={`streak-day-${c.v}`} onClick={() => setDay(c.v)}
            className={`shrink-0 text-[11px] px-2.5 py-1 rounded-md border transition-colors font-sans ${
              day === c.v ? "bg-primary text-primary-foreground border-primary font-medium"
                          : "border-border text-muted-foreground hover:text-foreground"}`}>
            {c.label}
            <span className={`ml-1 font-mono-data ${day === c.v ? "opacity-80" : "opacity-50"}`}>
              {c.n}
            </span>
          </button>
        ))}
      </div>
      <div className="overflow-x-auto sm:max-h-[420px] sm:overflow-y-auto">
        <table className="w-full">
          <thead className="sticky top-0 bg-card z-10">
            <tr className="border-b border-border text-muted-foreground text-xs uppercase tracking-wider">
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 sticky left-0 bg-card z-20">Team</th>
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Line</th>
              {/* NEXT TO THE LINE, BECAUSE IT IS A COMPARISON WITH IT. A run is measured
                  at the lowest line it never missed, so the line to its left is the one
                  the market prices most easily — 3+ at 1.27, which nobody backs.
                  Measured over 683 runs and the five games BEFORE each one, a side
                  clears its line by one in 61% of games. This is where that is priced.
                  It was the fifteenth column for one version and fell off the right of
                  a table nobody scrolls, which is the same as not building it. */}
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell"
                  title="The line above the run, at the book's price, with this side's own record at it over their last ten">
                Ladder
              </th>
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Hit rate</th>
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Streak</th>
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Longest</th>
              <th className="text-right font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Avg</th>
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell"
                title="How much room the run had. The first number is the tightest winning game in this window; 'last' is the newest one.">
                Cushion
              </th>
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Recent ({side})</th>
              <th className="text-left font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Next</th>
              {/* The lambda's two inputs are the attacking side's rate and the defence it
                  meets. On a CONCEDED run the attacker is the opponent, so this column
                  is the streaking team's OWN leaky defence — the number the angle is
                  about — and calling it "Opp conc" would name the wrong side. */}
              <th className="text-right font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell"
                  title={subject === "conceded"
                    ? "What this team concedes — the defence their next opponent is meeting"
                    : undefined}>
                {subject === "match" ? "Proj λ" : subject === "conceded" ? "They conc" : "Opp conc"}
              </th>
              <th className="text-right font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Model odds</th>
              <th className="text-right font-medium px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">Edge</th>
              <th className="px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell"></th>
            </tr>
          </thead>
          <tbody className="font-mono-data text-sm">
            {loading ? (
              <tr><td colSpan={14} className="px-4 py-12 text-center text-muted-foreground animate-pulse">
                {/* NAMES WHAT IS BEING SCANNED. This said "corner streaks" whatever the
                    metric was, so a reader waiting on a shots scan — the slowest one
                    there is — was told it was scanning something else. */}
                Scanning {SUBJECT_LABEL[wire]?.toLowerCase() || "corner"} streaks…
              </td></tr>
            ) : failed ? (
              /* A FAILED REQUEST IS NOT AN EMPTY BOARD, and telling them apart is the
                 whole point of this branch. The old code could only say "no teams match
                 this streak", which sent the reader to change a filter that was never
                 the problem. */
              <tr><td colSpan={14} className="px-4 py-10 text-center" data-testid="streaks-failed">
                <div className="text-foreground font-sans">Couldn’t load these streaks.</div>
                <div className="text-muted-foreground text-xs mt-1 font-sans max-w-md mx-auto">
                  {failed.detail} This filter is not one of the prebuilt boards, so it runs
                  a live scan — which can time out when the server is busy.
                </div>
                <button
                  type="button"
                  onClick={() => setAttempt((n) => n + 1)}
                  data-testid="streaks-retry"
                  className="mt-3 px-3 py-1.5 text-sm font-sans rounded-md bg-secondary
                             hover:bg-white/10 transition-colors">
                  Try again
                </button>
              </td></tr>
            ) : shown.length === 0 ? (
              <tr><td colSpan={14} className="px-4 py-12 text-center text-muted-foreground">
                {rows.length > 0
                  // Blaming the line when the margin filter did the cutting sends people
                  // to change the wrong control.
                  ? `${rows.length} ${rows.length === 1 ? "run matches" : "runs match"} this streak, but none clear the "${comfortMeta.l.toLowerCase()}" margin. Loosen that first.`
                  : `No teams match this streak. Try ${isUnder ? "a higher" : "a lower"} line or a wider window.`}
              </td></tr>
            ) : shown.map((r) => (
              <tr
                key={r.team_id}
                data-testid="streak-row"
                {...rowOpenProps(r.next_fixture?.fixture_id, navigate)}
                className={lockClass(r, `border-b border-border/50 transition-colors duration-150 ${r.next_fixture ? "hover:bg-white/5 cursor-pointer" : ""}`)}
                style={{ borderLeft: `2px solid ${isSolid(r) ? "#10B981" : "#3F3F46"}` }}
              >
                <td className="px-2 py-1 sm:px-4 sm:py-2.5 sticky left-0 bg-card z-10 max-w-0 w-full md:w-auto md:max-w-none">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className="text-foreground font-sans font-medium whitespace-nowrap text-sm md:text-base truncate">{r.name}</span>
                    <TeamStar teamId={r.team_id} teamName={r.name} />
                    {/* THE LEAGUE RIDES ON THE NAME LINE ON A PHONE. Its own row made every
                        row three lines tall for one piece of context; beside the name it
                        costs nothing and the row drops to two. The flag alone carries it at
                        this size — the competition's name is on the filter above. */}
                    <span className="md:hidden shrink-0 text-[10px] text-muted-foreground font-sans"
                          title={r.league_name}>
                      {withFlag(r.league_id, "")}
                    </span>
                    {/* The last five, in the space to the right of the flag that was
                        empty — see MobileForm for why it goes here and not on a line of
                        its own. */}
                    <MobileForm recent={r.recent} />
                  </div>
                  <div className="hidden md:flex items-center gap-1 text-[10px] text-muted-foreground uppercase tracking-wider font-sans">
                    <span className="truncate">{withFlag(r.league_id, r.league_name)}</span>
                    <TierBadge tier={r.tier} country={r.league_name} />
                  </div>
                  {/* THE PHONE ROW. Every other column is desktop-only, so on a phone this
                      table is one dense column instead of a twelve-column grid scrolled
                      sideways — the three things a pick is actually made on (how long the
                      run is, who it is against, what it pays) were all off the right-hand
                      edge, and the price was clipped mid-digit.
                      One line, no wrapping, so a row is two lines tall instead of four and
                      roughly twice as many fit on screen. */}
                  <MobileLine row={r} isUnder={isUnder} wire={wire} solid={isSolid(r)} />
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5">
                  <span className={`inline-flex items-center gap-1 text-xs px-2 py-1 rounded border ${isSolid(r) ? SOLID : THIN}`}
                    title={`${wire === "conceded" ? "Corners conceded — the bet is their opponent's team corners"
                             : wire === "match" ? "Match total corners" : SUBJECT_LABEL[wire] || "Team corners"} — ${
                      isSolid(r) ? "solid: landed in 4 of every 5 settled games"
                                 : "thin: under 4 in 5, so treat it as a lead rather than a signal"}`}>
                    {isUnder ? <TrendingDown className="h-3 w-3" /> : <Target className="h-3 w-3" />} {lineLabel(r.line, r.direction, wire)}
                  </span>
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 whitespace-nowrap">
                  <LadderCell row={r} />
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 whitespace-nowrap">
                  <span className={isSolid(r) ? "text-emerald-400 font-semibold" : "text-muted-foreground/70 font-semibold"}>
                    {r.hits}/{r.settled ?? r.window}
                  </span>
                  {r.voids > 0 && (
                    <span className="ml-1 text-[10px] text-zinc-400" title="Landed exactly on the line — void, streak intact">
                      +{r.voids} void
                    </span>
                  )}
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 whitespace-nowrap">
                  {r.streak && r.streak.length > 0 ? (
                    <>
                      <span className="text-foreground font-semibold">{r.streak.length}</span>
                      <span className="ml-1 text-[10px] text-muted-foreground font-sans">
                        since {fmtDate(r.streak.start_date)}
                      </span>
                    </>
                  ) : (
                    <span className="text-muted-foreground" title="Broken — the latest game missed this line">0</span>
                  )}
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 whitespace-nowrap">
                  {r.longest ? (
                    <span className={r.longest.is_current ? "text-foreground" : "text-muted-foreground"}
                      title={r.longest.is_current
                        ? "This run is the team's longest on record"
                        : `Best run: ${fmtDate(r.longest.start_date)} – ${fmtDate(r.longest.end_date)}`}>
                      <History className="h-3 w-3 inline mr-1 opacity-60" />{r.longest.length}
                      {r.longest.is_current && <span className="ml-1 text-[10px] text-amber-400 font-sans">best ever</span>}
                    </span>
                  ) : <span className="text-muted-foreground">—</span>}
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 text-right text-foreground">{r.avg.toFixed(1)}</td>
                {/* CUSHION: the difference between a 5/5 that was never in doubt and a
                    5/5 that was one corner from broken five times. Both print the same
                    hit rate, and only one of them is a bet. */}
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 whitespace-nowrap">
                  {(() => {
                    const tight = tightestWin(r);
                    const last = lastMargin(r);
                    if (tight == null) return <span className="text-muted-foreground">—</span>;
                    const cls = tight >= 3 ? "text-emerald-400"
                      : tight >= 2 ? "text-primary"
                      : tight >= 1 ? "text-amber-400" : "text-red-400";
                    return (
                      <span title={
                        `Tightest win in this window cleared by ${tight}`
                        + (last == null ? ". The last game did not win."
                                        : `; the last game cleared by ${last}.`)
                        + (tight === 0 ? " A margin of 0 means it landed exactly on the line — a win, but one corner from a miss."
                                       : "")}>
                        <span className={`font-semibold ${cls}`}>+{tight}</span>
                        {last != null && (
                          <span className="ml-1.5 text-[10px] text-muted-foreground font-sans">
                            last +{last}
                          </span>
                        )}
                      </span>
                    );
                  })()}
                </td>
                <td className="px-2 py-1.5 sm:px-4 sm:py-2.5 hidden md:table-cell">
                  <div className="flex gap-1">
                    {r.recent.map((m, i) => (
                      <span key={i} title={`${m.corners} vs ${m.opponent}${m.result === "void" ? " — void (exact line)" : ""}`}
                        className={`inline-flex h-5 min-w-5 px-1 items-center justify-center rounded text-[10px] ${resultChip[m.result] || resultChip.loss}`}>
                        {m.corners}
                      </span>
                    ))}
                  </div>
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 text-xs text-muted-foreground whitespace-nowrap">
                  {r.next_fixture ? (
                    <>
                      <div>{r.next_fixture.is_home ? "vs" : "@"} {r.next_fixture.opponent}</div>
                      {/* The kick-off, not just the date: at 6pm "tonight" and "started an
                          hour ago" are the same date and opposite decisions. */}
                      <div className="text-[10px] text-primary/80">{kickoffLabel(r.next_fixture.date)}</div>
                    </>
                  ) : "—"}
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 text-right">
                  {r.projection ? (
                    subject === "match" ? (
                      <span className="text-foreground" title="Projected match total corners">{r.projection.lambda.toFixed(1)}</span>
                    ) : (
                      <span className={isUnder
                        ? (r.projection.opp_conceded <= r.line ? "text-sky-400" : "text-muted-foreground")
                        : (r.projection.opp_conceded >= r.line ? "text-emerald-400" : "text-muted-foreground")}>
                        {r.projection.opp_conceded.toFixed(1)}
                      </span>
                    )
                  ) : <span className="text-muted-foreground">—</span>}
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 text-right whitespace-nowrap">
                  {r.projection && r.projection.fair_odds ? (
                    <span className="text-foreground font-semibold"
                      title={`Model: ${r.projection.prob.toFixed(1)}% to land ${lineLabel(r.line, r.direction, wire)} (λ ${r.projection.lambda})`
                        + (r.projection.void_prob ? ` · ${r.projection.void_prob.toFixed(1)}% void` : "")}>
                      {r.projection.fair_odds.toFixed(2)}
                    </span>
                  ) : <span className="text-muted-foreground">—</span>}
                </td>
                <td className="hidden md:table-cell px-2 py-1.5 sm:px-4 sm:py-2.5 text-right whitespace-nowrap">
                  {r.projection && r.projection.ev != null ? (
                    <span className={`font-semibold ${r.projection.ev >= 5 ? "text-emerald-400" : r.projection.ev >= 0 ? "text-amber-400" : "text-red-400"}`}
                      title={`Book ${r.projection.book_odds} vs model ${r.projection.fair_odds}`}>
                      {r.projection.ev > 0 ? "+" : ""}{r.projection.ev.toFixed(1)}%
                    </span>
                  ) : <span className="text-muted-foreground" title={`Paste ${r.projection?.market_key || "this"} odds on the fixture page`}>—</span>}
                </td>
                <td className="px-2 py-1.5 sm:px-4 sm:py-2.5 text-right hidden md:table-cell">{r.next_fixture && <ArrowRight className="h-4 w-4 text-muted-foreground inline" />}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* The board was trimmed by the server, not hidden here — see _preview in
          server.py. This only says so. */}
      {preview && <PreviewWall total={preview.total} shown={shown.length}
        locked={lockCounts(shown).locked} noun="teams" />}
    </section>
  );
}
