import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import ki2media
import ki2netinstall
import ki2repo


@unittest.skipUnless(shutil.which('openssl'), 'requires OpenSSL')
class NetinstallTests(unittest.TestCase):
    def test_downloads_only_verified_profile_closure(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            private, public = directory / 'private.pem', directory / 'public.pem'
            ki2repo.run_openssl(['genpkey', '-algorithm', 'ED25519', '-out', str(private)])
            ki2repo.run_openssl(['pkey', '-in', str(private), '-pubout', '-out', str(public)])
            entries = []
            objects = {}
            repository = 'https://fixture.example/'
            for name, dependencies in [('linux', []), ('lib', []), ('desktop', ['lib']), ('unrelated', [])]:
                payload = name.encode()
                filename = name + '-1.ki2'
                objects[repository + 'packages/x86_64/' + filename] = payload
                entries.append(dict(name=name, file=filename, size=len(payload),
                                    sha256=hashlib.sha256(payload).hexdigest(), dependencies={'runtime': dependencies}))
            index = json.dumps(dict(arch='x86_64', packages=entries)).encode()
            index_url = repository + 'repo/index.x86_64.json'
            metadata_url = repository + 'repo/metadata.x86_64.json'
            objects[index_url] = index
            metadata = dict(arch='x86_64', channel=ki2netinstall.OFFICIAL_CHANNEL,
                            index=dict(size=len(index), sha256=hashlib.sha256(index).hexdigest()))
            objects[metadata_url] = json.dumps(ki2repo.sign_metadata_ed25519(metadata, private)).encode()
            catalog = dict(profiles=[dict(id='desktop-gnome', groups=['desktop-group'])],
                           groups=[dict(id='desktop-group', requires=[], services={},
                                        packages=dict(mandatory=['linux', 'desktop'], default=[]))])
            requests = []

            def get(url):
                requests.append(url)
                return io.BytesIO(objects[url])

            arguments = dict(get=get, repository=repository, key=public, channel=metadata['channel'],
                             kernel_digest=entries[0]['sha256'], profile='desktop-gnome', roots=[],
                             catalog=catalog, capacity=1024)
            chosen, origin = ki2netinstall.stage(directory / 'verified', **arguments)
            self.assertEqual(chosen, ['linux', 'lib', 'desktop'])
            self.assertEqual(origin['repository_index_sha256'], metadata['index']['sha256'])
            self.assertEqual([url.rsplit('/', 1)[-1] for url in requests[2:]],
                             ['linux-1.ki2', 'lib-1.ki2', 'desktop-1.ki2'])
            def interrupted_get(url):
                if url.endswith('/lib-1.ki2'):
                    raise ConnectionResetError('connection lost during staging')
                return get(url)

            requests.clear()
            with self.assertRaisesRegex(ConnectionResetError, 'connection lost'):
                ki2netinstall.stage(directory / 'interrupted', **dict(arguments, get=interrupted_get))
            self.assertNotIn(repository + 'packages/x86_64/desktop-1.ki2', requests)
            requests.clear()
            with self.assertRaisesRegex(ki2media.MediaError, 'kernel differs'):
                ki2netinstall.stage(directory / 'wrong-kernel', **dict(arguments, kernel_digest='0' * 64))
            self.assertEqual(requests, [metadata_url, index_url])
            with self.assertRaisesRegex(ki2media.MediaError, 'temporary space'):
                ki2netinstall.stage(directory / 'too-small', **dict(arguments, capacity=1))
            objects[repository + 'packages/x86_64/lib-1.ki2'] = b'BAD'
            with self.assertRaisesRegex(ki2media.MediaError, 'integrity mismatch'):
                ki2netinstall.stage(directory / 'tampered', **arguments)
            objects[index_url] += b' '
            with self.assertRaisesRegex(ki2media.MediaError, 'repository index'):
                ki2netinstall.stage(directory / 'tampered-index', **arguments)
