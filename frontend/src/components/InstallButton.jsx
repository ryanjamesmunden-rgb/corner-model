// "ADD TO HOME SCREEN", WHICH THE SITE COULD ALWAYS DO AND NEVER OFFERED.
//
// The manifest has been correct and wired in index.html the whole time, so every phone
// could already install this. Nothing said so, and an install nobody is offered does not
// happen. installPrompt.js holds the platform logic and its reasoning; this is the button.
//
// IT RENDERS NOTHING RATHER THAN A DEAD BUTTON. Already installed, recently declined, or
// a desktop browser that will not install anything — all of them show no control at all.
// A button that cannot do its job is worse than its absence.
import { useEffect, useState } from "react";
import { Download, Share, X } from "lucide-react";
import {
  IOS_STEPS, fire, isIOS, isInstalled, mode, remember, wasDismissed,
} from "@/lib/installPrompt";

export default function InstallButton({ className = "" }) {
  const [evt, setEvt] = useState(null);
  const [showIOS, setShowIOS] = useState(false);
  // Read once on mount: both are facts about how the page was opened and neither changes
  // while it is open.
  const [installed] = useState(() => isInstalled());
  const [ios] = useState(() => isIOS());
  const [dismissed, setDismissed] = useState(() => wasDismissed());

  useEffect(() => {
    // CAPTURED, NOT USED. Chrome refuses prompt() outside a user gesture, so the event is
    // stored and replayed from the click. preventDefault stops Chrome's own mini-infobar
    // so there is one offer rather than two.
    const onPrompt = (e) => { e.preventDefault(); setEvt(e); };
    // If the install happens by any route — our button, Chrome's menu — stop offering.
    const onInstalled = () => { setEvt(null); setDismissed(true); };
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  const state = mode({ installed, ios, dismissed, hasEvent: !!evt });
  if (state === "hidden") return null;

  const onClick = async () => {
    if (state === "ios") { setShowIOS(true); return; }
    const outcome = await fire(evt);
    // THE EVENT IS SINGLE-USE whatever the answer — Chrome will not replay it — so the
    // reference goes either way. Keeping it would leave a button that silently does
    // nothing on the second press.
    setEvt(null);
    if (outcome === "dismissed") { remember(); setDismissed(true); }
  };

  const close = () => { setShowIOS(false); remember(); setDismissed(true); };

  return (
    <>
      <button
        type="button"
        onClick={onClick}
        data-testid="install-button"
        title="Add The Corner Model to your home screen"
        className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-md border border-border
          text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-white/5
          transition-colors shrink-0 ${className}`}
      >
        <Download className="h-3.5 w-3.5" aria-hidden="true" />
        <span className="hidden sm:inline">Add to home screen</span>
        <span className="sm:hidden">Install</span>
      </button>

      {/* iOS HAS NO INSTALL API, so this is the whole feature there: the three taps,
          named exactly as Safari names them. */}
      {showIOS && (
        <div
          className="fixed inset-0 z-[60] flex items-end sm:items-center justify-center
            bg-black/60 p-3"
          data-testid="install-ios-sheet"
          onClick={close}
        >
          <div
            className="w-full max-w-sm rounded-xl border border-border bg-card p-4 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start gap-2">
              <Share className="h-4 w-4 text-primary mt-0.5 shrink-0" aria-hidden="true" />
              <div className="flex-1 min-w-0">
                <p className="font-head font-semibold text-sm">Add to your home screen</p>
                <p className="text-[11px] text-muted-foreground mt-0.5">
                  Safari cannot do this for you — three taps and it is there.
                </p>
              </div>
              <button onClick={close} aria-label="Close"
                data-testid="install-ios-close"
                className="text-muted-foreground hover:text-foreground">
                <X className="h-4 w-4" />
              </button>
            </div>
            <ol className="mt-3 space-y-2">
              {IOS_STEPS.map((s, i) => (
                <li key={s} className="flex items-start gap-2 text-xs">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center
                    rounded-full bg-secondary font-mono-data text-[10px] text-foreground">
                    {i + 1}
                  </span>
                  <span className="text-muted-foreground leading-snug">{s}</span>
                </li>
              ))}
            </ol>
          </div>
        </div>
      )}
    </>
  );
}
