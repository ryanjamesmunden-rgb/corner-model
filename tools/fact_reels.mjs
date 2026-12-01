#!/usr/bin/env node
// The day's facts as SEVERAL clips, not one.
//
// WHY MORE THAN ONE. Every other reel in this repo is a single clip off a single list —
// the week's results, the weekend's prices — because those are one thing each. The facts
// are not: /api/oddities answers fifteen questions of genuinely different shapes (a
// season-long floor, a ceiling nobody cleared, a venue split, a side that wins corners and
// scores nothing, a League Two club out-cornering a top flight), and the whole argument of
// oddityPosts.js is that those are not one angle at fifteen settings. Posting them as one
// clip would flatten exactly the variance that file exists to create, and posting one a
// day means thirteen of them wait two weeks for their turn.
//
// SO THIS RENDERS A SET AND THE SET IS DELIBERATELY DIVERSE. oddityPosts already does the
// hard part: it rotates the lead by the date so every claim leads before any repeats, and
// it enforces one club per day because a good side tends to hold several records at once
// and naming it twice reads as padding. One builder per key means two clips in a set can
// never be the same sentence with the number moved. This tool does not re-select; it asks
// for N and renders what it is given, which is the same discipline oddityCards follows.
//
// IT SELECTS NOTHING ON QUALITY AND HAS NO BAR OF ITS OWN. A fact is on the card because
// the survey found it and the survey's own sample rules passed it. Adding a second opinion
// here — "only facts above X" — would be this file quietly disagreeing with the endpoint
// about what is remarkable, and the endpoint is the one holding the denominators.
//
// FEWER THAN ASKED FOR IS THE HONEST ANSWER. Early in a season almost nothing clears the
// sample bar; the survey returns less and this writes less, rather than padding the set
// with the same claim at a lower threshold. Zero is also an answer and exits 3, which the
// workflow reads as "nothing to post today" rather than as a failure.
//
// EVERY CLIP IS BACKWARD-LOOKING, WHICH IS WHAT MAKES A PRICELESS POST WORTH POSTING.
// These are records of games already played. No line, no price, no stake, no
// qualification — see FORWARD_WORDS in oddityPosts.js, which the tests assert against every
// candidate. The board is the product; what Vejle did in August sells nothing and is free.
//
// Usage:  node tools/fact_reels.mjs [--max 3] [--manifest facts.json]
//                                   [--args-dir .fact_args] [--kicker "ON THE SITE TODAY"]
// Env:    BACKEND_URL, SITE_URL
//
// Writes  <args-dir>/fact_1.json … fact_N.json  — each one render_story.mjs --kind fact
//         <manifest>                            — [{ n, key, args, caption, headline, hero }]
import { writeFileSync, mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const HERE = dirname(fileURLToPath(import.meta.url));
const LIB = resolve(HERE, "..", "frontend", "src", "lib");
const { oddityPosts } = await import(resolve(LIB, "oddityPosts.js"));
const { oddityCards } = await import(resolve(LIB, "oddityCards.js"));

const arg = (name, fallback = null) => {
  const i = process.argv.indexOf(`--${name}`);
  return i !== -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
};

const BACKEND = process.env.BACKEND_URL || "https://corner-model.onrender.com";
const SITE = (process.env.SITE_URL || "https://www.thecornermodel.com")
  .replace(/\/$/, "");
// THREE, AND IT IS A PRODUCT DECISION RATHER THAN A LIMIT. A feed that gets five clips of
// the same shape in one morning reads as a bot whatever the numbers say; three spread
// through the day reads as an account that keeps finding things. oddityPosts will hand over
// more if asked, so this is the default and not a ceiling.
const MAX = Math.max(1, Number(arg("max", "3")) || 3);
const MANIFEST = arg("manifest", "facts.json");
const ARGS_DIR = arg("args-dir", ".fact_args");
// What KIND of fact this is, not the fact itself — the fact is the headline. Overridable
// because the same clip goes to a channel ("TODAY ON THE SITE") and to a timeline.
const KICKER = arg("kicker", "ON THE SITE TODAY");

const fail = (m) => { console.error(`fact_reels: ${m}`); process.exit(1); };
/** Nothing to say today. Exit 3, which the workflow treats as a skip, not a break. */
const skip = (m) => { console.error(`fact_reels: ${m}`); process.exit(3); };

// ---- the survey
//
// NO TOKEN. /api/oddities is served from a cached screen and carries no prices, no lines
// and no member-only rows, which is why it is public — and why this tool can run without
// holding a secret it would otherwise have no use for.
let survey;
try {
  const res = await fetch(`${BACKEND}/api/oddities`,
                          { signal: AbortSignal.timeout(60_000) });
  if (res.status === 404) {
    fail("backend has no /api/oddities — it is running an older build");
  }
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    fail(`/api/oddities answered HTTP ${res.status} — ${body.slice(0, 200)}`);
  }
  survey = await res.json();
} catch (err) {
  const what = err.name === "TimeoutError" ? "timed out after 60s" : err.message;
  fail(`could not reach ${BACKEND}/api/oddities — ${what}`);
}

// ---- the day's facts, then the cards
//
// `limit` IS THE NUMBER OF CLIPS, passed through rather than over-fetched and trimmed here.
// oddityPosts applies the rotation and the one-club rule BEFORE its own slice, so asking
// for three and taking three is a different set from asking for six and taking the first
// three — the latter would re-do the selection this file just said it would not re-do.
const posts = oddityPosts({ survey, site: SITE, limit: MAX });
if (!posts.length) {
  skip("the survey found nothing that clears its sample bar — no clips today");
}

// A POST WITHOUT A CARD IS DROPPED RATHER THAN DRAWN EMPTY. oddityCards returns null where
// the finding cannot support a hero figure, and a clip whose big number is blank is worse
// than one fewer clip.
const cards = oddityCards(posts, { survey });
if (!cards.length) {
  skip(`${posts.length} fact(s) found but none carries a hero figure — no clips today`);
}

mkdirSync(resolve(process.cwd(), ARGS_DIR), { recursive: true });

const site = SITE.replace(/^https?:\/\//, "").replace(/^www\./, "");
const manifest = cards.map((card, i) => {
  const n = i + 1;
  const file = resolve(process.cwd(), ARGS_DIR, `fact_${n}.json`);
  // The args are EXACTLY what renderStatReel takes, written to disk unchanged, so the clip
  // can be re-rendered from the artifact later and come out identical. Same reason
  // results_reel keeps its args file beside the video.
  writeFileSync(file, `${JSON.stringify({ card, kicker: KICKER, site }, null, 2)}\n`);
  return {
    n,
    key: card.key,
    args: resolve(process.cwd(), ARGS_DIR, `fact_${n}.json`),
    // THE CAPTION IS THE POST, not a sentence rebuilt from the card. oddityPosts already
    // wrote it, fitted it to 280 by X's weighting and put the link on the end; deriving it
    // again from the hero and the headline would be a second wording of the same claim,
    // and the one day the two disagree the picture contradicts its own caption.
    caption: card.text || "",
    headline: card.headline || "",
    hero: `${card.hero}${card.unit ? ` ${card.unit}` : ""}`,
  };
});

writeFileSync(resolve(process.cwd(), MANIFEST),
              `${JSON.stringify(manifest, null, 2)}\n`);

console.error(`fact_reels: ${manifest.length} clip(s) — `
              + `${manifest.map((m) => m.key).join(", ")}`);
if (manifest.length < MAX) {
  // SAID OUT LOUD, because a short set is the expected behaviour and a silent one looks
  // like a bug to whoever reads the run a month from now.
  console.error(`fact_reels: asked for ${MAX}, the survey supported ${manifest.length}`);
}
manifest.forEach((m) => console.error(`fact_reels:   ${m.n}. [${m.key}] ${m.headline} — ${m.hero}`));

// stdout is the manifest, so the workflow can pipe it. Everything else went to stderr.
process.stdout.write(`${JSON.stringify(manifest)}\n`);
