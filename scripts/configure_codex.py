"""Verify the research MCP connection and optionally register it in Codex."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib


SERVER = "fiji-research"


def server_settings(installation: dict) -> dict:
    return {
        "command": installation["conda_exe"],
        "args": [
            "run", "--no-capture-output", "--prefix", installation["conda_prefix"],
            installation["python_exe"], "-I", "-m", "fiji_mcp.research",
        ],
        "startup_timeout_sec": 60,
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
        "",
        f"[mcp_servers.{SERVER}.env]",
    ]
    lines.extend(f"{name} = {toml_quote(value)}" for name, value in settings["env"].items())
    return "\n".join(lines) + "\n"


def register(path: Path, settings: dict, snippet: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(f".{path.name}.fiji-research.lock")
    lock_handle = lock.open("xb")
    try:
        existed = path.exists()
        original = path.read_bytes() if existed else b""
        parsed = tomllib.loads(original.decode("utf-8"))
        prior = parsed.get("mcp_servers", {}).get(SERVER)
        if prior is not None:
            if prior == settings:
                return "The Fiji Research MCP entry is already configured."
            raise ValueError(f"{path} already has a different {SERVER} entry.")

        newline = b"\r\n" if b"\r\n" in original else b"\n"
        candidate = original + (newline * 2 if original else b"")
        candidate += snippet.replace("\n", newline.decode()).encode("utf-8")
        candidate_value = tomllib.loads(candidate.decode("utf-8"))
        candidate_value["mcp_servers"].pop(SERVER)
        if "mcp_servers" not in parsed:
            candidate_value.pop("mcp_servers")
        if candidate_value != parsed:
            raise ValueError("Appending the new table would change existing Codex settings.")

        if path.exists() != existed or (existed and path.read_bytes() != original):
            raise ValueError("Codex configuration changed during registration. Retry after saving it.")
        backup_name = None
        if existed:
            with tempfile.NamedTemporaryFile(
                dir=path.parent, prefix="config.toml.fiji-research-", suffix=".bak", delete=False
            ) as backup:
                backup.write(original)
                backup_name = backup.name
        if existed:
            with tempfile.NamedTemporaryFile(
                dir=path.parent, prefix=".fiji-research-config-", delete=False
            ) as staged:
                staged.write(candidate)
                stage_path = Path(staged.name)
            try:
                if path.read_bytes() != original:
                    raise ValueError("Codex configuration changed during registration. Retry after saving it.")
                os.replace(stage_path, path)
            finally:
                stage_path.unlink(missing_ok=True)
        else:
            with path.open("xb") as output:
                output.write(candidate)
        return f"Registered Fiji Research in {path}." + (
            f" Backup: {backup_name}" if backup_name else ""
        )
    finally:
        lock_handle.close()
        lock.unlink()


async def smoke_test(settings: dict) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    child_env = {**os.environ, **settings["env"]}
    server = StdioServerParameters(
        command=settings["command"], args=settings["args"], env=child_env
    )
    async with asyncio.timeout(settings["startup_timeout_sec"]):
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                response = await session.list_tools()
                available = {tool.name for tool in response.tools}
                required = {"fiji_status", "import_image", "list_images"}
                if missing := required - available:
                    raise RuntimeError(f"Research MCP is missing required tools: {sorted(missing)}.")
                print(f"MCP stdio smoke test received {len(available)} research tools.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path)
    parser.add_argument("--register", action="store_true")
    args = parser.parse_args()
    installation = json.loads(args.installation.read_text(encoding="utf-8"))
    settings = server_settings(installation)
    snippet = render_table(settings)
    snippet_path = args.installation.with_name("codex-fiji-mcp.toml")
    snippet_path.write_text(snippet, encoding="utf-8", newline="\n")
    print(f"Codex MCP configuration snippet: {snippet_path}")
    asyncio.run(smoke_test(settings))

    codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    config = codex_home / "config.toml"
    if args.register:
        try:
            print(register(config, settings, snippet))
        except (OSError, UnicodeError, ValueError, AttributeError) as error:
            print(f"Codex registration skipped: {error}", file=sys.stderr)
            print(f"Review {snippet_path} and copy its new server table into {config} if appropriate.")
            raise SystemExit(2) from error
        else:
            print("Restart Codex or start a new Codex session to load Fiji Research.")
    else:
        print(f"To register manually, add the snippet to {config}, then restart Codex.")


if __name__ == "__main__":
    main()
