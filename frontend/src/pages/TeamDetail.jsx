import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, CalendarDays, Home, Plane } from "lucide-react";
import { api } from "@/lib/api";
import { withFlag } from "@/lib/countryFlag";
import { boardErrorText } from "@/lib/boardError";
import LeagueLink from "@/components/LeagueLink";
import { teamHeadline, venueRows } from "@/lib/teamPage";

// ONE SIDE ON ITS OWN PAGE.
//
// Every board here names two teams and links to the fixture between them, so the only way
// to ask "what else has this side got on" was to go back to a list and search. A team name
// is the most clicked-looking text on the page and it went nowhere; now it comes here.
//
// WHAT IS AND IS NOT ON IT. Venue splits, the last twenty games, and the fixtures coming
// up — the same per-game numbers /fixtures/{id} already shows everyone. NO PRICES, because
// a price belongs to a fixture and a bookmaker, not to a team; the fixture link is where
// pricing lives and every row here is one tap from it.

const when = (iso) => {
  if (!iso) return { day: "", time: "" };
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return { day: "", time: "" };
  return {
    day: d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }),
    time: d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }),
  };
};

const Stat = ({ label, value, sub }) => (
  <div className="min-w-0">
    <div className="text-[10px] uppercase tracking-wider text-muted-foreground">{label}</div>
    <div className="font-mono-data text-lg text-foreground">{value ?? "—"}</div>
    {sub && <div className="text-[10px] text-muted-foreground/70">{sub}</div>}
  </div>
);

export default function TeamDetail() {
  const { id } = useParams();
  const nav = useNavigate();
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(true);

  const load = useCallback(() => {
    setBusy(true);
    setErr(null);
    api.team(id)
      .then((d) => { setData(d); setErr(null); })
      // A FAILED REQUEST IS NOT AN EMPTY TEAM. Same rule as the streaks and Perfect Games
      // boards: swallowing the error and rendering "no fixtures" tells the reader their
      // team has nothing on when in fact nothing was ever fetched.
      .catch((e) => { setData(null); setErr(boardErrorText(e)); })
      .finally(() => setBusy(false));
  }, [id]);

  useEffect(() => { load(); }, [load]);

  if (busy) {
    return <div className="px-4 py-8 text-sm text-muted-foreground" data-testid="team-loading">
      Loading the team…
    </div>;
  }

  if (err) {
    return (
      <div className="px-4 py-8" data-testid="team-error">
        <p className="text-sm text-foreground">{err}</p>
        <button onClick={load} data-testid="team-retry"
          className="mt-3 text-xs px-3 py-1.5 rounded border border-primary/40 text-primary
                     hover:bg-primary/10">
          Try again
        </button>
      </div>
    );
  }

  if (!data) return null;
  const head = teamHeadline(data);
  const rows = venueRows(data);

  return (
    <div className="px-3.5 sm:px-5 py-4 max-w-3xl mx-auto" data-testid="team-detail">
      <button onClick={() => nav(-1)} data-testid="team-back"
        className="inline-flex items-center gap-1.5 text-xs text-muted-foreground
                   hover:text-foreground mb-3">
        <ArrowLeft className="h-3.5 w-3.5" /> Back
      </button>

      <h1 className="font-head text-2xl font-semibold tracking-tight">{data.name}</h1>
      <p className="text-xs text-muted-foreground mt-0.5">
        {/* THE LEAGUE IS A LINK FROM HERE TOO, which is what closes the walk: a reader
            lands on a league, opens a side, and goes back out to the competition — or to
            a different one — without passing through a board to do it. */}
        <LeagueLink leagueId={data.league_id}
          name={withFlag(data.league_id, data.league_name || data.league_id || "")}
          testId="team-league-link" />
        {data.real_samples ? ` · ${data.real_samples} games on file` : ""}
      </p>

      {/* THE HEADLINE IS A SENTENCE, NOT A NUMBER. "7.6 corners at home, 5.1 away" is what
          a reader came for; an average with no venue on it is the one number that tells
          them least. */}
      {head && (
        <p data-testid="team-headline"
          className="text-sm text-foreground mt-2.5 leading-snug">{head}</p>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-3 bg-card border border-border
                      rounded-lg px-3.5 py-3">
        {rows.map((r) => (
          <Stat key={r.key} label={r.label} value={r.value} sub={r.sub} />
        ))}
      </div>

      <h2 className="font-head text-sm font-semibold tracking-tight mt-5 mb-2
                     flex items-center gap-1.5">
        <CalendarDays className="h-4 w-4 text-primary" /> Next up
        <span className="text-[11px] font-normal text-muted-foreground">
          next {data.within_days} days
        </span>
      </h2>
      {data.fixtures?.length ? (
        <div className="bg-card border border-border rounded-lg divide-y divide-border/50"
          data-testid="team-fixtures">
          {data.fixtures.map((f) => {
            const w = when(f.date);
            return (
              <div key={f.fixture_id} className="flex items-center gap-3 px-3.5 py-2.5">
                <div className="shrink-0 w-20">
                  <div className="text-xs text-foreground">{w.day}</div>
                  <div className="font-mono-data text-[11px] text-muted-foreground">{w.time}</div>
                </div>
                {f.is_home
                  ? <Home className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-label="Home" />
                  : <Plane className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-label="Away" />}
                <div className="min-w-0 flex-1">
                  <button onClick={() => nav(`/fixture/${f.fixture_id}`)}
                    data-testid={`team-fixture-${f.fixture_id}`}
                    className="text-sm text-foreground hover:text-primary text-left truncate block w-full">
                    {f.is_home ? "v " : "at "}{f.opponent}
                  </button>
                  {/* THE OPPONENT IS A LINK TOO, so a reader can walk a run of fixtures
                      without going back to a board between each one. */}
                  {f.opponent_id && (
                    <button onClick={() => nav(`/team/${f.opponent_id}`)}
                      data-testid={`team-opponent-${f.opponent_id}`}
                      className="text-[11px] text-muted-foreground hover:text-primary
                                 underline underline-offset-2 decoration-dotted">
                      their corners
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        // A side with nothing scheduled is a real answer — between seasons, or a league
        // that has stopped syncing. Said in words rather than shown as an empty box.
        <p className="text-sm text-muted-foreground" data-testid="team-no-fixtures">
          Nothing scheduled in the next {data.within_days} days.
        </p>
      )}

      <h2 className="font-head text-sm font-semibold tracking-tight mt-5 mb-2">Last games</h2>
      {data.form?.length ? (
        <div className="bg-card border border-border rounded-lg divide-y divide-border/50"
          data-testid="team-form">
          {[...data.form].reverse().map((g, i) => (
            <div key={`${g.date}-${i}`} className="flex items-center gap-3 px-3.5 py-2 text-sm">
              <span className="shrink-0 w-20 text-[11px] text-muted-foreground">
                {when(g.date).day}
              </span>
              <span className="shrink-0 text-[10px] uppercase tracking-wider text-muted-foreground/70 w-8">
                {g.home ? "H" : "A"}
              </span>
              <span className="min-w-0 flex-1 truncate text-foreground">{g.opponent}</span>
              <span className="font-mono-data text-sm shrink-0">
                <span className="text-foreground">{g.won}</span>
                <span className="text-muted-foreground">
                  {g.conceded === null || g.conceded === undefined ? "" : `–${g.conceded}`}
                </span>
              </span>
            </div>
          ))}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">No games on file for this side yet.</p>
      )}

      <p className="text-[11px] text-muted-foreground/70 mt-4 leading-snug">
        Corners won–conceded, from games that were actually played. No prices here: a price
        belongs to a fixture and a bookmaker, so open a game above to see what it is worth.
      </p>
    </div>
  );
}
