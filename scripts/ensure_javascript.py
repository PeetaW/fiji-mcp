"""Provision a JSR-223 provider only in the installer's dedicated Fiji copy."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen

from fiji_mcp.launch import java_args, java_home


JAR = "nashorn-core-15.7.jar"
URL = "https://repo.maven.apache.org/maven2/org/openjdk/nashorn/nashorn-core/15.7/" + JAR
SHA256 = "3f2b62e55b5458ba2e8a0cc4599aa3abe81b1422e31c38bb8294a7096ceee6f2"


def verify(path: Path) -> None:
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
            raise RuntimeError(f"Nashorn SHA-256 mismatch: {path}. Check the file before retrying.")


def probe(fiji: Path, extra: Path | None = None) -> bool:
    """Use the launcher's classpath. A broken JVM is not evidence of a missing engine."""
    with tempfile.TemporaryDirectory(prefix="js-") as temp:
        cmd = java_args(fiji, java_home(), Path(temp))
        cmd[-1] = str(Path(__file__).with_name("CheckJavaScript.java"))
        if extra is not None:
            cmd[cmd.index("-cp") + 1] += os.pathsep + str(extra)
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "JAVA_HOME") if k in os.environ}
        env.update(TEMP=temp, TMP=temp, USERPROFILE=temp, HOME=temp, APPDATA=temp, LOCALAPPDATA=temp)
        result = subprocess.run(cmd, cwd=temp, env=env, timeout=90)
        if result.returncode == 3:
            return False
        result.check_returncode()
        return True


def ensure_engine(fiji: Path) -> None:
    jars = fiji / "jars"
    target = jars / JAR
    if target.exists() or target.is_symlink():
        verify(target)
    if probe(fiji):
        return
    if any(jars.glob("nashorn-core*.jar")):
        raise RuntimeError(f"Nashorn is present but unavailable. Check the Fiji dependencies in {jars}.")

    print("Fetching OpenJDK Nashorn 15.7 from Maven Central for the dedicated Fiji.", flush=True)
    # Only the probe sees the .part file. Fiji's wildcard classpath ignores it.
    out = tempfile.NamedTemporaryFile(dir=jars, suffix=".part", delete=False)
    staged = Path(out.name)
    try:
        with out, urlopen(URL, timeout=60) as response:
            shutil.copyfileobj(response, out)
        verify(staged)
        if not probe(fiji, staged):
            raise RuntimeError("Nashorn failed to load. Check the ASM libraries in the dedicated Fiji.")
        # Windows rename fails if the destination appeared during setup.
        staged.rename(target)
    finally:
        staged.unlink(missing_ok=True)


if __name__ == "__main__":
    prefix = Path(sys.prefix).resolve()
    home = prefix / "opt" / "Fiji.app"
    if (home.resolve(strict=True) != home or (home / "jars").resolve(strict=True) != home / "jars"
            or Path(os.environ["FIJI_HOME"]).resolve(strict=True) != home):
        raise SystemExit("Expected the dedicated Fiji under the installed Python prefix.")
    ensure_engine(home)
