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

    def test_path_resolution_keeps_paths_in_their_root(self):
        self.assertEqual(self.session.resolve_output("sub/report.csv"), self.output / "sub/report.csv")
        for relative in ("", ".", "../escape", "a/../../escape", r"a\..\escape", "C:escape",
                         r"\absolute", "file:stream", "/absolute", "folder/NUL.txt", "folder. /x"):
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                resolve_under(self.output, relative, must_exist=False)

    def test_symlink_outside_root_is_rejected(self):
        link = self.input / "link"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.output), str(link))
        else:
            link.symlink_to(self.output, target_is_directory=True)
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
