#!/usr/bin/env node
// Renders a story image from the SITE'S OWN canvas code, in a real browser.
//
// WHY A BROWSER, in a job that is otherwise plain Node. The picture is drawn by
// frontend/src/lib/storyImage.js — the same module the Share button on a fixture page
// uses. Redrawing it here with a server-side canvas library would be a second
// implementation of the layout, the palette and the blur, and the two would drift apart
// silently: the automated post would slowly stop looking like the one made by hand, which
// is the whole failure this repo keeps designing against.
//
// It also has to be a browser rather than node-canvas specifically because of the blur.
// The model's price is drawn and then BLURRED OUT — that is the tease — and `ctx.filter`
// is the one part of the Canvas2D API that server-side implementations handle differently
// or not at all. A blur that silently no-ops would publish the price.
//
// WHY AN HTTP SERVER for three local files. ES module imports from file:// are treated as
// cross-origin by Chromium and refused, so the harness is served over loopback instead.
//
// Usage:  node tools/render_story.mjs --args story.json --out story.png
// The args file is whatever renderFixtureStory takes: homeName, awayName, leagueId,
// kickoff, dist, group, markets.

import { readFileSync, writeFileSync, mkdirSync, rmSync, statSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { createServer } from "node:http";
import { fileURLToPath } from "node:url";
import { dirname, resolve, extname } from "node:path";

const HERE = dirname(fileURLToPath(import.meta.url));
const LIB = resolve(HERE, "..", "frontend", "src", "lib");

const arg = (n, d = null) => {
  const i = process.argv.indexOf(`--${n}`);
  return i !== -1 && process.argv[i + 1] ? process.argv[i + 1] : d;
};
const ARGS = arg("args");
const OUT = arg("out", "story.png");
// WHICH PICTURE. This drew exactly one thing — the fixture story — and the daily slate is
// a second, so the render function is now chosen rather than assumed. Named kinds rather
// than an arbitrary export name from the args file: the harness runs whatever it is handed
// inside a browser, and "call the function this JSON names" is a wider door than this needs.
const KIND = arg("kind", "fixture");
const KINDS = {
  fixture: "renderFixtureStory",
  slip: "renderDailySlip",
  chase: "renderChaseSlate",
  bets: "renderBetsCard",
  review: "renderReviewCard",
  results: "renderResultsReel",
  // The forward-looking twin of the results reel: the weekend's EV+ calls, stepped
  // through one at a time. Animates for the same reason — the sequence IS the content.
  tips: "renderTipsReel",
  // One team's EV+ corner ladder, building rung by rung against the model's
  // distribution — the clip that goes beside the per-fixture X post.
  angle: "renderAngleLadder",
  // The 16:9 cut of a team's record, for X. Reachable here so it can be rendered and read
  // back the way every other card in this repo is, rather than being shipped on the word
  // of a build that compiled.
  form_wide: "renderFormWide",
  // The daily fact as a picture. No tease on this one — see renderStatCard.
  stat: "renderStatCard",
  // The monthly record as a 9:16 clip, for Instagram. Animated because a reel is held
  // full-screen: the months arrive one at a time and the headline figure counts up.
  months: "renderMonthsReel",
  // The daily fact as a 9:16 clip — the same card data as `stat`, counting up. `stat` is
  // the 16:9 still for a timeline and this is the reel; both are kept because they are
  // different crops for different places, not two attempts at one thing.
  fact: "renderStatReel",
};
// WHICH KINDS ANIMATE. The fixture story draws a curve that can grow; the two reels step
// through picks one at a time, which is the case where the SEQUENCE is the content rather
// than decoration. The slate and the cards are tables, and a table that assembles itself
// is motion for its own sake.
const ANIMATES = ["fixture", "results", "tips", "angle", "months", "fact"].includes(KIND);
// With --video, the same drawing is rendered frame by frame and encoded instead of
// snapshotted. Timings match recordStoryVideo's defaults so the automated clip and the one
// the Share button makes are the same length and the same pace.
const VIDEO = arg("video", null);
const DURATION_MS = Number(arg("duration", "4200"));
const HOLD_MS = Number(arg("hold", "1100"));
const FPS = Number(arg("fps", "30"));
const fail = (m) => { console.error(`render_story: ${m}`); process.exit(1); };
if (!ARGS) fail("--args <file.json> is required");
// Checked HERE rather than beside KINDS, where `fail` is not yet initialised — a const is
// hoisted without a value, so calling it earlier throws a ReferenceError about `fail`
// instead of printing the list of kinds it was trying to tell you about.
if (!KINDS[KIND]) fail(`--kind must be one of ${Object.keys(KINDS).join(", ")}`);

const storyArgs = JSON.parse(readFileSync(ARGS, "utf8"));

// Playwright is a devDependency in the workflow and a global install in some sandboxes.
// Try the normal resolution first and fall back, rather than assuming either.
let chromium;
try {
  ({ chromium } = await import("playwright"));
} catch {
  try {
    ({ chromium } = await import("/opt/node22/lib/node_modules/playwright/index.mjs"));
  } catch {
    fail("playwright is not installed — `npm i -D playwright && npx playwright install chromium`");
  }
}

const TYPES = { ".js": "text/javascript", ".mjs": "text/javascript", ".html": "text/html" };

// THE SITE'S OWN FONTS, AND THIS HARNESS NEVER HAD THEM.
//
// storyImage.js names Outfit, Manrope and IBM Plex Mono — "lifted from index.css so the
// story looks like the site rather than merely near it" — and then this page loaded no
// fonts at all. Chromium silently fell back to its default face for every card and every
// story this repo has ever rendered headlessly, and because canvas never errors on a
// missing family, nothing anywhere said so. The giveaway was the branding looking heavier
// than the site: a weight the fallback had to synthesise.
//
// THE SAME URL index.css IMPORTS, weights included. Copying the families but not their
// weights would put the cards back where they started — asking for a weight the brand does
// not have and letting the browser fake it.
const FONTS = "https://fonts.googleapis.com/css2?family=Outfit:wght@500;600;700"
  + "&family=Manrope:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500;600&display=swap";

const HARNESS = `<!doctype html><meta charset="utf-8">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="${FONTS}">
<style>html,body{margin:0;background:#000}
  /* Named in CSS as well as in canvas, so the faces are actually fetched: a family that
     nothing on the page renders is one the browser is entitled not to download. */
  .f{font-family:'Outfit','Manrope','IBM Plex Mono'}</style>
<span class="f" style="position:absolute;left:-9999px">.</span>
<canvas id="c"></canvas>
<script type="module">
  import * as story from "/lib/storyImage.js";
  const draw = story[${JSON.stringify(KINDS[KIND])}];
  window.__render = (a) => {
    const c = document.getElementById("c");
    // FALSE IS A REAL ANSWER, not a failure to draw. renderDailySlip returns it when the
    // slate is too thin to publish, and reporting that as "the canvas produced no PNG"
    // would send whoever is reading the log looking for a rendering bug that is not there.
    if (draw(c, a) === false) return "empty";
    // toDataURL rather than an element screenshot: the canvas is 1080x1920 and the page
    // is not, so screenshotting would capture it scaled to the viewport.
    return c.toDataURL("image/png");
  };
  // The SAME call as the still, with progress threaded through — renderFixtureStory takes
  // progress and draws the finished frame at 1, so the video and the image cannot end up
  // being two different pictures.
  window.__renderFrame = (a, progress) => {
    const c = document.getElementById("c");
    draw(c, { ...a, progress });
    return c.toDataURL("image/jpeg", 0.95);
  };
  // READY MEANS THE FONTS HAVE ARRIVED, not merely that the module has. A canvas drawn
  // before they load silently uses the fallback — which is the bug this whole block is
  // here to fix, and it would come back as a race on a cold runner.
  document.fonts.load("700 48px Outfit")
    .then(() => document.fonts.load("600 32px Manrope"))
    .then(() => document.fonts.load("600 32px 'IBM Plex Mono'"))
    .then(() => document.fonts.ready)
    .then(() => { window.__fonts = [...document.fonts].map((f) => f.family + " " + f.weight); })
    .catch((e) => { window.__fontError = String(e); })
    .finally(() => { window.__ready = true; });
</script>`;

const server = createServer((req, res) => {
  if (req.url === "/" || req.url.startsWith("/index")) {
    res.setHeader("content-type", "text/html");
    return res.end(HARNESS);
  }
  if (req.url.startsWith("/lib/")) {
    try {
      const body = readFileSync(resolve(LIB, req.url.slice(5).split("?")[0]));
      res.setHeader("content-type", TYPES[extname(req.url)] || "application/octet-stream");
      return res.end(body);
    } catch {
      res.statusCode = 404;
      return res.end("not found");
    }
  }
  res.statusCode = 404;
  res.end("not found");
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const port = server.address().port;

const browser = await chromium.launch({
  args: ["--no-sandbox", "--disable-dev-shm-usage",
         // Deterministic text metrics: without it the runner's font stack decides where
         // lines wrap, and a caption that wraps differently is a differently laid out card.
         "--font-render-hinting=none"],
});
try {
  const page = await browser.newPage({ viewport: { width: 600, height: 900 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "networkidle" });
  await page.waitForFunction(() => window.__ready === true, { timeout: 20000 })
    .catch(() => fail(`the harness never loaded${errors.length ? ` — ${errors[0]}` : ""}`));

  // SAID OUT LOUD, because a missing webfont is invisible in the output: the card still
  // draws, in the wrong face, and looks like a design choice. A runner with no network to
  // Google Fonts is a warning rather than a failure — the card is worth more in the wrong
  // face than not at all — but it will never again happen quietly.
  const loaded = await page.evaluate(() => ({ faces: window.__fonts || [],
                                              err: window.__fontError || null }));
  if (loaded.err || !loaded.faces.length) {
    console.error(`render_story: WARNING — the site's fonts did not load`
      + `${loaded.err ? ` (${loaded.err})` : ""}; drawing in the fallback face`);
  } else {
    console.error(`render_story: fonts ${loaded.faces.join(", ")}`);
  }

  if (VIDEO && ANIMATES) {
    // FRAMES AND FFMPEG, NOT MediaRecorder.
    //
    // The site records with MediaRecorder because it is running in the user's own Chrome,
    // which ships proprietary codecs and can produce MP4 directly. Playwright's Chromium
    // does not: MediaRecorder there falls back to WebM, and WebM is a format Instagram
    // refuses. So the frames are drawn deterministically and handed to ffmpeg, which also
    // removes the one real flaw in recording — a slow machine dropping frames.
    //
    // JPEG for the intermediate frames. They are about to be H.264 encoded, so lossless
    // PNG buys nothing and costs roughly five times the transfer over CDP, across 150-odd
    // round trips.
    const frames = Math.round((DURATION_MS / 1000) * FPS);
    const holds = Math.round((HOLD_MS / 1000) * FPS);
    const dir = resolve(process.cwd(), ".story_frames");
    mkdirSync(dir, { recursive: true });
    let n = 0;
    for (let i = 0; i < frames + holds; i += 1) {
      // Past `frames` the progress pins at 1: that is the HOLD, and it exists because a
      // story that cuts the instant the last element lands takes the number away from
      // whoever is still reading it.
      const progress = Math.min(1, i / Math.max(1, frames - 1));
      const url = await page.evaluate(
        ([a, p]) => window.__renderFrame(a, p), [storyArgs, progress]);
      writeFileSync(resolve(dir, `f${String(n).padStart(5, "0")}.jpg`),
                    Buffer.from(url.split(",")[1], "base64"));
      n += 1;
    }
    // yuv420p and an even frame size, because a phone that cannot decode the pixel format
    // shows a black rectangle rather than an error. The silent audio track is there for
    // the same defensive reason: some uploaders reject a video with no audio stream at all.
    const ff = spawnSync("ffmpeg", [
      "-y", "-hide_banner", "-loglevel", "error",
      "-framerate", String(FPS), "-i", resolve(dir, "f%05d.jpg"),
      "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
      "-shortest",
      "-c:v", "libx264", "-preset", "medium", "-crf", "20",
      "-pix_fmt", "yuv420p", "-movflags", "+faststart",
      "-c:a", "aac", "-b:a", "64k",
      VIDEO,
    ], { encoding: "utf8" });
    rmSync(dir, { recursive: true, force: true });
    if (ff.status !== 0) fail(`ffmpeg failed — ${(ff.stderr || "").trim().split("\n").pop()}`);
    const size = statSync(VIDEO).size;
    if (size < 20000) fail(`encoded video is only ${size} bytes — it encoded nothing`);
    console.log(`render_story: wrote ${VIDEO} (${Math.round(size / 1024)} KB, `
      + `${n} frames, ${(n / FPS).toFixed(1)}s)`);
  } else {
    const dataUrl = await page.evaluate((a) => window.__render(a), storyArgs);
    // The renderer declined: nothing here is wrong, there was just nothing worth drawing.
    // Exit 0 with no file, so the caller posts text instead of failing the run.
    if (dataUrl === "empty") {
      console.log(`render_story: ${KIND} had nothing worth drawing — no image written`);
      process.exit(0);
    }
    if (!dataUrl || !dataUrl.startsWith("data:image/png;base64,")) {
      fail("the canvas produced no PNG");
    }
    const buf = Buffer.from(dataUrl.split(",")[1], "base64");
    // A 1080x1920 card is tens of kilobytes at minimum. A few hundred bytes means the
    // canvas drew nothing and we are about to post a black rectangle.
    if (buf.length < 10000) fail(`rendered image is only ${buf.length} bytes — it drew nothing`);
    writeFileSync(OUT, buf);
    console.log(`render_story: wrote ${OUT} (${Math.round(buf.length / 1024)} KB)`);
  }
} finally {
  await browser.close();
  server.close();
}
