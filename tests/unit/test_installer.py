"""Offline regression tests. All settings and installations are fixtures."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import patch

from fiji_mcp.launch import java_home

REPO = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("configure_codex", REPO / "scripts/configure_codex.py")
config = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(config)


def touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


class JvmTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "space and 測試"
        self.library = self.root / "Library"
        self.jdk = self.library / "lib/jvm"
        touch(self.library / "bin/java.exe")  # Conda trampoline
        touch(self.jdk / "bin/java.exe")
        touch(self.jdk / "bin/server/jvm.dll")

    def test_direct_jdk_even_when_legacy_home_is_shim(self):
        for home in (self.root, self.library, self.jdk):
            with self.subTest(home=home), patch.dict(os.environ, FIJI_MCP_JAVA_HOME=str(home)):
                self.assertEqual(java_home(), self.jdk.resolve())

    def test_auto_jdk_and_java_home(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(sys, "prefix", str(self.root)):
            self.assertEqual(java_home(), self.jdk.resolve())
            os.environ["JAVA_HOME"] = str(self.library)
            self.assertEqual(java_home(), self.jdk.resolve())

    @unittest.skipUnless(os.name == "nt", "Windows runtime layout")
    def test_reject_trampoline_only(self):
        with patch.dict(os.environ, FIJI_MCP_JAVA_HOME=str(self.library)):
            (self.jdk / "bin/server/jvm.dll").unlink()
            with self.assertRaisesRegex(RuntimeError, "direct JVM"):
                java_home()


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.base / "config.toml"
        self.original = b'# other settings\r\n[mcp_servers.demo]\r\ncommand = "keep"\r\n'
        self.path.write_bytes(self.original)
        self.info = dict(install_root=str(self.base / "data"), conda_prefix=str(self.base / "env"),
                         conda_exe="conda.exe", python_exe="python.exe", fiji_home="Fiji.app",
                         java_home="Library", allow_custom_scripts=False)
        self.old = config.server_settings(self.info)
        self.new = config.server_settings(dict(self.info, java_home="Library/lib/jvm"))

    def test_update_exact_legacy_and_unregister_preserve_other_entries(self):
        config.change_config(self.path, self.old)
        config.change_config(self.path, self.new, self.old)
        saved = self.path.read_bytes()
        self.assertIn(b"Library/lib/jvm", saved)
        self.assertTrue(saved.startswith(self.original))
        config.change_config(self.path, self.new)
        self.assertEqual(self.path.read_bytes(), saved)
        config.change_config(self.path, None, self.new)
        self.assertEqual(tomllib.loads(self.path.read_text()), tomllib.loads(self.original.decode()))
        self.assertIn(self.original, [f.read_bytes() for f in self.base.glob("*.bak")])

    def test_manually_changed_entry_is_not_modified(self):
        config.change_config(self.path, self.new)
        changed = self.path.read_bytes().replace(b"60", b"77")
        self.path.write_bytes(changed)
        for new in (self.old, None):
            with self.assertRaises(ValueError):
                config.change_config(self.path, new, self.new)
            self.assertEqual(self.path.read_bytes(), changed)

    def test_malformed_toml_is_preserved(self):
        self.path.write_bytes(b"broken=[")
        with self.assertRaises(ValueError):
            config.change_config(self.path, self.new)
        self.assertEqual(self.path.read_bytes(), b"broken=[")

    def test_direct_launch_migrates_both_historical_registration_formats(self):
        with patch.dict(os.environ, SystemRoot=str(self.base / "Windows")):
            new = config.server_settings(dict(self.info, direct_stdio=True))
            old_local = config.server_settings(dict(self.info, anaconda_local=True))
        self.assertEqual(new["command"], str(self.base / "env" / "python.exe"))
        self.assertEqual(new["args"], ["-I", "-B", "-X", "utf8", "-m", "fiji_mcp.research"])
        self.assertEqual(new["env"]["FIJI_MCP_ALLOW_CUSTOM_SCRIPTS"], "false")
        self.assertEqual(old_local["env"]["TEMP"], str(self.base / "data/.cache/temp"))
        self.assertFalse({"TEMP", "TMP", "TMPDIR", "PYTHONPATH"} & new["env"].keys())
        self.assertEqual(tomllib.loads(config.render_table(new))["mcp_servers"][config.SERVER], new)
        for prior in (self.old, old_local):
            with self.subTest(command=prior["command"]):
                self.path.write_bytes(self.original)
                config.change_config(self.path, prior)
                config.change_config(self.path, new, prior)
                self.assertTrue(self.path.read_bytes().startswith(self.original))
                self.assertIn("Already", config.change_config(self.path, new))
                config.change_config(self.path, None, new)
                self.assertEqual(tomllib.loads(self.path.read_text()), tomllib.loads(self.original.decode()))

    def test_direct_launch_preserves_explicit_script_policy(self):
        with patch.dict(os.environ, SystemRoot=str(self.base / "Windows")):
            new = config.server_settings(dict(self.info, direct_stdio=True, allow_custom_scripts=True))
        self.assertEqual(new["env"]["FIJI_MCP_ALLOW_CUSTOM_SCRIPTS"], "true")

    def test_private_bootstrap_not_needed_at_runtime(self):
        s = config.server_settings(dict(self.info, private_manager=True))
        self.assertEqual(s["command"], self.info["python_exe"])
        self.assertEqual(s["args"], ["-I", "-m", "fiji_mcp.research"])
        self.assertEqual(s["env"]["FIJI_MCP_ALLOW_CUSTOM_SCRIPTS"], "false")
        self.assertEqual(tomllib.loads(config.render_table(s))["mcp_servers"][config.SERVER], s)


@unittest.skipUnless(os.name == "nt", "Windows setup")
class WindowsPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.tmp / "data"
        self.prefix = self.tmp / "parent with spaces" / "env"

    def run_plan(self, *args, success=True):
        cmd = [os.environ["COMSPEC"], "/d", "/c", "Install-FijiMCP.cmd", "-Plan",
               "-InstallRoot", str(self.root), "-CondaPrefix", str(self.prefix), *map(str, args)]
        result = subprocess.run(cmd, cwd=REPO, capture_output=True, timeout=40,
                                env=dict(os.environ, LOCALAPPDATA=str(self.tmp / "local")))
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout

    def test_private_download_plan_is_read_only(self):
        text = self.run_plan("-PrivateManager", "-DownloadFiji")
        version = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        self.assertIn(f"Fiji Research MCP {version} |".encode(), text)
        self.assertIn(b"micromamba.exe", text)
        self.assertIn(b"Register: True | Custom scripts: False", text)
        self.assertIn(b"Download Fiji", text)
        self.assertFalse(self.root.exists())
        self.assertFalse(self.prefix.exists())

    def test_local_source_and_custom_conda(self):
        fiji = self.tmp / "Local Fiji.app"
        touch(fiji / "jars/ij-1.jar")
        (fiji / "plugins").mkdir()
        conda = self.tmp / "tools/Scripts/conda.exe"
        touch(conda)
        text = self.run_plan("-FijiSource", fiji, "-CondaExe", conda, "-NoRegister")
        self.assertIn(b"Copy local Fiji", text)
        self.assertIn(b"Register: False", text)

    def test_allow_only_dedicated_named_conda_prefix(self):
        base = self.tmp / "Conda"
        conda = base / "Scripts/conda.exe"
        touch(conda)
        self.prefix = base / "envs/fiji_mcp_env"
        self.assertIn(b"Register: True", self.run_plan("-CondaExe", conda, "-DownloadFiji"))
        self.assertFalse(self.prefix.exists())
        for suffix in ("", "envs", "envs/base", "envs/other/nested", "Lib/package"):
            with self.subTest(suffix=suffix):
                self.prefix = base / suffix
                self.run_plan("-CondaExe", conda, "-DownloadFiji", success=False)

    def test_named_environment_with_only_a_prefix_pointer_is_not_owned(self):
        base = self.tmp / "Conda"
        conda = base / "Scripts/conda.exe"
        touch(conda)
        self.prefix = base / "envs/other"
        touch(self.prefix / "unrelated")
        self.root.mkdir()
        (self.root / ".install-prefix").write_text(str(self.prefix), encoding="utf8")
        self.run_plan("-CondaExe", conda, "-DownloadFiji", success=False)
        self.assertTrue((self.prefix / "unrelated").is_file())

    def test_environment_and_data_must_be_separate(self):
        self.prefix = self.root / "env"
        self.run_plan("-PrivateManager", success=False)
        self.assertFalse(self.root.exists())

    def test_no_takeover_of_unmanaged_environment(self):
        touch(self.prefix / "unrelated.dat")
        self.run_plan("-PrivateManager", success=False)
        self.assertTrue((self.prefix / "unrelated.dat").is_file())
        self.assertFalse(self.root.exists())

    def test_automatic_bootstrap_without_a_conda_install(self):
        fake = self.tmp / "plain-windows"
        system = Path(os.environ["SystemRoot"])
        env = dict(os.environ, USERPROFILE=str(fake), ProgramData=str(fake), LOCALAPPDATA=str(fake),
                   CONDA_EXE="", PATH=os.pathsep.join(map(str, (system/"System32", system))))
        cmd = [os.environ["COMSPEC"], "/d", "/c", "Install-FijiMCP.cmd", "-Plan",
               "-InstallRoot", str(self.root), "-DownloadFiji"]
        result = subprocess.run(cmd, cwd=REPO, capture_output=True, timeout=40, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b"micromamba.exe", result.stdout)
        self.assertIn(b"Fiji-MCP-Env", result.stdout)
        self.assertFalse(self.root.exists())

    def test_uninstall_plan_rejects_unpaired_folder(self):
        touch(self.root / "input/protect.tif")
        self.run_plan("-Uninstall", success=False)
        self.assertTrue((self.root / "input/protect.tif").is_file())
