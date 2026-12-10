"""Opt-in Codex app-server integration. No user configuration, images or model turn."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from configure_codex import SERVER, render_table, server_settings


async def request(process, number, method, params):
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if number is not None:
        message["id"] = number
    process.stdin.write((json.dumps(message) + "\n").encode())
    await process.stdin.drain()
    if number is None:
        return
    async with asyncio.timeout(100):
        while raw := await process.stdout.readline():
            reply = json.loads(raw)
            if "method" in reply and "id" in reply:
                raise RuntimeError(f"Unexpected client request: {reply['method']}")
            if reply.get("id") != number:
                continue
            if "error" in reply:
                raise RuntimeError(f"{method}: {reply['error']}")
            return reply["result"]
    raise RuntimeError(f"Codex closed the connection during {method}")


async def exercise(process, root):
    await request(process, 1, "initialize", {
        "clientInfo": {"name": "fiji_smoke", "version": "1"},
        "capabilities": {"experimentalApi": True},
    })
    await request(process, None, "notifications/initialized", {})
    catalog = await request(process, 2, "mcpServerStatus/list", {})
    tools = next((item["tools"] for item in catalog["data"] if item["name"] == SERVER), {})
    if not {"fiji_status", "list_methods"} <= set(tools):
        raise RuntimeError("Codex did not discover both tools")
    print(f"Codex discovered {len(tools)} tools", flush=True)
    result = await request(process, 3, "thread/start", {
        "cwd": str(root), "ephemeral": True, "approvalPolicy": "never", "sandbox": "workspace-write",
    })
    thread = result["thread"]["id"]

    async def call(number, tool):
        response = await request(process, number, "mcpServer/tool/call", {
            "threadId": thread, "server": SERVER, "tool": tool, "arguments": {},
        })
        if response.get("isError"):
            raise RuntimeError(f"{tool} failed: {response['content'][0]['text'][:300]}")
        return response.get("structuredContent") or json.loads(response["content"][0]["text"])

    status = await call(4, "fiji_status")
    if not (status.get("connected") and status.get("output_writable") and
            status.get("protocol_version") == "research-1"):
        raise RuntimeError("Bridge or disposable output probe failed")
    methods = await call(5, "list_methods")
    if isinstance(methods, dict):
        methods = methods.get("result", [methods])
    if not any(m["method_id"] == "western-blot" and m["version"] == 1 for m in methods):
        raise RuntimeError("Missing Western blot v1")
    print(f"Fiji {status['fiji_version']} | Java {status['java_version']} | western-blot v1", flush=True)
    await request(process, 6, "thread/unsubscribe", {"threadId": thread})
    return status["port"]


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", required=True, type=Path, help="Trusted Codex CLI executable")
    args = parser.parse_args()
    executable = args.codex.resolve(strict=True)
    with TemporaryDirectory(prefix="fiji-codex-") as folder:
        root = Path(folder).resolve()
        home = root / "codex"
        home.mkdir()
        settings = server_settings(dict(direct_stdio=True, conda_prefix=sys.base_prefix,
                                        install_root=str(root / "data"),
                                        java_home=os.environ["FIJI_MCP_JAVA_HOME"]))
        # Support the same dedicated Conda environment or an isolated test wheel in a venv.
        settings["command"] = sys.executable
        settings["env"]["FIJI_HOME"] = os.environ["FIJI_HOME"]
        config = "mcp_optional_startup_grace_ms = 0\n[analytics]\nenabled = false\n" + render_table(settings)
        (home / "config.toml").write_text(config, encoding="utf-8")
        allowed = {"SYSTEMROOT", "PATH", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP",
                   "TMP", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH", "COMSPEC", "PATHEXT", "USERNAME",
                   "PROCESSOR_ARCHITECTURE"}
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        env.update(CODEX_HOME=str(home), RUST_LOG="error")
        proc = await asyncio.create_subprocess_exec(
            str(executable), "app-server", cwd=root, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, limit=4 * 1024 * 1024,
        )
        try:
            port = await exercise(proc, root)
        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 15)
            except TimeoutError:
                proc.terminate()
                await proc.wait()
                raise
        if proc.returncode:
            raise RuntimeError(f"Codex exited with {proc.returncode}")
        async with asyncio.timeout(12):
            while True:
                with socket.socket() as probe:
                    probe.settimeout(1)
                    if probe.connect_ex(("127.0.0.1", port)) != 0:
                        break
                await asyncio.sleep(0.2)
        if any((root / "data/.session-scratch").glob("session-*")):
            print("Host left scratch after shutdown. The disposable test directory will remove it.")
    print("PASS: Codex app-server tool calls and listener shutdown")


if __name__ == "__main__":
    asyncio.run(main())
