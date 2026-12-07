// A BOX ON THE PAGE, BECAUSE A MAILTO LINK CATCHES THE WRONG THINGS.
//
// The site already shows a support email and a Telegram handle, and both work for
// somebody with a problem urgent enough to switch apps and compose a message. That is a
// high bar, and it filters out exactly the feedback worth having: the half-thought "the
// streak board would be better sorted by price" that somebody has while looking at the
// streak board. feedback.py makes the same argument from the server's side.
//
// THE PAGE GOES WITH IT, WITHOUT ASKING. "The number looks wrong" means something
// entirely different on /streaks than on /results, and the page already knows which one
// it is — so the single most useful field on the record costs the reader nothing.
import { useState } from "react";
import { useLocation } from "react-router-dom";
import { Check, MessageSquarePlus, Send } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import {
  DEFAULT_TOPIC, MAX_LENGTH, TOPICS, canSend, errorText, hint,
} from "@/lib/feedbackForm";

export default function FeedbackBox({ className = "" }) {
  const { user } = useAuth();
  const location = useLocation();
  const [topic, setTopic] = useState(DEFAULT_TOPIC);
  const [text, setText] = useState("");
  const [state, setState] = useState({ status: "idle", error: null });

  const send = async () => {
    if (!canSend(text) || state.status === "sending") return;
    setState({ status: "sending", error: null });
    try {
      await api.sendFeedback({ message: text, topic, page: location.pathname });
      setState({ status: "sent", error: null });
      setText("");
    } catch (e) {
      setState({ status: "idle", error: errorText(e) });
    }
  };

  const note = hint(text);

  return (
    <div className={`bg-card border border-border rounded-lg p-4 ${className}`}
      data-testid="feedback-box">
      <div className="flex items-center gap-2 mb-1">
        <MessageSquarePlus className="h-4 w-4 text-primary" aria-hidden="true" />
        <h3 className="font-head font-semibold text-sm">Tell us something</h3>
      </div>
      <p className="text-[11px] text-muted-foreground mb-3">
        A number that looks wrong, something that would be better, anything at all. It
        goes straight to the person who builds this.
      </p>

      {/* SIGNED OUT IS A SENTENCE, NOT A WALL. The reason is being able to reply, and
          saying so is more persuasive than a locked box — signing in is free. */}
      {!user ? (
        <p className="text-[11px] text-muted-foreground border-t border-border pt-3"
          data-testid="feedback-signed-out">
          Sign in first and we can actually reply. It is free, and the account is the only
          way a note about a wrong number can be chased up.
        </p>
      ) : state.status === "sent" ? (
        <div className="flex items-start gap-2 border-t border-border pt-3"
          data-testid="feedback-sent">
          <Check className="h-4 w-4 text-emerald-400 mt-0.5 shrink-0" aria-hidden="true" />
          <div className="min-w-0">
            <p className="text-xs">Sent — thank you.</p>
            <button onClick={() => setState({ status: "idle", error: null })}
              data-testid="feedback-again"
              className="text-[11px] text-muted-foreground hover:text-foreground
                underline decoration-dotted underline-offset-4 mt-0.5">
              Send another
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="flex flex-wrap gap-1.5 mb-2" role="group" aria-label="What is this about">
            {TOPICS.map((t) => (
              <button key={t.id} onClick={() => setTopic(t.id)}
                data-testid={`feedback-topic-${t.id}`}
                aria-pressed={topic === t.id}
                className={`rounded-md border px-2.5 py-1 text-[11px] transition-colors ${
                  topic === t.id
                    ? "border-primary bg-primary/10 text-foreground"
                    : "border-border text-muted-foreground hover:text-foreground hover:bg-white/5"}`}>
                {t.label}
              </button>
            ))}
          </div>

          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={4}
            maxLength={MAX_LENGTH + 1}
            placeholder="The 5+ line on Spurs looks stale — the board says 1.47 and Bet365 has 1.40…"
            data-testid="feedback-text"
            aria-label="Your message"
            className="w-full bg-background border border-border rounded-md px-2.5 py-2
              text-xs leading-relaxed resize-y min-h-[88px]"
          />

          <div className="flex items-center justify-between gap-3 mt-2">
            <span className="text-[11px] text-muted-foreground" data-testid="feedback-hint">
              {state.error ? (
                <span className="text-red-400" data-testid="feedback-error">{state.error}</span>
              ) : note}
            </span>
            <button
              onClick={send}
              disabled={!canSend(text) || state.status === "sending"}
              data-testid="feedback-send"
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-primary
                text-black font-semibold text-xs hover:opacity-90 transition-opacity
                disabled:opacity-40 disabled:cursor-not-allowed shrink-0">
              <Send className="h-3.5 w-3.5" />
              {state.status === "sending" ? "Sending…" : "Send"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
