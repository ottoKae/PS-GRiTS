import struct
import os
import unittest
from pathlib import Path

import google_crc32c
import numpy as np

from zarr.core.buffer.cpu import Buffer

from psgrits.b0_archive import (MAX_U64, ShardIndexCache, _check_store_path, materialize_jpeg,
                                pack_indexed_shard)


class B0ArchiveTest(unittest.TestCase):
    def test_standard_shard_index_and_original_payloads(self):
        chunks = {(0, 0, 0): b"first", (0, 1, 1): b"second"}
        packed = pack_indexed_shard(chunks, (1, 2, 2))
        index_bytes, checksum = packed[-68:-4], packed[-4:]
        self.assertEqual(checksum, struct.pack("<I", google_crc32c.value(index_bytes)))
        index = np.frombuffer(index_bytes, dtype="<u8").reshape(1, 2, 2, 2)
        self.assertEqual(tuple(index[0, 0, 0]), (0, 5))
        self.assertEqual(tuple(index[0, 1, 1]), (5, 6))
        self.assertEqual(tuple(index[0, 0, 1]), (MAX_U64, MAX_U64))
        self.assertEqual(packed[:11], b"firstsecond")

    def test_jpeg_tables_are_spliced_without_reencoding(self):
        tables = b"\xff\xd8tables\xff\xd9"
        abbreviated = b"\xff\xd8scan\xff\xd9"
        self.assertEqual(materialize_jpeg(tables, abbreviated), b"\xff\xd8tablesscan\xff\xd9")

    def test_index_cache_is_bounded(self):
        cache = ShardIndexCache(capacity_bytes=5)
        cache.retain(("root", "a", 3), Buffer.from_bytes(b"abc"))
        cache.retain(("root", "b", 3), Buffer.from_bytes(b"def"))
        stats = cache.snapshot()
        self.assertEqual(stats["entries"], 1)
        self.assertEqual(stats["resident_bytes"], 3)
        self.assertEqual(stats["evictions"], 1)

    @unittest.skipUnless(os.name == "nt", "Windows path guard")
    def test_deep_windows_store_is_rejected_before_write(self):
        with self.assertRaisesRegex(OSError, "too deep"):
            _check_store_path(Path("D:/") / ("x" * 220))


if __name__ == "__main__":
    unittest.main()
