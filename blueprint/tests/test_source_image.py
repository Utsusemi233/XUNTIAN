import hashlib
from http.server import ThreadingHTTPServer
from functools import partial
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from xuntian.server import ResearchHandler


class SourceImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.image = self.root / 'saved.png'
        self.original = b'\x89PNG\r\n\x1a\nretained-test-image'
        self.image.write_bytes(self.original)
        self.bundle = self.root / 'bundle.json'
        self.source = dict(id='image', kind='chat_image', source_uri=self.image.as_uri(),
            locator={'sha256':hashlib.sha256(self.original).hexdigest()}, author_id='a',author_name='A',
            event_at='2026-11-05T10:00:00+08:00',published_at=None,
            acquired_at='2026-11-05T10:05:00+08:00',generated_at=None,
            text='A retained image',source_refs=[],coverage={})
        self.save_bundle()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(ResearchHandler, bundle_path=self.bundle))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def save_bundle(self):
        self.bundle.write_text(json.dumps({'sources':[self.source]}),encoding='utf-8')

    def get(self, route='source-image', **query):
        values={'id':'image','cutoff':'2026-11-05T10:06:00+08:00',**query}
        return urlopen(f'http://127.0.0.1:{self.server.server_port}/{route}?'+urlencode(values))

    def test_audio_route_serves_only_the_visible_clip(self):
        clip = self.root / 'clip.wav'
        audio = b'RIFF' + bytes(4) + b'WAVE'
        clip.write_bytes(audio)
        self.source.update(kind='video_audio_clip', source_uri=clip.as_uri(),
                           locator={'sha256':hashlib.sha256(audio).hexdigest()})
        self.save_bundle()
        with self.get('source-audio') as response:
            self.assertEqual(response.headers['Content-Type'], 'audio/wav')
            self.assertEqual(response.read(), audio)
        for route, cutoff in [('source-image','2026-11-05T10:06:00+08:00'),
                              ('source-audio','2026-11-05T10:04:00+08:00')]:
            with self.assertRaises(HTTPError) as error:
                self.get(route, cutoff=cutoff)
            error.exception.close()

    def test_actual_route_returns_original_bytes_only_after_acquisition(self):
        with self.get() as response:
            self.assertEqual(response.headers['Content-Type'],'image/png')
            self.assertEqual(response.read(),self.original)
        with self.assertRaises(HTTPError) as error:
            self.get(cutoff='2026-11-05T10:04:59+08:00')
        self.assertEqual(error.exception.code,400)
        self.assertIn(b'not visible',error.exception.read())
        error.exception.close()

    def test_changed_image_bytes_do_not_masquerade_as_frozen_source(self):
        self.image.write_bytes(b'changed')
        with self.assertRaises(HTTPError) as error:
            self.get()
        self.assertIn(b'do not match',error.exception.read())
        error.exception.close()

    def test_only_visible_local_image_ids_can_be_opened(self):
        with self.assertRaises(HTTPError) as error:
            self.get(id=str(self.image))
        error.exception.close()
        for uri in ('https://example.com/image.png',(self.root/'file.json').as_uri()):
            self.source['source_uri']=uri
            self.save_bundle()
            with self.assertRaises(HTTPError) as error:
                self.get()
            error.exception.close()


if __name__=='__main__':
    unittest.main()
