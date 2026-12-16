import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { placementText, topPlacements } from "@/lib/placements";

/**
 * WHY THIS GAME IS WORTH READING, above everything else on the page.
 *
 * Reported: the fixture page is long, and a first-time reader meets eight sections
 * before reaching the one that would have told them this game is second on the
 * projected-corners board. The boards knew; the page did not say.
 *
 * A LINK, NOT A LABEL. Each chip goes to the board it quotes, so the claim can be
 * checked — which is the only reason a rank is worth anything. The rank itself is read
 * off the prebuilt board rather than recomputed, so the chip and the board can never
 * disagree.
 *
 * FETCHED SEPARATELY AND ALLOWED TO BE LATE. The fixture payload is the slowest thing on
 * the site; hanging four more board reads off it would make the reader wait longer to be
 * told the wait was worth it. This arrives when it arrives, and renders nothing until
 * then — no skeleton, because a placeholder at the very top of the page is a promise
 * that most fixtures will not keep.
 *
 * NOTHING IS THE COMMON CASE. Most games are on no board, and a strip that always
 * appeared would be one more thing to scroll past rather than one fewer.
 */
export default function FixturePlacements({ fixtureId }) {
  const [rows, setRows] = useState([]);

  useEffect(() => {
    let live = true;
    setRows([]);
    if (!fixtureId) return undefined;
    api.placements(fixtureId)
      .then((d) => { if (live) setRows(d?.placements || []); })
      // Silent: this is a bonus line, and a red box at the top of a fixture page over a
      // side panel would be worse than the page it is decorating.
      .catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, [fixtureId]);

  const top = topPlacements(rows);
  if (!top.length) return null;

  return (
    <div data-testid="fixture-placements"
      className="flex flex-wrap items-center gap-1.5">
      {top.map((p) => (
        <Link key={p.board} to={p.href || "/"}
          data-testid={`placement-${p.board}`}
          title={`Open the ${p.label} board`}
          className={`font-mono-data text-[11px] px-2 py-1 rounded border transition-colors ${
            // The top ten wears the site's own accent; eleventh to twentieth is a fact
            // worth stating and not a headline, so it stays quiet.
            p.strong
              ? "bg-primary/15 border-primary/45 text-primary hover:bg-primary/25"
              : "border-border text-muted-foreground hover:text-foreground hover:bg-muted/50"}`}>
          {placementText(p)}
        </Link>
      ))}
    </div>
  );
}
