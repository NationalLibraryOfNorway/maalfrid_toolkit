import json
import os
import shutil
import signal
import subprocess
import sys
import uuid
from datetime import datetime

import yaml
from urllib.parse import urlsplit

import maalfrid_toolkit.config as c
from maalfrid_toolkit import render, sitemap

# create start timestamp
timestamp = datetime.now()
timestamp_string = datetime.strftime(timestamp, format='%Y%m%d_%H%M%S')

# create unique event id
instance_id = str(uuid.uuid4())

def create_folders(prefix):
    # check if output folder exists, if not, create it
    path_to_output_folder = os.path.join(c.output_dir, "warc", prefix)
    if not os.path.exists(path_to_output_folder):
        os.makedirs(path_to_output_folder)

    # check if log folder exists, if not, create it
    path_to_logs_folder = os.path.join(c.output_dir, "logs", prefix)
    if not os.path.exists(path_to_logs_folder):
        os.makedirs(path_to_logs_folder)

    # check if finished folder exists, if not, create it
    path_to_finished_folder = os.path.join(path_to_output_folder, 'finished')
    if not os.path.exists(path_to_finished_folder):
        os.makedirs(path_to_finished_folder)

    return path_to_output_folder, path_to_logs_folder, path_to_finished_folder

## WGET CRAWLER

def parse_configuration(crawljob_config_path):
    with open(crawljob_config_path, 'r') as file:
        crawljob_config = yaml.safe_load(file)
        return crawljob_config

def get_collection_name(prefix, domain_name):
    # WARC FILENAME ACCORDING TO IIPC RECCOMANDATION: prefix-timestamp-serial-crawlhost.warc.gz
    # SERIAL = instance_id
    domain_name = domain_name.replace('.', '_')[:30]
    collection_name = '%s-%s-%s-%s' % (prefix, timestamp_string, instance_id, domain_name)
    return collection_name

def config_value(path, name):
    """Returns the value of a setting in a wgetrc-style file (e.g. reject_regex), or None."""
    with open(path, encoding="utf-8") as f:
        for line in f:
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#") and key.strip().lower().replace("-", "_") == name:
                return value.strip()
    return None

def run_wget(crawljob_config):
    # first check if the crawljob is enabled
    if crawljob_config["enabled"] == False:
        print("Crawljob %s for %s is disabled, exiting." % (crawljob_config["jobid"], crawljob_config["domain"]))
        sys.exit(1)

    try:
        timeout_seconds = int(crawljob_config["timeout_seconds"])
    except:
        timeout_seconds = None

    prefix = c.prefix + "_wget"
    warc_filename = get_collection_name(prefix=prefix, domain_name=crawljob_config["domain"])

    path_to_output_folder, path_to_logs_folder, path_to_finished_folder = create_folders(prefix)

    if crawljob_config["span_hosts"] == True:
        span_hosts_clause = '-H'
    else:
        span_hosts_clause = ''

    if crawljob_config["ignore_robotstxt"] == True:
        robotstxt_clause = ['-e', 'robots=off']
    else:
        robotstxt_clause = []

    if crawljob_config["exclude_subdomains"] != [None]:
        exclude_subdomains_clause = '--exclude-domains=%s' % (','.join(crawljob_config["exclude_subdomains"]))
    else:
        exclude_subdomains_clause = ''

    if crawljob_config["exclude_paths"] != [None]:
        exclude_paths_clause = '--exclude-directories=%s' % (','.join(crawljob_config["exclude_paths"]))
    else:
        exclude_paths_clause = ''

    if crawljob_config["exclude_urls"] != [None]:
        # wget keeps a single reject pattern and the command line overrides wget_warc.conf,
        # so the global reject_regex from the config is merged with the job's own patterns
        global_regex = config_value(os.path.join(c.current_dir, 'crawljobs', 'wget_warc.conf'), 'reject_regex')
        exclude_urls_clause = '--reject-regex=%s' % ('|'.join(([global_regex] if global_regex else []) + crawljob_config["exclude_urls"]))
    else:
        exclude_urls_clause = ''

    path_to_crawljobs_folder = os.path.join(c.current_dir, "crawljobs")

    path_to_tempstore_folder = "%s/tempstore/%s" % (path_to_output_folder, warc_filename)

    # render proxy: never_render runs wget without a proxy; always_render renders every HTML page
    render_mode = crawljob_config.get("render_mode") or c.render_mode
    if render_mode not in render.RENDER_MODES:
        print("Crawljob %s for %s has an unknown render_mode '%s' (use one of %s), exiting." % (crawljob_config["jobid"], crawljob_config["domain"], render_mode, ', '.join(render.RENDER_MODES)))
        sys.exit(1)
    # the proxy checks certificates as wget would (check_certificate in wget_warc.conf, on by default)
    check_certificate = (config_value(os.path.join(path_to_crawljobs_folder, 'wget_warc.conf'), 'check_certificate') or 'on').lower() not in ('off', '0', 'no', 'false')
    proxy_proc, proxy_clause = None, []
    if render_mode == "always_render":
        try:
            proxy_proc, proxy_clause = render.start_for_wget('%s/%s.mitm.log' % (path_to_logs_folder, warc_filename), check_certificate)
        except (RuntimeError, OSError) as e:
            # no silent fallback to wget without rendering: log the failed start and stop
            print("domain %s: render proxy failed to start: %s" % (crawljob_config["domain"], e))
            event_fail_log = {"instance_id": instance_id, "crawler": "wget", "jobid": crawljob_config["jobid"], "domain": crawljob_config["domain"], "event": "end", "status_code": "render proxy failed", "render_mode": render_mode, "error": str(e), "timestamp": datetime.strftime(datetime.now(), format='%Y%m%d_%H%M%S')}
            with open('%s/%s.jsonl' % (path_to_logs_folder, warc_filename), 'a') as f:
                f.write(json.dumps(event_fail_log) + "\n")
            sys.exit(1)

    # use_sitemap: wget starts from a local hub page that links to the seed and to every sitemap URL. wget then treats
    # them as links found on one page: its rules apply to each, nothing is fetched twice, and their links are followed
    # as usual. The hub is one level above the seed (level + 1) and on another host (-H; when the job does not span
    # hosts, -D is narrowed to the seed's host after redirects). Its records in the WARC have 127.0.0.1 as target.
    # A sitemap that cannot be read never stops the crawl; the job then runs from the seed alone.
    seed, domain, level, hub, sitemap_count = crawljob_config["seed"], crawljob_config["domain"], crawljob_config["crawl_depth"], None, None
    if crawljob_config.get("use_sitemap"):
        try:
            user_agent = config_value(os.path.join(path_to_crawljobs_folder, 'wget_warc.conf'), 'user_agent') or 'Wget'
            final_seed, urls = sitemap.collect(seed, user_agent, check_certificate)
            with open('%s/%s.sitemap.txt' % (path_to_logs_folder, warc_filename), 'w', encoding='utf-8') as f:
                f.writelines(u + '\n' for u in urls)
            sitemap_count = len(urls)
            print("domain %s: %d sitemap URLs" % (crawljob_config["domain"], sitemap_count))
            if urls:
                hub, seed = sitemap.start_hub([final_seed] + urls)
                level = int(level) + 1
                if not span_hosts_clause:
                    span_hosts_clause, domain = '-H', urlsplit(final_seed).hostname
                if proxy_clause:
                    proxy_clause = proxy_clause + ['-e', 'no_proxy=127.0.0.1']
        except Exception as e:
            print("domain %s: sitemap failed, crawling from the seed only: %s" % (crawljob_config["domain"], e))

    # wget writes its own log to the logs folder (as the proxy does), next to the event log
    wget_log = '%s/%s.wget.log' % (path_to_logs_folder, warc_filename)

    # initiate wget using subprocess
    try:
        args = [c.wget_location, '--output-file=%s' % wget_log, '--config=%s/wget_warc.conf' % (path_to_crawljobs_folder), '--level=%s' % level, *([span_hosts_clause] if span_hosts_clause else []), *robotstxt_clause, '-P%s' % (path_to_tempstore_folder), '-D%s' % domain, *([exclude_subdomains_clause] if exclude_subdomains_clause else []), *([exclude_paths_clause] if exclude_paths_clause else []), *([exclude_urls_clause] if exclude_urls_clause else []), *proxy_clause, '--warc-file=%s/%s' % (path_to_output_folder, warc_filename), seed]

        # write log entry
        event_start_log = {"instance_id": instance_id, "crawler": "wget", "jobid": crawljob_config["jobid"], "domain": crawljob_config["domain"], "event": "start", "timestamp": timestamp_string, "render_mode": render_mode, "sitemap_urls": sitemap_count, "args": ' '.join(args)}
        with open('%s/%s.jsonl' % (path_to_logs_folder, warc_filename), 'a') as f:
            f.write(json.dumps(event_start_log) + "\n")

        print("Crawling", crawljob_config["domain"], "with ID:", instance_id)
        # stdout/stderr only hold what wget prints before its log file is open (e.g. config errors)
        p = subprocess.run(args, capture_output=True, timeout=timeout_seconds)

        if p.returncode == 0:
            print("domain %s: SUCCESS, log: %s" % (crawljob_config["domain"], wget_log))
        elif p.returncode <= 125:
            print("domain %s: FAIL, exit-code=%d, log: %s %s" % (crawljob_config["domain"], p.returncode, wget_log, p.stderr.decode('utf-8', 'replace').strip()))
    except subprocess.TimeoutExpired:
        print("timeout of", str(timeout_seconds), "expired on domain", crawljob_config["domain"])
        status_code = "-15"
    except SystemExit:
        # stopped from outside (SIGTERM/SIGHUP, e.g. by GNU parallel): subprocess.run has killed wget,
        # finally stops the proxy and its browser, logs the end and moves the WARC files as usual
        print("domain %s: terminated" % (crawljob_config["domain"]))
        status_code = "terminated"
    except:
        print("an unknown problem occured when downloading", crawljob_config["domain"])
    finally:
        render.stop_render_proxy(proxy_proc)
        sitemap.stop_hub(hub)
        timestamp_end = datetime.now()
        timestamp_end_string = datetime.strftime(timestamp_end, format='%Y%m%d_%H%M%S')

        # try to get statuscode
        if 'status_code' in locals():
            pass
        else:
            try:
                status_code = str(p.returncode)
            except:
                status_code = 'abnormal exit'

        event_end_log = {"instance_id": instance_id, "crawler": "wget", "jobid": crawljob_config["jobid"], "domain": crawljob_config["domain"], "event": "end", "status_code": status_code, "timestamp": timestamp_end_string}

        # write to log
        with open('%s/%s.jsonl' % (path_to_logs_folder, warc_filename), 'a') as f:
            f.write(json.dumps(event_end_log) + "\n")

        # find files
        print("domain %s: moving WARC/CDX files to finished folder" % (crawljob_config["domain"]))
        wget_files = os.listdir(path_to_output_folder)

        for wget_file in wget_files:
            path_to_wget_file = os.path.join(path_to_output_folder, wget_file)
            if wget_file.startswith(warc_filename):
                shutil.move(path_to_wget_file, path_to_finished_folder)

        # remove tempstore (this may take some time for large domains)
        try:
            print("domain %s: cleaning tempstore" % (crawljob_config["domain"]))
            shutil.rmtree(path_to_tempstore_folder)
        except FileNotFoundError:
            print("domain %s: could not remove tempstore folder %s (was never created?)" % (crawljob_config["domain"], path_to_tempstore_folder))

def stop_on_signal(signum, frame):
    # turn SIGTERM/SIGHUP into a normal exit, so cleanup in finally runs instead of leaving the proxy behind
    sys.exit(128 + signum)

def run():
    signal.signal(signal.SIGTERM, stop_on_signal)
    signal.signal(signal.SIGHUP, stop_on_signal)

    # take configuration from argument
    crawljob_config_path = sys.argv[1]

    # parse config
    crawljob_config = parse_configuration(crawljob_config_path)

    if crawljob_config:
        run_wget(crawljob_config)

if __name__ == '__main__':
    run()