#!/usr/bin/env python3
"""Notify Naver after deployment; cache primary-content hashes to avoid repeat pings."""
import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical = None
        self.fields = []
        self.noindex = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'link' and 'canonical' in a.get('rel', '').split():
            self.canonical = a.get('href')
        if tag == 'meta':
            name = (a.get('name') or a.get('property') or '').lower()
            if name in ('description', 'robots', 'og:title', 'article:published_time', 'article:modified_time'):
                self.fields.append((name, a.get('content', '')))
            if name in ('robots', 'googlebot', 'yeti') and 'noindex' in a.get('content', '').lower():
                self.noindex = True


def fingerprint(document):
    meta = Metadata()
    meta.feed(document)
    # Common changing news/ad rails must not re-submit every article each hour.
    primary = re.search(r'<article\b[^>]*class="[^"]*\barticle-body\b[^"]*"[^>]*>(.*?)</article>', document, re.S)
    if primary is None:
        primary = re.search(r'<main\b[^>]*>(.*?)</main>', document, re.S)
    if primary is None:
        raise ValueError('Page has no primary article or main content')
    title = re.search(r'<title>(.*?)</title>', document, re.S)
    value = json.dumps([primary[1], title[1] if title else '', sorted(meta.fields)], ensure_ascii=False)
    return hashlib.sha256(value.encode()).hexdigest(), meta


def validate_config(config):
    base = urlsplit(config['base_url'])
    key_url = urlsplit(config['keyLocation'])
    if config['endpoint'] != 'https://searchadvisor.naver.com/indexnow':
        raise ValueError('Unexpected IndexNow endpoint')
    if base.scheme != 'https' or base.netloc != config['host'] or not base.path.endswith('/'):
        raise ValueError('Invalid base URL')
    if not re.fullmatch(r'[a-fA-F0-9-]{8,128}', config['key']):
        raise ValueError('Invalid IndexNow key')
    if key_url.scheme != 'https' or key_url.netloc != base.netloc or not key_url.path.startswith(base.path):
        raise ValueError('Key is outside this site')
    if key_url.path.rsplit('/', 1)[0] != base.path.rstrip('/'):
        raise ValueError('Key must cover the entire configured site path')


def collect_site(site_dir, config):
    root = Path(site_dir).resolve()
    base = urlsplit(config['base_url'])
    fingerprints = {}
    for node in ET.parse(root / 'sitemap.xml').iter('{http://www.sitemaps.org/schemas/sitemap/0.9}loc'):
        url = (node.text or '').strip()
        parsed = urlsplit(url)
        if parsed.scheme != base.scheme or parsed.netloc != base.netloc or not parsed.path.startswith(base.path):
            raise ValueError('Sitemap URL outside configured site: ' + url)
        if parsed.query or parsed.fragment:
            raise ValueError('Noncanonical sitemap URL: ' + url)
        target = (root / unquote(parsed.path[len(base.path):])).resolve()
        if not target.is_relative_to(root):
            raise ValueError('Path escapes build output')
        if target.is_dir():
            target = target / 'index.html'
        if target.suffix != '.html':
            continue
        digest, meta = fingerprint(target.read_text(encoding='utf-8'))
        if meta.noindex or (meta.canonical and meta.canonical != url):
            continue
        fingerprints[url] = digest
    if not fingerprints:
        raise ValueError('No canonical HTML pages found; refusing to submit an empty site')
    return fingerprints


def submit(config, urls):
    # Verify the deployed ownership file before any API request.
    with urllib.request.urlopen(config['keyLocation'], timeout=45) as response:
        if response.read().decode('utf-8').strip() != config['key']:
            raise ValueError('Deployed key file does not match')
    payload = {key: config[key] for key in ('host', 'key', 'keyLocation')}
    payload['urlList'] = urls
    req = urllib.request.Request(config['endpoint'], data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json; charset=utf-8'}, method='POST')
    with urllib.request.urlopen(req, timeout=60) as response:
        status = response.status
    if status not in (200, 202):
        raise RuntimeError('Unexpected IndexNow response: ' + str(status))
    return status


def notify(site_dir, config, state_path, dry_run=False):
    validate_config(config)
    current = collect_site(site_dir, config)
    state_path = Path(state_path)
    previous = json.loads(state_path.read_text()) if state_path.exists() else {'version': 1, 'fingerprints': {}}
    if previous.get('version') != 1 or not isinstance(previous.get('fingerprints'), dict):
        raise ValueError('Invalid IndexNow state')
    old = previous['fingerprints']
    if any(not isinstance(url, str) or not url.startswith(config['base_url']) or
           urlsplit(url).netloc != config['host'] or not isinstance(digest, str)
           for url, digest in old.items()):
        raise ValueError('Cached URLs are outside the configured site')
    changed = sorted(url for url, digest in current.items() if old.get(url) != digest)
    deleted = sorted(set(old) - set(current))
    urls = changed + deleted
    receipt = {'pages': len(current), 'changed': len(changed), 'deleted': len(deleted), 'submitted': 0,
               'http_statuses': [], 'indexed': None, 'urlList': urls, 'dry_run': dry_run}
    if dry_run or not urls:
        return receipt
    for offset in range(0, len(urls), 10000):
        batch = urls[offset:offset + 10000]
        receipt['http_statuses'].append(submit(config, batch))
        receipt['submitted'] += len(batch)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temp = state_path.with_suffix('.tmp')
    temp.write_text(json.dumps({'version': 1, 'fingerprints': current}, sort_keys=True) + '\n')
    temp.replace(state_path)
    return receipt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--site-dir', required=True)
    parser.add_argument('--state', default='.indexnow/state.json')
    parser.add_argument('--receipt', default='.indexnow/receipt.json')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    try:
        config = json.loads((ROOT / '_data/indexnow.json').read_text())
        result = notify(args.site_dir, config, args.state, args.dry_run)
        result['recorded_at'] = datetime.now(timezone.utc).isoformat()
        path = Path(args.receipt)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({k: v for k, v in result.items() if k != 'urlList'}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print('IndexNow notification failed: ' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
