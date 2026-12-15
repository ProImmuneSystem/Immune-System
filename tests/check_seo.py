#!/usr/bin/env python3
"""Validate the complete Jekyll output before Pages can deploy it."""
import argparse
from collections import defaultdict
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

BASE = 'https://proimmunesystem.github.io/Immune-System'

class Document(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.title = ''; self.in_title = False; self.in_json = False
        self.json_text = ''; self.schemas = []; self.robots = []; self.canonical = []
        self.images = []; self.ads = []; self.author_links = []; self.is_article = False
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'title': self.in_title = True
        if tag == 'meta' and a.get('name') == 'robots': self.robots.append(a.get('content', ''))
        if tag == 'link' and a.get('rel') == 'canonical': self.canonical.append(a.get('href'))
        if tag == 'img': self.images.append(a.get('src', ''))
        if tag == 'article' and 'article-body' in a.get('class', '').split(): self.is_article = True
        if tag == 'a' and 'author' in a.get('rel', '').split(): self.author_links.append(a.get('href'))
        if tag == 'a' and set(a.get('class', '').split()) & {'side-ad-link', 'rail-store-ad'}:
            self.ads.append(a)
        if tag == 'script' and a.get('type') == 'application/ld+json':
            self.in_json = True; self.json_text = ''

    def handle_endtag(self, tag):
        if tag == 'title': self.in_title = False
        if tag == 'script' and self.in_json:
            self.schemas.append(json.loads(self.json_text)); self.in_json = False

    def handle_data(self, data):
        if self.in_title: self.title += data
        if self.in_json: self.json_text += data

def schema_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values(): yield from schema_nodes(child)
    elif isinstance(value, list):
        for child in value: yield from schema_nodes(child)

def check(root):
    errors = []; titles = defaultdict(list); documents = {}; missing_images = set()
    remote_wp = trends = articles = authors = paginations = noindex = 0
    for path in sorted(root.rglob('*.html')):
        text = path.read_text(encoding='utf-8'); relative = path.relative_to(root).as_posix()
        remote_wp += len(re.findall(r'wordpress\.com/wp-content', text, re.I))
        trends += len(re.findall(r'trends\.google\.com', text, re.I))
        if '<head' not in text.lower(): continue  # Google ownership-token file is not a document.
        doc = Document(text); documents[relative] = doc
        titles[doc.title.strip()].append(relative)
        if not doc.title.strip(): errors.append('Missing title: ' + relative)
        if len(doc.canonical) != 1: errors.append('Expected one canonical: ' + relative)
        if '/page/' in '/' + relative:
            paginations += 1
            n = re.search(r'/page/(\d+)/', '/' + relative)[1]
            if 'noindex, follow' in doc.robots: noindex += 1
            else: errors.append('Pagination must be noindex, follow: ' + relative)
            if n + '페이지' not in doc.title: errors.append('Missing page number: ' + relative)
        for url in doc.images:
            if url.startswith('/Immune-System/'):
                image = root / unquote(url.split('?', 1)[0][len('/Immune-System/'):])
                if not image.is_file(): missing_images.add(str(image.relative_to(root)))
        if len(doc.ads) != 3: errors.append('Expected both product ads and store ad: ' + relative)
        for ad in doc.ads:
            if not {'sponsored', 'nofollow'} <= set(ad.get('rel', '').split()):
                errors.append('Ad rel missing: ' + relative)
        if doc.is_article:
            articles += 1
            valid = [n for schema in doc.schemas for n in schema_nodes(schema)
                     if n.get('@type') in ('Article', 'BlogPosting', 'NewsArticle')
                     and isinstance(n.get('author'), dict)
                     and n['author'].get('name') == '면역뉴스 편집부'
                     and n['author'].get('url') == BASE + '/about/editorial/']
            if valid and '/Immune-System/about/editorial/' in doc.author_links: authors += 1
            else: errors.append('Article author missing: ' + relative)
            expected = BASE + '/' + relative.removesuffix('index.html')
            if doc.canonical != [expected]: errors.append('Article canonical changed: ' + relative)
    duplicates = {k: v for k, v in titles.items() if len(v) > 1}
    urls = [n.text for n in ET.parse(root/'sitemap.xml').iter('{http://www.sitemaps.org/schemas/sitemap/0.9}loc')]
    sitemap_pages = [u for u in urls if '/page/' in u]
    for u in urls:
        if not u.startswith(BASE + '/') and u != BASE: errors.append('Wrong sitemap scope: ' + u)
        path = unquote(urlparse(u).path.removeprefix('/Immune-System/'))
        relative = path + 'index.html' if path.endswith('/') or not path else path
        if relative not in documents:
            errors.append('Non-content URL in sitemap: ' + u)
    oversized = [p.relative_to(root).as_posix() for p in (root/'assets/images').glob('*') if p.stat().st_size >= 1_000_000]
    if remote_wp: errors.append('WordPress uploads remain')
    if trends: errors.append('Google Trends remains')
    if sitemap_pages: errors.append('Pagination in sitemap')
    if duplicates: errors.append('Duplicate titles: ' + json.dumps(duplicates, ensure_ascii=False))
    if missing_images: errors.append('Missing local images: ' + ', '.join(sorted(missing_images)))
    if oversized: errors.append('Oversized images: ' + ', '.join(oversized))
    if articles == 0 or authors != articles: errors.append('Missing article authors')
    if not (root/'about/editorial/index.html').is_file(): errors.append('Author page missing')
    homepage = documents.get('index.html')
    websites = [n for schema in homepage.schemas for n in schema_nodes(schema) if n.get('@type') == 'WebSite'] if homepage else []
    if len(websites) != 1 or any(websites[0].get(k) != v for k, v in {
        'name': '면역뉴스', 'alternateName': 'Pro Immune System', 'url': BASE + '/'
    }.items()):
        errors.append('Homepage WebSite identity missing or duplicated')
    if '<meta property="og:site_name" content="면역뉴스"' not in (root/'index.html').read_text():
        errors.append('Homepage og:site_name changed')
    ownership = root/'googleafaaffe5655d124f.html'
    if not ownership.is_file() or ownership.read_text().strip() != 'google-site-verification: googleafaaffe5655d124f.html':
        errors.append('Google ownership file path or contents changed')
    result = dict(html_documents=len(documents), wordpress_upload_references=remote_wp,
                  google_trends_references=trends, sitemap_urls=len(urls),
                  sitemap_pagination_urls=len(sitemap_pages), pagination_pages=paginations,
                  pagination_noindex_follow=noindex, duplicate_titles=len(duplicates),
                  articles=articles, articles_with_author=authors,
                  missing_local_images=len(missing_images), images_at_least_1MB=len(oversized), errors=errors)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return not errors

if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--site-dir', type=Path, required=True)
    raise SystemExit(0 if check(parser.parse_args().site_dir) else 1)
