import { useState } from "react";
import { CalendarPlus, Copy, Check, RotateCcw, Loader2, Download } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";

// Subscribe your own calendar to the +EV board.
//
// WHY A LINK AND NOT A BUTTON THAT "CONNECTS GOOGLE". Connecting would mean an OAuth
// consent screen, a Google Cloud project, a verified app and write access to somebody's
// whole calendar — to put events in it that this site already knows. A subscribed URL
// needs none of that, writes to nothing, and the person can unsubscribe from inside their
// own calendar without coming back here.
//
// WHAT IT COSTS, SAID ON THE CARD RATHER THAN DISCOVERED. Google re-reads a subscribed
// feed on its own schedule — hours, not minutes, sometimes most of a day. Somebody who
// adds a price and watches their phone for it needs to know that BEFORE they watch, so
// the note is on the card and the one-off download is beside it for exactly that case.
//
// THE LINK IS A PASSWORD. It carries a secret that stands in for signing in, because a
// calendar client cannot sign in — so the card says so plainly and offers a reset, which
// is the only remedy once a URL has been shared.
export default function CalendarFeed() {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);

  const load = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const d = await api.calendarFeed();
      setUrl(d?.url || "");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't get your calendar link");
    }
    setBusy(false);
  };

  const reset = async () => {
    if (busy) return;
    // A RESET BREAKS EVERY CALENDAR ALREADY SUBSCRIBED, including the person's own, and
    // that is the point of it — but it is not what somebody expects from a button they
    // pressed to tidy up, so it is asked rather than assumed.
    if (!window.confirm(
      "Create a new link?\n\nThe old one stops working immediately, so any calendar "
      + "already subscribed to it will stop updating until you re-add the new one.")) return;
    setBusy(true);
    try {
      const d = await api.calendarFeedReset();
      setUrl(d?.url || "");
      setCopied(false);
      toast.success("New link created — the old one no longer works");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't reset the link");
    }
    setBusy(false);
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard access is refused in plenty of ordinary situations. The input below is
      // readonly rather than hidden precisely so selecting it by hand always works.
      toast.message("Select the link and copy it");
    }
  };

  return (
    <section className="bg-card border border-border rounded-lg p-4" data-testid="calendar-feed">
      <div className="flex items-center gap-2">
        <CalendarPlus className="h-4 w-4 text-primary shrink-0" />
        <h2 className="font-head font-semibold">+EV games in your calendar</h2>
      </div>
      <p className="mt-2 text-sm text-muted-foreground leading-relaxed">
        Every game the model disagrees with the book on, in your own calendar, at kick-off
        time. One entry per game, titled with the best angle and the price — it updates
        itself as prices change.
      </p>

      {!url ? (
        <button onClick={load} disabled={busy} data-testid="calendar-feed-get"
          className="mt-3 w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-md bg-secondary border border-border font-semibold hover:bg-white/10 transition-colors disabled:opacity-50">
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
          Get my calendar link
        </button>
      ) : (
        <div className="mt-3 space-y-3">
          <div className="flex gap-2">
            {/* READONLY, NOT HIDDEN. Clipboard access is refused often enough — an
                embedded webview, an insecure context, a browser setting — that a copy
                button alone would strand people with no way to get the link out. */}
            <input readOnly value={url} data-testid="calendar-feed-url"
              onFocus={(e) => e.target.select()}
              className="flex-1 min-w-0 px-3 py-2 rounded-md bg-secondary border border-border text-xs font-mono-data" />
            <button onClick={copy} data-testid="calendar-feed-copy" aria-label="Copy link"
              className="px-3 py-2 rounded-md bg-primary text-black hover:opacity-90 transition-opacity">
              {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
            </button>
          </div>

          <ol className="text-sm text-muted-foreground space-y-1 list-decimal list-inside">
            <li>Open Google Calendar on a computer</li>
            <li>Other calendars <span className="text-foreground">+</span> → From URL</li>
            <li>Paste the link, then Add calendar</li>
          </ol>

          {/* THE LIMITATION, BEFORE IT IS NOTICED RATHER THAN AFTER. Nothing on this side
              makes Google poll faster, and somebody who adds a price and then stares at
              their phone needs to know that in advance. */}
          <p className="text-xs text-muted-foreground/70 leading-relaxed">
            Google decides how often to re-read the link — usually a few hours, sometimes
            longer. For today's games, download the file instead and import it.
          </p>

          <div className="flex flex-wrap items-center gap-4">
            <a href={`${url}&download=1`} data-testid="calendar-feed-download"
              className="inline-flex items-center gap-1.5 text-xs text-primary hover:underline">
              <Download className="h-3.5 w-3.5" /> Download as a file
            </a>
            <button onClick={reset} disabled={busy} data-testid="calendar-feed-reset"
              className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground disabled:opacity-50">
              <RotateCcw className="h-3.5 w-3.5" /> New link
            </button>
          </div>

          <p className="text-xs text-amber-300/80 leading-relaxed">
            Treat this link like a password — anyone who has it can read your board
            without signing in. "New link" cancels the old one.
          </p>
        </div>
      )}
    </section>
  );
}
