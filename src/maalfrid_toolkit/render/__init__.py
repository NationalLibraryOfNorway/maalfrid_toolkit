"""Rendering of JavaScript-dependent pages for wget crawls.

A crawl job with render_mode always_render runs wget through a local mitmproxy
(mitmdump) with the addon in addon.py. For each HTML page, the proxy fetches the page as usual, loads that copy
into headless Chromium without asking the server again, lets the scripts run, and hands wget the rendered page
instead; wget follows its links and writes the WARC as before. never_render runs wget without a proxy.

This module runs in the crawl process: it starts and stops the proxy and gives wget its proxy settings.
addon.py runs inside mitmdump, in a process of its own, and is the only part that needs mitmproxy and Playwright.
"""
import os
import socket
import subprocess
import time

import maalfrid_toolkit.config as c

RENDER_MODES = ("never_render", "always_render")
ADDON = os.path.join(os.path.dirname(__file__), "addon.py")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def render_proxy_args(port, log_path, check_certificate):
    """mitmdump's command line: the render addon on 127.0.0.1:port, logging its decisions next to log_path."""
    render_log = log_path.replace('.mitm.log', '.render.jsonl')
    args = [c.mitmdump_location, '-s', ADDON,
            '--listen-host', '127.0.0.1', '--listen-port', str(port),
            '--set', 'flow_detail=0', '--set', 'stream_large_bodies=5m',
            '--set', f'render_log={render_log}']
    if not check_certificate:
        # as wget with check_certificate = off: the proxy and its browser accept invalid certificates too
        args += ['--set', 'ssl_insecure=true', '--set', 'render_ignore_https_errors=true']
    return args


def wait_for_proxy(proc, port, log_path, offset, wait_seconds):
    """True once mitmdump logs that it listens on port, False if it exits first.
    The proxy's own log line is checked, not the port: a connection test could reach another job's proxy."""
    ready = f"listening at 127.0.0.1:{port}"
    deadline = time.time() + wait_seconds
    while time.time() < deadline and proc.poll() is None:
        with open(log_path, encoding='utf-8', errors='replace') as f:
            f.seek(offset)
            if ready in f.read():
                return True
        time.sleep(0.5)
    if proc.poll() is not None:
        return False
    proc.terminate()  # still starting after wait_seconds: a real problem, not a port clash
    raise RuntimeError(f"render proxy did not start within {wait_seconds} s, see {log_path}")


def start_render_proxy(log_path, check_certificate=True, wait_seconds=30, attempts=3):
    """Starts a render proxy on a free local port; returns the process and the port.
    Another job can take the port between free_port() and mitmdump binding it, so a proxy that exits
    at once is started again on a new port, up to `attempts` times."""
    for attempt in range(1, attempts + 1):
        port = free_port()
        with open(log_path, 'a') as log:  # the proxy keeps its own handle
            offset = log.tell()
            # unbuffered, so lines reach the log at once and are kept if the proxy is killed
            proc = subprocess.Popen(render_proxy_args(port, log_path, check_certificate),
                                    stdout=log, stderr=subprocess.STDOUT, env={**os.environ, 'PYTHONUNBUFFERED': '1'})
        if wait_for_proxy(proc, port, log_path, offset, wait_seconds):
            return proc, port
        print(f"render proxy on port {port} exited with code {proc.returncode} (attempt {attempt} of {attempts})")
    raise RuntimeError(f"render proxy exited with code {proc.returncode} {attempts} times, see {log_path}")


def stop_render_proxy(proc):
    """Stops the proxy and, with it, its browser; does nothing if there is no proxy or it has already exited."""
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()


def wget_proxy_args(port):
    """wget options that send all requests through the proxy on port and trust its CA for HTTPS."""
    proxy_url = 'http://127.0.0.1:%d' % port
    return ['-e', 'use_proxy=on', '-e', 'http_proxy=' + proxy_url, '-e', 'https_proxy=' + proxy_url,
            '--ca-certificate=' + c.mitmproxy_ca_cert]


def start_for_wget(log_path, check_certificate=True):
    """Starts a render proxy for one wget job; returns the proxy process and the options to add to wget."""
    proc, port = start_render_proxy(log_path, check_certificate)
    return proc, wget_proxy_args(port)
