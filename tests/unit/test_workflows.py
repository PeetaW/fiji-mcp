import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from zipfile import ZipFile

import numpy as np
from PIL import Image

from fiji_mcp.workflows import WorkflowStore


class FakeSession:
    allow_custom_scripts = False

    def __init__(self, tmp_path):
        self.output_root = tmp_path / "output"
        self.workspace = tmp_path / 'scratch'
        self.images = {}
        self.calls = []

    def resolve_output(self, relative_path):
        return self.output_root / relative_path

    def input_for_image(self, image_id):
        return self.images[image_id]

    def require_image(self, image_id):
        return SimpleNamespace(original_name=self.images[image_id].name)

    def validate_custom(self, confirmed, confirm_sensitive_operations, **params):
        if not self.allow_custom_scripts:
            raise ValueError("Custom execution requires FIJI_MCP_ALLOW_CUSTOM_SCRIPTS")
        if not confirmed:
            raise ValueError("Caller must set confirmed=true")
        if "File.delete" in params["code"] and not confirm_sensitive_operations:
            raise ValueError("Caller must set confirm_sensitive_operations=true")

    async def request(self, action, **params):
        if action == "status":
            return {"fiji_version": "test", "java_version": "test"}
        assert action == "run_ij_macro"
        self.calls.append(params)
        if params["args"].startswith("WB1|"):
            return {
                "value": (
                    "Lane,Sample,ReferenceLane,Target_over_IC,Fold_vs_reference,QC,Target_net,IC_net\n"
                    "1,L1,1,.5,1,,640,1280\n"
                )
            }
        return {"value": "ok"}


def create_inputs(tmp_path, session):
    for name, shade in (("target", 160), ("control", 120)):
        pixels = np.full((24, 36), 200, dtype=np.uint8)
        pixels[5:9, 4:8] = shade
        path = tmp_path / f"{name}.tif"
        Image.fromarray(pixels).save(path)
        session.images[name] = path
    return [{"sample": "Lane 1", "target": [4, 5, 4, 4], "target_background": [4, 12, 4, 4],
             "control": [4, 5, 4, 4], "control_background": [4, 12, 4, 4]}]


class WorkflowTests(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.tmp_path = Path(directory)

    async def test_approval_binding_outputs_and_replay(self):
        tmp_path = self.tmp_path
        session = FakeSession(tmp_path)
        pairs = create_inputs(tmp_path, session)
        store = WorkflowStore(session)
        approval = store.prepare_wb("target", "control", {"reference": "Lane 1"}, pairs)
        assert store.get_preview(approval["preview_id"], "target_overlay").is_file()
        with self.assertRaisesRegex(ValueError, "explicit confirmation"):
            store.submit([approval["job"]], False)
        job = {**approval["job"], "confirmed": True}
        with self.assertRaisesRegex(ValueError, "confirmation"):
            store.submit([{**job, "parameters": {"reference": 0}}], False)

        batch_id = store.submit([job], False)["batch_id"]
        await store.tasks[batch_id]
        manifest = store.status(batch_id)
        assert manifest["state"] == "succeeded", manifest
        entry = manifest["jobs"][0]
        assert entry["result"]["fiji_comparison"]["status"] == "matched"
        run_dir = session.output_root / manifest["output_directory"] / entry["run_dir"]
        assert (run_dir / "results.csv").is_file()
        with ZipFile(run_dir / "results.xlsx") as workbook:
            assert "xl/worksheets/sheet1.xml" in workbook.namelist()
        assert session.calls[0]["args"].endswith("|4,5,4,4,4,12|4,5,4,4,4,12")

        # A fresh MCP session has no imported image IDs. Replay uses the saved copies.
        restarted = WorkflowStore(FakeSession(tmp_path))
        replay_id = restarted.rerun(batch_id, False)["batch_id"]
        await restarted.tasks[replay_id]
        replay = restarted.status(replay_id)
        assert replay["state"] == "succeeded", replay
        assert replay["replay_of"] == batch_id

        (run_dir / entry["inputs"]["target"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "integrity"):
            restarted.rerun(batch_id, False)


    async def test_candidate_overlay_stays_in_scratch(self):
        session = FakeSession(self.tmp_path)
        create_inputs(self.tmp_path, session)
        store = WorkflowStore(session)
        prep = store.prepare_wb("target", "control", {"lane_count": 1}, None)
        overlay = store.get_preview(prep["preview_id"], "target_overlay")
        assert overlay.is_relative_to(session.workspace)
        assert overlay.read_bytes().startswith(b"\x89PNG")
        assert len(prep["candidates"]) == 1
        assert not session.output_root.exists()
        with self.assertRaisesRegex(ValueError, "Invalid"):
            store.get_preview("..", "target_overlay")

    async def test_custom_version_trust_and_batch_cancel(self):
        tmp_path = self.tmp_path
        session = FakeSession(tmp_path)
        create_inputs(tmp_path, session)
        store = WorkflowStore(session)
        source = 'return "first";'
        method = store.save_method("sample-method", "Sample method", source, "Initial version")
        with self.assertRaisesRegex(ValueError, "conflict"):
            store.save_method("sample-method", "Sample method", source, "Duplicate creation")
        store.save_method(
            "sample-method", "Sample method", 'return "second";', "Change text", previous_version=1,
        )
        assert store.get_method("sample-method")["version"] == 2
        assert store.get_method("sample-method", 1) == method
        job = {"method_id": "sample-method", "version": 1, "image_id": "target", "confirmed": True}
        with self.assertRaisesRegex(ValueError, "FIJI_MCP_ALLOW_CUSTOM_SCRIPTS"):
            store.submit([job], False)
        session.allow_custom_scripts = True
        with self.assertRaisesRegex(ValueError, "confirmed"):
            store.submit([{**job, "confirmed": False}], False)
        store.save_method("sample-method", "Sample method", "File.delete(path);",
                          "Add file deletion", previous_version=2)
        with self.assertRaisesRegex(ValueError, "confirm_sensitive_operations"):
            store.submit([{**job, "version": 3}], False)
        async with store.lock:
            first = store.submit([job], False)["batch_id"]
            cancelled = store.submit([job], False)["batch_id"]
            assert store.cancel(cancelled)["cancel_requested"]
            assert store.status(cancelled)["cancel_requested"]
            first_task, cancelled_task = store.tasks[first], store.tasks[cancelled]
        await asyncio.gather(first_task, cancelled_task)
        assert store.status(first)["state"] == "succeeded"
        with self.assertRaisesRegex(ValueError, "confirmed"):
            store.rerun(first, False)
        assert store.status(cancelled)["state"] == "cancelled"
        assert len(session.calls) == 1
        assert session.calls[0]["code"].endswith(source)
        assert "var fijiMcpTarget = " in session.calls[0]["code"]









