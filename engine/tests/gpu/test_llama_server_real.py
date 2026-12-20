"""The real llama-server and the real translation model: lifecycle, restart and orphan protection (Windows job object)."""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path

import manga_lens
from manga_lens.models import ModelStore, load_manifest
from manga_lens.runtime.llama_server import LlamaServer, find_llama_server
from manga_lens.translators.llama_json import LlamaJsonTranslator
from manga_lens.types import Context

from . import ENABLED

SRC = str(Path(manga_lens.__file__).resolve().parent.parent)


def _model() -> Path | None:
    manifest = load_manifest()
    model = manifest.model("index-translate-2b")
    store = ModelStore()
    return store.file(model, model.files[0].name) if store.find(model) else None


EXE, MODEL = find_llama_server(), _model()


def _llama_pids() -> set[int]:
    if os.name != "nt":
        out = subprocess.run(["pgrep", "-f", "llama-server"], capture_output=True, text=True).stdout
        return {int(x) for x in out.split()}
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return {int(line.split('","')[1]) for line in out.splitlines() if line.startswith('"llama-server')}


def _wait_gone(pid: int, seconds: float = 5.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if pid not in _llama_pids():
            return True
        time.sleep(0.25)
    return False


@unittest.skipUnless(ENABLED and EXE and MODEL, "needs --gpu, llama-server and the translation model")
class TestRealServer(unittest.TestCase):
    def setUp(self):
        self.before = _llama_pids()

    def test_real_translation_and_clean_close(self):
        with LlamaServer(MODEL, EXE) as server:
            pid = server.pid
            translator = LlamaJsonTranslator(server)
            texts = ["おはよう", "…", "ありがとう"]
            result = translator.translate(texts, Context())
            self.assertEqual(len(result), 3)
            self.assertEqual(result[1], "")
            self.assertTrue(result[0] and result[2])
            self.assertFalse(any(0x3040 <= ord(c) <= 0x30FF for c in result[0] + result[2]))
            self.assertEqual(result, LlamaJsonTranslator(server).translate(texts, Context()))
            self.assertIn(pid, _llama_pids())
        self.assertTrue(_wait_gone(pid))
        self.assertEqual(_llama_pids() - self.before, set())

    def test_restarts_after_being_killed(self):
        with LlamaServer(MODEL, EXE) as server:
            translator = LlamaJsonTranslator(server)
            old = server.pid
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/PID", str(old)], capture_output=True)
            else:
                os.kill(old, 9)
            time.sleep(0.5)
            result = translator.translate(["ありがとう"], Context())
            self.assertNotEqual(server.pid, old)
            self.assertEqual(server.restarts, 1)
            self.assertTrue(result[0])
        self.assertEqual(_llama_pids() - self.before, set())

    def _child(self, tail: str) -> str:
        return textwrap.dedent(f"""
            import sys, time
            sys.path.insert(0, {SRC!r})
            from manga_lens.runtime.llama_server import LlamaServer
            s = LlamaServer({str(MODEL)!r}, {str(EXE)!r}); s.start()
            print(s.pid, flush=True)
        """) + textwrap.dedent(tail)

    @unittest.skipUnless(os.name == "nt", "the job object is a Windows mechanism")
    def test_hard_exit_of_python_does_not_leave_an_orphan(self):
        proc = subprocess.run([sys.executable, "-I", "-c", self._child("import os; os._exit(1)")],
                              capture_output=True, text=True, timeout=180)
        pid = int(proc.stdout.split()[0])
        self.assertTrue(_wait_gone(pid), "llama-server was left orphaned")

    @unittest.skipUnless(os.name == "nt", "the job object is a Windows mechanism")
    def test_taskkill_of_python_does_not_leave_an_orphan(self):
        p = subprocess.Popen([sys.executable, "-I", "-c", self._child("time.sleep(600)")],
                             stdout=subprocess.PIPE, text=True)
        pid = int(p.stdout.readline())
        self.assertIn(pid, _llama_pids())
        subprocess.run(["taskkill", "/F", "/PID", str(p.pid)], capture_output=True)
        p.wait(10)
        p.stdout.close()
        self.assertTrue(_wait_gone(pid), "llama-server was left orphaned")


if __name__ == "__main__":
    unittest.main()
