"""Tests for the local Fiji research session boundary."""

import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fiji_mcp.research import (
    PNG_SIGNATURE,
    PROTOCOL_VERSION,
    SESSION_OWNER_FILE,
    STALE_SESSION_AGE,
    ResearchSession,
    resolve_under,
    scrub_stale_sessions,
    session_workspace,
    output_writable,
    _is_reparse,
)


class ResearchSessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.input = root / "input"
        self.output = root / "output"
        self.workspace = root / "scratch"
        for folder in (self.input, self.output, self.workspace):
            folder.mkdir()
        self.session = ResearchSession(self.input, self.output, self.workspace)

    def test_denied_session_creation_uses_host_temp_only(self):
        scratch = self.workspace / ".session-scratch"
        scratch.mkdir()
        temp = self.workspace / "temp"
        temp.mkdir()
        original = Path.mkdir
        attempts = []

        def restricted(path, *args, **kwargs):
            if path.parent == scratch:
                attempts.append(path)
                raise PermissionError("read-only mount")
            return original(path, *args, **kwargs)

        with patch.object(Path, "mkdir", restricted), patch.dict(os.environ, TEMP=str(temp)):
            session = ResearchSession(self.input, self.output, home=self.workspace)
            self.assertIsNone(session.temporary)
            path = session.workspace
            self.assertEqual(len(attempts), 1)
            self.assertEqual(session.temporary.storage, "temp")
            self.assertEqual(path.parent, temp)
            self.assertIs(session.workspace, path)
            self.assertTrue((path / SESSION_OWNER_FILE).is_file())
            self.assertEqual(session.output_root, self.output)
            session.temporary.cleanup()
            self.assertFalse(path.exists())

    def test_no_implicit_fallback_to_cwd_input_or_output(self):
        with patch.dict(os.environ, TEMP=str(self.input), TMP=str(self.output), TMPDIR="."):
            with patch("fiji_mcp.research._make_workspace", side_effect=PermissionError) as create:
                with self.assertRaisesRegex(PermissionError, "writable local TEMP"):
                    session_workspace(self.workspace, self.input, self.output)
                create.assert_called_once()

    def test_invalid_scratch_does_not_trigger_permission_fallback(self):
        (self.workspace / ".session-scratch").write_text("keep")
        with self.assertRaises(FileExistsError):
            session_workspace(self.workspace, self.input, self.output)

    def make_directory_link(self, link):
        if os.name != "nt":
            link.symlink_to(self.output, target_is_directory=True)
            return
        import _winapi
        try:
            _winapi.CreateJunction(str(self.output), str(link))
        except PermissionError as error:
            if error.winerror != 5:
                raise
            self.skipTest("The Windows host denies creation of test junctions (WinError 5)")

    @unittest.skipUnless(os.name == "nt", "Windows reparse point")
    def test_existing_windows_compatibility_link_is_outside_users(self):
        # Read metadata only. This also exercises real resolution on restricted hosts.
        users = Path(os.environ["SystemDrive"] + "\\") / "Users"
        link = users / "All Users"
        try:
            info = link.lstat()
        except FileNotFoundError:
            self.skipTest("No Windows All Users compatibility link")
        if not _is_reparse(info) or link.resolve().is_relative_to(users):
            self.skipTest("Windows uses a different profile layout")
        with self.assertRaisesRegex(ValueError, "stay inside"):
            resolve_under(users, link.name, must_exist=True)

    def test_reparse_guard_does_not_fall_back_to_temp(self):
        with patch("fiji_mcp.research._is_reparse", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "junction"):
                session_workspace(self.workspace, self.input, self.output)

    def test_session_rejects_junction_even_when_temp_is_available(self):
        link = self.workspace / ".session-scratch"
        self.make_directory_link(link)
        with self.assertRaisesRegex(RuntimeError, "junction"):
            session_workspace(self.workspace, self.input, self.output)

    def test_output_probe_preserves_results(self):
        keep = self.output / "results.csv"
        keep.write_bytes(b"unchanged")
        self.assertTrue(output_writable(self.output))
        self.assertEqual(list(self.output.iterdir()), [keep])
        self.assertEqual(keep.read_bytes(), b"unchanged")
        with patch.object(Path, "mkdir", side_effect=PermissionError):
            self.assertFalse(output_writable(self.output))

    async def test_read_only_output_refuses_import_before_opening_image(self):
        (self.input / "one.png").write_bytes(PNG_SIGNATURE)
        with patch("fiji_mcp.research.output_writable", return_value=False), \
                patch.object(self.session, "request", new=AsyncMock()) as request:
            with self.assertRaisesRegex(PermissionError, "FIJI_MCP_OUTPUT"):
                await self.session.import_image("one.png")
            request.assert_not_awaited()
            self.assertEqual(list(self.workspace.iterdir()), [])

    def test_path_resolution_keeps_paths_in_their_root(self):
        self.assertEqual(self.session.resolve_output("sub/report.csv"), self.output / "sub/report.csv")
        for relative in ("", ".", "../escape", "a/../../escape", r"a\..\escape", "C:escape",
                         r"\absolute", "file:stream", "/absolute", "folder/NUL.txt", "folder. /x"):
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                resolve_under(self.output, relative, must_exist=False)

    def test_symlink_outside_root_is_rejected(self):
        link = self.input / "link"
        self.make_directory_link(link)
        (self.output / "hidden.png").write_bytes(PNG_SIGNATURE)
        with self.assertRaises(ValueError):
            self.session.resolve_input("link/hidden.png")

    async def test_import_binds_session_identifier_to_copy(self):
        source = self.input / "image.png"
        source.write_bytes(PNG_SIGNATURE)
        with patch.object(self.session, "request", new=AsyncMock(return_value={"id": -2})) as request:
            result = await self.session.import_image("image.png")
        snapshot = self.session.input_for_image(result["image_id"])
        self.assertEqual(snapshot.parent, self.workspace)
        request.assert_awaited_once_with("open_image", path=str(snapshot))
        self.assertEqual(self.session.require_image(result["image_id"]).fiji_id, -2)
        source.write_bytes(b"changed")
        self.assertEqual(snapshot.read_bytes(), PNG_SIGNATURE)
        with self.assertRaises(ValueError):
            self.session.input_for_image("-2")

    async def test_import_rejects_invalid_file_and_cleans_failed_open(self):
        source = self.input / "renamed.png"
        source.write_bytes(b"macro text")
        with patch.object(self.session, "request", new=AsyncMock(side_effect=RuntimeError)) as request:
            with self.assertRaisesRegex(ValueError, "header"):
                await self.session.import_image("renamed.png")
            request.assert_not_awaited()
            source.write_bytes(PNG_SIGNATURE)
            with self.assertRaises(RuntimeError):
                await self.session.import_image("renamed.png")
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_thumbnail_requires_workspace_png(self):
        outside = self.output / "outside.png"
        outside.write_bytes(PNG_SIGNATURE)
        with self.assertRaisesRegex(RuntimeError, "outside"):
            self.session.read_thumbnail(str(outside))
        inside = self.workspace / "inside.png"
        inside.write_bytes(b"other document")
        with self.assertRaisesRegex(RuntimeError, "invalid"):
            self.session.read_thumbnail(str(inside))
        inside.write_bytes(PNG_SIGNATURE)
        self.assertEqual(self.session.read_thumbnail(str(inside)), PNG_SIGNATURE)

    def test_custom_execution_requires_environment_and_confirmation(self):
        self.session.allow_custom_scripts = False
        with self.assertRaisesRegex(ValueError, "FIJI_MCP_ALLOW_CUSTOM_SCRIPTS"):
            self.session.require_custom_scripts(True)
        self.session.allow_custom_scripts = True
        with self.assertRaisesRegex(ValueError, "explicit confirmation"):
            self.session.require_custom_scripts(False)
        self.session.require_custom_scripts(True)

    async def test_sensitive_custom_operations_require_separate_confirmation(self):
        self.session.allow_custom_scripts = True
        with patch.object(
            self.session, "request",
            new=AsyncMock(return_value={"execution_id": "execution-1", "status": "running"}),
        ) as request:
            with self.assertRaisesRegex(ValueError, "filesystem deletion"):
                await self.session.run_custom(
                    "run_ij_macro", True, False, code='File.delete("file.txt");',
                )
            request.assert_not_awaited()
            result = await self.session.run_custom(
                "run_ij_macro", True, True, code='File.delete("file.txt");',
            )
            self.assertEqual(result["sensitive_operation_hints"], ["filesystem deletion"])
            with self.assertRaisesRegex(ValueError, "Unknown custom execution"):
                await self.session.custom_execution("kill_execution", "another-execution")
            await self.session.custom_execution("wait_for_execution", "execution-1")
            request.assert_awaited_with(
                "wait_for_execution", execution_id="execution-1", soft_timeout_seconds=8,
            )

    def test_scratch_cleanup_only_removes_old_marked_inactive_owned_directory(self):
        cutoff = time.time() - STALE_SESSION_AGE - 10

        def mark(directory, pid):
            directory.mkdir()
            marker = directory / SESSION_OWNER_FILE
            marker.write_text(f"{PROTOCOL_VERSION}\n{pid}\n", encoding="ascii")
            for path in (marker, directory):
                os.utime(path, (cutoff, cutoff))

        inactive = self.workspace / "session-inactive"
        active = self.workspace / "session-livesafe"
        unrelated = self.workspace / "notes-unrelated"
        unmarked = self.workspace / "session-unmarked"
        mark(inactive, 50)
        mark(active, 51)
        mark(unrelated, 50)
        unmarked.mkdir()
        os.utime(unmarked, (cutoff, cutoff))

        with patch("fiji_mcp.research._owner_may_be_alive", side_effect=lambda pid: pid == 51):
            scrub_stale_sessions(self.workspace)

        self.assertFalse(inactive.exists())
        self.assertTrue(active.exists())
        self.assertTrue(unrelated.exists())
        self.assertTrue(unmarked.exists())

    async def test_token_only_sent_after_ready_marker(self):
        process = Mock()
        process.poll.return_value = None
        ready = self.workspace / ".bridge-ready"
        ready.write_text("an-old-version", encoding="ascii")
        with (
            patch("fiji_mcp.launch.start_fiji", return_value=process) as launch,
            patch("fiji_mcp.research.connect", new=AsyncMock()) as connect,
            patch.object(self.session, "_exchange", new=AsyncMock(
                return_value={"protocol_version": PROTOCOL_VERSION},
            )),
        ):
            with self.assertRaisesRegex(RuntimeError, "readiness marker"):
                await self.session.request("status")
            connect.assert_not_awaited()

            ready.write_text(PROTOCOL_VERSION, encoding="ascii")
            self.assertEqual(
                await self.session.request("status"),
                {"protocol_version": PROTOCOL_VERSION},
            )
            port, token, workspace = launch.call_args.args
            self.assertEqual(workspace, self.workspace)
            self.assertEqual(len(token), 43)
            self.assertEqual(connect.call_args.args, (f"ws://127.0.0.1:{port}",))
            self.assertEqual(connect.call_args.kwargs["additional_headers"], {
                "Authorization": f"Bearer {token}",
            })
