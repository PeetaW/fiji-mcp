"""Exercise installer fallback and the two independent JavaScript error channels offline."""
import hashlib
import importlib.util
from io import BytesIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch


ROOT = Path(__file__).resolve().parents[2]


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup = load_module(ROOT / "scripts/ensure_javascript.py")
acceptance = load_module(ROOT / "tests/acceptance_research.py")


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Test Fiji.app"
        self.jars = self.home / "jars"
        self.jars.mkdir(parents=True)
        self.target = self.jars / setup.JAR
        self.download = self.enterContext(patch.object(setup, "urlopen", return_value=BytesIO(b"jar")))
        self.enterContext(patch.object(setup, "SHA256", hashlib.sha256(b"jar").hexdigest()))
        self.probe = self.enterContext(patch.object(setup, "probe", return_value=True))

    def test_existing_engine_needs_no_download(self):
        setup.ensure_engine(self.home)
        self.download.assert_not_called()
        self.assertEqual(list(self.jars.iterdir()), [])

    def test_verified_download_then_offline_reuse(self):
        self.probe.side_effect = [False, True, True]
        setup.ensure_engine(self.home)
        self.assertEqual(self.target.read_bytes(), b"jar")
        self.assertEqual(self.probe.call_args.args[1].suffix, ".part")
        setup.ensure_engine(self.home)
        self.download.assert_called_once_with(setup.URL, timeout=60)
        self.assertEqual(list(self.jars.iterdir()), [self.target])

    def test_mismatched_download_never_loaded(self):
        self.probe.return_value = False
        self.download.return_value = BytesIO(b"wrong")
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            setup.ensure_engine(self.home)
        self.probe.assert_called_once_with(self.home)
        self.assertEqual(list(self.jars.iterdir()), [])

    def test_existing_file_not_replaced_or_loaded_on_hash_mismatch(self):
        self.target.write_bytes(b"keep")
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            setup.ensure_engine(self.home)
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.probe.assert_not_called()
        self.download.assert_not_called()

    def test_broken_engine_and_interrupted_download_leave_no_partial_jar(self):
        self.probe.return_value = False
        with self.assertRaisesRegex(RuntimeError, "failed to load"):
            setup.ensure_engine(self.home)
        self.assertEqual(list(self.jars.iterdir()), [])
        self.download.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            setup.ensure_engine(self.home)
        self.assertEqual(list(self.jars.iterdir()), [])

    def test_jvm_failure_does_not_trigger_download(self):
        self.probe.side_effect = subprocess.CalledProcessError(1, "java")
        with self.assertRaises(subprocess.CalledProcessError):
            setup.ensure_engine(self.home)
        self.download.assert_not_called()


class LogTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_and_imagej_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / ".session-scratch/session-test/fiji-startup.log"
            log.parent.mkdir(parents=True)
            with patch.object(acceptance, "invoke", new_callable=AsyncMock) as invoke:
                invoke.return_value = {"lines": ["[fiji-mcp] WebSocket listening on 127.0.0.1:1234"]}
                log.write_text("", encoding="utf-8")
                await acceptance.check_javascript_logs(None, root)
                log.write_text("[ERROR] Cannot create plugin: "
                               "org.scijava.plugins.scripting.javascript.JavaScriptScriptLanguage", encoding="utf-8")
                with self.assertRaisesRegex(AssertionError, "JavaScript"):
                    await acceptance.check_javascript_logs(None, root)
                log.write_text("", encoding="utf-8")
                invoke.return_value = {"lines": ["Javascript engine not found"]}
                with self.assertRaisesRegex(AssertionError, "JavaScript"):
                    await acceptance.check_javascript_logs(None, root)
