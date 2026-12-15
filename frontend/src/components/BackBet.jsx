import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";

// MOVED OUT OF FixtureDetail SO THE SUGGESTION PANEL CAN BACK A BET TOO. The panel is
// imported BY FixtureDetail, so importing these back out of it would be a cycle — the
// kind that resolves to `undefined` at module-eval time and renders nothing, with no
// error. One shared module, two importers, no cycle.
// ----------------------------- Backing an angle -----------------------------
// One tap on a market you have already priced. Everything except the stake is already on
// the row and is captured server-side — the line, the price you got, the model's price,
// the EV at that moment — so a slip records what was true WHEN IT WAS PLACED rather than
// what the model thinks about it a week later.
//
// UNITS, NOT POUNDS. The group board totals in units and never collects cash, so asking
// for cash here was the one place the denomination disagreed with itself. Units also make
// the board readable: a room betting £5 and £500 produces one number that means the same
// to both of them.
//
// PRESETS RATHER THAN A KEYBOARD. This is used on a phone, mid-scroll, deciding between
// half a point and two. Four taps cover almost every real answer; the field is still there
// for the rest.
const UNIT_PRESETS = [0.5, 1, 2, 3];

// A TRIGGER THAT STAYS ON SCREEN. These tables are seven columns wide and scroll sideways
// on a phone, and the action column is the last one — so the button that is the whole
// point of the page sat past the right edge, invisible until you thought to swipe a table
// you had no reason to think was scrollable. The cell is sticky, so the call to action
// rides along over whatever is underneath it.
export function BackButton({ market, open, onToggle }) {
  const { user } = useAuth();
  if (!user || market.book_odds == null) return null;   // nothing to bet, or nobody to bet it
  return (
    <button onClick={onToggle} data-testid={`log-bet-${market.key}`}
      title={open ? "Close" : "Back this and put it on the group board"}
      className={`text-[10px] px-2 py-1 rounded border transition-colors whitespace-nowrap ${
        open ? "border-border text-muted-foreground"
             : "border-primary/40 text-primary hover:bg-primary/10"}`}>
      {open ? "Close" : "I'm backing this"}
    </button>
  );
}

// THE FORM GETS ITS OWN ROW rather than being crammed into the action cell. Squeezed into
// the cell it wrapped onto three lines and the row grew by 70px the instant you tapped —
// the table jumped under your finger. Across the full width it is one line that reads
// left to right, it starts at the left edge so a phone sees it without scrolling, and the
// row it belongs to does not move at all.
export function BackPanel({ fixtureId, market, onDone }) {
  const [units, setUnits] = useState(1);
  // PUBLIC BY DEFAULT, and said so in words rather than hidden in a settings screen: the
  // point of the board is that the room can see what the room is on. Keeping one back is
  // still one tap, because "I want this private" is a real thing to want and burying it
  // would make people simply not log the bet at all.
  const [shared, setShared] = useState(true);
  const [busy, setBusy] = useState(false);

  const place = async () => {
    const n = Number(units);
    if (!(n > 0)) { toast.error("Pick a stake"); return; }
    setBusy(true);
    try {
      await api.placeBet({ fixture_id: fixtureId, market_key: market.key, stake: n, shared });
      toast.success(shared
        ? `Backing ${market.label} @ ${market.book_odds.toFixed(2)} — it's on the board`
        : `Logged ${market.label} @ ${market.book_odds.toFixed(2)} — kept private`);
      onDone();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Could not log that bet");
    } finally { setBusy(false); }
  };

  return (
    <div className="flex items-center gap-2 flex-wrap" data-testid={`log-bet-open-${market.key}`}>
      <span className="text-[11px] text-muted-foreground font-sans">
        <span className="text-foreground">{market.label}</span> @ {market.book_odds.toFixed(2)} —
        staking
      </span>
      <div className="inline-flex rounded-md border border-border overflow-hidden">
        {UNIT_PRESETS.map((u) => (
          <button key={u} onClick={() => setUnits(u)}
            data-testid={`log-bet-unit-${market.key}-${u}`}
            className={`text-[11px] px-2.5 py-1 transition-colors ${
              Number(units) === u ? "bg-primary text-primary-foreground font-semibold"
                                  : "text-muted-foreground hover:text-foreground"}`}>
            {u}u
          </button>
        ))}
      </div>
      <input
        value={units} onChange={(e) => setUnits(e.target.value)}
        inputMode="decimal"
        onKeyDown={(e) => { if (e.key === "Enter") place(); if (e.key === "Escape") onDone(); }}
        aria-label="Units"
        data-testid={`log-bet-units-${market.key}`}
        className="w-12 bg-black border border-border rounded px-1.5 py-1 text-right text-xs
                   focus:outline-none focus:ring-2 focus:ring-primary" />
      <button onClick={place} disabled={busy} data-testid={`log-bet-save-${market.key}`}
        className="text-[11px] px-3 py-1 rounded bg-primary text-primary-foreground font-semibold disabled:opacity-50">
        {busy ? "…" : shared ? "Back it" : "Log it"}
      </button>
      <button onClick={() => setShared((v) => !v)}
        data-testid={`log-bet-share-${market.key}`}
        className={`text-[11px] font-sans underline underline-offset-2 decoration-dotted transition-colors ${
          shared ? "text-muted-foreground hover:text-foreground" : "text-tone-streak-fg"}`}>
        {shared ? "everyone sees this" : "just for me"}
      </button>
    </div>
  );
}
