"""mitmproxy addon that hands wget the rendered version of every HTML page.

What happens to one request:
  1. wget asks the proxy for a URL, and the proxy fetches it from the server as usual.
  2. If the answer is an HTML page (GET, 200, text/html), the proxy opens it in headless Chromium, serving
     the copy it already has, so the server is asked only once.
  3. The page's scripts run; images, fonts and media are not loaded, and the page may not navigate away.
  4. The proxy waits until the network is quiet and scrolls down, so lazy-loaded sections appear too.
  5. The finished DOM replaces the original HTML, and wget follows its links and writes it to the WARC.
Anything else (PDFs, redirects, errors, pages too large to keep) passes through unchanged, and so does a page
whose rendering fails.

Loaded by mitmdump, in its own process; maalfrid_toolkit.render starts it for crawl jobs with
render_mode: always_render. By hand:
  mitmdump --set flow_detail=0 -s .../maalfrid_toolkit/render/addon.py --listen-port 8080 \\
      --set stream_large_bodies=5m [--set render_log=decisions.jsonl]

Options:
  render_log                  JSONL file with one line per HTML page: URL, decision, result and time
  render_timeout              seconds allowed for loading a page (default 30)
  render_ignore_https_errors  the browser's own requests (scripts, API calls) accept invalid certificates;
                              set together with mitmproxy's ssl_insecure when wget has check_certificate = off
"""
import json
import time
from datetime import datetime, timezone

from mitmproxy import ctx, http
from playwright.async_api import async_playwright

BLOCKED_TYPES = {"image", "media", "font"}  # not needed for text, and the slowest part of a page load
NETWORKIDLE_TIMEOUT_MS = 10_000  # most pages are quiet within a second or two; pages that poll use all of it
SCROLL_STEP_MS = 250
SCROLL_MAX_STEPS = 40            # at most 10 s of scrolling on very long pages
SETTLE_MS = 1000                 # for content triggered by the last scroll step
CONTEXT_RECYCLE_PAGES = 200      # a fresh browser context now and then drops cookies and storage piling up
BROWSER_RECYCLE_PAGES = 1000     # Chromium tends to grow when it runs for days, so it is restarted too

# Scrolls one viewport at a time, so lazy loaders fire for every section; re-reads the page height each
# step to follow content appended while scrolling, then returns to the top.
SCROLL_JS = """async ([stepMs, maxSteps]) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  for (let i = 0; i < maxSteps; i++) {
    window.scrollBy(0, window.innerHeight);
    await sleep(stepMs);
    if (window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2) break;
  }
  window.scrollTo(0, 0);
}"""


def is_html_page(flow):
    """True for an HTML page: a GET answered with status 200 and content type text/html."""
    req, resp = flow.request, flow.response
    return req.method == "GET" and resp.status_code == 200 and "text/html" in resp.headers.get("content-type", "").lower()


class Renderer:
    # mitmproxy runs its hooks in an asyncio event loop, and Playwright's async API runs in the same loop.
    # The synchronous API would block the proxy, and with it every other request, while a page renders.

    def load(self, loader):
        loader.add_option("render_timeout", int, 30, "Navigation timeout in seconds")
        loader.add_option("render_log", str, "", "JSONL file for per-page decisions (empty: off)")
        loader.add_option("render_ignore_https_errors", bool, False, "Browser accepts invalid certificates")
        self.log_file = None

    def configure(self, updated):
        if "render_log" in updated:
            if self.log_file:
                self.log_file.close()
            path = ctx.options.render_log
            self.log_file = open(path, "a", encoding="utf-8", buffering=1) if path else None

    async def running(self):
        # Playwright and Chromium start with the first page, not with the proxy.
        self.pw = self.browser = self.context = None
        self.user_agent = None
        self.rendered = 0

    async def done(self):
        if self.browser:
            await self.browser.close()
        if self.pw:
            await self.pw.stop()
        if self.log_file:
            self.log_file.close()

    def log_decision(self, url, decision, **fields):
        if self.log_file:
            row = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "url": url, "decision": decision, **fields}
            self.log_file.write(json.dumps(row, ensure_ascii=False) + "\n")

    async def response(self, flow: http.HTTPFlow):
        req, resp = flow.request, flow.response
        if not is_html_page(flow):
            return
        if resp.stream:
            # larger than stream_large_bodies: already passed on to wget and not kept, so it cannot be rendered
            self.log_decision(req.url, "pass", result="streamed, too large to render")
            return
        started = time.monotonic()
        try:
            dom = await self.render_page(req.url, resp.content, resp.headers.get("content-type"), req.headers.get("user-agent"))
        except Exception as e:
            ctx.log.warn(f"render failed, passing original through: {req.url}: {e}")
            self.log_decision(req.url, "render", result="failed: " + str(e).splitlines()[0][:200],
                              render_s=round(time.monotonic() - started, 1))
            return
        resp.content = dom.encode("utf-8")
        resp.headers["content-type"] = "text/html; charset=utf-8"
        resp.headers["X-Maalfrid-Rendered"] = "playwright"
        self.log_decision(req.url, "render", result="ok", render_s=round(time.monotonic() - started, 1),
                          rendered_bytes=len(resp.content))

    async def browser_context(self, user_agent):
        """A browser context for the next page: started on first use, recycled now and then,
        and new whenever wget's user agent changes, since the browser's own requests use it too."""
        if self.pw is None:
            self.pw = await async_playwright().start()
        if self.browser and self.rendered and self.rendered % BROWSER_RECYCLE_PAGES == 0:
            await self.browser.close()
            self.browser = None
        if self.browser is None or not self.browser.is_connected():
            if self.browser:
                ctx.log.warn("browser disconnected, relaunching")
            self.browser = await self.pw.chromium.launch()
            self.context = None
        recycle = self.rendered and self.rendered % CONTEXT_RECYCLE_PAGES == 0
        if self.context is None or recycle or user_agent != self.user_agent:
            if self.context:
                await self.context.close()
            self.user_agent = user_agent
            self.context = await self.browser.new_context(user_agent=user_agent,
                                                          ignore_https_errors=ctx.options.render_ignore_https_errors)
        self.rendered += 1
        return self.context

    async def render_page(self, url, body, content_type, user_agent):
        """Steps 2-4 above: the page's HTML after its scripts have run, as Chromium sees it."""
        page = await (await self.browser_context(user_agent)).new_page()
        served = False

        async def route(rt):
            nonlocal served
            r = rt.request
            if r.resource_type in BLOCKED_TYPES:
                await rt.abort()
            elif r.is_navigation_request() and r.frame == page.main_frame:
                if served:
                    await rt.abort()  # a script or redirect tries to leave the page: stay
                    return
                served = True         # the first navigation is the page itself: serve the proxy's copy
                await rt.fulfill(status=200, body=body, headers={"content-type": content_type})
            else:
                await rt.continue_()  # scripts, styles and API calls go to the server

        await page.route("**/*", route)
        try:
            await page.goto(url, wait_until="load", timeout=ctx.options.render_timeout * 1000)
            try:
                await page.wait_for_load_state("networkidle", timeout=NETWORKIDLE_TIMEOUT_MS)
            except Exception:
                pass  # a page that never goes quiet (polling, chat widgets) is rendered as it is
            await page.evaluate(SCROLL_JS, [SCROLL_STEP_MS, SCROLL_MAX_STEPS])
            await page.wait_for_timeout(SETTLE_MS)
            return await page.content()
        finally:
            await page.close()


addons = [Renderer()]
