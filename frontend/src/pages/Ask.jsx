import { useCallback, useEffect, useRef, useState } from "react";
import { MessageSquare, Send } from "lucide-react";
import { api } from "@/lib/api";
import {
  MAX_QUESTION,
  allowanceNote,
  askErrorText,
  historyFor,
  namesABet,
} from "@/lib/ask";

// ASK THE SITE A QUESTION.
//
// Everything here is answered from this site's own boards — the assistant has five narrow
// tools and no knowledge of its own, so it can report a record or read out the ranked
// board and it cannot invent either. What it says is checkable: every figure it names
// arrives with the link to the page it came from.
//
// IT DOES NOT PICK. When it names a bet it is reading out rows this site already ranked
// and already filtered by the posting rules — odds and EV floors, and the record floor at
// both ends. That is why the answers sometimes refuse the biggest number on a ladder.

const STARTERS = [
  "How often does Barnsley get over 5.5 corners at home?",
  "What's a favourable corner bet today?",
  "Which side concedes the most corners away in League One?",
  "Anything worth a look in the Eredivisie this week?",
];

export default function Ask() {
  const [thread, setThread] = useState([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [allowance, setAllowance] = useState(null);
  const [gate, setGate] = useState(null);
  const foot = useRef(null);

  useEffect(() => {
    api.askAllowance()
      .then(setAllowance)
      // A failed allowance check is NOT a closed door. The ask itself answers 401/402
      // properly, and refusing to draw the page over a failed side request would lock a
      // member out of a feature they have paid for.
      .catch((e) => {
        const s = e?.response?.status;
        if (s === 401 || s === 402) setGate(askErrorText(e));
      });
  }, []);

  useEffect(() => {
    foot.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [thread, busy]);

  const send = useCallback((text) => {
    const q = String(text || "").trim().slice(0, MAX_QUESTION);
    if (!q || busy) return;
    // The history goes up from the thread as it stands BEFORE this question lands, which
    // is what the server expects; appending first would send the question twice.
    const history = historyFor(thread);
    setThread((t) => [...t, { role: "user", text: q }]);
    setDraft("");
    setBusy(true);
    api.ask(q, history)
      .then((d) => {
        setThread((t) => [...t, {
          role: "assistant",
          text: d.answer,
          tools: d.tools_used || [],
          truncated: !!d.truncated,
        }]);
        if (typeof d.allowance_left_pct === "number") {
          setAllowance((a) => ({ ...(a || {}), allowance_left_pct: d.allowance_left_pct }));
        }
      })
      .catch((e) => {
        setThread((t) => [...t, { role: "assistant", text: askErrorText(e), error: true }]);
        if (e?.response?.status === 402) {
          setAllowance((a) => ({ ...(a || {}), exhausted: true, allowance_left_pct: 0 }));
        }
      })
      .finally(() => setBusy(false));
  }, [busy, thread]);

  if (gate) {
    return (
      <div className="px-4 py-10 max-w-xl mx-auto text-center" data-testid="ask-gate">
        <MessageSquare className="h-8 w-8 text-primary mx-auto mb-3" />
        <p className="text-sm text-foreground">{gate}</p>
        <a href="/join" className="inline-block mt-4 text-xs px-3 py-1.5 rounded
                                   border border-primary/40 text-primary hover:bg-primary/10">
          See the membership
        </a>
      </div>
    );
  }

  const note = allowanceNote(allowance);
  const spent = allowance?.exhausted;

  return (
    <div className="px-3.5 sm:px-5 py-4 max-w-3xl mx-auto" data-testid="ask">
      <h1 className="font-head text-2xl font-semibold tracking-tight flex items-center gap-2">
        <MessageSquare className="h-5 w-5 text-primary" /> Ask the model
      </h1>
      <p className="text-xs text-muted-foreground mt-0.5">
        Answered from this site's own numbers. Every figure comes with the page it is on,
        so you can check it.
      </p>

      {!thread.length && (
        <div className="mt-4 space-y-1.5" data-testid="ask-starters">
          {STARTERS.map((s) => (
            <button key={s} onClick={() => send(s)} disabled={busy || spent}
              className="w-full text-left text-[13px] px-3 py-2 rounded-lg bg-card
                         border border-border hover:border-primary/40 hover:text-primary
                         transition-colors disabled:opacity-50">
              {s}
            </button>
          ))}
        </div>
      )}

      <div className="mt-4 space-y-3" data-testid="ask-thread">
        {thread.map((m, i) => (
          <div key={i} className={m.role === "user" ? "flex justify-end" : ""}>
            <div className={`max-w-[85%] rounded-lg px-3.5 py-2.5 text-sm leading-relaxed ${
              m.role === "user"
                ? "bg-primary/10 border border-primary/30 text-foreground"
                : m.error
                  ? "bg-card border border-destructive/40 text-foreground"
                  : "bg-card border border-border text-foreground"
            }`} data-testid={`ask-${m.role}-${i}`}>
              <div className="whitespace-pre-wrap">{m.text}</div>
              {m.truncated && (
                <div className="text-[11px] text-muted-foreground/70 mt-1.5">
                  Cut short — ask for one part of that and I will finish it.
                </div>
              )}
              {/* THE 18+ LINE IS A BACKSTOP. The assistant is told to end a bet answer
                  with it; this catches the turn where it does not, and it is biased
                  toward showing rather than hiding. */}
              {m.role === "assistant" && !m.error && namesABet(m.text)
                && !/begambleaware/i.test(m.text) && (
                <div className="text-[11px] text-muted-foreground/70 mt-1.5">
                  18+ · begambleaware.org
                </div>
              )}
            </div>
          </div>
        ))}
        {busy && (
          <div className="text-sm text-muted-foreground px-1" data-testid="ask-busy">
            Checking the boards…
          </div>
        )}
        <div ref={foot} />
      </div>

      <form onSubmit={(e) => { e.preventDefault(); send(draft); }} className="mt-4">
        <div className="flex gap-2">
          <input value={draft} onChange={(e) => setDraft(e.target.value)}
            maxLength={MAX_QUESTION} disabled={busy || spent}
            data-testid="ask-input"
            placeholder={spent ? "Allowance used for this month" : "Ask about a team, a line or a game…"}
            className="flex-1 min-w-0 bg-card border border-border rounded-md px-3 py-2
                       text-sm text-foreground placeholder:text-muted-foreground/60
                       focus:outline-none focus:border-primary/50 disabled:opacity-50" />
          <button type="submit" disabled={busy || spent || !draft.trim()}
            data-testid="ask-send"
            className="shrink-0 px-3 py-2 rounded-md border border-primary/40 text-primary
                       hover:bg-primary/10 disabled:opacity-40 transition-colors"
            aria-label="Ask">
            <Send className="h-4 w-4" />
          </button>
        </div>
        {note && (
          <p className="text-[11px] text-muted-foreground/70 mt-1.5" data-testid="ask-allowance">
            {note}
          </p>
        )}
      </form>

      <p className="text-[11px] text-muted-foreground/70 mt-5 leading-snug">
        It reads this site's boards and nothing else — no news, no team talk, no opinion of
        its own. When it names a bet it is reading out the board's own order, filtered by
        the posting rules, which is why it sometimes refuses the biggest price on a ladder.
        Check anything it tells you on the page it links to.
        <br />18+ · begambleaware.org
      </p>
    </div>
  );
}
