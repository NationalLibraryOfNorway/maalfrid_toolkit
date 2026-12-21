"""Sitemap URLs for a crawl job, and the local hub page wget starts from when the job uses them.

wget queues URLs given on the command line or with --input-file without applying its rules, and starts a separate
crawl from each. Links on a page are different: wget checks each against -D, -X, --reject-regex, reject and
robots.txt, and fetches each URL once. So the sitemap URLs are served as links on one local page (the hub), which
wget crawls as its start page, together with a link to the seed."""
import gzip
import html
import http.server
import ssl
import threading
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urljoin


def fetch(url, user_agent, context, timeout=60):
    """Returns the body (gunzipped if needed) and the final URL after redirects."""
    request = urllib.request.Request(url, headers={'User-Agent': user_agent})
    with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
        data, final = response.read(), response.geturl()
    return (gzip.decompress(data) if data[:2] == b'\x1f\x8b' else data), final


def local_name(tag):
    return tag.rsplit('}', 1)[-1]


def page_urls(sitemaps, user_agent, context, log):
    """Yields the page URLs of the sitemaps, following sitemap indexes to any depth; a failing sitemap is skipped."""
    queue, seen = list(sitemaps), set()
    while queue:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            root = ET.fromstring(fetch(url, user_agent, context)[0])
        except Exception as e:
            log(f"sitemap: {url} skipped ({e})")
            continue
        # only <loc> directly under <url> or <sitemap>; image and video <loc>s sit deeper
        locs = [child.text.strip() for entry in root for child in entry if local_name(child.tag) == 'loc' and child.text]
        if local_name(root.tag) == 'sitemapindex':
            queue += locs
        else:
            yield from locs


def collect(seed, user_agent, check_certificate=True, log=print):
    """Returns the seed's URL after redirects and the page URLs of the site's sitemaps, without duplicates.
    The sitemaps are those named in robots.txt, or /sitemap.xml if robots.txt names none."""
    context = ssl.create_default_context()
    if not check_certificate:
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    final = seed if '://' in seed else 'http://' + seed  # a seed without scheme, as wget treats it
    try:
        final = fetch(final, user_agent, context)[1]
    except Exception as e:
        log(f"sitemap: seed not reached ({e})")
    try:
        lines = fetch(urljoin(final, '/robots.txt'), user_agent, context)[0].decode('utf-8', 'replace').splitlines()
        sitemaps = [line.split(':', 1)[1].strip() for line in lines if line.lower().startswith('sitemap:')]
    except Exception as e:
        log(f"sitemap: robots.txt not read ({e})")
        sitemaps = []
    sitemaps = sitemaps or [urljoin(final, '/sitemap.xml')]
    return final, list(dict.fromkeys(page_urls(sitemaps, user_agent, context, log)))


def start_hub(urls):
    """Serves a page linking to urls at http://127.0.0.1:<free port>/ from a background thread.
    Every other path answers 404 (wget asks for robots.txt). Returns the server (stop it with stop_hub()) and its URL."""
    body = ('<!DOCTYPE html>\n<html><body>\n'
            + ''.join(f'<a href="{html.escape(u, quote=True)}">{i}</a>\n' for i, u in enumerate(urls))
            + '</body></html>\n').encode('utf-8')

    class Hub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            page = body if self.path == '/' else b''
            self.send_response(200 if page else 404)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, 'http://127.0.0.1:%d/' % server.server_address[1]


def stop_hub(server):
    if server:
        server.shutdown()
        server.server_close()