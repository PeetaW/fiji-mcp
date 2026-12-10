"""Versioned research workflows and serial, reproducible batch execution."""

import asyncio
import csv
import hashlib
import json
import math
import re
import shutil
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from platform import python_version
from pathlib import Path
from uuid import uuid4

from . import western

_WB = "western-blot"
_WB_MACRO = Path(__file__).with_name("data") / "wb_measure.ijm"
_IDENTIFIER = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _package_versions():
    versions = {}
    for name in ("fiji-mcp", "mcp", "numpy", "Pillow", "xlsxwriter"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            continue
    return versions


def _new_id():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid4().hex


def _json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _write_json(path, data):
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(_json(data) + "\n", encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _token(job):
    bound = {key: value for key, value in job.items() if key not in {"confirmation_token", "confirmed"}}
    return hashlib.sha256(_json(bound).encode()).hexdigest()


def _identifier(value):
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError("Method ID must use lowercase letters, digits, or hyphens")
    return value


def _export_workbook(output, rows):
    import xlsxwriter

    columns = list(dict.fromkeys(key for row in rows for key in row))
    with xlsxwriter.Workbook(
        str(output / "results.xlsx"),
        {"strings_to_formulas": False, "strings_to_urls": False},
    ) as book:
        sheet = book.add_worksheet("Results")
        sheet.write_row(0, 0, columns)
        for index, row in enumerate(rows, 1):
            values = [row.get(key) for key in columns]
            sheet.write_row(index, 0, [
                ";".join(value) if isinstance(value, list) else value
                for value in values
            ])


class WorkflowStore:
    def __init__(self, context):
        self.context = context
        self.root = context.resolve_output("workflows")
        self.lock = asyncio.Lock()
        self.tasks = {}

    def get_method(self, method_id, version=None):
        _identifier(method_id)
        if method_id == _WB:
            if version not in (None, 1):
                raise ValueError("Unknown Western blot method version")
            return {
                "method_id": _WB,
                "version": 1,
                "name": "Western blot target / loading control",
                "engine": "western-blot",
                "description": "Paired background-corrected signals and reference normalization",
                "change_note": "Initial method",
                "macro_sha256": _digest(_WB_MACRO) if _WB_MACRO.is_file() else None,
                "python_sha256": _digest(Path(western.__file__)),
            }
        folder = self.context.resolve_output(f"workflows/methods/{method_id}")
        if version is None:
            versions = [int(path.stem) for path in folder.glob("*.json") if path.stem.isdigit()]
            if not versions:
                raise ValueError(f"Unknown method {method_id}")
            version = max(versions)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise ValueError("Version must be a positive integer")
        path = self.context.resolve_output(f"workflows/methods/{method_id}/{version}.json")
        if not path.is_file():
            raise ValueError(f"Unknown method version {method_id} v{version}")
        return _read_json(path)

    def list_methods(self):
        methods = [self.get_method(_WB)]
        for folder in sorted((self.root / "methods").glob("*")):
            if folder.is_dir() and any(folder.glob("*.json")):
                method = self.get_method(folder.name)
                methods.append({key: value for key, value in method.items() if key != "script"})
        return methods

    def validate_method(self, method_id, name, script):
        _identifier(method_id)
        if method_id == _WB:
            raise ValueError("The built-in Western blot method is reserved")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Method name is required")
        if not isinstance(script, str) or not script.strip() or "\x00" in script:
            raise ValueError("Supply a non-empty ImageJ macro (IJM) script")
        return {"valid": True, "engine": "ijm", "syntax_checked": False,
                "requires_trusted_custom_scripts": True}

    def save_method(self, method_id, name, script, change_note, previous_version=None):
        self.validate_method(method_id, name, script)
        if not isinstance(change_note, str) or not change_note.strip():
            raise ValueError("Change note is required")
        folder = self.context.resolve_output(f"workflows/methods/{method_id}")
        versions = [int(path.stem) for path in folder.glob("*.json") if path.stem.isdigit()]
        latest = max(versions, default=0)
        expected = previous_version if previous_version is not None else 0
        if latest != expected:
            raise ValueError(f"Method version conflict (current version {latest})")
        method = {
            "method_id": method_id, "version": latest + 1, "name": name, "engine": "ijm",
            "script": script, "script_sha256": hashlib.sha256(script.encode()).hexdigest(),
            "change_note": change_note, "created_at": _now(),
        }
        folder.mkdir(parents=True, exist_ok=True)
        method_path = self.context.resolve_output(f"workflows/methods/{method_id}/{latest + 1}.json")
        try:
            with method_path.open("x", encoding="utf-8") as stream:
                stream.write(_json(method) + "\n")
        except FileExistsError:
            raise ValueError("Method version already exists") from None
        return method

    def _source(self, image_id):
        path = Path(self.context.input_for_image(image_id))
        image = self.context.require_image(image_id)
        return path, {
            "image_id": image_id, "sha256": _digest(path), "original_name": image.original_name,
        }

    def prepare_wb(self, image_id, control_image_id, parameters, pairs):
        parameters = parameters or {}
        target, target_meta = self._source(image_id)
        control, control_meta = self._source(control_image_id) if control_image_id else (None, None)
        preview_id = uuid4().hex
        preview = self.context.workspace / "workflow-previews" / preview_id
        result = western.analyze_western_blot(
            target, preview, pairs=pairs, control_path=control, **self._wb_parameters(parameters),
        )
        artifacts = {
            name: Path(path).name
            for name, path in result["paths"].items() if name.endswith("_overlay")
        }
        job = {
            "method_id": _WB, "version": 1, "image_id": image_id,
            "control_image_id": control_image_id, "parameters": parameters,
            "pairs": result["pairs"], "sources": {"target": target_meta, "control": control_meta},
            "method_signature": self.get_method(_WB),
        }
        token = _token(job)
        job["confirmation_token"] = token
        return {"job": job, "confirmation_token": token, "approval_required": True,
                "candidates": result["pairs"], "metadata": result.get("metadata", {}),
                "warnings": result.get("warnings", []),
                "preview_id": preview_id, "artifacts": artifacts,
                "preview_rows": result.get("rows", [])}

    def get_preview(self, preview_id, artifact):
        if not re.fullmatch(r"[0-9a-f]{32}", preview_id):
            raise ValueError("Invalid Western blot preview ID")
        if artifact not in {"target_overlay", "control_overlay", "paired_overlay"}:
            raise ValueError("Unknown workflow overlay")
        prefix = "candidate" if (self.context.workspace / "workflow-previews" /
                                  preview_id / f"candidate_{artifact}.png").is_file() else "western"
        filename = f"{prefix}_{artifact}.png"
        root = (self.context.workspace / "workflow-previews").resolve()
        image = (root / preview_id / filename).resolve()
        if (not root.is_relative_to(self.context.workspace.resolve()) or not image.is_relative_to(root)
                or not image.is_file()):
            raise ValueError("Workflow overlay is unavailable")
        return image

    @staticmethod
    def _wb_parameters(parameters):
        return {
            "lane_count": parameters.get("lane_count"),
            "polarity": parameters.get("polarity", "dark"),
            "control_polarity": parameters.get("control_polarity"),
            "reference": parameters.get("reference"),
        }

    def _pack(self, job, stored=None, saved_method=None):
        if not isinstance(job, dict):
            raise ValueError("Each job must be an object")
        if not isinstance(job.get("parameters", {}), dict):
            raise ValueError("Job parameters must be an object")
        method = self.get_method(job["method_id"], job.get("version"))
        if saved_method is not None and saved_method != method:
            raise ValueError("Stored method version has changed since the previous run")
        if method["engine"] == "ijm":
            self.context.validate_custom(
                job.get("confirmed") is True,
                job.get("confirm_sensitive_operations") is True,
                code=method["script"],
                args=_json(job.get("parameters", {})),
            )
        if stored is None:
            paths = {}
            sources = {}
            for role, field in (("target", "image_id"), ("control", "control_image_id")):
                if role == "target" or job.get(field):
                    paths[role], sources[role] = self._source(job[field])
                else:
                    sources[role] = None
        else:
            paths = stored
            sources = job["sources"]
            for role, path in paths.items():
                if _digest(path) != sources[role]["sha256"]:
                    raise ValueError(f"Stored {role} image failed integrity verification")
        normalized = {
            "method_id": method["method_id"], "version": method["version"],
            "image_id": job["image_id"], "control_image_id": job.get("control_image_id"),
            "parameters": job.get("parameters", {}), "sources": sources,
        }
        if method["engine"] == _WB:
            if job.get("confirmed") is not True:
                raise ValueError("Western blot ROIs require explicit confirmation (confirmed=true)")
            normalized["confirmed"] = True
            normalized["method_signature"] = method
            normalized["pairs"] = job["pairs"]
            token = job.get("confirmation_token")
            if not token or token != _token(normalized):
                raise ValueError("ROI confirmation does not match sources, ROIs, method, and parameters")
            normalized["confirmation_token"] = token
        else:
            normalized["confirmed"] = True
            normalized["confirm_sensitive_operations"] = job.get("confirm_sensitive_operations") is True
        return normalized, method, paths

    def _enqueue(self, packed, stop_on_error, replay_of=None):
        batch_id = _new_id()
        batch_dir = self.context.resolve_output(f"workflows/batches/{batch_id}")
        batch_dir.mkdir(parents=True)
        manifest = {
            "schema_version": 1, "batch_id": batch_id, "created_at": _now(),
            "state": "queued", "cancel_requested": False, "stop_on_error": stop_on_error,
            "replay_of": replay_of, "jobs": [],
            "runtime": {"python": python_version(), "packages": _package_versions()},
        }
        for number, (job, method, paths) in enumerate(packed, 1):
            run_dir = batch_dir / f"{number:03d}-{_new_id()}"
            run_dir.mkdir()
            snapshots = {}
            for role, source in paths.items():
                filename = f"{role}{source.suffix.lower()}"
                snapshot = run_dir / filename
                shutil.copyfile(source, snapshot)
                if _digest(snapshot) != job["sources"][role]["sha256"]:
                    raise ValueError(f"{role} image changed during snapshot")
                snapshots[role] = filename
            entry = {
                "run_dir": run_dir.name, "job": job, "method": method,
                "inputs": snapshots, "state": "queued", "created_at": _now(),
            }
            manifest["jobs"].append(entry)
            _write_json(run_dir / "manifest.json", entry)
        _write_json(batch_dir / "manifest.json", manifest)
        self.tasks[batch_id] = asyncio.create_task(self._process(batch_dir, manifest))
        return self.status(batch_id)

    def submit(self, jobs, stop_on_error):
        if not jobs:
            raise ValueError("At least one batch job is required")
        packed = [self._pack(job) for job in jobs]
        return self._enqueue(packed, stop_on_error)

    def _batch_dir(self, batch_id):
        if not re.fullmatch(r"\d{8}T\d{12}Z-[0-9a-f]{32}", batch_id):
            raise ValueError("Invalid batch ID")
        directory = self.context.resolve_output(f"workflows/batches/{batch_id}")
        if not (directory / "manifest.json").is_file():
            raise ValueError("Unknown batch ID")
        return directory

    def status(self, batch_id):
        directory = self._batch_dir(batch_id)
        manifest = _read_json(directory / "manifest.json")
        if manifest["state"] in {"queued", "running"} and batch_id not in self.tasks:
            manifest["state"] = "interrupted"
        if (directory / "cancel").exists():
            manifest["cancel_requested"] = True
        manifest["output_directory"] = directory.relative_to(self.context.output_root).as_posix()
        return manifest

    def cancel(self, batch_id):
        directory = self._batch_dir(batch_id)
        manifest = self.status(batch_id)
        if manifest["state"] in {"queued", "running"}:
            (directory / "cancel").touch()
            manifest["cancel_requested"] = True
        return manifest

    def rerun(self, batch_id, stop_on_error, confirmed=False, confirm_sensitive_operations=False):
        directory = self._batch_dir(batch_id)
        previous = self.status(batch_id)
        packed = []
        for entry in previous["jobs"]:
            paths = {
                role: (directory / entry["run_dir"] / filename).resolve(strict=True)
                for role, filename in entry["inputs"].items()
            }
            if any(not path.is_relative_to(directory) for path in paths.values()):
                raise ValueError("Stored input path must stay inside its original batch")
            job = dict(entry["job"])
            if entry["method"]["engine"] == "ijm":
                job["confirmed"] = confirmed
                job["confirm_sensitive_operations"] = confirm_sensitive_operations
            packed.append(self._pack(job, paths, saved_method=entry["method"]))
        return self._enqueue(packed, stop_on_error, replay_of=batch_id)

    async def close(self):
        tasks = list(self.tasks.values())
        for batch_id in list(self.tasks):
            self.cancel(batch_id)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _process(self, batch_dir, manifest):
        saved = batch_dir / "manifest.json"
        try:
            async with self.lock:
                manifest["state"] = "running"
                manifest["started_at"] = _now()
                _write_json(saved, manifest)
                if not (batch_dir / "cancel").exists():
                    try:
                        environment = await self.context.request("status")
                    except Exception as exc:
                        manifest["runtime"]["bridge_status_error"] = str(exc)
                    else:
                        manifest["runtime"].update({
                            key: environment[key]
                            for key in ("fiji_version", "java_version", "protocol_version")
                            if key in environment
                        })
                    _write_json(saved, manifest)
                failed = False
                for entry in manifest["jobs"]:
                    run_dir = batch_dir / entry["run_dir"]
                    entry["runtime"] = manifest["runtime"]
                    if (batch_dir / "cancel").exists():
                        manifest["cancel_requested"] = True
                        entry["state"] = "cancelled"
                    elif failed and manifest["stop_on_error"]:
                        entry["state"] = "skipped"
                    else:
                        entry["state"] = "running"
                        entry["started_at"] = _now()
                        _write_json(run_dir / "manifest.json", entry)
                        _write_json(saved, manifest)
                        try:
                            entry["result"] = await self._run(run_dir, entry)
                            entry["state"] = "succeeded"
                        except Exception as exc:
                            failed = True
                            entry["error"] = str(exc)
                            entry["state"] = "failed"
                    entry["finished_at"] = _now()
                    _write_json(run_dir / "manifest.json", entry)
                    _write_json(saved, manifest)
                manifest["cancel_requested"] = (batch_dir / "cancel").exists()
                if any(entry["state"] == "cancelled" for entry in manifest["jobs"]):
                    manifest["state"] = "cancelled"
                else:
                    manifest["state"] = "failed" if failed else "succeeded"
                manifest["finished_at"] = _now()
                _write_json(saved, manifest)
        finally:
            self.tasks.pop(manifest["batch_id"], None)

    async def _run(self, run_dir, entry):
        method, job = entry["method"], entry["job"]
        paths = {role: run_dir / filename for role, filename in entry["inputs"].items()}
        if method["engine"] == _WB:
            parameters = job["parameters"]
            result = await asyncio.to_thread(
                western.analyze_western_blot, paths["target"], run_dir / "western",
                control_path=(
                    paths.get("control") if job["image_id"] != job["control_image_id"] else None
                ), pairs=job["pairs"], **self._wb_parameters(parameters),
            )
            shutil.copyfile(result["paths"]["csv"], run_dir / "results.csv")
            await asyncio.to_thread(_export_workbook, run_dir, result["rows"])
            _write_json(run_dir / "western-result.json", result)
            comparison = await self._compare_with_fiji(run_dir, paths, result)
            _write_json(run_dir / "fiji-comparison.json", comparison)
            if comparison["status"] == "mismatch":
                raise ValueError("Fiji and Python Western blot values differ (see fiji-comparison.json)")
            return {"rows": len(result["rows"]), "metadata": result.get("metadata", {}),
                    "csv": "results.csv", "xlsx": "results.xlsx", "details": "western-result.json",
                    "fiji_comparison": comparison}
        macro = run_dir / "method.ijm"
        macro.write_text(method["script"], encoding="utf-8")
        arguments = {
            "inputs": {role: path.as_posix() for role, path in paths.items()},
            "output_directory": run_dir.as_posix(), "parameters": job["parameters"],
        }
        _write_json(run_dir / "macro-arguments.json", arguments)
        variables = {
            "fijiMcpTarget": arguments["inputs"]["target"],
            "fijiMcpControl": arguments["inputs"].get("control", ""),
            "fijiMcpOutput": arguments["output_directory"],
            "fijiMcpParameters": _json(arguments["parameters"]),
        }
        preamble = "\n".join(
            f"var {name} = {json.dumps(value, ensure_ascii=False)};"
            for name, value in variables.items()
        )
        executed = run_dir / "executed-method.ijm"
        executed.write_text(preamble + "\n" + method["script"], encoding="utf-8")
        result = await self._invoke_macro(executed, _json(arguments))
        _write_json(run_dir / "macro-result.json", result)
        self._require_macro_result(result)
        return {"script": "method.ijm", "executed_script": "executed-method.ijm",
                "arguments": "macro-arguments.json", "result": "macro-result.json"}

    async def _compare_with_fiji(self, run_dir, paths, result):
        target_title = "FijiMCP_Target_" + uuid4().hex
        control_title = "FijiMCP_Control_" + uuid4().hex
        control_path = paths.get("control", paths["target"])
        metadata = result["metadata"]
        pairs = result["pairs"]

        def enc_rois(band, background):
            return ";".join(
                ",".join(map(str, [*pair[band], *pair[background][:2]]))
                for pair in pairs
            )

        arguments = "|".join([
            "WB1", target_title, control_title,
            ",".join(f"L{index}" for index in range(1, len(pairs) + 1)),
            str(metadata["reference_lane"] or 0),
            metadata["target"]["display_polarity"],
            metadata["control"]["display_polarity"],
            enc_rois("target", "target_background"), enc_rois("control", "control_background"),
        ])
        opening = "\n".join([
            f'open({json.dumps(paths["target"].as_posix(), ensure_ascii=False)});',
            f'rename("{target_title}");',
            f'open({json.dumps(control_path.as_posix(), ensure_ascii=False)});',
            f'rename("{control_title}");',
        ])
        macro = run_dir / "wb_measure.ijm"
        macro.write_text(opening + "\n" + _WB_MACRO.read_text(encoding="utf-8-sig"), encoding="utf-8")
        # Store the exact macro payload and its argument for audit and replay.
        (run_dir / "fiji-macro-argument.txt").write_text(arguments, encoding="utf-8")
        try:
            response = await self._invoke_macro(macro, arguments)
        finally:
            await self.context.request(
                "run_ij_macro",
                code=(f'if (isOpen("{target_title}")) {{ selectWindow("{target_title}"); close(); }}\n'
                      f'if (isOpen("{control_title}")) {{ selectWindow("{control_title}"); close(); }}'),
                args="",
            )
        _write_json(run_dir / "fiji-response.json", response)
        self._require_macro_result(response)
        output = response.get("value")
        if not isinstance(output, str):
            raise ValueError("Fiji Western blot macro did not return CSV")
        (run_dir / "fiji-results.csv").write_text(output, encoding="utf-8")
        fiji_rows = list(csv.DictReader(output.splitlines()))
        if len(fiji_rows) != len(result["rows"]):
            raise ValueError("Fiji Western blot macro returned a different lane count")
        differences = []
        for fiji, expected in zip(fiji_rows, result["rows"], strict=True):
            for fiji_key, python_key in (
                ("Target_net", "target_net"), ("IC_net", "control_net"),
                ("Target_over_IC", "target_over_control"), ("Fold_vs_reference", "fold_vs_reference"),
            ):
                raw = fiji[fiji_key].strip()
                measured = None if raw in ("", "NA", "NaN", "nan") else float(raw)
                reference = expected[python_key]
                if measured is None or reference is None:
                    matches = measured is reference
                else:
                    matches = math.isclose(measured, reference, rel_tol=1e-6, abs_tol=1e-6)
                if not matches:
                    differences.append({
                        "lane": expected["lane"], "measurement": python_key,
                        "fiji": measured, "python": reference,
                    })
        return {"status": "mismatch" if differences else "matched",
                "differences": differences, "csv": "fiji-results.csv"}

    @staticmethod
    def _require_macro_result(response):
        error = response.get("error")
        if error:
            message = error.get("message", str(error)) if isinstance(error, dict) else str(error)
            raise ValueError(f"Fiji macro failed: {message}")
        if response.get("status") not in {None, "completed"}:
            raise ValueError("Fiji macro did not complete")

    async def _invoke_macro(self, path, argument):
        return await self.context.request(
            "run_ij_macro", code=path.read_text(encoding="utf-8"), args=argument,
            hard_timeout_seconds=150,
        )


def register_workflows(mcp, context):
    """Register tools backed by the server's imported-image registry."""
    from mcp.server.fastmcp import Image

    store = WorkflowStore(context)

    @mcp.tool()
    async def list_methods() -> list[dict]:
        """List built-in and latest custom research methods."""
        return store.list_methods()

    @mcp.tool()
    async def get_method(method_id: str, version: int | None = None) -> dict:
        """Retrieve an immutable version, including stored custom macro source."""
        return store.get_method(method_id, version)

    @mcp.tool()
    async def validate_method(method_id: str, name: str, script: str) -> dict:
        """Validate the metadata and script envelope without executing the script."""
        return store.validate_method(method_id, name, script)

    @mcp.tool()
    async def create_method(method_id: str, name: str, script: str, change_note: str) -> dict:
        """Record a trusted IJM method. Globals fijiMcpTarget, fijiMcpControl, fijiMcpOutput,
        and fijiMcpParameters supply snapshot paths, output directory and JSON parameters.
        """
        return store.save_method(method_id, name, script, change_note)

    @mcp.tool()
    async def version_method(
        method_id: str, previous_version: int, name: str, script: str, change_note: str,
    ) -> dict:
        """Create a new immutable version of a custom method."""
        return store.save_method(method_id, name, script, change_note, previous_version)

    @mcp.tool()
    async def prepare_wb(
        image_id: str, control_image_id: str | None = None, parameters: dict | None = None,
        pairs: list[dict] | None = None,
    ) -> dict:
        """Suggest or validate paired Western blot ROIs and return a job for user review."""
        return await asyncio.to_thread(store.prepare_wb, image_id, control_image_id, parameters, pairs)

    @mcp.tool()
    async def get_workflow_preview(preview_id: str, artifact: str) -> Image:
        """Return a proposed Western blot overlay from this session."""
        return Image(path=store.get_preview(preview_id, artifact), format="png")

    @mcp.tool()
    async def submit_batch(jobs: list[dict], stop_on_error: bool = False) -> dict:
        """Queue ordered jobs. Set job.confirmed=true after the user approves the supplied ROIs or script."""
        return store.submit(jobs, stop_on_error)

    @mcp.tool()
    async def get_batch_status(batch_id: str) -> dict:
        """Return durable status, results and output locations for a batch."""
        return store.status(batch_id)

    @mcp.tool()
    async def cancel_batch(batch_id: str) -> dict:
        """Cancel pending work at the next job boundary."""
        return store.cancel(batch_id)

    @mcp.tool()
    async def rerun_workflow(
        batch_id: str, stop_on_error: bool = False, confirmed: bool = False,
        confirm_sensitive_operations: bool = False,
    ) -> dict:
        """Replay original snapshots, method versions and approved ROIs. Custom scripts require renewed consent."""
        return store.rerun(batch_id, stop_on_error, confirmed, confirm_sensitive_operations)

    return store.close

