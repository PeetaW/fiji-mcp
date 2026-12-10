"""Start a dedicated, supervised Fiji JVM without changing the system Java setup."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import zipfile

BRIDGE_MAIN = "com.fiji.mcp.bridge.ResearchMain"


def java_home() -> Path:
    """Supervise the real JVM, including when an older config points at a Conda shim."""
    configured = os.environ.get("FIJI_MCP_JAVA_HOME") or os.environ.get("JAVA_HOME")
    prefix = Path(sys.prefix)
    roots = [Path(configured)] if configured else [prefix / "Library", prefix]
    for root in roots:
        # On Windows, conda-forge's Library/bin/java.exe may start a second
        # java.exe. Waiting for or killing the first PID then leaves DLLs locked.
        for candidate in (root / "lib" / "jvm", root / "Library" / "lib" / "jvm",
                          root, root / "jre"):
            if not (candidate / "bin" / "java.exe").is_file():
                continue
            if os.name == "nt" and not any((candidate / path).is_file() for path in (
                    "bin/server/jvm.dll", "jre/bin/server/jvm.dll", "bin/client/jvm.dll")):
                continue
            return candidate.resolve()
    raise RuntimeError("No direct JVM found. Point FIJI_MCP_JAVA_HOME at the Java home with bin/server/jvm.dll.")


def java_args(fiji: Path, jdk: Path, workspace: Path) -> list[str]:
    plugins = fiji / "plugins"
    bridges = sorted(plugins.glob("fiji-mcp-bridge*.jar"))
    if len(bridges) != 1 or not (fiji / "jars").is_dir():
        raise RuntimeError("Expected a dedicated Fiji with one research bridge in plugins/. Check FIJI_HOME.")
    with zipfile.ZipFile(bridges[0]) as jar:
        if BRIDGE_MAIN.replace(".", "/") + ".class" not in jar.namelist():
            raise RuntimeError("Old bridge found. Rebuild and install the research JAR.")
    # Use Java wildcard expansion to avoid the Windows command-line limit.
    libraries = [fiji / "jars", *sorted(p for p in (fiji / "jars").iterdir() if p.is_dir())]
    classpath = os.pathsep.join([str(bridges[0]), *(str(d / "*") for d in libraries), str(plugins / "*")])
    heap = int(os.getenv("FIJI_MCP_HEAP_MB", "4096"))
    if not 512 <= heap <= 65536:
        raise ValueError("FIJI_MCP_HEAP_MB must be between 512 and 65536.")
    args = [str(jdk / "bin" / "java.exe"), f"-Xmx{heap}m", "-Dfile.encoding=UTF-8",
            f"-Djava.io.tmpdir={workspace}", f"-Duser.home={workspace}",
            f"-Dimagej.dir={fiji}", f"-Dfiji.dir={fiji}", f"-Dij.dir={fiji}",
            f"-Dplugins.dir={fiji}", f"-Djna.library.path={fiji / 'lib' / 'win64'}",
            "-Dpython.cachedir.skip=true", "-Djava.net.preferIPv4Stack=true",
            "-Djava.util.prefs.PreferencesFactory=com.fiji.mcp.bridge.SessionPreferences", "-Dimagej.updater.disableAutocheck=true"]
    release = (jdk / "release").read_text(encoding="utf-8") if (jdk / "release").exists() else ""
    if 'JAVA_VERSION="1.8' not in release:
        for package in ("java.base/java.lang", "java.base/java.lang.reflect", "java.base/java.util",
                        "java.base/java.nio", "java.base/java.io", "java.desktop/java.awt",
                        "java.desktop/java.awt.event", "java.desktop/javax.swing",
                        "java.desktop/sun.awt", "java.base/sun.nio.ch"):
            args.append("--add-opens=" + package + "=ALL-UNNAMED")
    return [*args, "-cp", classpath, BRIDGE_MAIN]


def start_fiji(port: int, token: str, workspace: Path) -> subprocess.Popen:
    fiji = Path(os.environ.get("FIJI_HOME", Path(sys.prefix) / "opt" / "Fiji.app")).resolve(strict=True)
    jdk = java_home()
    workspace = workspace.resolve(strict=True)
    args = java_args(fiji, jdk, workspace)
    # Pass only runtime hints. Never inherit model API keys or Java option overrides.
    allowed = {"systemroot", "windir", "comspec", "pathext", "systemdrive", "number_of_processors",
               "processor_architecture", "os", "lang", "lc_all"}
    env = {key: value for key, value in os.environ.items() if key.lower() in allowed}
    env.update({
        "FIJI_MCP_PORT": str(port), "FIJI_MCP_TOKEN": token, "FIJI_MCP_WORKSPACE": str(workspace),
        "JAVA_HOME": str(jdk), "FIJI_HOME": str(fiji), "TEMP": str(workspace), "TMP": str(workspace),
        "HOME": str(workspace), "USERPROFILE": str(workspace), "APPDATA": str(workspace),
        "LOCALAPPDATA": str(workspace),
        "PATH": os.pathsep.join([str(jdk / "bin"), str(fiji / "lib" / "win64"),
                                 str(Path(sys.prefix) / "Library" / "bin"),
                                 str(Path(os.environ["SystemRoot"]) / "System32")]),
    })
    # Parent owns stdin. If killed abruptly, EOF lets the bridge terminate too.
    with (workspace / "fiji-startup.log").open("ab") as log:
        return subprocess.Popen(args, cwd=workspace, env=env, stdin=subprocess.PIPE, stdout=log, stderr=log,
                                creationflags=subprocess.CREATE_NO_WINDOW)
