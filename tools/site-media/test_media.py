import tempfile,unittest,hashlib
from pathlib import Path
from unittest.mock import patch
import media
class MediaTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.source=self.root/'src';self.source.mkdir()
        (self.source/'small.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        (self.source/'heavy.mp4').write_bytes(b'x'*(media.THRESHOLD+1))
        self.cache=self.root/'cache';self.cache.mkdir()
        (self.cache/'keep.txt').write_text('preserve')
        self.base={'assets':{},'origin':{'keep.txt':media.meta(self.cache/'keep.txt')}}
        self.mock=patch.object(media,'registry',return_value=self.base);self.mock.start()
    def tearDown(self):
        self.mock.stop();self.tmp.cleanup()
    def plan(self):
        return media.plan('labs/test',self.source,'original test','fixture')
    def test_threshold_and_preserve(self):
        p=self.plan()
        self.assertEqual(p['media']['media/small.svg']['hosting'],'github-pages')
        self.assertEqual(p['media']['media/heavy.mp4']['hosting'],'cloudflare-pages-static')
        out=self.root/'out'
        r=media.prepare(p,self.source,out,self.cache)
        self.assertEqual(r['new_files'],1)
        self.assertEqual((out/'origin/keep.txt').read_text(),'preserve')
        self.assertEqual(media.deploy(out)['status'],'DRY_RUN')
        (out/'origin/keep.txt').unlink()
        with self.assertRaises(ValueError):media.verify_stage(out)
    def test_dedup(self):
        m=media.meta(self.source/'heavy.mp4')
        self.base['origin']['old/hash/old.mp4']=m
        p=self.plan()
        self.assertEqual(p['new_origin_bytes'],0)
        self.assertTrue(p['media']['media/heavy.mp4']['url'].endswith('old/hash/old.mp4'))
    def test_permission_required(self):
        with self.assertRaises(ValueError):media.plan('labs/test',self.source,'original','')
    def test_source_mutation(self):
        p=self.plan();(self.source/'small.svg').write_text('changed')
        with self.assertRaises(ValueError):media.prepare(p,self.source,self.root/'out',self.cache)
    def test_oversize(self):
        with (self.source/'huge.mp4').open('wb') as f:f.truncate(media.MAX_FILE+1)
        with self.assertRaises(ValueError):self.plan()
    def test_symlink(self):
        (self.source/'bad.mp4').symlink_to(self.source/'heavy.mp4')
        with self.assertRaises(ValueError):self.plan()
    def test_conflict(self):
        p=self.plan();p['media']['media/heavy.mp4']['url']=media.ORIGIN+'keep.txt'
        with self.assertRaises(ValueError):media.prepare(p,self.source,self.root/'out',self.cache)
    def test_wrong_host(self):
        p=self.plan();p['media']['media/heavy.mp4']['url']='https://example.com/file.mp4'
        with self.assertRaises(ValueError):media.prepare(p,self.source,self.root/'out',self.cache)
    def test_path(self):
        with self.assertRaises(ValueError):media.safe_path('../bad.mp4')
if __name__=='__main__':unittest.main()
