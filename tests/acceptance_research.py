"""Opt-in, real stdio/Fiji integration test. Run with the dedicated test Fiji configured.

No existing input or results are used. Requires the project's normal dependencies.
The expected integrated densities are computed here without the analysis code.
"""
import argparse
import asyncio
import csv
import json
import math
import os
import socket
import struct
import sys
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidHandshake


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def blot(levels, fixture):
    """Baseline, little-endian, uncompressed, one-strip unsigned grayscale TIFF."""
    width, height = 192, 128
    pixels = bytearray([200]) * (width * height)
    for i, level in enumerate(levels):
        for y in range(44, 56):
            start = y * width + 20 + i * 64
            pixels[start:start + 24] = bytes([level]) * 24

    depth = 8 if fixture == "u8" else 16
    photometric = 0 if fixture == "u16-white" else 1
    if depth == 16:
        # Put the samples far outside 8-bit range without changing expected net values.
        pixels = b"".join(struct.pack("<H", 32000 + value) for value in pixels)
    tags = [(256, 4, width), (257, 4, height), (258, 3, depth), (259, 3, 1),
            (262, 3, photometric), (273, 4, 0), (277, 3, 1), (278, 4, height),
            (279, 4, len(pixels)), (282, 5, 0), (283, 5, 0), (296, 3, 1)]
    resolution = 8 + 2 + 12 * len(tags) + 4
    offsets = {273: resolution + 16, 282: resolution, 283: resolution + 8}
    header = struct.pack("<2sHIH", b"II", 42, 8, len(tags))
    entries = b"".join(struct.pack("<HHII", tag, kind, 1, offsets.get(tag, value))
                       for tag, kind, value in tags)
    return header + entries + struct.pack("<5I", 0, 1, 1, 1, 1) + pixels


async def invoke(session, name, /, *, reject=False, **arguments):
    result = await session.call_tool(name, arguments, read_timeout_seconds=timedelta(seconds=120))
    if reject:
        check(result.isError, f"{name} accepted invalid input")
        return
    if result.isError:
        raise AssertionError(f"{name} failed: {result.content[0].text[:500]}")
    if result.structuredContent is not None:
        return result.structuredContent
    return json.loads(result.content[0].text)


async def wait_batch(session, batch_id):
    async with asyncio.timeout(90):
        while True:
            data = await invoke(session, "get_batch_status", batch_id=batch_id)
            if data["state"] not in ("queued", "running"):
                return data
            await asyncio.sleep(0.25)



def check_rows(rows, invalid_control=False):
    check(len(rows) == 3, "Expected three quantified lanes")
    for index, row in enumerate(rows):
        check(row["sample"] == "ABC"[index], "Lane order changed")
        check(float(row["target_net"]) == (40, 100, 150)[index] * 288, "Target intensity")
        if invalid_control and index == 2:
            check(float(row["control_net"]) == 0, "Expected zero control")
            check("nonpositive_control" in row["qc"], "Missing zero control warning")
            for key in ("target_over_control", "fold_vs_reference"):
                check(row[key] in (None, ""), "Invalid denominator must suppress ratio")
        else:
            check(float(row["control_net"]) == (80, 100, 100)[index] * 288, "Control intensity")
            check(math.isclose(float(row["target_over_control"]), (index + 1) / 2), "Ratio")
            check(math.isclose(float(row["fold_vs_reference"]), index + 1), "Fold")
            check(row["qc"] in ([], "[]", ""), "Unexpected QC flag")


async def methods(session, output, first, second):
    method = {"method_id": "fixture", "name": "Test", "change_note": "test"}
    script = """
open(fijiMcpTarget);
a = getPixel(20,44);
close();
open(fijiMcpControl);
b = getPixel(20,44);
close();
return d2s(a-b,0)+"|"+fijiMcpOutput+"|"+fijiMcpParameters;
"""
    v1 = await invoke(session, "create_method", **method, script=script)
    v2 = await invoke(session, "version_method", **method, previous_version=1, script='print("two");')
    check((v1["version"], v2["version"]) == (1, 2), "Method versioning failed")
    await invoke(session, "version_method", **method, previous_version=1,
                 script='print("stale");', reject=True)
    old = await invoke(session, "get_method", method_id="fixture", version=1)
    check(old == v1, "Version one mutated")
    job = dict(image_id=first, control_image_id=second, method_id="fixture", version=1,
               parameters={"sample": "A"})
    await invoke(session, "submit_batch", jobs=[job], reject=True)
    batch = await invoke(session, "submit_batch", jobs=[{**job, "confirmed": True}])
    done = await wait_batch(session, batch["batch_id"])
    entry = done["jobs"][0]
    check(done["state"] == "succeeded", entry.get("error", "Custom method failed"))
    run = (output / done["output_directory"] / entry["run_dir"]).resolve(strict=True)
    check(run.is_relative_to(output), "Custom method output escaped")
    result = json.loads((run / "macro-result.json").read_text("utf-8"))
    signal, destination, parameters = result["value"].split("|")
    check(signal == "40" and Path(destination) == run and json.loads(parameters) == job["parameters"],
          "Custom method globals did not match the paired inputs, output and parameters")
    return batch["batch_id"]


async def check_javascript_logs(session, root):
    # The plugin error goes to JVM stderr. ImageJ's Log window is a separate channel.
    logs = list((root / ".session-scratch").glob("session-*/fiji-startup.log"))
    check(len(logs) == 1, "Expected one dedicated Fiji startup log")
    lines = (await invoke(session, "fiji_logs", count=200))["lines"]
    messages = logs[0].read_text(encoding="utf-8", errors="replace") + "\n" + "\n".join(lines)
    for error in ("cannot create plugin: org.scijava.plugins.scripting.javascript.javascriptscriptlanguage",
                  "javascript engine not found", "could not find javascript engine"):
        check(error not in messages.lower(), "Fiji JavaScript engine unavailable. Re-run the Windows installer.")


async def exercise(session, root, fixture):
    await session.initialize()
    names = {tool.name for tool in (await session.list_tools()).tools}
    expected = set("""
        fiji_status import_image list_images image_thumbnail open_image_pair get_image_info
        set_roi get_roi set_overlay get_overlay get_roi_manager fiji_events fiji_logs
        run_macro run_script run_command wait_for_execution kill_execution list_methods
        get_method validate_method create_method version_method prepare_wb submit_batch
        get_batch_status cancel_batch rerun_workflow get_workflow_preview
    """.split())
    check(expected <= names, f"Missing MCP tools: {expected - names}")
    print(f"Discovered {len(names)} tools", flush=True)
    check(not (root / ".session-scratch").exists(), "Tool discovery allocated a workspace")
    await invoke(session, "list_methods")
    check(not (root / ".session-scratch").exists(), "Method listing allocated a workspace")
    status = await invoke(session, "fiji_status")
    check(status.get("session_storage") == "data", "Unexpected session storage")
    check(status.get("output_writable") is True, "Output write probe failed")
    check(status["protocol_version"] == "research-1", "Wrong bridge")
    await check_javascript_logs(session, root)
    for headers in ({}, {"Authorization": "Bearer " + "A" * 43}):
        try:
            async with connect(f"ws://127.0.0.1:{status['port']}/", additional_headers=headers,
                               open_timeout=5, proxy=None):
                raise AssertionError("Bridge accepted an unauthenticated connection")
        except InvalidHandshake:
            pass
    print("Connected to research bridge, rejected missing and incorrect authentication", flush=True)
    for path in ("../outside.tif", str(root / "outside.tif")):
        await invoke(session, "import_image", relative_path=path, reject=True)
    await invoke(session, "image_thumbnail", image_id="unknown", reject=True)
    await invoke(session, "run_macro", code='print("denied");', confirmed=False, reject=True)
    target = await invoke(session, "import_image", relative_path="target.tif")
    control = await invoke(session, "import_image", relative_path="control.tif")
    first, second = target["image_id"], control["image_id"]
    check(first and second and first != second, "Expected distinct imported image IDs")
    pair = await invoke(session, "open_image_pair", first_image_id=first, second_image_id=second)
    check(pair["first"]["id"] == target["fiji_id"] and pair["second"]["id"] == control["fiji_id"],
          "Pair identity changed")
    info = await invoke(session, "get_image_info", image_id=first)
    check((info["width"], info["height"]) == (192, 128), "Unexpected image dimensions")
    preview = await session.call_tool("image_thumbnail", {"image_id": first})
    check(not preview.isError and preview.content[0].mimeType == "image/png" and
          preview.content[0].data.startswith("iVBORw0KGgo"), "Missing PNG thumbnail")
    bounds = dict(x=20, y=44, width=24, height=12)
    await invoke(session, "set_roi", image_id=first, **bounds)
    roi = await invoke(session, "get_roi", image_id=first)
    check(roi["roi"]["bounds"] == bounds, "ROI round trip failed")
    await invoke(session, "set_overlay", image_id=first, rectangles=[bounds])
    overlay = await invoke(session, "get_overlay", image_id=first)
    check(overlay["count"] == 1, "Missing overlay")
    macro = await invoke(session, "run_macro", code='return getArgument();', args="fixture", confirmed=True)
    check(macro["value"] == "fixture", "Macro argument round trip")
    custom_id = await methods(session, root / "output", first, second)
    print("Checked scope, pair, PNG, ROI and method history", flush=True)

    images = {"image_id": first, "control_image_id": second}
    polarity = "bright" if fixture == "u16-white" else "dark"
    params = {"polarity": polarity, "control_polarity": polarity}
    suggested = await invoke(session, "prepare_wb", **images, parameters={**params, "lane_count": 3})
    check(suggested["approval_required"] and len(suggested["candidates"]) == 3, "WB proposal")
    for artifact in ("target_overlay", "control_overlay"):
        payload = {"preview_id": suggested["preview_id"], "artifact": artifact}
        image = await session.call_tool("get_workflow_preview", payload)
        check(not image.isError and image.content[0].mimeType == "image/png" and
              image.content[0].data.startswith("iVBORw0KGgo"), "Missing WB candidate overlay")
    pairs = [{"sample": sample, "target": [x, 44, 24, 12], "target_background": [x, 60, 24, 12],
              "control": [x, 44, 24, 12], "control_background": [x, 60, 24, 12]}
             for sample, x in zip("ABC", (20, 84, 148))]
    jobs = []
    for bad_control in (False, True):
        if bad_control:
            pairs[-1]["control"] = [148, 76, 24, 12]
        proposal = await invoke(session, "prepare_wb", **images, pairs=pairs,
                                parameters={**params, "reference": "A"})
        check_rows(proposal["preview_rows"], bad_control)
        await invoke(session, "submit_batch", jobs=[proposal["job"]], reject=True)
        jobs.append({**proposal["job"], "confirmed": True})
    await invoke(session, "submit_batch", jobs=[{**jobs[0], "pairs": pairs}], reject=True)
    batch = await invoke(session, "submit_batch", jobs=jobs)
    original = await wait_batch(session, batch["batch_id"])
    baseline = verify_batch(original, root / "output")
    replay = await invoke(session, "rerun_workflow", batch_id=batch["batch_id"])
    repeated = await wait_batch(session, replay["batch_id"])
    check(repeated["replay_of"] == batch["batch_id"], "Missing replay provenance")
    check(repeated["output_directory"] != original["output_directory"], "Reused output")
    check(verify_batch(repeated, root / "output") == baseline, "Replay changed results")
    check(verify_batch(original, root / "output") == baseline, "Original results mutated")
    print("Checked two jobs and replay, ratios 0.5/1/1.5, folds 1/2/3, zero-control QC", flush=True)
    await check_javascript_logs(session, root)
    return status["port"], custom_id


def verify_batch(batch, output):
    check(batch["state"] == "succeeded", str([j.get("error") for j in batch["jobs"]]))
    check(len(batch["jobs"]) == 2, "Expected both jobs")
    results = []
    for i, job in enumerate(batch["jobs"]):
        directory = (output / batch["output_directory"] / job["run_dir"]).resolve(strict=True)
        check(directory.is_relative_to(output), "Results escaped output")
        check(job["state"] == "succeeded", "Job failed")
        with zipfile.ZipFile(directory / "results.xlsx") as book:
            check("xl/worksheets/sheet1.xml" in book.namelist(), "Missing worksheet")
        for role in ("target", "control"):
            with zipfile.ZipFile(directory / "western" / f"western_{role}_rois.zip") as rois:
                check(len(rois.namelist()) == 6, "Missing archived ROIs")
                check(all(rois.read(name).startswith(b"Iout") for name in rois.namelist()), "ROI header")
            overlay = directory / "western" / f"western_{role}_overlay.png"
            check(overlay.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"), "Missing overlay")
        comparison = json.loads((directory / "fiji-comparison.json").read_text("utf-8"))
        check(comparison["status"] == "matched", "Fiji and Python disagree")
        with (directory / "fiji-results.csv").open(encoding="utf-8-sig", newline="") as stream:
            fiji = list(csv.DictReader(stream))
        check(len(fiji) == 3, "Incomplete Fiji CSV")
        check([float(row["Target_net"]) for row in fiji] == [11520, 28800, 43200], "Fiji signal")
        with (directory / "results.csv").open(encoding="utf-8-sig", newline="") as stream:
            check_rows(list(csv.DictReader(stream)), bool(i))
        rows = json.loads((directory / "western-result.json").read_text("utf-8"))["rows"]
        check_rows(rows, bool(i))
        results.append(rows)
    return results


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", choices=("u8", "u16", "u16-white"), default="u8")
    fixture = parser.parse_args().fixture
    print(f"Testing synthetic TIFF fixture: {fixture}", flush=True)
    with tempfile.TemporaryDirectory(prefix="wb-") as base:
        root = Path(base).resolve()
        for name in ("input", "output", "tmp"):
            (root / name).mkdir()
        originals = {root / "input/target.tif": blot((160, 100, 50), fixture),
                     root / "input/control.tif": blot((120, 100, 100), fixture),
                     root / "outside.tif": blot((1, 2, 3), fixture),
                     root / "output/results.csv": b"existing result"}
        for path, data in originals.items():
            path.write_bytes(data)
        mtimes = {path: path.stat().st_mtime_ns for path in originals}
        inherit = {"FIJI_HOME", "FIJI_MCP_JAVA_HOME", "JAVA_HOME", "FIJI_MCP_HEAP_MB",
                   "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC", "PATH"}
        env = {key: value for key, value in os.environ.items() if key.upper() in inherit}
        env.update(FIJI_MCP_HOME=str(root), FIJI_MCP_INPUT=str(root / "input"), FIJI_MCP_OUTPUT=str(root / "output"),
                   FIJI_MCP_ALLOW_CUSTOM_SCRIPTS="true", TEMP=str(root / "tmp"),
                   TMP=str(root / "tmp"), TMPDIR=str(root / "tmp"), PYTHONUTF8="1",
                   PYTHONDONTWRITEBYTECODE="1")
        server = StdioServerParameters(command=sys.executable, args=["-I", "-B", "-X", "utf8", "-m", "fiji_mcp.research"], env=env)
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=120)) as session:
                port, custom_id = await exercise(session, root, fixture)
                check(any((root / ".session-scratch").glob("session-*")), "Session workspace not observed")
        with socket.socket() as probe:
            probe.settimeout(2)
            check(probe.connect_ex(("127.0.0.1", port)) != 0, "Bridge still listening after EOF")
        check(not any((root / ".session-scratch").glob("session-*")), "Leaked session workspace")
        server.env["FIJI_MCP_ALLOW_CUSTOM_SCRIPTS"] = "false"
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=30)) as session:
                await session.initialize()
                for tool, args in (("run_macro", {"code": 'return "disabled";', "confirmed": True}),
                                   ("rerun_workflow", {"batch_id": custom_id, "confirmed": True})):
                    denial = await session.call_tool(tool, args)
                    check(denial.isError and "FIJI_MCP_ALLOW_CUSTOM_SCRIPTS" in denial.content[0].text,
                          f"{tool} was not rejected by the disabled custom script policy")
        print("Checked custom IJM globals and disabled-script policy across sessions", flush=True)
        check(not any((root / ".session-scratch").glob("session-*")), "Leaked second workspace")
        check(len(list((root / "input").iterdir())) == 2, "Unexpected files in input")
        for path, data in originals.items():
            check(path.read_bytes() == data and path.stat().st_mtime_ns == mtimes[path],
                  f"Protected file changed: {path.name}")
    print("PASS: stdio acceptance, originals unchanged, session workspace cleaned")


if __name__ == "__main__":
    asyncio.run(main())

