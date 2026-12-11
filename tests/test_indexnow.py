import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('notify_indexnow', Path(__file__).resolve().parents[1] / 'scripts/notify_indexnow.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class IndexNowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state = self.root / 'state.json'
        self.config = {'endpoint': 'https://searchadvisor.naver.com/indexnow', 'host': 'example.com',
                       'base_url': 'https://example.com/news/', 'key': 'abcdef0123456789',
                       'keyLocation': 'https://example.com/news/abcdef0123456789.txt'}
        self.write_site()

    def tearDown(self):
        self.temp.cleanup()

    def write_site(self, text='Article', rail='News rail', extra=''):
        (self.root / 'index.html').write_text('<title>Home</title><link rel="canonical" href="https://example.com/news/"><main>Home</main>')
        (self.root / 'article').mkdir(exist_ok=True)
        (self.root / 'article/index.html').write_text('<title>Article</title><link rel="canonical" href="https://example.com/news/article/"><main><article class="article-body">' + text + '</article><aside>' + rail + '</aside></main>')
        (self.root / 'sitemap.xml').write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/news/</loc></url><url><loc>https://example.com/news/article/</loc></url>' + extra + '</urlset>')

    def test_submit_once_then_only_changed_primary_content(self):
        with patch.object(m, 'submit', return_value=200) as send:
            self.assertEqual(m.notify(self.root, self.config, self.state)['submitted'], 2)
            self.assertEqual(m.notify(self.root, self.config, self.state)['submitted'], 0)
            self.write_site(rail='Different news every hour')
            self.assertEqual(m.notify(self.root, self.config, self.state)['submitted'], 0)
            self.write_site(text='Updated article')
            self.assertEqual(m.notify(self.root, self.config, self.state)['submitted'], 1)
            self.assertEqual(send.call_count, 2)

    def test_failed_request_does_not_advance_state(self):
        with patch.object(m, 'submit', side_effect=RuntimeError('HTTP 429')):
            with self.assertRaises(RuntimeError):
                m.notify(self.root, self.config, self.state)
        self.assertFalse(self.state.exists())

    def test_noindex_and_duplicate_canonical_are_excluded(self):
        (self.root / 'article/index.html').write_text('<meta name="robots" content="noindex"><main>Hidden</main>')
        self.assertEqual(len(m.collect_site(self.root, self.config)), 1)
        (self.root / 'article/index.html').write_text('<link rel="canonical" href="https://example.com/news/"><main>Alias</main>')
        self.assertEqual(len(m.collect_site(self.root, self.config)), 1)

    def test_other_site_or_out_of_scope_urls_are_refused(self):
        for url in ['https://elsewhere.com/news/', 'https://example.com/other/', 'https://example.com/news/%2e%2e/private.html']:
            self.write_site(extra='<url><loc>' + url + '</loc></url>')
            with self.assertRaises(ValueError):
                m.collect_site(self.root, self.config)

    def test_dry_run_and_pending_acceptance(self):
        with patch.object(m, 'submit', return_value=202) as send:
            self.assertEqual(m.notify(self.root, self.config, self.state, True)['submitted'], 0)
            self.assertFalse(self.state.exists())
            send.assert_not_called()
            receipt = m.notify(self.root, self.config, self.state)
            self.assertEqual(receipt['http_statuses'], [202])
            self.assertIsNone(receipt['indexed'])

    def test_key_must_cover_site_path(self):
        bad = dict(self.config, keyLocation='https://example.com/news/keys/key.txt')
        with self.assertRaises(ValueError):
            m.validate_config(bad)


if __name__ == '__main__':
    unittest.main()
