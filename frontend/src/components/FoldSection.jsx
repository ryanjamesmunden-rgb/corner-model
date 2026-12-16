import { useState } from "react";
import { ChevronRight } from "lucide-react";
import { isOpen as foldOpen, readFolds, writeFold } from "@/lib/fold";

/**
 * One foldable section of the fixture page.
 *
 * WHY THE PAGE FOLDS AT ALL. Measured at phone width it was 11,763px — 13.1 screens —
 * and a reader who had never used the site met eight sections before reaching the one
 * that said whether the game was worth their time. Nothing here was wrong; there was
 * just no way to skip it.
 *
 * NOTHING IS DELETED BY FOLDING. Every section keeps a header and a line saying what it
 * answers, so a closed section is a signpost rather than a gap — which is the difference
 * between a shorter page and a page missing its evidence.
 *
 * MOUNTED ONLY ONCE OPENED, and then kept mounted. The charts, tables and per-game
 * breakdowns below are most of this page's render cost, and a reader who never opens
 * them should never pay it. Kept afterwards so reopening is instant and any state inside
 * — a chosen split, a tapped line — survives being closed.
 *
 * REMEMBERED ACROSS FIXTURES. The person who knows this page knows it by scroll
 * position, so the layout learns: open a section once and it is open on the next game.
 */
export default function FoldSection({ id, title, summary, children,
                                      defaultOpen = undefined, testId }) {
  const [folds, setFolds] = useState(() => readFolds());
  const open = typeof defaultOpen === "boolean" && !(id in folds)
    ? defaultOpen
    : foldOpen(id, folds);
  // Once opened, the children stay mounted — see the note above.
  const [everOpen, setEverOpen] = useState(open);

  const toggle = () => {
    const next = !open;
    if (next) setEverOpen(true);
    setFolds(writeFold(id, next));
  };

  return (
    <div className="bg-card border border-border rounded-lg"
      data-testid={testId || `fold-${id}`}>
      <button onClick={toggle} aria-expanded={open}
        data-testid={`fold-toggle-${id}`}
        className="w-full flex items-center gap-2.5 px-3.5 py-3 text-left hover:bg-muted/30 transition-colors rounded-lg">
        <ChevronRight aria-hidden="true"
          className={`h-4 w-4 shrink-0 text-muted-foreground transition-transform ${open ? "rotate-90" : ""}`} />
        <span className="min-w-0 flex-1">
          <span className="font-head text-sm font-semibold block">{title}</span>
          {/* THE SUMMARY IS WHAT MAKES A CLOSED SECTION USEFUL. Without it a fold is a
              row of titles and the reader has to open each one to find out which they
              wanted — slower than the long page it replaced. */}
          {summary && (
            <span className="text-[11px] text-muted-foreground leading-snug block mt-0.5">
              {summary}
            </span>
          )}
        </span>
      </button>
      {everOpen && (
        <div className={open ? "px-3.5 pb-3.5 -mt-0.5" : "hidden"}>
          {children}
        </div>
      )}
    </div>
  );
}
