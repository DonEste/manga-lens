"""Disk cache: format detection, corruption handling, eviction, restart behaviour."""
import hashlib
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from manga_lens.server.cache import DiskCache, is_valid_key


def key(n) -> str:
    return hashlib.sha256(str(n).encode()).hexdigest()


def webp(n, size=100) -> bytes:
    return b"RIFF" + b"\0\0\0\0" + b"WEBP" + str(n).encode().ljust(size, b"x")


TEXTS = [{"box": {"x": 1, "y": 2, "width": 3, "height": 4}, "source": "日本語", "target": "español"}]


class TestFormats(unittest.TestCase):
    def test_jpeg_and_png_are_saved_and_recognised(self):
        from manga_lens.server.cache import image_mime_type
        jpg = b"\xff\xd8\xff\xe0" + b"j" * 50
        png = b"\x89PNG\r\n\x1a\n" + b"p" * 50
        self.assertEqual(image_mime_type(webp(1)), "image/webp")
        self.assertEqual(image_mime_type(jpg), "image/jpeg")
        self.assertEqual(image_mime_type(png), "image/png")
        self.assertIsNone(image_mime_type(b"GIF89a" + b"x" * 30))
        with tempfile.TemporaryDirectory() as d:
            c = DiskCache(Path(d) / "c", 10**6)
            self.assertTrue(c.put(key(1), jpg, TEXTS))
            self.assertTrue(c.put(key(2), png, TEXTS))
            self.assertEqual(c.get(key(1)), (jpg, TEXTS))
            self.assertEqual(c.get(key(2)), (png, TEXTS))
            c2 = DiskCache(Path(d) / "c", 10**6)
            self.assertEqual(c2.get(key(1)), (jpg, TEXTS))


class TestCache(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "c"

    def test_save_and_get(self):
        c = DiskCache(self.dir, 10**6)
        self.assertIsNone(c.get(key(1)))
        self.assertTrue(c.put(key(1), webp(1), TEXTS))
        self.assertEqual(c.get(key(1)), (webp(1), TEXTS))
        self.assertEqual(c.get_texts(key(1)), TEXTS)
        self.assertIsNone(c.get_texts(key(2)))

    def test_invalid_keys_are_rejected(self):
        c = DiskCache(self.dir, 10**6)
        for bad in ("../x", "a" * 63, "A" * 64, "", None, "a" * 64 + "/.."):
            self.assertFalse(is_valid_key(bad))
            with self.assertRaises(ValueError):
                c.get(bad)
            with self.assertRaises(ValueError):
                c.put(bad, b"x", [])

    def test_writes_are_atomic_and_leave_no_temporary_files(self):
        c = DiskCache(self.dir, 10**6)
        for i in range(5):
            c.put(key(i), webp(i), TEXTS)
        names = [p.name for p in self.dir.iterdir()]
        self.assertFalse([n for n in names if n.startswith(".tmp")])
        self.assertEqual(len(names), 10)

    def test_corrupt_json_is_a_miss(self):
        c = DiskCache(self.dir, 10**6)
        c.put(key(1), webp(1), TEXTS)
        (self.dir / f"{key(1)}.json").write_bytes(b"{not json")
        self.assertIsNone(c.get(key(1)))
        self.assertNotIn(key(1), c)
        self.assertEqual(c.total_size, 0)
        self.assertEqual(list(self.dir.iterdir()), [])
        self.assertTrue(c.put(key(1), webp(1), TEXTS))
        self.assertIsNotNone(c.get(key(1)))

    def test_truncated_or_altered_webp_is_a_miss(self):
        c = DiskCache(self.dir, 10**6)
        c.put(key(1), webp(1), TEXTS)
        c.put(key(2), webp(2), TEXTS)
        c.put(key(3), webp(3), TEXTS)
        path = self.dir / f"{key(1)}.webp"
        path.write_bytes(path.read_bytes()[:-10])
        path = self.dir / f"{key(2)}.webp"
        data = bytearray(path.read_bytes())
        data[-1] ^= 0xFF
        path.write_bytes(bytes(data))
        (self.dir / f"{key(3)}.webp").unlink()
        for i in (1, 2, 3):
            self.assertIsNone(c.get(key(i)), i)
        self.assertEqual(len(c), 0)

    def test_json_with_the_wrong_structure_is_a_miss(self):
        c = DiskCache(self.dir, 10**6)
        c.put(key(1), webp(1), TEXTS)
        (self.dir / f"{key(1)}.json").write_text(json.dumps({"v": 1, "texts": "no"}))
        self.assertIsNone(c.get_texts(key(1)))

    def test_the_least_recently_used_entry_is_evicted(self):
        size = len(webp(0)) + len(json.dumps({"v": 1, "size": 100, "crc": 1234567890, "texts": TEXTS},
                                            ensure_ascii=False).encode()) + 8
        c = DiskCache(self.dir, size * 3)
        for i in range(3):
            self.assertTrue(c.put(key(i), webp(i), TEXTS))
        self.assertEqual(len(c), 3)
        c.get(key(0))
        c.put(key(3), webp(3), TEXTS)
        self.assertNotIn(key(1), c)
        for i in (0, 2, 3):
            self.assertIn(key(i), c)
        self.assertLessEqual(c.total_size, c.limit)
        self.assertFalse((self.dir / f"{key(1)}.webp").exists())
        self.assertFalse((self.dir / f"{key(1)}.json").exists())

    def test_an_entry_larger_than_the_limit_is_not_stored(self):
        c = DiskCache(self.dir, 50)
        self.assertFalse(c.put(key(1), webp(1, 500), TEXTS))
        self.assertEqual(len(c), 0)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_overwriting_does_not_double_count_the_size(self):
        c = DiskCache(self.dir, 10**6)
        c.put(key(1), webp(1), TEXTS)
        t = c.total_size
        c.put(key(1), webp(1), TEXTS)
        self.assertEqual(c.total_size, t)
        self.assertEqual(len(c), 1)

    def test_a_restart_keeps_the_entries_and_their_order(self):
        c = DiskCache(self.dir, 10**6)
        for i in range(3):
            c.put(key(i), webp(i), TEXTS)
            os.utime(self.dir / f"{key(i)}.json", (1000 + i, 1000 + i))
        total = c.total_size
        c2 = DiskCache(self.dir, 10**6)
        self.assertEqual(len(c2), 3)
        self.assertEqual(c2.total_size, total)
        self.assertEqual(c2.get(key(1)), (webp(1), TEXTS))

        c3 = DiskCache(self.dir, total * 2 // 3 + 1)
        self.assertNotIn(key(0), c3)
        self.assertIn(key(2), c3)

    def test_a_restart_removes_leftover_temporary_files(self):
        c = DiskCache(self.dir, 10**6)
        c.put(key(1), webp(1), TEXTS)
        (self.dir / ".tmp-abc").write_bytes(b"leftover")
        (self.dir / f"{key(2)}.webp").write_bytes(webp(2))
        (self.dir / f"{key(3)}.json").write_text("{}")
        (self.dir / "notes.txt").write_text("foreign")
        c2 = DiskCache(self.dir, 10**6)
        self.assertEqual(len(c2), 1)
        names = sorted(p.name for p in self.dir.iterdir())
        self.assertEqual(names, sorted([f"{key(1)}.webp", f"{key(1)}.json", "notes.txt"]))

    def test_a_disk_failure_does_not_raise(self):
        c = DiskCache(self.dir, 10**6)
        c.folder = self.dir / "missing" / "dir"
        self.assertFalse(c.put(key(1), webp(1), TEXTS))
        self.assertEqual(len(c), 0)

    def test_concurrent_writes(self):
        c = DiskCache(self.dir, 10**7)
        errors = []

        def work(k):
            try:
                for j in range(10):
                    c.put(key(k * 100 + j), webp(k * 100 + j), TEXTS)
                    c.get(key(k * 100 + j))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
        [h.start() for h in threads]
        [h.join() for h in threads]
        self.assertEqual(errors, [])
        self.assertEqual(len(c), 80)
        self.assertEqual(len(DiskCache(self.dir, 10**7)), 80)


if __name__ == "__main__":
    unittest.main()
