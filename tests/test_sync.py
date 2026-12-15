import importlib.util,json,tempfile,unittest,io,os
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('sync_wp',Path(__file__).resolve().parents[1]/'scripts/sync_wp.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class SyncTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.oldroot,self.oldstate=m.ROOT,m.STATE;m.ROOT=self.root;m.STATE=self.root/'_data/sync_state.json';(self.root/'_posts').mkdir()
  self.snapshot=json.loads((Path(__file__).resolve().parents[2]/'wp-snapshot.json').read_text()) if (Path(__file__).resolve().parents[2]/'wp-snapshot.json').exists() else None
  self.posts=[{'ID':3,'title':'테스트 &amp; 글','slug':'test','date':'2026-11-25T10:00:00+09:00','modified':'2026-11-25T10:00:00+09:00','URL':'https://proimmunesystem.wordpress.com/2026/11/25/test/','content':'<p>본문</p><img src="https://proimmunesystem.wordpress.com/wp-content/uploads/test.jpg?w=30" srcset="a 1w, b 2w"><a href="https://proimmunesystem.wordpress.com/a/">링크</a>','excerpt':'<p>요약</p>','categories':{'면역세포':{'slug':'immune-cells'}},'tags':{},'featured_image':''}]
 def tearDown(self):m.ROOT=self.oldroot;m.STATE=self.oldstate;self.temp.cleanup()
 def test_idempotence_and_preserve_unknown(self):
  (self.root/'_posts'/'manual.html').write_text('manual')
  m.sync(self.posts,True);before={p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()};m.sync(self.posts,True);self.assertEqual(before,{p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
  self.assertIn('manual', (self.root/'_posts'/'manual.html').read_text())
  text=(self.root/'_posts'/'2026-11-25-test.html').read_text();self.assertIn('https://proimmunesystem.wordpress.com/wp-content/uploads/test.jpg',text);self.assertNotIn('srcset=',text);self.assertIn('{{ site.baseurl }}{% raw %}/a/',text)
 def test_delete_only_mirrored_and_empty_fails_closed(self):
  m.sync(self.posts,True)
  with self.assertRaises(ValueError):m.sync([],True)
  self.assertTrue((self.root/'_posts'/'2026-11-25-test.html').exists())
  m.sync([],True,allow_empty=True);self.assertFalse((self.root/'_posts'/'2026-11-25-test.html').exists())
  second=dict(self.posts[0],ID=4,slug='next',URL='https://proimmunesystem.wordpress.com/2026/11/25/next/')
  m.sync([second],True);self.assertFalse((self.root/'_posts'/'2026-11-25-test.html').exists())
 def test_duplicate_archives_excluded_from_sitemap(self):
  post=dict(self.posts[0],categories={'면역세포':{'slug':'면역세포'}})
  m.sync([post],True)
  alias=(self.root/'category'/'면역세포'/'index.html').read_text()
  canonical=(self.root/'category'/'immune-cells'/'index.html').read_text()
  latest=(self.root/'latest-news'/'index.html').read_text()
  all_news=(self.root/'all-news'/'index.html').read_text()
  self.assertIn('sitemap: false',alias)
  self.assertNotIn('sitemap: false',canonical)
  self.assertIn('sitemap: false',latest)
  self.assertNotIn('sitemap: false',all_news)
 def test_bad_pagination_never_returns_posts(self):
  with patch.object(m,'fetch',return_value=b'{"found":2,"posts":[]}'):
   with self.assertRaises(ValueError):m.get_posts()
 def test_editorial_dates_survive_sync_without_changing_urls_or_source(self):
  overrides=self.root/'_data/publication_dates.json';overrides.parent.mkdir()
  overrides.write_text(json.dumps({'3':'2026-12-10T09:00:00+09:00'}))
  m.sync(self.posts,True)
  path=self.root/'_posts/2026-11-25-test.html';text=path.read_text()
  self.assertIn('date: "2026-12-10T09:00:00+09:00"',text)
  self.assertIn('last_modified_at: "2026-12-10T09:00:00+09:00"',text)
  self.assertIn('permalink: "/2026/11/25/test/"',text)
  self.assertEqual(self.posts[0]['date'],'2026-11-25T10:00:00+09:00')
  m.sync(self.posts,True);self.assertEqual(path.read_text(),text)
  fresh=dict(self.posts[0],modified='2026-12-11T11:00:00+09:00')
  m.sync([fresh],True)
  self.assertIn('last_modified_at: "2026-12-11T11:00:00+09:00"',path.read_text())
 def test_invalid_editorial_date_fails_before_writing_posts(self):
  overrides=self.root/'_data/publication_dates.json';overrides.parent.mkdir()
  overrides.write_text(json.dumps({'3':'not-a-date'}))
  with self.assertRaises(ValueError):m.sync(self.posts,True)
  self.assertEqual(list((self.root/'_posts').iterdir()),[])
 def test_pagination_flags_and_titles_survive_another_sync(self):
  posts=[dict(self.posts[0],ID=i,slug=f'post-{i}',URL=f'https://proimmunesystem.wordpress.com/2026/11/25/post-{i}/') for i in range(1,26)]
  m.sync(posts,True);m.sync(posts,True)
  for rel,title in [('all-news/page/2/index.html','전체 기사 2페이지'),('category/immune-cells/page/2/index.html','면역세포 2페이지')]:
   text=(self.root/rel).read_text();self.assertIn('sitemap: false',text);self.assertIn(title,text)
 def test_static_images_and_proxy_urls_are_downloaded_locally(self):
  from PIL import Image
  buf=io.BytesIO();Image.new('RGB',(100,100),'white').save(buf,format='PNG')
  (self.root/'_data').mkdir();(self.root/'_data/static-media.json').write_text(json.dumps({'ad':'https://proimmunesystem.wordpress.com/wp-content/uploads/product.png'}))
  with patch.object(m,'fetch',return_value=buf.getvalue()) as download:
   m.sync([dict(self.posts[0],content="<img src='https://other.wordpress.com/wp-content/uploads/x.png' srcset='ignore 2x'>")],False)
   proxy=m.image_path('https://i0.wp.com/proimmunesystem.wordpress.com/wp-content/uploads/product.png?w=100',False)
   self.assertEqual(download.call_count,2)
  self.assertTrue((self.root/proxy.lstrip('/')).is_file())
  text=next((self.root/'_posts').glob('*.html')).read_text();self.assertNotIn('wordpress.com/wp-content',text);self.assertNotIn('srcset',text)
  self.assertIn('/assets/images/',(self.root/'_data/static_images.json').read_text())
 def test_large_images_keep_transparency_and_do_not_redownload(self):
  from PIL import Image
  path=self.root/'assets/images/product.png';path.parent.mkdir(parents=True)
  image=Image.frombytes('RGB',(768,512),os.urandom(768*512*3));image.putalpha(180);image.save(path)
  webp=m.optimize_image(path);self.assertEqual(webp.suffix,'.webp');self.assertLess(webp.stat().st_size,1_000_000);self.assertFalse(path.exists())
  with Image.open(webp) as image:self.assertIn('A',image.getbands())
 def test_editorial_additions_and_author_survive_source_refresh(self):
  (self.root/'_editorial').mkdir();(self.root/'_data').mkdir()
  (self.root/'_editorial/3.html').write_text('<h2>추가 근거</h2><p>출처를 확인한 설명</p>')
  (self.root/'_data/editorial_updates.json').write_text(json.dumps({'3':{'modified':'2026-12-15T12:00:00+09:00'}}))
  for content in ['<p>원문</p>','<p>원문 수정</p>']:
   m.sync([dict(self.posts[0],content=content)],True)
   text=next((self.root/'_posts').glob('*.html')).read_text();self.assertIn('출처를 확인한 설명',text);self.assertIn('면역뉴스 편집부',text);self.assertIn('2026-12-15T12:00:00+09:00',text)
if __name__=='__main__':unittest.main()
