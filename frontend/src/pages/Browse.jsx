import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { Loader2, ChevronRight, Flame, TrendingUp, TrendingDown, Globe, Search, X }
  from "lucide-react";
import { api } from "@/lib/api";
import { kickoffLabel } from "@/lib/kickoff";
import { flagFor } from "@/lib/countryFlag";
import ErrorBoundary from "@/components/ErrorBoundary";
import StarButton from "@/components/StarButton";
import TeamStar from "@/components/TeamStar";
import { flattenGames, byDay, dayIsOpen } from "@/lib/browseOrder";
import { streakClaim } from "@/lib/fixtureStreaks";
import { filterTree, totalOf, leagueChips, emptyReason, dayChips }
  from "@/lib/browseFilter";
import ShareButtons from "@/components/ShareButtons";
import { roundsOf, roundPost, roundWindow, roundName, roundRow,
         ROUND_MAX_ROWS, ROUND_MIN_GAMES, ROUND_SPAN_DAYS } from "@/lib/leagueRound";

/**
 * The front door: what is on, and where.
 *
 * EVERY OTHER BOARD ANSWERS "WHAT SHOULD I BET", which assumes the reader has already
 * decided to be shown a selection. The site opened on one of those, and a visitor who
 * simply wanted to look up a game had to work out which of five screens was the index.
 * This is the index, in the shape football is organised in: country, competition, games.
 *
 * IT EXPANDS IN PLACE RATHER THAN NAVIGATING. Comparing England with Norway means having
 * both open at once, which a page per league cannot do — and the back button is not a
 * browsing tool. Everything is in one payload, so opening a row costs nothing.
 *
 * THE FILTER REMOVES GAMES, it does not restyle them. "Streaks" and "Trends" are shorter
 * lists, and the counts beside every country and league follow the filter — a league
 * reading "12" that opens to two is worse than one reading two, because the count is what
 * a reader decides to open on.
 *
 * OPEN SECTIONS ARE TINTED, not only chevron-rotated. With eight countries expanded the
 * chevrons are the only thing saying where one open block ends and the next begins, and a
 * 90° rotation is a poor edge to find while scrolling. A lifted background gives the open
 * block a body, so the header you are looking at belongs to something visible.
 *
 * A ROW CARRIES BOTH BOOKMARKS. Starring the fixture and following a club are different
 * intentions — one is spent when the game kicks off and the other is not — so the row
 * offers the star once and the bell once per side. Different icons on purpose; see
 * TeamStar's note.
 *
 * SEARCH AND THE BADGE ROW NARROW THE SAME TREE, in the browser, before either order
 * renders. The country tree is the right shape for browsing and the wrong one for
 * arriving with something in mind: finding Cottbus meant knowing Germany, opening it,
 * knowing it is 2. Bundesliga, then opening that. browseFilter.js has the argument, and
 * the rule it is most at risk of breaking — every count is rebuilt from what survived.
 *
 * TWO ORDERS, ONE PAYLOAD. Country order answers "what is on in England"; time order
 * answers "what is on today, and what is next", and neither is a worse version of the
 * other — they are the two ways anybody reads a fixture list. The toggle re-groups what
 * is already in the browser rather than asking the server again, so it is instant and
 * cannot disagree with itself: both orders are the same games, filtered the same way.
 */

const DAYS = [3, 7, 14, 28];

const ORDERS = [
  { v: "country", label: "By country" },
  { v: "time", label: "By time" },
  // A THIRD READING OF THE SAME PAYLOAD. Country answers "what is on in England", time
  // answers "what is on today", and this one answers "a whole division is on inside four
  // days — what is the post". See leagueRound.js for why it clusters by date rather than
  // by the provider's round label.
  { v: "round", label: "By round" },
];

// How long a run has to be to keep a game on the Streaks list. Five is a run; nine is a
// story, and on a busy weekend the difference between them is the difference between a
// list to read and a list to scan.
//
// THE FLOOR IS FIVE AND THE CEILING IS TEN, matching the server, which clamps anyway.
// Below five a "run" is three games, which is what a side does by accident; above ten
// the filter stops being a filter and becomes a search for nothing, and an empty page
// looks exactly like a broken one.
const RUNS = [5, 6, 7, 8, 9, 10];

/**
 * The flag for a country row.
 *
 * DERIVED FROM A LEAGUE ID, NOT THE COUNTRY NAME, because that is what countryFlag.js is
 * keyed on and its note says why: ids carry a stable three-letter country prefix, while
 * names collide across borders. A second lookup keyed on the name would be a second map
 * to keep in step, and the one it disagreed with would be the one nobody tested.
 *
 * The backend sorts cups last, so leagues[0] is a domestic competition wherever one
 * exists — and where none does, the group IS the European competitions and the trophy
 * countryFlag returns for them is the right badge anyway.
 */
const countryFlag = (country) => flagFor(country?.leagues?.[0]?.league_id || "");

/** "Sat 11 Oct", and "Today" / "Tomorrow" where that is friendlier to scan. */
const dayChipLabel = (iso) => {
  const d = new Date(`${iso}T12:00:00`);
  const today = new Date();
  const diff = Math.round((d - new Date(today.getFullYear(), today.getMonth(), today.getDate(), 12))
                          / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
};

const SHOWS = [
  { v: "all", label: "All games",
    blurb: "Every fixture in the window." },
  { v: "streaks", label: "Streaks",
    blurb: "Games with a run going in — corners won, conceded or the match total, over "
         + "or under — at a line a full corner a game clear of what the division does. "
         + "Raise the run to shorten the list." },
  { v: "trends", label: "Trends",
    blurb: "Games where a side's corners won or conceded have moved two and a half a "
         + "game or more from their own season rate over their last three." },
];

/** Home / Away / Overall, so "5 in a row" says which five. */
const VENUE_TAG = { home: "Home", away: "Away", overall: "Overall" };

/**
 * A run as a phrase, from fixtureStreaks so the two screens cannot word it differently.
 *
 * "6+" ALONE IS AMBIGUOUS across three subjects — six of their own corners, six in the
 * match, or six conceded are different claims and the row was printing them
 * identically. Worse than ambiguous on a conceded run: "Arsenal under 4" reads as
 * Arsenal winning under four, when it means Arsenal SHIPPING under four, which is the
 * opposite side of the same game. fixtureStreaks had already fixed exactly this for the
 * fixture panel and said so in a comment; the browse row reproduced it anyway, and I
 * wrote in the commit that the team name "carries enough context to guess". It does not.
 */
const claimOf = (r) => streakClaim({ team: r.team, subject: r.subject,
                                     label: r.line_label });

const TrendMark = ({ direction }) =>
  direction === "up"
    ? <TrendingUp className="h-3.5 w-3.5 text-tone-strong-fg" />
    : <TrendingDown className="h-3.5 w-3.5 text-amber-400" />;

/**
 * One fixture.
 *
 * TAPPING IT OPENS A PREVIEW, NOT THE FIXTURE PAGE. The row is a summary of a summary —
 * one run out of maybe five, and a "+3 more" that names things it will not show you.
 * Acting on that meant loading a whole fixture page per game, and most of those loads
 * ended in going back. The third drawer answers "is this worth opening" out of the
 * payload already in the browser, and the fixture page is one deliberate click further.
 *
 * SO THE ROW NO LONGER NAVIGATES. That is a change to behaviour people have learned, and
 * it is the point rather than a side effect: a row that both expands and navigates would
 * have to pick one for the tap, and the whole complaint was that the tap was too costly.
 *
 * A DIV WITH role="button", NOT A BUTTON, because it contains several of its own — the
 * fixture star, a bell per side, and the open link. A button inside a button is invalid
 * markup that the HTML parser silently unnests, which is a strange way to find out.
 */
function Game({ game, onOpen, showWhere = false }) {
  // STATE LIVES HERE, not in the board. Nothing above a row needs to know which rows
  // are open, there is no rule that only one may be, and threading it through Country
  // and League and Day would be three components carrying a value none of them reads.
  // Keyed on fixture_id by the caller, so React keeps it across re-renders and drops
  // it when the filter changes the list — which is the behaviour wanted either way.
  const [open, setOpen] = useState(false);
  const onToggle = () => setOpen((o) => !o);
  const runs = game.streaks || [];
  const trends = game.trends || [];
  return (
    <div
      role="button"
      aria-expanded={open}
      tabIndex={0}
      onClick={onToggle}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onToggle(); }
      }}
      data-testid={`browse-game-${game.fixture_id}`}
      data-open={open ? "1" : "0"}
      className={`w-full text-left px-3 py-2.5 rounded-md cursor-pointer
                  transition-colors border ${
        open ? "bg-secondary/70 border-border"
             : "border-transparent hover:bg-secondary/60 hover:border-border"}`}
    >
      {/* items-center, not items-baseline: the star and the bells are buttons, and a
          button has no text baseline to align to, so they floated a few pixels high. */}
      <div className="flex items-center gap-1.5 flex-wrap">
        <StarButton fixtureId={game.fixture_id} />
        {/* ONLY IN TIME ORDER. Under a country header the flag would be the same badge
            repeated down the page, saying nothing; pulled out of that tree it is the
            fastest way to tell a Championship game from a Brazilian one. */}
        {showWhere && (
          <span className="text-sm leading-none shrink-0" title={game.country}
                data-testid="browse-game-flag" aria-hidden="true">
            {flagFor(game.league_id || "")}
          </span>
        )}
        <span className="text-sm font-medium">{game.home}</span>
        {game.home_team_id && (
          <TeamStar teamId={game.home_team_id} teamName={game.home} />
        )}
        <span className="text-[11px] text-muted-foreground">v</span>
        <span className="text-sm font-medium">{game.away}</span>
        {game.away_team_id && (
          <TeamStar teamId={game.away_team_id} teamName={game.away} />
        )}
        <span className="ml-auto text-[11px] text-muted-foreground font-mono-data">
          {kickoffLabel(game.date)}
        </span>
        <ChevronRight className={`h-3.5 w-3.5 shrink-0 transition-transform ${
                                  open ? "rotate-90 text-primary"
                                       : "text-muted-foreground/50"}`} />
      </div>
      {showWhere && (
        <div className="text-[10px] text-muted-foreground uppercase tracking-wider mt-0.5 pl-7">
          {game.country} · {game.league_name}
          {game.is_cup && <span className="ml-1 normal-case tracking-normal">(cup)</span>}
        </div>
      )}
      {/* WHY THIS ROW IS ON A FILTERED LIST, in one line. Surviving a filter is not a
          reason; the run or the direction of travel is. COLLAPSED ONLY — once the panel
          is open it would be the first row of it, said twice. */}
      {!open && (game.streak || trends.length > 0) && (
        <div className="flex items-center gap-3 flex-wrap mt-1">
          {game.streak && (
            <span className="flex items-center gap-1 text-[11px] text-tone-streak-fg">
              <Flame className="h-3 w-3" />
              {claimOf(game.streak)} · {game.streak.run} in a row
              {/* WHICH FIVE. A run reported without its venue reads as home form when it
                  is overall form, which is a claim the page would be making up — and it
                  was made up, in published posts, before the panel started labelling. */}
              <span className="text-muted-foreground">
                ({(VENUE_TAG[game.streak.venue] || "Overall").toLowerCase()})
              </span>
              {game.streak_count > 1 && (
                <span className="text-muted-foreground">+{game.streak_count - 1} more</span>
              )}
            </span>
          )}
          {trends.map((t) => (
            <span key={`${t.team}-${t.subject}`}
                  className="flex items-center gap-1 text-[11px] text-muted-foreground">
              <TrendMark direction={t.direction} />
              {t.team} {t.label || "corners"} {t.direction}
              <span className="font-mono-data opacity-70">
                {t.recent?.toFixed ? t.recent.toFixed(1) : t.recent}
                {" v "}
                {t.season?.toFixed ? t.season.toFixed(1) : t.season}
              </span>
            </span>
          ))}
        </div>
      )}

      {/* THE PREVIEW. Everything the browse payload already knows about this game, which
          is every run rather than the best one, and every trend with its two numbers. No
          request is made to open it — that is the entire point. */}
      {open && (
        <div className="mt-2 pt-2 border-t border-border/60 space-y-2"
             data-testid={`browse-preview-${game.fixture_id}`}>
          {runs.length > 0 ? (
            <div className="space-y-1">
              {runs.map((r) => (
                /* EVERY PIECE whitespace-nowrap, so a narrow screen breaks BETWEEN the
                   parts of the claim and never inside one. Without it a phone rendered
                   "corners 8+" and "8 in a row" split across lines, which is four
                   fragments where there were two facts. */
                <div key={`${r.team}-${r.subject}-${r.direction}-${r.line}-${r.venue}`}
                     className="flex items-baseline gap-x-2 gap-y-0.5 flex-wrap text-[11px]">
                  <Flame className="h-3 w-3 shrink-0 text-tone-streak-fg translate-y-0.5" />
                  <span className="text-tone-streak-fg font-medium whitespace-nowrap">
                    {claimOf(r)}
                  </span>
                  <span className="font-mono-data whitespace-nowrap">{r.run} in a row</span>
                  <span className="text-muted-foreground whitespace-nowrap">
                    ({(VENUE_TAG[r.venue] || "Overall").toLowerCase()})
                  </span>
                  {/* HOW UNUSUAL, not just how long. A run says nothing without the
                      division it happened in — that is the whole bar it had to clear. */}
                  {typeof r.margin === "number" && (
                    <span className="ml-auto text-muted-foreground font-mono-data
                                     whitespace-nowrap">
                      {r.margin > 0 ? `+${r.margin.toFixed(1)}` : r.margin.toFixed(1)} v division
                    </span>
                  )}
                </div>
              ))}
              {game.streak_count > runs.length && (
                <p className="text-[10px] text-muted-foreground pl-5">
                  and {game.streak_count - runs.length} more on the fixture page
                </p>
              )}
            </div>
          ) : (
            <p className="text-[11px] text-muted-foreground">No live run into this one.</p>
          )}

          {trends.length > 0 && (
            <div className="space-y-1">
              {trends.map((t) => (
                <div key={`${t.team}-${t.subject}`}
                     className="flex items-baseline gap-x-2 gap-y-0.5 flex-wrap text-[11px]
                                text-muted-foreground">
                  <span className="shrink-0 translate-y-0.5">
                    <TrendMark direction={t.direction} />
                  </span>
                  <span className="text-foreground whitespace-nowrap">{t.team}</span>
                  <span className="whitespace-nowrap">{t.label || "corners"} {t.direction}</span>
                  <span className="ml-auto font-mono-data whitespace-nowrap">
                    {t.recent?.toFixed ? t.recent.toFixed(1) : t.recent} recent
                    {" v "}
                    {t.season?.toFixed ? t.season.toFixed(1) : t.season} season
                  </span>
                </div>
              ))}
            </div>
          )}

          {/* THE DELIBERATE CLICK. stopPropagation because the row itself now toggles,
              and a link that collapsed the panel under you on the way out would be a
              strange way to leave. */}
          <button
            onClick={(e) => { e.stopPropagation(); onOpen(); }}
            data-testid={`browse-open-${game.fixture_id}`}
            className="inline-flex items-center gap-1 text-[11px] text-primary
                       hover:underline font-medium">
            Open full fixture
            <ChevronRight className="h-3 w-3" />
          </button>
        </div>
      )}
    </div>
  );
}

function League({ league, open, onToggle }) {
  const navigate = useNavigate();
  return (
    <div className={`border-t border-border/60 transition-colors ${
                     open ? "bg-secondary/40" : ""}`}
         data-open={open ? "1" : "0"}>
      <button
        onClick={onToggle}
        data-testid={`browse-league-${league.league_id}`}
        className={`w-full flex items-center gap-2 px-3 py-2.5 text-left transition-colors ${
          open ? "bg-secondary/80" : "hover:bg-secondary/40"}`}
      >
        <ChevronRight className={`h-3.5 w-3.5 transition-transform ${
                                  open ? "rotate-90 text-primary" : "text-muted-foreground"}`} />
        <span className="text-sm">{league.name}</span>
        {league.tier > 1 && (
          <span className="text-[10px] text-muted-foreground font-mono-data">T{league.tier}</span>
        )}
        {league.is_cup && (
          <span className="text-[10px] px-1.5 py-0.5 rounded border border-border
                           text-muted-foreground">cup</span>
        )}
        <span className="ml-auto font-mono-data text-xs text-muted-foreground">
          {league.count}
        </span>
      </button>
      {open && (
        <div className="px-2 pb-2 space-y-0.5">
          {/* AN EMPTY LEAGUE IS KEPT AND SAYS SO. Dropping it would reshuffle the list
              every time the filter changed, moving the row you were about to tap. */}
          {league.count === 0
            ? <p className="px-3 py-2 text-[11px] text-muted-foreground">
                Nothing matches this filter here.
              </p>
            : league.games.map((g) => (
                <Game key={g.fixture_id} game={g}
                      onOpen={() => navigate(`/fixture/${g.fixture_id}`)} />
              ))}
        </div>
      )}
    </div>
  );
}

function Country({ country, open, onToggle, openLeagues, toggleLeague,
                   forceOpen = false }) {
  return (
    <section className={`bg-card border rounded-lg overflow-hidden transition-colors ${
                         open ? "border-primary/30" : "border-border"}`}
             data-testid={`browse-country-${country.country}`}
             data-open={open ? "1" : "0"}>
      {/* FULL bg-secondary, not a fraction of it. The tokens are four points of lightness
          apart (card 9%, secondary 13%) and the first attempt at 60% alpha landed inside
          two — which is to say invisible, which is to say it did not do the one thing it
          was added for. Rendered and looked at, which is how that was found. */}
      <button
        onClick={onToggle}
        className={`w-full flex items-center gap-2.5 px-4 py-3 text-left transition-colors ${
          open ? "bg-secondary" : "hover:bg-secondary/40"}`}
      >
        <ChevronRight className={`h-4 w-4 transition-transform ${
                                  open ? "rotate-90 text-primary" : "text-muted-foreground"}`} />
        <span className="text-base leading-none" aria-hidden="true">{countryFlag(country)}</span>
        <span className="font-head font-semibold text-sm">{country.country}</span>
        <span className="text-[11px] text-muted-foreground">
          {country.leagues.length} competition{country.leagues.length === 1 ? "" : "s"}
        </span>
        <span className="ml-auto font-mono-data text-sm text-primary">{country.count}</span>
      </button>
      {open && country.leagues.map((l) => (
        <League key={l.league_id} league={l}
                open={forceOpen || !!openLeagues[l.league_id]}
                onToggle={() => toggleLeague(l.league_id)} />
      ))}
    </section>
  );
}

/**
 * One day of a time-ordered list.
 *
 * SAME SECTION, SAME TINT as a country, because it is the same kind of thing — a
 * collapsible block of games — and two collapsible blocks that behave differently on one
 * page is a thing a reader has to learn rather than recognise.
 */
function Day({ day, games, open, onToggle }) {
  const navigate = useNavigate();
  return (
    <section className={`bg-card border rounded-lg overflow-hidden transition-colors ${
                         open ? "border-primary/30" : "border-border"}`}
             data-testid={`browse-day-section-${day}`}
             data-open={open ? "1" : "0"}>
      <button
        onClick={onToggle}
        className={`w-full flex items-center gap-2.5 px-4 py-3 text-left transition-colors ${
          open ? "bg-secondary" : "hover:bg-secondary/40"}`}
      >
        <ChevronRight className={`h-4 w-4 transition-transform ${
                                  open ? "rotate-90 text-primary" : "text-muted-foreground"}`} />
        <span className="font-head font-semibold text-sm">{dayChipLabel(day)}</span>
        <span className="text-[11px] text-muted-foreground font-mono-data">{day}</span>
        <span className="ml-auto font-mono-data text-sm text-primary">{games.length}</span>
      </button>
      {open && (
        <div className="px-2 pb-2 pt-1 space-y-0.5 bg-secondary/40">
          {games.map((g) => (
            <Game key={g.fixture_id} game={g} showWhere
                  onOpen={() => navigate(`/fixture/${g.fixture_id}`)} />
          ))}
        </div>
      )}
    </section>
  );
}

/**
 * One league round: a division's games inside three or four days, and the post about it.
 *
 * THE SHARE BUTTONS ARE OUTSIDE THE TOGGLE, not inside the header button. A button
 * containing buttons is invalid markup the parser silently unnests — Game's own note says
 * so — and here it would also mean tapping Share collapsed the card underneath the
 * composer that just opened.
 *
 * AND THEY ARE REACHABLE WITHOUT EXPANDING, which is why the header carries the counts.
 * The whole point of this view is to post before kick-off; making that two taps behind a
 * drawer would be the browse row's old problem again.
 *
 * THE ROWS CARRY KICK-OFF TIMES HERE AND NOT IN THE POST. On screen there is room and the
 * time is what decides whether a game is still live to bet; in a post each one costs about
 * ten characters, which is a whole row of the four that fit — and the header's window plus
 * the link cover it. roundRow takes the formatter as an argument for exactly that reason
 * rather than deciding for both.
 */
function Round({ round, open, onToggle, shareUrl }) {
  const navigate = useNavigate();
  const rows = round.rows || [];
  const window_ = roundWindow(round);
  const games = round.games.length;
  return (
    <section className={`bg-card border rounded-lg overflow-hidden transition-colors ${
                         open ? "border-primary/30" : "border-border"}`}
             data-testid={`browse-round-${round.key}`}
             data-open={open ? "1" : "0"}>
      <div className={`flex items-center gap-2.5 px-4 py-3 transition-colors ${
                        open ? "bg-secondary" : ""}`}>
        <button onClick={onToggle} aria-expanded={open}
          data-testid={`browse-round-toggle-${round.key}`}
          className="flex items-center gap-2.5 text-left min-w-0 flex-1">
          <ChevronRight className={`h-4 w-4 shrink-0 transition-transform ${
                                    open ? "rotate-90 text-primary"
                                         : "text-muted-foreground"}`} />
          <span className="text-sm leading-none shrink-0" aria-hidden="true">
            {flagFor(round.league_id)}
          </span>
          <span className="min-w-0">
            {/* WRAPS, NOT TRUNCATES. At 390px "Championship, Round 12" clipped to
                "Championship, Roun…" — losing the round NUMBER, which is the half a
                reader is checking. There is room below; there is none to the right. */}
            <span className="font-head font-semibold text-sm block">
              {roundName(round)}
            </span>
            <span className="text-[11px] text-muted-foreground font-mono-data">
              {games} {games === 1 ? "game" : "games"}
              {window_ && ` · ${window_}`}
              {/* RUNS, NOT GAMES, and said separately. Nine games with four runs worth
                  naming is two numbers, and collapsing them would either undersell the
                  card or overstate the angles. */}
              {` · ${rows.length} with a run`}
            </span>
          </span>
        </button>
        <ShareButtons
          className="shrink-0"
          text={roundPost({ round })(ROUND_MAX_ROWS)}
          buildX={roundPost({ round })}
          xRows={ROUND_MAX_ROWS}
          url={shareUrl}
        />
      </div>
      {open && (
        <div className="px-2 pb-2 pt-1 space-y-0.5 bg-secondary/40">
          {/* THE RUNS FIRST, because they are what the post is made of and what decides
              whether this round is worth posting at all. */}
          {rows.length > 0 && (
            <ul className="px-2 py-1 space-y-1" data-testid="browse-round-rows">
              {rows.map((r) => (
                <li key={`${r.fixture_id}-${r.subject}-${r.line}-${r.venue}`}>
                  <button onClick={() => navigate(`/fixture/${r.fixture_id}`)}
                    className="text-left text-[11px] text-tone-streak-fg hover:underline
                               flex items-center gap-1 flex-wrap">
                    <Flame className="h-3 w-3 shrink-0" />
                    <span className="whitespace-nowrap">{claimOf(r)}</span>
                    <span className="whitespace-nowrap">· {r.run} in a row</span>
                    <span className="text-muted-foreground whitespace-nowrap">
                      ({(VENUE_TAG[r.venue] || "Overall").toLowerCase()})
                    </span>
                    <span className="text-muted-foreground whitespace-nowrap">
                      v {r.opponent}
                    </span>
                    <span className="text-muted-foreground font-mono-data whitespace-nowrap">
                      {kickoffLabel(r.date)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {!rows.length && (
            /* A FULL CARD AND NOTHING RUNNING INTO IT IS A REAL ANSWER, and the honest
               one. Rendered blank it would look like a load that failed. */
            <p className="px-2 py-2 text-[11px] text-muted-foreground">
              A full card, and no run of five or more going into any of it. Lower the run
              filter, or post the fixtures rather than an angle.
            </p>
          )}
          {/* NO FIXTURE LIST HERE, AND THAT IS THE SECOND DRAFT. The card first repeated
              every game underneath the runs — so each run was printed twice on one
              screen, once in the list the post is made of and again on its own row. The
              rest of this page is two orders that already list fixtures properly, and a
              round card's job is the post and the button; one tap reaches the games in
              the shape built for reading them. Only visible by rendering it. */}
          <a href={`/?order=country&league=${encodeURIComponent(round.league_id)}`}
             onClick={(e) => {
               e.preventDefault();
               navigate(`/?order=country&league=${encodeURIComponent(round.league_id)}`);
             }}
             data-testid={`browse-round-all-${round.key}`}
             className="block px-2 py-2 text-[11px] text-primary hover:underline">
            See all {games} {games === 1 ? "game" : "games"} →
          </a>
        </div>
      )}
    </section>
  );
}

function BrowseBoard() {
  const [params, setParams] = useSearchParams();
  const show = SHOWS.some((s) => s.v === params.get("show")) ? params.get("show") : "all";
  const days = DAYS.includes(Number(params.get("days"))) ? Number(params.get("days")) : 7;
  // One date inside the window, as YYYY-MM-DD in London. Empty means the whole window.
  const day = /^\d{4}-\d{2}-\d{2}$/.test(params.get("day") || "") ? params.get("day") : "";
  // THE ORDER IS IN THE URL, unlike which rows you have expanded, because it is a way of
  // reading the page rather than a position in it — the thing you would want back on the
  // next visit, and the thing you would send somebody.
  const order = ORDERS.some((o) => o.v === params.get("order")) ? params.get("order")
                                                                : "country";
  const minRun = RUNS.includes(Number(params.get("run"))) ? Number(params.get("run")) : 5;
  // SEARCH AND THE PICKED LEAGUE LIVE IN THE URL, like the other ways of reading the
  // page. "the Championship this week" is the single most shareable thing here, and a
  // reload that threw it away would be the one state nobody could send anybody.
  const q = params.get("q") || "";
  const league = params.get("league") || "";
  // Open rows live in component state rather than the URL: which countries you have
  // expanded is a reading position, not a thing to share or to restore a week later.
  const [openCountries, setOpenCountries] = useState({});
  const [openLeagues, setOpenLeagues] = useState({});
  const [openDays, setOpenDays] = useState({});
  const [openRounds, setOpenRounds] = useState({});
  // ROUND ORDER ALWAYS ASKS FOR THE WHOLE CARD. `show=streaks` drops the games with no
  // run, and a round card's headline number is how much of the division is ON — so under
  // that filter it would read "6 games" of a nine-game round, and the post built from it
  // would say so in public. The runs are attached to every game regardless of `show`, so
  // asking for all of them costs nothing and is the only count that is true.
  const roundMode = order === "round";

  const setBoth = (patch) => {
    const next = new URLSearchParams(params);
    Object.entries(patch).forEach(([k, v]) => {
      if (v === "" || v === null || v === undefined) next.delete(k);
      else next.set(k, String(v));
    });
    setParams(next, { replace: true });
  };
  const set = (k, v) => setBoth({ [k]: v });

  const asked = roundMode ? "all" : show;
  const { data, isLoading, error } = useQuery({
    queryKey: ["browse", days, asked, day, minRun],
    queryFn: () => api.browse({ days, show: asked, min_run: minRun,
                                ...(day ? { day } : {}) }),
    // See the note in Projections.jsx: the v5 spelling. `keepPreviousData: true` is not
    // an option in this version and was silently doing nothing, so changing the day or
    // the filter blanked the home page's board before the new one arrived.
    placeholderData: keepPreviousData,
  });

  const blurb = SHOWS.find((s) => s.v === show)?.blurb;
  // NARROWED BEFORE EITHER ORDER IS BUILT, so search and the badges behave identically
  // by country and by time, and the counts both orders print come from one place.
  const countries = filterTree(data?.countries, { q, league });
  const filtering = Boolean(q.trim() || league);
  const total = filtering ? totalOf(countries) : (data?.total ?? 0);
  // THE CHIPS COME FROM THE UNFILTERED TREE. Built from the narrowed one they would
  // vanish as you typed, leaving no way back to the league you had picked — the control
  // would delete itself the moment it was used.
  const chips = leagueChips(data?.countries);
  const pickedName = chips.find((x) => x.league_id === league)?.name || "";
  // Regrouped from the payload already in hand, so the toggle is instant and the two
  // orders cannot disagree about which games are on. See browseOrder.js.
  const timeline = order === "time" ? byDay(flattenGames(countries)) : [];
  // Built from the NARROWED tree, so the search box and the badge row work here too —
  // "the Championship round" is one tap and one of the most shareable states on the page.
  const rounds = roundMode ? roundsOf(countries, { minRun }) : [];
  /**
   * Where a shared round card points.
   *
   * BUILT ON "/", BECAUSE THAT IS WHERE THIS PAGE LIVES. The first version linked to
   * "/browse?order=round&league=…", which does not exist: App.js routes Browse at the
   * root and sends everything unmatched to "/" with a `replace`, so the query died with
   * the redirect. A reader would have landed on the unfiltered home page — the worst kind
   * of broken link, because it looks like it worked. Caught by driving the page, not by
   * reading it, and the same redirect is why the harness has to open "/?order=round".
   *
   * IT NAMES THE LEAGUE rather than reusing the current address. The card is about one
   * competition's round; the address bar may hold a search, a day and a run filter that
   * are nobody else's business and would narrow what the reader sees for reasons the post
   * never mentions.
   */
  const roundShareUrl = (round) => {
    const origin = typeof window !== "undefined" ? window.location.origin : "";
    const qs = new URLSearchParams({ order: "round", league: round.league_id,
                                     days: String(days) });
    return `${origin}/?${qs}`;
  };
  // Counted against what is actually showing — see dayChips. The server builds its
  // calendar before the day filter, which is right, and before the search, which was
  // offering "Wed 5" beside a list of one.
  const calendar = dayChips(countries, data?.calendar, { filtering, day });

  return (
    <div className="space-y-4" data-testid="browse-page">
      <div>
        <div className="flex items-center gap-2 text-primary mb-1">
          <Globe className="h-4 w-4" />
          <span className="font-mono-data text-xs tracking-widest uppercase">What's on</span>
        </div>
        <h1 className="font-head text-3xl sm:text-4xl font-bold tracking-tight">Fixtures</h1>
        <p className="text-sm text-muted-foreground mt-1 max-w-2xl">
          {order === "time"
            ? "Everything the model carries, in kick-off order. Today and tomorrow open; "
              + "the rest are a tap away."
            : roundMode
            ? "Whole divisions playing inside a few days, with the runs going into them "
              + "— ready to post before anything kicks off."
            : "Every competition the model carries, by country. Open one to see what is "
              + "coming up."}
        </p>
      </div>

      <div className="flex items-center gap-2 flex-wrap">
        <div className="flex rounded-md bg-secondary p-0.5">
          {ORDERS.map((o) => (
            <button key={o.v} onClick={() => set("order", o.v === "country" ? "" : o.v)}
              data-testid={`browse-order-${o.v}`}
              className={`text-xs px-3 py-1.5 rounded transition-colors ${
                order === o.v ? "bg-primary text-primary-foreground font-medium"
                              : "text-muted-foreground"}`}>
              {o.label}
            </button>
          ))}
        </div>
        {/* HIDDEN IN ROUND ORDER rather than left on and ignored. The query asks for the
            whole card there (see roundMode), so a Streaks button that visibly did nothing
            would be worse than no button — a control that lies about having an effect is
            how somebody concludes the page is broken. */}
        <div className={`flex rounded-md bg-secondary p-0.5 ${roundMode ? "hidden" : ""}`}>
          {SHOWS.map((s) => (
            <button key={s.v} onClick={() => set("show", s.v)}
              data-testid={`browse-show-${s.v}`}
              className={`text-xs px-3 py-1.5 rounded transition-colors ${
                show === s.v ? "bg-primary text-primary-foreground font-medium"
                             : "text-muted-foreground"}`}>
              {s.label}
            </button>
          ))}
        </div>
        <div className="flex rounded-md bg-secondary p-0.5">
          {DAYS.map((d) => (
            <button key={d} onClick={() => setBoth({ days: d, day: "" })}
              data-testid={`browse-days-${d}`}
              className={`text-xs px-2.5 py-1.5 rounded transition-colors ${
                days === d ? "bg-primary text-primary-foreground font-medium"
                           : "text-muted-foreground"}`}>
              {d}d
            </button>
          ))}
        </div>
        {/* ONLY ON STREAKS. It does nothing to "All games" or "Trends", and a control
            that is present but inert is a control people conclude is broken. */}
        {show === "streaks" && (
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-muted-foreground">run of</span>
            <div className="flex rounded-md bg-secondary p-0.5">
              {RUNS.map((n) => (
                <button key={n} onClick={() => set("run", n === 5 ? "" : n)}
                  data-testid={`browse-run-${n}`}
                  aria-pressed={minRun === n}
                  className={`text-xs px-2 py-1.5 rounded transition-colors ${
                    minRun === n ? "bg-primary text-primary-foreground font-medium"
                                 : "text-muted-foreground"}`}>
                  {n}+
                </button>
              ))}
            </div>
          </div>
        )}
        {data && (
          <span className="text-[11px] text-muted-foreground ml-auto font-mono-data">
            {total} game{total === 1 ? "" : "s"}
            {filtering && data.total !== total && (
              <span className="opacity-60"> of {data.total}</span>
            )}
          </span>
        )}
      </div>

      {/* SEARCH. Answers "where is this team", which the tree cannot: finding Cottbus
          meant knowing Germany, opening it, knowing it is 2. Bundesliga, then opening
          that. Filters the payload already in the browser, so it is instant. */}
      <div className="relative">
        <Search className="h-4 w-4 text-muted-foreground absolute left-3 top-1/2
                           -translate-y-1/2 pointer-events-none" />
        {/* type="text", NOT "search": the search type draws the browser's own clear
            button, which sat beside ours as a second × doing the same job. */}
        <input
          type="text"
          inputMode="search"
          value={q}
          onChange={(e) => set("q", e.target.value)}
          data-testid="browse-search"
          placeholder="Search a team, league or country"
          aria-label="Search fixtures"
          className="w-full bg-card border border-border rounded-md pl-9 pr-9 py-2
                     text-sm placeholder:text-muted-foreground
                     focus:outline-none focus:border-primary/50"
        />
        {q && (
          <button onClick={() => set("q", "")} data-testid="browse-search-clear"
            aria-label="Clear search"
            className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1 rounded
                       text-muted-foreground hover:text-foreground">
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {/* THE BADGE ROW. A dropdown of thirty-one competitions is a list you have to
          already know the answer in; these are one tap, and the flag does the work the
          name would need a sentence for. Busiest first — the row scrolls sideways and
          most of it is off screen, so the first few chips are the whole design. */}
      {chips.length > 1 && (
        <div className="flex gap-1.5 overflow-x-auto pb-1 -mx-1 px-1"
             data-testid="browse-leagues">
          <button onClick={() => set("league", "")} data-testid="browse-league-all"
            className={`shrink-0 text-xs px-3 py-1.5 rounded-md transition-colors ${
              !league ? "bg-primary text-primary-foreground font-medium"
                      : "bg-secondary text-muted-foreground"}`}>
            All leagues
          </button>
          {chips.map((c) => (
            <button key={c.league_id}
              onClick={() => set("league", c.league_id === league ? "" : c.league_id)}
              data-testid={`browse-league-chip-${c.league_id}`}
              aria-pressed={league === c.league_id}
              title={`${c.country} · ${c.name}`}
              className={`shrink-0 text-xs px-3 py-1.5 rounded-md transition-colors
                          flex items-center gap-1.5 whitespace-nowrap ${
                league === c.league_id ? "bg-primary text-primary-foreground font-medium"
                                       : "bg-secondary text-muted-foreground"}`}>
              <span aria-hidden="true">{flagFor(c.league_id)}</span>
              {c.name}
              {c.is_cup && <span className="opacity-60">cup</span>}
              <span className="font-mono-data opacity-70">{c.count}</span>
            </button>
          ))}
        </div>
      )}
      {/* ONE DAY, OR THE WHOLE WINDOW. The chips are built from the window BEFORE the day
          filter is applied, so picking Saturday still shows that Sunday has eleven on —
          a filter that hides what else exists makes you clear it to find out. */}
      {calendar.length > 1 && (
        <div className="flex gap-1.5 overflow-x-auto pb-1 -mx-1 px-1">
          <button onClick={() => set("day", "")} data-testid="browse-day-all"
            className={`shrink-0 text-xs px-3 py-1.5 rounded-md transition-colors ${
              !day ? "bg-primary text-primary-foreground font-medium"
                   : "bg-secondary text-muted-foreground"}`}>
            All {days}d
          </button>
          {calendar.map((c) => (
            <button key={c.day} onClick={() => set("day", c.day)}
              data-testid={`browse-day-${c.day}`}
              className={`shrink-0 text-xs px-3 py-1.5 rounded-md transition-colors
                          flex items-center gap-1.5 ${
                day === c.day ? "bg-primary text-primary-foreground font-medium"
                              : "bg-secondary text-muted-foreground"}`}>
              {dayChipLabel(c.day)}
              {c.count !== null && c.count !== undefined && (
                <span className="font-mono-data opacity-70">{c.count}</span>
              )}
            </button>
          ))}
        </div>
      )}
      {roundMode ? (
        <p className="text-[11px] text-muted-foreground">
          Competitions with {ROUND_MIN_GAMES}+ games inside {ROUND_SPAN_DAYS} days —
          a whole division playing at once. Soonest first, because the one worth posting
          is the one kicking off next. Each card shares as one post: the games ordered by
          the longest run going into them, which makes the same list the best games and
          the highest streaks. Nothing is posted for you.
        </p>
      ) : blurb ? (
        <p className="text-[11px] text-muted-foreground">{blurb}</p>
      ) : null}

      {isLoading && !data ? (
        <div className="flex items-center gap-2 text-muted-foreground text-sm py-8">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading fixtures…
        </div>
      ) : error ? (
        <p className="text-sm text-muted-foreground py-8">
          Could not load the fixture list. Try again in a moment.
        </p>
      ) : !countries.length ? (
        /* AN EMPTY PAGE IS AMBIGUOUS between "no such team", "nothing on in that
           league" and "the site is broken", and with two filters on at once a reader
           cannot tell which one emptied it. So it names what was typed, and offers the
           way out rather than leaving them to find it. */
        <div className="py-8 space-y-3" data-testid="browse-empty">
          <p className="text-sm text-muted-foreground">
            {filtering
              ? emptyReason({ q, league, leagueName: pickedName })
              : `Nothing ${day ? `on ${dayChipLabel(day)}` : `in the next ${days} days`} `
                + "matches this filter."}
          </p>
          {filtering && (
            <button onClick={() => setBoth({ q: "", league: "" })}
              data-testid="browse-clear-filters"
              className="text-xs text-primary hover:underline font-medium">
              Clear search and league
            </button>
          )}
        </div>
      ) : roundMode ? (
        !rounds.length ? (
          /* NOT AN EMPTY PAGE WITH NO EXPLANATION. "No rounds" is ambiguous between a
             quiet calendar, a window too short to contain one, and a search that
             narrowed to a single league playing twice — and the way out differs for
             each, so it says which filter to move. */
          <div className="py-8 space-y-3" data-testid="browse-rounds-empty">
            <p className="text-sm text-muted-foreground">
              No competition has {ROUND_MIN_GAMES} or more games inside{" "}
              {ROUND_SPAN_DAYS} days
              {day ? ` on ${dayChipLabel(day)}` : ` in the next ${days} days`}
              {filtering ? ", with this filter on" : ""}.
            </p>
            <p className="text-[11px] text-muted-foreground">
              A round is a whole division playing at once. Widen the window, or clear the
              day if one is picked — a single day can never hold a weekend.
            </p>
            {(filtering || day) && (
              <button onClick={() => setBoth({ q: "", league: "", day: "" })}
                data-testid="browse-rounds-clear"
                className="text-xs text-primary hover:underline font-medium">
                Clear the filters
              </button>
            )}
          </div>
        ) : (
          <div className="space-y-2" data-testid="browse-rounds">
            {rounds.map((r, i) => (
              <Round key={r.key} round={r} shareUrl={roundShareUrl(r)}
                open={openRounds[r.key] ?? i === 0}
                onToggle={() => setOpenRounds(
                  (o) => ({ ...o, [r.key]: !(o[r.key] ?? i === 0) }))} />
            ))}
          </div>
        )
      ) : order === "time" ? (
        <div className="space-y-2" data-testid="browse-timeline">
          {timeline.map((d, i) => (
            <Day key={d.day} day={d.day} games={d.games}
              open={filtering || dayIsOpen(openDays, d.day, i)}
              onToggle={() => setOpenDays(
                (o) => ({ ...o, [d.day]: !dayIsOpen(o, d.day, i) }))} />
          ))}
        </div>
      ) : (
        <div className="space-y-2">
          {/* A FILTERED TREE OPENS ITSELF. Search that returns a collapsed "England ▸"
              has not answered anything — it has moved the work one tap further away and
              hidden the result behind the shape the search existed to bypass. */}
          {countries.map((c) => (
            <Country key={c.country} country={c}
              open={filtering || !!openCountries[c.country]}
              onToggle={() => setOpenCountries((o) => ({ ...o, [c.country]: !o[c.country] }))}
              openLeagues={openLeagues}
              forceOpen={filtering}
              toggleLeague={(id) => setOpenLeagues((o) => ({ ...o, [id]: !o[id] }))} />
          ))}
        </div>
      )}
    </div>
  );
}

export default function Browse() {
  return <ErrorBoundary><BrowseBoard /></ErrorBoundary>;
}
