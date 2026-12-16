// Instagram Story images: the angles, with the actionable half blurred out.
//
// WHAT IS BLURRED, AND WHY IT DIFFERS PER BOARD. The tease only works if what's left is
// still CREDIBLE. Blurring whole rows proves nothing — it could be an empty list. So a
// row is four independent slots and each board decides which of them to hold back:
//
//   STREAKS hide the line and keep everything else — the team, the record, the
//   kick-off. Same policy the text share follows: the team is what makes the post
//   worth reading and the line is what the paid channel is for, so it is the one
//   thing that never goes out in public.
//
//   MISMATCHES do the opposite: the FIXTURE is the tease, so it stays legible, and what
//   is held back is the in-depth stats and the model — the line, the projection and the
//   fair odds. A reader sees which games are worth attention and has to join to learn
//   what the model says about them.
//
// Either way the top row is left whole, as proof the blurred ones are real rows and not
// an empty list with a filter over it.
//
// FLAGS. A text share is read on the reader's own device, so a flag that fails to render
// is one reader's problem. An image is different: whatever the CREATOR's machine draws
// gets baked into a PNG everyone then sees, and Windows has no flag glyphs at all — the
// story would go out with "NO" and "GB" boxes on it. So the flag is probed once and a
// country-code chip is used instead when it hasn't rendered.
//
// Sizes are in Story pixels (1080x1920) rather than CSS units: this draws to a canvas
// that becomes a file, so there is no viewport to be relative to.

import { flagFor, countryCodeFor } from "./countryFlag.js";
import { kickoffLabel, kickoffTime, kickoffDay } from "./kickoff.js";
// Imported rather than reimplemented. recordLine holds the rule that an ROI is refused
// unless something was actually priced — server._record answers 0.0 with no prices, and
// "0%" on a graphic reads as "broke even" rather than "nobody wrote the odds down". A
// second copy of that here would eventually disagree with the first, and the
// disagreement would be about what the site publicly claims its record is.
import { recordLine, reasonFor } from "./chaseSlate.js";
// The reel's timeline, imported rather than reinvented: resultsReel decides what the
// clip may say AND when each part of it is on screen, so the still at progress 1 and
// the frames before it cannot disagree about either.
import { reelAt } from "./resultsReel.js";
// The same 80% the panel calls "hot", so a clip and the page it came from cannot
// disagree about what cyan means.
import { HOT_PCT } from "./suggestion.js";
// Same arrangement for the forward-looking clip: tipsReel decides what the card may claim
// AND when each beat is on screen, so the still at progress 1 and the frames before it
// cannot disagree about either. See renderTipsReel at the foot of this file.
import { tipsAt } from "./tipsReel.js";

export const STORY_W = 1080;
export const STORY_H = 1920;

// Lifted from index.css so the story looks like the site rather than merely near it.
// These are the REBRAND values — the previous set (#0A0A0A on #00E5FF) was the pre-rebrand
// theme and a story drawn with it now reads as a different product to the page it links to.
const C = {
  bg: "#0B0F14",          // --background 215 30% 6%
  card: "#11161D",        // --card
  secondary: "#1A2028",
  border: "#282F39",
  text: "#F3F5F7",
  muted: "#98A4B3",
  primary: "#14DBF5",     // --primary 187 92% 52%
  solid: "#39D0A3",       // --tone-strong-fg, the green a solid run wears on the board
  dim: "#3B4654",         // counts that lose the bet, in the chart
};

// THE SITE'S THREE FACES, AND THE WEIGHTS IT ACTUALLY SHIPS. index.css imports
// Outfit 500/600/700, Manrope 400/500/600 and IBM Plex Mono 400/500/600 — nothing heavier
// exists on this brand.
//
// ASKING FOR 800 DOES NOT FAIL, WHICH IS THE PROBLEM. The browser synthesises the missing
// weight by smearing the 700, and the card comes out heavier and blunter than any heading
// on the site. Two dozen declarations here were doing that, which is what "the branding is
// different and bold" turned out to mean. Stay inside these ceilings:
//
//     FONT_HEAD  500 600 700        FONT_BODY  400 500 600        FONT_DATA  400 500 600
//
// tools/render_story.mjs loads the same URL and now refuses to render silently without it.
const FONT_HEAD = "'Outfit', 'Manrope', system-ui, sans-serif";
const FONT_BODY = "'Manrope', system-ui, sans-serif";
const FONT_DATA = "'IBM Plex Mono', ui-monospace, monospace";

/**
 * Has this browser actually got flag glyphs?
 *
 * Measured rather than sniffed by user agent, because what matters is what the font
 * stack draws, not what OS reports. Where flags render, the pair of regional indicators
 * is one wide glyph; where they don't, it falls back to two letter-boxes of ordinary
 * text width. Comparing against a known two-letter string separates the cases.
 */
export const flagsRender = (ctx) => {
  const prev = ctx.font;
  ctx.font = `100px ${FONT_BODY}`;
  const flag = ctx.measureText("\u{1F1F3}\u{1F1F4}").width;
  const letters = ctx.measureText("NO").width;
  ctx.font = prev;
  // A rendered flag is a single square-ish glyph; two letter-boxes are visibly narrower
  // per unit and land close to the plain text width. 15% clear of it is a safe margin.
  return flag > letters * 1.15;
};

/**
 * The largest size at or below `size` at which the text fits `max` px.
 *
 * A story title is generated from a weekday name, so its length is not knowable when the
 * size is chosen: "Today's mismatches" fits at 76px and "Wednesday's mismatches" does
 * not, and canvas does not wrap or clip — it draws straight off the edge and the letters
 * are simply gone from the file.
 */
// `min` exists because the floor was a hardcoded 28: asking for anything at or below it
// returned the starting size WITHOUT EVER MEASURING, so a caller drawing 27px text into a
// 212px column got 27px text however wide it was, and the label ran straight through its
// neighbour. Silent, and only visible by rendering the card and looking at it.
const fitFont = (ctx, text, { size, max, weight = 700, family, min = 28 }) => {
  let px = size;
  while (px > min) {
    ctx.font = `${weight} ${px}px ${family}`;
    if (ctx.measureText(text).width <= max) break;
    px -= 2;
  }
  return ctx.font;
};

/**
 * The largest size at which BOTH strings fit — for two lines that belong together, like the
 * two sides of a fixture. Sized apart they land at different sizes and stop reading as one
 * thing. Returns a number rather than a font string, so the caller sets it once.
 */
const fitPair = (ctx, a, b, { size, max, weight = 700, family, min = 28 }) => {
  let px = size;
  while (px > min) {
    ctx.font = `${weight} ${px}px ${family}`;
    if (Math.max(ctx.measureText(a || "").width, ctx.measureText(b || "").width) <= max) break;
    px -= 1;
  }
  return px;
};

/**
 * Cut a string to fit, with an ellipsis. The last resort after fitFont has hit its floor:
 * something has to give, and a truncated club name is a great deal better than one drawn
 * straight through the column next to it. Assumes ctx.font is already set.
 */
const ellipsize = (ctx, text, max) => {
  const s = String(text || "");
  if (ctx.measureText(s).width <= max) return s;
  let cut = s.length;
  while (cut > 1 && ctx.measureText(`${s.slice(0, cut)}…`).width > max) cut -= 1;
  return `${s.slice(0, cut)}…`;
};

/**
 * The price, drawn as what it actually is.
 *
 * TWO BOXES, AND THE DIFFERENCE IS THE POINT. A slip puts a big number on the right of every
 * row and a reader takes it for a bookmaker's price. Only a price somebody typed in is one;
 * the model's fair odds are a break-even figure nobody is offering. Solid box for a price
 * you can take, outlined and labelled FAIR for the model's — so the card cannot publish a
 * number that is unobtainable in the slot that says it is not.
 *
 * Shared by both cards rather than written twice: two copies of this would eventually
 * disagree, and the disagreement would be about which numbers the site claims are bettable.
 */
const drawPriceBox = (ctx, { x, y, w, h = 60, price, kind }) => {
  const book = kind === "book";
  const text = price === null || price === undefined ? "—" : String(price);
  if (book) {
    ctx.fillStyle = C.primary;
    roundRect(ctx, x, y, w, h, 10);
    ctx.fill();
  } else {
    ctx.strokeStyle = C.border;
    ctx.lineWidth = 2;
    roundRect(ctx, x, y, w, h, 10);
    ctx.stroke();
  }
  const prev = ctx.textAlign;
  ctx.textAlign = "center";
  if (book) {
    ctx.fillStyle = C.bg;
    ctx.font = `700 ${Math.round(h * 0.57)}px ${FONT_DATA}`;
    ctx.fillText(text, x + w / 2, y + h / 2 + 1);
  } else {
    ctx.fillStyle = C.muted;
    ctx.font = `600 15px ${FONT_BODY}`;
    ctx.letterSpacing = "2px";
    ctx.fillText("FAIR", x + w / 2, y + 15);
    ctx.letterSpacing = "0px";
    ctx.fillStyle = C.text;
    ctx.font = `700 ${Math.round(h * 0.5)}px ${FONT_DATA}`;
    ctx.fillText(text, x + w / 2, y + h * 0.67);
  }
  ctx.textAlign = prev;
};

const roundRect = (ctx, x, y, w, h, r) => {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
};

// ANIMATION TIMING. A story is drawn as one function of `progress` (0..1) rather than as
// a sequence of steps, so the still image is simply the frame at 1 and there is no second
// implementation to drift. Every element below reads its own window out of that number.
const clamp01 = (t) => (t < 0 ? 0 : t > 1 ? 1 : t);
/** easeOutCubic — fast then settling, which is what makes a bar look like it lands. */
const ease = (t) => 1 - Math.pow(1 - clamp01(t), 3);
/** How far through its own window [from, to] the animation is. */
const seg = (t, from, to) => ease((t - from) / (to - from));

/** Draw with a temporary alpha, restoring whatever was set before. */
const faded = (ctx, alpha, draw) => {
  if (alpha <= 0) return;
  const prev = ctx.globalAlpha;
  ctx.globalAlpha = alpha;
  draw();
  ctx.globalAlpha = prev;
};

/**
 * THE MARK, from public/favicon.svg's geometry, drawn to fit a box of `size`.
 *
 * The file's viewBox is 512 and the mark sits inside a safe area within it — about 57%,
 * because Android crops an icon to a circle. Nothing crops these cards, so the drawing is
 * fitted to its own INK BOX rather than to the viewBox, or the logo arrives on a 1080px
 * card already a third smaller than asked for, with invisible padding nobody chose.
 *
 *   wedge: centre (112,400) r 230, straight up round to the right   ink x 112..406
 *   ball:  (360,168) r 46                                           ink y 122..400
 */
const INK = { x: 112, y: 122, w: 294, h: 278 };
const drawMark = (ctx, cx, cy, size, color) => {
  const k = size / Math.max(INK.w, INK.h);
  ctx.save();
  ctx.translate(cx - (INK.x + INK.w / 2) * k, cy - (INK.y + INK.h / 2) * k);
  ctx.scale(k, k);
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.moveTo(112, 400);
  ctx.arc(112, 400, 230, -Math.PI / 2, 0);
  ctx.closePath();
  ctx.fill();
  ctx.beginPath();
  ctx.arc(360, 168, 46, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
};

/** The px size out of a CSS font shorthand, for sizing the mark against the wordmark. */
const fontPx = (font) => Number(/(\d+(?:\.\d+)?)px/.exec(String(font))?.[1]) || 30;

/**
 * The lockup: mark, then wordmark, in place of a bare fillText(brand, x, y).
 *
 * WHY A HELPER AND NOT TWENTY EDITS. The brand is drawn at about twenty call sites, each
 * having already chosen its own size, colour, letter-spacing and alignment. Positioning a
 * mark by hand at each one is twenty chances to put it a few pixels out, on cards nobody
 * looks at again until they are posted.
 *
 * IT READS THE STATE RATHER THAN TAKING PARAMETERS. Whatever font, fillStyle, textAlign
 * and textBaseline the caller set still apply — so a right-aligned 22px brand and a
 * centred 24px one both work without either site being told about the other.
 *
 * THE LOCKUP KEEPS THE CALLER'S ANCHOR. The mark is placed INSIDE the space the text used
 * to occupy, not bolted to the left of it: a left-aligned brand at x=72 keeps its left
 * edge at 72 and the words move right. Hanging the mark off the front instead would push
 * every card's brand towards the margin, and on the 16:9 cut straight off it.
 */
const brandLock = (ctx, text, x, y) => {
  const size = fontPx(ctx.font);
  const mark = size * 1.08;
  const gap = size * 0.46;
  const w = ctx.measureText(text).width;
  const total = mark + gap + w;
  const align = ctx.textAlign || "left";
  const left = align === "right" ? x - total : align === "center" ? x - total / 2 : x;
  // "middle" centres on y; the default alphabetic baseline sits under the caps, so the
  // mark's centre lifts by about a third of the size to sit level with them.
  const cy = ctx.textBaseline === "middle" ? y : y - size * 0.34;
  drawMark(ctx, left + mark / 2, cy, mark, ctx.fillStyle);
  ctx.save();
  ctx.textAlign = "left";
  ctx.fillText(text, left + mark + gap, y);
  ctx.restore();
};

/** Text drawn behind a blur, for the parts being held back. */
const blurred = (ctx, draw, radius) => {
  ctx.save();
  ctx.filter = `blur(${radius}px)`;
  draw();
  ctx.restore();
};

/**
 * Draw one row: a country marker, two stacked slots on the left, two on the right.
 * `row.tease` names which slots are held back — the row's shape, spacing and colour are
 * identical either way, so a blurred slot reads as something withheld rather than a gap.
 */
const drawRow = (ctx, row, y, { useFlags, blurRadius }) => {
  const x = 72;
  const w = STORY_W - x * 2;
  const h = 150;
  const tease = row.tease || {};

  ctx.fillStyle = C.card;
  roundRect(ctx, x, y, w, h, 20);
  ctx.fill();
  ctx.strokeStyle = row.solid ? `${C.solid}55` : C.border;
  ctx.lineWidth = 2;
  ctx.stroke();

  // The quality stripe the board uses, so a solid row looks solid here too.
  ctx.fillStyle = row.solid ? C.solid : C.border;
  roundRect(ctx, x, y, 8, h, 4);
  ctx.fill();

  const mid = y + h / 2;
  let cx = x + 44;

  // The country is never teased. It is what makes a row believable without giving it away.
  if (useFlags && row.flag) {
    ctx.font = `56px ${FONT_BODY}`;
    ctx.textBaseline = "middle";
    ctx.fillText(row.flag, cx, mid);
    cx += 84;
  } else if (row.code) {
    ctx.font = `600 26px ${FONT_DATA}`;
    ctx.textBaseline = "middle";
    const cw = ctx.measureText(row.code).width + 28;
    ctx.fillStyle = "#1E1E23";
    roundRect(ctx, cx, mid - 22, cw, 44, 10);
    ctx.fill();
    ctx.fillStyle = C.muted;
    ctx.fillText(row.code, cx + 14, mid + 1);
    cx += cw + 24;
  }

  const slot = (text, { font, colour, at, align, hidden }) => {
    if (!text) return;
    const draw = () => {
      ctx.fillStyle = colour;
      ctx.font = font;
      ctx.textAlign = align;
      ctx.textBaseline = "middle";
      ctx.fillText(text, align === "right" ? x + w - 40 : cx, at);
      ctx.textAlign = "left";
    };
    if (hidden) blurred(ctx, draw, blurRadius); else draw();
  };

  slot(row.headline, { font: `600 42px ${FONT_HEAD}`, colour: C.text,
                       at: mid - 20, align: "left", hidden: tease.headline });
  slot(row.sub, { font: `600 32px ${FONT_DATA}`, colour: C.primary,
                  at: mid + 30, align: "left", hidden: tease.sub });
  slot(row.value, { font: `600 40px ${FONT_DATA}`, colour: row.solid ? C.solid : C.muted,
                    at: mid - 20, align: "right", hidden: tease.value });
  slot(row.meta, { font: `500 28px ${FONT_BODY}`, colour: C.muted,
                   at: mid + 28, align: "right", hidden: tease.meta });
};

/**
 * Render a Story to a canvas. The caller supplies the canvas so this works both in the
 * browser and anywhere else one can be made.
 *
 * rows: { name, line, record, when, solid, league_id }
 * showClear: how many rows are left unblurred (the proof), the rest are teased.
 */
export const renderStory = (canvas, {
  title = "Corner streaks",
  subtitle = "",
  rows = [],
  showClear = 0,
  maxRows = 6,
  cta = "Model + odds → paid Telegram",
  brand = "THE CORNER MODEL",
  // What to claim in the footer. Defaults to the rows drawn; a teased day passes the
  // true total, because "3 angles live" under "the top 3 of 5" is a smaller number than
  // the sentence above it and reads as a contradiction.
  totalCount = null,
  blurRadius = 11,
} = {}) => {
  canvas.width = STORY_W;
  canvas.height = STORY_H;
  const ctx = canvas.getContext("2d");

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, STORY_W, STORY_H);

  // A cyan wash behind the header, the same accent the site leads with.
  const glow = ctx.createRadialGradient(STORY_W / 2, 240, 60, STORY_W / 2, 240, 900);
  glow.addColorStop(0, "rgba(0,229,255,0.16)");
  glow.addColorStop(1, "rgba(0,229,255,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, STORY_W, 1100);

  ctx.textBaseline = "middle";
  ctx.fillStyle = C.primary;
  ctx.font = `700 30px ${FONT_HEAD}`;
  ctx.letterSpacing = "6px";
  brandLock(ctx, brand, 72, 200);
  ctx.letterSpacing = "0px";

  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, title, { size: 76, max: STORY_W - 144, family: FONT_HEAD });
  ctx.fillText(title, 72, 300);

  if (subtitle) {
    ctx.fillStyle = C.muted;
    ctx.font = fitFont(ctx, subtitle, { size: 34, max: STORY_W - 144, weight: 500, family: FONT_BODY });
    ctx.fillText(subtitle, 72, 372);
  }

  const useFlags = flagsRender(ctx);
  const shown = rows.slice(0, maxRows).map((r, i) => ({
    ...r,
    flag: flagFor(r.league_id),
    code: countryCodeFor(r.league_id),
      // The first `showClear` rows are whole. It defaults to NONE: on the mismatch
    // board the fixtures are already legible, so they carry the proof on their own and
    // a free row would just be the product given away. Streaks are the case that
    // needs it — every row there is teased on the team, so a fully blurred list shows
    // nothing identifiable at all.
    tease: i < showClear ? {} : (r.tease || {}),
  }));

  // Rows are CENTRED in the band between the header and the call to action rather than
  // stacked from the top. A weekend top-3 is half the length of a weekday list, and
  // top-aligning it leaves a third of the story visibly empty — which reads as a broken
  // image rather than a short list.
  const bandTop = 440;
  const bandBottom = STORY_H - 420;
  const blockH = shown.length * 172 - 22;
  // Biased above centre: a block sitting on the exact midpoint reads as drifting away
  // from the headline it belongs to.
  let y = Math.max(bandTop, bandTop + (bandBottom - bandTop - blockH) * 0.38);
  shown.forEach((row) => {
    drawRow(ctx, row, y, { useFlags, blurRadius });
    y += 172;
  });

  // The ask. Placed clear of the bottom 250px, which Instagram's own UI covers.
  const ctaY = STORY_H - 340;
  ctx.fillStyle = C.primary;
  roundRect(ctx, 72, ctaY, STORY_W - 144, 108, 54);
  ctx.fill();
  ctx.fillStyle = "#00181C";
  ctx.font = `700 38px ${FONT_HEAD}`;
  ctx.textAlign = "center";
  ctx.fillText(cta, STORY_W / 2, ctaY + 56);

  ctx.fillStyle = C.muted;
  ctx.font = `500 26px ${FONT_BODY}`;
  const total = totalCount ?? rows.length;
  ctx.fillText(`${total} ${total === 1 ? "angle" : "angles"} live · corner-model`, STORY_W / 2, ctaY + 168);
  ctx.textAlign = "left";

  return canvas;
};

/**
 * Streak rows as the story wants them. The team and the line are what's held back: the
 * record and the kick-off stay, so the claim is checkable but not actionable.
 */
export const streakStoryRows = (rows = [], { isUnder = false } = {}) =>
  rows.map((r) => {
    const settled = r.settled ?? r.window;
    return {
      league_id: r.league_id,
      headline: r.name,
      sub: `${isUnder ? "U" : ""}${r.line}${isUnder ? "" : "+"} corners`,
      value: `${r.hits}/${settled}`,
      meta: kickoffLabel(r.next_fixture?.date),
      solid: settled > 0 && r.hits / settled >= 0.8,
      tease: { sub: true },
    };
  });

/**
 * Mismatch rows. The FIXTURE is the tease here, so it stays sharp and the numbers go:
 * the line, the projection and the model's fair odds are the paid product, and a reader
 * who can read them off the picture has no reason to join anything.
 *
 * `real_samples` doubles as the quality mark, the same 6-game bar the Top Mismatch card
 * uses — a mismatch is a lambda comparison with no hit-rate behind it, so sample is what
 * makes one solid.
 */
export const mismatchStoryRows = (rows = [], { timeOnly = false } = {}) =>
  rows.map((r) => {
    const fx = r.next_fixture || {};
    return {
      league_id: r.league_id,
      headline: fx.opponent ? `${r.name} ${fx.is_home ? "v" : "@"} ${fx.opponent}` : r.name,
      // On a per-day story the day is the headline, so the row needs only a clock.
      sub: timeOnly ? kickoffTime(fx.date) : kickoffLabel(fx.date),
      value: `${r.line}+ @ ${Number(r.fair_odds).toFixed(2)}`,
      meta: `λ ${r.lambda}`,
      solid: (r.real_samples || 0) >= 6,
      tease: { value: true, meta: true },
    };
  });

/**
 * "Today" / "Tomorrow" / "Saturday" — a day as a story headline wants it.
 *
 * Wider than kickoffDay, which gives "Sat 6 Sep" past tomorrow. On a picture posted the
 * same week, the weekday alone is what a reader parses; the date is noise they have to
 * do arithmetic on.
 */
export const storyDayLabel = (iso) => {
  const near = kickoffDay(iso);
  if (near === "Today" || near === "Tomorrow" || !near) return near;
  return new Date(iso).toLocaleDateString(undefined, { weekday: "long" });
};

const isWeekendDay = (iso) => [0, 6].includes(new Date(iso).getDay());

/**
 * One story per matchday, rather than one story for everything.
 *
 * A single image covering three days makes a reader work out which rows are tonight —
 * and the rows they can act on now are the only ones that convert. Split by day, each
 * story has one answer to "when".
 *
 * The weekend gets a SHORTER list on purpose. Saturday has far more football on it, so
 * an honest full list is unreadable at story size and a truncated one is arbitrary; three
 * is a top three, which is a claim worth making rather than a slice of a longer list.
 */
export const mismatchStoryDays = (rows = [], { weekendRows = 3, weekdayRows = 6 } = {}) => {
  const byDay = new Map();
  for (const r of rows) {
    const date = r.next_fixture?.date;
    if (!date) continue;                       // a row with no fixture belongs to no day
    const d = new Date(date);
    if (Number.isNaN(d.getTime())) continue;
    const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;   // LOCAL day, not UTC
    if (!byDay.has(key)) byDay.set(key, { key, date, rows: [] });
    byDay.get(key).rows.push(r);
  }
  return [...byDay.values()]
    .sort((a, b) => new Date(a.date) - new Date(b.date))
    .map((day) => {
      const weekend = isWeekendDay(day.date);
      const limit = weekend ? weekendRows : weekdayRows;
      const kept = day.rows.slice(0, limit);
      return {
        key: day.key,
        date: day.date,
        weekend,
        label: storyDayLabel(day.date),
        title: `${storyDayLabel(day.date)}'s mismatches`,
        subtitle: weekend && day.rows.length > limit
          ? `The top ${kept.length} of ${day.rows.length} on the card`
          : "Corner-heavy sides against sides that concede them",
        rows: mismatchStoryRows(kept, { timeOnly: true }),
        totalCount: day.rows.length,
      };
    });
};

// ----------------------------- One fixture, as a picture -----------------------------
//
// The board stories tease a LIST. This teases a SINGLE GAME, and the split is different
// again: here the PROBABILITY is the whole point of posting — "59% chance of 10+ corners"
// is a claim a reader can weigh, argue with and remember — while the model's price is the
// thing worth clicking for. So the percentage goes out sharp and the price goes out
// blurred, in the slot where a price obviously belongs.
//
// Blurred rather than absent, deliberately. An omitted price reads as a site that does not
// have one; a blurred price reads as a number being withheld, which is the difference
// between looking incomplete and looking like there is something behind the door.

/** The line this market is really about: the one nearest the projection. */
const featureLine = (rows, lam) => {
  if (!rows.length) return null;
  const target = Math.max(1, Math.round(lam || 0));
  return rows.reduce((best, r) => {
    const k = Math.ceil(r.line ?? parseFloat(String(r.key).split("_").pop()));
    const bk = Math.ceil(best.line ?? parseFloat(String(best.key).split("_").pop()));
    return Math.abs(k - target) < Math.abs(bk - target) ? r : best;
  });
};

/**
 * The three markets a fixture story shows, each at its headline line.
 *
 * Returns [] rather than half a story when the model has no markets, so a caller can
 * disable the button instead of producing a picture with empty rows on it.
 */
export const fixtureStoryMarkets = (markets = [], lambdas = {}, { homeName, awayName } = {}) =>
  [["total", "Match total"], ["home", homeName], ["away", awayName]]
    .map(([group, label]) => {
      const row = featureLine((markets || []).filter((m) => m.group === group), lambdas[group]);
      if (!row || row.prob == null) return null;
      const k = Math.ceil(row.line ?? parseFloat(String(row.key).split("_").pop()));
      return {
        group,
        label: label || group,
        line: k,
        prob: row.prob,
        // Carried so the blurred slot has real text under it — a blur over a placeholder
        // is a lie about what is being withheld, and the shape of a real number is part
        // of what makes the tease read as one.
        price: row.fair_odds != null ? Number(row.fair_odds).toFixed(2) : null,
      };
    })
    .filter(Boolean);

/**
 * The curve, drawn as bars. Counts that win the bet are lit; the rest recede.
 *
 * `progress` grows them from the baseline, staggered left to right so the shape draws
 * itself rather than appearing whole — which is the bit that makes a reader watch.
 */
const drawCurve = (ctx, dist, line, { x, y, w, h, progress = 1,
                                      mark = null, markTone = null, markAt = 1 }) => {
  if (!dist?.length) return;
  const peak = Math.max(...dist.map((d) => d.p)) || 1;
  const gap = 6;
  const bw = (w - gap * (dist.length - 1)) / dist.length;
  // The last bar starts at 0.55 of the curve's own window, so the stagger is always
  // finished by the end however many bars there are.
  const stagger = 0.55 / Math.max(1, dist.length - 1);
  dist.forEach((d, i) => {
    const grow = progress >= 1 ? 1 : seg(progress, i * stagger, i * stagger + 0.45);
    if (grow <= 0) return;
    const bh = Math.max(4, (d.p / peak) * h) * grow;
    const bx = x + i * (bw + gap);
    ctx.fillStyle = d.k >= line ? C.primary : C.dim;
    // Radius clamped by HEIGHT as well as width: the tails of a corner distribution are
    // a few pixels tall, and an 8px corner on a 4px bar draws as a curved tick rather
    // than a bar — which is what the first render of this actually did.
    roundRect(ctx, bx, y + h - bh, bw, bh, Math.min(8, bw / 2, bh / 2));
    ctx.fill();
  });
  // Only the ends and the line itself are labelled. A number under all twenty bars is
  // unreadable at story size and adds nothing a reader is going to act on.
  ctx.globalAlpha = progress >= 1 ? 1 : seg(progress, 0.55, 0.9);
  ctx.fillStyle = C.muted;
  ctx.font = `500 24px ${FONT_DATA}`;
  ctx.textAlign = "center";
  [dist[0].k, line, dist[dist.length - 1].k].forEach((k) => {
    const i = dist.findIndex((d) => d.k === k);
    if (i < 0) return;
    ctx.fillStyle = k === line ? C.primary : C.muted;
    ctx.fillText(String(k), x + i * (bw + gap) + bw / 2, y + h + 30);
  });
  ctx.globalAlpha = 1;

  // WHERE IT ACTUALLY LANDED, pinned on the shape that was published. The bar is
  // repainted in the verdict's colour and flagged above, so the argument — this is the
  // curve we showed you, and this is where the game finished on it — needs no caption.
  if (mark != null && markAt > 0) {
    const i = dist.findIndex((d) => d.k === mark);
    if (i >= 0) {
      const tone = markTone || C.primary;
      const cx = x + i * (bw + gap) + bw / 2;
      const bh = Math.max(4, (dist[i].p / peak) * h);
      ctx.globalAlpha = markAt;
      ctx.fillStyle = tone;
      roundRect(ctx, x + i * (bw + gap), y + h - bh, bw, bh, Math.min(8, bw / 2, bh / 2));
      ctx.fill();
      // A stem up to a chip, so the pin reads even where the bar is a few pixels tall —
      // which it will be, because a result that clears the line comfortably sits out in
      // the thin end of the distribution.
      ctx.strokeStyle = tone;
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(cx, y + h - bh - 8);
      ctx.lineTo(cx, y - 26);
      ctx.stroke();
      ctx.font = `600 30px ${FONT_DATA}`;
      const cw = ctx.measureText(String(mark)).width + 32;
      ctx.fillStyle = tone;
      roundRect(ctx, cx - cw / 2, y - 66, cw, 44, 22);
      ctx.fill();
      ctx.fillStyle = C.bg;
      ctx.textAlign = "center";
      ctx.fillText(String(mark), cx, y - 43);
      ctx.globalAlpha = 1;
    }
  }
  ctx.textAlign = "left";
};

/**
 * One fixture as a Story: the curve, the headline probability, and the three markets with
 * their prices held back.
 *
 * `dist` is the distribution for `group` — the same rows the site's chart draws, which
 * come from the backend's pmf. Drawing a curve here from some other maths would put a
 * different shape on the internet to the one the page shows.
 */
export const renderFixtureStory = (canvas, {
  homeName = "", awayName = "", leagueId = "", kickoff = "",
  dist = [], group = "total", markets = [],
  cta = "Model price on the site", brand = "THE CORNER MODEL", blurRadius = 14,
  // 1 is the finished frame, which is exactly what the still image wants — so the PNG and
  // the video are the same drawing code and cannot drift apart.
  progress = 1,
} = {}) => {
  const P = clamp01(progress);
  const done = P >= 1;
  canvas.width = STORY_W;
  canvas.height = STORY_H;
  const ctx = canvas.getContext("2d");

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, STORY_W, STORY_H);
  const glow = ctx.createRadialGradient(STORY_W / 2, 240, 60, STORY_W / 2, 240, 900);
  glow.addColorStop(0, "rgba(20,219,245,0.16)");
  glow.addColorStop(1, "rgba(20,219,245,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, STORY_W, 1100);

  ctx.textBaseline = "middle";
  const useFlags = flagsRender(ctx);   // probed before any alpha is in play
  faded(ctx, done ? 1 : seg(P, 0, 0.07), () => {
    ctx.fillStyle = C.primary;
    ctx.font = `700 30px ${FONT_HEAD}`;
    ctx.letterSpacing = "6px";
    brandLock(ctx, brand, 72, 180);
    ctx.letterSpacing = "0px";

    // The fixture, on two lines. Team names are long and unpredictable, and one line of
    // "Borussia Monchengladbach v Eintracht Frankfurt" shrinks to unreadable.
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, homeName, { size: 68, max: STORY_W - 144, family: FONT_HEAD });
    ctx.fillText(homeName, 72, 272);
    ctx.fillStyle = C.muted;
    ctx.font = `500 34px ${FONT_BODY}`;
    ctx.fillText("v", 72, 336);
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, awayName, { size: 68, max: STORY_W - 200, family: FONT_HEAD });
    ctx.fillText(awayName, 118, 336);

    const flag = useFlags ? flagFor(leagueId) : null;
    const where = [flag || countryCodeFor(leagueId), kickoff].filter(Boolean).join("  ·  ");
    if (where) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 30px ${FONT_BODY}`;
      ctx.fillText(where, 72, 404);
    }
  });

  const head = markets.find((m) => m.group === group) || markets[0];

  // THE NUMBER. This is what the post is for, so it is the biggest thing on the image, and
  // it COUNTS UP: a number climbing to 59 is watched, a number that is already 59 is read
  // in a glance and scrolled past.
  if (head) {
    const count = done ? 1 : seg(P, 0.06, 0.55);
    faded(ctx, done ? 1 : seg(P, 0.04, 0.13), () => {
      ctx.fillStyle = C.primary;
      ctx.font = `600 150px ${FONT_DATA}`;
      ctx.fillText(`${Math.round(head.prob * count)}%`, 72, 560);
      ctx.fillStyle = C.text;
      ctx.font = `600 40px ${FONT_HEAD}`;
      ctx.fillText(`chance of ${head.line}+ ${head.group === "total" ? "match corners" : "corners"}`, 72, 654);
      if (head.group !== "total") {
        ctx.fillStyle = C.muted;
        ctx.font = `500 32px ${FONT_BODY}`;
        ctx.fillText(head.label, 72, 706);
      }
    });
  }

  // The curve runs alongside the count rather than after it, so the bars and the number
  // arrive together — the shape IS the explanation of the number.
  drawCurve(ctx, dist, head?.line ?? 0,
            { x: 72, y: 780, w: STORY_W - 144, h: 300,
              progress: done ? 1 : clamp01((P - 0.07) / 0.52) });

  // The three markets. Probability sharp, price blurred.
  //
  // Sized to END ABOVE the call to action rather than at a fixed offset: three rows at the
  // old spacing ran under the pill and cut the away team's row in half. The band is what is
  // actually available, so a fourth market would tighten rather than overflow.
  const rowsTop = 1130;
  const rowsBottom = STORY_H - 380;
  const gap = 16;
  const rowH = Math.min(132, Math.floor((rowsBottom - rowsTop - gap * (markets.length - 1))
                                        / Math.max(1, markets.length)));
  let y = rowsTop;
  markets.forEach((m, i) => {
    const h = rowH;
    // Each row arrives on its own beat and slides up as it fades, which reads as a list
    // being dealt out rather than three boxes appearing at once.
    const at = done ? 1 : seg(P, 0.52 + i * 0.09, 0.52 + i * 0.09 + 0.22);
    if (at <= 0) { y += h + gap; return; }
    const lift = (1 - at) * 28;
    ctx.save();
    ctx.globalAlpha = at;
    ctx.translate(0, lift);
    ctx.fillStyle = C.card;
    roundRect(ctx, 72, y, STORY_W - 144, h, 20);
    ctx.fill();
    ctx.strokeStyle = m.group === group ? `${C.primary}55` : C.border;
    ctx.lineWidth = 2;
    ctx.stroke();

    const mid = y + h / 2;
    ctx.fillStyle = C.text;
    ctx.font = `600 34px ${FONT_HEAD}`;
    ctx.textBaseline = "middle";
    ctx.fillText(m.label, 116, mid - 20);
    ctx.fillStyle = C.muted;
    ctx.font = `500 28px ${FONT_BODY}`;
    ctx.fillText(`${m.line}+ corners`, 116, mid + 22);

    // Probability — the half that goes out in public.
    ctx.fillStyle = C.primary;
    ctx.font = `600 46px ${FONT_DATA}`;
    ctx.textAlign = "right";
    ctx.fillText(`${Math.round(m.prob)}%`, STORY_W - 260, mid);

    // Price — the half that does not. Real text under the blur.
    blurred(ctx, () => {
      ctx.fillStyle = C.solid;
      ctx.font = `600 44px ${FONT_DATA}`;
      ctx.fillText(m.price || "0.00", STORY_W - 116, mid - 14);
      ctx.fillStyle = C.muted;
      ctx.font = `500 22px ${FONT_BODY}`;
      ctx.fillText("model price", STORY_W - 116, mid + 28);
    }, blurRadius);
    ctx.textAlign = "left";
    ctx.restore();
    y += h + gap;
  });

  // The ask lands LAST. It is the thing to remember after the number has been read, and
  // arriving first would make the whole story look like an advert.
  faded(ctx, done ? 1 : seg(P, 0.84, 1), () => {
    const ctaY = STORY_H - 340;
    ctx.fillStyle = C.primary;
    roundRect(ctx, 72, ctaY, STORY_W - 144, 108, 54);
    ctx.fill();
    ctx.fillStyle = "#00181C";
    ctx.font = `700 38px ${FONT_HEAD}`;
    ctx.textAlign = "center";
    ctx.fillText(cta, STORY_W / 2, ctaY + 56);
    ctx.fillStyle = C.muted;
    ctx.font = `500 26px ${FONT_BODY}`;
    ctx.fillText("corner-model", STORY_W / 2, ctaY + 168);
    ctx.textAlign = "left";
  });

  return canvas;
};

// ----------------------------- One angle, and why it is one -----------------------------
//
// The daily mismatch story is a LIST — six fixtures, scanned. This is one angle argued in
// full: the two numbers that make it, said in words, with the sample behind them.
//
// THE REASONING IS BUILT FROM THE NUMBERS, NOT FROM THE EXPLAINER. The "Why this angle?"
// prose on the card is written by a model that is handed the line, the probability AND the
// fair odds, and told to reference the concrete numbers — so it routinely contains the
// price. Putting that on a public image would give away precisely what every other story
// here blurs. This says the same thing from the same data, deterministically, and cannot
// leak a price because it is never given one.

/** Break `text` into lines that fit `max` px at the CURRENT font. Canvas will not wrap. */
export const wrapText = (ctx, text, max) => {
  const words = String(text || "").split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  const lines = [];
  let line = words[0];
  for (const w of words.slice(1)) {
    const next = `${line} ${w}`;
    if (ctx.measureText(next).width <= max) {
      line = next;
    } else {
      lines.push(line);
      line = w;
    }
  }
  lines.push(line);
  return lines;
};

/**
 * Why this angle is an angle, in plain words, from the row's own numbers.
 *
 * Deliberately says NOTHING about the line, the projection or the price — those are the
 * paid half and are blurred on the image. What is left is the claim a reader can weigh:
 * a side that wins corners playing a side that gives them away.
 */
export const angleWhy = (r = {}, nf = {}) => {
  // Checked for absence BEFORE coercing: Number(null) is 0, not NaN, so a null average
  // would otherwise sail through isFinite and be published as "0.0 corners a game" —
  // a fabricated number on a public image, which is the worst failure this file has.
  if (r.team_for == null || r.opp_conceded == null) return [];
  const won = Number(r.team_for);
  const conceded = Number(r.opp_conceded);
  if (!Number.isFinite(won) || !Number.isFinite(conceded)) return [];
  const where = nf.is_home ? "at home" : "away";
  const out = [
    `${r.name} win ${won.toFixed(1)} corners a game ${where}. `
    + `${nf.opponent || "Their opponent"} concede ${conceded.toFixed(1)}.`,
  ];
  // The second line is about how lopsided it is, which is the part worth arguing about.
  const gap = Math.min(won, conceded);
  out.push(gap >= 7
    ? "Both ends of that are extreme. The corners have to come from somewhere."
    : gap >= 6
      ? "A side that wins corners against a side that gives them away — that is the whole angle."
      : "Both numbers sit above par, which is what puts this game on the board at all.");
  const games = Number(r.real_samples) || 0;
  if (games) out.push(`Measured over ${games} games, not a hunch.`);
  return out;
};

/**
 * How to describe a run of recent games WITHOUT overclaiming the venue.
 *
 * `_real_avg_detail` falls back to every venue when the home/away pool is thinner than
 * three games. On the card that fallback is spelled out in an amber warning; on an image
 * there is no room for a warning, so the label itself has to be true — "last 6 at home"
 * over a mixed run would be a lie printed on something public.
 */
export const gamesLabel = (d = {}, n = 0) => {
  const asked = d.venue_asked === "home" ? "at home" : d.venue_asked === "away" ? "away" : "";
  const mixed = d.venue_used === "all" && asked;
  return `LAST ${n}${mixed ? ", ALL VENUES" : asked ? ` ${asked.toUpperCase()}` : ""}`;
};

/** A run of games as bars, oldest to newest — the shape of the form behind the average. */
const drawGames = (ctx, values, { x, y, w, h, tone }) => {
  const vals = (values || []).slice().reverse();     // stored newest-first; read left to right
  if (!vals.length) return;
  const peak = Math.max(...vals, 1);
  const gap = 10;
  const bw = (w - gap * (vals.length - 1)) / vals.length;
  vals.forEach((v, i) => {
    const bh = Math.max(6, (v / peak) * h);
    const bx = x + i * (bw + gap);
    ctx.fillStyle = tone;
    roundRect(ctx, bx, y + h - bh, bw, bh, Math.min(8, bw / 2, bh / 2));
    ctx.fill();
    ctx.fillStyle = C.muted;
    ctx.font = `500 22px ${FONT_DATA}`;
    ctx.textAlign = "center";
    ctx.fillText(String(v), bx + bw / 2, y + h + 26);
    ctx.textAlign = "left";
  });
};

/** One mismatch argued in full. Numbers and reasoning public; line, price and λ held back. */
/**
 * One mismatch, built to be TAPPED.
 *
 * The first version of this was honest and dull: three paragraphs of body copy on a dark
 * field, with the withheld price in a small grey strip nobody's eye went to. On a feed
 * that loses. So the composition now leads with the fixture, proves it with the two
 * numbers and their recent form, and lands on a BETSLIP — a light card against the dark,
 * which is the one shape a punter recognises instantly and wants to read the odds off.
 *
 * WHAT GOES PUBLIC CHANGED, DELIBERATELY. The earlier version blurred the line as well as
 * the price, which left "62%" floating with nothing to be 62% OF — incoherent, and it
 * disagreed with the fixture story, which prints its line ("chance of 10+ match corners")
 * and blurs only the price. So the line and the probability are now public here too, and
 * the price alone is held back. That is the rule the whole site follows.
 */
export const renderAngleStory = (canvas, {
  row = {}, fixture = {}, kickoff = "",
  // 13, tuned by rendering it. This blur sits on a LIGHT card, so it behaves differently
  // to the 14-16 the dark stories use: at 16 it stopped reading as a hidden number and
  // became an empty grey box, which kills the curiosity the slip exists to create; at 11
  // the digits were starting to be legible, which defeats the point entirely.
  cta = "See the price on the site", brand = "THE CORNER MODEL", blurRadius = 13,
} = {}) => {
  canvas.width = STORY_W;
  canvas.height = STORY_H;
  const ctx = canvas.getContext("2d");
  const M = 72;                       // page margin
  const W = STORY_W - M * 2;

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, STORY_W, STORY_H);
  // Two washes rather than one: a cyan bloom behind the header and a warm one low down
  // behind the slip, so the eye is pulled down the page instead of sitting at the top.
  const top = ctx.createRadialGradient(220, 180, 40, 220, 180, 1000);
  top.addColorStop(0, "rgba(20,219,245,0.20)");
  top.addColorStop(1, "rgba(20,219,245,0)");
  ctx.fillStyle = top;
  ctx.fillRect(0, 0, STORY_W, 1200);
  const low = ctx.createRadialGradient(880, 1520, 40, 880, 1520, 820);
  low.addColorStop(0, "rgba(11,168,121,0.18)");
  low.addColorStop(1, "rgba(11,168,121,0)");
  ctx.fillStyle = low;
  ctx.fillRect(0, 1000, STORY_W, STORY_H - 1000);

  ctx.textBaseline = "middle";
  const useFlags = flagsRender(ctx);

  // --- header: brand, section, then the FIXTURE as the hero ---
  ctx.fillStyle = C.primary;
  ctx.font = `700 26px ${FONT_HEAD}`;
  ctx.letterSpacing = "6px";
  brandLock(ctx, brand, M, 132);
  ctx.letterSpacing = "0px";

  ctx.fillStyle = C.muted;
  ctx.font = `600 28px ${FONT_HEAD}`;
  ctx.letterSpacing = "4px";
  ctx.fillText("CORNER MISMATCHES", M, 186);
  ctx.letterSpacing = "0px";

  const home = fixture.is_home ? row.name : fixture.opponent;
  const away = fixture.is_home ? fixture.opponent : row.name;
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, home || "", { size: 66, max: W, family: FONT_HEAD });
  ctx.fillText(home || "", M, 268);
  ctx.fillStyle = C.muted;
  ctx.font = `500 32px ${FONT_BODY}`;
  ctx.fillText("v", M, 332);
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, away || "", { size: 66, max: W - 46, family: FONT_HEAD });
  ctx.fillText(away || "", M + 46, 332);

  const where = [
    (useFlags ? flagFor(row.league_id) : null) || countryCodeFor(row.league_id), kickoff,
  ].filter(Boolean).join("  ·  ");
  if (where) {
    ctx.fillStyle = C.muted;
    ctx.font = `500 28px ${FONT_BODY}`;
    ctx.fillText(where, M, 396);
  }

  // --- the two numbers that are the angle, each over its own recent form ---
  const ev = row.evidence || {};
  const panelY = 456;
  const hasBars = !!(ev.team?.recent?.length || ev.opponent?.recent?.length);
  const panelH = hasBars ? 452 : 320;
  const halfW = (W - 24) / 2;
  const half = (x, kicker, name, value, tone, detail) => {
    ctx.fillStyle = C.card;
    roundRect(ctx, x, panelY, halfW, panelH, 26);
    ctx.fill();
    ctx.strokeStyle = `${tone}44`;
    ctx.lineWidth = 2;
    ctx.stroke();
    // A colour stripe down the edge, so the two sides read as opposed at a glance.
    ctx.fillStyle = tone;
    roundRect(ctx, x, panelY, 8, panelH, 4);
    ctx.fill();

    ctx.fillStyle = tone;
    ctx.font = `700 24px ${FONT_HEAD}`;
    ctx.letterSpacing = "3px";
    ctx.fillText(kicker, x + 34, panelY + 50);
    ctx.letterSpacing = "0px";
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, name || "", { size: 36, max: halfW - 66, weight: 600, family: FONT_HEAD });
    ctx.fillText(name || "", x + 34, panelY + 104);
    ctx.fillStyle = tone;
    ctx.font = `600 104px ${FONT_DATA}`;
    ctx.fillText(value, x + 34, panelY + 196);
    ctx.fillStyle = C.muted;
    ctx.font = `500 25px ${FONT_BODY}`;
    ctx.fillText("corners a game", x + 34, panelY + 262);

    const runs = detail?.recent || [];
    if (!runs.length) return;
    ctx.strokeStyle = C.border;
    ctx.beginPath();
    ctx.moveTo(x + 34, panelY + 296);
    ctx.lineTo(x + halfW - 34, panelY + 296);
    ctx.stroke();
    ctx.fillStyle = C.muted;
    ctx.font = `600 19px ${FONT_DATA}`;
    ctx.letterSpacing = "2px";
    ctx.fillText(gamesLabel(detail, runs.length), x + 34, panelY + 332);
    ctx.letterSpacing = "0px";
    drawGames(ctx, runs, { x: x + 34, y: panelY + 356, w: halfW - 68, h: 60, tone });
  };
  half(M, "WINS", row.name, Number(row.team_for || 0).toFixed(1), C.solid, ev.team);
  half(M + halfW + 24, "CONCEDES", fixture.opponent,
       Number(row.opp_conceded || 0).toFixed(1), "#F99B2F", ev.opponent);

  // THE BOTTOM OF THE PAGE IS FIXED, and everything else fits around it. Instagram draws
  // its own controls over roughly the last 250px, so the call to action sits where the
  // other stories put it and the slip is placed UP from there — the first cut of this
  // grew downward from the copy instead and pushed the button under Instagram's UI.
  const slipH = 300;
  const ctaY = STORY_H - 340;
  const slipY = ctaY - 46 - slipH;

  // --- the hook: ONE line, big, CENTRED in whatever band is left. Three paragraphs was a
  // page, not a post — and a fixed offset left a visible hole above the slip. ---
  const hook = angleWhy(row, fixture)[1];
  if (hook) {
    ctx.font = `600 40px ${FONT_HEAD}`;
    const lns = wrapText(ctx, hook, W);
    const bandTop = panelY + panelH;
    const blockH = lns.length * 52;
    let hy = bandTop + Math.max(56, (slipY - bandTop - blockH) / 2);
    lns.forEach((ln) => {
      ctx.fillStyle = C.text;
      ctx.font = `600 40px ${FONT_HEAD}`;
      ctx.fillText(ln, M, hy);
      hy += 52;
    });
  }

  // --- THE BETSLIP. Light card on a dark field: the one shape a punter reads instantly. ---
  ctx.fillStyle = C.text;                      // near-white, so it lifts off the page
  roundRect(ctx, M, slipY, W, slipH, 28);
  ctx.fill();

  ctx.fillStyle = "#6B7683";
  ctx.font = `700 22px ${FONT_HEAD}`;
  ctx.letterSpacing = "4px";
  ctx.fillText("MODEL BETSLIP", M + 40, slipY + 52);
  ctx.letterSpacing = "0px";

  // Selection and line — PUBLIC, because a probability with no line is 62% of nothing.
  ctx.fillStyle = "#0B0F14";
  ctx.font = fitFont(ctx, row.name || "", { size: 40, max: W - 320, weight: 700, family: FONT_HEAD });
  ctx.fillText(row.name || "", M + 40, slipY + 116);
  ctx.fillStyle = "#0BA879";
  ctx.font = `600 46px ${FONT_DATA}`;
  ctx.fillText(`${row.line ?? ""}+ corners`, M + 40, slipY + 178);

  if (row.prob != null) {
    ctx.fillStyle = "#6B7683";
    ctx.font = `500 26px ${FONT_BODY}`;
    ctx.fillText(`Model gives it ${Math.round(row.prob)}%`, M + 40, slipY + 236);
  }

  // The price. The only thing held back, in the box a price belongs in.
  const boxW = 210;
  const boxX = M + W - boxW - 40;
  ctx.fillStyle = "#E4E8EC";
  roundRect(ctx, boxX, slipY + 84, boxW, 128, 18);
  ctx.fill();
  blurred(ctx, () => {
    ctx.fillStyle = "#0B0F14";
    ctx.font = `600 62px ${FONT_DATA}`;
    ctx.textAlign = "center";
    ctx.fillText(Number(row.fair_odds || 0).toFixed(2), boxX + boxW / 2, slipY + 148);
    ctx.textAlign = "left";
  }, blurRadius);
  ctx.fillStyle = "#6B7683";
  ctx.font = `600 20px ${FONT_BODY}`;
  ctx.textAlign = "center";
  ctx.fillText("MODEL PRICE", boxX + boxW / 2, slipY + 236);
  ctx.textAlign = "left";

  // --- the ask ---
  ctx.fillStyle = C.primary;
  roundRect(ctx, M, ctaY, W, 104, 52);
  ctx.fill();
  ctx.fillStyle = "#00181C";
  ctx.font = fitFont(ctx, cta, { size: 38, max: W - 140, family: FONT_HEAD });
  ctx.textAlign = "center";
  ctx.fillText(cta, STORY_W / 2, ctaY + 54);
  ctx.fillStyle = C.muted;
  ctx.font = `500 25px ${FONT_BODY}`;
  ctx.fillText("corner-model", STORY_W / 2, ctaY + 158);
  ctx.textAlign = "left";

  return canvas;
};

// ----------------------------- How it landed -----------------------------
//
// The preview story asks people to believe a percentage. This one shows what happened,
// and it is the more persuasive of the two by a distance: "we said 63% chance of 5+" is a
// claim, "it finished on 11" is a fact anyone can check.
//
// THE COUNT IS THE ANIMATION. A number climbing 0 → 11 is watched to the end; the same
// number sitting still is read and scrolled past. Everything else on the image exists to
// say what that number was measured against.
//
// NO PRICE HERE EITHER. Same rule as every other public image: the line and the outcome
// go out, the model's price stays on the site.

/** Won, lost or pushed — in the words and colours the site already uses for each. */
export const resultVerdict = (result) => {
  if (result === "win") return { word: "LANDED", tone: "#39D0A3", sub: "as called" };
  if (result === "loss") return { word: "MISSED", tone: "#F2557E", sub: "it happens" };
  if (result === "void") return { word: "PUSH", tone: "#98A4B3", sub: "exact line — stake back" };
  return null;      // pending has no story to tell yet
};

/**
 * What the result did relative to the line, in one phrase.
 *
 * Says the MARGIN rather than repeating the two numbers already on the image. "Six clear"
 * is the part a reader would have to work out themselves, and it is the part that makes a
 * 63% call look like the right call rather than a lucky one.
 */
export const resultMargin = (value, line, direction = "over") => {
  if (value == null || line == null) return "";
  const by = direction === "under" ? line - value : value - line;
  if (by === 0) return "bang on the line";
  if (by < 0) return `${Math.abs(by)} short`;
  return by === 1 ? "1 clear" : `${by} clear`;
};


/**
 * A plain number line, for results that have no stored distribution behind them.
 *
 * Without this the image had a hole: the curve is the only thing between the headline and
 * the call to action, and an angle logged by hand carries no distribution, so a third of
 * the picture came out empty. This says the same thing the curve's pin says — here is the
 * line, here is where the game finished — using only the two numbers every result has.
 */
const drawNumberLine = (ctx, { line, value, direction, tone, x, y, w, progress = 1,
                               h = 22, compact = false }) => {
  const top = Math.max(line, value) + Math.max(2, Math.round(Math.max(line, value) * 0.35));
  const at = (n) => x + (clamp01(n / top)) * w;
  // COMPACT IS THE SAME DRAWING AT ROW SCALE, not a second one. The results reel needs this
  // device ten times down one card, where the story has it once with room around it — so
  // the label under the tick and the pill floating above the bar are dropped and the
  // finishing count is set beside the bar instead. Everything that carries meaning — which
  // side of the line wins, where the line is, how far the bar ran past it — is identical,
  // because two drawings of one idea would eventually disagree about a result.
  const labelled = !compact;

  ctx.fillStyle = C.secondary;
  roundRect(ctx, x, y, w, h, h / 2);
  ctx.fill();

  // The winning side of the line, so "over" and "under" do not look identical.
  const from = direction === "under" ? x : at(line);
  const to = direction === "under" ? at(line) : x + w;
  ctx.fillStyle = `${C.primary}33`;
  roundRect(ctx, from, y, Math.max(2, to - from), h, h / 2);
  ctx.fill();

  // Where it finished, growing to its mark.
  const reach = at(value * clamp01(progress));
  ctx.fillStyle = tone;
  roundRect(ctx, x, y, Math.max(h, reach - x), h, h / 2);
  ctx.fill();

  // The line itself, as a hard tick — it is a threshold, not a quantity.
  ctx.strokeStyle = C.text;
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(at(line), y - 14);
  ctx.lineTo(at(line), y + h + 14);
  ctx.stroke();

  if (labelled) {
    ctx.textAlign = "center";
    ctx.fillStyle = C.muted;
    ctx.font = `500 26px ${FONT_BODY}`;
    ctx.fillText(direction === "under" ? `under ${line}` : `${line}+`, at(line), y + h + 46);

    ctx.font = `600 30px ${FONT_DATA}`;
    const cw = ctx.measureText(String(value)).width + 32;
    const cx = Math.min(Math.max(reach, x + cw / 2), x + w - cw / 2);
    ctx.globalAlpha = clamp01(progress);
    ctx.fillStyle = tone;
    roundRect(ctx, cx - cw / 2, y - 66, cw, 44, 22);
    ctx.fill();
    ctx.fillStyle = C.bg;
    ctx.fillText(String(value), cx, y - 43);
    ctx.globalAlpha = 1;
  }
  ctx.textAlign = "left";
};


/**
 * When the corners came, across the ninety minutes.
 *
 * THE PROVIDER DOES NOT GIVE THIS. Corners arrive from /fixtures/statistics as one count
 * per team — "corner kicks: 11" — and /fixtures/events, which is where goal and card
 * minutes come from, carries goals, cards, subs and VAR only. So these minutes can only
 * be supplied by hand, and where they are absent the strip is simply not drawn rather
 * than invented.
 *
 * WHY IT IS WORTH DRAWING ANYWAY. "It finished on 11" says the bet won. This says WHEN it
 * won and what happened afterwards — the run continuing past the line is the part that
 * makes a 5+ call look like a read on the game rather than a coin that landed right.
 */
const drawCornerTimeline = (ctx, { minutes = [], line, tone, x, y, w, progress = 1 }) => {
  const mins = [...minutes].sort((a, b) => a - b);
  if (!mins.length) return;
  const full = Math.max(90, Math.ceil(Math.max(...mins) / 5) * 5);
  const at = (m) => x + clamp01(m / full) * w;

  ctx.strokeStyle = C.border;
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(x, y);
  ctx.lineTo(x + w, y);
  ctx.stroke();

  // Half-time, because "four before the break" is how anyone actually describes a game.
  ctx.strokeStyle = `${C.muted}66`;
  ctx.lineWidth = 2;
  ctx.setLineDash([6, 8]);
  ctx.beginPath();
  ctx.moveTo(at(45), y - 34);
  ctx.lineTo(at(45), y + 34);
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.font = `500 24px ${FONT_DATA}`;
  ctx.fillStyle = C.muted;
  ctx.textAlign = "center";
  ctx.fillText("HT", at(45), y + 58);
  ctx.textAlign = "left";
  ctx.fillText("0'", x, y + 58);
  ctx.textAlign = "right";
  ctx.fillText(`${full}'`, x + w, y + 58);
  ctx.textAlign = "left";

  mins.forEach((m, i) => {
    // Each corner appears on its own beat, left to right, so the strip plays as the game
    // rather than arriving as a finished row of dots.
    const on = clamp01((progress - (i / mins.length) * 0.75) * 4);
    if (on <= 0) return;
    const won = i + 1 === line;          // the one that settled it
    const after = i + 1 > line;          // everything the run kept adding
    const r = won ? 17 : 11;
    ctx.globalAlpha = on;
    ctx.fillStyle = won ? tone : after ? `${tone}AA` : C.primary;
    ctx.beginPath();
    ctx.arc(at(m), y, r * on, 0, Math.PI * 2);
    ctx.fill();
    if (won) {
      ctx.strokeStyle = tone;
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(at(m), y - 26);
      ctx.lineTo(at(m), y - 58);
      ctx.stroke();
      ctx.font = `600 26px ${FONT_DATA}`;
      ctx.fillStyle = tone;
      ctx.textAlign = "center";
      ctx.fillText(`${m}'`, at(m), y - 78);
      ctx.font = `600 22px ${FONT_BODY}`;
      ctx.fillText("bet won", at(m), y - 112);
      ctx.textAlign = "left";
    }
    ctx.globalAlpha = 1;
  });
};


/**
 * The bet slip, as a compact strip.
 *
 * WHY IT IS WORTH PUTTING ON: everything else on the image is the site's own account of
 * itself. The slip is the bookmaker's, and it is the one element a reader has no reason to
 * doubt — it carries the price that was actually available and what it actually returned.
 *
 * THE MODEL'S PRICE IS STILL NOT HERE. What this shows is the BOOK's odds, the number
 * anyone could have got by walking into the same market. The model's fair price is the
 * paid half and stays blurred wherever it appears.
 */
const drawSlip = (ctx, { selection, market, odds, stake, returns, currency = "£", tone,
                         x, y, w, progress = 1 }) => {
  const h = 132;
  faded(ctx, clamp01(progress), () => {
    ctx.fillStyle = C.card;
    roundRect(ctx, x, y, w, h, 20);
    ctx.fill();
    ctx.strokeStyle = `${tone}55`;
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = tone;
    roundRect(ctx, x, y, 8, h, 4);
    ctx.fill();

    ctx.fillStyle = C.muted;
    ctx.font = `500 22px ${FONT_BODY}`;
    ctx.letterSpacing = "2px";
    ctx.fillText("BET SLIP", x + 36, y + 32);
    ctx.letterSpacing = "0px";

    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, selection, { size: 34, max: w - 260, weight: 600, family: FONT_HEAD });
    ctx.fillText(selection, x + 36, y + 74);
    if (market) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 24px ${FONT_BODY}`;
      ctx.fillText(market, x + 36, y + 108);
    }

    // The money, right-aligned so the returned figure is the last thing read.
    ctx.textAlign = "right";
    if (odds != null) {
      ctx.fillStyle = C.text;
      ctx.font = `600 34px ${FONT_DATA}`;
      ctx.fillText(`@ ${Number(odds).toFixed(2)}`, x + w - 36, y + 42);
    }
    if (stake != null && returns != null) {
      ctx.fillStyle = tone;
      ctx.font = `600 40px ${FONT_DATA}`;
      ctx.fillText(`${currency}${Number(returns).toFixed(2)}`, x + w - 36, y + 92);
      ctx.fillStyle = C.muted;
      ctx.font = `500 22px ${FONT_BODY}`;
      ctx.fillText(`from ${currency}${Number(stake).toFixed(2)}`, x + w - 36, y + 122);
    }
    ctx.textAlign = "left";
  });
  return h;
};


/**
 * The REAL slip, laid over the graphic.
 *
 * A drawn slip panel is still the site talking about itself. This is the bookmaker's own
 * screenshot — their layout, their WON stamp, their numbers — which is the one thing on
 * the image a reader cannot suspect us of having composed. It is proof in a way a
 * redrawn version can never be.
 *
 * IT ARRIVES LATE AND ON TOP. The count has already climbed and the verdict is already
 * read by the time this lands, so the animation underneath still does its work — the slip
 * confirms the story rather than replacing it. Dropped in slightly rotated with a shadow
 * under it, because a screenshot lying ON the design reads as evidence, while one aligned
 * flush to the grid reads as another panel we drew.
 *
 * `img` is anything canvas can draw: an HTMLImageElement, an ImageBitmap, another canvas.
 */
const drawSlipImage = (ctx, { img, x, y, w, progress = 1, tilt = -1.6 }) => {
  if (!img) return;
  const iw = img.naturalWidth || img.width;
  const ih = img.naturalHeight || img.height;
  if (!iw || !ih) return;
  const t = clamp01(progress);
  if (t <= 0) return;
  const h = w * (ih / iw);
  // Settles rather than pops: overshoots nothing, just closes the last few percent.
  const scale = 0.94 + 0.06 * ease(t);
  ctx.save();
  ctx.globalAlpha = t;
  ctx.translate(x + w / 2, y + h / 2);
  ctx.rotate((tilt * Math.PI) / 180);
  ctx.scale(scale, scale);
  ctx.shadowColor = "rgba(0,0,0,0.55)";
  ctx.shadowBlur = 48;
  ctx.shadowOffsetY = 16;
  // A plate behind it, so a slip with transparent or light edges still sits on something.
  ctx.fillStyle = C.bg;
  roundRect(ctx, -w / 2, -h / 2, w, h, 24);
  ctx.fill();
  ctx.shadowColor = "transparent";
  ctx.shadowBlur = 0;
  ctx.shadowOffsetY = 0;
  ctx.save();
  roundRect(ctx, -w / 2, -h / 2, w, h, 24);
  ctx.clip();
  ctx.drawImage(img, -w / 2, -h / 2, w, h);
  ctx.restore();
  ctx.restore();
  return h;
};

export const renderResultStory = (canvas, {
  homeName = "", awayName = "", leagueId = "", kickoff = "",
  team = "", line = 0, direction = "over", subject = "team",
  value = 0, result = "win", prob = null,
  dist = [],
  // FULL CONTEXT, all optional. Scores are in the synced data; corner minutes are not
  // available from the provider at all and can only be passed in by hand.
  homeGoals = null, awayGoals = null,
  homeCorners = null, awayCorners = null,
  cornerMinutes = [],
  slip = null,
  slipImage = null,
  cta = "The full record on the site", brand = "THE CORNER MODEL",
  progress = 1,
} = {}) => {
  const P = clamp01(progress);
  const done = P >= 1;
  canvas.width = STORY_W;
  canvas.height = STORY_H;
  const ctx = canvas.getContext("2d");
  const v = resultVerdict(result) || resultVerdict("win");

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, STORY_W, STORY_H);
  // The glow takes the verdict's colour rather than the brand's, so a miss does not
  // arrive dressed in the same triumphant cyan as a win.
  const glow = ctx.createRadialGradient(STORY_W / 2, 240, 60, STORY_W / 2, 240, 900);
  glow.addColorStop(0, `${v.tone}2A`);
  glow.addColorStop(1, `${v.tone}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, STORY_W, 1100);

  ctx.textBaseline = "middle";
  const useFlags = flagsRender(ctx);
  faded(ctx, done ? 1 : seg(P, 0, 0.07), () => {
    ctx.fillStyle = C.primary;
    ctx.font = `700 30px ${FONT_HEAD}`;
    ctx.letterSpacing = "6px";
    brandLock(ctx, brand, 72, 180);
    ctx.letterSpacing = "0px";

    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, homeName, { size: 62, max: STORY_W - 144, family: FONT_HEAD });
    ctx.fillText(homeName, 72, 268);
    ctx.fillStyle = C.muted;
    ctx.font = `500 32px ${FONT_BODY}`;
    ctx.fillText("v", 72, 328);
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, awayName, { size: 62, max: STORY_W - 200, family: FONT_HEAD });
    ctx.fillText(awayName, 112, 328);

    const flag = useFlags ? flagFor(leagueId) : null;
    const where = [flag || countryCodeFor(leagueId), kickoff].filter(Boolean).join("  ·  ");
    if (where) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 28px ${FONT_BODY}`;
      ctx.fillText(where, 72, 392);
    }
  });

  // THE VERDICT, stamped before the number so the reader knows which way to feel about
  // the count while it is still climbing.
  faded(ctx, done ? 1 : seg(P, 0.05, 0.14), () => {
    ctx.font = `700 34px ${FONT_HEAD}`;
    ctx.letterSpacing = "3px";
    const w = ctx.measureText(v.word).width + 56;
    ctx.fillStyle = `${v.tone}22`;
    roundRect(ctx, 72, 452, w, 66, 33);
    ctx.fill();
    ctx.strokeStyle = `${v.tone}88`;
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = v.tone;
    ctx.fillText(v.word, 100, 487);
    ctx.letterSpacing = "0px";
  });

  // THE COUNT. Counts up from zero to what the game actually produced.
  const climb = done ? 1 : seg(P, 0.10, 0.62);
  faded(ctx, done ? 1 : seg(P, 0.08, 0.16), () => {
    ctx.fillStyle = v.tone;
    ctx.font = `600 230px ${FONT_DATA}`;
    ctx.fillText(String(Math.round(value * climb)), 72, 690);

    ctx.fillStyle = C.text;
    ctx.font = `600 42px ${FONT_HEAD}`;
    ctx.fillText(subject === "match" ? "corners in the match" : `corners for ${team}`, 72, 828);
  });

  // WHAT IT WAS MEASURED AGAINST — the call, and how far clear it finished.
  faded(ctx, done ? 1 : seg(P, 0.62, 0.74), () => {
    const called = direction === "under" ? `under ${line}` : `${line}+`;
    ctx.fillStyle = C.muted;
    ctx.font = `500 34px ${FONT_BODY}`;
    const said = prob != null
      ? `We called ${called} at ${Math.round(prob)}%`
      : `We called ${called}`;
    ctx.fillText(said, 72, 900);
    const margin = resultMargin(value, line, direction);
    if (margin) {
      ctx.fillStyle = v.tone;
      ctx.font = `700 40px ${FONT_HEAD}`;
      ctx.fillText(margin, 72, 958);
    }
  });

  // THE SCORELINE. Both scores, because a corner count without the game around it is a
  // statistic rather than a story: eleven corners while winning 2-0 and eleven while
  // chasing a goal are different games, and the reader can tell which.
  // A slip screenshot is tall and lands over this band, so the drawn scoreline would be
  // covered by it — cheaper to not draw it than to draw it underneath.
  const hasScore = homeGoals != null && awayGoals != null && !slipImage;
  const hasCorners = homeCorners != null && awayCorners != null && !slipImage;
  if (hasScore || hasCorners) {
    faded(ctx, done ? 1 : seg(P, 0.70, 0.82), () => {
      let sy = 1030;
      const pair = (label, a, b) => {
        ctx.fillStyle = C.muted;
        ctx.font = `500 26px ${FONT_BODY}`;
        ctx.fillText(label, 72, sy);
        ctx.fillStyle = C.text;
        ctx.font = `600 44px ${FONT_DATA}`;
        ctx.fillText(`${a} - ${b}`, 260, sy);
        sy += 62;
      };
      if (hasScore) pair("Final score", homeGoals, awayGoals);
      if (hasCorners) pair("Corners", homeCorners, awayCorners);
    });
  }
  const below = (hasScore || hasCorners) ? 1180 : 1100;

  // ONE PANEL, chosen by how much it actually says. The timeline wins outright — when the
  // bet was won and that the run carried on past it is the richest thing available. The
  // SLIP comes next: it is the bookmaker's account rather than the site's own, which makes
  // it the one element on the image a reader has no reason to doubt. Then the published
  // curve, then a bare number line.
  //
  // Only one, because with a scoreline above them there is not room for two — drawn
  // together, the slip card landed straight over the bars.
  if (slipImage) {
    // Sized and placed to clear the margin line above it and the call to action below —
    // at full width it clipped "6 clear" on one edge and the pill on the other.
    drawSlipImage(ctx, { img: slipImage, x: 190, y: 986, w: 700,
                         progress: done ? 1 : seg(P, 0.58, 0.80) });
  } else if (cornerMinutes?.length) {
    faded(ctx, done ? 1 : seg(P, 0.30, 0.42), () => {
      drawCornerTimeline(ctx, {
        minutes: cornerMinutes, line, tone: v.tone,
        x: 72, y: below + 190, w: STORY_W - 144,
        progress: done ? 1 : seg(P, 0.32, 0.86),
      });
    });
  } else if (slip) {
    drawSlip(ctx, { ...slip, tone: v.tone, x: 72, y: below + 130, w: STORY_W - 144,
                    progress: done ? 1 : seg(P, 0.62, 0.80) });
  } else if (dist?.length) {
    drawCurve(ctx, dist, line, {
      // Sits lower and taller than the preview story's curve: there is no market list
      // under it here, and at the preview's position it left a third of the image empty.
      x: 72, y: below + 100, w: STORY_W - 144,
      h: Math.max(180, 1460 - (below + 100)),
      progress: done ? 1 : clamp01((P - 0.16) / 0.5),
      mark: value, markTone: v.tone,
      markAt: done ? 1 : seg(P, 0.66, 0.82),
    });
  } else {
    // No curve stored — an angle logged by hand rather than snapshotted. The number line
    // carries the same argument from the two numbers every result has.
    faded(ctx, done ? 1 : seg(P, 0.62, 0.78), () => {
      drawNumberLine(ctx, { line, value, direction, tone: v.tone,
                            x: 72, y: below + 160, w: STORY_W - 144,
                            progress: done ? 1 : seg(P, 0.64, 0.9) });
    });
  }

  faded(ctx, done ? 1 : seg(P, 0.86, 1), () => {
    const ctaY = STORY_H - 340;
    ctx.fillStyle = C.primary;
    roundRect(ctx, 72, ctaY, STORY_W - 144, 108, 54);
    ctx.fill();
    ctx.fillStyle = "#00181C";
    ctx.font = `700 38px ${FONT_HEAD}`;
    ctx.textAlign = "center";
    ctx.fillText(cta, STORY_W / 2, ctaY + 56);
    ctx.fillStyle = C.muted;
    ctx.font = `500 26px ${FONT_BODY}`;
    ctx.fillText("corner-model", STORY_W / 2, ctaY + 168);
    ctx.textAlign = "left";
  });

  return canvas;
};

// ----------------------------- The same result, landscape -----------------------------
//
// WHY A SECOND LAYOUT RATHER THAN A CROP. A Story is 9:16 and X's timeline is 16:9. Posting
// the portrait file to X pillarboxes it: the video plays as a narrow strip down the middle
// with two black columns either side, and the number that is the entire point ends up about
// a third of the height it was designed for. Cropping is worse — the count and the curve are
// at opposite ends of a tall image, so any 16:9 window loses one of them.
//
// So the elements are re-composed rather than re-scaled: the argument goes down the left,
// the evidence sits on the right, and both are full size.
export const WIDE_W = 1920;
export const WIDE_H = 1080;

export const renderResultWide = (canvas, {
  homeName = "", awayName = "", leagueId = "", kickoff = "",
  team = "", line = 0, direction = "over", subject = "team",
  value = 0, result = "win", prob = null, dist = [],
  homeGoals = null, awayGoals = null, homeCorners = null, awayCorners = null,
  cornerMinutes = [],
  slip = null,
  slipImage = null,
  cta = "The full record on the site", brand = "THE CORNER MODEL",
  progress = 1,
} = {}) => {
  const P = clamp01(progress);
  const done = P >= 1;
  canvas.width = WIDE_W;
  canvas.height = WIDE_H;
  const ctx = canvas.getContext("2d");
  const v = resultVerdict(result) || resultVerdict("win");

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, WIDE_W, WIDE_H);
  const glow = ctx.createRadialGradient(340, 400, 60, 340, 400, 900);
  glow.addColorStop(0, `${v.tone}26`);
  glow.addColorStop(1, `${v.tone}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, WIDE_W, WIDE_H);

  ctx.textBaseline = "middle";
  const useFlags = flagsRender(ctx);
  const L = 90;                  // left column
  const R = 900;                 // right column starts here

  faded(ctx, done ? 1 : seg(P, 0, 0.07), () => {
    ctx.fillStyle = C.primary;
    ctx.font = `700 26px ${FONT_HEAD}`;
    ctx.letterSpacing = "6px";
    brandLock(ctx, brand, L, 110);
    ctx.letterSpacing = "0px";

    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, homeName, { size: 56, max: R - L - 80, family: FONT_HEAD });
    ctx.fillText(homeName, L, 186);
    ctx.fillStyle = C.muted;
    ctx.font = `500 28px ${FONT_BODY}`;
    ctx.fillText("v", L, 242);
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, awayName, { size: 56, max: R - L - 120, family: FONT_HEAD });
    ctx.fillText(awayName, L + 40, 242);

    const flag = useFlags ? flagFor(leagueId) : null;
    const where = [flag || countryCodeFor(leagueId), kickoff].filter(Boolean).join("  ·  ");
    if (where) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 26px ${FONT_BODY}`;
      ctx.fillText(where, L, 300);
    }
  });

  faded(ctx, done ? 1 : seg(P, 0.05, 0.14), () => {
    ctx.font = `700 30px ${FONT_HEAD}`;
    ctx.letterSpacing = "3px";
    const w = ctx.measureText(v.word).width + 52;
    ctx.fillStyle = `${v.tone}22`;
    roundRect(ctx, L, 348, w, 60, 30);
    ctx.fill();
    ctx.strokeStyle = `${v.tone}88`;
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = v.tone;
    ctx.fillText(v.word, L + 26, 380);
    ctx.letterSpacing = "0px";
  });

  const climb = done ? 1 : seg(P, 0.10, 0.62);
  faded(ctx, done ? 1 : seg(P, 0.08, 0.16), () => {
    ctx.fillStyle = v.tone;
    ctx.font = `600 200px ${FONT_DATA}`;
    ctx.fillText(String(Math.round(value * climb)), L, 550);
    ctx.fillStyle = C.text;
    ctx.font = `600 38px ${FONT_HEAD}`;
    ctx.fillText(subject === "match" ? "corners in the match" : `corners for ${team}`, L, 672);
  });

  faded(ctx, done ? 1 : seg(P, 0.62, 0.74), () => {
    const called = direction === "under" ? `under ${line}` : `${line}+`;
    ctx.fillStyle = C.muted;
    ctx.font = `500 30px ${FONT_BODY}`;
    ctx.fillText(prob != null ? `We called ${called} at ${Math.round(prob)}%` : `We called ${called}`,
                 L, 730);
    const margin = resultMargin(value, line, direction);
    if (margin) {
      ctx.fillStyle = v.tone;
      ctx.font = `700 36px ${FONT_HEAD}`;
      ctx.fillText(margin, L, 782);
    }
    let sy = 848;
    const pair = (label, a, b) => {
      ctx.fillStyle = C.muted;
      ctx.font = `500 24px ${FONT_BODY}`;
      ctx.fillText(label, L, sy);
      ctx.fillStyle = C.text;
      ctx.font = `600 36px ${FONT_DATA}`;
      ctx.fillText(`${a} - ${b}`, L + 180, sy);
      sy += 54;
    };
    if (homeGoals != null && awayGoals != null) pair("Final score", homeGoals, awayGoals);
    if (homeCorners != null && awayCorners != null) pair("Corners", homeCorners, awayCorners);
  });

  // The evidence column. Same order of preference as the portrait story.
  const rw = WIDE_W - R - 90;
  if (slipImage) {
    drawSlipImage(ctx, { img: slipImage, x: R + rw / 2 - 260, y: 150, w: 520,
                         progress: done ? 1 : seg(P, 0.58, 0.80) });
  } else if (cornerMinutes?.length) {
    faded(ctx, done ? 1 : seg(P, 0.30, 0.42), () => {
      drawCornerTimeline(ctx, { minutes: cornerMinutes, line, tone: v.tone,
                                x: R, y: 540, w: rw,
                                progress: done ? 1 : seg(P, 0.32, 0.86) });
    });
  } else if (dist?.length) {
    drawCurve(ctx, dist, line, {
      x: R, y: 300, w: rw, h: slip ? 380 : 460,
      progress: done ? 1 : clamp01((P - 0.16) / 0.5),
      mark: value, markTone: v.tone,
      markAt: done ? 1 : seg(P, 0.66, 0.82),
    });
  } else {
    faded(ctx, done ? 1 : seg(P, 0.62, 0.78), () => {
      drawNumberLine(ctx, { line, value, direction, tone: v.tone, x: R, y: 540, w: rw,
                            progress: done ? 1 : seg(P, 0.64, 0.9) });
    });
  }

  if (slip) {
    drawSlip(ctx, { ...slip, tone: v.tone, x: R, y: 780, w: rw,
                    progress: done ? 1 : seg(P, 0.78, 0.92) });
  }

  faded(ctx, done ? 1 : seg(P, 0.86, 1), () => {
    const w = 560;
    const x = WIDE_W - 90 - w;
    ctx.fillStyle = C.primary;
    roundRect(ctx, x, WIDE_H - 160, w, 92, 46);
    ctx.fill();
    ctx.fillStyle = "#00181C";
    ctx.font = `700 32px ${FONT_HEAD}`;
    ctx.textAlign = "center";
    ctx.fillText(cta, x + w / 2, WIDE_H - 114);
    ctx.textAlign = "left";
  });

  return canvas;
};

// ----------------------------- The record card -----------------------------
//
// The aggregate, not one game: how many of the posted angles landed, over what period,
// with the outcomes drawn as a strip so the misses are visible rather than summarised.
//
// WHAT IT MAY CLAIM IS DECIDED ELSEWHERE. lib/recordCard builds the content and enforces
// the three rules that matter — a card that would hide every miss is made to show one, a
// rate never appears without its denominator, and no units figure appears at all because
// the data cannot support one. Those rules live in a tested module rather than in here,
// because drawing code is where a rule goes to be quietly forgotten.
//
// TWO SHAPES. 1080x1350 is the Instagram feed post; 1080x1920 is the story. Same content,
// and the strip fits more on the taller one.

export const FEED_W = 1080;
export const FEED_H = 1350;
/** The most board rows the 4:5 feed shape holds before it needs the taller 9:16 one. */
export const FEED_ROWS = 5;

const TONE = { win: "#39D0A3", loss: "#F2557E", void: "#3B4654" };

/**
 * Draw the strip of outcomes as squares that wrap.
 *
 * SQUARES RATHER THAN A SPARKLINE, because a line implies a running total and this is not
 * one — it is a sequence of independent calls. A rising line would be a claim about
 * compounding returns that nothing here measures.
 */
/**
 * The largest cell that lets the whole strip fit the space it has been given.
 *
 * SIZED TO THE SPACE RATHER THAN FIXED, because the two shapes have very different amounts
 * of it and the same strip drawn at a fixed 44px left roughly half a story card empty — a
 * card that looks unfinished rather than confident. Walking the size down from the top also
 * means a short record gets big squares and a long one gets small ones, which is the right
 * way round: fewer results should not read as less to show.
 */
const fitStrip = (n, w, h, gap = 12, max = 104, min = 26) => {
  for (let cell = max; cell >= min; cell -= 2) {
    const perRow = Math.max(1, Math.floor((w + gap) / (cell + gap)));
    if (Math.ceil(n / perRow) * (cell + gap) <= h) return { cell, perRow };
  }
  const perRow = Math.max(1, Math.floor((w + gap) / (min + gap)));
  return { cell: min, perRow };
};

/** How tall the strip will actually be, so the caller can centre it in its space. */
const stripHeight = (n, w, h, gap = 12) => {
  if (!n) return 0;
  const { cell, perRow } = fitStrip(n, w, h, gap);
  return Math.ceil(n / perRow) * (cell + gap) - gap;
};

const drawStrip = (ctx, strip, { x, y, w, h, gap = 12 }) => {
  if (!strip.length) return y;
  const { cell, perRow } = fitStrip(strip.length, w, h, gap);
  strip.forEach((result, i) => {
    const cx = x + (i % perRow) * (cell + gap);
    const cy = y + Math.floor(i / perRow) * (cell + gap);
    ctx.fillStyle = TONE[result] || TONE.void;
    roundRect(ctx, cx, cy, cell, cell, Math.round(cell * 0.2));
    ctx.fill();
  });
  return y + Math.ceil(strip.length / perRow) * (cell + gap);
};

/**
 * The record card. `card` is whatever lib/recordCard.cardFrom returned.
 *
 * Returns false and draws nothing when handed null — which is what cardFrom gives back
 * when nothing has settled. A graphic reading "0 of 0" is a claim about a record that has
 * not been made yet, and the honest response is to not post one.
 */
export const renderRecordCard = (canvas, {
  card = null, shape = "feed", site = "thecornermodel.com", brand = "THE CORNER MODEL",
} = {}) => {
  if (!card) return false;
  const W = FEED_W;
  const H = shape === "story" ? STORY_H : FEED_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 200, 60, W / 2, 200, 820);
  glow.addColorStop(0, `${C.primary}22`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, Math.min(900, H));

  ctx.textBaseline = "middle";
  const pad = 72;
  let y = shape === "story" ? 240 : 150;

  ctx.fillStyle = C.primary;
  ctx.font = `700 30px ${FONT_HEAD}`;
  ctx.letterSpacing = "6px";
  brandLock(ctx, brand, pad, y);
  ctx.letterSpacing = "0px";

  y += shape === "story" ? 130 : 110;
  ctx.fillStyle = C.muted;
  ctx.font = `600 34px ${FONT_BODY}`;
  ctx.fillText("Posted before kick-off", pad, y);

  // THE FRACTION IS THE HEADLINE, not the percentage. "31 of 47" is checkable against the
  // record on the site; "66%" is a number a reader has to take on trust.
  y += 120;
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, card.big, { size: 168, max: W - pad * 2, family: FONT_HEAD });
  ctx.fillText(card.big, pad, y);

  y += 110;
  ctx.fillStyle = C.solid;
  ctx.font = `600 52px ${FONT_DATA}`;
  ctx.fillText(`${card.rate}%`, pad, y);
  ctx.fillStyle = C.muted;
  ctx.font = `500 34px ${FONT_BODY}`;
  const suffix = [card.period, card.voided ? `${card.voided} void` : "",
                  card.pending ? `${card.pending} pending` : ""].filter(Boolean).join("  ·  ");
  ctx.fillText(suffix, pad + ctx.measureText(`${card.rate}%`).width + 140, y);

  // ANCHORED FROM THE BOTTOM UP, so the strip gets whatever is left rather than the card
  // getting whatever the strip did not use. Drawn top-down, the closing lines landed
  // wherever the strip happened to end and left ~900px of empty card underneath on a
  // story — which reads as a graphic that failed to finish rendering.
  const footerTop = H - 150;
  const closingTop = footerTop - 170;
  y += 90;
  // CENTRED IN WHAT IS LEFT. The strip caps its cell size so a short record does not get
  // absurd blocks, which means it rarely fills the space exactly — and all of the slack
  // falling underneath reads as a card that ran out rather than one that was laid out.
  const stripSpace = closingTop - y - 40;
  const stripH = stripHeight(card.strip.length, W - pad * 2, stripSpace);
  drawStrip(ctx, card.strip, { x: pad, y: y + Math.max(0, (stripSpace - stripH) / 2),
                               w: W - pad * 2, h: stripSpace });

  // THE ARGUMENT, once, in the one place a sceptic looks. Everything above is a number;
  // this is the reason the numbers mean anything.
  let cy = closingTop;
  ctx.fillStyle = C.primary;
  ctx.font = `600 32px ${FONT_BODY}`;
  wrapText(ctx, card.basis, W - pad * 2).forEach((line) => {
    ctx.fillText(line, pad, cy);
    cy += 44;
  });

  ctx.fillStyle = C.muted;
  ctx.font = `500 28px ${FONT_BODY}`;
  cy += 10;
  wrapText(ctx, "Every row on the site, checkable against the actual result.",
           W - pad * 2).forEach((line) => {
    ctx.fillText(line, pad, cy);
    cy += 38;
  });

  // Pinned to the bottom rather than flowing, so the legal line cannot be pushed off a
  // taller card by a longer strip.
  ctx.fillStyle = C.text;
  ctx.font = `700 40px ${FONT_HEAD}`;
  ctx.fillText(site, pad, footerTop);
  ctx.fillStyle = C.muted;
  ctx.font = `500 24px ${FONT_BODY}`;
  ctx.fillText(card.legal, pad, H - 96);
  return true;
};

/**
 * One day's card: the day everyone wants to post, with the month they would rather not.
 *
 * WHY THE MONTH IS ON IT. A month card is whatever the month was. A day card is CHOSEN,
 * and the day that gets chosen is the good one — so on its own it is a true number
 * arranged into a false impression. The running record sat beside it is what makes it
 * honest, and it is also the only version of this graphic a rival account cannot copy,
 * because copying it means publishing their month.
 *
 * Units appear only when lib/recordCard could compute them over EVERY settled pick that
 * day. Where it could not, the card says why rather than leaving a gap — an absent number
 * on a results graphic reads as a bad day.
 */
export const renderDayCard = (canvas, {
  card = null, shape = "feed", site = "thecornermodel.com", brand = "THE CORNER MODEL",
} = {}) => {
  if (!card) return false;
  const W = FEED_W;
  const H = shape === "story" ? STORY_H : FEED_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const tone = card.clean ? C.solid : C.primary;

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 200, 60, W / 2, 200, 820);
  glow.addColorStop(0, `${tone}26`);
  glow.addColorStop(1, `${tone}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, Math.min(900, H));

  ctx.textBaseline = "middle";
  const pad = 72;
  let y = shape === "story" ? 230 : 145;

  ctx.fillStyle = C.primary;
  ctx.font = `700 30px ${FONT_HEAD}`;
  ctx.letterSpacing = "6px";
  brandLock(ctx, brand, pad, y);
  ctx.letterSpacing = "0px";

  y += shape === "story" ? 120 : 100;
  ctx.fillStyle = C.muted;
  ctx.font = `600 34px ${FONT_BODY}`;
  ctx.fillText(dayCardDate(card.date), pad, y);

  y += 118;
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, card.big, { size: 150, max: W - pad * 2, family: FONT_HEAD });
  ctx.fillText(card.big, pad, y);

  // The units line, or the reason there is not one.
  y += 100;
  if (card.units != null) {
    const sign = card.units >= 0 ? "+" : "";
    ctx.fillStyle = card.units >= 0 ? C.solid : "#F2557E";
    ctx.font = `600 62px ${FONT_DATA}`;
    ctx.fillText(`${sign}${card.units.toFixed(2)}u`, pad, y);
  } else if (card.unitsNote) {
    ctx.fillStyle = C.muted;
    ctx.font = `500 30px ${FONT_BODY}`;
    ctx.fillText(card.unitsNote, pad, y);
  }

  // EVERY PICK NAMED. A results card that reports only a score is asking to be taken on
  // trust; one that lists the calls can be checked against the games that were played.
  const footerTop = H - 150;
  const closingTop = footerTop - 130;
  y += 80;
  // CENTRED IN WHAT IS LEFT, for the same reason the month card's strip is: four picks
  // drawn from the top left ~300px of empty card above the closing line, which reads as a
  // graphic that stopped early rather than one that was laid out.
  const rowH = shape === "story" ? 62 : 54;
  const space = closingTop - y - 30;
  const room = Math.max(0, Math.floor(space / rowH));
  const shownPicks = card.picks.slice(0, room);
  y += Math.max(0, (space - shownPicks.length * rowH) / 2);
  shownPicks.forEach((p) => {
    ctx.fillStyle = TONE[p.result] || TONE.void;
    roundRect(ctx, pad, y - 13, 26, 26, 6);
    ctx.fill();
    ctx.fillStyle = C.text;
    ctx.font = `600 34px ${FONT_BODY}`;
    const label = `${p.name} ${p.line}`.trim();
    ctx.fillText(label, pad + 46, y);
    if (p.price) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 30px ${FONT_DATA}`;
      ctx.fillText(p.price.toFixed(2), pad + 46 + ctx.measureText("").width
        + Math.max(360, ctx.measureText(label).width + 40), y);
    }
    y += rowH;
  });

  // THE MONTH, beside the day. See the note above — this is the honesty mechanism, not a
  // stat, so it gets the accent rather than the muted grey.
  let cy = closingTop;
  if (card.context) {
    ctx.fillStyle = C.primary;
    ctx.font = `600 36px ${FONT_BODY}`;
    ctx.fillText(card.context, pad, cy);
    cy += 48;
  }
  ctx.fillStyle = C.muted;
  ctx.font = `500 28px ${FONT_BODY}`;
  ctx.fillText("Posted before kick-off. Every row checkable on the site.", pad, cy);

  ctx.fillStyle = C.text;
  ctx.font = `700 40px ${FONT_HEAD}`;
  ctx.fillText(site, pad, footerTop);
  ctx.fillStyle = C.muted;
  ctx.font = `500 24px ${FONT_BODY}`;
  ctx.fillText(card.legal, pad, H - 96);
  return true;
};

/** "Saturday 13 September" — spelled out, for the same reason periodOf is. */
const DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
                     "August", "September", "October", "November", "December"];
export const dayCardDate = (key = "") => {
  const [y, m, d] = String(key).split("-").map(Number);
  if (!y || !m || !d) return "";
  const dt = new Date(Date.UTC(y, m - 1, d));
  return `${DAY_NAMES[dt.getUTCDay()]} ${d} ${MONTH_NAMES[m - 1]}`;
};

/**
 * The morning slate: today's games as a table, in the shape a tipster slip uses.
 *
 * NO PLAYER PHOTOGRAPHY, and that is a decision rather than an omission. The cards this
 * imitates are built on cut-out press shots of the players involved, which are licensed
 * sports photography — reproducing them on a graphic that advertises a paid product is
 * somebody else's copyright, and the account posting it is the one that carries that. Club
 * badges are the same category, milder. So the league is a country chip, the way the rest
 * of this file already falls back when flag glyphs are missing, and the card earns its
 * weight from type and spacing instead. Which is the half of the reference that actually
 * made it readable.
 *
 * THE PRICE BOX IS DRAWN TWO DIFFERENT WAYS, and this is the reason the whole card exists
 * in a separate module with its own tests. A slip puts a big number on the right of every
 * row and a reader takes it for a bookmaker's price. Only a price somebody actually typed
 * in is one — see dailySlip.isBookPrice. The model's fair odds are a break-even figure,
 * and drawing them in the same box would publish a number nobody can bet to an audience
 * who would read it as one they can. So a book price gets the solid box, and a fair price
 * gets an outlined one with the word on it.
 *
 * `slip` is whatever lib/dailySlip.slipFrom returned. Null draws nothing and returns false:
 * a slate card with one row is worse than silence, and dailySlip decides that, not this.
 */
export const renderDailySlip = (canvas, {
  slip = null, site = "thecornermodel.com", brand = "THE CORNER MODEL",
  tagline = "DATA. DISCIPLINE. EXECUTION.",
} = {}) => {
  if (!slip || !slip.rows?.length) return false;
  const W = FEED_W;
  const H = FEED_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const pad = 56;
  const inner = W - pad * 2;

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  // Behind the headline rather than centred on the card: the table below is a grid of
  // boxes and a glow under it muddies the edges that make it readable.
  const glow = ctx.createRadialGradient(W / 2, 330, 80, W / 2, 330, 760);
  glow.addColorStop(0, `${C.primary}26`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 760);

  ctx.textBaseline = "middle";

  // ---- the band across the top
  ctx.fillStyle = C.text;
  ctx.font = `700 34px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, pad, 78);
  ctx.letterSpacing = "0px";

  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `600 19px ${FONT_BODY}`;
  ctx.letterSpacing = "3px";
  tagline.split(" ").forEach((word, i) => {
    ctx.fillText(word, W - pad, 62 + i * 26);
  });
  ctx.letterSpacing = "0px";
  ctx.textAlign = "left";

  ctx.strokeStyle = C.border;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(pad, 148);
  ctx.lineTo(W - pad, 148);
  ctx.stroke();

  // ---- THE TABLE IS CENTRED IN WHAT IS LEFT, not hung from one end.
  //
  // Anchored purely from the bottom, a three-row slate put ~290px of nothing between the
  // headline and the first row, which reads as a card that failed to finish rendering —
  // the same failure the record card hit from the opposite direction. Giving the headline a
  // FIXED block and centring the table in the remainder splits the slack in two, and rows
  // that grow to fill the space mean a short slate looks deliberate rather than thin.
  const footerY = H - 92;
  const caveatY = footerY - 74;
  const tableBottom = caveatY - (slip.priced === slip.n ? 30 : 48);
  const headBottom = 478;
  const gap = 14;
  const region = tableBottom - headBottom;
  const rowH = Math.max(84, Math.min(150, (region - (slip.n - 1) * gap) / slip.n));
  const tableH = slip.n * rowH + (slip.n - 1) * gap;
  // The slack above is CAPPED rather than split evenly. On a two-row slate an even split
  // pushed the table into the middle of the card with a hole above it and another below,
  // and the reader's eye lost the thread between the headline and the rows it is counting.
  // Held close to the headline, the remaining air pools above the footer, where the caveat
  // and the site name give it a bottom edge.
  const tableTop = headBottom + Math.min(90, Math.max(0, (region - tableH) / 2));

  // ---- the headline, in its own block rather than in whatever was left over
  const headCentre = (148 + headBottom) / 2;
  const count = String(slip.n);
  ctx.font = `700 210px ${FONT_HEAD}`;
  const countW = ctx.measureText(count).width;
  ctx.font = `700 96px ${FONT_HEAD}`;
  const wordW = ctx.measureText(slip.label).width;
  const headX = (W - (countW + 24 + wordW)) / 2;

  ctx.fillStyle = C.primary;
  ctx.font = `700 210px ${FONT_HEAD}`;
  ctx.fillText(count, headX, headCentre - 18);
  ctx.fillStyle = C.text;
  ctx.font = `700 96px ${FONT_HEAD}`;
  ctx.fillText(slip.label, headX + countW + 24, headCentre - 34);
  ctx.fillStyle = C.muted;
  ctx.font = `600 52px ${FONT_HEAD}`;
  ctx.letterSpacing = "10px";
  ctx.fillText("TODAY", headX + countW + 28, headCentre + 34);
  ctx.letterSpacing = "0px";

  // WHICH CLOCK THE TIMES ARE ON. A bare "13:30" against a game the reader knows kicks off
  // at 14:30 where they are reads as a card that got the fixture wrong, rather than as a
  // card stating a different zone.
  ctx.fillStyle = C.muted;
  ctx.font = `600 27px ${FONT_BODY}`;
  const dayLabel = [dayCardDate(slip.day), slip.zone ? `times ${slip.zone}` : ""]
    .filter(Boolean).join("  ·  ");
  if (dayLabel) {
    ctx.textAlign = "center";
    ctx.fillText(dayLabel, W / 2, headCentre + 104);
    ctx.textAlign = "left";
  }

  // ---- the rows
  //
  // Column edges are computed once rather than per row, so a long club name cannot push
  // the price box out of line on one row and not the others — a table whose right edge
  // moves reads as broken even when every value in it is right.
  // A COLUMN IS ONLY RESERVED WHEN SOMETHING FILLS IT. The chip column held 86px open for
  // every row even when no league resolved to a country, leaving a hole down the left; the
  // market column was sized by arithmetic that assumed "13:30" and overlapped its
  // neighbours the moment a real label was wider. Both are measured off what the rows
  // actually contain, once, so every row shares the same edges — a table whose right edge
  // moves from row to row reads as broken even when every value in it is correct.
  const anyChip = slip.rows.some((r) => countryCodeFor(r.leagueId));
  const priceW = 140;
  const priceX = W - pad - priceW - 18;
  const stakeW = slip.hasStakes ? 58 : 0;
  const stakeX = priceX - stakeW - 16;
  const chipX = pad + 18;
  const chipW = anyChip ? 60 : 0;
  const teamX = chipX + (anyChip ? chipW + 14 : 0);
  const teamW = 304;
  const timeX = teamX + teamW + 20;
  const timeW = 90;
  const marketX = timeX + timeW + 14;
  const marketW = Math.max(120, stakeX - marketX - 14);

  slip.rows.forEach((r, i) => {
    const y = tableTop + i * (rowH + gap);
    const mid = y + rowH / 2;

    ctx.fillStyle = C.card;
    roundRect(ctx, pad, y, inner, rowH, 14);
    ctx.fill();
    ctx.strokeStyle = C.border;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // The league, as a country code. See the note above about badges.
    const code = countryCodeFor(r.leagueId);
    if (anyChip && code) {
      ctx.fillStyle = C.secondary;
      roundRect(ctx, chipX, mid - 21, chipW, 42, 8);
      ctx.fill();
      ctx.fillStyle = C.muted;
      ctx.font = `600 21px ${FONT_DATA}`;
      ctx.textAlign = "center";
      ctx.fillText(code, chipX + chipW / 2, mid + 1);
      ctx.textAlign = "left";
    }

    // Both sides, one per line, so the fixture reads as a fixture rather than as the one
    // team the streak happens to be about.
    //
    // ONE SIZE FOR THE PAIR. Fitted independently, "Borussia Mönchengladbach" came out at
    // 19px above an "Eintracht Frankfurt" at 29px, which reads as two different kinds of
    // thing rather than as one fixture. And a name that does not fit even at the floor is
    // truncated rather than left to run through the kick-off time beside it.
    ctx.fillStyle = C.text;
    const teamPx = fitPair(ctx, r.home, r.away,
                           { size: 29, max: teamW, weight: 600, family: FONT_BODY, min: 19 });
    ctx.font = `600 ${teamPx}px ${FONT_BODY}`;
    ctx.fillText(ellipsize(ctx, r.home, teamW), teamX, mid - 17);
    ctx.fillText(ellipsize(ctx, r.away, teamW), teamX, mid + 19);

    ctx.fillStyle = C.muted;
    ctx.font = `500 24px ${FONT_DATA}`;
    if (r.time) ctx.fillText(r.time, timeX, mid);

    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, r.market, { size: 27, max: marketW, weight: 500, family: FONT_BODY, min: 17 });
    ctx.fillText(r.market, marketX, mid);

    if (slip.hasStakes) {
      ctx.fillStyle = r.stake === null ? C.dim : C.muted;
      ctx.font = `600 25px ${FONT_DATA}`;
      ctx.textAlign = "center";
      // An em dash, not "0u". A row nobody staked is not a row staked at nothing.
      ctx.fillText(r.stake === null ? "—" : `${r.stake}u`, stakeX + stakeW / 2, mid);
      ctx.textAlign = "left";
    }

    drawPriceBox(ctx, { x: priceX, y: mid - 30, w: priceW, price: r.price,
                        kind: r.priceKind });
  });

  // ---- the caveat, once, where somebody who read the rows will meet it
  if (slip.priced !== slip.n) {
    ctx.fillStyle = C.muted;
    ctx.font = `500 23px ${FONT_BODY}`;
    ctx.textAlign = "center";
    ctx.fillText("Fair = the model's break-even price, not an offer. Shop your own.",
                 W / 2, caveatY);
    ctx.textAlign = "left";
  }

  ctx.fillStyle = C.text;
  ctx.font = `700 34px ${FONT_HEAD}`;
  ctx.fillText(site, pad, footerY);
  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `500 23px ${FONT_BODY}`;
  ctx.fillText("18+ · gambleaware.org", W - pad, footerY);
  ctx.textAlign = "left";
  return true;
};

// THE RESULT COLOURS ARE THE RESULT CARD'S, not a second set. A win is the same green on
// every graphic this account posts, or the palette starts carrying meaning it does not
// have. See resultVerdict above, which these are lifted from.
const BET_TONE = {
  win: "#39D0A3",
  loss: "#F2557E",
  void: C.muted,
  pending: "#F2B04E",
};

/**
 * Today's bets: the day's priced positive-EV calls, with results once there are any.
 *
 * THE ONLY CARD HERE THAT POSTS A PROFIT FIGURE, and it can only do that because every row
 * carries a price somebody typed in before kick-off. recordCard.js refuses units for
 * exactly the opposite reason — posted angles are stored with a line and no price, so a
 * unit figure on one would be odds invented after the fact. The selection on the backend
 * cannot produce a row without a book price, so this card cannot draw one.
 *
 * ONE DRAWING, TWO MOMENTS. The morning run draws it with every row pending; the evening
 * run draws THE SAME ROWS with their results. That is why the status column exists on a
 * card that will often be entirely "PENDING": a second layout for the results would be a
 * second card, and the day's losers would not have to appear on it.
 *
 * THE FOOTER COUNTS WHAT IS SETTLED AND SAYS WHAT IS NOT. "+1.63u" above two open bets is
 * a half-time score, and a reader who cannot see the denominator cannot tell it from a
 * finished day. betsCard.cardFrom computes both; this only draws them.
 *
 * `card` is whatever lib/betsCard.cardFrom returned. Null draws nothing and returns false:
 * a day with no priced bet on it has no card, and that decision belongs there, not here.
 */
export const renderBetsCard = (canvas, {
  card = null, site = "thecornermodel.com", brand = "THE CORNER MODEL",
  heading = "TODAY'S BETS",
} = {}) => {
  if (!card || !card.rows?.length) return false;
  const W = FEED_W;
  const pad = 56;
  const inner = W - pad * 2;
  const gap = 14;
  const rowH = 132;
  const headBottom = 236;
  const footH = 132;
  // THE CARD IS AS TALL AS ITS ROWS. A fixed 4:5 frame with two bets on it leaves a hole
  // the size of four more, which reads as a card that failed to finish rendering — the
  // failure the slip card's own layout note is about. Six rows is the cap betsCard sets,
  // so the tallest this gets is a little over the feed shape.
  const H = Math.round(headBottom + card.n * rowH + (card.n - 1) * gap + 34 + footH + 86);
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 150, 60, W / 2, 150, 620);
  glow.addColorStop(0, `${C.primary}22`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 520);
  ctx.textBaseline = "middle";

  // ---- the band across the top
  ctx.fillStyle = C.text;
  ctx.font = `700 34px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, pad, 74);
  ctx.letterSpacing = "0px";

  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `600 24px ${FONT_BODY}`;
  const when = [dayCardDate(card.day), card.zone ? `times ${card.zone}` : ""]
    .filter(Boolean).join("  ·  ");
  if (when) ctx.fillText(when, W - pad, 74);
  ctx.textAlign = "left";

  ctx.fillStyle = C.text;
  ctx.font = `700 86px ${FONT_HEAD}`;
  ctx.fillText(heading, pad, 158);

  // WHAT MADE THESE THE BETS, stated rather than implied. A card headed "today's bets"
  // with no rule under it is a tip sheet; with the rule under it, it is a filter anyone
  // can disagree with. The floor is carried from the backend so the line cannot drift
  // from the selection it describes.
  ctx.fillStyle = C.muted;
  ctx.font = `500 25px ${FONT_BODY}`;
  const bar = card.minEv ? `model edge over ${card.minEv}%` : "positive model edge";
  ctx.fillText(`Priced bets with a ${bar}  ·  1u flat`, pad, 204);

  ctx.strokeStyle = C.border;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(pad, headBottom - 18);
  ctx.lineTo(W - pad, headBottom - 18);
  ctx.stroke();

  // ---- the rows
  //
  // Column edges are computed once rather than per row, so a long club name cannot push
  // the price out of line on one row and not the others.
  const anyChip = card.rows.some((r) => countryCodeFor(r.leagueId));
  const chipX = pad + 16;
  const chipW = anyChip ? 58 : 0;
  const teamX = chipX + (anyChip ? chipW + 14 : 0);
  // THE MARKET COLUMN IS THE ONE THAT CANNOT SHRINK. "Over 9.5 match corners" over
  // "model 1.66 · edge 13.2%" is the widest thing on the row and the only part a reader
  // cannot reconstruct from the rest of the card, so the club names give up the space:
  // they ellipsize gracefully and the fixture is still legible at 262.
  const teamW = 262;
  const marketX = teamX + teamW + 18;
  const statusW = 176;
  const statusX = W - pad - statusW - 10;
  const priceW = 104;
  const priceX = statusX - priceW - 14;
  // EVERYTHING IN THIS COLUMN IS CUT TO IT, both lines. The market was ellipsized and the
  // model/edge line under it was not, so it ran straight under the price box — a number
  // half-hidden behind another number, which is worse than one that is simply absent.
  const marketW = Math.max(130, priceX - marketX - 14);

  card.rows.forEach((r, i) => {
    const y = headBottom + i * (rowH + gap);
    const mid = y + rowH / 2;
    const tone = BET_TONE[r.tone] || C.muted;

    ctx.fillStyle = C.card;
    roundRect(ctx, pad, y, inner, rowH, 14);
    ctx.fill();
    ctx.strokeStyle = r.settled ? `${tone}55` : C.border;
    ctx.lineWidth = 1.5;
    ctx.stroke();
    // A settled row wears its result on its edge, so the card can be read at a glance
    // without any of the words. Drawn as a bar rather than a tint: a filled row in a
    // losing colour reads as an alert about the card rather than about the bet.
    ctx.fillStyle = tone;
    roundRect(ctx, pad, y + 16, 5, rowH - 32, 3);
    ctx.fill();

    const code = countryCodeFor(r.leagueId);
    if (anyChip && code) {
      ctx.fillStyle = C.secondary;
      roundRect(ctx, chipX, mid - 20, chipW, 40, 8);
      ctx.fill();
      ctx.fillStyle = C.muted;
      ctx.font = `600 20px ${FONT_DATA}`;
      ctx.textAlign = "center";
      ctx.fillText(code, chipX + chipW / 2, mid + 1);
      ctx.textAlign = "left";
    }

    // Both sides, one per line, at ONE size for the pair — fitted independently, a long
    // name beside a short one reads as two different kinds of thing rather than as one
    // fixture.
    ctx.fillStyle = C.text;
    const teamPx = fitPair(ctx, r.home, r.away,
                           { size: 28, max: teamW, weight: 600, family: FONT_BODY, min: 18 });
    ctx.font = `600 ${teamPx}px ${FONT_BODY}`;
    ctx.fillText(ellipsize(ctx, r.home, teamW), teamX, mid - 26);
    ctx.fillText(ellipsize(ctx, r.away, teamW), teamX, mid + 8);
    ctx.fillStyle = C.muted;
    ctx.font = `500 21px ${FONT_DATA}`;
    ctx.fillText(r.time || "", teamX, mid + 42);

    // The bet, and under it the model's own number — the thing the price was judged
    // against. Without it the EV on the row is a claim with nothing behind it.
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, r.market, { size: 27, max: marketW, weight: 600, family: FONT_BODY, min: 17 });
    ctx.fillText(ellipsize(ctx, r.market, marketW), marketX, mid - 16);
    ctx.fillStyle = C.muted;
    ctx.font = `500 21px ${FONT_BODY}`;
    const sub = [r.fair ? `model ${r.fair}` : "", r.ev !== null ? `edge ${r.ev}%` : ""]
      .filter(Boolean).join("  ·  ");
    ctx.fillText(ellipsize(ctx, sub, marketW), marketX, mid + 20);

    // ALWAYS THE BOOK BOX. There is no fair-price fallback on this card: a row without a
    // real price is not a bet and betsCard drops it before it reaches here.
    drawPriceBox(ctx, { x: priceX, y: mid - 30, w: priceW, price: r.price, kind: "book" });

    // ---- the result, or the fact that there isn't one yet
    ctx.textAlign = "center";
    const cx = statusX + statusW / 2;
    ctx.fillStyle = tone;
    ctx.font = `700 30px ${FONT_HEAD}`;
    ctx.fillText(r.statusLabel, cx, mid - (r.settled ? 24 : 10));
    if (r.settled) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 22px ${FONT_BODY}`;
      ctx.fillText(r.result || "", cx, mid + 8);
      ctx.fillStyle = tone;
      ctx.font = `600 30px ${FONT_DATA}`;
      ctx.fillText(r.profitText, cx, mid + 42);
    } else {
      ctx.fillStyle = C.dim;
      ctx.font = `600 24px ${FONT_DATA}`;
      ctx.fillText("—", cx, mid + 26);
    }
    ctx.textAlign = "left";
  });

  // ---- the tally
  const footY = H - footH - 54;
  ctx.fillStyle = C.secondary;
  roundRect(ctx, pad, footY, inner, footH, 16);
  ctx.fill();
  ctx.strokeStyle = C.border;
  ctx.lineWidth = 1.5;
  ctx.stroke();

  // WON / LOST / PENDING / PROFIT, and the last one only once something has settled.
  // "0u" over a card of open bets reads as a day that went nowhere rather than one that
  // has not happened yet.
  const cells = [
    ["WON", String(card.won), BET_TONE.win],
    ["LOST", String(card.lost), BET_TONE.loss],
    ...(card.voided ? [["VOID", String(card.voided), C.muted]] : []),
    ["PENDING", String(card.pending), BET_TONE.pending],
    ["PROFIT", card.hasResult ? card.unitsText : "—",
      card.hasResult && card.units < 0 ? BET_TONE.loss
        : card.hasResult && card.units > 0 ? BET_TONE.win : C.muted],
  ];
  const cellW = inner / cells.length;
  ctx.textAlign = "center";
  cells.forEach(([label, value, colour], i) => {
    const cx = pad + cellW * (i + 0.5);
    ctx.fillStyle = C.muted;
    ctx.font = `600 21px ${FONT_BODY}`;
    ctx.letterSpacing = "3px";
    ctx.fillText(label, cx, footY + 40);
    ctx.letterSpacing = "0px";
    ctx.fillStyle = colour;
    ctx.font = `700 46px ${FONT_HEAD}`;
    ctx.fillText(value, cx, footY + 88);
    if (i) {
      ctx.strokeStyle = C.border;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(pad + cellW * i, footY + 26);
      ctx.lineTo(pad + cellW * i, footY + footH - 26);
      ctx.stroke();
    }
  });
  ctx.textAlign = "left";

  ctx.fillStyle = C.text;
  ctx.font = `700 32px ${FONT_HEAD}`;
  ctx.fillText(site, pad, H - 40);
  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `500 22px ${FONT_BODY}`;
  ctx.fillText("18+ · gambleaware.org", W - pad, H - 40);
  ctx.textAlign = "left";
  return true;
};

/**
 * The review: the channel's last few months, with the site's graded record beside them.
 *
 * TWO KINDS OF NUMBER, DRAWN APART, AND THAT IS THE WHOLE LAYOUT DECISION. The monthly
 * units are the account's own record of what it sent out; the site cannot check them. The
 * hit rate underneath is graded on this site off snapshots frozen before kick-off, so it
 * can be checked row by row. Putting them in one strip would let the unverifiable number
 * borrow the credibility of the verifiable one, which on an advert is the whole game. They
 * get separate blocks, and each says where it came from.
 *
 * NO PROGRESS BARS UNDER THE FIGURES. The card this is modelled on draws a part-filled bar
 * beneath every metric, which reads as progress toward a target — and there is no target
 * here, so the fill would be decoration shaped exactly like information. A reader cannot
 * tell those apart, and on a results graphic they should not have to.
 *
 * `review` is whatever lib/reviewCard.reviewFrom returned. Null draws nothing and returns
 * false: a period with no stated months has no card, and that decision belongs there.
 */
export const renderReviewCard = (canvas, {
  review = null, site = "thecornermodel.com", brand = "THE CORNER MODEL",
  heading = "THE RECORD", subtitle = "CORNER BETTING  ·  STRUCTURED RELEASES",
  creed = ["DISCIPLINE", "PROCESS", "EVIDENCE", "LONG TERM"],
} = {}) => {
  if (!review || !review.blocks?.length) return false;
  const W = FEED_W;
  const pad = 56;
  const inner = W - pad * 2;
  const gap = 16;
  const blockH = 168;
  const headBottom = 318;
  const totalH = 150;
  const verifiedH = review.verified ? 150 : 0;
  const H = Math.round(headBottom + review.n * blockH + (review.n - 1) * gap + 26
                       + totalH + (verifiedH ? verifiedH + 16 : 0) + 118);
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 180, 80, W / 2, 180, 700);
  glow.addColorStop(0, `${C.primary}26`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 620);
  ctx.textBaseline = "middle";

  // ---- the band across the top
  ctx.fillStyle = C.text;
  ctx.font = `700 36px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, pad, 70);
  ctx.letterSpacing = "0px";
  ctx.fillStyle = C.muted;
  ctx.font = `600 20px ${FONT_BODY}`;
  ctx.letterSpacing = "3px";
  ctx.fillText(subtitle, pad, 108);
  ctx.letterSpacing = "0px";

  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `600 19px ${FONT_BODY}`;
  ctx.letterSpacing = "4px";
  creed.slice(0, 4).forEach((word, i) => {
    ctx.fillText(word, W - pad, 58 + i * 28);
  });
  ctx.letterSpacing = "0px";
  ctx.textAlign = "left";

  // ---- the title
  ctx.fillStyle = C.text;
  ctx.font = `700 96px ${FONT_HEAD}`;
  ctx.fillText(heading, pad, 208);
  ctx.fillStyle = C.primary;
  ctx.font = `700 28px ${FONT_HEAD}`;
  ctx.letterSpacing = "6px";
  ctx.fillText(`LAST ${review.n} MONTHS`, pad + 4, 262);
  ctx.letterSpacing = "0px";

  ctx.strokeStyle = C.border;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(pad, headBottom - 24);
  ctx.lineTo(W - pad, headBottom - 24);
  ctx.stroke();

  // ---- a month per block
  review.blocks.forEach((b, i) => {
    const y = headBottom + i * (blockH + gap);
    const tone = b.up ? C.solid : "#F2557E";

    ctx.fillStyle = C.card;
    roundRect(ctx, pad, y, inner, blockH, 18);
    ctx.fill();
    ctx.strokeStyle = C.border;
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.fillStyle = tone;
    roundRect(ctx, pad, y + 22, 5, blockH - 44, 3);
    ctx.fill();

    ctx.fillStyle = C.text;
    ctx.font = `700 46px ${FONT_HEAD}`;
    ctx.fillText(b.period, pad + 34, y + 58);

    // A MONTH STILL RUNNING SAYS SO ON ITS OWN ROW. The row is what gets screenshotted
    // out of context, so the caveat cannot live only in the total underneath.
    if (b.partial) {
      ctx.fillStyle = "#F2B04E";
      ctx.font = `600 22px ${FONT_BODY}`;
      ctx.fillText(b.note.toUpperCase(), pad + 34, y + 96);
    }

    ctx.textAlign = "right";
    ctx.fillStyle = C.muted;
    ctx.font = `600 21px ${FONT_BODY}`;
    ctx.letterSpacing = "4px";
    ctx.fillText("PROFIT", W - pad - 36, y + 50);
    ctx.letterSpacing = "0px";
    ctx.fillStyle = tone;
    ctx.font = `700 76px ${FONT_HEAD}`;
    ctx.fillText(b.unitsText, W - pad - 36, y + 112);
    ctx.textAlign = "left";
  });

  // ---- the total
  const totalY = headBottom + review.n * (blockH + gap) + 10;
  ctx.fillStyle = C.secondary;
  roundRect(ctx, pad, totalY, inner, totalH, 18);
  ctx.fill();
  ctx.strokeStyle = `${C.primary}55`;
  ctx.lineWidth = 2;
  ctx.stroke();

  ctx.fillStyle = C.muted;
  ctx.font = `600 22px ${FONT_BODY}`;
  ctx.letterSpacing = "4px";
  ctx.fillText("OVERALL", pad + 34, totalY + 46);
  ctx.letterSpacing = "0px";
  // MEASURED, NOT GUESSED AT. The caption shares this row with the total, and the total's
  // width changes with its value — "+25.33u" is wider than "+6.1u", and a caption cut to a
  // fixed width would be correct for one month's figure and run under the next one's.
  ctx.font = `700 86px ${FONT_HEAD}`;
  const totalW = ctx.measureText(review.totalText).width;
  ctx.fillStyle = C.text;
  ctx.font = `600 25px ${FONT_BODY}`;
  // The total refuses to read as final while a month is still running, and names which.
  ctx.fillText(ellipsize(ctx, review.partial
    ? `${review.running.join(" and ")} still running`
    // SHORT, because the row shares its width with the total and the claim it used to
    // carry ("every pick posted before kick-off") is already the source line at the foot
    // of the card. Said twice it was also said truncated.
    : `${review.n} months`,
  inner - 68 - totalW - 24), pad + 34, totalY + 92);

  ctx.textAlign = "right";
  ctx.fillStyle = review.total >= 0 ? C.solid : "#F2557E";
  ctx.font = `700 86px ${FONT_HEAD}`;
  ctx.fillText(review.totalText, W - pad - 36, totalY + 76);
  ctx.textAlign = "left";

  // ---- the graded record, in its own block because it is a different kind of number
  if (review.verified) {
    const vy = totalY + totalH + 16;
    ctx.fillStyle = C.card;
    roundRect(ctx, pad, vy, inner, verifiedH, 18);
    ctx.fill();
    ctx.strokeStyle = C.border;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    ctx.fillStyle = C.primary;
    ctx.font = `600 22px ${FONT_BODY}`;
    ctx.letterSpacing = "4px";
    ctx.fillText("GRADED ON SITE", pad + 34, vy + 44);
    ctx.letterSpacing = "0px";
    // CUT TO THE SPACE THE PERCENTAGE LEAVES. Drawn full width, this caption ran straight
    // under the 66% beside it — a sentence about how the record is graded, half-hidden
    // behind the number it is vouching for.
    const capW = inner - 68 - 220;
    ctx.fillStyle = C.muted;
    ctx.font = `500 23px ${FONT_BODY}`;
    ctx.fillText(ellipsize(ctx, "Published streaks, settled off a frozen snapshot",
                           capW), pad + 34, vy + 86);
    ctx.fillStyle = C.text;
    ctx.font = `500 24px ${FONT_BODY}`;
    ctx.fillText(`${review.verified.big} landed`, pad + 34, vy + 120);

    // The rate is the smaller number of the pair, deliberately: the fraction is the claim,
    // the percentage is the summary of it.
    ctx.textAlign = "right";
    ctx.fillStyle = C.text;
    ctx.font = `700 72px ${FONT_HEAD}`;
    ctx.fillText(`${review.verified.rate}%`, W - pad - 36, vy + 82);
    ctx.textAlign = "left";
  }

  // ---- where the numbers came from, and the footer
  ctx.fillStyle = C.muted;
  ctx.font = `500 23px ${FONT_BODY}`;
  ctx.fillText(review.source, pad, H - 92);

  ctx.fillStyle = C.text;
  ctx.font = `700 34px ${FONT_HEAD}`;
  ctx.fillText(site, pad, H - 42);
  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `500 22px ${FONT_BODY}`;
  ctx.fillText("18+ · gambleaware.org", W - pad, H - 42);
  ctx.textAlign = "left";
  return true;
};

/**
 * The week's results as one clip: every settled pick in turn, then the tally.
 *
 * WHY THIS ANIMATES WHEN THE OTHER CARDS DO NOT. Everywhere else here, motion would be
 * decoration — a table that assembles itself is a table you have to wait for. A results
 * reel is the one case where the sequence IS the content: ten picks revealed one at a time
 * is ten beats a viewer stays for, where the same ten in a static list is one glance. It
 * also replaces ten separate exports with one file.
 *
 * DRAWN AS A FUNCTION OF `progress`, like renderFixtureStory, so the still is simply the
 * frame at 1 and there is no second implementation to drift. render_story.mjs walks it
 * frame by frame and hands the JPEGs to ffmpeg.
 *
 * THE LOSERS ARE DRAWN THE SAME SIZE AS THE WINNERS. A reel that shrinks its misses is
 * the stills problem in one file — see lib/resultsReel.js, which decides WHAT may appear;
 * this only decides how it looks.
 *
 * `reel` is whatever lib/resultsReel.reelFrom returned. Null draws nothing and returns
 * false.
 */
/**
 * The monthly record as a 9:16 clip — the one that goes on Instagram.
 *
 * WHY A SECOND RENDERER AND NOT A TALLER REVIEW CARD. renderReviewCard draws a FEED shape
 * and draws it all at once, which is right for a square post that is read in a scroll. A
 * reel is held full-screen for a few seconds, so the months can arrive one at a time and
 * the headline figure can count up — and a feed card stretched to 1080x1920 is a square
 * card with empty space, not a reel.
 *
 * IT TAKES reviewFrom's OWN BLOCKS. The figures, the total and the rule about a running
 * month all come from there, so this clip cannot disagree with the join page or the
 * record card about what the channel has made. Nothing here recomputes a unit.
 *
 * EVERY MONTH, INCLUDING THE RED ONE. The hero is the newest month, because that is the
 * news — but the full list sits under it. channelResults.js makes the argument better
 * than this comment can: a table that drops its losing months is not a record, it is a
 * selection, and the month that went the wrong way is the one that proves the others are
 * reported honestly. A reel showing one green month and nothing else is the version a
 * sceptic correctly ignores.
 *
 * AND IT CARRIES THE SOURCE LINE. These are stated figures the site cannot verify, which
 * is exactly the thing a graphic is good at hiding. The line is not optional decoration;
 * reviewFrom supplies it and this draws it.
 */
export const renderMonthsReel = (canvas, {
  review = null, site = "thecornermodel.com", brand = "THE CORNER MODEL",
  heading = "THE RECORD", progress = 1,
} = {}) => {
  if (!review || !review.blocks?.length) return false;
  const P = clamp01(progress);
  canvas.width = STORY_W;
  canvas.height = STORY_H;
  const ctx = canvas.getContext("2d");
  const M = 96;

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, STORY_W, STORY_H);
  // A wash behind the hero so the big number sits on something, matching the fixture card.
  const wash = ctx.createLinearGradient(0, 0, STORY_W, STORY_H * 0.6);
  wash.addColorStop(0, "rgba(20,219,245,0.10)");
  wash.addColorStop(1, "rgba(20,219,245,0)");
  ctx.fillStyle = wash;
  ctx.fillRect(0, 0, STORY_W, STORY_H);

  ctx.textBaseline = "alphabetic";
  ctx.textAlign = "left";

  faded(ctx, seg(P, 0, 0.08), () => {
    ctx.fillStyle = C.primary;
    ctx.font = `700 30px ${FONT_HEAD}`;
    ctx.letterSpacing = "6px";
    brandLock(ctx, brand, M, 200);
    ctx.letterSpacing = "0px";
  });

  faded(ctx, seg(P, 0.04, 0.12), () => {
    ctx.fillStyle = C.muted;
    ctx.font = `600 34px ${FONT_HEAD}`;
    ctx.letterSpacing = "8px";
    ctx.fillText(heading.toUpperCase(), M, 300);
    ctx.letterSpacing = "0px";
  });

  // --- the hero: the newest month, counting up ------------------------------------------
  const hero = review.blocks[0];
  const heroUp = hero.units > 0;
  faded(ctx, seg(P, 0.10, 0.20), () => {
    ctx.fillStyle = C.text;
    ctx.font = `600 58px ${FONT_HEAD}`;
    ctx.fillText(hero.period.toUpperCase(), M, 430);
    if (hero.partial) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 34px ${FONT_BODY}`;
      ctx.fillText("month to date", M, 486);
    }
  });

  // THE COUNT-UP RUNS ON THE REAL FIGURE and lands on it exactly. Interpolating towards a
  // rounded number would show a final frame that disagrees with the row below it.
  const grow = seg(P, 0.16, 0.46);
  const shown = hero.units * grow;
  faded(ctx, seg(P, 0.16, 0.22), () => {
    ctx.fillStyle = heroUp ? C.solid : "#FF6B6B";
    ctx.font = `700 210px ${FONT_HEAD}`;
    const text = `${shown > 0 ? "+" : shown < 0 ? "-" : ""}${Math.abs(shown).toFixed(2)}u`;
    ctx.fillText(text, M, 660);
  });

  // --- every month, oldest last ---------------------------------------------------------
  let y = 840;
  review.blocks.forEach((b, i) => {
    const at = 0.46 + i * 0.09;
    faded(ctx, seg(P, at, at + 0.08), () => {
      ctx.fillStyle = C.card;
      roundRect(ctx, M, y - 56, STORY_W - M * 2, 96, 18);
      ctx.fill();
      ctx.fillStyle = C.text;
      ctx.font = `600 42px ${FONT_HEAD}`;
      ctx.fillText(b.period, M + 32, y + 4);
      if (b.note) {
        ctx.fillStyle = C.muted;
        ctx.font = `500 26px ${FONT_BODY}`;
        ctx.fillText(b.note, M + 32 + ctx.measureText(b.period).width + 170, y + 2);
      }
      ctx.textAlign = "right";
      ctx.fillStyle = b.up ? C.solid : "#FF6B6B";
      ctx.font = `700 46px ${FONT_DATA}`;
      ctx.fillText(b.unitsText, STORY_W - M - 32, y + 6);
      ctx.textAlign = "left";
    });
    y += 116;
  });

  // --- the total -------------------------------------------------------------------------
  const totalAt = 0.46 + review.blocks.length * 0.09;
  faded(ctx, seg(P, totalAt, totalAt + 0.08), () => {
    ctx.strokeStyle = C.border;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(M, y - 24);
    ctx.lineTo(STORY_W - M, y - 24);
    ctx.stroke();

    ctx.fillStyle = C.muted;
    ctx.font = `600 36px ${FONT_HEAD}`;
    ctx.letterSpacing = "4px";
    // SAYS WHETHER IT IS FINAL. reviewFrom flags a running month; a total drawn without
    // that flag is the exact "true number arranged into a false impression" its own note
    // warns about.
    //
    // `partial`, NOT `running`. running is the LIST of month names and an empty array is
    // truthy in JS, so testing it directly stamps "TO DATE" on a total where every month
    // has closed — a caveat that is not true is its own kind of dishonest, and it would
    // have gone out on the first clip.
    ctx.fillText(review.partial ? "TOTAL, TO DATE" : "TOTAL", M, y + 52);
    ctx.letterSpacing = "0px";

    ctx.textAlign = "right";
    ctx.fillStyle = review.total > 0 ? C.solid : "#FF6B6B";
    ctx.font = `700 76px ${FONT_HEAD}`;
    ctx.fillText(review.totalText, STORY_W - M, y + 62);
    ctx.textAlign = "left";
  });

  // --- the source line, and the footer ----------------------------------------------------
  faded(ctx, seg(P, totalAt + 0.06, totalAt + 0.14), () => {
    ctx.fillStyle = C.muted;
    ctx.font = `400 27px ${FONT_BODY}`;
    wrapText(ctx, review.source || "", STORY_W - M * 2).forEach((line, i) => {
      ctx.fillText(line, M, y + 150 + i * 36);
    });

    // FOLLOWS THE CONTENT, NOT PINNED TO THE BOTTOM EDGE. This is the cut that goes on
    // Instagram, and a reel there has the caption, the username and the action buttons
    // drawn over roughly its bottom 250px. Anchored to STORY_H the site link and the 18+
    // line sat squarely under all of it — the two lines on the card that are least
    // optional, hidden on the one platform it was made for.
    ctx.fillStyle = C.primary;
    ctx.font = `600 34px ${FONT_HEAD}`;
    ctx.fillText(site, M, y + 268);
    ctx.fillStyle = C.muted;
    ctx.font = `400 26px ${FONT_BODY}`;
    ctx.fillText("18+  ·  begambleaware.org", M, y + 316);
  });

  return true;
};

export const renderResultsReel = (canvas, {
  reel = null, progress = 1, site = "thecornermodel.com", brand = "THE CORNER MODEL",
  heading = "THIS WEEK",
} = {}) => {
  if (!reel || !reel.rows?.length) return false;
  const W = STORY_W;
  const H = STORY_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const pad = 72;
  const inner = W - pad * 2;
  const { shown, tally, growth, next } = reelAt(reel, progress);

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 300, 100, W / 2, 300, 900);
  glow.addColorStop(0, `${C.primary}22`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 900);
  ctx.textBaseline = "middle";

  // ---- the band across the top
  ctx.fillStyle = C.text;
  ctx.font = `700 40px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, pad, 96);
  ctx.letterSpacing = "0px";
  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `600 28px ${FONT_BODY}`;
  if (reel.period) ctx.fillText(reel.period, W - pad, 96);
  ctx.textAlign = "left";

  ctx.fillStyle = C.text;
  ctx.font = `700 118px ${FONT_HEAD}`;
  ctx.fillText(heading, pad, 210);

  ctx.strokeStyle = C.border;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(pad, 282);
  ctx.lineTo(W - pad, 282);
  ctx.stroke();

  // ---- the rows, revealed in turn
  const top = 340;
  const tallyH = 300;
  const region = H - top - tallyH - 150;
  const gap = 12;
  const rowH = Math.max(70, Math.min(128, (region - (reel.n - 1) * gap) / reel.n));
  const markW = 92;
  // THE BAR TAKES THE RIGHT-HAND HALF, and the finishing count sits on the end of it
  // rather than in a column of its own: the number and the distance it ran are one fact,
  // and splitting them put the evidence on one side of the row and the claim on the other.
  const barW = 300;
  const valW = 96;

  reel.rows.forEach((r, i) => {
    if (i >= shown) return;
    const y = top + i * (rowH + gap);
    const mid = y + rowH / 2;
    const tone = r.won ? "#39D0A3" : r.lost ? "#F2557E" : C.muted;
    // The newest row arrives at full strength; nothing else moves, because a list where
    // every line is still settling is a list nobody can read mid-clip.
    const fresh = i === shown - 1;
    const fill = fresh ? growth : 1;

    ctx.fillStyle = C.card;
    roundRect(ctx, pad, y, inner, rowH, 14);
    ctx.fill();
    ctx.strokeStyle = fresh ? `${tone}99` : C.border;
    ctx.lineWidth = fresh ? 2.5 : 1.5;
    ctx.stroke();
    ctx.fillStyle = tone;
    roundRect(ctx, pad, y + 14, 5, rowH - 28, 3);
    ctx.fill();

    const nameX = pad + 30;
    const barX = W - pad - markW - valW - barW - 30;
    const nameW = barX - nameX - 24;
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, r.name, { size: Math.min(38, rowH * 0.34), max: nameW,
                                      weight: 600, family: FONT_BODY, min: 22 });
    ctx.fillText(ellipsize(ctx, r.name, nameW), nameX, mid - 16);

    // HOW FAR IT WON BY, in words, under the name. The bar shows it and this says it —
    // "3 clear" is the sentence somebody repeats, and it is the one thing a still frame
    // of this clip still carries if the bar is cut off in a crop.
    const by = resultMargin(r.count, r.lineValue, r.direction);
    ctx.fillStyle = C.muted;
    ctx.font = `600 25px ${FONT_DATA}`;
    ctx.fillText([r.line, by].filter(Boolean).join("  ·  "), nameX, mid + 22);

    // THE SAME NUMBER LINE THE INDIVIDUAL RESULT CLIP DRAWS, at row scale — the line as a
    // hard tick, the winning side shaded, and the bar running out to where the game
    // actually finished. Only drawn when both numbers are real: an angle logged without a
    // line has nothing to be far past.
    if (r.count !== null && r.lineValue !== null) {
      drawNumberLine(ctx, {
        line: r.lineValue, value: r.count, direction: r.direction, tone,
        x: barX, y: mid - 7, w: barW, h: 14, compact: true, progress: fill,
      });
      ctx.textAlign = "right";
      ctx.fillStyle = tone;
      ctx.font = `600 32px ${FONT_DATA}`;
      ctx.globalAlpha = clamp01(fill);
      ctx.fillText(String(r.count), barX + barW + valW - 24, mid);
      ctx.globalAlpha = 1;
    } else {
      ctx.textAlign = "right";
      ctx.fillStyle = C.muted;
      ctx.font = `600 28px ${FONT_BODY}`;
      ctx.fillText(r.value || "", barX + barW + valW - 24, mid);
    }

    ctx.fillStyle = tone;
    ctx.font = `700 ${Math.round(rowH * 0.42)}px ${FONT_HEAD}`;
    ctx.fillText(r.won ? "✓" : r.lost ? "✗" : "–", W - pad - 26, mid + 2);
    ctx.textAlign = "left";
  });

  // ---- the tally, on its own beat
  if (tally > 0) {
    const ty = H - tallyH - 110;
    const h = tallyH;
    ctx.globalAlpha = Math.min(1, tally * 2.2);
    ctx.fillStyle = C.secondary;
    roundRect(ctx, pad, ty, inner, h, 20);
    ctx.fill();
    ctx.strokeStyle = `${C.primary}66`;
    ctx.lineWidth = 2;
    ctx.stroke();

    ctx.textAlign = "center";
    ctx.fillStyle = reel.clean ? "#39D0A3" : C.text;
    ctx.font = `700 108px ${FONT_HEAD}`;
    ctx.fillText(reel.big, W / 2, ty + 86);

    ctx.fillStyle = C.muted;
    ctx.font = `600 30px ${FONT_BODY}`;
    const bits = [
      reel.voided ? `${reel.voided} void` : "",
      reel.units != null ? `${reel.units > 0 ? "+" : ""}${reel.units}u` : reel.unitsNote,
      reel.more ? `+${reel.more} more in the period` : "",
    ].filter(Boolean);
    if (bits.length) ctx.fillText(bits.join("  ·  "), W / 2, ty + 148);

    // THE RUNNING RECORD, which is what makes a chosen week worth believing. resultsReel
    // builds it and does not make it optional; this draws it at the same weight as the
    // week's own number rather than tucking it away.
    if (reel.context) {
      ctx.fillStyle = C.text;
      ctx.font = `700 38px ${FONT_HEAD}`;
      ctx.fillText(reel.context, W / 2, ty + 206);
    }
    ctx.fillStyle = C.muted;
    ctx.font = `500 25px ${FONT_BODY}`;
    ctx.fillText(reel.basis, W / 2, ty + 258);
    ctx.textAlign = "left";
    ctx.globalAlpha = 1;
  }

  // ---- the end card: what is coming, and where to get it
  //
  // IT COVERS THE REEL RATHER THAN SITTING UNDER IT. There is no room for a fourth panel
  // on a card already carrying ten rows and a tally, and a clip that ends by scrolling its
  // own results off the top loses the number it just earned. So the rows dim behind a
  // final frame and the tally is redrawn on it — the record stays visible while the ask is
  // made, which is the whole reason the ask lands.
  //
  // NO LINES ON IT. The calls are what the channel sells; see lib/resultsReel.nextFrom.
  // What is shown is the size of the card and the games with the most corners expected —
  // facts about the fixture list, not bets.
  if (next > 0 && (reel.next || reel.join)) {
    const a = Math.min(1, next * 1.6);
    // 0.96 RATHER THAN A FLAT COVER. Enough of the reel shows through to say what the card
    // is sitting on top of, and not enough for the ghosted row text to compete with the
    // fixtures in front of it — at 0.92 the dimmed "10 from 10" read straight through the
    // middle of the sign-up button.
    ctx.globalAlpha = a * 0.96;
    ctx.fillStyle = C.bg;
    ctx.fillRect(0, 282, W, H - 282);
    ctx.globalAlpha = a;

    let y = 420;
    ctx.textAlign = "center";
    if (reel.next) {
      ctx.fillStyle = C.primary;
      ctx.font = `600 34px ${FONT_BODY}`;
      ctx.letterSpacing = "8px";
      ctx.fillText("NEXT UP", W / 2, y);
      ctx.letterSpacing = "0px";

      y += 86;
      ctx.fillStyle = C.text;
      ctx.font = `700 92px ${FONT_HEAD}`;
      ctx.fillText(String(reel.next.count), W / 2, y + 10);
      y += 78;
      ctx.fillStyle = C.muted;
      ctx.font = `500 32px ${FONT_BODY}`;
      ctx.fillText(`games across ${reel.next.leagues} leagues`
                   + (reel.next.when ? `  ·  ${reel.next.when}` : ""), W / 2, y);

      y += 78;
      reel.next.games.forEach((g) => {
        ctx.fillStyle = C.card;
        roundRect(ctx, pad, y, inner, 96, 14);
        ctx.fill();
        ctx.strokeStyle = C.border;
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.fillStyle = C.text;
        ctx.font = fitFont(ctx, `${g.home} v ${g.away}`,
                           { size: 40, max: inner - 60, weight: 600,
                             family: FONT_BODY, min: 26 });
        ctx.fillText(`${g.home} v ${g.away}`, W / 2, y + 38);
        ctx.fillStyle = C.muted;
        ctx.font = `500 25px ${FONT_BODY}`;
        ctx.fillText(g.league, W / 2, y + 72);
        y += 110;
      });

      // WHAT IS DELIBERATELY NOT ON THIS CARD, said out loud. Without it the end card
      // reads as a fixture list; with it, the fixture list is the tease and the thing
      // being withheld is named.
      y += 10;
      ctx.fillStyle = C.muted;
      ctx.font = `500 29px ${FONT_BODY}`;
      ctx.fillText("Lines and prices go out before kick-off", W / 2, y);
      y += 64;
    }

    if (reel.join) {
      ctx.fillStyle = C.primary;
      roundRect(ctx, pad + 40, y, inner - 80, 104, 52);
      ctx.fill();
      ctx.fillStyle = C.bg;
      ctx.font = fitFont(ctx, reel.join, { size: 40, max: inner - 160, weight: 700,
                                           family: FONT_HEAD, min: 26 });
      ctx.fillText(reel.join, W / 2, y + 54);
      y += 150;
    }

    // THE RECORD, STILL ON SCREEN WHILE THE ASK IS MADE. An advert that has replaced its
    // own evidence is just an advert.
    ctx.fillStyle = C.muted;
    ctx.font = `500 30px ${FONT_BODY}`;
    ctx.fillText(`${reel.big} this week  ·  ${reel.context}`, W / 2, y);
    ctx.textAlign = "left";
    ctx.globalAlpha = 1;
  }

  ctx.fillStyle = C.text;
  ctx.font = `700 36px ${FONT_HEAD}`;
  ctx.fillText(site, pad, H - 72);
  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `500 24px ${FONT_BODY}`;
  ctx.fillText("18+ · begambleaware.org", W - pad, H - 72);
  ctx.textAlign = "left";
  return true;
};

/**
 * The morning board: ten chase spots for a day, each with the reason it is on the card.
 *
 * WHY A TALLER CARD. Ten rows will not fit the 4:5 feed shape and stay readable — at
 * 1080x1350 they come out around 80px each, which is one line of text and no room for the
 * argument. The argument is the entire reason this board replaced the streak slate, so the
 * card grew to 1080x1920 rather than the rows losing what made them worth reading.
 *
 * THREE LINES PER ROW, not columns. The slip card puts everything on one line across fixed
 * columns, which works for three rows of four short fields. A chase row carries the fixture,
 * the market, the model's number and a reason built from three venue splits — laid out as
 * columns at this row height it would be a wall of tiny type. Stacked, each row reads as a
 * short paragraph: what the game is, what the bet is, and why.
 *
 * THE SECTION'S RECORD SITS IN THE HEADER because that is what makes the rest of the card
 * mean anything. These are the only angles on the site whose performance is written down —
 * auto-logged and graded daily — and a board that shows its own hit rate is making a claim
 * a reader can check rather than one they have to take.
 *
 * `slate` is whatever lib/chaseSlate.slateFrom returned. Null draws nothing and returns
 * false: below three spots there is no board, and chaseSlate decides that, not this.
 */
export const renderChaseSlate = (canvas, {
  slate = null, site = "thecornermodel.com", brand = "THE CORNER MODEL",
  tagline = "DATA. DISCIPLINE. EXECUTION.",
} = {}) => {
  if (!slate || !slate.rows?.length) return false;
  const W = FEED_W;
  // THE SHAPE FOLLOWS THE CONTENT, between the two ratios worth posting. Ten rows need the
  // 9:16 story; four drawn into it left roughly 700px of empty card under the last one,
  // which reads as a graphic that failed to finish rendering rather than a short board.
  // Both are shapes Instagram accepts, so choosing between them costs nothing.
  const H = slate.n > FEED_ROWS ? STORY_H : FEED_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const pad = 48;
  const inner = W - pad * 2;

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 300, 80, W / 2, 300, 820);
  glow.addColorStop(0, `${C.primary}26`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 760);

  ctx.textBaseline = "middle";

  ctx.fillStyle = C.text;
  ctx.font = `700 32px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, pad, 72);
  ctx.letterSpacing = "0px";

  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `600 18px ${FONT_BODY}`;
  ctx.letterSpacing = "3px";
  tagline.split(" ").forEach((word, i) => ctx.fillText(word, W - pad, 56 + i * 25));
  ctx.letterSpacing = "0px";
  ctx.textAlign = "left";

  ctx.strokeStyle = C.border;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(pad, 136);
  ctx.lineTo(W - pad, 136);
  ctx.stroke();

  // ---- the headline
  ctx.textAlign = "center";
  const count = String(slate.n);
  ctx.font = `700 150px ${FONT_HEAD}`;
  const countW = ctx.measureText(count).width;
  ctx.font = `700 72px ${FONT_HEAD}`;
  const wordW = ctx.measureText("TODAY").width;
  const headLeft = (W - (countW + 22 + wordW)) / 2;

  ctx.textAlign = "left";
  ctx.fillStyle = C.primary;
  ctx.font = `700 150px ${FONT_HEAD}`;
  ctx.fillText(count, headLeft, 248);
  ctx.fillStyle = C.text;
  ctx.font = `700 72px ${FONT_HEAD}`;
  ctx.fillText("TODAY", headLeft + countW + 22, 248);

  ctx.textAlign = "center";
  ctx.fillStyle = C.muted;
  ctx.font = `600 28px ${FONT_BODY}`;
  ctx.letterSpacing = "4px";
  ctx.fillText("THE CHASE BOARD", W / 2, 330);
  ctx.letterSpacing = "0px";

  // THE RECORD, where a reader meets it before the rows rather than after. Omitted
  // entirely when nothing has settled — see chaseSlate.recordFrom. A board advertising
  // "0 of 0" is making a claim about a record that has not been made yet.
  let headBottom = 384;
  if (slate.record) {
    ctx.fillStyle = C.solid;
    ctx.font = `600 30px ${FONT_BODY}`;
    ctx.fillText(recordLine(slate.record), W / 2, 378);
    headBottom = 424;
  }
  ctx.fillStyle = C.muted;
  ctx.font = `500 25px ${FONT_BODY}`;
  const dayLabel = [dayCardDate(slate.day), slate.zone ? `times ${slate.zone}` : ""]
    .filter(Boolean).join("  ·  ");
  if (dayLabel) ctx.fillText(dayLabel, W / 2, headBottom);
  ctx.textAlign = "left";

  // ---- the rows, filling what is left between the header and the footer
  const footerY = H - 86;
  const caveatY = footerY - 66;
  const tableBottom = caveatY - (slate.priced === slate.n ? 24 : 42);
  const tableTop = headBottom + 44;
  const gap = 11;
  const rowH = Math.max(72, Math.min(150,
    (tableBottom - tableTop - (slate.n - 1) * gap) / slate.n));

  const priceW = 128;
  const priceX = W - pad - priceW - 14;
  const chipX = pad + 16;
  const chipW = 56;
  const textX = chipX + chipW + 16;
  const textW = priceX - textX - 18;

  slate.rows.forEach((r, i) => {
    const y = tableTop + i * (rowH + gap);
    const mid = y + rowH / 2;

    ctx.fillStyle = C.card;
    roundRect(ctx, pad, y, inner, rowH, 12);
    ctx.fill();
    ctx.strokeStyle = C.border;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    const code = countryCodeFor(r.leagueId);
    if (code) {
      ctx.fillStyle = C.secondary;
      roundRect(ctx, chipX, mid - 18, chipW, 36, 8);
      ctx.fill();
      ctx.fillStyle = C.muted;
      ctx.font = `600 19px ${FONT_DATA}`;
      ctx.textAlign = "center";
      ctx.fillText(code, chipX + chipW / 2, mid + 1);
      ctx.textAlign = "left";
    }

    // Line one: the fixture, with the kick-off pinned to the right of the text block so
    // the times form a column however long the club names are.
    ctx.fillStyle = C.text;
    ctx.font = `600 27px ${FONT_BODY}`;
    const timeW = r.time ? ctx.measureText(r.time).width + 18 : 0;
    ctx.fillText(ellipsize(ctx, `${r.home} v ${r.away}`, textW - timeW), textX, mid - 34);
    if (r.time) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 23px ${FONT_DATA}`;
      ctx.textAlign = "right";
      ctx.fillText(r.time, textX + textW, mid - 34);
      ctx.textAlign = "left";
    }

    // Line two: the bet, and the model's number for it.
    //
    // THE PERCENTAGE IS MEASURED FIRST, in its own font, and the market is then fitted to
    // what is left. Measuring the market AFTER switching to the mono font — which is what
    // this did — measures one string in the metrics of another, and the percentage landed
    // on top of the last word of every long market label.
    const probText = r.prob === null || r.prob === undefined ? "" : `${r.prob}%`;
    ctx.font = `600 23px ${FONT_DATA}`;
    const probW = probText ? ctx.measureText(probText).width + 18 : 0;
    ctx.fillStyle = C.primary;
    ctx.font = `600 25px ${FONT_BODY}`;
    const market = ellipsize(ctx, r.market, textW - probW);
    const marketW = ctx.measureText(market).width;
    ctx.fillText(market, textX, mid + 2);
    if (probText) {
      ctx.fillStyle = C.muted;
      ctx.font = `600 23px ${FONT_DATA}`;
      ctx.fillText(probText, textX + marketW + 18, mid + 2);
    }

    // Line three: why it is on the card at all.
    ctx.fillStyle = C.muted;
    ctx.font = `500 21px ${FONT_BODY}`;
    ctx.fillText(ellipsize(ctx, reasonFor(r), textW), textX, mid + 36);

    drawPriceBox(ctx, { x: priceX, y: mid - 27, w: priceW, h: 54,
                        price: r.price, kind: r.priceKind });
  });

  if (slate.priced !== slate.n) {
    ctx.fillStyle = C.muted;
    ctx.font = `500 22px ${FONT_BODY}`;
    ctx.textAlign = "center";
    ctx.fillText("Fair = the model's break-even price, not an offer. Shop your own.",
                 W / 2, caveatY);
    ctx.textAlign = "left";
  }

  ctx.fillStyle = C.text;
  ctx.font = `700 32px ${FONT_HEAD}`;
  ctx.fillText(site, pad, footerY);
  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `500 22px ${FONT_BODY}`;
  ctx.fillText("18+ · gambleaware.org", W - pad, footerY);
  ctx.textAlign = "left";
  return true;
};

// ----------------------------- The mismatch, as a picture -----------------------------
//
// FOR TELEGRAM, which is what it is shaped around. The channel post is the advert, so this
// image has to make its case with no price in it at all: one side keeps winning corners,
// the other keeps shipping them, here are both records over the same five games at the same
// line. Every number on it is checkable by anyone, which is the whole persuasive trick —
// "we say 63%" is a claim, "5 of their last 5" is a fact.
//
// NO BETSLIP AND NO BLURRED PRICE, unlike renderAngleStory. That image sells a model output
// and holds the price back to create the curiosity; this one sells the EVIDENCE and has
// nothing to hold back. Adding a blurred box would imply a price was derived from this
// pairing, and measure_chase_board showed the ordering does not rank — so it would be
// implying an edge the harness could not find.
//
// THE SHARED LINE IS PRINTED ONCE, BIG, BETWEEN THE TWO HALVES. It is the one number both
// records are about, and the composition's job is to stop a reader taking "5 of 5" from one
// panel and "4 of 5" from the other as though they were separate findings.

/** One half of the mismatch: kicker, team, the fraction, and the games behind it. */
const drawMismatchHalf = (ctx, { x, y, w, h, kicker, name, hits, n, values, line, tone }) => {
  ctx.fillStyle = C.card;
  roundRect(ctx, x, y, w, h, 26);
  ctx.fill();
  ctx.strokeStyle = `${tone}44`;
  ctx.lineWidth = 2;
  ctx.stroke();
  // A colour stripe down the edge, so the two sides read as opposed at a glance — the same
  // device renderAngleStory uses, for the same reason.
  ctx.fillStyle = tone;
  roundRect(ctx, x, y, 8, h, 4);
  ctx.fill();

  ctx.fillStyle = tone;
  ctx.font = `700 24px ${FONT_HEAD}`;
  ctx.letterSpacing = "3px";
  ctx.fillText(kicker, x + 34, y + 50);
  ctx.letterSpacing = "0px";

  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, name || "", { size: 38, max: w - 66, weight: 600, family: FONT_HEAD });
  ctx.fillText(name || "", x + 34, y + 106);

  // The fraction, not a percentage: "5/5" carries its own sample size and "100%" does not.
  ctx.fillStyle = tone;
  ctx.font = `600 96px ${FONT_DATA}`;
  ctx.fillText(`${hits}/${n}`, x + 34, y + 194);
  ctx.fillStyle = C.muted;
  ctx.font = `500 25px ${FONT_BODY}`;
  ctx.fillText(`games at ${line}+`, x + 34, y + 258);

  if (!values.length) return;
  ctx.strokeStyle = C.border;
  ctx.beginPath();
  ctx.moveTo(x + 34, y + 292);
  ctx.lineTo(x + w - 34, y + 292);
  ctx.stroke();
  ctx.fillStyle = C.muted;
  ctx.font = `600 19px ${FONT_DATA}`;
  ctx.letterSpacing = "2px";
  ctx.fillText(`LAST ${values.length}`, x + 34, y + 328);
  ctx.letterSpacing = "0px";
  // DIMMED WHERE THE GAME MISSED THE LINE, which drawGames cannot do — it paints one tone.
  // The miss is the most informative bar on the panel ("4 of 5, and here is the 5th"), so
  // hiding it inside a uniform block would be the one dishonest thing this image could do.
  const vals = values.slice().reverse();
  const peak = Math.max(...vals, 1);
  const gap = 10;
  const bw = (w - 68 - gap * (vals.length - 1)) / vals.length;
  vals.forEach((v, i) => {
    const bh = Math.max(6, (v / peak) * 60);
    const bx = x + 34 + i * (bw + gap);
    ctx.fillStyle = v >= line ? tone : C.dim;
    roundRect(ctx, bx, y + 352 + 60 - bh, bw, bh, Math.min(8, bw / 2, bh / 2));
    ctx.fill();
    ctx.fillStyle = C.muted;
    ctx.font = `500 22px ${FONT_DATA}`;
    ctx.textAlign = "center";
    ctx.fillText(String(v), bx + bw / 2, y + 352 + 60 + 26);
    ctx.textAlign = "left";
  });
};

export const renderMismatchStory = (canvas, {
  mismatch = null, fixture = {}, leagueName = "", kickoff = "",
  cta = "Full lines on the site", brand = "THE CORNER MODEL",
} = {}) => {
  canvas.width = STORY_W;
  canvas.height = STORY_H;
  const ctx = canvas.getContext("2d");
  const M = 72;
  const W = STORY_W - M * 2;

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, STORY_W, STORY_H);
  const top = ctx.createRadialGradient(220, 180, 40, 220, 180, 1000);
  top.addColorStop(0, "rgba(20,219,245,0.20)");
  top.addColorStop(1, "rgba(20,219,245,0)");
  ctx.fillStyle = top;
  ctx.fillRect(0, 0, STORY_W, 1200);

  ctx.textBaseline = "middle";
  const useFlags = flagsRender(ctx);

  ctx.fillStyle = C.primary;
  ctx.font = `700 26px ${FONT_HEAD}`;
  ctx.letterSpacing = "6px";
  brandLock(ctx, brand, M, 132);
  ctx.letterSpacing = "0px";

  ctx.fillStyle = C.muted;
  ctx.font = `600 28px ${FONT_HEAD}`;
  ctx.letterSpacing = "4px";
  ctx.fillText("THE MISMATCH", M, 186);
  ctx.letterSpacing = "0px";

  // The fixture as the hero, in the page's own naming order.
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, fixture.home_name || "", { size: 66, max: W, family: FONT_HEAD });
  ctx.fillText(fixture.home_name || "", M, 268);
  ctx.fillStyle = C.muted;
  ctx.font = `500 32px ${FONT_BODY}`;
  ctx.fillText("v", M, 332);
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, fixture.away_name || "", { size: 66, max: W - 46, family: FONT_HEAD });
  ctx.fillText(fixture.away_name || "", M + 46, 332);

  const where = [
    (useFlags ? flagFor(fixture.league_id) : null) || countryCodeFor(fixture.league_id),
    leagueName || fixture.league_name || "", kickoff,
  ].filter(Boolean).join("  ·  ");
  if (where) {
    ctx.fillStyle = C.muted;
    ctx.font = `500 28px ${FONT_BODY}`;
    ctx.fillText(where, M, 396);
  }

  if (!mismatch) return canvas;

  // THE LINE, ONCE, BETWEEN THE TWO HALVES. Both records are about this number, and printing
  // it on each panel instead would invite reading the two fractions as separate findings.
  ctx.fillStyle = C.primary;
  ctx.font = `700 34px ${FONT_HEAD}`;
  ctx.fillText(`${mismatch.line}+ CORNERS`, M, 486);
  ctx.fillStyle = C.muted;
  ctx.font = `500 26px ${FONT_BODY}`;
  ctx.fillText("the line both records are about", M + 250, 488);

  const panelY = 540;
  const panelH = 470;
  const halfW = (W - 24) / 2;
  drawMismatchHalf(ctx, {
    x: M, y: panelY, w: halfW, h: panelH, kicker: "WINS THEM",
    name: mismatch.attacker, hits: mismatch.attack.hits, n: mismatch.attack.n,
    values: mismatch.attackValues || [], line: mismatch.line, tone: C.solid,
  });
  drawMismatchHalf(ctx, {
    x: M + halfW + 24, y: panelY, w: halfW, h: panelH, kicker: "SHIPS THEM",
    name: mismatch.defender, hits: mismatch.defence.hits, n: mismatch.defence.n,
    values: mismatch.defenceValues || [], line: mismatch.line, tone: "#F99B2F",
  });

  // The claim in a sentence, centred in the band left above the call to action.
  const ctaY = STORY_H - 340;
  const hook = `${mismatch.attacker} keep winning ${mismatch.line}+. `
    + `${mismatch.defender} keep conceding ${mismatch.line}+.`;
  ctx.font = `600 44px ${FONT_HEAD}`;
  const lns = wrapText(ctx, hook, W);
  const bandTop = panelY + panelH;
  let hy = bandTop + Math.max(72, (ctaY - bandTop - lns.length * 56) / 2);
  lns.forEach((ln) => {
    ctx.fillStyle = C.text;
    ctx.font = `600 44px ${FONT_HEAD}`;
    ctx.fillText(ln, M, hy);
    hy += 56;
  });

  // SAID ON THE IMAGE, not only in the caption. A picture travels without its post, and a
  // record read as a tip is the one misreading this image could cause.
  ctx.fillStyle = C.muted;
  ctx.font = `500 26px ${FONT_BODY}`;
  ctx.fillText("Record over their last games — not a tip.", M, hy + 24);

  ctx.fillStyle = C.primary;
  roundRect(ctx, M, ctaY, W, 104, 52);
  ctx.fill();
  ctx.fillStyle = "#00181C";
  ctx.font = fitFont(ctx, cta, { size: 38, max: W - 140, family: FONT_HEAD });
  ctx.textAlign = "center";
  ctx.fillText(cta, STORY_W / 2, ctaY + 54);
  ctx.fillStyle = C.muted;
  ctx.font = `500 25px ${FONT_BODY}`;
  ctx.fillText("corner-model", STORY_W / 2, ctaY + 158);
  ctx.textAlign = "left";

  return canvas;
};

// ------------------------- The form, as an animation -------------------------
//
// THE SAME SHAPE AS THE FIXTURE STORY AND THE OPPOSITE CONTENT. That one animates the
// MODEL'S curve — one bar per possible corner count, a forecast, with a probability counting
// up. This animates the GAMES THAT HAPPENED — one bar per match, a record, with the count of
// how many cleared the line climbing to 9. Identical motion over opposite meanings, so the
// caption is load-bearing: "cleared 5+ in their last 10" is past tense on purpose.
//
// A FRACTION COUNTS UP, NOT A PERCENTAGE. "90%" off ten games is the overclaim the whole site
// avoids, and "9/10" carries its own sample size. It still climbs, because a number arriving
// at 9 is watched to the end and a number already sitting at 9 is read and scrolled past.
//
// AND THERE IS A RULE ACROSS THE BARS AT THE LINE. This is the one thing the probability
// chart cannot do and this needs: with a threshold drawn at the line's own height, "nine of
// these ten cleared it" is visible without counting anything. The bars carry the colour and
// the rule carries the argument.

/**
 * One bar per game, oldest first, with the line drawn across them.
 *
 * `values` arrive oldest-first — the same direction the site's chart reads, and the same
 * direction as the distribution's ascending axis, so a viewer who has seen either knows
 * which end is "now" without being told.
 */
const drawFormBars = (ctx, values, { x, y, w, h, line, progress = 1, tone = C.primary,
                                    prior = [] }) => {
  if (!values?.length) return;
  // THE SCALE INCLUDES THE LINE. Scaling to the tallest bar alone puts the threshold rule
  // off the top of the panel whenever every game cleared it comfortably — which is exactly
  // the case worth posting.
  const peak = Math.max(...values, line, 1);
  const gap = values.length > 12 ? 8 : 14;
  const bw = (w - gap * (values.length - 1)) / values.length;
  const stagger = 0.55 / Math.max(1, values.length - 1);

  values.forEach((v, i) => {
    const grow = progress >= 1 ? 1 : seg(progress, i * stagger, i * stagger + 0.45);
    if (grow <= 0) return;
    const bh = Math.max(5, (v / peak) * h) * grow;
    const bx = x + i * (bw + gap);
    roundRect(ctx, bx, y + h - bh, bw, bh, Math.min(10, bw / 2, bh / 2));
    // A PRIOR-SEASON BAR IS HOLLOW, not a third colour. Colour on this chart already means
    // "inside the claim or outside it", and a third hue would make a stale hit read as a
    // third kind of result rather than as the same result from an older team.
    if (prior[i]) {
      ctx.strokeStyle = v >= line ? tone : C.dim;
      ctx.lineWidth = 4;
      ctx.stroke();
    } else {
      ctx.fillStyle = v >= line ? tone : C.dim;
      ctx.fill();
    }
    // The count under each bar. Ten of them fit at story width; the site's chart prints
    // these too, so the image and the page agree bar for bar.
    ctx.globalAlpha = progress >= 1 ? 1 : seg(progress, i * stagger + 0.2, i * stagger + 0.5);
    ctx.fillStyle = v >= line ? C.text : C.muted;
    ctx.font = `600 26px ${FONT_DATA}`;
    ctx.textAlign = "center";
    ctx.fillText(String(v), bx + bw / 2, y + h + 32);
    ctx.globalAlpha = 1;
  });

  // The threshold, drawn LAST so it sits over the bars, and arriving after them so the eye
  // has somewhere to land when it appears.
  const ruleAt = progress >= 1 ? 1 : seg(progress, 0.5, 0.75);
  if (ruleAt > 0) {
    const ry = y + h - (line / peak) * h;
    ctx.globalAlpha = ruleAt;
    ctx.strokeStyle = C.text;
    ctx.lineWidth = 3;
    ctx.setLineDash([14, 10]);
    ctx.beginPath();
    ctx.moveTo(x, ry);
    ctx.lineTo(x + w, ry);
    ctx.stroke();
    ctx.setLineDash([]);
    // Labelled on the rule itself. A dashed line with no number on it is a decoration.
    ctx.font = `600 28px ${FONT_DATA}`;
    const label = `${line}+`;
    const lw = ctx.measureText(label).width + 28;
    ctx.fillStyle = C.text;
    roundRect(ctx, x + w - lw, ry - 22, lw, 44, 22);
    ctx.fill();
    ctx.fillStyle = C.bg;
    ctx.textAlign = "center";
    ctx.fillText(label, x + w - lw / 2, ry);
    ctx.globalAlpha = 1;
  }
  ctx.textAlign = "left";
};

/**
 * The per-game strip: one tile a game, with what it landed on and who it was against.
 *
 * THE BARS ARE THE RIGHT PICTURE FOR A TALL IMAGE and the wrong one for a wide strip —
 * twenty bars across 1800px are twenty slivers, and the thing a reader wants off this card
 * is not the shape of the distribution but WHICH games, against WHOM. So the wide card
 * tiles instead: the count, the opponent, and home or away, colour-coded against the line.
 *
 * HIT AND MISS ARE NOT COLOUR ALONE. Every tile carries its number, so the card still
 * reads correctly in greyscale and to anyone who cannot separate the two hues.
 *
 * A PRIOR-SEASON GAME IS DRAWN HOLLOW, the same signal the bars use, because a 9/10 with
 * two of them from last April is the overclaim the whole panel exists to stop.
 */
const drawGameTiles = (ctx, games, { x, y, w, h, line, progress = 1 }) => {
  const n = games.length;
  if (!n) return;
  const gap = n > 14 ? 10 : 14;
  const tw = (w - gap * (n - 1)) / n;
  games.forEach((g, i) => {
    // Left to right, in the order they were played, arriving one at a time.
    const at = progress >= 1 ? 1 : clamp01((progress * n) - i);
    if (at <= 0) return;
    const hit = g.value >= line;
    const tone = hit ? C.solid : "#E0564F";
    const tx = x + i * (tw + gap);
    ctx.globalAlpha = at * (g.prior ? 0.55 : 1);

    ctx.fillStyle = `${tone}1F`;
    roundRect(ctx, tx, y, tw, h, 14);
    ctx.fill();
    ctx.strokeStyle = `${tone}66`;
    ctx.lineWidth = 2;
    if (g.prior) ctx.setLineDash([6, 5]);
    roundRect(ctx, tx, y, tw, h, 14);
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.textAlign = "center";
    const cx = tx + tw / 2;
    // HOME OR AWAY, because "4 corners" against the same side reads differently depending
    // on where it was won, and the window may be a mixed pool now.
    ctx.fillStyle = C.muted;
    ctx.font = `500 20px ${FONT_DATA}`;
    ctx.fillText(g.home ? "H" : "A", cx, y + 32);

    ctx.fillStyle = tone;
    ctx.font = `600 ${tw > 72 ? 54 : 42}px ${FONT_DATA}`;
    ctx.fillText(String(g.value), cx, y + h * 0.46);

    if (g.opponent) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 19px ${FONT_BODY}`;
      ctx.fillText(abbrev(g.opponent), cx, y + h - 28);
    }
    ctx.globalAlpha = 1;
    ctx.textAlign = "left";
  });
};

/** "Kristiansund BK" -> "KRI". Three letters is what fits under a tile and is what the
 *  reference layout this was drawn from uses. */
const abbrev = (name = "") =>
  String(name).replace(/[^A-Za-z0-9 ]/g, "").trim().slice(0, 3).toUpperCase() || "—";

/** Hit rate over the last N of a window, or null when the window is shorter than N. */
export const recentRate = (values = [], line = 0, n = 0) => {
  if (!Array.isArray(values) || values.length < n || n <= 0) return null;
  const last = values.slice(-n);
  const hits = last.filter((v) => v >= line).length;
  return { n, hits, pct: Math.round((hits / n) * 100) };
};

/**
 * The same record, 16:9, for X.
 *
 * WHY A SECOND COMPOSITION RATHER THAN A SCALE. renderResultWide already wrote this
 * reasoning for the result card and it holds here unchanged: posting the portrait file to
 * X pillarboxes it — the image sits as a narrow strip down the middle with black columns
 * either side, and the fraction that is the entire point ends up about a third of the size
 * it was drawn at. Cropping is worse, because the count and the games are at opposite ends
 * of a tall image and any 16:9 window loses one of them.
 *
 * SO THE ELEMENTS ARE RE-PLACED, NOT RESIZED, and the strip across the bottom replaces the
 * bar chart rather than squashing it — see drawGameTiles for why bars are the wrong
 * picture at this shape.
 *
 * ONE SET OF ARGUMENTS WITH THE STORY VERSION, deliberately. A caller picks a shape, not a
 * different picture, and the two cannot come to disagree about which games they drew.
 * `progress` behaves identically, so the video works in either shape.
 */
export const renderFormWide = (canvas, {
  teamName = "", values = [], games = null, line = 0, hits = 0, n = 0,
  claim = "", windowLabel = "", venueLabel = "", opponentLabel = "",
  staleNote = "", prior = [],
  leagueId = "", leagueName = "", kickoff = "",
  cta = "Full lines on the site", brand = "THE CORNER MODEL", progress = 1,
} = {}) => {
  const P = clamp01(progress);
  const done = P >= 1;
  canvas.width = WIDE_W;
  canvas.height = WIDE_H;
  const ctx = canvas.getContext("2d");
  const M = 72;
  const W = WIDE_W - M * 2;
  // The caller passes the richer per-game rows where it has them; `values` alone still
  // draws, so an older caller does not break — it simply loses the opponents.
  const tiles = (games && games.length ? games : values.map((v, i) => ({
    value: v, opponent: "", home: true, prior: Boolean(prior[i]),
  })));

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, WIDE_W, WIDE_H);
  const glow = ctx.createRadialGradient(360, 260, 60, 360, 260, 1000);
  glow.addColorStop(0, "rgba(20,219,245,0.17)");
  glow.addColorStop(1, "rgba(20,219,245,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, WIDE_W, WIDE_H);

  ctx.textBaseline = "middle";
  const useFlags = flagsRender(ctx);

  // THE FIXTURE BAR. Who, where and when, on one strip across the top — the card is read
  // in a timeline beside other people's, so it has to say what game it is immediately.
  faded(ctx, done ? 1 : seg(P, 0, 0.07), () => {
    ctx.fillStyle = C.card;
    roundRect(ctx, M, 54, W, 92, 18);
    ctx.fill();
    ctx.fillStyle = C.text;
    ctx.font = `600 36px ${FONT_HEAD}`;
    const nameW = ctx.measureText(teamName).width;
    ctx.fillText(teamName, M + 30, 100);
    const where = [
      (useFlags ? flagFor(leagueId) : null) || countryCodeFor(leagueId),
      leagueName, opponentLabel, kickoff,
    ].filter(Boolean).join("  ·  ");
    if (where) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 25px ${FONT_BODY}`;
      ctx.fillText(where, M + 30 + nameW + 28, 101);
    }
    ctx.fillStyle = C.primary;
    ctx.font = `700 22px ${FONT_HEAD}`;
    ctx.letterSpacing = "5px";
    ctx.textAlign = "right";
    brandLock(ctx, brand, WIDE_W - M - 30, 101);
    ctx.letterSpacing = "0px";
    ctx.textAlign = "left";
  });

  // THE NUMBER, counting up, with the claim under it.
  const count = done ? 1 : seg(P, 0.06, 0.55);
  faded(ctx, done ? 1 : seg(P, 0.04, 0.13), () => {
    ctx.fillStyle = C.primary;
    ctx.font = `600 128px ${FONT_DATA}`;
    ctx.fillText(`${Math.round(hits * count)}/${n}`, M, 268);
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, claim || `${line}+ corners`, { size: 46, max: 980, family: FONT_HEAD });
    ctx.fillText(claim || `${line}+ corners`, M, 362);
    const sub = [windowLabel, venueLabel].filter(Boolean).join("  ·  ");
    if (sub) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 27px ${FONT_BODY}`;
      ctx.fillText(sub, M, 412);
    }
  });

  // RECENCY, AS ITS OWN COLUMN. A 9/10 built on a run that ended four games ago is a
  // different proposition from one still going, and the headline fraction cannot show the
  // difference. Only the windows the pool can actually fill are drawn — an "L20" over
  // twelve games would be a label making a claim the data cannot.
  faded(ctx, done ? 1 : seg(P, 0.55, 0.72), () => {
    // STRICTLY SHORTER THAN THE WINDOW. Over ten games a "LAST 10" pill restates the
    // headline fraction in a second typeface — two numbers that cannot disagree, taking up
    // the space of one that could have said something.
    const pills = [5, 10, 20]
      .filter((k) => k < values.length)
      .map((k) => recentRate(values, line, k))
      .filter(Boolean);
    const pw = 196;
    const gap = 18;
    let px = WIDE_W - M - pills.length * pw - (pills.length - 1) * gap;
    pills.forEach((r) => {
      ctx.fillStyle = C.card;
      roundRect(ctx, px, 196, pw, 118, 16);
      ctx.fill();
      ctx.strokeStyle = C.border;
      ctx.lineWidth = 2;
      roundRect(ctx, px, 196, pw, 118, 16);
      ctx.stroke();
      ctx.textAlign = "center";
      ctx.fillStyle = C.muted;
      ctx.font = `500 20px ${FONT_BODY}`;
      ctx.letterSpacing = "2px";
      ctx.fillText(`LAST ${r.n}`, px + pw / 2, 226);
      ctx.letterSpacing = "0px";
      ctx.fillStyle = r.pct >= 70 ? C.solid : C.text;
      ctx.font = `600 42px ${FONT_DATA}`;
      ctx.fillText(`${r.pct}%`, px + pw / 2, 268);
      ctx.fillStyle = C.muted;
      ctx.font = `500 22px ${FONT_DATA}`;
      ctx.fillText(`${r.hits}/${r.n}`, px + pw / 2, 300);
      ctx.textAlign = "left";
      px += pw + gap;
    });
  });

  drawGameTiles(ctx, tiles, {
    x: M, y: 474, w: W, h: 268, line,
    progress: done ? 1 : clamp01((P - 0.07) / 0.52),
  });

  faded(ctx, done ? 1 : seg(P, 0.72, 0.9), () => {
    ctx.fillStyle = C.muted;
    ctx.font = `500 28px ${FONT_BODY}`;
    const miss = n - hits;
    ctx.fillText(
      miss ? `${hits} over the line, ${miss} under it.` : `Every one of the last ${n}.`,
      M, 800);
    // Both caveats travel with the picture, for the same reason they do on the story: an
    // image is shared without the panel it was made from.
    let y = 848;
    if (staleNote) {
      ctx.fillStyle = "#F99B2F";
      ctx.font = `600 25px ${FONT_BODY}`;
      const lines = wrapText(ctx, `${staleNote}. Hollow tiles are those games.`, 1060);
      lines.forEach((ln, i) => ctx.fillText(ln, M, y + i * 34));
      y += lines.length * 34 + 10;
    }
    ctx.fillStyle = C.muted;
    ctx.font = `500 26px ${FONT_BODY}`;
    ctx.fillText("What already happened — not a tip.", M, y);
  });

  faded(ctx, done ? 1 : seg(P, 0.8, 0.95), () => {
    const cw = 520;
    const cx = WIDE_W - M - cw;
    const cy = WIDE_H - 184;
    ctx.fillStyle = C.primary;
    roundRect(ctx, cx, cy, cw, 92, 46);
    ctx.fill();
    ctx.fillStyle = "#00181C";
    ctx.font = fitFont(ctx, cta, { size: 34, max: cw - 100, family: FONT_HEAD });
    ctx.textAlign = "center";
    ctx.fillText(cta, cx + cw / 2, cy + 48);
    ctx.fillStyle = C.muted;
    ctx.font = `500 24px ${FONT_BODY}`;
    ctx.fillText("corner-model", cx + cw / 2, cy + 134);
    ctx.textAlign = "left";
  });

  return canvas;
};

/**
 * A team's last N games against one line, as a Story — still or animated.
 *
 * `progress = 1` is the finished frame, which is what the PNG wants, so the still and the
 * video are the same drawing code and cannot drift apart. Same contract as
 * renderFixtureStory.
 *
 * NO PRICE, and none held back either. Every number here is a game that has been played, so
 * there is nothing to blur — and a blurred box would imply a price was derived from this
 * record, which measure_chase_board's null showed does not rank.
 */
export const renderFormStory = (canvas, {
  teamName = "", values = [], line = 0, hits = 0, n = 0,
  // THE WHOLE PHRASE, not a verb plus a noun. "cleared 5+ conceded" says the opposite of what
  // a conceded record is, so each subject owns its own sentence — see SUBJECTS in
  // consistency.js. Defaulted so a caller that forgets still draws something true.
  claim = "", windowLabel = "", venueLabel = "", opponentLabel = "",
  // THE CAVEAT TRAVELS WITH THE PICTURE. An image saying 7/10 with two of those games from
  // last April is the overclaim this exists to stop, and a picture is shared without the
  // panel it was made from. `prior` is aligned with `values`.
  staleNote = "", prior = [],
  leagueId = "", leagueName = "", kickoff = "",
  cta = "Full lines on the site", brand = "THE CORNER MODEL", progress = 1,
} = {}) => {
  const P = clamp01(progress);
  const done = P >= 1;
  canvas.width = STORY_W;
  canvas.height = STORY_H;
  const ctx = canvas.getContext("2d");
  const M = 72;
  const W = STORY_W - M * 2;

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, STORY_W, STORY_H);
  const glow = ctx.createRadialGradient(STORY_W / 2, 240, 60, STORY_W / 2, 240, 900);
  glow.addColorStop(0, "rgba(20,219,245,0.16)");
  glow.addColorStop(1, "rgba(20,219,245,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, STORY_W, 1100);

  ctx.textBaseline = "middle";
  const useFlags = flagsRender(ctx);

  faded(ctx, done ? 1 : seg(P, 0, 0.07), () => {
    ctx.fillStyle = C.primary;
    ctx.font = `700 30px ${FONT_HEAD}`;
    ctx.letterSpacing = "6px";
    brandLock(ctx, brand, M, 180);
    ctx.letterSpacing = "0px";

    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, teamName, { size: 72, max: W, family: FONT_HEAD });
    ctx.fillText(teamName, M, 276);

    const where = [
      (useFlags ? flagFor(leagueId) : null) || countryCodeFor(leagueId),
      leagueName, opponentLabel, kickoff,
    ].filter(Boolean).join("  ·  ");
    if (where) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 30px ${FONT_BODY}`;
      ctx.fillText(where, M, 344);
    }
  });

  // THE NUMBER, counting up. A fraction rather than a percentage — see the note above.
  const count = done ? 1 : seg(P, 0.06, 0.55);
  faded(ctx, done ? 1 : seg(P, 0.04, 0.13), () => {
    ctx.fillStyle = C.primary;
    ctx.font = `600 150px ${FONT_DATA}`;
    ctx.fillText(`${Math.round(hits * count)}/${n}`, M, 520);
    ctx.fillStyle = C.text;
    ctx.font = `600 44px ${FONT_HEAD}`;
    // PAST TENSE, and it is the only thing separating this image from the forecast one it
    // is drawn to look like.
    ctx.fillText(claim || `${line}+ corners`, M, 622);
    const sub = [windowLabel, venueLabel].filter(Boolean).join("  ·  ");
    if (sub) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 32px ${FONT_BODY}`;
      ctx.fillText(sub, M, 678);
    }
  });

  // The bars run alongside the count rather than after it, so the shape and the number
  // arrive together — the bars ARE the explanation of the fraction.
  drawFormBars(ctx, values, {
    x: M, y: 770, w: W, h: 420, line, prior,
    progress: done ? 1 : clamp01((P - 0.07) / 0.52),
  });

  // The legend, in words, so the claim never rests on colour alone.
  faded(ctx, done ? 1 : seg(P, 0.72, 0.9), () => {
    ctx.fillStyle = C.muted;
    ctx.font = `500 30px ${FONT_BODY}`;
    const miss = n - hits;
    ctx.fillText(
      miss ? `${hits} over the line, ${miss} under it.` : `Every one of the last ${n}.`,
      M, 1268);
    // SAID ON THE IMAGE, because a picture travels without its caption and a record read as
    // a tip is the one misreading this can cause.
    // THE SEASON CAVEAT, ABOVE the not-a-tip line and in the warning colour, because it is
    // the one that changes what the number means rather than how to read it.
    if (staleNote) {
      ctx.fillStyle = "#F99B2F";
      ctx.font = `600 27px ${FONT_BODY}`;
      wrapText(ctx, `${staleNote}. Hollow bars are those games.`, W)
        .forEach((ln, i) => ctx.fillText(ln, M, 1320 + i * 36));
    }
    ctx.fillStyle = C.muted;
    ctx.font = `500 28px ${FONT_BODY}`;
    ctx.fillText("What already happened — not a tip.", M, staleNote ? 1420 : 1320);
  });

  const ctaY = STORY_H - 340;
  faded(ctx, done ? 1 : seg(P, 0.8, 0.95), () => {
    ctx.fillStyle = C.primary;
    roundRect(ctx, M, ctaY, W, 104, 52);
    ctx.fill();
    ctx.fillStyle = "#00181C";
    ctx.font = fitFont(ctx, cta, { size: 38, max: W - 140, family: FONT_HEAD });
    ctx.textAlign = "center";
    ctx.fillText(cta, STORY_W / 2, ctaY + 54);
    ctx.fillStyle = C.muted;
    ctx.font = `500 25px ${FONT_BODY}`;
    ctx.fillText("corner-model", STORY_W / 2, ctaY + 158);
    ctx.textAlign = "left";
  });

  return canvas;
};


/**
 * A daily fact as a 16:9 card for X.
 *
 * THE HERO IS SIZED TO FIT RATHER THAN SET, because these are not all the same shape.
 * "21" is two glyphs, "6.8 : 1.1" is nine, and "15/15" is five — a fixed 220px that suits
 * the first overruns the margin on the second, and the overrun is silent on a canvas: it
 * simply draws past the edge and the PNG ships with half a number on it.
 *
 * NO TEASE AND NO BLUR, unlike every other card here. The angle cards hold back the line
 * because the line is the product. A fact about last season is not the product — it is the
 * advertisement for it, and blurring the number would leave nothing worth looking at.
 */
export const renderStatCard = (canvas, {
  hero = "", unit = "", headline = "", detail = "", meta = [],
  tone = "primary", cta = "thecornermodel.com", brand = "THE CORNER MODEL",
} = {}) => {
  canvas.width = WIDE_W;
  canvas.height = WIDE_H;
  const ctx = canvas.getContext("2d");
  const M = 96;
  const W = WIDE_W - M * 2;
  const CX = WIDE_W / 2;
  const accent = tone === "solid" ? C.solid : tone === "dim" ? C.muted : C.primary;

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, WIDE_W, WIDE_H);
  const glow = ctx.createRadialGradient(CX, 500, 80, CX, 500, 1150);
  glow.addColorStop(0, `${accent}2B`);
  glow.addColorStop(1, `${accent}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, WIDE_W, WIDE_H);

  ctx.textBaseline = "middle";
  // CENTRED, which the first cut of this was not. Left-aligning a short hero on a 1920
  // canvas leaves two thirds of the frame empty — fine on a story, where the crop is
  // tall, and wrong on a timeline card, where the whole rectangle is on screen at once
  // and the emptiness reads as a rendering fault rather than as space.
  ctx.textAlign = "center";

  ctx.fillStyle = accent;
  ctx.font = `700 24px ${FONT_HEAD}`;
  ctx.letterSpacing = "6px";
  brandLock(ctx, brand, CX, 96);
  ctx.letterSpacing = "0px";

  // The claim, above the number it rests on: a reader who stops for one line stops for
  // this one, and the figure alone does not say what it is a record of.
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, headline, { size: 60, max: W, weight: 600, family: FONT_HEAD });
  ctx.fillText(headline, CX, 232);

  // THE HERO IS SIZED TO FIT RATHER THAN SET, because these are not all the same shape.
  // "21" is two glyphs, "6.8 : 0.6" is nine and "15/15" is five — a fixed size that suits
  // the first overruns the margin on the second, and an overrun is silent on a canvas:
  // it draws past the edge and the PNG ships with half a number on it.
  ctx.fillStyle = accent;
  // 82% OF THE COLUMN, NOT ALL OF IT. fitFont shrinks only until the text clears `max`,
  // so a nine-glyph hero like "6.8 : 0.6" stops the moment it touches the margins and
  // renders wall to wall — legible, but it reads as a number that outgrew the card.
  ctx.font = fitFont(ctx, hero, { size: 300, max: W * 0.82, weight: 600, family: FONT_DATA, min: 110 });
  ctx.fillText(hero, CX, 474);

  ctx.fillStyle = C.muted;
  ctx.font = fitFont(ctx, unit, { size: 48, max: W, weight: 500, family: FONT_BODY, min: 28 });
  ctx.fillText(unit, CX, 650);

  // A short rule, then the supporting line. The rule is what stops the detail reading as
  // a second unit.
  ctx.fillStyle = C.border;
  ctx.fillRect(CX - 180, 722, 360, 2);

  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, detail, { size: 42, max: W, weight: 500, family: FONT_BODY, min: 26 });
  ctx.fillText(detail, CX, 790);

  // THE DENOMINATOR, LAST AND ALWAYS. "Nobody has a higher floor" is a claim about a
  // population; a card that drops the population makes a bigger claim than the post it
  // came from, which is the one way these could be worse than the text they replace.
  const line = (meta || []).filter(Boolean).join("   ·   ");
  if (line) {
    ctx.fillStyle = C.muted;
    ctx.font = `500 30px ${FONT_BODY}`;
    ctx.fillText(line, CX, 866);
  }

  ctx.fillStyle = accent;
  ctx.font = `600 30px ${FONT_HEAD}`;
  ctx.fillText(cta, CX, WIDE_H - 78);
  ctx.textAlign = "left";

  return canvas;
};

/**
 * The daily fact as a 9:16 clip, with the number counting up to itself.
 *
 * WHY THIS EXISTS BESIDE renderStatCard. That draws the same fact as a 1920×1080 still for
 * a timeline, where the whole rectangle is on screen at once and a hero that is simply
 * there reads fine. A reel is held full-screen and scrolled past in well under a second,
 * and the thing that stops a thumb is MOVEMENT ON THE NUMBER — so the hero arrives by
 * counting rather than by already having arrived. Same card data, same denominators,
 * different medium. Neither reads the other, for the reason oddityCards gives about not
 * parsing English back into numbers.
 *
 * THE COUNT-UP IS ONLY FOR A HERO THAT IS ONE NUMBER, and several of these are not:
 * `perfect` is "15/15", `futility` is a pair like "6.8 : 0.6", `venue` can be a gap written
 * with a sign. Counting the first number of a pair would animate one side of a comparison
 * while the other sat still, which reads as a bug rather than as emphasis — so anything
 * that is not a bare number reveals instead. Both paths are pinned in the tests.
 *
 * IT COUNTS TO THE STRING, NOT TO THE PARSED FLOAT. The hero arrives as text that
 * oddityCards already formatted — "8.4", "21", "1.9" — and the decimal places are part of
 * that decision. Counting a float and re-formatting it here would be a second opinion
 * about precision, and the one time the two disagree the clip shows "8" for a card whose
 * caption says "8.4". So the digits are read off the string and put back the same way.
 *
 * EVERY BEAT LANDS BEFORE PROGRESS REACHES 1. render_story pins progress at 1 through the
 * hold frames, so the last second of the clip is the finished card — which is also the
 * frame people screenshot, so the denominator and the site have to be on it rather than
 * still animating in.
 */
export const renderStatReel = (canvas, {
  card = null, site = "thecornermodel.com", brand = "THE CORNER MODEL",
  kicker = "", progress = 1,
} = {}) => {
  if (!card || !card.hero) return false;
  const P = clamp01(progress);
  canvas.width = STORY_W;
  canvas.height = STORY_H;
  const ctx = canvas.getContext("2d");
  const M = 88;
  const W = STORY_W - M * 2;
  const CX = STORY_W / 2;
  const accent = card.tone === "solid" ? C.solid
    : card.tone === "dim" ? C.muted : C.primary;

  /** How far through a beat that runs `from`→`to` we are, eased. */
  const at = (from, to) => ease((P - from) / Math.max(0.0001, to - from));

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, STORY_W, STORY_H);
  // The wash grows with the hero rather than sitting at full strength from frame one, so
  // the card lights up as the number lands instead of being lit before there is anything
  // on it.
  const lit = at(0.12, 0.62);
  const wash = ctx.createRadialGradient(CX, 760, 120, CX, 760, 1180);
  wash.addColorStop(0, `${accent}${Math.round(lit * 38).toString(16).padStart(2, "0")}`);
  wash.addColorStop(1, `${accent}00`);
  ctx.fillStyle = wash;
  ctx.fillRect(0, 0, STORY_W, STORY_H);

  ctx.textBaseline = "middle";
  ctx.textAlign = "center";

  // --- the brand, immediately. A clip whose first frames are blank reads as a buffer.
  ctx.globalAlpha = at(0, 0.1);
  ctx.fillStyle = accent;
  ctx.font = `700 26px ${FONT_HEAD}`;
  ctx.letterSpacing = "7px";
  brandLock(ctx, brand, CX, 150);
  ctx.letterSpacing = "0px";

  // --- the kicker: what KIND of fact this is ("ON THE SITE TODAY"), not the fact itself.
  if (kicker) {
    ctx.globalAlpha = at(0.04, 0.16);
    ctx.fillStyle = C.muted;
    ctx.font = `600 28px ${FONT_HEAD}`;
    ctx.letterSpacing = "4px";
    ctx.fillText(String(kicker).toUpperCase(), CX, 238);
    ctx.letterSpacing = "0px";
  }

  // --- the claim, above the number. A reader who stops for one line stops for this one,
  // and the figure alone never says what it is a record of.
  ctx.globalAlpha = at(0.06, 0.24);
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, card.headline || "", {
    size: 66, max: W, weight: 600, family: FONT_HEAD, min: 38,
  });
  const headLines = wrapText(ctx, card.headline || "", W).slice(0, 2);
  headLines.forEach((line, i) => {
    ctx.fillText(line, CX, 430 + i * 78 - (headLines.length - 1) * 39);
  });

  // --- THE HERO. One bare number counts; anything else reveals.
  const heroText = String(card.hero);
  const bare = /^-?\d+(?:\.\d+)?$/.test(heroText);
  let shown = heroText;
  if (bare) {
    const target = Number(heroText);
    const dp = (heroText.split(".")[1] || "").length;
    // Counts from a tenth of the way up rather than from zero: the first frames of a
    // count that starts at 0.0 are a number nobody can read as the one they are waiting
    // for, and on a 4.2-second clip they are most of the frames a scroller sees.
    const from = target * 0.1;
    shown = (from + (target - from) * at(0.12, 0.62)).toFixed(dp);
  }
  ctx.globalAlpha = bare ? at(0.1, 0.2) : at(0.18, 0.5);
  ctx.fillStyle = accent;
  // 84% OF THE COLUMN. fitFont shrinks only until the text clears `max`, so a nine-glyph
  // hero like "6.8 : 0.6" otherwise renders wall to wall and reads as a number that
  // outgrew the card. Measured on the FINAL string, never the counting one, or the hero
  // would resize itself mid-count as digits arrive.
  ctx.font = fitFont(ctx, heroText, {
    size: 330, max: W * 0.84, weight: 600, family: FONT_DATA, min: 120,
  });
  ctx.fillText(shown, CX, 790);

  // --- the unit, then a rule. The rule is what stops the detail reading as a second unit.
  ctx.globalAlpha = at(0.5, 0.66);
  ctx.fillStyle = C.muted;
  ctx.font = fitFont(ctx, card.unit || "", {
    size: 54, max: W, weight: 500, family: FONT_BODY, min: 30,
  });
  ctx.fillText(card.unit || "", CX, 1000);

  ctx.globalAlpha = at(0.56, 0.7);
  ctx.fillStyle = C.border;
  ctx.fillRect(CX - 190, 1086, 380, 2);

  // --- the supporting line, which is where the named clubs live.
  ctx.globalAlpha = at(0.62, 0.8);
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, card.detail || "", {
    size: 46, max: W, weight: 500, family: FONT_BODY, min: 28,
  });
  const detailLines = wrapText(ctx, card.detail || "", W).slice(0, 3);
  detailLines.forEach((line, i) => {
    ctx.fillText(line, CX, 1190 + i * 62);
  });
  // WHERE THE DETAIL ACTUALLY ENDED, because it is one to three lines depending on the
  // fact. Pinning the denominator to a fixed y left a hand's width of dead space under a
  // one-line detail and collided with a three-line one — and the collision is silent on a
  // canvas, so the clip ships with the two overlapping.
  const afterDetail = 1190 + Math.max(0, detailLines.length - 1) * 62;

  // --- THE DENOMINATOR, LAST AND ALWAYS. "Nobody has a higher floor" is a claim about a
  // population, and a clip that drops the population makes a bigger claim than the post it
  // came from — the one way these could be worse than the text they replace.
  const line = (card.meta || []).filter(Boolean).join("   ·   ");
  if (line) {
    ctx.globalAlpha = at(0.74, 0.9);
    ctx.fillStyle = C.muted;
    ctx.font = fitFont(ctx, line, {
      size: 34, max: W, weight: 500, family: FONT_BODY, min: 22,
    });
    wrapText(ctx, line, W).slice(0, 2).forEach((l, i) => {
      ctx.fillText(l, CX, afterDetail + 104 + i * 46);
    });
  }

  // --- a backward-looking footer. These are records of games already played, and saying so
  // on the frame is what keeps a clip with no price on it from reading as a tip. Same rule
  // oddityPosts enforces in prose; stated here because a picture travels without its
  // caption.
  ctx.globalAlpha = at(0.8, 0.95);
  ctx.fillStyle = C.muted;
  ctx.font = `500 30px ${FONT_BODY}`;
  ctx.fillText("Games already played. No selection, no price.", CX, STORY_H - 268);

  ctx.globalAlpha = at(0.84, 1);
  ctx.fillStyle = accent;
  ctx.font = `600 38px ${FONT_HEAD}`;
  ctx.fillText(site, CX, STORY_H - 186);

  ctx.globalAlpha = 1;
  ctx.textAlign = "left";
  return true;
};

/**
 * The weekend's EV+ calls as one clip — the forward-looking twin of renderResultsReel.
 *
 * THE STRUCTURAL DIFFERENCE IS THAT THERE IS NO TALLY. A results reel earns a number at
 * the end; nothing on this card has happened yet, and a figure in that slot would have to
 * be a projection drawn in the shape of a result. So the beats are the rows arriving and
 * then the end card, and the number the end card carries is the SETTLED record — a fact
 * about the past, drawn as the past.
 *
 * WHAT IS DELIBERATELY ON IT, against this file's usual policy. Every other public card
 * here blurs the line or withholds the price, because the calls are what the channel
 * sells. This one shows both, on its owner's explicit instruction and repeated practice:
 * these are the best prices on the board published ahead of the weekend, free, as the shop
 * window. The thing still held back is the REASONING — the ladder, the opponent's
 * defending, the game-state case — which is what telegramPick's own note argues is the
 * half actually worth paying for.
 *
 * THREE THINGS THAT CANNOT COME OFF A ROW, because without any of them the row is a
 * number somebody cannot act on:
 *
 *   the BOOK, because the feed takes the best of 33 and an edge at a book the viewer has
 *   no account with is not a bet they can place;
 *
 *   the MODEL'S PRICE, because the edge is a comparison and one side of a comparison is
 *   not evidence of anything;
 *
 *   the TIME THE PRICES WERE READ, which sits under the rows on every frame rather than
 *   only on the end card — a clip gets screenshotted mid-play and the still has to carry
 *   its own expiry.
 *
 * `reel` is whatever lib/tipsReel.tipsFrom returned. Null draws nothing and returns false:
 * below two picks there is no clip, and tipsReel decides that, not this.
 */
export const renderTipsReel = (canvas, {
  reel = null, progress = 1, site = "thecornermodel.com", brand = "THE CORNER MODEL",
  heading = "BEST PRICES",
} = {}) => {
  if (!reel || !reel.rows?.length) return false;
  const W = STORY_W;
  const H = STORY_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const pad = 72;
  const inner = W - pad * 2;
  const { shown, end, growth } = tipsAt(reel, progress);
  const useFlags = flagsRender(ctx);

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 300, 100, W / 2, 300, 900);
  glow.addColorStop(0, `${C.primary}22`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 900);
  ctx.textBaseline = "middle";

  // ---- the band across the top
  ctx.fillStyle = C.text;
  ctx.font = `700 40px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, pad, 96);
  ctx.letterSpacing = "0px";
  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `600 28px ${FONT_BODY}`;
  if (reel.period) ctx.fillText(reel.period, W - pad, 96);
  ctx.textAlign = "left";

  // 104, NOT THE REEL'S 118. The results reel has nothing under its heading; this one has
  // the filter line, and at 118 the descenders of the heading sat on top of it — two
  // pieces of text occupying the same band, which is how a card ends up unreadable in the
  // one place it is making its narrowest claim.
  ctx.fillStyle = C.text;
  ctx.font = fitFont(ctx, heading, { size: 104, max: inner, weight: 700,
                                     family: FONT_HEAD, min: 60 });
  ctx.fillText(heading, pad, 194);

  // THE FILTER, UNDER THE HEADING AND NOT IN A FOOTNOTE. Eight rows under the word
  // "best" reads as "the eight best bets on the board". They are the best of ONE BAND of
  // lines, chosen because that band is the only one with a profitable sample behind it,
  // and a card that does not say so is making a wider claim than the data supports.
  ctx.fillStyle = C.primary;
  ctx.font = fitFont(ctx, reel.basis, { size: 27, max: inner, weight: 600,
                                        family: FONT_BODY, min: 20 });
  ctx.fillText(reel.basis, pad, 268);

  const RULE_Y = 312;
  ctx.strokeStyle = C.border;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(pad, RULE_Y);
  ctx.lineTo(W - pad, RULE_Y);
  ctx.stroke();

  // ---- the rows, revealed in turn
  //
  // THE BLOCK IS CENTRED IN WHAT IS LEFT, which matters more here than on the results reel
  // because this card's length is not fixed: two band prices is a normal weekend and eight
  // is a good one. Pinned to the top with a ceiling on the row height, a three-row clip
  // left eight hundred pixels of empty card under it — the hole renderBetsCard's own
  // layout note is about, which reads as a card that failed to finish drawing.
  const reserve = 200;                  // the price stamp and the footer
  const gap = 12;
  const region = H - (RULE_Y + 40) - reserve;
  // Capped so three rows do not become three banners; floored so eight stay legible.
  const rowH = Math.max(96, Math.min(206, (region - (reel.n - 1) * gap) / reel.n));
  const blockH = reel.n * rowH + (reel.n - 1) * gap;
  const top = RULE_Y + 40 + Math.max(0, (region - blockH) / 2);
  const nameX = pad + 22;
  const evW = 172;
  const evX = W - pad - 22 - evW;
  const priceW = 172;
  const priceX = evX - priceW - 22;
  const nameW = priceX - nameX - 22;
  // The edge bar's full scale. Fixed rather than relative to the biggest row, so the same
  // edge is the same length of bar on every clip this ever renders — a bar normalised to
  // whatever happened to be on this card would make a +8% week look like a +25% one.
  const EV_FULL = 25;

  reel.rows.forEach((r, i) => {
    if (i >= shown) return;
    const y = top + i * (rowH + gap);
    const mid = y + rowH / 2;
    const fresh = i === shown - 1;
    const fill = fresh ? growth : 1;
    const tone = C.solid;

    ctx.fillStyle = C.card;
    roundRect(ctx, pad, y, inner, rowH, 14);
    ctx.fill();
    ctx.strokeStyle = fresh ? `${C.primary}99` : C.border;
    ctx.lineWidth = fresh ? 2.5 : 1.5;
    ctx.stroke();
    ctx.fillStyle = C.primary;
    roundRect(ctx, pad, y + 14, 5, rowH - 28, 3);
    ctx.fill();

    // ONE RHYTHM ACROSS ALL THREE COLUMNS. The bet, the book and the edge each sit on the
    // same three baselines, so the row reads across as well as down — and because the step
    // is derived from the row height, an eight-row clip and a three-row one are the same
    // card at two sizes rather than two different layouts.
    const step = Math.min(44, rowH * 0.22);

    // THE BET, biggest thing on the row. "Tondela Over 4.5 corners" — the team and the
    // line in the form the channel posts them, not the "5+" the ledger splits on.
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, r.bet, { size: Math.min(46, rowH * 0.26), max: nameW,
                                     weight: 600, family: FONT_BODY, min: 24 });
    ctx.fillText(ellipsize(ctx, r.bet, nameW), nameX, mid - step);

    ctx.fillStyle = C.muted;
    ctx.font = `500 25px ${FONT_BODY}`;
    ctx.fillText(ellipsize(ctx, r.fixture, nameW), nameX, mid);

    // THE COMPETITION AS A FLAG OR AS A CODE, never as a tofu box: see this file's note on
    // why the glyph is probed rather than assumed. Windows has no flag glyphs at all, and
    // whatever the rendering machine draws is baked into the file everyone then sees.
    const code = countryCodeFor(r.leagueId);
    const mark = useFlags ? flagFor(r.leagueId) : "";
    const when = [mark || code, r.league, r.time].filter(Boolean).join("  ·  ");
    ctx.font = `500 24px ${FONT_BODY}`;
    ctx.fillText(ellipsize(ctx, when, nameW), nameX, mid + step);

    // THE PRICE AND THE BOOK THAT QUOTED IT, one above the other. Drawn with the shared
    // price box so this card and the fixture story cannot disagree about what a book price
    // looks like.
    const boxH = Math.min(62, rowH * 0.36);
    drawPriceBox(ctx, { x: priceX, y: mid - step - boxH / 2, w: priceW, h: boxH,
                        price: r.price == null ? null : r.price.toFixed(2), kind: "book" });
    ctx.textAlign = "center";
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, r.book || "—", { size: 26, max: priceW, weight: 600,
                                             family: FONT_BODY, min: 17 });
    ctx.fillText(r.book || "—", priceX + priceW / 2, mid);
    ctx.fillStyle = C.muted;
    ctx.font = `500 22px ${FONT_DATA}`;
    const model = [r.fair == null ? "" : `fair ${r.fair.toFixed(2)}`,
                   r.prob == null ? "" : `${Math.round(r.prob)}%`].filter(Boolean).join("  ");
    if (model) ctx.fillText(model, priceX + priceW / 2, mid + step);

    // THE EDGE, and the bar it is measured on. The number runs out with the row rather
    // than arriving full: the point of the bar is watching how far past the book price
    // the model is, and a bar that was already there would show the claim and never the
    // size of it.
    ctx.fillStyle = C.muted;
    ctx.font = `600 18px ${FONT_BODY}`;
    ctx.letterSpacing = "3px";
    ctx.fillText("EDGE", evX + evW / 2, mid - step - 4);
    ctx.letterSpacing = "0px";
    ctx.fillStyle = tone;
    ctx.font = `700 44px ${FONT_DATA}`;
    ctx.globalAlpha = clamp01(fill);
    ctx.fillText(`+${(r.ev || 0).toFixed(1)}%`, evX + evW / 2, mid + 2);
    ctx.globalAlpha = 1;
    ctx.textAlign = "left";

    const barW = evW - 20;
    const barX = evX + 10;
    const barY = mid + step - 5;
    ctx.fillStyle = C.secondary;
    roundRect(ctx, barX, barY, barW, 10, 5);
    ctx.fill();
    ctx.fillStyle = tone;
    const run = Math.max(0, Math.min(1, (r.ev || 0) / EV_FULL)) * barW * clamp01(fill);
    if (run > 2) {
      roundRect(ctx, barX, barY, run, 10, 5);
      ctx.fill();
    }
  });

  // ---- what the rows do NOT say, on every frame
  //
  // THE EXPIRY IS NOT ON THE END CARD. A clip gets paused, screenshotted and reposted, and
  // the frame that travels is rarely the last one — so the stamp that makes these prices
  // checkable rides under the rows, where any single frame carries it.
  const stampY = H - 168;
  ctx.fillStyle = C.muted;
  ctx.font = `500 26px ${FONT_BODY}`;
  const stamp = [reel.pricedNote, reel.more ? `+${reel.more} more on the board` : ""]
    .filter(Boolean).join("  ·  ");
  ctx.fillText(ellipsize(ctx, stamp, inner), pad, stampY);

  // ---- the end card: the record, and the ask
  //
  // IT COVERS THE ROWS, for the reason renderResultsReel's own end card does: there is no
  // room for a fourth panel under eight rows, and a clip that scrolls its own picks off
  // the top to make an ask loses the thing that earned the ask.
  if (end > 0 && (reel.join || reel.context)) {
    const a = Math.min(1, end * 1.6);
    ctx.globalAlpha = a * 0.96;
    ctx.fillStyle = C.bg;
    ctx.fillRect(0, RULE_Y, W, H - RULE_Y);
    ctx.globalAlpha = a;

    // CENTRED, FOR THE SAME REASON THE ROWS ARE. The record block and the button are both
    // optional, so the end card is four heights depending on what the run could fetch —
    // and a fixed start put the whole of it in the top half with six hundred pixels of
    // nothing under the ask.
    const endH = 100 + 86 + (reel.context ? 178 : 0) + 104 + (reel.join ? 250 : 0);
    let y = RULE_Y + Math.max(40, (H - RULE_Y - 150 - endH) / 2);
    ctx.textAlign = "center";
    ctx.fillStyle = C.primary;
    ctx.font = `600 34px ${FONT_BODY}`;
    ctx.letterSpacing = "8px";
    ctx.fillText("ON THE BOARD", W / 2, y);
    ctx.letterSpacing = "0px";

    y += 100;
    ctx.fillStyle = C.text;
    ctx.font = `700 118px ${FONT_HEAD}`;
    ctx.fillText(String(reel.n + reel.more), W / 2, y);
    y += 86;
    ctx.fillStyle = C.muted;
    ctx.font = `500 32px ${FONT_BODY}`;
    ctx.fillText(`priced calls over ${reel.minEv}% across ${reel.leagues} `
                 + `competition${reel.leagues === 1 ? "" : "s"}`, W / 2, y);

    // THE SETTLED RECORD, AT THE SAME WEIGHT AS THE ASK. This is the only number on the
    // card that is a fact about the past, and it is the one that decides whether the eight
    // rows above were worth watching — so it is not a disclaimer at the bottom.
    if (reel.context) {
      y += 118;
      ctx.fillStyle = C.text;
      ctx.font = `700 64px ${FONT_HEAD}`;
      ctx.fillText(reel.context, W / 2, y);
      y += 60;
      ctx.fillStyle = C.muted;
      ctx.font = `500 27px ${FONT_BODY}`;
      ctx.fillText("settled and published on the site", W / 2, y);
    }

    // WHAT IS STILL BEHIND THE SUBSCRIPTION, named rather than implied. Without this line
    // the clip has given away the product and asked for money for nothing; with it, the
    // prices are the sample and the reasoning is the thing being sold.
    y += 104;
    ctx.fillStyle = C.muted;
    ctx.font = `500 29px ${FONT_BODY}`;
    ctx.fillText("The case for each call goes out in the channel", W / 2, y);

    if (reel.join) {
      y += 90;
      ctx.fillStyle = C.primary;
      roundRect(ctx, pad + 40, y, inner - 80, 104, 52);
      ctx.fill();
      ctx.fillStyle = C.bg;
      ctx.font = fitFont(ctx, reel.join, { size: 40, max: inner - 160, weight: 700,
                                           family: FONT_HEAD, min: 26 });
      ctx.fillText(reel.join, W / 2, y + 54);
      y += 160;
    }

    ctx.fillStyle = C.muted;
    ctx.font = `500 25px ${FONT_BODY}`;
    ctx.fillText(ellipsize(ctx, reel.pricedNote, inner), W / 2, y);
    ctx.textAlign = "left";
    ctx.globalAlpha = 1;
  }

  // THE FOOTER IS TWO LINES, not one. The legal notice on this card is longer than the
  // reel's — it has to say "not advice" as well, because this card carries live prices —
  // and right-aligned on the same baseline as the domain the two ran straight through each
  // other. Stacked, both are readable and neither has to be cut.
  ctx.fillStyle = C.muted;
  ctx.font = `500 23px ${FONT_BODY}`;
  ctx.fillText(ellipsize(ctx, reel.legal || "18+ · begambleaware.org", inner),
               pad, H - 108);
  ctx.fillStyle = C.text;
  ctx.font = `700 36px ${FONT_HEAD}`;
  ctx.fillText(site, pad, H - 58);
  ctx.textAlign = "left";
  return true;
};

/**
 * One team's EV+ corner ladder, building rung by rung — the clip that goes with the post.
 *
 * WHAT IT IS SUPPORTING. The post is five claims in a column: 5+ at this price against
 * the model's, 6+, 7+, and so on. Read as text they are five numbers; drawn in order with
 * the distribution behind them they are ONE claim, which is that the model thinks this
 * side's corner count has a fatter tail than the book does. The curve is the reason the
 * ladder has the shape it has, so it is the thing on screen the whole time and the rungs
 * land against it.
 *
 * THE PRICE IS NOT BLURRED HERE, and that is the one place this departs from every other
 * story in this file. renderFixtureStory blurs the model's number because the fixture
 * story is a tease for the channel; this clip accompanies a post that quotes both prices
 * in full, so hiding one would leave the picture claiming less than the text beside it.
 *
 * EVERY RUNG IS DRAWN, INCLUDING THE THIN ONES. The long lines carry the biggest edges
 * and are most often quoted by a single book, which is a judgement for whoever posts it —
 * `books` on the rung drives a mark, not a filter, so a reader can see which claims the
 * market corroborates without the clip quietly editing the argument.
 */
export const renderAngleLadder = (canvas, {
  thread = null, dist = [], progress = 1,
  site = "thecornermodel.com", brand = "THE CORNER MODEL",
} = {}) => {
  if (!thread || !thread.rungs?.length) return false;
  const W = STORY_W;
  const H = STORY_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const pad = 72;
  const inner = W - pad * 2;
  const P = clamp01(progress);
  const useFlags = flagsRender(ctx);

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 300, 100, W / 2, 300, 900);
  glow.addColorStop(0, `${C.primary}22`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 900);
  ctx.textBaseline = "middle";

  // ---- the band across the top
  ctx.fillStyle = C.text;
  ctx.font = `700 40px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, pad, 96);
  ctx.letterSpacing = "0px";
  ctx.textAlign = "right";
  ctx.fillStyle = C.muted;
  ctx.font = `600 28px ${FONT_BODY}`;
  const when = [thread.day, thread.time].filter(Boolean).join("  ·  ");
  if (when) ctx.fillText(when, W - pad, 96);
  ctx.textAlign = "left";

  // THE TEAM, BIGGEST THING ON THE CLIP. The ladder is about one side's corners and every
  // row repeats the name; saying it once at this size is what lets the rows drop it.
  ctx.fillStyle = C.text;
  // 96 with the label at 264, not 104 at 252: at the larger size the descenders of a name
  // like "Leganes" sat on top of the word CORNERS, which is the one piece of text saying
  // what the whole clip is about.
  ctx.font = fitFont(ctx, thread.team, { size: 96, max: inner, weight: 700,
                                         family: FONT_HEAD, min: 54 });
  ctx.fillText(thread.team, pad, 192);
  ctx.fillStyle = C.primary;
  ctx.font = `600 30px ${FONT_BODY}`;
  ctx.letterSpacing = "4px";
  ctx.fillText("CORNERS", pad, 264);
  ctx.letterSpacing = "0px";

  ctx.fillStyle = C.muted;
  ctx.font = fitFont(ctx, thread.match, { size: 32, max: inner, weight: 500,
                                          family: FONT_BODY, min: 22 });
  const mark = useFlags ? flagFor(thread.leagueId) : countryCodeFor(thread.leagueId);
  ctx.fillText(ellipsize(ctx, [mark, thread.match, thread.league].filter(Boolean)
    .join("  ·  "), inner), pad, 302);

  // ---- the distribution, behind the whole argument
  //
  // DRAWN FIRST AND HELD. It is the reason the ladder has the shape it has, so it is on
  // screen before the first rung lands rather than arriving as a flourish at the end.
  const curveY = 372;
  const curveH = 300;
  if (dist?.length) {
    drawCurve(ctx, dist, thread.rungs[0]?.line ?? null, {
      x: pad, y: curveY, w: inner, h: curveH,
      progress: clamp01(P / 0.22), mark: null,
    });
    ctx.fillStyle = C.muted;
    ctx.font = `500 24px ${FONT_BODY}`;
    // +58, NOT +28: drawCurve writes its own axis numbers along the baseline, and at the
    // closer offset this caption ran straight through the "0" and the "16".
    ctx.fillText("Corners the model expects, by count", pad, curveY + curveH + 58);
  }

  // ---- the rungs, one at a time
  const top = dist?.length ? curveY + curveH + 98 : 372;
  const reserve = 168;
  const gap = 12;
  const n = thread.rungs.length;
  const region = H - top - reserve;
  const rowH = Math.max(86, Math.min(150, (region - (n - 1) * gap) / n));
  // The rungs share the clip after the curve has drawn itself.
  const START = dist?.length ? 0.2 : 0.02;
  const slot = (clamp01((P - START) / (1 - START))) * n;

  thread.rungs.forEach((r, i) => {
    if (i >= Math.floor(slot) + 1) return;
    const y = top + i * (rowH + gap);
    const mid = y + rowH / 2;
    const fresh = i === Math.floor(slot);
    const fill = fresh ? clamp01((slot - Math.floor(slot)) * 2.2) : 1;
    const thin = r.books > 0 && r.books < 2;

    ctx.fillStyle = C.card;
    roundRect(ctx, pad, y, inner, rowH, 14);
    ctx.fill();
    ctx.strokeStyle = fresh ? `${C.primary}99` : C.border;
    ctx.lineWidth = fresh ? 2.5 : 1.5;
    ctx.stroke();
    ctx.fillStyle = C.primary;
    roundRect(ctx, pad, y + 14, 5, rowH - 28, 3);
    ctx.fill();

    const step = Math.min(30, rowH * 0.2);
    // "5+" and the price, which is the line of the post this row is.
    ctx.fillStyle = C.text;
    ctx.font = `700 ${Math.round(Math.min(52, rowH * 0.36))}px ${FONT_HEAD}`;
    ctx.fillText(`${r.plus}+`, pad + 28, mid);

    ctx.font = `600 ${Math.round(Math.min(40, rowH * 0.28))}px ${FONT_DATA}`;
    ctx.fillText(`[${r.price.toFixed(2)}]`, pad + 118, mid - step + 4);

    ctx.fillStyle = C.muted;
    ctx.font = `500 25px ${FONT_DATA}`;
    const model = [r.fair == null ? "" : `model ${r.fair.toFixed(2)}`,
                   r.prob == null ? "" : `${Math.round(r.prob)}%`].filter(Boolean).join("  ");
    ctx.fillText(model, pad + 118, mid + step + 2);

    // ONE BOOK IS MARKED, NOT REMOVED. See the note at the top: the clip must not quietly
    // edit the argument the post is making.
    if (thin) {
      ctx.fillStyle = "#F2B04E";
      ctx.font = `600 21px ${FONT_BODY}`;
      ctx.fillText("1 book", pad + 118 + ctx.measureText(model).width + 150, mid + step + 2);
    }

    ctx.textAlign = "right";
    ctx.fillStyle = C.solid;
    ctx.font = `700 ${Math.round(Math.min(48, rowH * 0.34))}px ${FONT_DATA}`;
    ctx.globalAlpha = clamp01(fill);
    ctx.fillText(`+${(r.ev || 0).toFixed(1)}%`, W - pad - 28, mid);
    ctx.globalAlpha = 1;
    ctx.textAlign = "left";
  });

  // ---- where it can be checked
  ctx.fillStyle = C.text;
  ctx.font = `700 32px ${FONT_HEAD}`;
  ctx.fillText(ellipsize(ctx, thread.url || site, inner), pad, H - 104);
  ctx.fillStyle = C.muted;
  ctx.font = `500 23px ${FONT_BODY}`;
  ctx.fillText("18+ · begambleaware.org · not advice · prices move", pad, H - 60);
  return true;
};

// ----------------------------- The suggestion panel -----------------------------
// WHAT THE PANEL SAYS, AS A CLIP, in the two shapes everything else on this page uses:
// 9:16 for a Telegram or Instagram story and 16:9 for X. A portrait file posted to X gets
// pillarboxed into a letterbox the size of a stamp, which is why the toggle exists rather
// than one shape serving both.
//
// ONE DRAWING FUNCTION OF `progress`, so the still PNG is the frame at 1 and the video is
// the same code sampled 150 times. Two implementations would drift, and the thing that
// drifts first is which numbers are on it.
//
// EVERY NUMBER THE ROW SHOWS. Book price, the model's fair price and probability, EV, the
// weaker venue record and the margin. A clip that keeps the EV and drops the record is the
// exact failure the record floor was added to stop, and a clip is acted on by people who
// cannot see the page it came from — so it carries the evidence or it carries nothing.
//
// A LINE THE PANEL WOULD NOT SUGGEST IS DRAWN WITHOUT THE TICK AND IN GREY. The picker
// lets a reader choose any priced rung; sharing one is allowed, implying the site endorsed
// it is not.
//: A RECORD GOOD ENOUGH TO COLOUR ON ITS OWN. Below the site's 80% "hot" band, which
//: keeps cyan meaning what it already means on the boards, and above the 50% floor that
//: only says a line lands more often than not. A rung the floors refuse on margin but
//: which has come in 7 of 10 is still worth looking at, and grey said otherwise.
const SHARE_GREEN_PCT = 70;

/**
 * The row's colour: cyan for a run or an 8-in-10 record, green for value or a 7-in-10,
 * grey for the rest.
 *
 * GREY IS NOT "REFUSED", IT IS "NEITHER". The old rule painted everything grey the moment
 * the floors declined a rung, so a line landing 9 of 10 that missed the margin test by a
 * point looked identical to one landing 2 of 10 — and a reader cannot tell a near miss
 * from a bad bet when both are the same colour.
 *
 * WHAT HAS NOT CHANGED, DELIBERATELY: a priced rung with a weak record stays grey however
 * big its EV. The record floor exists because `Benfica 9+ @4.60` read +EV against a side
 * conceding 9+ in 0 of 10 away, and a green badge on that is the exact mistake it was
 * built to stop. Colour follows the record, not the edge.
 */
const suggestTone = (row) => {
  const w = typeof row.weak === "number" ? row.weak : null;
  if (row.tier === "streak" || (row.ok && row.tier === "hot")) return C.primary;
  if (w !== null && w >= HOT_PCT) return C.primary;
  if (row.ok || (w !== null && w >= SHARE_GREEN_PCT)) return C.solid;
  return C.dim;
};

/** The row's own mark: a run wears the fire, an ordinary suggestion a tick, the rest a dash. */
const suggestMark = (row) => (!row.ok ? "–" : row.tier === "streak" ? "🔥" : "✓");

/** `9+ Barnsley [1.53] Sky Bet` — the claim, in the channel's own shorthand. */
const suggestClaim = (row) => row.label || "";

/**
 * `Model 1.30 (77%) · needs 65% · lands 78% · +13pp` — the figures for the wide clip.
 *
 * NO PRICE HERE. The wide card draws the odds and the book itself, directly under the
 * claim, so putting them in this line too printed `1.92` twice on the same card.
 */
const suggestFigures = (row) => {
  const bits = [];
  if (row.fair !== null) {
    bits.push(`Model ${row.fair.toFixed(2)}${row.prob !== null ? ` (${row.prob.toFixed(0)}%)` : ""}`);
  }
  if (row.be !== null) bits.push(`needs ${row.be.toFixed(0)}%`);
  if (row.weak !== null) bits.push(`lands ${row.weak.toFixed(0)}%`);
  if (row.margin !== null) bits.push(`${row.margin >= 0 ? "+" : ""}${row.margin.toFixed(0)}pp`);
  return bits.join("  ·  ");
};

/** The suggestion panel as a 1080x1920 story — still at `progress = 1`, animated below it. */
export const renderSuggestionStory = (canvas, { thread = null, progress = 1,
                                                site = "thecornermodel.com",
                                                brand = "THE CORNER MODEL" } = {}) => {
  if (!thread || !thread.rows?.length) return false;
  const W = STORY_W;
  const H = STORY_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const pad = 72;
  const inner = W - pad * 2;
  const P = clamp01(progress);
  const useFlags = flagsRender(ctx);

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 300, 100, W / 2, 300, 900);
  glow.addColorStop(0, `${C.primary}22`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 900);
  ctx.textBaseline = "middle";

  // ---- brand band
  ctx.fillStyle = C.text;
  ctx.font = `700 40px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, pad, 96);
  ctx.letterSpacing = "0px";
  const when = [thread.day, thread.time].filter(Boolean).join("  ·  ");
  if (when) {
    ctx.textAlign = "right";
    ctx.fillStyle = C.muted;
    ctx.font = `600 28px ${FONT_BODY}`;
    ctx.fillText(when, W - pad, 96);
    ctx.textAlign = "left";
  }

  // ---- the fixture, biggest thing on the clip
  faded(ctx, seg(P, 0, 0.15), () => {
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, thread.match, { size: 78, max: inner, weight: 700,
                                            family: FONT_HEAD });
    ctx.fillText(thread.match, pad, 206);
    const mark = useFlags ? flagFor(thread.leagueId) : countryCodeFor(thread.leagueId);
    const sub = [mark, thread.league].filter(Boolean).join("  ·  ");
    if (sub) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 32px ${FONT_BODY}`;
      ctx.fillText(ellipsize(ctx, sub, inner), pad, 272);
    }
  });

  // ---- the headline, which is also what fills the top of a three-row clip
  //
  // A 9:16 canvas is taller than three cards need, and the first attempt left 600px of
  // empty space under them — the clip read as though it had failed to finish drawing.
  // Centring the stack only moved half the gap to the top. So the space earns its keep:
  // the clip's own lead row, named, which is the one line a reader skimming a Telegram
  // post actually needs. `lead` is already computed and already refuses to name a rung
  // the floors rejected, so a clip of three refused lines simply has no headline.
  let bandTop = 352;
  if (thread.lead) {
    faded(ctx, seg(P, 0.08, 0.22), () => {
      ctx.fillStyle = C.muted;
      ctx.font = `600 26px ${FONT_BODY}`;
      ctx.letterSpacing = "3px";
      ctx.fillText("BEST ON THE BOARD", pad, 356);
      ctx.letterSpacing = "0px";
      const lead = thread.lead;
      const line = [lead.group, lead.label].filter(Boolean).join("  ");
      ctx.fillStyle = C.primary;
      ctx.font = fitFont(ctx, line, { size: 56, max: inner, weight: 700, family: FONT_HEAD });
      ctx.fillText(line, pad, 416);
      const tail = [
        lead.price !== null ? `@ ${lead.price.toFixed(2)}` : null,
        lead.weak !== null ? `lands ${lead.weak.toFixed(0)}%` : null,
        lead.margin !== null
          ? `${lead.margin >= 0 ? "+" : ""}${lead.margin.toFixed(0)}pp clear` : null,
      ].filter(Boolean).join("  ·  ");
      if (tail) {
        ctx.fillStyle = C.muted;
        ctx.font = `500 30px ${FONT_BODY}`;
        ctx.fillText(ellipsize(ctx, tail, inner), pad, 470);
      }
    });
    bandTop = 540;
  }

  // ---- one card per row, drawn in one at a time
  //
  // The card height is what the content needs (the warning line sits at y+212); the stack
  // takes a third of the leftover above and two thirds below, so it reads top-down rather
  // than floating in the middle, and the slack lands where a phone puts its own UI.
  const gap = 28;
  const bandH = H - bandTop - 230;
  const n = thread.rows.length;
  const cardH = Math.min(296, Math.floor((bandH - gap * (n - 1)) / n));
  const slack = Math.max(0, bandH - (cardH * n + gap * (n - 1)));
  // A THIRD OF THE SLACK, BUT NEVER A DROP. Taking a third reads well with three cards,
  // where the leftover is small. With ONE card — a fixture where only one group is
  // priced, which is most of them — the leftover is over a thousand pixels, so a third
  // of it pushed the single card into the middle of the canvas with a blank screen above
  // and below it. Capped, the stack sits under the headline whatever the row count, and
  // the slack collects at the bottom where the phone puts its own UI.
  const top = bandTop + Math.min(Math.floor(slack / 3), 72);
  thread.rows.forEach((row, i) => {
    const y = top + i * (cardH + gap);
    // Each row owns a window of the timeline, so they arrive in order rather than all at
    // once — which is the whole reason the video is worth more than the still.
    const a = seg(P, 0.18 + i * 0.16, 0.34 + i * 0.16);
    faded(ctx, a, () => {
      const accent = suggestTone(row);
      ctx.fillStyle = C.card;
      roundRect(ctx, pad, y, inner, cardH, 28);
      ctx.fill();
      ctx.strokeStyle = `${accent}55`;
      ctx.lineWidth = 3;
      roundRect(ctx, pad, y, inner, cardH, 28);
      ctx.stroke();
      // A bar down the left in the row's own colour, so the tier reads before any text.
      ctx.fillStyle = accent;
      roundRect(ctx, pad, y + 20, 8, cardH - 40, 4);
      ctx.fill();

      const x = pad + 44;
      ctx.fillStyle = C.muted;
      ctx.font = `600 26px ${FONT_BODY}`;
      ctx.letterSpacing = "2px";
      const head = (row.group || "").toUpperCase();
      ctx.fillText(head, x, y + 44);
      ctx.letterSpacing = "0px";
      // The refusal belongs beside the group, not under the figures: it qualifies the
      // whole row, and down there it collided with the LANDS sub-line.
      if (!row.ok) {
        const hw = ctx.measureText(head).width;
        ctx.fillStyle = C.dim;
        ctx.font = `500 22px ${FONT_BODY}`;
        ctx.fillText("· not a suggestion", x + hw + 16, y + 44);
      }

      ctx.fillStyle = accent;
      ctx.font = `600 40px ${FONT_DATA}`;
      ctx.fillText(suggestMark(row), x, y + 108);

      // THE EV IS MEASURED BEFORE THE CLAIM IS FITTED. A constant gutter guessed at the
      // EV's width and `Over 13.5 [3.80] Betfair` ran straight into `+93%` — the two
      // longest strings on the clip, which is exactly the row a reader would share.
      const ev = row.ev === null ? null
        : `${row.ev > 0 ? "+" : ""}${row.ev.toFixed(0)}%`;
      ctx.font = `600 46px ${FONT_DATA}`;
      const evW = ev ? ctx.measureText(ev).width : 0;
      const claimX = x + 56;
      const claimMax = Math.max(120, (W - pad - 32 - evW - 32) - claimX);

      ctx.fillStyle = row.ok ? C.text : C.muted;
      const claim = suggestClaim(row);
      ctx.font = fitFont(ctx, claim, { size: 48, max: claimMax, weight: 600,
                                       family: FONT_DATA });
      ctx.fillText(ellipsize(ctx, claim, claimMax), claimX, y + 108);

      // THE THREE NUMBERS, GIVEN ROOM. Odds, the model's fair price, and how often it has
      // actually landed were a single 25px dot-separated line — every figure a reader
      // needs to judge the bet, set in the smallest type on the card. Three labelled
      // columns instead, so the comparison a reader is making (what you get against what
      // it is worth) is the thing the eye lands on.
      //
      // LANDS CARRIES THE COLOUR, not odds and not fair: it is the only one of the three
      // that can be wrong about this bet, and it is what the green rule keys off.
      const w = typeof row.weak === "number" ? row.weak : null;
      const cols = [
        ["ODDS", row.price === null ? "—" : row.price.toFixed(2),
          row.book || (row.typed ? "typed" : ""), C.text],
        ["FAIR", row.fair === null ? "—" : row.fair.toFixed(2),
          row.prob === null ? "" : `${row.prob.toFixed(0)}% model`, C.text],
        ["LANDS", w === null ? "—" : `${w.toFixed(0)}%`,
          row.be === null ? "" : `needs ${row.be.toFixed(0)}%`, accent],
      ];
      const colW = Math.floor((inner - 88) / 3);
      cols.forEach(([label, value, sub, tone], ci) => {
        const cx = x + ci * colW;
        ctx.fillStyle = C.muted;
        ctx.font = `600 21px ${FONT_BODY}`;
        ctx.letterSpacing = "2px";
        ctx.fillText(label, cx, y + 158);
        ctx.letterSpacing = "0px";
        ctx.fillStyle = tone;
        ctx.font = `600 42px ${FONT_DATA}`;
        ctx.fillText(ellipsize(ctx, value, colW - 16), cx, y + 202);
        if (sub) {
          ctx.fillStyle = C.muted;
          ctx.font = `400 23px ${FONT_DATA}`;
          ctx.fillText(ellipsize(ctx, sub, colW - 16), cx, y + 234);
        }
      });

      if (ev) {
        ctx.textAlign = "right";
        ctx.fillStyle = accent;
        ctx.font = `600 46px ${FONT_DATA}`;
        ctx.fillText(ev, W - pad - 32, y + 108);
        ctx.textAlign = "left";
      }

    });
  });

  // ---- THE GAMES BEHIND THE NUMBER, on a one-line clip
  //
  // "Lands in 70%" is a claim. The ten games it came from are the evidence, and a reader
  // scrolling Telegram has no way to check the first. One priced group is the common
  // case — most fixtures carry a ladder on one side only — and that clip had a thousand
  // pixels of empty canvas under it, so the space pays for itself.
  //
  // ONLY ON A ONE-ROW CLIP. Three cards plus three ten-game strips does not fit, and a
  // strip truncated to four games is a worse claim than the percentage alone.
  const solo = thread.rows.length === 1 ? thread.rows[0] : null;
  if (solo && solo.games && solo.games.length) {
    const gs = solo.games;
    const gy = top + cardH + 86;
    {
      faded(ctx, seg(P, 0.5, 0.68), () => {
        ctx.fillStyle = C.muted;
        ctx.font = `600 26px ${FONT_BODY}`;
        ctx.letterSpacing = "3px";
        ctx.fillText(`LAST ${gs.length} ${solo.group === "Match total" ? "" : "AT THIS VENUE"}`
          .trim(), pad, gy);
        ctx.letterSpacing = "0px";

        // W/D/L FIRST, because it is the question a reader actually has: does this only
        // land when they are chasing? Rows with no goals on record are left out of the
        // split rather than counted as a draw.
        const br = solo.byResult || {};
        const bits = ["W", "D", "L"]
          .filter((k) => (br[k]?.n || 0) > 0)
          .map((k) => `${k} ${br[k].hit}/${br[k].n}`);
        const hits = gs.filter((g) => g.hit).length;
        const head = `Landed ${hits}/${gs.length}` + (bits.length ? `   ·   ${bits.join("  ·  ")}` : "");
        ctx.fillStyle = C.text;
        ctx.font = `600 34px ${FONT_DATA}`;
        ctx.fillText(ellipsize(ctx, head, inner), pad, gy + 54);
      });

      // One line per game: tick, opponent, the corner count, the result. The count is
      // there so a near miss reads as a near miss — a 7-of-10 made of three blowouts
      // and seven one-short games is a different bet from one that is never close.
      const rowH = 54;
      gs.forEach((g, i) => {
        const yy = gy + 104 + i * rowH;
        if (yy > H - 210) return;
        faded(ctx, seg(P, 0.56 + i * 0.03, 0.70 + i * 0.03), () => {
          const tone = g.hit ? C.solid : C.dim;
          ctx.fillStyle = tone;
          ctx.font = `600 30px ${FONT_DATA}`;
          ctx.fillText(g.hit ? "✓" : "·", pad + 6, yy);

          ctx.fillStyle = g.hit ? C.text : C.muted;
          ctx.font = `400 30px ${FONT_BODY}`;
          const where = g.home ? "v" : "at";
          ctx.fillText(ellipsize(ctx, `${where} ${g.opponent || "?"}`, inner - 300),
            pad + 52, yy);

          ctx.textAlign = "right";
          ctx.fillStyle = tone;
          ctx.font = `600 30px ${FONT_DATA}`;
          ctx.fillText(g.v === null ? "—" : String(g.v), W - pad - 108, yy);
          ctx.fillStyle = C.muted;
          ctx.font = `400 28px ${FONT_DATA}`;
          ctx.fillText(g.result || "", W - pad - 20, yy);
          ctx.textAlign = "left";
        });
      });
    }
  }

  // ---- the footer, and it is the honest one
  faded(ctx, seg(P, 0.82, 0.95), () => {
    ctx.fillStyle = C.muted;
    ctx.font = `500 30px ${FONT_BODY}`;
    ctx.fillText(site, pad, H - 132);
    ctx.font = `400 26px ${FONT_BODY}`;
    ctx.fillText("18+ · begambleaware.org · not advice · prices move", pad, H - 76);
  });
  return canvas;
};

/** The same panel at 1920x1080 for X, where a portrait clip gets pillarboxed. */
export const renderSuggestionWide = (canvas, { thread = null, progress = 1,
                                               site = "thecornermodel.com",
                                               brand = "THE CORNER MODEL" } = {}) => {
  if (!thread || !thread.rows?.length) return false;
  const W = WIDE_W;
  const H = WIDE_H;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const M = 96;
  const inner = W - M * 2;
  const P = clamp01(progress);
  const useFlags = flagsRender(ctx);

  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W / 2, 140, 80, W / 2, 140, 900);
  glow.addColorStop(0, `${C.primary}1E`);
  glow.addColorStop(1, `${C.primary}00`);
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, 700);
  ctx.textBaseline = "middle";

  ctx.fillStyle = C.text;
  ctx.font = `700 34px ${FONT_HEAD}`;
  ctx.letterSpacing = "2px";
  brandLock(ctx, brand, M, 82);
  ctx.letterSpacing = "0px";
  const when = [thread.day, thread.time].filter(Boolean).join("  ·  ");
  if (when) {
    ctx.textAlign = "right";
    ctx.fillStyle = C.muted;
    ctx.font = `600 26px ${FONT_BODY}`;
    ctx.fillText(when, W - M, 82);
    ctx.textAlign = "left";
  }

  faded(ctx, seg(P, 0, 0.15), () => {
    ctx.fillStyle = C.text;
    ctx.font = fitFont(ctx, thread.match, { size: 72, max: inner, weight: 700,
                                            family: FONT_HEAD });
    ctx.fillText(thread.match, M, 178);
    const mark = useFlags ? flagFor(thread.leagueId) : countryCodeFor(thread.leagueId);
    const sub = [mark, thread.league].filter(Boolean).join("  ·  ");
    if (sub) {
      ctx.fillStyle = C.muted;
      ctx.font = `500 28px ${FONT_BODY}`;
      ctx.fillText(ellipsize(ctx, sub, inner), M, 236);
    }
  });

  // SIDE BY SIDE RATHER THAN STACKED. 16:9 has width and no height; three stacked cards
  // leave the bottom third empty and shrink the type that carries the numbers.
  const n = thread.rows.length;
  const gap = 32;
  const cw = Math.floor((inner - gap * (n - 1)) / n);
  const top = 300;
  const ch = Math.min(540, H - top - 150);
  thread.rows.forEach((row, i) => {
    const x = M + i * (cw + gap);
    const a = seg(P, 0.18 + i * 0.16, 0.34 + i * 0.16);
    faded(ctx, a, () => {
      const accent = suggestTone(row);
      ctx.fillStyle = C.card;
      roundRect(ctx, x, top, cw, ch, 26);
      ctx.fill();
      ctx.strokeStyle = `${accent}55`;
      ctx.lineWidth = 3;
      roundRect(ctx, x, top, cw, ch, 26);
      ctx.stroke();
      ctx.fillStyle = accent;
      roundRect(ctx, x + 20, top + 20, cw - 40, 8, 4);
      ctx.fill();

      const tx = x + 32;
      const tw = cw - 64;
      ctx.fillStyle = C.muted;
      ctx.font = `600 23px ${FONT_BODY}`;
      ctx.letterSpacing = "2px";
      ctx.fillText(ellipsize(ctx, (row.group || "").toUpperCase(), tw), tx, top + 76);
      ctx.letterSpacing = "0px";

      ctx.fillStyle = accent;
      ctx.font = `600 34px ${FONT_DATA}`;
      ctx.fillText(suggestMark(row), tx, top + 142);

      ctx.fillStyle = row.ok ? C.text : C.muted;
      ctx.font = fitFont(ctx, row.label, { size: 52, max: tw - 60, weight: 600,
                                           family: FONT_DATA });
      ctx.fillText(row.label, tx + 48, top + 142);

      if (row.price !== null) {
        ctx.fillStyle = C.text;
        ctx.font = `600 44px ${FONT_DATA}`;
        ctx.fillText(`[${row.price.toFixed(2)}]`, tx, top + 216);
        if (row.book || row.typed) {
          ctx.fillStyle = row.book ? C.muted : C.dim;
          ctx.font = `500 24px ${FONT_BODY}`;
          ctx.fillText(ellipsize(ctx, row.book || "typed price", tw), tx, top + 262);
        }
      }
      if (row.ev !== null) {
        ctx.fillStyle = accent;
        ctx.font = `600 40px ${FONT_DATA}`;
        ctx.fillText(`${row.ev > 0 ? "+" : ""}${row.ev.toFixed(0)}%`, tx, top + 330);
      }
      // Wrapped rather than ellipsized: in a column this narrow the figures are the point
      // and cutting them off mid-number is worse than a second line.
      ctx.fillStyle = C.muted;
      ctx.font = `400 23px ${FONT_DATA}`;
      wrapText(ctx, suggestFigures(row).replace(/ {2}· {2}/g, " · "), tw)
        .slice(0, 4)
        .forEach((ln, k) => ctx.fillText(ln, tx, top + 394 + k * 32));
      if (!row.ok) {
        ctx.fillStyle = C.dim;
        ctx.font = `500 22px ${FONT_BODY}`;
        ctx.fillText("not a suggestion", tx, top + ch - 34);
      }
    });
  });

  faded(ctx, seg(P, 0.82, 0.95), () => {
    ctx.fillStyle = C.muted;
    ctx.font = `500 28px ${FONT_BODY}`;
    ctx.fillText(site, M, H - 92);
    ctx.textAlign = "right";
    ctx.font = `400 24px ${FONT_BODY}`;
    ctx.fillText("18+ · begambleaware.org · not advice · prices move", W - M, H - 92);
    ctx.textAlign = "left";
  });
  return canvas;
};
