// Records examples/bug-demo/bug-report.mp4: a scripted screen recording of the demo shop
// with a moving cursor and a spoken bug report. macOS only (uses `say`); needs Google
// Chrome, ffmpeg, and `npm install puppeteer-core` in any folder on NODE_PATH.
//
//   NODE_PATH=/path/to/node_modules node examples/bug-demo/record_demo.mjs
//
// The narrator never reads the numbers out loud, the way people talk in real bug reports.
// The wrong total is only visible on screen.

import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const puppeteer = createRequire(import.meta.url)("puppeteer-core"); // found via NODE_PATH

const here = path.dirname(fileURLToPath(import.meta.url));
const out = path.join(here, "bug-report.mp4");
const FPS = 10;
const W = 1280, H = 720;
const CHROME = process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

// [start seconds, words]
const SPEECH = [
  [0.6, "Hey, quick bug report from the checkout page."],
  [3.6, "I'm buying three of these notebooks."],
  [8.2, "With standard shipping, everything looks fine."],
  [12.4, "Now I switch to express shipping."],
  [16.0, "And look at this number right here."],
  [19.6, "That can't be right. Can someone take a look?"],
];
const DURATION = 24;

const work = mkdtempSync(path.join(tmpdir(), "bugdemo-"));
const frames = path.join(work, "frames");
mkdirSync(frames);

const browser = await puppeteer.launch({ executablePath: CHROME, headless: "new",
  args: [`--window-size=${W},${H}`, "--hide-scrollbars"] });
const page = await browser.newPage();
await page.setViewport({ width: W, height: H, deviceScaleFactor: 1 });
await page.goto(pathToFileURL(path.join(here, "app", "index.html")).href);
await page.evaluate(() => { const c = document.createElement("div"); c.id = "cursor"; document.body.appendChild(c); });

const center = async (sel) => page.$eval(sel, (el) => { const r = el.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; });
const qty = await center("#qty"), ship = await center("#shipping"), total = await center("#total"), summary = await center("#subtotal");

// Cursor path: [time, x, y]; positions between keys are eased.
const KEYS = [
  [0, 640, 420], [3.8, 640, 420], [5.0, qty[0], qty[1]], [7.6, qty[0], qty[1]],
  [8.8, summary[0] - 40, summary[1] + 50], [11.6, summary[0] - 30, summary[1] + 60],
  [12.8, ship[0] - 60, ship[1]], [15.6, ship[0] - 60, ship[1]], [16.8, total[0] + 4, total[1] + 6],
];
// While "look at this number right here" plays, circle the total.
for (let i = 0; i <= 16; i++) {
  const a = (i / 16) * Math.PI * 4;
  KEYS.push([16.9 + i * 0.12, total[0] + 4 + 34 * Math.cos(a), total[1] + 6 + 14 * Math.sin(a)]);
}
KEYS.push([19.4, total[0] + 8, total[1] + 10], [DURATION, total[0] + 8, total[1] + 10]);

const ease = (t) => t * t * (3 - 2 * t);
function cursorAt(t) {
  for (let i = 1; i < KEYS.length; i++) {
    const [t1, x1, y1] = KEYS[i], [t0, x0, y0] = KEYS[i - 1];
    if (t <= t1) { const f = t1 === t0 ? 1 : ease((t - t0) / (t1 - t0)); return [x0 + (x1 - x0) * f, y0 + (y1 - y0) * f]; }
  }
  return KEYS.at(-1).slice(1);
}

// Page actions at fixed times.
const ACTIONS = [
  [5.6, () => page.$eval("#qty", (el) => { el.focus(); el.select(); })],
  [6.2, () => page.$eval("#qty", (el) => { el.value = "3"; el.dispatchEvent(new Event("input")); })],
  [7.4, () => page.$eval("#qty", (el) => el.blur())],
  [14.2, () => page.$eval("#shipping", (el) => { el.focus(); el.value = "7.50"; el.dispatchEvent(new Event("change")); })],
  [15.0, () => page.$eval("#shipping", (el) => el.blur())],
];

for (let f = 0; f < DURATION * FPS; f++) {
  const t = f / FPS;
  while (ACTIONS.length && ACTIONS[0][0] <= t) await ACTIONS.shift()[1]();
  const [x, y] = cursorAt(t);
  await page.evaluate((x, y) => { const c = document.getElementById("cursor"); c.style.left = x + "px"; c.style.top = y + "px"; }, x, y);
  await page.screenshot({ path: path.join(frames, `f${String(f).padStart(4, "0")}.png`) });
}
await browser.close();

// Narration: one clip per line, placed at its start time.
const inputs = [], filters = [];
SPEECH.forEach(([start, words], i) => {
  const clip = path.join(work, `s${i}.aiff`);
  execFileSync("say", ["-v", "Samantha", "-r", "175", "-o", clip, words]);
  inputs.push("-i", clip);
  filters.push(`[${i + 1}:a]adelay=${Math.round(start * 1000)}:all=1[a${i}]`);
});
const mix = SPEECH.map((_, i) => `[a${i}]`).join("") + `amix=inputs=${SPEECH.length}:normalize=0,apad[aud]`;
execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-framerate", String(FPS), "-i", path.join(frames, "f%04d.png"),
  ...inputs, "-filter_complex", [...filters, mix].join(";"), "-map", "0:v", "-map", "[aud]",
  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30", "-crf", "23", "-c:a", "aac", "-b:a", "96k",
  "-t", String(DURATION), "-movflags", "+faststart", out]);
rmSync(work, { recursive: true, force: true });
console.log("wrote", out);
