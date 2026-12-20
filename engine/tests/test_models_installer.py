"""Model manifest, store lookup, verified downloads (local HTTP server only), safe zip extraction."""
from __future__ import annotations

import hashlib
import http.server
import io
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from manga_lens import installer
from manga_lens.errors import ConfigError, ModelNotFoundError
from manga_lens.models import ModelFile, ModelInfo, ModelStore, RuntimeInfo, default_roots, load_manifest


def model_info(payload: bytes, name="w.bin") -> ModelInfo:
    f = ModelFile(name, len(payload), hashlib.sha256(payload).hexdigest())
    return ModelInfo("m", "translator", "acme/widget", "a" * 40, "MIT", "test", (f,))


class TestManifest(unittest.TestCase):
    def test_manifest_is_complete_and_well_formed(self):
        m = load_manifest()
        self.assertTrue({"index-translate-2b", "hayai-ocr-v2.7", "koharu-layout-highres", "lama-manga"} <= set(m.models))
        for model in m.models.values():
            self.assertRegex(model.revision, r"^[0-9a-f]{40}$")
            self.assertTrue(model.files)
            for f in model.files:
                self.assertRegex(f.sha256, r"^[0-9a-f]{64}$")
                self.assertGreater(f.size, 0)
                self.assertTrue(model.url(f).startswith("https://huggingface.co/"))
                self.assertIn(model.revision, model.url(f))
        rt = m.runtimes["llama-cpp"]
        self.assertTrue(rt.url.startswith("https://github.com/ggml-org/llama.cpp/releases/download/b13525/"))

    def test_unknown_model_names_the_known_ones(self):
        with self.assertRaises(ConfigError) as ctx:
            load_manifest().model("nope")
        self.assertIn("lama-manga", str(ctx.exception))


class TestStore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.payload = b"weights" * 10
        self.model = model_info(self.payload)

    def place(self, root, data=None):
        folder = ModelStore.snapshot(root, self.model)
        folder.mkdir(parents=True)
        (folder / "w.bin").write_bytes(self.payload if data is None else data)
        return folder

    def test_finds_in_the_first_root_that_has_it(self):
        other = self.root / "other"
        folder = self.place(other)
        store = ModelStore([self.root / "empty", other])
        self.assertEqual(store.find(self.model), folder)
        self.assertEqual(store.file(self.model, "w.bin"), folder / "w.bin")

    def test_wrong_size_counts_as_missing(self):
        self.place(self.root, b"short")
        self.assertIsNone(ModelStore([self.root]).find(self.model))

    def test_missing_model_error_suggests_setup(self):
        with self.assertRaises(ModelNotFoundError) as ctx:
            ModelStore([self.root]).require(self.model)
        self.assertIn("manga-lens setup", str(ctx.exception))

    def test_other_revisions_are_never_used(self):
        folder = self.root / self.model.folder_name / "snapshots" / ("b" * 40)
        folder.mkdir(parents=True)
        (folder / "w.bin").write_bytes(self.payload)
        self.assertIsNone(ModelStore([self.root]).find(self.model))

    def test_lookup_order_env_then_home_then_koharu(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(
                os.environ, {"MANGA_LENS_MODELS": "/env/models", "MANGA_LENS_HOME": home, "LOCALAPPDATA": "/local"}), \
                mock.patch("sys.platform", "win32"):
            roots = default_roots()
        self.assertEqual(roots[0], Path("/env/models"))
        self.assertEqual(roots[1], Path(home) / "models")
        self.assertEqual(roots[2], Path("/local") / "Koharu" / "store" / "huggingface" / "models")


class Served:
    """A local HTTP server for the downloader (the installer insists on https, so tests inject an opener)."""

    def __init__(self, body: bytes):
        self.body = body

    def opener(self, req, timeout=0):
        return io.BytesIO(self.body)


class TestDownload(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.payload = os.urandom(3 * 1024 * 1024 + 17)
        self.sha = hashlib.sha256(self.payload).hexdigest()

    def leftovers(self):
        return [p.name for p in self.dir.iterdir() if p.name.startswith(".")]

    def test_good_download_installs_atomically(self):
        dest = self.dir / "sub" / "w.bin"
        seen = []
        installer.download_verified("https://x/w", dest, len(self.payload), self.sha,
                                    lambda n, d, s: seen.append(d), Served(self.payload).opener)
        self.assertEqual(dest.read_bytes(), self.payload)
        self.assertEqual(seen[-1], len(self.payload))
        self.assertEqual([p.name for p in dest.parent.iterdir()], ["w.bin"])

    def test_corrupt_content_is_rejected_and_nothing_is_left(self):
        dest = self.dir / "w.bin"
        bad = bytearray(self.payload)
        bad[100] ^= 1
        with self.assertRaises(installer.DownloadError) as ctx:
            installer.download_verified("https://x/w", dest, len(bad), self.sha, None, Served(bytes(bad)).opener)
        self.assertIn("sha256", str(ctx.exception))
        self.assertFalse(dest.exists())
        self.assertEqual(self.leftovers(), [])

    def test_wrong_size_too_short_or_too_long(self):
        for body in (self.payload[:-1], self.payload + b"x"):
            dest = self.dir / "w.bin"
            with self.assertRaises(installer.DownloadError):
                installer.download_verified("https://x/w", dest, len(self.payload), self.sha, None, Served(body).opener)
            self.assertFalse(dest.exists())
            self.assertEqual(self.leftovers(), [])

    def test_existing_file_survives_a_failed_download(self):
        dest = self.dir / "w.bin"
        dest.write_bytes(b"old")
        with self.assertRaises(installer.DownloadError):
            installer.download_verified("https://x/w", dest, 5, self.sha, None, Served(b"12345").opener)
        self.assertEqual(dest.read_bytes(), b"old")

    def test_refuses_plain_http_and_missing_checksums(self):
        with self.assertRaises(installer.DownloadError):
            installer.download_verified("http://x/w", self.dir / "a", 1, self.sha, None, Served(b"x").opener)
        with self.assertRaises(installer.DownloadError):
            installer.download_verified("https://x/w", self.dir / "a", 1, "", None, Served(b"x").opener)

    def test_network_errors_become_download_errors(self):
        import urllib.error

        def boom(req, timeout=0):
            raise urllib.error.URLError("unreachable")
        with self.assertRaises(installer.DownloadError):
            installer.download_verified("https://x/w", self.dir / "a", 1, self.sha, None, boom)

    def test_plan_skips_models_already_present(self):
        model = model_info(self.payload)
        manifest = mock.Mock()
        manifest.model.return_value = model
        store = ModelStore([self.dir])
        plan = installer.plan_models(manifest, store, ["m"])
        self.assertEqual([i[0] for i in plan.items], ["m/w.bin"])
        self.assertEqual(plan.total_bytes, len(self.payload))
        folder = ModelStore.snapshot(self.dir, model)
        folder.mkdir(parents=True)
        (folder / "w.bin").write_bytes(self.payload)
        self.assertEqual(installer.plan_models(manifest, store, ["m"]).items, [])

    def test_install_models_uses_the_planned_destinations(self):
        model = model_info(self.payload)
        manifest = mock.Mock()
        manifest.model.return_value = model
        plan = installer.plan_models(manifest, ModelStore([self.dir]), ["m"])
        installer.install_models(plan, None, Served(self.payload).opener)
        self.assertEqual(ModelStore([self.dir]).find(model) is not None, True)

    def test_real_http_server_round_trip_with_https_check_bypassed(self):
        payload = self.payload

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        import urllib.request
        url = f"http://127.0.0.1:{srv.server_address[1]}/w"
        with mock.patch.object(installer, "_require_https"):
            installer.download_verified(url, self.dir / "w.bin", len(payload), self.sha, None, urllib.request.urlopen)
        self.assertEqual((self.dir / "w.bin").read_bytes(), payload)


def make_zip(entries: dict[str, bytes], symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (0o120777 << 16)
            z.writestr(info, "target")
    return buf.getvalue()


class TestSafeExtract(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def extract(self, data: bytes):
        z = self.dir / "a.zip"
        z.write_bytes(data)
        return installer.safe_extract(z, self.dir / "out")

    def test_extracts_normal_archives(self):
        files = self.extract(make_zip({"llama-server.exe": b"MZ", "lib/a.dll": b"x"}))
        self.assertEqual(sorted(p.name for p in files), ["a.dll", "llama-server.exe"])
        self.assertEqual((self.dir / "out" / "lib" / "a.dll").read_bytes(), b"x")

    def test_rejects_path_traversal_and_absolute_paths(self):
        for name in ("../evil.txt", "a/../../evil.txt", "/abs.txt", "C:/win.txt", "\\back.txt"):
            with self.assertRaises(installer.DownloadError, msg=name):
                self.extract(make_zip({name: b"x"}))
            self.assertFalse((self.dir / "evil.txt").exists())

    def test_rejects_symlinks(self):
        with self.assertRaises(installer.DownloadError):
            self.extract(make_zip({"ok.txt": b"x"}, symlink="link"))

    def test_rejects_too_many_entries(self):
        with mock.patch.object(installer, "MAX_ZIP_FILES", 2):
            with self.assertRaises(installer.DownloadError):
                self.extract(make_zip({"a": b"1", "b": b"2", "c": b"3"}))


class TestRuntimeInstall(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        env = mock.patch.dict(os.environ, {"MANGA_LENS_HOME": self._tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.zip = make_zip({"build/llama-server.exe": b"MZ", "build/ggml.dll": b"x"})
        self.info = RuntimeInfo("llama-cpp", "d", "b1", "https://x/l.zip", len(self.zip),
                                hashlib.sha256(self.zip).hexdigest(), "llama-server.exe", "MIT")

    def test_installs_and_is_idempotent(self):
        exe = installer.install_runtime(self.info, opener=Served(self.zip).opener)
        self.assertTrue(exe.is_file())
        self.assertEqual(installer.install_runtime(self.info, opener=lambda *a, **k: 1 / 0), exe)
        self.assertEqual([p.name for p in exe.parents[2].iterdir()], ["llama-b1"])

    def test_an_unpinned_archive_is_always_refused(self):
        unpinned = RuntimeInfo(**{**self.info.__dict__, "sha256": ""})
        with self.assertRaises(installer.DownloadError) as ctx:
            installer.install_runtime(unpinned, opener=Served(self.zip).opener)
        self.assertIn("no pinned sha256", str(ctx.exception))

    def test_redirects_to_plain_http_are_refused(self):
        handler = installer._HttpsOnlyRedirects()
        with self.assertRaises(installer.DownloadError):
            handler.redirect_request(None, None, 302, "Found", {}, "http://example.invalid/file")

    def test_archive_without_the_executable_is_rejected_cleanly(self):
        data = make_zip({"readme.txt": b"x"})
        info = RuntimeInfo(**{**self.info.__dict__, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
        with self.assertRaises(installer.DownloadError):
            installer.install_runtime(info, opener=Served(data).opener)
        runtime = Path(self._tmp.name) / "runtime"
        self.assertEqual([p.name for p in runtime.iterdir()], [])


if __name__ == "__main__":
    unittest.main()
