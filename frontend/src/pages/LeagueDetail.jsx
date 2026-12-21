import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, CalendarDays } from "lucide-react";
import { api } from "@/lib/api";
import { flagFor } from "@/lib/countryFlag";
import { boardErrorText } from "@/lib/boardError";
import { cornerRows, fixtureDays, leagueAverage, leagueHeadline } from "@/lib/leaguePage";

// ONE COMPETITION ON ITS OWN PAGE.
//
// Every board and every fixture header on this site names a league and a country, and that
// text went nowhere — so "what else is on in the Eerste Divisie, and who wins corners in
// it" meant going back to a list and filtering. The league name sits directly beside team
// names, which ARE links, which made it read as the one broken link on the page.
//
// WHAT IS AND IS NOT ON IT. The league's own corner average, its sides ranked by corners
// won at a venue the reader picks, and the next fortnight's fixtures. NO PRICES, for the
// same reason the team page carries none: a price belongs to a fixture and a bookmaker,
// and every row here is one tap from the fixture page where the pricing lives.

const VENUES = [
  ["overall", "All games"],
  ["home", "At home"],
  ["away", "Away"],
];

const dayLabel = (iso) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, {
    weekday: "long", day: "numeric", month: "long",
  });
};

const clock = (iso) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
};

const Num = ({ value, dim }) => (
  <span className={`font-mono-data text-sm ${dim ? "text-muted-foreground" : "text-foreground"}`}>
    {value === null || value === undefined ? "—" : value.toFixed(1)}
  </span>
);

export default function LeagueDetail() {
  const { id } = useParams();
  const nav = useNavigate();
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(true);
  const [venue, setVenue] = useState("overall");

  const load = useCallback(() => {
    setBusy(true);
    setErr(null);
    api.league(id)
      .then((d) => { setData(d); setErr(null); })
      // A FAILED REQUEST IS NOT AN EMPTY LEAGUE. Same rule as the streaks, Perfect Games
      // and team boards: swallowing the error and rendering "nothing scheduled" tells the
      // reader a competition is over when in fact nothing was ever fetched.
      .catch((e) => { setData(null); setErr(boardErrorText(e)); })
      .finally(() => setBusy(false));
  }, [id]);

  useEffect(() => { load(); }, [load]);

  const rows = useMemo(() => cornerRows(data, venue), [data, venue]);
  const avg = useMemo(() => leagueAverage(data, rows), [data, rows]);
  const days = useMemo(() => fixtureDays(data), [data]);

  if (busy) {
    return <div className="px-4 py-8 text-sm text-muted-foreground" data-testid="league-loading">
      Loading the league…
    </div>;
  }

  if (err) {
    return (
      <div className="px-4 py-8" data-testid="league-error">
        <p className="text-sm text-foreground">{err}</p>
        <button onClick={load} data-testid="league-retry"
          className="mt-3 text-xs px-3 py-1.5 rounded border border-primary/40 text-primary
                     hover:bg-primary/10">
          Try again
        </button>
      </div>
    );
  }

  if (!data) return null;
  const head = leagueHeadline(data);
  const flag = flagFor(data.league_id);

  return (
    <div className="px-3.5 sm:px-5 py-4 max-w-3xl mx-auto" data-testid="league-detail">
      <button onClick={() => nav(-1)} data-testid="league-back"
        className="inline-flex items-center gap-1.5 text-xs text-muted-foreground
                   hover:text-foreground mb-3">
        <ArrowLeft className="h-3.5 w-3.5" /> Back
      </button>

      <h1 className="font-head text-2xl font-semibold tracking-tight">
        {flag ? `${flag} ` : ""}{data.name}
      </h1>
      {head && (
        <p className="text-xs text-muted-foreground mt-0.5" data-testid="league-headline">
          {head}
        </p>
      )}

      <div className="flex items-center justify-between gap-3 mt-4 mb-2">
        <h2 className="font-head text-sm font-semibold tracking-tight">Corners won</h2>
        {/* THE VENUE IS A CONTROL, not three tables. A side is often a different team at
            each end — the whole reason the boards split them — and a league table that
            cannot be split is a table that answers the wrong question. */}
        <div className="flex gap-1" data-testid="league-venues">
          {VENUES.map(([key, label]) => (
            <button key={key} onClick={() => setVenue(key)}
              data-testid={`league-venue-${key}`}
              aria-pressed={venue === key}
              className={`text-[11px] px-2 py-0.5 rounded border transition-colors ${
                venue === key
                  ? "border-primary/60 text-primary bg-primary/10"
                  : "border-border text-muted-foreground hover:text-foreground"
              }`}>
              {label}
            </button>
          ))}
        </div>
      </div>

      {rows.length ? (
        <div className="bg-card border border-border rounded-lg overflow-x-auto"
          data-testid="league-table">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-[10px] uppercase tracking-wider text-muted-foreground">
                <th className="text-left font-normal px-3.5 py-2">Team</th>
                <th className="text-right font-normal px-2 py-2">Won</th>
                <th className="text-right font-normal px-2 py-2">Conceded</th>
                <th className="text-right font-normal px-2 py-2">Match</th>
                <th className="text-right font-normal px-3.5 py-2">Games</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {rows.map((r) => (
                <tr key={r.key}>
                  <td className="px-3.5 py-2 min-w-0">
                    {/* THE TEAM NAME LINKS, which is the whole point of the walk: a reader
                        lands on a league, picks a side, reads its splits, and comes back
                        out to another league from there. */}
                    {r.teamId ? (
                      <button onClick={() => nav(`/team/${r.teamId}`)}
                        data-testid={`league-team-${r.teamId}`}
                        className="text-foreground hover:text-primary text-left truncate block
                                   max-w-[13rem] sm:max-w-none">
                        {r.name}
                      </button>
                    ) : (
                      <span className="text-foreground truncate block">{r.name}</span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right"><Num value={r.forAvg} /></td>
                  <td className="px-2 py-2 text-right"><Num value={r.againstAvg} dim /></td>
                  <td className="px-2 py-2 text-right"><Num value={r.totalAvg} dim /></td>
                  <td className="px-3.5 py-2 text-right font-mono-data text-[11px]
                                 text-muted-foreground">{r.played}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        // A competition in the metadata that has not synced yet is a real answer, and a
        // different one from "no such league". Said in words rather than as an empty box.
        <p className="text-sm text-muted-foreground" data-testid="league-no-table">
          No games on file for this competition yet.
        </p>
      )}

      {/* THE YARDSTICK UNDER THE TABLE, because a ranking has no middle without one: this
          is the line between "wins a lot of corners" and "wins a lot for this league". */}
      {avg !== null && (
        <p className="text-[11px] text-muted-foreground/70 mt-1.5" data-testid="league-avg">
          {`The league averages ${avg.toFixed(1)} corners a side a game.`}
          {rows.length > 0
            && ` ${rows.filter((r) => (r.forAvg || 0) > avg).length} of ${rows.length} `
               + `side${rows.length === 1 ? "" : "s"} above it.`}
        </p>
      )}

      <h2 className="font-head text-sm font-semibold tracking-tight mt-5 mb-2
                     flex items-center gap-1.5">
        <CalendarDays className="h-4 w-4 text-primary" /> What is on
        <span className="text-[11px] font-normal text-muted-foreground">
          next {data.within_days} days
        </span>
      </h2>
      {days.length ? (
        <div className="space-y-3" data-testid="league-fixtures">
          {days.map((day) => (
            <div key={day.key}>
              <div className="text-[11px] uppercase tracking-wider text-muted-foreground mb-1">
                {dayLabel(day.date)}
              </div>
              <div className="bg-card border border-border rounded-lg divide-y divide-border/50">
                {day.fixtures.map((f) => (
                  <button key={f.fixture_id} onClick={() => nav(`/fixture/${f.fixture_id}`)}
                    data-testid={`league-fixture-${f.fixture_id}`}
                    className="w-full flex items-center gap-3 px-3.5 py-2.5 text-left
                               hover:bg-muted/40 transition-colors">
                    <span className="shrink-0 w-12 font-mono-data text-[11px] text-muted-foreground">
                      {clock(f.date)}
                    </span>
                    <span className="min-w-0 flex-1 text-sm text-foreground truncate">
                      {f.home_name} v {f.away_name}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground" data-testid="league-no-fixtures">
          Nothing scheduled in the next {data.within_days} days.
        </p>
      )}

      <p className="text-[11px] text-muted-foreground/70 mt-4 leading-snug">
        Corners per side per game, from games that were actually played. No prices here: a
        price belongs to a fixture and a bookmaker, so open a game above to see what it is
        worth.
      </p>
    </div>
  );
}
