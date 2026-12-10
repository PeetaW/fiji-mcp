"""Verify the research MCP connection and optionally register it in Codex."""

import argparse
import asyncio
import json
import os
import socket
from pathlib import Path
import sys
import tempfile
import tomllib


SERVER = "fiji-research"


def server_settings(installation: dict) -> dict:
    # Retain the exact historical renderers for guarded upgrades and uninstall.
    # Only records written by the updated installer opt into the new format.
    current = installation.get("direct_stdio", False)
    if current or installation.get("anaconda_local", False):
        prefix = Path(installation["conda_prefix"])
        data = Path(installation["install_root"])
        jdk = Path(installation["java_home"])
        win = Path(os.environ["SystemRoot"])
        env = {
            "FIJI_MCP_HOME": str(data),
            "FIJI_MCP_INPUT": str(data / "input"),
            "FIJI_MCP_OUTPUT": str(data / "output"),
            "FIJI_HOME": str(prefix / "opt" / "Fiji.app"),
            "FIJI_MCP_JAVA_HOME": str(jdk),
            "JAVA_HOME": str(jdk),
            "FIJI_MCP_ALLOW_CUSTOM_SCRIPTS": "false",
            "FIJI_MCP_HEAP_MB": "4096",
        }
        if current:
            # Leave the host's per-process TEMP available for restricted sessions.
            env["FIJI_MCP_ALLOW_CUSTOM_SCRIPTS"] = str(bool(installation.get("allow_custom_scripts", False))).lower()
            env["SYSTEMROOT"] = str(win)
        else:
            temp = str(data / ".cache" / "temp")
            env.update(TEMP=temp, TMP=temp, TMPDIR=temp)
        env["PATH"] = os.pathsep.join(map(str, (
            jdk / "bin", prefix, prefix / "Library" / "bin", prefix / "Scripts", win / "System32", win,
        )))
        return {
            "command": str(prefix / "python.exe"),
            "args": ["-I", "-B", "-X", "utf8", "-m", "fiji_mcp.research"],
            "startup_timeout_sec": 90,
            "tool_timeout_sec": int(installation.get("tool_timeout_sec", 180)),
            "env": env,
        }
    standalone = installation.get("private_manager", False)
    return {
        "command": installation["python_exe"] if standalone else installation["conda_exe"],
        "args": ["-I", "-m", "fiji_mcp.research"] if standalone else [
            "run", "--no-capture-output", "--prefix", installation["conda_prefix"],
            installation["python_exe"], "-I", "-m", "fiji_mcp.research",
        ],
        "startup_timeout_sec": 60,
        **({"tool_timeout_sec": int(installation["tool_timeout_sec"])} if "tool_timeout_sec" in installation else {}),
        "env": {
            "FIJI_MCP_HOME": installation["install_root"],
            "FIJI_MCP_INPUT": str(Path(installation["install_root"]) / "input"),
            "FIJI_MCP_OUTPUT": str(Path(installation["install_root"]) / "output"),
            "FIJI_HOME": installation["fiji_home"],
            "FIJI_MCP_JAVA_HOME": installation["java_home"],
            "JAVA_HOME": installation["java_home"],
            "FIJI_MCP_ALLOW_CUSTOM_SCRIPTS": str(bool(installation.get("allow_custom_scripts", True))).lower(),
        },
    }


def toml_quote(value: str) -> str:
    # JSON and TOML share the escapes emitted here with Unicode left unescaped.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def render_table(settings: dict) -> str:
    args = ", ".join(toml_quote(arg) for arg in settings["args"])
    lines = [
        f"[mcp_servers.{SERVER}]",
        f"command = {toml_quote(settings['command'])}",
        f"args = [{args}]",
        f"startup_timeout_sec = {settings['startup_timeout_sec']}",
        *([f"tool_timeout_sec = {settings['tool_timeout_sec']}"] if "tool_timeout_sec" in settings else []),
        "",
        f"[mcp_servers.{SERVER}.env]",
    ]
    lines.extend(f"{name} = {toml_quote(value)}" for name, value in settings["env"].items())
    return "\n".join(lines) + "\n"


def change_config(path: Path, new: dict | None, previous: dict | None = None) -> str:
    """Only replace our exact rendered block, preserving every unrelated TOML value."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(f".{path.name}.fiji-research.lock")
    handle = lock.open("xb")
    try:
        existed = path.exists()
        original = path.read_bytes() if existed else b""
        parsed = tomllib.loads(original.decode("utf-8"))
        prior = parsed.get("mcp_servers", {}).get(SERVER)
        if prior == new:
            return "Already configured." if new else "Already unregistered."
        newline = b"\r\n" if b"\r\n" in original else b"\n"

        def block(value):
            return render_table(value).encode().replace(b"\n", newline)

        if prior is not None:
            if prior != previous or original.count(block(prior)) != 1:
                raise ValueError("Different or manually edited fiji-research entry. No settings overwritten.")
            candidate = original.replace(block(prior), block(new) if new else b"", 1)
        elif new:
            candidate = original + (newline * 2 if original else b"") + block(new)
        else:
            return "Already unregistered."

        def unrelated(config):
            servers = config.get("mcp_servers", {})
            servers.pop(SERVER, None)
            if not servers:
                config.pop("mcp_servers", None)
            return config

        check = tomllib.loads(candidate.decode("utf-8"))
        if check.get("mcp_servers", {}).get(SERVER) != new or unrelated(check) != unrelated(parsed):
            raise ValueError("Config change would affect other Codex settings.")
        backup_name = None
        if existed:
            with tempfile.NamedTemporaryFile(
                dir=path.parent, prefix="config.toml.fiji-research-", suffix=".bak", delete=False
            ) as backup:
                backup.write(original)
                backup_name = backup.name
            with tempfile.NamedTemporaryFile(
                dir=path.parent, prefix=".fiji-research-config-", delete=False
            ) as staged:
                staged.write(candidate)
                stage_path = Path(staged.name)
            try:
                if path.read_bytes() != original:
                    raise ValueError("Codex configuration changed. Please retry.")
                os.replace(stage_path, path)
            finally:
                stage_path.unlink(missing_ok=True)
        else:
            with path.open("xb") as output:
                output.write(candidate)
        if path.read_bytes() != candidate:
            raise OSError("Could not verify saved configuration.")
        action = "Registered" if new else "Unregistered"
        return f"{action} Fiji Research in {path}." + (f" Backup: {backup_name}" if backup_name else "")
    finally:
        handle.close()
        lock.unlink()


async def smoke_test(settings: dict) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    server = StdioServerParameters(command=settings["command"], args=settings["args"], env=settings["env"])
    scratch = Path(settings["env"]["FIJI_MCP_HOME"]) / ".session-scratch"
    sessions = set(scratch.glob("session-*"))
    async with asyncio.timeout(200):
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                available = {tool.name for tool in (await session.list_tools()).tools}
                required = {"fiji_status", "import_image", "list_images", "list_methods", "prepare_wb"}
                if missing := required - available:
                    raise RuntimeError(f"Missing required tools: {sorted(missing)}")

                async def call(name):
                    response = await session.call_tool(name, {})
                    if response.isError:
                        raise RuntimeError(f"{name} failed: {response.content[0].text[:400]}")
                    if response.structuredContent is not None:
                        return response.structuredContent
                    values = [json.loads(item.text) for item in response.content if item.type == "text"]
                    if name == "list_methods" and values and isinstance(values[0], dict) and "method_id" in values[0]:
                        return values
                    return values[0]

                status = await call("fiji_status")
                if status.get("connected") is not True or status.get("protocol_version") != "research-1":
                    raise RuntimeError("Fiji did not report the research-1 protocol.")
                methods = await call("list_methods")
                if isinstance(methods, dict):
                    methods = methods.get("result", [])
                if not any(m.get("method_id") == "western-blot" and m.get("version") == 1 for m in methods):
                    raise RuntimeError("Missing Western blot v1.")
                if status.get("output_writable") is False:
                    raise RuntimeError("Fiji connected, but FIJI_MCP_OUTPUT failed its write check.")
                print(f"Session storage: {status.get('session_storage', 'legacy')} | "
                      f"Output write check: {status.get('output_writable', 'unavailable')}", flush=True)
                print(f"Fiji {status['fiji_version']} | Java {status['java_version']} | "
                      f"{len(available)} tools | western-blot v1", flush=True)
        with socket.socket() as probe:
            probe.settimeout(2)
            if probe.connect_ex(("127.0.0.1", status["port"])) == 0:
                raise RuntimeError("Fiji is still listening after EOF.")
        if set(scratch.glob("session-*")) - sessions:
            raise RuntimeError("Session cleanup incomplete. Close any concurrent sessions.")


def load_settings(path: Path) -> dict:
    return server_settings(json.loads(path.read_text(encoding="utf-8-sig")))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path)
    parser.add_argument("--previous", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="Compare the saved registration and run a separate stdio test without editing settings.")
    mode.add_argument("--register", action="store_true")
    mode.add_argument("--unregister", action="store_true")
    args = parser.parse_args()
    settings = load_settings(args.installation)
    codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    config = codex_home / "config.toml"
    if args.check:
        saved = tomllib.loads(config.read_text(encoding="utf-8-sig")).get("mcp_servers", {}).get(SERVER)
        if saved != settings:
            raise ValueError("Saved fiji-research registration does not match this installation. No changes made.")
        print("Registration matches. Testing a separate stdio client, not native tool visibility.", flush=True)
        asyncio.run(smoke_test(settings))
        return
    if args.unregister:
        print(change_config(config, None, settings))
        return
    asyncio.run(smoke_test(settings))
    snippet_path = args.installation.with_name("codex-fiji-mcp.toml")
    snippet_path.write_text(render_table(settings), encoding="utf-8", newline="\n")
    print(f"Codex MCP configuration snippet: {snippet_path}")
    if args.register:
        previous = load_settings(args.previous) if args.previous else None
        print(change_config(config, settings, previous))
        saved = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"][SERVER]
        if saved != settings:
            raise RuntimeError("Saved settings differ from the verified launch command.")
        print("Restart the desktop app or Codex and start a new session.")


if __name__ == "__main__":
    main()
