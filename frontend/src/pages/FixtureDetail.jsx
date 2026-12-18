import { useState, useEffect, useCallback, Fragment } from "react";
import { useParams, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import {
  ArrowLeft, TrendingUp, TrendingDown, ClipboardPaste, Flame, Shield, MapPin, Swords,
  Lock, History, BarChart3, Video, Search,
} from "lucide-react";
import FixtureSuggestion from "@/components/FixtureSuggestion";
import { BackButton, BackPanel } from "@/components/BackBet";
import StarButton from "@/components/StarButton";
import TeamLink from "@/components/TeamLink";
import LeagueLink from "@/components/LeagueLink";
import FixturePlacements from "@/components/FixturePlacements";
import FoldSection from "@/components/FoldSection";
import ChartPair from "@/components/ChartPair";
import AtThisLine from "@/components/AtThisLine";
import { gamesAtLine, quoteAt } from "@/lib/atLine";
import ShareButtons from "@/components/ShareButtons";
import PostPick from "@/components/PostPick";
import { fixtureStreakShare, mismatchShare } from "@/lib/shareText";
import { fixtureMatchup, hasMatchup } from "@/lib/shotMatchup";
import StoryButton from "@/components/StoryButton";
import { renderFormStory, renderFormWide, renderMismatchStory } from "@/lib/storyImage";
import { canRecord, extFor, recordStoryVideo } from "@/lib/storyVideo";
import { FORM_GAMES, formLabel, formRun } from "@/lib/formRun";
import { anglePanel } from "@/lib/angleFactors";
import { lineChoices, resolveLine } from "@/lib/lineChoices";
import { hitsByState, missBreakdown, stateVerdict } from "@/lib/missReasons";
import { hiddenCardCount, visibleFactors } from "@/lib/cardGate";
import {
  flipStates, goalRates, matchLambdas, outcomes, scoreGrid, stateChances, topScorelines,
} from "@/lib/matchSim";
import { whyItHit } from "@/lib/whyItHit";
import {
  BANDS, hasSplit, readout, shapeChip, unratedNote,
} from "@/lib/possessionRead";
import {
  auditRows, emptyReason, focusLine, hasTable, headline, likeness, priceCheck, sideState,
} from "@/lib/similarRead";
import {
  caveat, coverageNote, expectedLine, hasFormations, readout as formationReadout, settled,
} from "@/lib/formationRead";
import { kickoffLabel } from "@/lib/kickoff";
import { FIRE_RUN, fixtureStreaks, streakDetail, streakHeadline, streakSummary } from "@/lib/fixtureStreaks";
import { hasH2H, meetingRows, recordLine, summaryLine, unbeatenRows } from "@/lib/h2h";
import {
  SUBJECTS as CONSISTENCY_SUBJECTS, consistencyHeadline, consistencyRows, defaultLine,
  gameBars, hitsAt, lineWindow, valuesFor, seasonNote, splitSeasons, clampWindow,
  MIN_WINDOW,
  thisSeasonOnly,
} from "@/lib/consistency";
import { emptyText as compEmptyText, gameRows as compGameRows, hasForm as hasCompForm,
         summaryText as compSummaryText } from "@/lib/competitionForm";
import { claimLine, hasMismatch, headline as mismatchHeadline, mismatches } from "@/lib/mismatch";
import {
  CONTEXT_FOOTNOTE, contextView, defaultSide as defaultContextSide, thinNote,
} from "@/lib/pickContext";
import { useAuth } from "@/context/AuthContext";
import { useLeague } from "@/context/LeagueContext";
import { canWritePrices } from "@/lib/locked";
import ProbabilityChart from "@/components/ProbabilityChart";
import { api, tierMeta, confMeta } from "@/lib/api";
import { isCrossLeague, transferNote } from "@/lib/cupRow";
import {
  showDrift, driftArrow, driftText, driftClass, driftState, driftMeaning,
} from "@/lib/drift";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";

// Bands, not a gradient: a rate either reads as reliable, playable, thin or unlikely.
// Shared by the match-total table and the team-corner tables so the two cannot show the
// same number in different colours — the team tables previously had NO colour at all,
// which made a 78% line and a 22% line look equally worth reading.
//
// How reliable a rate is, is an ORDINAL question, so the top two bands are one hue at two
// intensities rather than two different colours. Cyan used to sit in the middle of this
// ladder, which spent the brand colour on a status and made "playable" look like a button.
// Amber marks where the evidence gets thin — what amber means everywhere else on the site
// — and the bottom band recedes entirely.
const band = (pct) =>
  pct >= 70 ? { text: "text-tone-strong-fg", bar: "bg-tone-strong", chip: "bg-tone-strong/20 border-tone-strong/45", label: "reliable" }
  : pct >= 50 ? { text: "text-tone-strong-fg/80", bar: "bg-tone-strong/60", chip: "bg-tone-strong/10 border-tone-strong/25", label: "playable" }
  : pct >= 30 ? { text: "text-tone-streak-fg", bar: "bg-tone-streak", chip: "bg-tone-streak/15 border-tone-streak/40", label: "thin" }
  : { text: "text-muted-foreground/60", bar: "bg-slate-600", chip: "border-border/60", label: "unlikely" };

const WINDOW_LABELS = { "3": "L3", "5": "L5", "10": "L10", "0": "Season" };

// The staking panel spans the whole table, and the table is wider than a phone — so left
// alone the "Back it" button sat off the right edge of the screen exactly like the trigger
// used to. Capping the width at the screen makes it wrap instead of overflow, and sticky
// then keeps it against the left edge however far the table underneath is scrolled.
const PANEL_CELL = "sticky left-0 max-w-[calc(100vw-2.5rem)] px-3 pb-2.5";

export default function FixtureDetail() {
  // `member` straight off the context rather than derived from `user`: the provider already
  // computes it, and two places deciding what "a member" means is how they come to disagree.
  const { member } = useAuth();
  const { setViewedLeague } = useLeague();
  const { id } = useParams();
  const navigate = useNavigate();
  const [data, setData] = useState(null);
  const [odds, setOdds] = useState({});
  const [paste, setPaste] = useState("");
  // Defaults to totals: it is the market at the top of the page and the one most
  // people are pricing. An unrecognised line lands here rather than nowhere.
  const [pasteTarget, setPasteTarget] = useState("total");
  const [flash, setFlash] = useState({});
  // ONE WINDOW PER TEAM CARD, HELD HERE rather than inside either half of it. The ladder's
  // "Landed" column and the chart below it are the same games counted twice — that is the
  // whole reason they were merged — so a window control on only one of them would leave the
  // card disagreeing with itself about which ten games it was talking about.
  //
  // UP HERE WITH THE OTHER HOOKS, not down beside the markup that uses it: this component
  // returns early while the fixture is loading, and a hook declared after that return is
  // called on some renders and not others, which React refuses outright.
  const [windows, setWindows] = useState({});
  // Which market has its staking panel open, by key — ONE AT A TIME, and held here rather
  // than inside each row, because the panel is a sibling row and a row cannot render its
  // own sibling. Market keys are unique across both team tables, so one value covers them.
  const [backing, setBacking] = useState(null);

  const load = useCallback(() => {
    api.fixture(id).then((d) => {
      setData(d);
      const o = {};
      d.model.markets.forEach((m) => { if (m.book_odds) o[m.key] = String(m.book_odds); });
      setOdds(o);
    }).catch(() => toast.error("Failed to load fixture"));
  }, [id]);

  useEffect(() => { load(); }, [load]);

  // TELL THE HEADER WHAT IT IS LOOKING AT. Without this the league strip showed the stored
  // browsing preference — "League One · England" over a Primeira Liga game — and the control
  // it offered changed nothing on this page while quietly moving every board to a league the
  // reader had not asked for.
  //
  // CLEARED ON THE WAY OUT, so going back to a board restores the selector and the league it
  // was on. The cleanup runs on the id changing too, which matters when one fixture links
  // straight to another.
  const fixtureLeague = data?.fixture?.league_id;
  useEffect(() => {
    if (!fixtureLeague) return undefined;
    setViewedLeague(fixtureLeague);
    return () => setViewedLeague(null);
  }, [fixtureLeague, setViewedLeague]);

  const submitOdds = async (next) => {
    const payload = {};
    Object.entries(next).forEach(([k, v]) => { const n = parseFloat(v); if (n > 1) payload[k] = n; });
    try {
      const res = await api.setOdds(id, payload);
      setData((d) => ({ ...d, model: res.model }));
      const fl = {}; Object.keys(payload).forEach((k) => { fl[k] = true; });
      setFlash(fl); setTimeout(() => setFlash({}), 800);
      toast.success("EV recalculated");
    } catch (err) {
      // The same three-way split the bulk page makes. "Could not save" on a 402 reads as
      // a bug and gets retried; it is a decision, and it has an answer.
      const code = err?.response?.status;
      toast.error(code === 401 ? "Sign in to enter prices"
        : code === 402 ? "Entering prices is a members' feature"
        : "Could not save odds");
    }
  };

  const nameHit = (line, name) => {
    const toks = name.toLowerCase().split(/\s+/).filter((t) => t.length >= 4);
    return toks.some((t) => line.includes(t));
  };

  const handlePaste = () => {
    const homeName = fixture.home_name;
    const awayName = fixture.away_name;
    const lines = paste.split(/\n|;/).map((s) => s.trim()).filter(Boolean);
    const next = { ...odds };
    let matched = 0;
    lines.forEach((raw) => {
      const low = raw.toLowerCase();
      // route to a market group: explicit team name > "total" keyword > selected target
      let group = pasteTarget;
      if (nameHit(low, homeName)) group = "home";
      else if (nameHit(low, awayName)) group = "away";
      else if (/\btotal\b|\bmatch\b|\bgame\b/.test(low)) group = "total";
      const nums = raw.match(/\d+\.?\d*/g);
      if (!nums || nums.length < 2) return;
      let lineVal = parseFloat(nums[0]);
      const price = parseFloat(nums[nums.length - 1]);
      // "5+" or a whole number → N or more corners = Over (N-0.5)
      const isPlus = /\d+\s*\+/.test(raw) || Number.isInteger(lineVal);
      if (isPlus) lineVal = lineVal - 0.5;
      const key = `${group}_over_${lineVal}`;
      if (data.model.markets.some((m) => m.key === key) && price > 1) {
        next[key] = String(price); matched++;
      }
    });
    if (matched === 0) { toast.error('No matching lines. Try "Over 4.5 1.80" or "5+ 1.80"'); return; }
    setOdds(next); submitOdds(next); setPaste("");
    toast.success(`Parsed ${matched} line${matched > 1 ? "s" : ""}`);
  };

  if (!data) return <div className="py-20 text-center text-muted-foreground animate-pulse font-mono-data text-sm">Loading fixture…</div>;

  const { fixture, model, home_team, away_team } = data;
  const keyFactors = data.key_factors || {};
  // THE SERVER DECIDES THIS, NOT THE PAGE. `blurred` is set by _blur_model when the reader
  // is not a member, and the numbers it refers to are already gone from the payload — so
  // this only chooses how to DRAW an absence, never whether to reveal something. A
  // client-side check would be a lock with the values sitting in the network tab.
  const blurred = !!model.blurred;
  // WHO MAY TYPE A PRICE. The rule lives in lib/locked beside the other "what may this
  // reader see" decisions, where a test can pin it against the server's own gate — jest
  // here cannot render this page, so anything asserted about it has to live in a module.
  const canPrice = canWritePrices({ member });
  // Every market — totals included — now carries fair odds, your price and the EV
  // between them. See TotalCorners for why totals were the exception and no longer are.
  const winFor = (key, pool) => clampWindow(windows[key], pool);

  const groups = [
    { key: "home", label: `${fixture.home_name} Corners`, team: home_team, venue: true },
    { key: "away", label: `${fixture.away_name} Corners`, team: away_team, venue: false },
  ];

  // THE SUGGESTION PANEL'S INPUTS, BUILT FROM THE SAME ARRAYS THE LADDERS COLOUR BY.
  //
  // Derived here rather than inside the panel so the two cannot disagree. Two things have
  // to match the ladders exactly or the panel contradicts the evidence under it:
  //
  //   VENUE. A team's rungs are coloured by its games at THIS venue — `recent` filtered
  //   on `home`, counting `won` for its own corners and `conceded` for the opponent's.
  //
  //   WINDOW. The ladders default to the last ten (clampWindow: `Math.min(10, max)`).
  //   Benfica carry 19 home games in `recent`, so a panel reading all of them printed
  //   "53% in 19 games" above a ladder showing ten — the same claim, two samples.
  //
  // BOTH ENDS, because one is not a matchup. See the note on `score`.
  const PANEL_WINDOW = 10;
  const atVenue = (team, atHome, field) =>
    (team?.recent || []).filter((g) => g.home === atHome && g[field] != null)
      .slice(0, PANEL_WINDOW).map((g) => g[field]);
  const matchTotals = (team, atHome) =>
    (team?.recent || []).filter((g) => g.home === atHome && g.total != null)
      .slice(0, PANEL_WINDOW).map((g) => g.total);
  // THE SAME GAMES AS `values`, KEPT WHOLE. `values` is a list of bare numbers, which is
  // all a hit rate needs; a shared picture needs to say WHICH games, because "7 of 10" is
  // a claim and "7 of 10, and here they are" is evidence. Built by the same filter and
  // slice so the two stay in step — a strip that disagreed with the percentage printed
  // above it would be worse than no strip.
  const gamesAt = (team, atHome, field) =>
    (team?.recent || []).filter((g) => g.home === atHome && g[field] != null)
      .slice(0, PANEL_WINDOW)
      .map((g) => ({ v: g[field], opponent: g.opponent, gf: g.gf, ga: g.ga,
                     state: g.ft_state, date: g.date, home: g.home }));
  const suggestionGroups = [
    { key: "total", label: "Match total",
      markets: model.markets.filter((m) => m.group === "total"),
      // Both sides' games at the venue they are about to play, which is how the
      // match-total table counts them. No opponent end: a total has only the one.
      values: [...matchTotals(home_team, true), ...matchTotals(away_team, false)],
      // THE RUN IS MEASURED ON EACH SIDE SEPARATELY. `values` above is two teams'
      // games joined end to end, which is right for a hit rate and wrong for a streak:
      // a run counted across the join is the home side's run wearing the fixture's
      // name. Passed apart, the streak is the one BOTH sides are currently on.
      sequences: [matchTotals(home_team, true), matchTotals(away_team, false)],
      games: [...gamesAt(home_team, true, "total"), ...gamesAt(away_team, false, "total")] },
    { key: "home", label: fixture.home_name,
      markets: model.markets.filter((m) => m.group === "home"),
      values: atVenue(home_team, true, "won"),
      against: atVenue(away_team, false, "conceded"),
      games: gamesAt(home_team, true, "won") },
    { key: "away", label: fixture.away_name,
      markets: model.markets.filter((m) => m.group === "away"),
      values: atVenue(away_team, false, "won"),
      against: atVenue(home_team, true, "conceded"),
      games: gamesAt(away_team, false, "won") },
  ];

  return (
    <div className="space-y-2.5 sm:space-y-4" data-testid="fixture-detail-page">
      <button onClick={() => navigate(-1)} data-testid="back-btn" className="flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground transition-colors duration-150">
        <ArrowLeft className="h-4 w-4" /> Back
      </button>

      {/* Header */}
      <div className="bg-card border border-border rounded-lg p-3.5 sm:p-5 flex flex-col sm:flex-row sm:items-center gap-3 sm:gap-4">
        <div className="flex-1">
          {/* The most natural place to save a game is the game's own page — this was the
              one surface the star was missing from, which is most of why it could not
              be found. */}
          <div className="flex items-start gap-2">
            <StarButton fixtureId={fixture.fixture_id} size="lg" />
            {/* THE NAMES ARE LINKS NOW. They were the most clicked-looking text on the
                page and went nowhere; each one opens that side's own page, with its venue
                splits and what it has coming up. Plain text when the fixture document
                carries no team id, rather than a dead link. */}
            <h1 className="font-head text-2xl sm:text-3xl font-bold tracking-tight">
              <TeamLink teamId={fixture.home_team_id} name={fixture.home_name}
                testId="fixture-home-link" />
              {" "}<span className="text-muted-foreground font-normal">vs</span>{" "}
              <TeamLink teamId={fixture.away_team_id} name={fixture.away_name}
                testId="fixture-away-link" />
            </h1>
          </div>
          <p className="font-mono-data text-xs text-muted-foreground mt-1">
            {/* League and country beside the kick-off, because a reader landing from a post
                needs to know WHICH Liga Profesional this is before anything else on the
                page means much. */}
            {data.league_name && (
              <span className="text-foreground">
                <LeagueLink leagueId={data.league_id || fixture.league_id}
                  name={data.league_name} testId="fixture-league-link" />
                {" · "}
              </span>
            )}
            {new Date(fixture.date).toLocaleString()}
            {fixture.round && fixture.round !== "Upcoming" && (
              <span data-testid="fixture-round" className="ml-2 text-primary/80">· {fixture.round}</span>
            )}
          </p>
          {/* FORM RUNNING INTO THE GAME. Not a corner stat and it feeds nothing — it is the
              orientation a reader needs before any corner number means anything. A side
              winning every week and a side losing every week produce corners for opposite
              reasons, and this page used to open on a lambda with no way to tell which you
              were looking at. */}
          {/* A GRID, NOT TWO FLEX ROWS. The names are different lengths — "Benfica" and
              "Vitória SC" — so two independent rows started their badges at different
              places and the strips read as ragged rather than as a pair to compare. One
              column for the name, one for the badges, and the two rows line up whatever the
              names are. Fixed-width badges, so a side with fewer games this season still
              starts where the other does instead of centring its shorter run.

              TEN, THIS SEASON ONLY. The pool mixes seasons on purpose, and a strip in August
              could otherwise be three games under a new manager and two under the old one,
              read as one run. This is the most glanceable thing on the page and the least
              likely to be questioned, so it gets the strictest window rather than the
              widest. */}
          <div className="grid gap-y-1.5 mt-2.5"
               style={{ gridTemplateColumns: "auto 1fr" }}>
            {[["home", fixture.home_name, home_team], ["away", fixture.away_name, away_team]]
              .map(([side, name, team]) => {
                const { run, played } = formRun(team?.recent || [], FORM_GAMES,
                                                team?.current_season);
                if (!run.length) return null;
                return (
                  <Fragment key={side}>
                    <span className="text-xs text-muted-foreground truncate max-w-[104px]
                                     pr-3 self-center"
                          data-testid={`form-run-${side}`}>
                      {name}
                    </span>
                    <span className="flex items-center gap-1 flex-wrap">
                      {run.map((r, i) => (
                        <span key={i}
                          className={`w-[18px] h-[18px] shrink-0 rounded-[3px] text-[10px]
                                      font-mono-data font-semibold flex items-center
                                      justify-center ${
                            r === "W" ? "bg-primary/20 text-primary border border-primary/40"
                            : r === "D" ? "bg-secondary text-muted-foreground border border-border"
                            : "bg-slate-600/25 text-slate-400 border border-slate-600/40"}`}>
                          {r}
                        </span>
                      ))}
                      {/* The read, and the count behind it — "unbeaten in 4" off four games
                          on file is a different claim from the same run inside twenty. */}
                      <span className="text-[11px] text-muted-foreground whitespace-nowrap ml-1.5">
                        {formLabel(run)}
                        {played < FORM_GAMES ? ` · ${played} this season` : ""}
                      </span>
                    </span>
                  </Fragment>
                );
              })}
          </div>
        </div>
        {/* Wraps on a phone instead of running off the edge, and the confidence chip
            goes with them rather than being pushed onto its own line. */}
        <div className="flex flex-wrap gap-2 sm:gap-3">
          <Metric label="λ Home" value={model.lambdas.home.toFixed(2)} />
          <Metric label="λ Away" value={model.lambdas.away.toFixed(2)} />
          <Metric label="λ Total" value={model.lambdas.total.toFixed(2)} accent />
          <div className="flex flex-col items-center justify-center px-3 py-2 bg-secondary rounded-md">
            <span className="text-[10px] text-muted-foreground uppercase tracking-wider mb-1">Confidence</span>
            <span className={`text-xs px-2 py-0.5 rounded border ${confMeta[model.confidence.label]}`}>{model.confidence.label} · {model.confidence.score}</span>
          </div>
        </div>
      </div>

      {/* WHETHER THE GAME IS WORTH ANYTHING, BEFORE ANY SCROLLING. Directly under the
          header because that is the question a reader arrives with, and answering it at
          the bottom of three ladders is answering it after they have left. Blurred
          boards have no prices to read, so it shows nothing rather than "No value". */}
      {/* `league_name` sits at the TOP of the payload, not inside `fixture` — which has
          league_id, the names and the date but not the league's own name. Passing
          `fixture` alone gave every shared clip a subtitle reading "ENG" and nothing
          else. */}
      {/* WHAT THE BOARDS ALREADY KNOW, before anything this page works out for itself.
          First on the page because it answers "is this game worth your time at all" in
          one line, without the reader having to read a chart to find out. Renders
          nothing on a fixture that is on no board, which is most of them. */}
      <FixturePlacements fixtureId={fixture.fixture_id} />

      {/* THE CAVEAT SITS ABOVE THE NUMBERS, not in a footnote under them.
          Everything below this line — the splits, the traits, the corner ladders, the
          priced markets — is each side's DOMESTIC form, and on a cross-league tie the two
          records were earned against different opposition. The page is otherwise
          indistinguishable from a league fixture, so a reader who scrolls past the bottom
          never learns it. Absent entirely on a domestic game, and on an all-English tie
          in Europe where both records really are comparable. */}
      {isCrossLeague(data.competition) && (
        <div data-testid="cup-transfer-note"
          className="bg-amber-500/10 border border-amber-500/25 rounded-lg px-3.5 py-2.5">
          <p className="text-xs text-amber-200/90 leading-relaxed">
            <span className="font-semibold">{data.competition?.name || "Cup tie"}.</span>{" "}
            {transferNote(data.competition)}
          </p>
        </div>
      )}

      {/* The headline answer, drawn. This leads the page on purpose: it is the one thing a
          visitor who has never used the site can read, and everything below is the detail
          behind it rather than the other way round. */}
      {/* THE CURVE IS THE MODEL, so it goes with the rest of its numbers. A reader can
          hold a ruler to a probability mass function and recover the percentages the
          columns below now withhold, which would make the lock decorative. What replaces
          it says so plainly rather than leaving a gap where the page's headline was. */}
      {/* ONE SECTION, TWO ANSWERS. The forecast and the record were 425px and 572px in
          two separate sections a thousand pixels apart, with the same tappable-bar
          control and nothing saying which was which once you had scrolled between them.
          They are two halves of one question, so they are now one question. */}
      <FoldSection id="chance" title="How likely is it?"
        summary="The model's own distribution, and what these two have actually done — side by side.">
      <ChartPair
        model={blurred ? (
        <div className="bg-card border border-border rounded-lg px-4 py-5 text-center"
          data-testid="chart-locked">
          <div className="flex items-center justify-center gap-2 text-muted-foreground">
            <Lock className="h-3.5 w-3.5" />
            <span className="text-sm">The projection curve is for members.</span>
          </div>
          <p className="mt-1.5 text-xs text-muted-foreground max-w-md mx-auto leading-relaxed">
            Everything below is the record this game is built on — both sides' corner
            ladders, the runs going into it and the form splits. What a subscription adds is
            the model's own line: the probability, the fair price and the edge against yours.
          </p>
        </div>
      ) : (
        <ProbabilityChart distribution={model.distribution} lambdas={model.lambdas}
          markets={model.markets} leagueId={fixture.league_id} kickoff={fixture.date}
          homeName={fixture.home_name} awayName={fixture.away_name}
          homeTeam={home_team} awayTeam={away_team} />
      )}
        record={<RecordUnderForecast fixture={fixture} model={model} homeTeam={home_team}
                           awayTeam={away_team} leagueName={data.league_name} />}
      />
      </FoldSection>

      {/* AND THEN WHAT THEY HAVE ACTUALLY DONE IN IT. The caveat above says the form
          on this page was earned elsewhere; this says what little was earned here.

          THE FOLD IS GUARDED, NOT JUST ITS CONTENTS. CompetitionForm returns null on a
          league game and on a cup tie with nothing on file, but a FoldSection cannot see
          that its child rendered nothing -- so every domestic fixture was carrying an
          "In this competition" header that opened onto an empty box. The predicate is the
          component's own, called here as well, rather than a second copy of the rule. */}
      {data.competition?.is_cup
        && [data.home_team?.competition_form, data.away_team?.competition_form]
             .some(hasCompForm) && (
        <FoldSection id="competition-form" title="In this competition"
          summary="What each side has actually done in the cup, as opposed to their league.">
          <CompetitionForm data={data} />
        </FoldSection>
      )}

      {/* AND WHO THEY ARE PLAYING. "They have done it in 8 of their last 10" and "this
          opponent is the kind that lets it happen" are consecutive questions, so the
          matchup sits directly under the record rather than down with the per-team
          cards, where reading it meant scrolling between two of them. */}
      <FoldSection id="shot-matchup" title="Shot matchup"
        summary="Whether this opponent is the kind that lets corners happen.">
        <ShotMatchup fixture={fixture} homeTeam={home_team} awayTeam={away_team} />
      </FoldSection>

      {/* Who is playing, in words. */}
      <FoldSection id="team-reads" title="Who is playing"
        summary="Each side in a sentence — how they get their corners and how they give them up.">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 sm:gap-4">
          <TeamRead name={fixture.home_name} profile={home_team.profile} where="home"
            teamId={fixture.home_team_id} />
          <TeamRead name={fixture.away_name} profile={away_team.profile} where="away"
            teamId={fixture.away_team_id} />
        </div>
      </FoldSection>

      {/* WHAT A POSTED PICK QUOTES. Directly under the two "in words" cards, because it
          is the same question continued: those say what each side is, this says what is
          running into this particular game and which of it bears on corners.

          KEYED ON THE FIXTURE so navigating to another game recomputes which side the
          panel opens on, rather than keeping the previous fixture's choice. */}
      <FoldSection id="pick-context" title="Pick context"
        summary="What a posted pick would quote, and which of it bears on corners.">
        <PickContextPanel key={fixture.fixture_id} fixture={fixture}
        context={data.pick_context} />
      </FoldSection>

      {/* THE RUN THAT BROUGHT THEM HERE. /streaks advertises it, and clicking the fixture
          used to lose it: this payload was already on the page and went only to the share
          button, so the one thing that made the reader click was the one thing the
          destination never said. The share button stays, inside the panel now — POST THE
          GAME, NOT THE BOARD, and the model's price stays on the site as ever. */}
      <FoldSection id="streaks" title="Runs into this game"
        summary={(data.streaks || []).length
          ? `${(data.streaks || []).length} streaks running into this fixture.`
          : "Any corner run either side carries into this fixture."}>
        <RunningStreaks
          streaks={data.streaks || []}
          share={fixtureStreakShare({ fixture, streaks: data.streaks || [],
                                      form: data.form || [], leagueName: data.league_name })}
        />
      </FoldSection>

      {/* THE MISMATCH: one side's corners-won record against the other's conceded record,
          at a line BOTH of them clear. The two streak boards each tell half of this and
          neither can say that those two sides are playing each other — which is the only
          version of it that is actionable. Renders on the fixtures where it is true and
          nowhere else; most games are not a mismatch. */}
      <FoldSection id="mismatch" title="The mismatch"
        summary="One side's corners-won record against the other's conceded, at a line both clear.">
        <Mismatch home={home_team} away={away_team} fixture={fixture}
                leagueName={data.league_name} />
      </FoldSection>

      {/* THE BULK ENTRY BOX. This parser was written, complete, and never rendered —
          `handlePaste` had no caller, so filling a ladder meant eight separate inputs
          and eight round trips. Prices arrive from a bookmaker as a block of text, so
          this takes them as a block: it reads a team name or the word "total" to route
          each line, understands both "Over 9.5 1.85" and "10+ 1.85", and prices every
          market on the page in one go. */}
      {/* WRITE CONTROL, SAME GATE. It posts to the same members-only endpoint as the
          inputs below, so showing it to a reader who cannot write is the same dead end
          with a bigger box. */}
      {canPrice && <PastePrices
        value={paste}
        onChange={setPaste}
        target={pasteTarget}
        onTarget={setPasteTarget}
        onSubmit={handlePaste}
        homeName={fixture.home_name}
        awayName={fixture.away_name}
      />}

      {/* TEAM CORNERS FIRST — this used to lead with the match total, and that was the
          wrong way round for the bet rather than for the layout. A team line needs ONE
          side to do what it has been doing; a match total needs both, and the second
          team is a whole extra way to be wrong that you are not being paid extra for.
          The page should open on the market with the fewer moving parts. */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 sm:gap-4">
        {groups.map((g) => {
          // THE LINE THIS CARD IS ABOUT: the one nearest the model's projection for the side,
          // which is what the ladder leads with. The explanation underneath is then about the
          // bet on screen rather than one of its own choosing.
          const ladderLine = (() => {
            const rows = (model.markets || []).filter((m) => m.group === g.key && m.line != null);
            if (!rows.length) return null;
            const lam = model.lambdas?.[g.key] ?? 0;
            const best = rows.slice().sort(
              (a, b) => Math.abs(a.line - lam) - Math.abs(b.line - lam))[0];
            return Math.ceil(best.line);
          })();
          return (
          <div key={g.key} className="bg-card border border-border rounded-lg overflow-hidden">
            <div className="px-4 py-3 border-b border-border flex items-center gap-2 flex-wrap">
              <TrendingUp className="h-4 w-4 text-muted-foreground" />
              <h3 className="font-head font-semibold text-sm">{g.label}</h3>
            </div>
            {/* Wide on a phone: the card clips, so the table needs its own scroller. */}
            <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-border text-muted-foreground text-[10px] uppercase tracking-wider">
                  <th className="text-left font-medium px-3 py-2">Line</th>
                  {/* w-full on the BAR column. A six-column table in a wide card
                      distributes its slack evenly, which flung Line, Prob, Fair, Book
                      and EV to the far corners with a hand's width of nothing between
                      them. Letting the one elastic column swallow the extra space keeps
                      the numbers together and readable as a row. */}
                  <th className="text-left font-medium px-3 py-2 w-full"
                    title="How often this team ACTUALLY hit the line, in its games on this venue">Landed</th>
                  <th className="text-right font-medium px-3 py-2 whitespace-nowrap">Prob</th>
                  <th className="text-right font-medium px-3 py-2">Fair</th>
                  <th className="text-right font-medium px-3 py-2">Book</th>
                  <th className="text-right font-medium px-3 py-2">EV</th>
                  <th className="sticky right-0 bg-card px-2 py-2" />
                </tr>
              </thead>
              <tbody className="font-mono-data text-sm">
                {model.markets.filter((m) => m.group === g.key).map((m) => {
                  const t = m.tier ? tierMeta[m.tier] : null;
                  // Colour by what actually happened, not by the model's own probability —
                  // the same evidence the match-total table uses, on the same bands.
                  // Venue-filtered, because the market is for this team at this venue and
                  // the model prices it that way too.
                  const venueGames = (g.team?.recent || []).filter((x) => x.home === g.venue);
                  const played = venueGames.slice(0, winFor(g.key, venueGames.length));
                  const plus = Math.ceil(m.line ?? parseFloat(String(m.key).split("_").pop()));
                  const hit = played.filter((x) => (x.won ?? -1) >= plus).length;
                  const pct = played.length ? Math.round((hit / played.length) * 100) : null;
                  const c = band(pct ?? 0);
                  const dim = pct != null && pct < 30;
                  const backingThis = backing === m.key;
                  return (
                    <Fragment key={m.key}>
                    <tr data-testid={`market-row-${m.key}`}
                      className={`transition-colors ${backingThis ? "" : "border-b border-border/50"} ${flash[m.key] ? "flash-green" : ""} ${dim ? "opacity-60" : ""}`}>
                      <td className="px-3 py-2 whitespace-nowrap">
                        <span className={`text-xs px-1.5 py-0.5 rounded border ${c.chip} ${c.text}`}
                          title={pct == null ? "no games on this venue yet" : `${c.label} — landed ${hit}/${played.length} on this venue`}>
                          {m.label}
                        </span>
                      </td>
                      <td className="px-3 py-2 w-full">
                        {/* THE BANDED BAR, PUT BACK. A per-game chart was tried here and it
                            was wrong twice over: it drew the same ten games the panel below
                            already draws, and it drew them in brand blue on a table where
                            COLOUR MEANS RELIABILITY — green through amber to red. A blue bar
                            in that column says nothing about which band the line is in, which
                            is the one thing this column is for. */}
                        {pct == null ? <span className="text-muted-foreground text-xs">—</span> : (
                          <div className="flex items-center gap-2">
                            <span className={`${c.text} text-xs font-semibold w-9 shrink-0`}>{hit}/{played.length}</span>
                            <div className="h-1.5 rounded-full bg-white/5 overflow-hidden flex-1 min-w-[28px] max-w-[150px]">
                              <div className={`h-full rounded-full ${c.bar}`} style={{ width: `${pct}%` }} />
                            </div>
                            <span className={`${c.text} text-xs w-8 text-right`}>{pct}%</span>
                          </div>
                        )}
                      </td>
                      {/* m.prob.toFixed(1) was unguarded, and a blurred model has no
                          `prob` — so withholding it would have thrown here and taken the
                          whole fixture page down rather than hiding a column. */}
                      <td className="px-3 py-2 text-right text-muted-foreground">
                        {modelNum(m.prob, (v) => `${v.toFixed(1)}%`, blurred)}
                      </td>
                      <td className="px-3 py-2 text-right text-foreground">
                        {modelNum(m.fair_odds, (v) => v.toFixed(2), blurred)}
                      </td>
                      <td className="px-3 py-2 text-right">
                        {canPrice ? (
                          <input
                            data-testid={`odds-input-${m.key}`}
                            value={odds[m.key] || ""}
                            onChange={(e) => setOdds({ ...odds, [m.key]: e.target.value })}
                            onBlur={() => odds[m.key] && submitOdds(odds)}
                            onKeyDown={(e) => e.key === "Enter" && submitOdds(odds)}
                            placeholder="—"
                            className="w-16 bg-black border border-border rounded px-1.5 py-1 text-right text-xs focus:outline-none focus:ring-2 focus:ring-primary focus:border-transparent"
                          />
                        ) : (
                          <>
                            {modelNum(m.book_odds, (v) => v.toFixed(2), blurred)}
                            {/* WHO QUOTED IT, which this column never said. A price with
                                no source cannot be checked, and an edge against a book
                                you have no account with is not an edge you can take.
                                `typed` is the other half: a number somebody entered here
                                has no bookmaker attached on purpose, and that must not
                                read as a missing name — only one of the two is worth
                                chasing a better price on. */}
                            {m.book_name && (
                              <span className="block text-[9px] text-muted-foreground font-sans leading-none mt-0.5">
                                {m.book_name}
                              </span>
                            )}
                            {!m.book_name && m.typed && (
                              <span className="block text-[9px] text-muted-foreground/70 font-sans leading-none mt-0.5"
                                    title="You entered this price — the feed did not quote this market">
                                yours
                              </span>
                            )}
                            {/* A LONGER PRICE ON THE FEED. A typed price never ages, so
                                without this it suppresses a better quote indefinitely
                                and nothing says so. The EV on this row stays computed
                                against the price you have — this reports, it does not
                                reprice. */}
                            {m.feed_price && (
                              <span className="block text-[9px] text-tone-strong-fg font-sans leading-none mt-0.5"
                                    title="The feed is quoting more than the price on this row">
                                feed {m.feed_price.toFixed(2)}
                              </span>
                            )}
                            {/* WHICH WAY THIS PRICE HAS MOVED SINCE THE MARKET OPENED.
                                This page reads one fixture, so its price document comes
                                back unsliced and the whole drift is available — the value
                                board can only ask "since it was last fetched", and says
                                why in its own query. `dense` is false here, so a price
                                that was checked and HELD says so: before a bet, "we
                                looked and it has not moved" is worth a line. A market
                                with no earlier price still prints nothing at all. */}
                            {showDrift(m.drift, false) && (
                              <span data-testid={`market-drift-${m.key}`}
                                    data-direction={driftState(m.drift)}
                                    title={driftMeaning(m.drift)}
                                    className={`block text-[9px] font-sans leading-none mt-0.5 ${driftClass(m.drift)}`}>
                                {driftArrow(m.drift)} {driftText(m.drift)}
                              </span>
                            )}
                          </>
                        )}
                      </td>
                      <td className={`px-3 py-2 text-right font-semibold ${t ? t.text : "text-muted-foreground"}`}>
                        {modelNum(m.ev, (v) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`, blurred)}
                      </td>
                      {/* BACK IT, only where there is a price to back it AT. The server
                          refuses a bet on a market with no book odds, so offering the
                          button without them would be a button that always errors. */}
                      <td className="sticky right-0 bg-card px-2 py-2 text-right">
                        <BackButton market={m} open={backingThis}
                          onToggle={() => setBacking(backingThis ? null : m.key)} />
                      </td>
                    </tr>
                    {backingThis && (
                      <tr className="border-b border-border/50 bg-secondary/40">
                        <td colSpan={7} className="p-0">
                          <div className={PANEL_CELL}>
                            <BackPanel fixtureId={fixture.fixture_id} market={m}
                              onDone={() => setBacking(null)} />
                          </div>
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
            </div>
            <BandKey note="Landed = how often this team hit the line in its own games on this venue. Colour follows that, not the model's probability." />
            {/* THE EVIDENCE, IN THE SAME CARD AS THE PRICE IT SUPPORTS.
                These were two sections a page apart showing the same thing twice: the
                ladder's "Landed" column IS the consistency chart's hit count, and a reader
                comparing them had to scroll past the match total, the post composer and a
                shot panel to do it. One card per team now — price at the top, the games it
                came from underneath, and the split tabs govern both. */}
            <TeamBreakdown team={g.team} title={g.label} highlight={g.key} embedded
                           line={ladderLine}
                           fixture={fixture} leagueName={data.league_name}
                           // THE RAW CHOICE, clamped inside against the split being
                           // shown. Clamping it here to the VENUE pool meant that on
                           // "Overall" the slider could never pass the home (or away)
                           // count: drag it further and it snapped straight back, so the
                           // chart never showed the whole run of home and away games.
                           window={windows[g.key]}
                           onWindow={(n) => setWindows({ ...windows, [g.key]: n })} />
          </div>
          );
        })}
      </div>

      {/* Below the team tables now, and it says why. A total is not a worse market, it
          is a market with one more assumption in it, and the page should not present the
          two as interchangeable just because they sit on the same fixture. */}
      <TotalCorners
        blurred={blurred}
        canPrice={canPrice}
        markets={model.markets}
        home={home_team}
        away={away_team}
        homeName={fixture.home_name}
        awayName={fixture.away_name}
        odds={odds}
        setOdds={setOdds}
        submitOdds={submitOdds}
        flash={flash}
        fixtureId={fixture.fixture_id}
        backing={backing}
        onBacking={setBacking}
      />

      {/* WHAT THESE TWO HAVE DONE TO EACH OTHER BEFORE — moved down to sit with the rest
          of the evidence rather than above the price. It is the last input a reader picks
          up before deciding, and it reads as history once they have seen this season's
          form rather than as a competing version of it. Closed by default: a fixture page
          that opens on nine rows of old results buries the numbers somebody came for.

          GUARDED LIKE THE COMPETITION FORM, and for the same reason: these two had never
          met, HeadToHead returned null, and the page still offered a "Head to head" header
          that opened onto nothing. Nothing on file is not the same as never played, which
          is why the panel refuses to render either claim -- so the fold must refuse too. */}
      {hasH2H(data.h2h) && (
        <FoldSection id="h2h" title="Head to head"
          summary="What these two have done to each other before.">
          <HeadToHead h2h={data.h2h} homeName={fixture.home_name} awayName={fixture.away_name} />
        </FoldSection>
      )}

      {/* AFTER THE LADDERS, because it posts what they say. The pick is chosen off a
          priced line, so the composer belongs below the prices rather than above them —
          and the price it quotes is the one already typed in, never a second copy. */}
      <FoldSection id="post-pick" title="Post this pick"
        summary="Compose the post for the channel, quoting the price already entered.">
        <PostPick
          fixture={fixture}
          markets={model.markets}
          card={data.card || {}}
          lambdas={model.lambdas}
          leagueName={data.league_name}
        />
      </FoldSection>

      {/* CAVEATS LAST, AND THAT IS THE ORDER THE RESEARCH IS DONE IN. This sat above the
          prices, which asked a reader to weigh "they might get a red card" before they had
          seen a single number — so the first thing on the page was a reason to doubt a claim
          nobody had made yet. It belongs where it is useful: after the evidence and the
          price, as the last pass before backing something. */}
      {/* FOLDED, NOT CUT, and the distinction was checked rather than assumed. This
          looks like a second copy of the suggestion panel's hit rate and is not: it is
          the only place on the page that says WHY a line landed or missed — "won it
          comfortably", "chased and still missed", and the behind/level/ahead split. No
          other section carries game state. */}
      {/* THE VERDICT, AND THEN WHY IT HOLDS. The suggestion panel used to open the page,
          above everything it was a verdict ON -- a reader met "Over 9.5, lands 70%" before
          a single one of the ten games behind it. It now sits immediately above the
          section that takes those games apart by state, so the claim and its working are
          one scroll: pick a line here, read what happened at that line underneath.

          Absent on a blurred board, which has no prices to form a verdict from. */}
      {!blurred && (
        <FixtureSuggestion groups={suggestionGroups}
          fixture={{ ...fixture, league_name: data.league_name }} />
      )}

      <FoldSection id="does-it-land" title="Why it landed, or did not"
        summary="Each past game by state — chasing, level or ahead — and what that did to the count.">
        <DoesItLand factors={keyFactors} fixture={fixture} model={model}
                   homeTeam={home_team} awayTeam={away_team} />
      </FoldSection>

      {/* PROJECTED SCORE IS GONE, on the strength of its own footnote: "Goals only, from
          each side's record at this venue — it prices nothing and moves no corner line."
          477px of a 13-screen page, telling the reader at the bottom that it does not
          bear on the decision. The goal numbers it drew are still on the page, in the
          state splits that DO move a corner count. */}

      {/* THE EMPIRICAL SECOND OPINION, LAST AND CLOSED. It answers the same question the
          model above answers and answers it a completely different way — out of games
          that actually happened rather than a distribution — so it belongs after the
          model rather than beside it, where a reader would have to decide which of two
          numbers is "the" answer before understanding that they are different kinds of
          claim. Closed by default because the first open costs the backend a corpus
          build; see api.similar. */}
      <SimilarGames fixtureId={fixture.fixture_id}
        homeName={fixture.home_name} awayName={fixture.away_name} />

    </div>
  );
}

// The key for the bands above. Colour is only useful if its meaning is stated — the
// fixture board learned the same lesson.
// A MODEL NUMBER A NON-MEMBER DOES NOT GET.
//
// `undefined` in one of these columns is the SERVER having removed it — see _blur_model —
// and it has to read differently from "you have not typed a price yet", which is also a
// blank. A dash for both would make a locked board look like an empty one, and the visitor
// would conclude the site has nothing rather than that it is holding something back.
function Locked() {
  return (
    <span className="text-muted-foreground/70" title="The model's price and edge are for members">
      <Lock className="inline h-3 w-3 align-[-1px]" />
    </span>
  );
}

/** Render a model number, or the lock when the server withheld it. */
const modelNum = (v, render, blurred) => {
  if (v != null) return render(v);
  return blurred ? <Locked /> : "\u2014";
};

/**
 * Each side's games in the competition this tie is actually being played in.
 *
 * THE PAGE'S OLDEST COMPLAINT, and it was never a bug. A cup has no teams of its own, so
 * a Champions League fixture points at the two domestic team rows and everything below —
 * the splits, the traits, the ladders — is Serie A and Bundesliga. That is what the model
 * should price from: twenty league games beats four European ones. It is not what
 * somebody who opened a European page is asking, and the European results were sitting in
 * the results store the whole time, keyed by these same team ids.
 *
 * ABOVE THE DOMESTIC FORM, NOT INSTEAD OF IT. A league phase is eight games a side over
 * four months and the store keeps a window of them, so most sides have one or two. Both
 * records are true at once — one is the larger sample, the other the closer match — and
 * the count beside each is what lets a reader weigh them. Nothing here feeds a price.
 */
function CompetitionForm({ data }) {
  const comp = data?.competition;
  if (!comp?.is_cup) return null;
  const sides = [
    { key: "home", name: data.home_team?.name, form: data.home_team?.competition_form },
    { key: "away", name: data.away_team?.name, form: data.away_team?.competition_form },
  ];
  if (!sides.some((s) => hasCompForm(s.form))) return null;
  return (
    <div className="bg-card border border-border rounded-lg p-3.5 space-y-3"
      data-testid="competition-form">
      <div>
        <h3 className="font-head font-semibold text-sm">In the {comp.name}</h3>
        <p className="text-xs text-muted-foreground mt-0.5">
          These two sides&apos; games in this competition. Everything below is their league
          season, which is what the model prices from.
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        {sides.map(({ key, name, form }) => (
          <div key={key} className="min-w-0 space-y-1.5">
            <div className="text-sm font-medium truncate">{name}</div>
            {hasCompForm(form) ? (
              <>
                <div className="text-xs text-emerald-600 dark:text-emerald-400">
                  {compSummaryText(form)}
                </div>
                <ul className="space-y-1">
                  {compGameRows(form).map((g) => (
                    <li key={g.key}
                      className="flex items-baseline gap-2 text-xs text-muted-foreground">
                      <span className="w-12 shrink-0 tabular-nums">{g.when}</span>
                      <span className="w-4 shrink-0">{g.venue}</span>
                      <span className="min-w-0 flex-1 truncate text-foreground">
                        {g.opponent}
                      </span>
                      <span className="shrink-0 font-medium tabular-nums text-foreground">
                        {g.corners}
                      </span>
                      <span className="w-10 shrink-0 text-right tabular-nums">
                        {g.score || ""}{g.extra ? ` ${g.extra}` : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p className="text-xs text-muted-foreground">
                {compEmptyText(name, comp.name)}
              </p>
            )}
          </div>
        ))}
      </div>
      <p className="text-[11px] text-muted-foreground">
        Corners are this side&apos;s, then its opponent&apos;s. Results are kept for a
        window, so this is the competition games on file rather than every one played.
      </p>
    </div>
  );
}

function BandKey({ note }) {
  return (
    <div className="px-3 py-2 border-t border-border flex items-center gap-2 flex-wrap text-[10px] text-muted-foreground">
      {[70, 50, 30, 0].map((p) => {
        const c = band(p);
        return (
          <span key={p} className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border font-mono-data ${c.chip} ${c.text}`}>
            {p === 70 ? "70%+" : p === 50 ? "50-69%" : p === 30 ? "30-49%" : "<30%"} {c.label}
          </span>
        );
      })}
      {note && <span className="w-full">{note}</span>}
    </div>
  );
}

// Prices in bulk, because that is how they arrive: copied off a bookmaker's coupon as
// a block of lines. Typing eight totals into eight boxes is eight chances to fat-finger
// a price into the wrong row, and the parser behind this already handled the block —
// it just had nothing to type into.
function PastePrices({ value, onChange, target, onTarget, onSubmit, homeName, awayName }) {
  const targets = [
    { key: "total", label: "Total" },
    { key: "home", label: homeName },
    { key: "away", label: awayName },
  ];
  return (
    <details className="bg-card border border-border rounded-lg" data-testid="paste-prices">
      <summary className="px-4 py-3 cursor-pointer list-none flex items-center gap-2 text-sm
                          font-head font-semibold hover:text-primary transition-colors
                          [&::-webkit-details-marker]:hidden">
        <ClipboardPaste className="h-4 w-4 text-muted-foreground" />
        Paste prices
        <span className="font-sans font-normal text-xs text-muted-foreground ml-1">
          — fill every line at once
        </span>
      </summary>
      <div className="px-4 pb-4 space-y-2">
        <textarea
          data-testid="paste-input"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          rows={4}
          placeholder={"Over 9.5  1.85\nOver 10.5  2.30\n11+  3.10"}
          className="w-full bg-black border border-border rounded px-2 py-1.5 font-mono-data
                     text-xs focus:outline-none focus:ring-2 focus:ring-primary focus:border-transparent"
        />
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
            Lines without a name go to
          </span>
          {targets.map((t) => (
            <button key={t.key} onClick={() => onTarget(t.key)}
              data-testid={`paste-target-${t.key}`}
              className={`text-xs px-2 py-1 rounded border transition-colors max-w-[10rem] truncate ${
                target === t.key
                  ? "bg-primary/15 border-primary/40 text-primary"
                  : "bg-secondary border-border text-muted-foreground hover:text-foreground"}`}>
              {t.label}
            </button>
          ))}
          <button onClick={onSubmit} disabled={!value.trim()}
            data-testid="paste-submit"
            className="ml-auto text-xs font-semibold px-3 py-1.5 rounded-md bg-primary
                       text-black hover:opacity-90 transition-opacity disabled:opacity-40">
            Price them
          </button>
        </div>
        <p className="text-[10px] text-muted-foreground leading-relaxed">
          One line each: a line and a price. Both <span className="text-foreground">Over 9.5 1.85</span>{" "}
          and <span className="text-foreground">10+ 1.85</span> work, and they mean the same
          thing. Name a team in the line and it routes itself.
        </p>
      </div>
    </details>
  );
}

// TOTAL CORNERS: what the model makes it, what you can get, and the gap between them.
//
// This table used to show hit rates ONLY, with the fair-odds and EV columns stripped out.
// That was right at the time and is not any more, and the difference is where the book
// price comes from. Back then the odds collection was filled by `seed_data`, which
// invented a price by jittering the model's own fair odds — so "EV" was the model
// marking its own homework and every green number was noise. `seed_data` is dead code
// now: the only writer to that collection is POST /fixtures/{id}/odds, which is you
// typing in what the shop is offering. A gap against a real price is worth showing.
//
// LANDED STAYS, next to the model column and ahead of both prices. The fair odds come
// off a Poisson fitted to the two teams' scoring rates, and the hit rate is what those
// fixtures actually did; when the two disagree, that is information, and burying it
// under a green EV badge is how a model gets believed past its evidence.
//
// The GAP column is deliberately separate from EV. The gap is what you eyeball at the
// shop — model says 2.10, you can get 2.35, that is a quarter of a point in hand. EV is
// the same fact as a percentage of stake, which is the one that adds up over a season.
// Showing both means the quick check and the arithmetic agree in front of you.

function TotalCorners({ markets, home, away, homeName, awayName,
                        odds, setOdds, submitOdds, flash,
                        fixtureId, backing, onBacking, blurred, canPrice }) {
  // Straight off the model's own total ladder, so the prices and the hit rates cannot
  // drift onto different lines. Over 9.5 is displayed as "10+", which is how it is said.
  const rows = (markets || [])
    .filter((m) => m.group === "total")
    .map((m) => ({ ...m, plus: Math.ceil(m.line ?? parseFloat(String(m.key).split("_").pop())) }))
    .filter((r) => Number.isFinite(r.plus));

  // Newest first, as the API hands them over. Kept as games rather than bare numbers so
  // each one can be shown and coloured individually.
  const totals = (team) => (team?.recent || []).filter((g) => g.total != null);
  const homeTotals = totals(home);
  const awayTotals = totals(away);
  const sample = homeTotals.length + awayTotals.length;

  if (!rows.length) return null;

  const hits = (arr, plus) => arr.filter((g) => g.total >= plus).length;

  // WHAT ACTUALLY HAPPENED, game by game, instead of a ratio. "4/4" says a line kept
  // clearing; it does not say whether that was 12, 11, 13, 12 — miles clear — or 8, 8,
  // 8, 8 against a line of 8, which is four coin flips that all landed the right way.
  // The numbers are the evidence; the fraction was only ever a summary of them.
  const CHIPS = 4;
  const Chips = ({ games, plus, label, title }) => (
    <span className="inline-flex items-center gap-1" title={title}>
      <span className="text-[9px] text-muted-foreground/70 w-3">{label}</span>
      {games.length === 0 ? <span className="text-muted-foreground text-xs">—</span>
        : games.slice(0, CHIPS).map((g, i) => (
          <span key={i}
            title={`${g.total} corners ${g.home ? "vs" : "@"} ${g.opponent}`}
            className={`inline-flex h-5 min-w-5 px-1 items-center justify-center rounded text-[10px] ${
              g.total >= plus ? "bg-emerald-500/20 text-emerald-400" : "bg-red-500/15 text-red-400"}`}>
            {g.total}
          </span>
        ))}
    </span>
  );

  return (
    <div className="bg-card border border-border rounded-lg overflow-hidden"
      data-testid="total-corners-landed">
      <div className="px-4 py-3 border-b border-border flex items-center gap-2">
        <TrendingUp className="h-4 w-4 text-muted-foreground" />
        <h3 className="font-head font-semibold text-sm">Total Match Corners</h3>
        {/* Stated on the card, not just in the layout: someone who scrolled straight
            here should still meet the caveat that put it second. */}
        <span className="hidden sm:inline text-[11px] text-muted-foreground">
          needs both sides to turn up — the team lines above need one
        </span>
        <span className="ml-auto font-mono-data text-[10px] text-muted-foreground"
          title={`${homeTotals.length} ${homeName} games + ${awayTotals.length} ${awayName} games`}>
          {sample} games
        </span>
      </div>
      {/* Wide on a phone: the card clips, so the table needs its own scroller. */}
      <div className="overflow-x-auto">
      <table className="w-full">
        <thead>
          <tr className="border-b border-border text-muted-foreground text-[10px] uppercase tracking-wider">
            {/* NINE COLUMNS DOWN TO SEVEN. Home count, Away count and a progress bar all
                said the same thing three ways; the last four games from each side say it
                better and in less room. Model folds under Fair, being the same fact as a
                percentage. */}
            <th className="text-left font-medium px-3 py-2">Line</th>
            <th className="text-left font-medium px-3 py-2 w-full"
              title="The last four match totals for each side, newest first. Green cleared this line, red did not.">
              Recent — {homeName} / {awayName}
            </th>
            <th className="text-right font-medium px-3 py-2" title="Across both sides' recent games">Landed</th>
            <th className="text-right font-medium px-3 py-2"
              title="The price the model's probability is worth — no margin, no juice — with that probability beneath">Fair</th>
            <th className="text-right font-medium px-3 py-2"
              title="What you can actually get. Type it in and the gap and EV fill themselves">Your price</th>
            <th className="text-right font-medium px-3 py-2"
              title="Your price minus the fair price. Positive means you are being paid over the odds">Gap</th>
            <th className="text-right font-medium px-3 py-2"
              title="The gap as a share of your stake, over the long run">EV</th>
            <th className="sticky right-0 bg-card px-2 py-2" />
          </tr>
        </thead>
        <tbody className="font-mono-data text-sm">
          {rows.map((m) => {
            const h = hits(homeTotals, m.plus);
            const a = hits(awayTotals, m.plus);
            const pct = sample ? Math.round(((h + a) / sample) * 100) : null;
            const c = band(pct ?? 0);
            const t = m.tier ? tierMeta[m.tier] : null;
            // The gap is only meaningful once BOTH prices exist. A "gap" computed
            // against a blank input would read as the model calling every line value.
            const gap = (m.book_odds && m.fair_odds) ? m.book_odds - m.fair_odds : null;
            const backingThis = backing === m.key;
            return (
              <Fragment key={m.key}>
              <tr data-testid={`total-landed-${m.plus}`}
                className={`transition-colors ${backingThis ? "" : "border-b border-border/50"} ${flash?.[m.key] ? "flash-green" : ""}`}>
                <td className="px-3 py-2 whitespace-nowrap">
                  <span className={`text-xs px-1.5 py-0.5 rounded border ${c.chip} ${c.text}`}>{m.plus}+</span>
                </td>
                <td className="px-3 py-2 w-full">
                  <span className="flex items-center gap-3 flex-wrap">
                    <Chips games={homeTotals} plus={m.plus} label="H" title={homeName} />
                    <Chips games={awayTotals} plus={m.plus} label="A" title={awayName} />
                  </span>
                </td>
                <td className="px-3 py-2 text-right whitespace-nowrap">
                  {pct == null ? <span className="text-muted-foreground text-xs">—</span> : (
                    <span className={c.text}>
                      <span className="font-semibold">{h + a}/{sample}</span>
                      <span className="ml-1 text-[10px]">{pct}%</span>
                    </span>
                  )}
                </td>
                <td className="px-3 py-2 text-right text-foreground leading-tight">
                  {modelNum(m.fair_odds, (v) => v.toFixed(2), blurred)}
                  <span className="block text-[10px] text-muted-foreground font-sans">
                    {m.prob != null ? `${Math.round(m.prob)}%` : ""}
                  </span>
                </td>
                <td className="px-3 py-2 text-right">
                  {canPrice ? (
                    <input
                      data-testid={`odds-input-${m.key}`}
                      inputMode="decimal"
                      value={odds?.[m.key] || ""}
                      onChange={(e) => setOdds({ ...odds, [m.key]: e.target.value })}
                      onBlur={() => odds?.[m.key] && submitOdds(odds)}
                      onKeyDown={(e) => e.key === "Enter" && submitOdds(odds)}
                      placeholder="—"
                      className="w-16 bg-black border border-border rounded px-1.5 py-1 text-right text-xs focus:outline-none focus:ring-2 focus:ring-primary focus:border-transparent"
                    />
                  ) : (
                          <>
                            {modelNum(m.book_odds, (v) => v.toFixed(2), blurred)}
                            {/* WHO QUOTED IT, which this column never said. A price with
                                no source cannot be checked, and an edge against a book
                                you have no account with is not an edge you can take.
                                `typed` is the other half: a number somebody entered here
                                has no bookmaker attached on purpose, and that must not
                                read as a missing name — only one of the two is worth
                                chasing a better price on. */}
                            {m.book_name && (
                              <span className="block text-[9px] text-muted-foreground font-sans leading-none mt-0.5">
                                {m.book_name}
                              </span>
                            )}
                            {!m.book_name && m.typed && (
                              <span className="block text-[9px] text-muted-foreground/70 font-sans leading-none mt-0.5"
                                    title="You entered this price — the feed did not quote this market">
                                yours
                              </span>
                            )}
                            {/* A LONGER PRICE ON THE FEED. A typed price never ages, so
                                without this it suppresses a better quote indefinitely
                                and nothing says so. The EV on this row stays computed
                                against the price you have — this reports, it does not
                                reprice. */}
                            {m.feed_price && (
                              <span className="block text-[9px] text-tone-strong-fg font-sans leading-none mt-0.5"
                                    title="The feed is quoting more than the price on this row">
                                feed {m.feed_price.toFixed(2)}
                              </span>
                            )}
                            {/* WHICH WAY THIS PRICE HAS MOVED SINCE THE MARKET OPENED.
                                This page reads one fixture, so its price document comes
                                back unsliced and the whole drift is available — the value
                                board can only ask "since it was last fetched", and says
                                why in its own query. `dense` is false here, so a price
                                that was checked and HELD says so: before a bet, "we
                                looked and it has not moved" is worth a line. A market
                                with no earlier price still prints nothing at all. */}
                            {showDrift(m.drift, false) && (
                              <span data-testid={`market-drift-${m.key}`}
                                    data-direction={driftState(m.drift)}
                                    title={driftMeaning(m.drift)}
                                    className={`block text-[9px] font-sans leading-none mt-0.5 ${driftClass(m.drift)}`}>
                                {driftArrow(m.drift)} {driftText(m.drift)}
                              </span>
                            )}
                          </>
                        )}
                </td>
                <td className={`px-3 py-2 text-right text-xs ${
                  gap == null ? "text-muted-foreground"
                    : gap > 0 ? "text-emerald-400" : "text-red-400"}`}
                  title={gap == null ? "Type a price to see the gap"
                    : `Model ${m.fair_odds?.toFixed(2)} · yours ${m.book_odds?.toFixed(2)}`}>
                  {gap == null ? "—" : `${gap > 0 ? "+" : ""}${gap.toFixed(2)}`}
                </td>
                <td className={`px-3 py-2 text-right font-semibold ${t ? t.text : "text-muted-foreground"}`}>
                  {modelNum(m.ev, (v) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`, blurred)}
                </td>
                {/* The totals table could be priced but never backed — the button existed
                    only on the team tables, so the market at the top of the page was the
                    one market you could not put on the board. */}
                <td className="sticky right-0 bg-card px-2 py-2 text-right">
                  <BackButton market={m} open={backingThis}
                    onToggle={() => onBacking(backingThis ? null : m.key)} />
                </td>
              </tr>
              {backingThis && (
                <tr className="border-b border-border/50 bg-secondary/40">
                  <td colSpan={8} className="p-0">
                    <div className={PANEL_CELL}>
                      <BackPanel fixtureId={fixtureId} market={m} onDone={() => onBacking(null)} />
                    </div>
                  </td>
                </tr>
              )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
      </div>
      <BandKey note="Landed in = how often both teams' recent games cleared this total. Colour follows that, not the model." />
      <div className="px-3 py-2 text-[10px] text-muted-foreground leading-relaxed border-t border-border space-y-1">
        <p>
          <span className="text-foreground">Reading a row:</span> the model prices the line
          at <span className="text-foreground">Fair</span>. Type what the shop is
          offering into <span className="text-foreground">Your price</span> and the gap
          and EV fill in. +5% EV means that for every £10 staked, the model reckons you
          are getting £10.50 of value — over one bet that is nothing, over a season it is
          the whole game.
        </p>
        <p>
          <span className="text-foreground">One more assumption than a team line.</span>{" "}
          A team total needs that side to keep doing what it has been doing. A match total
          needs both of them to, and the opponent is a second way to be wrong that the
          price does not pay you extra for. Where a team line and this one point at the
          same game, the team line is usually the cleaner bet.
        </p>
        <p>
          <span className="text-foreground">Check it against Landed.</span> The model
          prices totals off a Poisson fitted to both sides' corner rates, which assumes
          less variation between games than corners really show — so it can be short on
          the extreme lines at either end. Where the model and the hit rate disagree
          sharply, trust neither and look at the fixture.
        </p>
        <p>
          Landed counts both sides' recent games equally and takes no account of who they
          played. It is a form guide, not a forecast.
        </p>
      </div>
    </div>
  );
}

const GoalChip = ({ label, strong }) => (
  <span
    className={`text-[10px] px-2 py-0.5 rounded border font-mono-data ${
      strong ? "bg-emerald-500/15 text-emerald-400 border-emerald-500/30" : "bg-secondary text-muted-foreground border-border"
    }`}
  >
    {label}
  </span>
);

const Metric = ({ label, value, accent }) => (
  <div className="flex flex-col items-center justify-center px-3 py-2 bg-secondary rounded-md min-w-[64px]">
    <span className="text-[10px] text-muted-foreground uppercase tracking-wider mb-1">{label}</span>
    <span className={`font-mono-data text-base font-semibold ${accent ? "text-primary" : "text-foreground"}`}>{value}</span>
  </div>
);

function TeamBreakdown({ team, title, highlight, embedded = false, fixture, leagueName,
                        window: sharedWindow, onWindow, line: cardLine }) {
  const [split, setSplit] = useState(highlight);
  const recentAll = team.recent || [];
  const filtered = recentAll.filter((m) => split === "overall" || (split === "home" ? m.home : !m.home));
  // ONLY THE WINDOWS THIS SPLIT CAN HONESTLY OFFER. "Last 20" over fourteen games is a tab
  // that lies, and history is capped at 20 — so on a venue split, which holds at most half
  // of it, the longer windows simply are not there.
  // THE WINDOW COMES FROM THE CARD, not from a second control in here. The scroller in the
  // header governs the ladder and this chart together — they are the same games counted two
  // ways, and two controls would let the card disagree with itself about which ten it meant.
  // Clamped to what this split actually holds: a venue split holds at most half the history,
  // so a window of 10 chosen on the ladder can only offer 4 here.
  const activeCount = clampWindow(sharedWindow, filtered.length);
  const games = filtered.slice(0, activeCount);
  const fmtDate = (d) => new Date(d).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const resultTone = (m) =>
    m.gf > m.ga ? "text-emerald-400" : m.gf < m.ga ? "text-red-400" : "text-zinc-400";
  // EMBEDDED MEANS "the card already exists and already names this team". Merged under the
  // price ladder there is no second card and no second title — the wrapper and the heading
  // would be a box inside a box with the team's name on both.
  const Wrap = embedded ? Fragment : "div";
  const wrapProps = embedded ? {} : { className: "bg-card border border-border rounded-lg overflow-hidden" };
  return (
    <Wrap {...wrapProps}>
      <div className={`px-4 py-3 flex items-center gap-3 ${embedded ? "border-t" : "border-b"} border-border`}>
        {embedded
          ? <span className="text-[10px] uppercase tracking-wider text-muted-foreground
                             whitespace-nowrap" data-testid={`bd-count-${highlight}`}>
              Last <span className="font-mono-data text-foreground">{activeCount}</span>
            </span>
          : <h3 className="font-head font-semibold text-sm flex-1">{title}</h3>}
        {/* THE SCROLLER LIVES HERE, NOT IN THE CARD HEADER. It was at the top of the card,
            which on a phone is a screen and a half above the chart it governs — so the chart
            read as "Last 5" with no control anywhere near it, and the only way to find the
            toggle was to scroll back up past the whole price ladder. One control, beside the
            games it changes.

            A slider rather than tabs because the useful question is how the claim MOVES as
            the window shortens: a run that survives down to the last three is a different
            thing from one that only exists over ten. */}
        {embedded && onWindow && filtered.length > MIN_WINDOW && (
          <input
            type="range" min={MIN_WINDOW} max={filtered.length} step={1} value={activeCount}
            data-testid={`window-${highlight}`}
            aria-label={`How many recent games to show — currently ${activeCount}`}
            onChange={(e) => onWindow(Number(e.target.value))}
            className="w-20 accent-primary cursor-pointer"
          />
        )}
        <span className="flex-1" />
        <span
          data-testid={`bd-samples-${highlight}`}
          className={`text-[10px] px-2 py-0.5 rounded border font-mono-data ${team.real_samples >= 5 ? "bg-emerald-500/15 text-emerald-400 border-emerald-500/30" : "bg-amber-500/15 text-amber-400 border-amber-500/30"}`}
          title="Number of real matches with corner data backing these figures"
        >
          {team.real_samples || 0} real{team.real_samples < 5 ? " · est." : ""}
        </span>
        <Tabs value={split} onValueChange={setSplit}>
          <TabsList className="bg-secondary h-8">
            {["home", "away", "overall"].map((s) => (
              <TabsTrigger key={s} value={s} data-testid={`bd-split-${highlight}-${s}`} className="text-xs px-2 h-6 capitalize">{s}</TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
      </div>
      {/* THE LAST 3/5/10/SEASON AVERAGES TABLE IS GONE, and nothing replaced it because
          the graph below already answers the question it was asked. Four rows of three
          averages each is twelve numbers to hold in your head to work out whether a side
          reliably clears a line — which is exactly the reading the consistency chart does
          for you, over the window you pick. The averages themselves were also the weaker
          half: a mean of 5.4 is true of a side going 5,5,6,5,6 and of one going
          1,2,9,6,9, and the table could not tell you which you had. */}

      {/* THE DETAIL FOLDS AND THE LADDER DOES NOT, which is where most of this page's
          length was. Each team block measured ~1,800px and only ~410px of it was the
          ladder a reader came for; the rest -- shots, possession, formation, what
          separated them, and the game-by-game table -- is the evidence behind it, which
          is worth having and is not worth scrolling past every time. */}
      {/* ONE id, TWO instances. Each side opens on its own within a page -- the state is
          per-component -- but both write the same remembered preference, so opening either
          one means BOTH start open next time. That is the wanted behaviour: a reader who
          wants the evidence wants it for whichever side they look at next. The testId is
          per-side because two elements cannot carry the same data-testid. */}
      <FoldSection id="team-detail" testId={`fold-team-detail-${highlight}`}
        title="Behind the ladder"
        summary="Shots, possession, shape, and the game-by-game record this is built from.">
      <ShotBlock feats={team.features?.[split]} intent={team.intent?.[split]}
        highlight={highlight} split={split} />

      <PossessionBlock data={team.possession?.[split]} highlight={highlight} split={split} />

      {/* NOT VENUE-SPLIT, unlike everything around it. A side plays four or five shapes a
          season; cutting those by home and away as well leaves buckets of two, and a
          two-game corner average printed beside a twelve-game one is the error the whole
          panel is built to avoid. The record is the record. */}
      <FormationBlock data={team.formations} highlight={highlight} teamName={title} />

      {/* WHAT HELD IN EVERY ONE OF THOSE GAMES, before the table they would have to work
          it out from. Everything here is already in the rows below — which is exactly the
          problem: judging whether a side reliably clears 5 means reading a column
          downwards and comparing five numbers to 5 by eye, and by eye is where the
          miscount comes from. Reads the same split and window the reader already chose. */}
      {/* THE CHART MOVED UP, under the forecast where the question it answers is asked.
          What stays here is the detail it cannot carry: which games, against whom, and what
          separated the ones that landed from the ones that did not. */}
      <WhyItHit games={games} line={cardLine} highlight={highlight} />
      {/* THE GOAL CHIPS ARE GONE, and so is the goal-profile panel that followed the table.
          Four goals summaries and a fifth panel, on a card about CORNERS — and the table
          below prints every score they were computed from. A reader hunting the corner
          numbers had to scroll past all of it. */}
      <div className="overflow-x-auto">
      <table className="w-full">
        <thead>
          <tr className="border-b border-border text-muted-foreground text-[10px] uppercase tracking-wider">
            <th className="text-left font-medium px-2 py-1.5 sm:px-4">Date</th>
            <th className="text-left font-medium px-2 py-1.5 sm:px-4">Opponent</th>
            <th className="text-center font-medium px-2 py-1.5">V</th>
            <th className="text-right font-medium px-2 py-1.5 sm:px-4" title="Corners won">Won</th>
            <th className="text-right font-medium px-2 py-1.5 sm:px-4" title="Corners conceded">Conc</th>
            <th className="text-right font-medium px-2 py-1.5 sm:px-4">Total</th>
            <th className="text-center font-medium px-2 py-1.5" title="Final score (goals for-against)">Score</th>
            <th className="text-center font-medium px-2 py-1.5 hidden sm:table-cell" title="Scored a first-half goal">FHG</th>
            <th className="text-center font-medium px-2 py-1.5 hidden sm:table-cell"
              title="Shots taken by this team vs shots faced. A high corner count against a side that concedes a lot of shots is a different signal from one earned against a solid defence.">Shots F–A</th>
            <th className="text-center font-medium px-2 py-1.5 hidden sm:table-cell"
              title="Shots on target, taken vs faced. Reported for only about half of fixtures, so a dash here means the provider didn't cover it — not that nothing was on target.">SoT F–A</th>
          </tr>
        </thead>
        <tbody className="font-mono-data text-sm" data-testid={`bd-recent-${highlight}`}>
          {games.length === 0 ? (
            <tr><td colSpan={10} className="px-4 py-4 text-center text-muted-foreground text-xs">No real games on this split</td></tr>
          ) : games.map((m, i) => (
            <tr key={i} className="border-b border-border/50 hover:bg-white/5 transition-colors duration-150">
              <td className="px-2 py-1.5 sm:px-4 text-muted-foreground text-xs whitespace-nowrap">{fmtDate(m.date)}</td>
              <td className="px-2 py-1.5 sm:px-4 text-foreground font-sans text-xs whitespace-nowrap truncate max-w-[88px] sm:max-w-[140px]">{m.opponent}</td>
              <td className="px-2 py-1.5 text-center">
                <span className={`text-[9px] px-1 py-0.5 rounded ${m.home ? "bg-primary/15 text-primary" : "bg-zinc-500/15 text-zinc-400"}`}>{m.home ? "H" : "A"}</span>
              </td>
              <td className="px-2 py-1.5 sm:px-4 text-right text-emerald-400 font-semibold">{m.won}</td>
              <td className="px-2 py-1.5 sm:px-4 text-right text-red-400">{m.conceded}</td>
              <td className="px-2 py-1.5 sm:px-4 text-right text-foreground">{m.total}</td>
              <td className={`px-2 py-1.5 text-center text-xs font-semibold ${m.gf != null ? resultTone(m) : "text-muted-foreground"}`}
                title={scorerNote(m)}>
                {m.gf != null ? `${m.gf}-${m.ga}` : "—"}
                {m.minutes_trailing > 0 && (
                  <span className="ml-1 text-[9px] text-amber-400 font-normal"
                    title={`Spent ${m.minutes_trailing} minutes behind`}>{m.minutes_trailing}'</span>
                )}
              </td>
              <td className="px-2 py-1.5 text-center text-xs hidden sm:table-cell">
                {m.fh == null ? <span className="text-muted-foreground">—</span>
                  : m.fh ? <span className="text-emerald-400">✓</span>
                  : <span className="text-zinc-600">·</span>}
              </td>
              <td className="px-2 py-1.5 text-center text-xs hidden sm:table-cell">
                {m.shots_for == null && m.shots_against == null ? (
                  <span className="text-muted-foreground">—</span>
                ) : (
                  <span title={m.blocked_shots_for != null
                    ? `${m.blocked_shots_for} blocked`
                    : "blocked-shot detail not reported for this fixture"}>
                    <span className="text-foreground">{m.shots_for ?? "?"}</span>
                    <span className="text-muted-foreground">–</span>
                    <span className="text-muted-foreground">{m.shots_against ?? "?"}</span>
                  </span>
                )}
              </td>
              <td className="px-2 py-1.5 text-center text-xs hidden sm:table-cell">
                {m.shots_on_target_for == null && m.shots_on_target_against == null ? (
                  <span className="text-muted-foreground" title="not reported for this fixture">—</span>
                ) : (
                  <span>
                    <span className="text-foreground">{m.shots_on_target_for ?? "?"}</span>
                    <span className="text-muted-foreground">–</span>
                    <span className="text-muted-foreground">{m.shots_on_target_against ?? "?"}</span>
                  </span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      </FoldSection>
    </Wrap>
  );
}

// THE MISMATCH — a side that keeps winning corners against one that keeps shipping them.
//
// WHY IT IS A SECTION AND NOT A LINE ON THE STREAK PANEL. The two boards each tell half:
// team-corner streaks say who wins them, conceded streaks say who ships them. Pairing them
// by hand means holding one board in your head while scrolling the other, and the answer
// only matters when the two sides are actually playing each other — which is here.
//
// ONE SHARED LINE, NOT TWO BEST ONES. "Arsenal won 5+ in 5 of 5 · Brighton conceded 5+ in 4
// of 5" is one claim about one number. Quoting each side at its own best line would read
// stronger and mean less, because the halves would stop being about the same bet.
//
// AND IT IS A WAY TO FIND A SPOT, NOT A PRICE. measure_chase_board replayed the conceded
// ordering against a floor measured on data with no edge in it, and it did not rank. So the
// panel describes and the caveat is on it, same as every other run on this site.
//
// THE WINDOW IS FIXED AT FIVE rather than following the team panels below. This is a
// headline claim meant to be read once and shared, and a claim whose meaning changes with a
// toggle somewhere else on the page is not one — the share image would also have to name
// which window it was built from, every time.
const MISMATCH_WINDOW = 5;

function Mismatch({ home, away, fixture, leagueName }) {
  const rows = mismatches((home?.recent || []).slice(0, MISMATCH_WINDOW),
                          (away?.recent || []).slice(0, MISMATCH_WINDOW),
                          fixture?.home_name || "", fixture?.away_name || "");
  if (!hasMismatch(rows)) return null;
  const best = rows[0];

  return (
    <section className="bg-card border border-border rounded-lg overflow-hidden"
             data-testid="mismatch">
      <div className="px-4 py-3 border-b border-border flex items-center gap-2 flex-wrap">
        <Swords className="h-4 w-4 text-primary" />
        <h3 className="font-head font-semibold text-sm">The mismatch</h3>
        <span className="font-sans font-normal text-xs text-muted-foreground"
              data-testid="mismatch-headline">
          — {mismatchHeadline(best)}
        </span>
        {/* SHAREABLE, because this is the one claim on the page worth posting: it is made
            of facts anyone can check and it gives away no price. */}
        <div className="ml-auto flex items-center gap-2">
          <StoryButton
            days={[{ key: `mismatch-${fixture?.fixture_id}` }]}
            testId="mismatch-story"
            label="Image"
            title="A picture of this mismatch for Telegram — the record, no price"
            render={(canvas) => renderMismatchStory(canvas, {
              mismatch: best, fixture, leagueName, kickoff: kickoffLabel(fixture?.date),
            })}
          />
          <ShareButtons
            buildX={mismatchShare({ mismatch: best, fixture, leagueName })}
            xRows={2}
            text={mismatchShare({ mismatch: best, fixture, leagueName })(2)}
          />
        </div>
      </div>

      <div className="px-4 pt-4 pb-3 space-y-3">
        {rows.map((m) => (
          <div key={`${m.attacker}-${m.line}`} data-testid="mismatch-row"
               className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <MismatchHalf kicker="WINS THEM" name={m.attacker} line={m.line}
                          hits={m.attack} values={m.attackValues} tone="for" />
            <MismatchHalf kicker="SHIPS THEM" name={m.defender} line={m.line}
                          hits={m.defence} values={m.defenceValues} tone="against" />
          </div>
        ))}
        <p className="text-[11px] text-muted-foreground">
          Both records over their last {MISMATCH_WINDOW} games. What already happened, not a
          forecast — the ordering was measured against a null and does not rank.
        </p>
      </div>
    </section>
  );
}

const MISMATCH_TONE = {
  for: { text: "text-emerald-400", bar: "bg-emerald-500", border: "border-emerald-500/40" },
  against: { text: "text-red-400", bar: "bg-red-500", border: "border-red-500/40" },
};

function MismatchHalf({ kicker, name, line, hits, values, tone }) {
  const t = MISMATCH_TONE[tone];
  const peak = Math.max(...values, 1);
  return (
    <div className={`rounded border ${t.border} bg-secondary/30 px-3 py-2.5`}>
      <p className={`text-[10px] uppercase tracking-wider ${t.text}`}>{kicker}</p>
      <p className="text-sm font-medium mt-0.5 truncate">{name}</p>
      <p className="mt-1 flex items-baseline gap-2">
        <span className={`font-mono-data text-2xl font-bold ${t.text}`}>
          {hits.hits}/{hits.n}
        </span>
        <span className="text-xs text-muted-foreground">
          games at <span className="text-foreground font-medium">{line}+</span>
        </span>
      </p>
      {/* The same bars as the chart below, at a glance size. Oldest on the left. */}
      <div className="mt-2 flex items-end gap-[3px] h-8">
        {values.slice().reverse().map((v, i) => (
          <span key={i} title={`${v}`}
            className="flex-1 min-w-0 flex flex-col justify-end h-full">
            <span className={`w-full rounded-t ${v >= line ? t.bar : "bg-slate-600/70"}`}
                  style={{ height: `${Math.max(8, (v / peak) * 100)}%` }} />
          </span>
        ))}
      </div>
      <div className="flex gap-[3px] mt-1">
        {values.slice().reverse().map((v, i) => (
          <span key={i}
            className="flex-1 min-w-0 text-center font-mono-data text-[9px] text-muted-foreground">
            {v}
          </span>
        ))}
      </div>
    </div>
  );
}

// WHAT HOLDS UP OVER THE GAMES SHOWN — drawn in the same language as the probability
// chart at the top of the page, on purpose. One vertical bar per column, brand cyan for
// the ones inside the claim and slate for the ones outside, a line picker underneath, and
// the split named in words. A reader who has understood one of the two charts has
// understood both, and the page stops looking like two products bolted together.
//
// AND IT IS THE OPPOSITE CONTENT, WHICH IS WHY THE HEADING SAYS SO. The chart above draws
// the MODEL'S distribution — one bar per possible corner count, a forecast. This draws the
// GAMES THAT HAPPENED — one bar per match, a record. Identical styling over opposite
// meanings is only safe while each one says which it is, so the caption under the headline
// is load-bearing rather than decoration.
//
// THE PICKER OPENS ON THE FLOOR, so the chart opens fully lit and the first thing a reader
// sees is the claim that holds rather than one they have to go hunting for. The floor is
// the headline and not the average: a mean of 5.4 is true of a side going 5,5,6,5,6 and of
// one going 1,2,9,6,9, and only the first is worth a line at 5.
//
// THE BIG NUMBER IS A FRACTION, NOT A PERCENTAGE. "100%" off five games is the overclaim
// this whole page is careful not to make; "5/5" carries its own sample size.
// THE RECORD, DIRECTLY UNDER THE FORECAST.
//
// The chart above says how likely the model thinks it is. This says how often it has actually
// happened. Those are the two halves of the same question and they were a full page apart —
// the forecast at the top, the record buried inside a team card below the price ladder — so
// answering "is 57% believable" meant scrolling past everything and holding a number in your
// head on the way down.
//
// ONE SECTION WITH A SIDE SWITCHER, mirroring the tabs on the chart above it, rather than two
// charts side by side. Two would be the same mistake again: a reader compares one thing at a
// time, and a phone shows one at a time whatever the markup says.
//
// THE DETAIL STAYS BELOW. Which games, against whom, with what shots — that is the next
// question, not this one, and the team cards further down still answer it.
// WHY THE GAMES THAT LANDED LANDED, AND WHY THE OTHERS DID NOT.
//
// The chart under the forecast says eight of ten reached the line. It cannot say what was
// different about the other two, and that is the next question a reader has: was the miss a
// quiet afternoon with no shots, or a game they led from the tenth minute and never had to
// chase?
//
// A COMPARISON, NOT A CORRELATION. An r over eight games is a number with a confident face
// and almost no information. "Their 6+ games averaged 20 shots against 11.5 in the others" is
// the same fact, carries its own sample size, and cannot be mistaken for a model output.
function WhyItHit({ games, line, highlight }) {
  const rows = whyItHit(games, line);
  if (!rows.length) return null;
  return (
    <div className="px-4 pt-3 pb-4 border-t border-border"
         data-testid={`why-hit-${highlight}`}>
      <p className="text-[10px] uppercase tracking-wider text-muted-foreground mb-2">
        What separated them
      </p>
      <ul className="space-y-2">
        {rows.map((r) => (
          <li key={r.key} className="rounded border border-border/70 bg-secondary/30 px-2.5 py-2"
              data-testid={`why-${r.key}`}>
            <p className="text-xs font-medium">{r.title}</p>
            <p className="text-[11px] text-muted-foreground mt-0.5 leading-relaxed">
              {r.detail}
            </p>
          </li>
        ))}
      </ul>
      {/* Said once: these describe what happened and were measured not to rank. */}
      <p className="text-[11px] text-muted-foreground mt-2.5">
        What was different about those games — not a reason to expect the next one.
      </p>
    </div>
  );
}

/**
 * The shot matchup: what one side takes against what the other allows.
 *
 * WHY IT IS ITS OWN PANEL. Both numbers were already on the page after the shot block
 * started drawing conceded, but they were on two different cards — so reading the matchup
 * meant scrolling between them and holding four figures in your head. "A side that has
 * shot 20+ times a game for four on the trot" is only a bet when you know what the
 * opponent allows, and that comparison should not be homework.
 *
 * NO EXPECTED NUMBER, deliberately. Averaging the two columns would be a new figure with
 * nothing behind it, and the model does not price shots that way. Two measured averages,
 * side by side.
 *
 * The pairing itself lives in lib/shotMatchup.js, because a figure labelled with one
 * team's name while belonging to the other looks exactly like a figure that is right.
 */
function ShotMatchup({ fixture, homeTeam, awayTeam }) {
  const [overall, setOverall] = useState(false);
  const blocks = fixtureMatchup({
    home: homeTeam, away: awayTeam,
    homeName: fixture.home_name, awayName: fixture.away_name, overall,
  });
  if (!hasMatchup(blocks)) return null;
  const venueLabel = overall ? "overall" : "at the venue";

  return (
    <section className="bg-card border border-border rounded-lg overflow-hidden"
             data-testid="shot-matchup">
      <div className="px-4 py-3 border-b border-border flex items-center gap-2 flex-wrap">
        <Swords className="h-4 w-4 text-primary" />
        <h3 className="font-head font-semibold text-sm">Shot matchup</h3>
        <span className="text-[11px] text-muted-foreground">what one takes · what the other allows</span>
        <div className="ml-auto flex rounded-md bg-secondary p-0.5">
          {[[false, "Venue"], [true, "Overall"]].map(([v, label]) => (
            <button key={String(v)} data-testid={`sm-split-${v ? "overall" : "venue"}`}
              onClick={() => setOverall(v)}
              className={`text-[11px] px-2 py-1 rounded transition-colors ${
                overall === v ? "bg-primary text-primary-foreground font-medium"
                              : "text-muted-foreground"}`}>
              {label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 divide-y lg:divide-y-0 lg:divide-x divide-border">
        {blocks.map((b) => (
          <div key={b.side} className="px-4 py-3" data-testid={`sm-${b.side}`}>
            <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-2.5">
              <span className="text-foreground font-semibold">{b.team}</span> attacking
              {" · "}{b.opponent} defending {venueLabel}
            </div>
            <div className="space-y-2">
              {b.rows.map((r) => (
                <div key={r.key} className="flex items-center gap-2">
                  <span className="text-xs text-muted-foreground w-[74px] shrink-0">{r.label}</span>
                  <span className="font-mono-data text-base font-semibold text-foreground w-[52px] text-right">
                    {r.takes != null ? r.takes.toFixed(1) : "—"}
                  </span>
                  <span className="text-[10px] text-muted-foreground">taken</span>
                  <span className="text-muted-foreground text-xs px-1">vs</span>
                  <span className="font-mono-data text-base font-semibold text-foreground w-[52px] text-right">
                    {r.allows != null ? r.allows.toFixed(1) : "—"}
                  </span>
                  <span className="text-[10px] text-muted-foreground">allowed</span>
                  {/* AN AVERAGE OVER THREE GAMES IS NOT THE SAME EVIDENCE as one over
                      twelve, and a pairing hides that twice over — once per side. */}
                  {r.paired && r.thin && (
                    <span className="ml-auto text-[10px] text-amber-400 font-mono-data"
                          title={`Covered in ${r.takesCover} and ${r.allowsCover} games`}>
                      {Math.min(r.takesCover, r.allowsCover)}g
                    </span>
                  )}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
      <div className="px-4 py-2 border-t border-border text-[10px] text-muted-foreground">
        Averages from the games that carried the stat. No expected figure is computed —
        these are two measured numbers, not a forecast.
      </div>
    </section>
  );
}

function RecordUnderForecast({ fixture, model, homeTeam, awayTeam, leagueName }) {
  const sides = [
    ["home", fixture.home_name, homeTeam],
    ["away", fixture.away_name, awayTeam],
  ];
  const [side, setSide] = useState("home");
  const [window, setWindow] = useState(null);
  // VENUE IS STILL THE DEFAULT, AND OVERALL IS NOW REACHABLE. The venue is what the ladder
  // prices and what the reader is being asked about, so it stays the thing the panel opens
  // on. But it was the ONLY thing: this filtered to the venue with no way out, and a venue
  // split holds at most half a short history. Six league games in August is three here,
  // and the panel could not be made to show the other three however the slider was dragged
  // — the question "how often has it happened" simply had no answer over the whole run.
  const [overall, setOverall] = useState(false);
  const active = sides.find(([k]) => k === side) || sides[0];
  const [key, name, team] = active;

  const pool = (team?.recent || []).filter((m) => overall || m.home === (key === "home"));
  const count = clampWindow(window, pool.length);
  const games = pool.slice(0, count);
  if (!games.length) return null;
  // SAID IN THE LABEL, not left to be inferred from a toggle elsewhere on the row. The
  // chart looks identical either way, and a run of 8 over both venues is a different claim
  // from 8 at home — this is the only thing on screen that distinguishes them.
  const windowLabel = overall
    ? `last ${count} games (home and away)`
    : `last ${count} ${key} games`;

  return (
    <section className="bg-card border border-border rounded-lg overflow-hidden"
             data-testid="record-under-forecast">
      <div className="px-4 py-3 border-b border-border flex items-center gap-2 flex-wrap">
        <BarChart3 className="h-4 w-4 text-primary" />
        <h3 className="font-head font-semibold text-sm">How often has it happened?</h3>
        <div className="ml-auto flex items-center gap-2">
          {pool.length > MIN_WINDOW && (
            <input
              type="range" min={MIN_WINDOW} max={pool.length} step={1} value={count}
              data-testid="ruf-window"
              aria-label={`How many recent games to show — currently ${count}`}
              onChange={(e) => setWindow(Number(e.target.value))}
              className="w-20 accent-primary cursor-pointer"
            />
          )}
          {/* The venue it is playing, or everything. Two states rather than three: which
              venue is already decided by which side is selected, so a home/away/overall
              control here would offer "away" on the home team and mean the away team's
              games, which is a different panel. */}
          <div className="flex rounded-md bg-secondary p-0.5">
            {[[false, key === "home" ? "At home" : "Away"], [true, "Overall"]].map(([v, label]) => (
              <button key={String(v)} data-testid={`ruf-split-${v ? "overall" : "venue"}`}
                onClick={() => setOverall(v)}
                className={`text-[11px] px-2 py-1 rounded transition-colors ${
                  overall === v ? "bg-primary text-primary-foreground font-medium"
                                : "text-muted-foreground"}`}>
                {label}
              </button>
            ))}
          </div>
          <div className="flex rounded-md bg-secondary p-0.5">
            {sides.map(([k, label]) => (
              <button key={k} data-testid={`ruf-side-${k}`} onClick={() => setSide(k)}
                className={`text-[11px] px-2 py-1 rounded transition-colors max-w-[92px] truncate ${
                  side === k ? "bg-primary text-primary-foreground font-medium"
                             : "text-muted-foreground"}`}>
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>
      <Consistency games={games} highlight={key} teamName={name}
                   split={overall ? "overall" : key} windowLabel={windowLabel}
                   fixture={fixture} leagueName={leagueName}
                   markets={model?.markets}
                   currentSeason={team?.current_season} />
    </section>
  );
}

function Consistency({ games, highlight, teamName, split, windowLabel, fixture, leagueName,
                       markets, currentSeason }) {
  const [subjectKey, setSubjectKey] = useState("won");
  const [line, setLine] = useState(null);
  const [hover, setHover] = useState(null);
  // WHICH SHAPE THE POST IS. Story is the default because that is where these actually get
  // posted; wide exists because X pillarboxes a portrait file — it plays as a narrow strip
  // with black columns either side and the fraction ends up a third of the size it was
  // drawn at. One control for both buttons: the still and the clip of the same record
  // should never come out in different shapes.
  const [wide, setWide] = useState(false);

  const rows = consistencyRows(games);
  // ONLY THE SUBJECTS THAT HAVE DATA GET A BUTTON. Shots are the case: the provider covers
  // them for roughly half of fixtures, so offering the tab unconditionally means tapping it
  // empties the chart — and because the component returns null on no bars, it would take
  // the whole panel with it. A subject nobody can chart should not be offered.
  const offered = CONSISTENCY_SUBJECTS.filter((s) => rows.some((r) => r.key === s.key));
  const subject = offered.find((s) => s.key === subjectKey) || offered[0];
  const values = subject ? valuesFor(games, subject.pick) : [];
  const bars = subject ? gameBars(games, subject.pick, currentSeason) : [];
  const lines = lineWindow(values);
  // A line held over from the previous subject is meaningless on this one — conceded and
  // match total run on different scales — so it falls back whenever it is off the window.
  const active = line != null && lines.includes(line) ? line : defaultLine(values);

  if (!subject || !bars.length || active == null) return null;

  const at = hitsAt(values, active);
  const peak = Math.max(...values, 1);
  // WHERE LAST SEASON STARTS. The pool mixes seasons on purpose — the sync tops up from the
  // previous one while the current is thin — and until this was carried nothing could tell a
  // game from six weeks ago from one last April. See consistency.js.
  const seasons = splitSeasons(games, currentSeason);
  const recentOnly = thisSeasonOnly(games, subject, active, currentSeason);
  const stale = seasonNote(games, currentSeason);
  // ONE DESCRIPTION OF THE PICTURE, used by both the still and the video, so the two cannot
  // show different games — the same arrangement renderFixtureStory uses.
  const storyArgs = {
    teamName: teamName || "",
    values: bars.map((b) => b.value),
    line: active,
    hits: at.hits,
    n: at.n,
    claim: subject.claim(active),
    windowLabel,
    venueLabel: split === "overall" ? "" : split === "home" ? "at home" : "away",
    opponentLabel: fixture
      ? `${fixture.home_name === teamName ? "vs" : "@"} ${
          fixture.home_name === teamName ? fixture.away_name : fixture.home_name}`
      : "",
    leagueId: fixture?.league_id || "",
    leagueName: leagueName || "",
    kickoff: kickoffLabel(fixture?.date),
    // THE PICTURE CARRIES THE CAVEAT TOO. An image saying 7/10 with two of them from
    // last April is exactly the overclaim this whole change exists to stop, and a
    // picture travels without the panel it was made from.
    staleNote: stale,
    prior: bars.map((b) => b.prior),
    // THE RICHER PER-GAME ROWS, for the wide card's tile strip. The story card draws bars
    // and needs only the values; the wide one names the opponent under each game, which is
    // the half of "9 from 10" that says anything about WHO.
    games: bars.map((b) => ({ value: b.value, opponent: b.opponent,
                              home: b.home, prior: b.prior })),
  };
  const shown = hover != null ? bars.find((b) => b.key === hover) : null;
  const everyGame = at.hits === at.n;
  // ONLY TWO SUBJECTS HAVE A MARKET OF THEIR OWN. "Corners won" is this side's, "Match
  // total" is the match's. "Conceded" would have to borrow the OTHER side's corners,
  // which is a different bet wearing this chart's record, and shots are not priced here.
  const atQuote = subject.key === "won" ? quoteAt(markets, highlight, active)
                : subject.key === "total" ? quoteAt(markets, "total", active)
                : null;

  return (
    <div className="px-4 pt-3 pb-4 border-t border-border" data-testid={`bd-consistency-${highlight}`}>
      <div className="flex items-center gap-2 flex-wrap mb-3">
        <BarChart3 className="h-4 w-4 text-primary" />
        <h4 className="font-head font-semibold text-sm">What holds up?</h4>
        {/* THE CHART AS A POST, still or animated — the same two buttons the probability
            chart at the top of the page offers, over the opposite content. Both render from
            the LINE AND WINDOW currently selected, so the picture is the chart the reader is
            looking at rather than a second opinion about it. */}
        {/* STORY OR WIDE, and the key below carries it so a shape change redraws rather
            than handing back the cached file from the other shape. */}
        <div className="flex rounded-md bg-secondary p-0.5" data-testid={`form-shape-${highlight}`}>
          {[[false, "Story"], [true, "Wide"]].map(([v, label]) => (
            <button key={String(v)} onClick={() => setWide(v)}
              data-testid={`form-shape-${highlight}-${v ? "wide" : "story"}`}
              title={v ? "16:9 for X — a portrait file gets pillarboxed there"
                       : "9:16 for an Instagram or WhatsApp story"}
              className={`text-[11px] px-2 py-1 rounded transition-colors ${
                wide === v ? "bg-primary text-primary-foreground font-medium"
                           : "text-muted-foreground"}`}>
              {label}
            </button>
          ))}
        </div>
        <StoryButton
          days={[{ key: `form-${highlight}-${active}-${bars.length}-${wide ? "wide" : "story"}` }]}
          testId={`form-story-${highlight}`}
          label="Image"
          title="A picture of this record for Telegram — no price on it"
          render={(canvas) => (wide ? renderFormWide : renderFormStory)(canvas, storyArgs)}
        />
        {canRecord() && (
          <StoryButton
            days={[{ key: `form-${highlight}-${active}-${bars.length}-${wide ? "wide" : "story"}` }]}
            testId={`form-video-${highlight}`}
            icon={Video}
            label="Video"
            title="A 5-second video — the bars draw in and the count climbs"
            makeFile={async (day) => {
              const canvas = document.createElement("canvas");
              const draw = wide ? renderFormWide : renderFormStory;
              const { blob, mime, type, ext } = await recordStoryVideo(canvas, (p) =>
                draw(canvas, { ...storyArgs, progress: p }));
              // `type`, not `mime`: a file typed "video/mp4;codecs=avc1…" is refused by the
              // Android share sheet. Same reason the fixture story does this.
              const container = extFor(mime);
              return new File([blob], `corner-model-${day.key}.${ext || container}`,
                              { type: type || `video/${container}` });
            }}
          />
        )}
        <div className="ml-auto flex rounded-md bg-secondary p-0.5">
          {offered.map((s) => (
            <button key={s.key} data-testid={`bd-cs-subject-${highlight}-${s.key}`}
              onClick={() => { setSubjectKey(s.key); setLine(null); }}
              className={`text-[11px] px-2 py-1 rounded transition-colors ${
                subjectKey === s.key ? "bg-primary text-primary-foreground font-medium"
                                     : "text-muted-foreground"}`}>
              {s.short}
            </button>
          ))}
        </div>
      </div>

      {/* The headline, in the same shape as the chart above: one big figure and the claim
          it belongs to spelled out underneath. */}
      <div className="flex items-end gap-3 flex-wrap mb-4">
        <div>
          <p className={`font-mono-data text-4xl font-bold leading-none ${
              everyGame ? "text-primary" : "text-foreground"}`}
            data-testid={`bd-cs-headline-${highlight}`}>
            {at.hits}/{at.n}
          </p>
          {/* THE CAPTION THAT KEEPS THE TWO CHARTS APART. "games" and past tense, against
              the "chance of" above it. */}
          <p className="text-xs text-muted-foreground mt-1.5">
            {everyGame ? "every game" : "of these games"} had{" "}
            <span className="text-foreground font-medium">{active}+ {subject.noun}</span>
          </p>
          {/* THE NUMBER THE READER ACTUALLY WANTS when the window crosses a summer. "7 of 10"
              and "5 of 7 this season" are different claims about different teams, and only
              one of them is about the side that runs out on Saturday. */}
          {recentOnly && (
            <p className="text-xs mt-1" data-testid={`bd-cs-season-${highlight}`}>
              <span className="font-mono-data text-primary font-medium">
                {recentOnly.hits}/{recentOnly.n}
              </span>
              <span className="text-muted-foreground"> this season only</span>
            </p>
          )}
        </div>
        <div className="ml-auto text-right">
          <p className="font-mono-data text-xl text-foreground leading-none">
            {Math.min(...values)}–{Math.max(...values)}
          </p>
          {/* The spread, because a floor and an average together still do not separate
              4,4,5,5 from 4,9,4,9 — and the second is not the same bet. */}
          <p className="text-[10px] text-muted-foreground mt-1">lowest to highest</p>
        </div>
      </div>

      {/* One bar per game, oldest on the left — the same direction as the distribution's
          ascending axis above. `role=img` with a spoken summary, because the bars are not
          readable by a screen reader and the table below is the long form. */}
      <div className="relative" role="img"
        aria-label={`${subject.label} in each of the last ${bars.length} games. ${at.hits} of ${at.n} reached ${active} or more.`}>
        {shown && (
          <div className="absolute -top-1 left-0 right-0 text-center pointer-events-none z-10">
            <span className="inline-block bg-secondary border border-border rounded px-2 py-1 text-[11px] font-mono-data">
              {shown.value} {shown.home ? "vs" : "@"} {shown.opponent}
            </span>
          </div>
        )}
        <div className="flex items-end gap-[3px] h-24" data-testid={`bd-cs-bars-${highlight}`}>
          {bars.map((b) => {
            const inClaim = b.value >= active;
            return (
              <button key={b.key} type="button" data-testid={`bd-cs-bar-${highlight}-${b.key}`}
                data-in-claim={inClaim ? "1" : "0"}
                onMouseEnter={() => setHover(b.key)} onMouseLeave={() => setHover(null)}
                onFocus={() => setHover(b.key)} onBlur={() => setHover(null)}
                // Tapping a game sets the line to what it produced — the same "tap a bar to
                // move the line" the chart above offers, and the quickest way to ask "how
                // many games matched this one?"
                onClick={() => lines.includes(b.value) && setLine(b.value)}
                title={`${b.value} ${subject.noun} ${b.home ? "vs" : "@"} ${b.opponent}`}
                aria-label={`${b.value} ${subject.noun} against ${b.opponent}`}
                className="flex-1 min-w-0 flex flex-col justify-end h-full group cursor-pointer">
                {/* A PRIOR-SEASON BAR IS HOLLOW, not a different colour. Colour already
                    means "inside the claim or outside it" on this chart, and a third hue
                    would make a stale hit look like a third category of result. An outline
                    keeps the claim readable and still says "this one is old". */}
                <span className={`w-full rounded-t transition-colors ${
                    b.prior ? `border-2 ${inClaim ? "border-primary" : "border-slate-500"} bg-transparent`
                    : inClaim ? "bg-primary group-hover:bg-primary/80"
                            : "bg-slate-600/70 group-hover:bg-slate-500"
                  } ${hover === b.key ? "ring-2 ring-foreground/40" : ""}`}
                  style={{ height: `${Math.max(4, (b.value / peak) * 100)}%` }} />
              </button>
            );
          })}
        </div>
        <div className="flex gap-[3px] mt-1.5">
          {bars.map((b) => (
            <span key={b.key}
              className="flex-1 min-w-0 text-center font-mono-data text-[9px] text-muted-foreground">
              {b.value}
            </span>
          ))}
        </div>
      </div>

      {/* The legend, in words. Both regions named — never colour on its own. */}
      <p className="text-[11px] text-muted-foreground mt-3 leading-relaxed">
        <span className="inline-block h-2 w-2 rounded-sm bg-primary align-middle mr-1" />
        <span className="text-foreground">{active} or more</span> ({at.hits} game{at.hits === 1 ? "" : "s"})
        <span className="mx-2 text-muted-foreground/40">·</span>
        <span className="inline-block h-2 w-2 rounded-sm bg-slate-600/70 align-middle mr-1" />
        under {active} ({at.n - at.hits}).
        {" "}Tap a bar to move the line.
      </p>

      {/* The line picker, same as the chart above — a row of labelled buttons is
          discoverable and a bar is not. */}
      <div className="flex flex-wrap gap-1 mt-2.5" data-testid={`bd-cs-lines-${highlight}`}>
        {lines.map((l) => (
          <button key={l} data-testid={`bd-cs-line-${highlight}-${l}`} onClick={() => setLine(l)}
            className={`font-mono-data text-[11px] px-2 py-1 rounded border transition-colors ${
              l === active ? "border-primary/60 bg-primary/15 text-primary"
                           : "border-border text-muted-foreground hover:text-foreground hover:border-foreground/30"}`}>
            {l}+
          </button>
        ))}
      </div>

      {/* BELOW THE BARS, AND STAGGERED BEHIND A TAP. `line` is null until the reader picks
          one -- `active` falls back to a default -- so the prices appear against a line
          somebody chose.

          ONLY TWO SUBJECTS CARRY A QUOTE. "Corners won" is this side's own market and
          "Match total" is the match's; "conceded" would have to be quoted as the OTHER
          side's corners, which is a different bet wearing this chart's record, and shots
          have no market at all. Those two show the record alone rather than a price that
          is not theirs. */}
      <AtThisLine
        shown={line != null}
        line={active}
        noun={subject.noun}
        subjectLabel={windowLabel}
        quote={atQuote}
        /* THE MODEL'S PRICE COMES OFF THE SAME MARKET ROW, never recomputed here: the
           backend prices every rung with the pmf that built the chart, and a second
           implementation in JavaScript would drift from it. A line the ladder has no row
           for therefore has no model price to show, and shows none. */
        modelFair={atQuote?.fair ?? null}
        modelProb={atQuote?.prob ?? null}
        games={gamesAtLine(games, subject.pick, active)}
        raw={games}
        why={subject.key === "won"}
        testId={`bd-cs-at-line-${highlight}`}
      />

      {/* Both floors in one line, so the section says something before it is explored — and
          the caveat, on the panel that most invites the opposite reading. */}
      {stale && (
        <p className="text-[11px] text-amber-400/90 mt-3" data-testid={`bd-cs-stale-${highlight}`}>
          {stale}. Hollow bars are those games.
        </p>
      )}
      <p className="text-[11px] text-muted-foreground mt-3">
        <span className="text-foreground">{consistencyHeadline(rows)}</span>
        <span className="mx-2 text-muted-foreground/40">·</span>
        what already happened over these games, not a forecast
      </p>
    </div>
  );
}

// Shot volume, and the intent term the LIVE model derives from it. The backend builds
// `intent` with the same call pricing makes, so this panel cannot describe one thing
// while the price does another — including which branch fired (v3 blocked shots, or the
// v2 shots fallback for a team without enough blocked history).
const SHOT_COLS = [
  ["shots", "Shots"],
  ["shots_on_target", "On target"],
  ["blocked_shots", "Blocked"],
  // dangerous_attacks is deliberately absent: the provider returns it empty for these
  // leagues (0/40 on the coverage check), so a column for it would only ever read "—"
];

/**
 * One shot column, for AND conceded.
 *
 * ONE NUMBER WAS HALF A FIXTURE. This showed the "for" figure only, so a side shooting 20
 * a game read as a monster whether its opponent allows 20 or allows 7 — and the second of
 * those is the game worth having. The conceded figure has been on the payload since the
 * shot features shipped (team_features writes `{feature}_against` beside every `_for`);
 * nothing was drawing it.
 *
 * THE OPPONENT'S CONCEDED IS THE OTHER CARD. Both teams' blocks are on the fixture, so the
 * matchup is read ACROSS them: this side's `for` against the other side's `conceded`. The
 * pairing is not computed here because a figure labelled with one team's name while
 * belonging to the other is the kind of thing nobody notices is wrong.
 *
 * Conceded is drawn quieter than for. They are not equally interesting on most rows, and
 * two numbers at the same weight read as a number and its error bar.
 */
const ShotPair = ({ label, forVal, againstVal, accent }) => (
  <div className="flex flex-col items-center justify-center px-3 py-2 bg-secondary rounded-md min-w-[78px]">
    <span className="text-[10px] text-muted-foreground uppercase tracking-wider mb-1">{label}</span>
    <div className="flex items-baseline gap-1.5">
      <span className={`font-mono-data text-base font-semibold ${accent ? "text-primary" : "text-foreground"}`}>
        {forVal != null ? forVal.toFixed(1) : "—"}
      </span>
      <span className="text-muted-foreground text-xs">/</span>
      <span className="font-mono-data text-sm text-muted-foreground">
        {againstVal != null ? againstVal.toFixed(1) : "—"}
      </span>
    </div>
    <span className="text-[9px] text-muted-foreground tracking-wide mt-0.5">for / conc</span>
  </div>
);

// WHAT SHAPE THIS SIDE LINES UP IN, AND WHAT ITS CORNERS DO IN EACH.
//
// NOT A TEAM SHEET. The provider publishes a lineup twenty to forty minutes before
// kick-off — after the corner market has moved — so this is the side's record and an
// expectation drawn from it, never a claim about today's eleven. formations.py has the
// method; formationRead.js has the wording.
//
// THE CAVEAT IS PRINTED, NOT TUCKED IN A TOOLTIP, because this split is confounded by
// construction: shape is chosen for the opponent, so a gap between two formations is
// substantially a gap between the teams they were played against.
export function FormationBlock({ data, highlight, teamName }) {
  if (!hasFormations(data)) return null;
  const expect = expectedLine(data);
  const rows = data.usage || [];
  const note = coverageNote(data);
  return (
    <div className="px-4 py-3 border-t border-border space-y-2"
      data-testid={`bd-formation-${highlight}`}>
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground flex-1">
          Formation
        </span>
        {expect && (
          <span className={`text-[11px] font-mono-data ${
            settled(data) ? "text-foreground" : "text-amber-400"}`}
            data-testid={`bd-formation-${highlight}-expected`}>
            {expect}
          </span>
        )}
      </div>

      <div className="flex flex-wrap gap-2">
        {rows.map((r) => (
          <div key={r.formation}
            className="rounded-md border border-border bg-secondary/50 px-2.5 py-1.5"
            data-testid={`bd-formation-${highlight}-${r.formation}`}>
            <div className="font-mono-data text-sm font-semibold">{r.formation}</div>
            <div className="text-[10px] text-muted-foreground font-mono-data">
              {r.corners_for != null ? `${r.corners_for.toFixed(1)} cnr` : "— cnr"}
              {" · "}
              {/* THE DENOMINATOR, next to the average it belongs to. A four-game bucket
                  and a twelve-game one look identical once they are both one number. */}
              <span className={r.thin ? "text-amber-400" : ""}>{r.covered} games</span>
            </div>
          </div>
        ))}
      </div>

      {/* formationReadout, NOT readout — possessionRead exports a function of the same
          name and this file imports both. Getting that wrong renders a possession
          sentence under a formation table, which is wrong and reads as plausible. */}
      <p className="text-[11px] text-muted-foreground">{formationReadout(data, teamName)}</p>
      {note && <p className="text-[10px] text-muted-foreground/70">{note}</p>}
      <p className="text-[10px] text-amber-400/70">{caveat(data)}</p>
    </div>
  );
}

// WHETHER THIS SIDE WINS ITS CORNERS BY DOMINATING OR BY COUNTERING.
//
// The corner average above cannot tell those apart, and they behave in opposite
// directions when the opponent is good — which is the whole reason this panel exists.
// possession_splits.py carries the reasoning; possessionRead.js carries the wording.
//
// IT IS NOT A PRICING INPUT and the badge says so in the panel, not just in a comment.
// Possession has never been through measure_features, so no row here may be read as
// moving the projection.
export function PossessionBlock({ data, highlight, split }) {
  if (!hasSplit(data)) return null;
  const chip = shapeChip(data);
  const tone = chip?.tone === "emerald" ? "text-emerald-400"
    : chip?.tone === "amber" ? "text-amber-400" : "text-muted-foreground";
  const unrated = unratedNote(data);
  return (
    <div className="px-4 py-3 border-t border-border space-y-2.5"
      data-testid={`bd-possession-${highlight}`}>
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground flex-1">
          Possession by opponent ({split})
        </span>
        {chip && (
          <span className={`text-[10px] uppercase tracking-wider font-semibold ${tone}`}>
            {chip.label}
          </span>
        )}
        <span className="text-[10px] text-muted-foreground font-mono-data"
          title="Opponents ranked by points per game over the games on file, split into thirds of their own league">
          ranked on form, not the table
        </span>
      </div>

      <div className="grid grid-cols-3 gap-2">
        {BANDS.map(([key, label]) => {
          const b = data[key] || {};
          return (
            <div key={key} className="rounded-md border border-border bg-secondary/50 px-2.5 py-2"
              data-testid={`bd-possession-${highlight}-${key}`}>
              <div className="text-[10px] uppercase tracking-wider text-muted-foreground">
                {label}
              </div>
              <div className="font-mono-data text-base font-semibold text-foreground mt-0.5">
                {b.possession != null ? `${b.possession.toFixed(1)}%` : "—"}
              </div>
              <div className="text-[10px] text-muted-foreground font-mono-data mt-0.5">
                {b.corners_for != null ? `${b.corners_for.toFixed(1)} cnr` : "— cnr"}
              </div>
              {/* THE DENOMINATOR, ALWAYS. An average over four games and one over
                  fourteen are not the same evidence, and the two sit side by side here. */}
              <div className="text-[10px] text-muted-foreground font-mono-data">
                {b.covered || 0}/{b.games || 0} games
              </div>
            </div>
          );
        })}
      </div>

      <p className="text-[11px] text-muted-foreground">{readout(data)}</p>
      {unrated && <p className="text-[10px] text-amber-400/80">{unrated}</p>}
      <p className="text-[10px] text-muted-foreground/70">
        Read beside the price, not into it — possession is not in the corner model.
      </p>
    </div>
  );
}

function ShotBlock({ feats, intent, highlight, split }) {
  if (!feats) return null;
  const covered = feats.covered?.shots ?? 0;
  if (!covered) {
    return (
      <div className="px-4 py-2.5 border-t border-border text-[11px] text-muted-foreground"
        data-testid={`bd-shots-empty-${highlight}`}>
        No shot data on this split yet — run the shots backfill in Tools.
      </div>
    );
  }
  const pct = intent ? (intent.multiplier * intent.form - 1) * 100 : 0;
  const dir = pct >= 0.05 ? "lifts" : pct <= -0.05 ? "cuts" : "leaves";
  const tone = pct >= 0.05 ? "text-emerald-400" : pct <= -0.05 ? "text-red-400" : "text-muted-foreground";
  return (
    <div className="px-4 py-3 border-t border-border space-y-2.5" data-testid={`bd-shots-${highlight}`}>
      <div className="flex items-center gap-2">
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground flex-1">
          Shots for &amp; conceded ({split})
        </span>
        <span className="text-[10px] text-muted-foreground font-mono-data"
          title="Games on this split that actually carry the stat">
          {covered}/{feats.played} covered
        </span>
      </div>

      <div className="flex flex-wrap gap-2">
        {SHOT_COLS.map(([key, label]) => (
          <ShotPair key={key} label={label} forVal={feats[`${key}_for`]}
            againstVal={feats[`${key}_against`]}
            accent={key === "blocked_shots" && intent?.source === "blocked"} />
        ))}
      </div>

      {intent && (
        <div className="rounded-md border border-border bg-secondary/50 px-3 py-2"
          data-testid={`bd-intent-${highlight}`}>
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
              {intent.source === "blocked" ? "v3 intent · blocked shots"
                : intent.source === "shots" ? "v2 fallback · shots"
                : "no intent applied"}
            </span>
            <span className={`ml-auto font-mono-data text-sm font-semibold ${tone}`}>
              ×{(intent.multiplier * intent.form).toFixed(3)}
            </span>
          </div>
          <p className="text-[11px] text-muted-foreground mt-1">
            {intent.source === "none" ? (
              <>Not enough history to move this team's λ — it prices at the raw corner average.</>
            ) : (
              <>
                <span className="font-mono-data text-foreground">{intent.value?.toFixed(2)}</span>
                {" vs league "}
                <span className="font-mono-data text-foreground">{intent.league_avg?.toFixed(2)}</span>
                {" at weight "}
                <span className="font-mono-data">{intent.weight}</span>
                {" — "}
                {dir === "leaves" ? "leaves λ where it is" : (
                  <>{dir} λ by <span className={`font-mono-data ${tone}`}>{Math.abs(pct).toFixed(1)}%</span></>
                )}
              </>
            )}
          </p>
          {intent.reason && (
            <p className="text-[10px] text-amber-400/80 mt-1">Why not v3: {intent.reason}</p>
          )}
        </div>
      )}
    </div>
  );
}

// Scorers and minutes come from /fixtures/events, which the goal backfill fills in.
// Matches it hasn't reached carry no goal keys at all — those read as "not covered"
// rather than as zero, because "never trailed" and "we don't know" are not the same claim.
function scorerNote(m) {
  if (!m.scorers?.length) return undefined;
  return m.scorers.map((g) => `${g.minute}' ${g.player || "?"}${g.kind === "Own Goal" ? " (og)" : ""}`).join(", ");
}

function GoalDetail({ profile, highlight, split }) {
  if (!profile || !profile.games) {
    return (
      <div className="px-4 py-2.5 border-t border-border text-[11px] text-muted-foreground"
        data-testid={`bd-goals-empty-${highlight}`}>
        No goal detail on this split yet — run the goal backfill in Tools to fill scorers and minutes.
      </div>
    );
  }
  const { minutes, first_goal: fg, windows, scorers, games, played } = profile;
  const peak = Math.max(1, ...Object.values(windows));
  return (
    <div className="px-4 py-3 border-t border-border space-y-3" data-testid={`bd-goals-${highlight}`}>
      <div className="flex items-center gap-2">
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground flex-1">
          Goal detail ({split})
        </span>
        <span className="text-[10px] text-muted-foreground font-mono-data"
          title="Matches the goal backfill has reached, out of matches played on this split">
          {games}/{played} covered
        </span>
      </div>

      <div className="flex flex-wrap gap-2">
        <GoalChip label={`${minutes.trailing}′ behind/g`} strong={minutes.trailing >= 30} />
        <GoalChip label={`${minutes.leading}′ ahead/g`} strong={minutes.leading >= 30} />
        {fg.scored_first_pct != null && (
          <GoalChip label={`Scored first ${fg.scored_first_pct}%`} strong={fg.scored_first_pct >= 60} />
        )}
        {fg.avg_first_scored_min != null && (
          <GoalChip label={`1st goal ${fg.avg_first_scored_min}′`} strong={fg.avg_first_scored_min <= 30} />
        )}
        {fg.avg_first_conceded_min != null && (
          <GoalChip label={`1st conceded ${fg.avg_first_conceded_min}′`} strong={fg.avg_first_conceded_min >= 55} />
        )}
      </div>

      <div>
        <p className="text-[10px] uppercase tracking-wider text-muted-foreground mb-1">When they score</p>
        <div className="flex items-end gap-1 h-12">
          {Object.entries(windows).map(([label, n]) => (
            <div key={label} className="flex-1 flex flex-col items-center gap-0.5" title={`${n} goals, ${label} min`}>
              <div className="w-full rounded-t bg-primary/60" style={{ height: `${(n / peak) * 100}%` }} />
              <span className="text-[8px] text-muted-foreground whitespace-nowrap">{label}</span>
            </div>
          ))}
        </div>
      </div>

      {scorers.length > 0 && (
        <div>
          <p className="text-[10px] uppercase tracking-wider text-muted-foreground mb-1">Scorers</p>
          <div className="flex flex-wrap gap-1.5">
            {scorers.map((s) => (
              <span key={s.player} title={`${s.minutes.filter((x) => x != null).join("′, ")}′`}
                className="text-[11px] px-2 py-0.5 rounded border border-border bg-secondary font-sans">
                {s.player} <span className="font-mono-data text-primary">{s.goals}</span>
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// ----------------------------- A plain-English read on a team -----------------------------
// The site had the numbers and never said what they meant. "4.33 / 5.67 / 10.00" is a fact;
// "wins a lot of corners but leaks them at the other end" is a read, and only one of those
// tells a newcomer whether to care. Every trait comes from the backend with the average it
// was derived from, so nothing here is prose invented in the browser.
const TRAIT_TONE = {
  strong: "text-tone-strong-fg border-tone-strong/50 bg-tone-strong/15",
  streak: "text-tone-streak-fg border-tone-streak/50 bg-tone-streak/15",
  under: "text-tone-under-fg border-tone-under/50 bg-tone-under/15",
  edge: "text-tone-edge-fg border-tone-edge/50 bg-tone-edge/15",
};
const TRAIT_ICON = { attack: Flame, defence: Shield, venue: MapPin };

function TeamRead({ name, profile, where, teamId }) {
  if (!profile) return null;
  return (
    <div className="bg-card border border-border rounded-lg p-4" data-testid={`team-read-${where}`}>
      <div className="flex items-center gap-2 mb-2">
        <h3 className="font-head font-semibold text-sm truncate" title={name}>
          <TeamLink teamId={teamId} name={name} testId={`team-read-link-${where}`} />
        </h3>
        <span className="ml-auto shrink-0 font-mono-data text-[10px] text-muted-foreground">
          {profile.games} {where} game{profile.games === 1 ? "" : "s"}
        </span>
      </div>
      {profile.traits?.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mb-2">
          {profile.traits.map((t) => {
            const Icon = TRAIT_ICON[t.key] || Flame;
            return (
              <span key={t.key} data-testid={`trait-${where}-${t.key}`}
                title={`${t.value} vs ${t.league_avg} league average`}
                className={`inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full border ${TRAIT_TONE[t.tone]}`}>
                <Icon className="h-3 w-3" /> {t.label}
                {t.delta_pct != null && (
                  <span className="font-mono-data opacity-80">
                    {t.delta_pct > 0 ? "+" : ""}{t.delta_pct}%
                  </span>
                )}
              </span>
            );
          })}
        </div>
      )}
      <p className="text-xs text-muted-foreground leading-relaxed">{profile.summary}</p>
    </div>
  );
}

/* THE SENTENCES THAT GO UNDER A POSTED PICK.
 *
 * ONE SIDE AT A TIME, because a pick is about one side. Showing both at once describes
 * each team twice — once as the subject and once as the opponent of the other — which
 * reads as four facts when it is two.
 *
 * EVIDENCE AND COLOUR ARE DRAWN DIFFERENTLY ON PURPOSE. The backend labels every line
 * and the whole point is lost if they render the same: "unbeaten in 5" set in the same
 * type as "won 5+ corners in 9 of 10" reads as a second reason, and it is not a reason.
 * So colour sits behind its own disclosure with its own heading, and a side with no
 * evidence says so rather than filling the panel with form chatter.
 *
 * The rules live in lib/pickContext.js, where they are tested. This is the markup. */
function PickContextPanel({ fixture, context }) {
  const [side, setSide] = useState(() => defaultContextSide(context));
  const [openColour, setOpenColour] = useState(false);
  const view = contextView(context?.[side]);
  if (!view) return null;
  const other = side === "home" ? "away" : "home";
  const names = { home: fixture.home_name, away: fixture.away_name };

  return (
    <div className="bg-card border border-border rounded-lg p-4" data-testid="pick-context">
      <div className="flex items-center gap-2 mb-3 flex-wrap">
        <h3 className="font-head font-semibold text-sm">Pick context</h3>
        {view.thin && (
          <span data-testid="pick-context-thin"
            className="font-mono-data text-[10px] px-1.5 py-0.5 rounded border border-amber-500/40 text-amber-600 dark:text-amber-400">
            {thinNote(view.games)}
          </span>
        )}
        <div className="ml-auto flex rounded-md bg-secondary p-0.5" role="group"
          aria-label="Which side the context describes">
          {["home", "away"].map((s) => (
            <button key={s} type="button" onClick={() => setSide(s)}
              data-testid={`pick-context-side-${s}`}
              aria-pressed={side === s}
              className={`text-[11px] px-2 py-0.5 rounded truncate max-w-[9rem] ${
                side === s ? "bg-background shadow-sm font-semibold" : "text-muted-foreground"
              }`}>
              {names[s] || s}
            </button>
          ))}
        </div>
      </div>

      {view.headline && (
        <p className="text-sm leading-relaxed mb-3" data-testid="pick-context-headline">
          {view.headline}
        </p>
      )}

      {view.empty ? (
        /* No verified evidence for this side. Said plainly: the alternative is a panel
           of colour that looks like a case. */
        <p className="text-xs text-muted-foreground" data-testid="pick-context-empty">
          Nothing on {names[side] || "this side"}'s record stands out for corners.
          {view.colour.length > 0 && " Form notes below."}
        </p>
      ) : (
        <ul className="space-y-2" data-testid="pick-context-lines">
          {[...view.joined, ...view.shown].map((c) => (
            <li key={c.key} className="flex items-start gap-2"
              data-testid={`pick-context-line-${c.key}`}>
              <span className="mt-[2px] shrink-0 font-mono-data text-[10px] px-1.5 py-0.5 rounded-full border border-border text-muted-foreground">
                {c.groupLabel}
              </span>
              <span className="text-xs leading-relaxed">
                {c.text}
                {c.ambiguous && (
                  <span className="text-muted-foreground"> (cuts both ways)</span>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}

      {view.colour.length > 0 && (
        <div className="mt-3 pt-3 border-t border-border">
          <button type="button" onClick={() => setOpenColour((v) => !v)}
            data-testid="pick-context-colour-toggle"
            aria-expanded={openColour}
            className="text-[11px] text-muted-foreground hover:text-foreground">
            {openColour ? "Hide" : "Show"} form notes ({view.colour.length})
          </button>
          {openColour && (
            <>
              <p className="text-[10px] text-muted-foreground mt-2 mb-1.5">
                Not corner evidence — context for reading the game only.
              </p>
              <ul className="space-y-1" data-testid="pick-context-colour">
                {view.colour.map((c) => (
                  <li key={c.key} className="text-xs text-muted-foreground">
                    {c.text}
                    {c.ambiguous && <span> (cuts both ways)</span>}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}

      <p className="text-[10px] text-muted-foreground mt-3 leading-relaxed">
        {CONTEXT_FOOTNOTE} Measured against {names[other] || "the opponent"}'s record at
        the other venue.
      </p>
    </div>
  );
}


/**
 * The runs going into this game, biggest first.
 *
 * WHAT THE FIRE MEANS, AND WHAT IT DOES NOT. It marks a run of FIRE_RUN or more — the same
 * threshold the share text and the angle menu use, so one emoji means one thing across the
 * site. It is not a recommendation: measure_chase_board.py replayed four orderings
 * walk-forward and could not separate any from a shuffled control, so a run says what has
 * happened, not what will. The projection and the matchup beside it carry the argument;
 * this panel carries the evidence the reader came for.
 *
 * THE RUN AND THE RECORD ARE BOTH PRINTED because they are different numbers — "9 in a row"
 * is the current run, "9 of 9 settled" is how the window closed — and they diverge exactly
 * when it matters.
 */
/**
 * How much is running into this fixture, before any of it is read.
 *
 * ONE SECTION, NOT TWO. The obvious shape was a separate panel above the list, and two
 * adjacent boxes counting the same rows is how a summary and its list start disagreeing —
 * somebody filters one of them later and nothing points at the other. This is the head of
 * the panel it counts.
 *
 * IT COUNTS EXACTLY WHAT IS LISTED BELOW IT, which is the only version that cannot
 * mislead. The totals are larger than they used to be because overall runs now sit beside
 * venue ones, so the venue split is drawn too: several of these are one side measured over
 * two overlapping pools, and the block has to let that be read rather than presenting
 * twelve independent findings.
 */
const Count = ({ label, n, accent }) => (
  <div className="flex items-baseline gap-1.5">
    <span className={`font-mono-data text-sm font-semibold ${accent ? "text-primary" : "text-foreground"}`}>{n}</span>
    <span className="text-[11px] text-muted-foreground">{label}</span>
  </div>
);

function StreakSummary({ summary }) {
  if (!summary) return null;
  return (
    <div className="rounded-md border border-border bg-secondary/30 px-3 py-2.5 space-y-2"
         data-testid="streak-summary">
      <div className="flex items-baseline gap-2 flex-wrap">
        <span className="font-mono-data text-2xl font-semibold text-primary"
              data-testid="streak-summary-total">{summary.total}</span>
        <span className="text-sm">running into this game</span>
        {summary.hot > 0 && (
          <span className="text-[11px] text-tone-streak-fg">· {summary.hot} on {FIRE_RUN}+</span>
        )}
        {summary.longest && (
          <span className="ml-auto text-[11px] text-muted-foreground">
            longest {summary.longest.run} — {summary.longest.claim}
          </span>
        )}
      </div>
      <div className="flex flex-wrap gap-x-5 gap-y-1.5">
        {summary.byTeam.map((t) => (
          <Count key={t.key} label={t.key} n={t.n} accent />
        ))}
      </div>
      <div className="flex flex-wrap gap-x-5 gap-y-1.5 pt-0.5 border-t border-border/60">
        {summary.bySubject.map((s) => <Count key={s.key} label={s.label} n={s.n} />)}
        {summary.unders > 0 && <Count label="unders" n={summary.unders} />}
      </div>
      {/* THE POOLS, SAID OUT LOUD. Without this the total reads as that many separate
          findings, when a home run and an overall run for the same side are the same
          matches counted twice over different windows. */}
      <div className="flex flex-wrap gap-x-5 gap-y-1.5 pt-0.5 border-t border-border/60">
        {summary.byVenue.map((v) => (
          <Count key={v.key} label={v.key === "overall" ? "overall" : `at ${v.key}`} n={v.n} />
        ))}
      </div>
    </div>
  );
}

function RunningStreaks({ streaks, share }) {
  const rows = fixtureStreaks(streaks);
  if (!rows.length) return null;
  return (
    <section className="bg-card border border-border rounded-lg p-3.5 sm:p-4 space-y-3"
             data-testid="fixture-streak-share">
      <div className="flex items-center gap-2 flex-wrap justify-between">
        <span className="text-sm font-medium">{streakHeadline(rows)}</span>
        <ShareButtons buildX={share} xRows={4} text={share(4)} />
      </div>
      <StreakSummary summary={streakSummary(rows)} />
      <div className="space-y-2">
        {rows.map((r) => (
          <div key={r.key} data-testid={`fixture-streak-${r.key}`}
               className="rounded border border-border/70 bg-secondary/40 px-3 py-2">
            <div className="flex items-baseline gap-2 flex-wrap">
              <span aria-hidden="true">{r.mark}</span>
              {/* THE VERB MATTERS ON A CONCEDED ROW. "Brighton 5+" off a Brighton
                  CONCEDED streak reads as backing Brighton's own corners, which is the
                  opposite side of the angle. `claim` carries the verb. */}
              <span className="font-medium text-sm">{r.claim}</span>
              <span className={`text-sm ${r.hot ? "text-tone-streak-fg" : "text-muted-foreground"}`}>
                — {r.run} in a row
              </span>
              {/* WHICH POOL, ON THE LINE PEOPLE ACTUALLY READ. The fixture carries overall
                  runs beside the venue ones now, so two rows can name the same team at the
                  same line and differ only in where the games came from. That distinction
                  was in the small grey detail line underneath, which on a six-row panel
                  nobody reads six times — so the rows looked identical and the panel got
                  worse, not better, for having more in it. */}
              <span data-testid={`fixture-streak-venue-${r.key}`}
                    className={`text-[10px] px-1.5 py-0.5 rounded border font-mono-data ${
                      r.venue === "overall"
                        ? "bg-primary/10 text-primary border-primary/30"
                        : "bg-secondary text-muted-foreground border-border"}`}>
                {r.venueTag}
              </span>
            </div>
            {/* WHOSE corners, and where. "5+" alone is a team line and a match total at
                once, and the match number is about twice the team one. */}
            <div className="text-[11px] text-muted-foreground mt-0.5 font-mono-data">
              {streakDetail(r)}
            </div>
          </div>
        ))}
      </div>
      {/* Said once, on the panel that most invites the opposite reading. */}
      <p className="text-[11px] text-muted-foreground">
        A run is what has already happened, not a forecast. The projection above is the model's view.
      </p>
    </section>
  );
}

// ───────────────────────── FIND SIMILAR GAMES ─────────────────────────
//
// What happened the last eighty times a matchup looked like this one. The model above
// prices a distribution; this counts games that actually happened. similar_games.py has
// the method and the leakage rule, similarRead.js has the wording.
//
// LOADS ON CLICK, NOT ON MOUNT. The first request after a cold cache walks every stored
// match of every team to build the neighbour corpus, and this backend has a tenth of a
// CPU — hanging that off every fixture page load would make the most-opened page the
// slowest. See api.similar.
export function SimilarSide({ side, name, cap }) {
  const [price, setPrice] = useState("");
  // WHICH RUNG THE PRICE CHECK IS ABOUT. Defaults to focusLine — the rung nearest a coin
  // flip, where a price is most likely to be wrong — but the reader picks in the end,
  // because the rung they are being offered is whichever one their book has priced, and
  // a panel that can only check one of six is a panel they have to do arithmetic around.
  const [picked, setPicked] = useState(null);
  const show = hasTable(side);
  const suggested = show ? focusLine(side.table) : null;
  const focus = show
    ? (side.table || []).find((r) => r.line === picked) || suggested
    : null;
  const like = show ? likeness(side, cap) : null;
  const check = focus ? priceCheck(focus, price) : null;
  const thin = sideState(side) === "thin";

  return (
    <div className="rounded-md border border-border bg-secondary/30 p-3 space-y-2"
      data-testid={`similar-side-${name}`}>
      <div className="flex items-baseline gap-2 flex-wrap">
        <span className="text-sm font-semibold">{side?.team || name}</span>
        {like && (
          <span className={`text-[10px] uppercase tracking-wider ${
            like.label === "close" ? "text-emerald-400"
              : like.label === "loose" ? "text-amber-400" : "text-muted-foreground"}`}
            title={`Median distance ${like.median} of a ${cap} cap — how alike the neighbours really were`}>
            {like.label} match
          </span>
        )}
        {/* A SMALL SET LOOKS EXACTLY LIKE A BIG ONE ONCE IT IS A PERCENTAGE. The interval
            column widens and says so, but only to a reader who reads it, so the count
            gets a badge of its own. */}
        {thin && (
          <span className="text-[10px] uppercase tracking-wider text-amber-400"
            data-testid={`similar-thin-${name}`}
            title="Few enough neighbours that each rate swings several points on one game">
            thin sample
          </span>
        )}
      </div>

      {!show ? (
        <p className="text-[11px] text-muted-foreground" data-testid={`similar-empty-${name}`}>
          {emptyReason(side)}
        </p>
      ) : (
        <>
          <p className="text-[11px] text-muted-foreground">{headline(side)}</p>

          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="text-muted-foreground text-[10px] uppercase tracking-wider">
                  <th className="text-left font-medium py-1">Line</th>
                  <th className="text-right font-medium py-1">Landed</th>
                  <th className="text-right font-medium py-1">Rate</th>
                  {/* THE INTERVAL IS A COLUMN, NOT A FOOTNOTE. 55 of 80 is 68.8% and
                      also "somewhere between 58 and 78", and a reader comparing the
                      rate to a price needs the second number to know the first is soft. */}
                  <th className="text-right font-medium py-1">95% range</th>
                  <th className="text-right font-medium py-1" title="The price at which this history breaks even — a yardstick, not a fair price">
                    Break-even
                  </th>
                </tr>
              </thead>
              <tbody>
                {(side.table || []).map((r) => (
                  <tr key={r.line}
                    onClick={() => setPicked(r.line)}
                    className={`border-t border-border/60 cursor-pointer hover:bg-secondary/60 ${
                      focus && r.line === focus.line ? "bg-primary/5" : ""}`}
                    title="Check this line against a price"
                    data-testid={`similar-row-${name}-${r.line}`}>
                    <td className="py-1 font-mono-data">{r.label}</td>
                    <td className="py-1 text-right font-mono-data text-muted-foreground">
                      {r.hits}/{r.n}
                    </td>
                    <td className="py-1 text-right font-mono-data font-semibold">
                      {r.pct != null ? `${r.pct.toFixed(1)}%` : "—"}
                    </td>
                    <td className="py-1 text-right font-mono-data text-[11px] text-muted-foreground">
                      {r.lo.toFixed(0)}–{r.hi.toFixed(0)}%
                    </td>
                    <td className="py-1 text-right font-mono-data">
                      {r.break_even ? r.break_even.toFixed(2) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* HOLD A REAL PRICE AGAINST IT. The gap between an offered price and the
              break-even this history implies is NOT an EV — there is no model here to
              produce a fair price — so it is never labelled one. */}
          {focus && (
            <div className="flex items-center gap-2 flex-wrap pt-1">
              <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
                Check {focus.label} against a price
                {picked === null && suggested && (
                  <span className="normal-case tracking-normal text-muted-foreground/60">
                    {" "}(tap a line to change)
                  </span>
                )}
              </span>
              <input
                type="text" inputMode="decimal" value={price} placeholder="1.90"
                onChange={(e) => setPrice(e.target.value)}
                aria-label={`Price for ${focus.label}`}
                data-testid={`similar-price-${name}`}
                className="w-20 bg-background border border-border rounded px-2 py-1
                           text-sm font-mono-data" />
              {check && (
                <span className={`text-[11px] font-mono-data ${
                  check.clearsWorstCase ? "text-emerald-400"
                    : check.clears ? "text-amber-400" : "text-red-400"}`}
                  data-testid={`similar-check-${name}`}>
                  {check.clears
                    ? `${check.gap > 0 ? "+" : ""}${check.gap.toFixed(2)} over the ${check.breakEven.toFixed(2)} break-even`
                    : `under the ${check.breakEven.toFixed(2)} break-even`}
                  {check.clearsWorstCase === false && check.clears
                    && ` — but not the ${check.breakEvenWorstCase?.toFixed(2)} the range's low end implies`}
                </span>
              )}
            </div>
          )}

          {/* THE GAMES THEMSELVES, so the similarity can be checked by eye. A
              nearest-neighbour search cannot be audited any other way. */}
          <details className="pt-1">
            <summary className="text-[10px] uppercase tracking-wider text-muted-foreground
                                cursor-pointer list-none [&::-webkit-details-marker]:hidden
                                hover:text-primary">
              Show the games it matched
            </summary>
            <div className="mt-1.5 space-y-0.5">
              {auditRows(side, 12).map((r, i) => (
                <div key={`${r.team}-${r.date}-${i}`}
                  className="flex items-baseline gap-2 text-[11px] font-mono-data">
                  <span className="text-muted-foreground w-20 shrink-0">{r.when}</span>
                  <span className="flex-1 truncate">{r.team} v {r.opponent}</span>
                  <span className="font-semibold">{r.corners}</span>
                  <span className="text-muted-foreground/60 w-10 text-right"
                    title="Distance — lower is more alike">{r.distance.toFixed(2)}</span>
                </div>
              ))}
            </div>
          </details>
        </>
      )}
    </div>
  );
}

export function SimilarGames({ fixtureId, homeName, awayName }) {
  const [state, setState] = useState({ status: "idle", data: null, error: null });

  const load = () => {
    if (state.status !== "idle") return;
    setState({ status: "loading", data: null, error: null });
    api.similar(fixtureId)
      .then((data) => setState({ status: "ready", data, error: null }))
      .catch(() => setState({
        status: "error", data: null,
        // The honest message: this is the one endpoint on the page heavy enough to time
        // out on a cold backend, and telling someone to try again is better than a dash.
        error: "Couldn't build the comparison just now — it is the heaviest query on the site. Try again in a moment.",
      }));
  };

  const cap = state.data?.corpus?.max_distance;
  return (
    <details className="bg-card border border-border rounded-lg" data-testid="similar-games"
      onToggle={(e) => { if (e.currentTarget.open) load(); }}>
      <summary className="px-4 py-3 cursor-pointer list-none flex items-center gap-2 text-sm
                          font-head font-semibold hover:text-primary transition-colors
                          [&::-webkit-details-marker]:hidden">
        <Search className="h-4 w-4 text-muted-foreground" />
        Find similar games
        <span className="font-sans font-normal text-xs text-muted-foreground ml-1">
          — what happened when a matchup looked like this one
        </span>
      </summary>

      <div className="px-4 pb-4 space-y-3">
        {state.status === "loading" && (
          <p className="text-[11px] text-muted-foreground" data-testid="similar-loading">
            Searching every stored game for matchups like this one…
          </p>
        )}
        {state.status === "error" && (
          <p className="text-[11px] text-red-400" data-testid="similar-error">{state.error}</p>
        )}
        {state.status === "ready" && (
          <>
            <p className="text-[11px] text-muted-foreground">
              Each side's corner count, over past games where that side's form and its
              opponent's defence looked like this fixture <strong>before kickoff</strong>.
              A different question from the model above, answered from history rather than
              a distribution — read them side by side, and expect them to disagree.
            </p>
            <div className="grid gap-3 md:grid-cols-2">
              <SimilarSide side={state.data.home} name={homeName} cap={cap} />
              <SimilarSide side={state.data.away} name={awayName} cap={cap} />
            </div>
            <p className="text-[10px] text-muted-foreground/70" data-testid="similar-caveat">
              {state.data.corpus?.rows?.toLocaleString()} past match-sides searched across{" "}
              {state.data.corpus?.leagues} leagues. Neither of these two teams' own games
              count as evidence about themselves. These rates are a record of what happened,
              not a probability for this match, and nothing here feeds the model or the
              value board.
            </p>
          </>
        )}
      </div>
    </details>
  );
}

function HeadToHead({ h2h, homeName, awayName }) {
  // NOTHING ON FILE IS NOT THE SAME AS NEVER PLAYED, so the panel does not render at all
  // rather than printing an empty state that would have to make one claim or the other.
  // The results cache only goes back as far as this site has been syncing the
  // competition — h2h.py has the full note.
  if (!hasH2H(h2h)) return null;
  const rows = meetingRows(h2h);
  const runs = unbeatenRows(h2h);
  const record = recordLine(h2h, homeName, awayName);
  const corners = h2h.corners;

  return (
    <details className="bg-card border border-border rounded-lg" data-testid="h2h">
      <summary className="px-4 py-3 cursor-pointer list-none flex items-center gap-2 text-sm
                          font-head font-semibold hover:text-primary transition-colors
                          [&::-webkit-details-marker]:hidden">
        <History className="h-4 w-4 text-muted-foreground" />
        Previous meetings
        {/* The one line worth reading without opening it: what this pairing produces. */}
        <span className="font-sans font-normal text-xs text-muted-foreground ml-1"
              data-testid="h2h-summary">
          — {summaryLine(h2h)}
        </span>
      </summary>

      <div className="px-4 pb-4 space-y-3">
        {/* THE UNBEATEN RUNS FIRST. They are the claim a reader repeats, and burying them
            under a table means they get read off the rows by eye — which is where a
            miscount comes from. */}
        {runs.length > 0 && (
          <div className="space-y-1.5" data-testid="h2h-runs">
            {runs.map((r) => (
              <div key={r.key} data-testid={`h2h-run-${r.key}`}
                   className="rounded border border-border/70 bg-secondary/40 px-3 py-2
                              flex items-baseline gap-2 flex-wrap">
                <span className="font-medium text-sm">{r.team}</span>
                <span className="text-sm text-tone-streak-fg">{r.label}</span>
                {/* OUT OF HOW MANY, always. Three from three and three from nine are
                    different claims, and the short one sounds the strongest. */}
                <span className="text-[11px] text-muted-foreground font-mono-data">
                  ({r.played} on file)
                </span>
              </div>
            ))}
          </div>
        )}

        {corners && (
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground
                          font-mono-data" data-testid="h2h-corners">
            <span>avg {corners.avg_total} corners</span>
            <span>{homeName} {corners.avg_home_team} · {awayName} {corners.avg_away_team}</span>
            <span>range {corners.lowest}–{corners.highest}</span>
            <span>{corners.played} {corners.played === 1 ? "meeting" : "meetings"}</span>
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-border text-muted-foreground text-[10px]
                             uppercase tracking-wider">
                <th className="text-left font-medium px-2 py-2">Date</th>
                <th className="text-left font-medium px-2 py-2">Comp</th>
                <th className="text-left font-medium px-2 py-2 w-full">Score</th>
                <th className="text-right font-medium px-2 py-2 whitespace-nowrap">Corners</th>
              </tr>
            </thead>
            <tbody className="font-mono-data text-sm">
              {rows.map((r) => (
                <tr key={r.key} className="border-b border-border/50 last:border-0"
                    data-testid="h2h-row">
                  <td className="px-2 py-2 whitespace-nowrap text-muted-foreground">
                    {r.date}
                    {/* Where it was played, from the home side's end — the same side
                        every number in the row is stated from. */}
                    <span className="ml-1 text-[10px] uppercase">{r.venue}</span>
                  </td>
                  <td className="px-2 py-2 text-[11px] text-muted-foreground whitespace-nowrap">
                    {r.competition}
                  </td>
                  {/* A MEETING WITH NO SCORE ON FILE SAYS SO. Older cache rows carry
                      corners and no goals, and rendering a blank as 0-0 would invent a
                      draw — which also reads as "unbeaten". */}
                  <td className="px-2 py-2">
                    {r.score || <span className="text-muted-foreground text-xs">score not on file</span>}
                  </td>
                  <td className="px-2 py-2 text-right whitespace-nowrap">{r.corners || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {record && (
          <p className="text-[11px] text-muted-foreground" data-testid="h2h-record">{record}</p>
        )}
        {/* Said on the panel, because an absence here is the thing most likely to be
            misread as a fact about the teams. */}
        <p className="text-[11px] text-muted-foreground">{h2h.window}</p>
      </div>
    </details>
  );
}

// DOES THIS LINE LAND — what is for it and what is against it.
//
// THE PAGE ARGUED ABOUT THE GAME AND NEVER ABOUT THE BET. A reader could see "6+ corners"
// priced and, further down, a list of things that might change the match — and had to join
// the two up themselves. This takes the line and says which way each piece of evidence
// points.
//
// TWO LISTS, NEVER A SCORE. Adding these up would be a new model with no measurement behind
// it, and measure_chase_board spent a day showing that a plausible ordering of exactly this
// class of evidence does not rank. Two lists let a reader weigh them; one number would be a
// claim nobody checked.
//
// AND THE AGAINST SIDE IS THE POINT. A page that only lists reasons to bet is an advert. The
// useful rows live on the other side: a record leaning on last season, a sample too thin to
// carry a rate, a line sitting above what the model actually projects.
function DoesItLand({ factors, fixture, model, homeTeam, awayTeam }) {
  const sides = [
    ["home", fixture.home_name, homeTeam, awayTeam],
    ["away", fixture.away_name, awayTeam, homeTeam],
  ];
  const [side, setSide] = useState("home");
  // WHAT THE READER ASKED FOR, not what is on screen. The effective rung is resolved from
  // this on every render, so a line the current side cannot price never survives a side
  // switch — see lineChoices.js for why that mattered.
  const [wantedLine, setWantedLine] = useState(null);
  const active = sides.find(([k]) => k === side) || sides[0];
  const [key, name, team, opp] = active;

  // THE RUNGS THIS SIDE PRICES. The panel used to pick one for you — the rung nearest the
  // projection — and argue about that alone. That is routinely the wrong rung: over the
  // weekend of 2026-11-28 the sides on the boards cleared 5+ 68% of the time and 6+ 55%,
  // against books wanting 1.46 and 1.81, so the safe rung was the losing bet and the one
  // above it was the playable one. The default is unchanged; it is now a starting point.
  const lambda = model.lambdas?.[key];
  const choices = lineChoices(model.markets, key);
  const line = resolveLine(choices, wantedLine, lambda);
  const market = choices.find((c) => c.rung === line)?.market;

  // The venue each side is playing, which is the split the ladder prices and the chart shows.
  const games = (team?.recent || []).filter((m) => m.home === (key === "home"));
  const oppGames = (opp?.recent || []).filter((m) => m.home === (key !== "home"));

  // THE PROJECTED HALF-TIME STATE, oriented to the side on screen. The grid is always
  // built home-first, so the away side reads it flipped — leading and trailing swap and
  // level stays put. Getting this backwards would invert the one conclusion the row
  // supports, which is why `flipStates` is a named function with a test rather than an
  // inline ternary.
  const homeGames = (homeTeam?.recent || []).filter((m) => m.home === true);
  const awayGames = (awayTeam?.recent || []).filter((m) => m.home === false);
  const sim = matchLambdas(homeGames, awayGames);
  const homeStates = sim ? stateChances(scoreGrid(sim.firstHalf.home, sim.firstHalf.away)) : null;
  const htStates = homeStates ? (key === "home" ? homeStates : flipStates(homeStates)) : null;
  const venueRates = goalRates(key === "home" ? homeGames : awayGames);

  const panel = anglePanel({
    games, oppGames, line, lambda,
    htStates,
    stateSplits: team?.state_splits?.[key] || null,
    fhFor: venueRates?.fhGf ?? null, fhAgainst: venueRates?.fhGa ?? null,
    currentSeason: team?.current_season, teamName: name,
    oppName: key === "home" ? fixture.away_name : fixture.home_name,
  // CARDS AND REFEREES ONLY ON A GAME THAT LOOKS LIKE A CARD GAME. Four of the
  // eight rows on an ordinary fixture were about discipline, and they fire on every
  // game — so on most fixtures they pushed the measured rows about goals and corners
  // off a phone screen. cardGate.js holds the rule and the reasons.
  }, visibleFactors(factors[key] || []));

  // A CARD THAT VANISHES UNDER YOUR FINGER IS A TRAP. Before the picker this returned null
  // whenever the one chosen line had nothing to say, which was fine because there was no
  // control to get back with. Now there is: a rung where the evidence is all middling would
  // take the picker away with it and leave the reader no way to return to a rung that had
  // something. So the card survives as long as there is a rung to pick, and the empty state
  // is said in words instead.
  // THE RECORD AT THE CHOSEN RUNG, SPLIT TWO WAYS. A bare "6+ in 7 of 12" says nothing
  // about the five, and read properly the five are usually the same two or three games
  // over and over — a side three up that stopped chasing, a side pinned in its own half,
  // a game where nothing happened for anybody. Those repeat at very different rates, and
  // the second split says which of them this fixture is likely to become.
  const breakdown = missBreakdown(games, line);
  const byState = hitsByState(games, line);
  const verdict = stateVerdict(byState, breakdown && breakdown.n
    ? breakdown.hits / breakdown.n : null, htStates);

  const hidden = hiddenCardCount(factors[key] || []);
  const empty = !panel.for.length && !panel.against.length;
  if (empty && choices.length < 2) return null;

  const column = (rows, tone, heading, testid) => (
    <div className="flex-1 min-w-0" data-testid={testid}>
      <p className={`text-[10px] uppercase tracking-wider mb-2 ${tone.head}`}>{heading}</p>
      {rows.length === 0 ? (
        <p className="text-xs text-muted-foreground">Nothing on this side.</p>
      ) : (
        <ul className="space-y-2">
          {rows.map((f) => (
            <li key={f.key} className={`rounded border px-2.5 py-2 ${tone.box}`}
                data-testid={`land-${f.key}`}>
              <p className="text-xs font-medium">{f.title}</p>
              {f.detail && (
                <p className="text-[11px] text-muted-foreground mt-0.5 leading-relaxed">
                  {f.detail}
                </p>
              )}
              {f.games != null && (
                <p className="text-[10px] text-muted-foreground/70 mt-1 font-mono-data">
                  from {f.games} game{f.games === 1 ? "" : "s"}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );

  return (
    <section className="bg-card border border-border rounded-lg overflow-hidden"
             data-testid="does-it-land">
      <div className="px-4 py-3 border-b border-border flex items-center gap-2 flex-wrap">
        <Swords className="h-4 w-4 text-primary" />
        <h3 className="font-head font-semibold text-sm">
          Does {line ? `${line}+` : "it"} land?
        </h3>
        <div className="ml-auto flex rounded-md bg-secondary p-0.5">
          {sides.map(([k, label]) => (
            <button key={k} data-testid={`land-side-${k}`} onClick={() => setSide(k)}
              className={`text-[11px] px-2 py-1 rounded transition-colors max-w-[110px] truncate ${
                side === k ? "bg-primary text-primary-foreground font-medium"
                           : "text-muted-foreground"}`}>
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* THE RUNG, AS A CHOICE. One row, full width, under the side switch rather than
          beside it: on a phone a second control in that header wrapped into a third line
          and pushed the evidence below the fold. A rung with no price is still offered —
          it is still a bet somebody might be arguing about — but it says so, because the
          whole reason to climb the ladder is the price at the top of it. */}
      {choices.length > 1 && (
        <div className="px-4 py-2 border-b border-border flex items-center gap-2 flex-wrap"
             data-testid="land-lines">
          <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
            Line
          </span>
          <div className="flex rounded-md bg-secondary p-0.5 flex-wrap">
            {choices.map((c) => (
              <button key={c.rung} data-testid={`land-line-${c.rung}`}
                onClick={() => setWantedLine(c.rung)}
                title={c.market?.book_odds != null
                  ? `${c.label} at ${c.market.book_odds.toFixed(2)}`
                  : `${c.label} — no price on the board`}
                className={`text-[11px] px-2 py-1 rounded transition-colors font-mono-data ${
                  line === c.rung ? "bg-primary text-primary-foreground font-medium"
                                  : "text-muted-foreground"}`}>
                {c.label}
              </button>
            ))}
          </div>
          {/* The price of the rung being argued about, so the two halves of the decision —
              is it likely, and is it paying — are never on separate screens. */}
          <span className="ml-auto text-[11px] font-mono-data text-muted-foreground">
            {market?.book_odds != null
              ? <>book <span className="text-foreground">{market.book_odds.toFixed(2)}</span></>
              : "no price"}
            {market?.ev != null && market?.book_odds != null && (
              <span className={market.ev > 0 ? " text-tone-strong-fg" : " text-tone-under-fg"}>
                {" "}{market.ev > 0 ? "+" : ""}{market.ev.toFixed(1)}%
              </span>
            )}
          </span>
        </div>
      )}

      {/* WHAT THE RECORD AT THIS RUNG IS MADE OF. Sits under the picker and above the two
          columns, because it moves with the rung and the columns argue about it. */}
      {breakdown && (
        <div className="px-4 py-3 border-b border-border" data-testid="miss-reasons">
          <div className="flex items-baseline gap-2 flex-wrap">
            <span className="font-mono-data text-sm text-foreground">
              {breakdown.hits}/{breakdown.n}
            </span>
            <span className="text-[11px] text-muted-foreground">
              landed at {line}+ in the games shown above
            </span>
          </div>

          {/* THE MISSES, NAMED. A reason that repeats every week and one that needed a
              3-0 are different risks, and the count is the only way to tell them apart. */}
          {breakdown.reasons.length > 0 && (
            <ul className="mt-2 flex flex-col gap-1">
              {/* ONLY THE LEADING REASON IS EXPLAINED. Five reasons with a sentence each
                  ran to eleven lines on a phone and pushed the two columns — the actual
                  argument — off the bottom of the screen. The counts carry the finding;
                  the sentence is worth one slot, and it goes to the one that happened
                  most. The rest keep their labels, which are written to stand alone. */}
              {breakdown.reasons.map((r, i) => (
                <li key={r.key} className="text-[11px] text-muted-foreground leading-snug"
                    data-testid={`miss-${r.key}`}>
                  <span className="font-mono-data text-foreground">{r.n}</span>
                  {" "}<span className="text-foreground">{r.label}</span>
                  {i === 0 && <>{" — "}{r.blurb}</>}
                </li>
              ))}
            </ul>
          )}

          {/* AND THE SPLIT THAT BEARS ON THIS GAME. The panel already projects the chance
              of each half-time state; beside it, a record by state stops being trivia. */}
          {byState && (
            <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1" data-testid="by-state">
              {byState.map((s) => (
                <span key={s.state} className="text-[11px] text-muted-foreground"
                      data-testid={`state-${s.state}`}>
                  <span className="uppercase tracking-wider text-[10px]">
                    {s.state === "trailing" ? "behind" : s.state === "leading" ? "ahead" : "level"}
                  </span>{" "}
                  {/* n: 0 prints a dash, never 0% — "they have never been behind at the
                      break" and "they never score from behind" must not render alike. */}
                  <span className="font-mono-data text-foreground">
                    {s.n ? `${s.hits}/${s.n}` : "–"}
                  </span>
                </span>
              ))}
            </div>
          )}

          {verdict && (
            <p className="mt-2 text-[11px] leading-relaxed" data-testid="state-verdict">
              <span className={verdict.direction === "better"
                ? "text-tone-strong-fg" : "text-tone-under-fg"}>
                {Math.round(verdict.chance * 100)}% to be{" "}
                {verdict.state === "trailing" ? "behind"
                  : verdict.state === "leading" ? "ahead" : "level"} at the break
              </span>
              <span className="text-muted-foreground">
                {" "}— and they have landed {line}+ in {verdict.hits} of {verdict.n} from
                there, {verdict.direction} than their record overall.
              </span>
            </p>
          )}
        </div>
      )}

      {empty ? (
        <p className="px-4 py-3.5 text-xs text-muted-foreground" data-testid="land-empty">
          Nothing either way at {line}+ — the record, the defence and the projection are all
          middling at this rung. Try another line.
        </p>
      ) : (
      <div className="px-4 py-3.5 flex flex-col sm:flex-row gap-4">
        {column(panel.for,
                { head: "text-tone-strong-fg",
                  box: "border-tone-strong/30 bg-tone-strong/5" },
                "Works for it", "land-for")}
        {column(panel.against,
                { head: "text-tone-under-fg",
                  box: "border-tone-under/30 bg-tone-under/5" },
                "Works against it", "land-against")}
      </div>
      )}
      {/* Said once, on the panel that most invites the opposite reading. */}
      <p className="px-4 pb-3 text-[11px] text-muted-foreground">
        Reasons, not a verdict — they are not weighed against each other, because an ordering
        of this evidence was measured and did not rank.
        {/* NOTHING DISAPPEARS WITHOUT SAYING SO. The cards rows are held back on a normal
            fixture, and a panel that quietly drops evidence is making a judgement in
            secret — the same reasoning the angle-thread job states for its long rungs. */}
        {hidden > 0 && (
          <span data-testid="cards-hidden">
            {" "}{hidden} card and referee {hidden === 1 ? "row is" : "rows are"} held back:
            neither side's discipline, nor their last meeting, says this is a card game.
          </span>
        )}
      </p>
    </section>
  );
}


