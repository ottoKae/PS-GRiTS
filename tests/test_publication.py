import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('check_publication', Path(__file__).resolve().parents[1] / 'tooling/check_publication.py')
publication = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publication)


class PublicationTests(unittest.TestCase):
    def test_staged_snapshot_rejects_private_files_and_missing_links_without_secrets(self):
        secret = 'ghp_' + 'x' * 30
        files = {
            'README.md': b'[example](config/example) [missing](missing.md)',
            'config/example/README.md': b'Synthetic public example',
            'config/local/private.geojson': b'{"type":"FeatureCollection","features":[]}',
            '.env': ('TOKEN=' + secret).encode(),
        }
        findings = publication.check_files(files)
        self.assertTrue(any(row.get('target') == 'missing.md' for row in findings))
        self.assertFalse(any(row.get('target') == 'config/example' for row in findings))
        self.assertTrue(any('credential' in row['reason'] for row in findings))
        self.assertTrue(any('spatial' in row['reason'] for row in findings))
        self.assertNotIn(secret, repr(findings))
        self.assertEqual(publication.check_files({'README.md': b'[example](config/example)',
                                                 'config/example/README.md': b'Synthetic'}), [])


if __name__ == '__main__':
    unittest.main()
