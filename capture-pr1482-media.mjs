import { createRequire } from "node:module";
import { mkdirSync, renameSync, readdirSync } from "node:fs";
import { join } from "node:path";

const [, , baseUrl, outDir, pwRoot] = process.argv;
const { chromium } = createRequire(join(pwRoot, "package.json"))("playwright");
const VIEW = { width: 1280, height: 1020 };
const TOTAL = 28;
const problems = [];

function watch(page) {
  page.on("console", (m) => problems.push(`console ${m.type()}: ${m.text()}`));
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("response", (r) => { if (r.status() >= 400) problems.push(`HTTP ${r.status()} ${r.url()}`); });
  page.on("request", (r) => { if (r.url().endsWith("/favicon.ico")) problems.push(`request ${r.url()}`); });
}

async function rows(page) { return page.locator("#rows > li").count(); }
async function expectRows(page, n, label) {
  const got = await rows(page);
  if (got !== n) throw new Error(`${label}: expected ${n} rows, got ${got}`);
  const summary = await page.locator("#summary").textContent();
  console.log(`${label}: ${got} rows; summary "${summary}"`);
}
async function load(page) {
  await page.goto(`${baseUrl}/replay.html`);
  await page.waitForFunction(() => document.getElementById("meta").textContent !== "No trace loaded.");
  const err = await page.locator("#error").textContent();
  if (err) throw new Error(`page error text: ${err}`);
}
async function step(page, n) { for (let i = 0; i < n; i += 1) await page.click("#step"); }

mkdirSync(outDir, { recursive: true });
const browser = await chromium.launch(process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {});
console.log(`chromium ${browser.version()}`);

const ctx = await browser.newContext({ viewport: VIEW });
const page = await ctx.newPage();
watch(page);
await load(page);
await expectRows(page, 0, "still-1-start");
await page.screenshot({ path: join(outDir, "pr1482-still-1-start.png"), fullPage: true });
await step(page, 4);
await expectRows(page, 4, "still-2-approval");
await page.screenshot({ path: join(outDir, "pr1482-still-2-approval.png"), fullPage: true });
await page.click("#reset");
await expectRows(page, 0, "after reset");
await step(page, 20);
await expectRows(page, 20, "still-3-factory-floor");
await page.screenshot({ path: join(outDir, "pr1482-still-3-factory-floor.png"), fullPage: true });
await page.click("#all");
await expectRows(page, TOTAL, "still-4-end");
await page.screenshot({ path: join(outDir, "pr1482-still-4-end.png"), fullPage: true });
await ctx.close();

const vdir = join(outDir, "video-tmp");
const vctx = await browser.newContext({ viewport: VIEW, recordVideo: { dir: vdir, size: VIEW } });
const vpage = await vctx.newPage();
watch(vpage);
await load(vpage);
await vpage.waitForTimeout(1500);
const t0 = Date.now();
await vpage.click("#play");
await vpage.waitForFunction((n) => document.querySelectorAll("#rows > li").length === n, TOTAL, { timeout: 30000 });
console.log(`play: ${TOTAL} rows in ${((Date.now() - t0) / 1000).toFixed(1)} s`);
await vpage.waitForTimeout(1500);
await expectRows(vpage, TOTAL, "play-end");
await vctx.close();
await browser.close();
const [webm] = readdirSync(vdir).filter((f) => f.endsWith(".webm"));
renameSync(join(vdir, webm), join(outDir, "pr1482-replay-play.webm"));

if (problems.length) { console.log("PROBLEMS:\n" + problems.join("\n")); process.exit(1); }
console.log("no console message, page error, HTTP >= 400 or favicon request");
