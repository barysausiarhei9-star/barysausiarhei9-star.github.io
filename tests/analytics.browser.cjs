/* Run with an installed Playwright (NODE_PATH supported). Local requests only.
   Check every published route and compare representative pages with committed HTML. */
const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs/promises");
const path = require("node:path");
const os = require("node:os");
const { execFileSync } = require("node:child_process");
const { chromium } = require("playwright");
const root = path.resolve(__dirname, "..");
const beacon = "https://static.cloudflareinsights.com/beacon.min.js";
const token = "6c1d21ba580d43d59bf01f1b9c440f4f";
const mime = { ".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript",
  ".json": "application/json", ".png": "image/png" };

async function main() {
  // While the withdrawal is uncommitted, compare the four affected catalogs
  // with their last three-book versions. All other comparisons still use HEAD.
  const head = execFileSync("git", ["rev-parse", "HEAD"], { cwd: root, encoding: "utf8" }).trim();
  const catalogs = new Set(["kniga/index.html", "en/book/index.html", "works/index.html", "en/works/index.html"]);
  const baselineFor = name => head === "4cd4c139d1973490c60cb0c6bd43292e56f3144f" && catalogs.has(name)
    ? "d60b398a7e7020c459979c94cf15fb9ab7d6d3b9" : "HEAD";
  const server = http.createServer(async (request, response) => {
    try {
      const url = new URL(request.url, "http://localhost");
      let name = decodeURIComponent(url.pathname).replace(/^\//, "");
      if (!name || name.endsWith("/")) name += "index.html";
      const target = path.resolve(root, name);
      assert.ok(target.startsWith(root + path.sep));
      const bytes = url.searchParams.has("baseline") && name.endsWith(".html")
        ? execFileSync("git", ["show", `${baselineFor(name)}:${name}`], { cwd: root }) : await fs.readFile(target);
      response.writeHead(200, { "Content-Type": mime[path.extname(name)] || "application/octet-stream" });
      response.end(bytes);
    } catch { response.writeHead(404); response.end(); }
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  let browser;
  try {
    browser = await chromium.launch({ headless: true });
    const base = `http://127.0.0.1:${server.address().port}`;
    const context = await browser.newContext();
    // Stub external code so validation cannot send analytics or other external requests.
    await context.route("**/*", route => {
      if (route.request().url() === beacon) return route.fulfill({ contentType: "text/javascript", body: "" });
      return new URL(route.request().url()).origin === base ? route.continue() : route.abort();
    });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    const requests = [];
    page.on("request", request => { if (request.url() === beacon) requests.push(request); });
    const feed = JSON.parse(await fs.readFile(path.join(root, "api/agent-feed/v1.json"), "utf8"));
    const published = new Set(feed.entries.map(entry => new URL(entry.canonical_url).pathname));
    assert.equal(published.size, feed.entries.length, "duplicate published route");
    const routes = ["/", "/en/", "/articles/", "/en/articles/the-formula-of-god/",
      "/works/", "/en/works/", "/kniga/", "/en/book/", "/proza/pereborsh/glava-01/",
      "/poeziya/white-thread/", "/help/", "/en/help/", "/search/", "/en/search/"];
    // Both committed HTML and the working tree must load the approved module exactly once.
    const checkBeacon = async (route, before) => {
      const scripts = page.locator('script[src*="cloudflareinsights.com"], script[data-cf-beacon]');
      assert.equal(await scripts.count(), 1, `beacon count: ${route}`);
      assert.ok(await scripts.evaluate(script => document.body.contains(script)), route);
      assert.equal(await scripts.getAttribute("src"), beacon, route);
      assert.equal(await scripts.getAttribute("type"), "module", route);
      assert.deepEqual(JSON.parse(await scripts.getAttribute("data-cf-beacon")), { token }, route);
      assert.equal(requests.length - before, 1, `beacon requests: ${route}`);
      assert.equal((await requests[before].response())?.status(), 200, `beacon response: ${route}`);
    };
    for (const route of routes) assert.ok(published.has(route), `unregistered route: ${route}`);
    for (const route of published) {
      if (routes.includes(route)) continue;
      const before = requests.length;
      assert.equal((await page.goto(base + route)).status(), 200, route);
      await checkBeacon(route, before);
    }
    let comparisons = 0;
    for (const width of [375, 1280]) {
      await page.setViewportSize({ width, height: 900 });
      for (const route of routes) {
        const screenshots = [];
        for (const baseline of [true, false]) {
          const before = requests.length;
          const target = route + (baseline ? "?baseline=1" : "");
          assert.equal((await page.goto(base + target)).status(), 200, target);
          await page.evaluate(() => document.fonts.ready);
          // Rasterize scaled covers before explicit decoding can race their first paint.
          await page.screenshot({ fullPage: true, animations: "disabled" });
          await page.evaluate(() => Promise.all([...document.images].map(image => {
            image.loading = "eager";
            return image.decode();
          })));
          await checkBeacon(target, before);
          screenshots.push(await page.screenshot({ fullPage: true, animations: "disabled",
            style: "*, *::before, *::after { transition: none !important; animation: none !important; caret-color: transparent !important; }" }));
        }
        if (!screenshots[1].equals(screenshots[0])) {
          await fs.writeFile(path.join(os.tmpdir(), "analytics-before.png"), screenshots[0]);
          await fs.writeFile(path.join(os.tmpdir(), "analytics-after.png"), screenshots[1]);
        }
        assert.ok(screenshots[1].equals(screenshots[0]), `visible change: ${width}px ${route}`);
        ++comparisons;
      }
    }
    assert.deepEqual(errors, []);
    assert.deepEqual(await context.cookies(), []);
    console.log(`PASS: ${published.size} routes; ${comparisons} Chromium comparisons at 375/1280px; identical screenshots, one beacon request/page, no page errors or cookies (external beacon stubbed).`);
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
