import { useEffect } from "react";
import { Clock, UserPlus, ArrowRight } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { useVisitClock } from "@/context/VisitClockContext";
import { formatRemaining } from "@/lib/visitClock";

// Wraps a free tool in the fifteen-minute look.
//
// THREE STATES, AND THE MIDDLE ONE IS THE POINT. Inside the budget the board is shown
// WITH a countdown; near the end the countdown turns insistent; at zero it is replaced by
// an ask. A gate with no visible countdown is a trapdoor — the visitor is reading a board
// one second and refused the next, with nothing having told them a clock was running.
// They do not blame the clock they never saw; they blame the site and leave.
//
// WHAT IT GUARDS IS NOT SECRET. Everything behind this was fully public a day ago and the
// data still arrives in the browser — this hides it, it does not withhold it. Anyone who
// opens a private window is through. That is the deliberate shape: the paid boards
// (Scanner, Bets, the EV board) gate on the server with a 402 and send nothing, and
// nothing that actually needs protecting should ever be put behind this component.
export default function VisitGate({ title, blurb, children }) {
  const { user, ready } = useAuth();
  const { status, remainingMs, holdGate } = useVisitClock();

  // REGISTER WHILE MOUNTED, so the clock runs only while a gated board is on screen.
  // The router decides what is gated by where it puts this component; nothing here
  // carries a second list of routes to fall out of step with the first.
  useEffect(() => holdGate(), [holdGate]);

  // Until the session resolves, everybody looks signed out. trialState already returns
  // "open" for that, so a member never sees a flash of the wall.
  if (!ready && !user) return children;
  if (status === "open") return children;

  if (status !== "expired") {
    return (
      <>
        <div
          // WRAPS RATHER THAN HIDING THE ASK. The second half used to be `hidden
          // sm:inline`, which on a phone — where most of this site is read — left a
          // countdown with no explanation of what to do about it. A timer that only
          // counts is a threat; a timer that says the way out is free is an offer.
          className={`flex flex-wrap items-center justify-center gap-x-2 gap-y-0.5 rounded-md border px-3 py-2 mb-4 text-sm ${
            status === "warning"
              ? "border-primary/40 bg-primary/5 text-foreground"
              : "border-border bg-secondary/30 text-muted-foreground"
          }`}
          data-testid="visit-countdown"
        >
          <Clock className="h-3.5 w-3.5 shrink-0" />
          <span>
            <span className="font-mono-data">{formatRemaining(remainingMs)}</span> left of
            your free look.
          </span>
          {/* The ask sits in the strip from the first second, not only at zero. Somebody
              who decides on minute two that this is worth an account should not have to
              wait thirteen minutes to be told where the button is. */}
          <span className="text-muted-foreground">Sign in free to keep it open.</span>
        </div>
        {children}
      </>
    );
  }

  return (
    <div
      className="bg-card border border-border rounded-lg p-6 sm:p-10 text-center"
      data-testid="visit-expired"
    >
      <div className="h-10 w-10 rounded-full bg-secondary border border-border grid place-items-center mx-auto">
        <UserPlus className="h-4 w-4 text-muted-foreground" />
      </div>
      <h2 className="font-head font-semibold text-xl mt-4">{title}</h2>
      <p className="text-sm text-muted-foreground mt-2 max-w-md mx-auto leading-relaxed">
        {blurb}
      </p>
      {/* NAMES THE PRICE OF CARRYING ON, AND IT IS NOTHING. The whole design of this gate
          rests on the next step being free: a visitor shown £20 here has been told the
          door is locked, where one shown "sign in, it's free" has been told where the
          handle is. Same sentence SignedInOnly uses, same reason. */}
      <p className="mt-5 text-sm text-muted-foreground">
        Your fifteen free minutes are up.{" "}
        <span className="text-foreground">Signing in is free</span> and removes the timer —
        use the Google button at the top right. No card, a few seconds, and it's the same
        account you'd use if you subscribe later.
      </p>
      <p className="mt-4 text-xs text-muted-foreground/70">
        The fixture, team and league pages stay open to everyone — nothing you've bookmarked
        or clicked from Telegram has stopped working.
      </p>
      <a
        href="/join"
        className="mt-6 inline-flex items-center gap-1.5 text-sm text-primary hover:underline"
        data-testid="visit-join"
      >
        What members get on top <ArrowRight className="h-3.5 w-3.5" />
      </a>
    </div>
  );
}
