# Changelog

## 0.3.2 — JavaScript support for dedicated Fiji on JDK 21

- Windows setup now checks the JavaScript engine in the dedicated Fiji copy on installation and upgrade. If needed, it verifies and tests OpenJDK Nashorn 15.7 before installing it. The live Western blot test checks both startup diagnostics and the ImageJ Log for missing-engine errors.
- Setup reuses working engines and preserves the existing custom-script policy. Interrupted downloads and checksum failures leave the original installation untouched by the engine helper.

## 0.3.1 — Windows installation and Codex startup

### Fixes

| Reproduced behavior | Change |
| --- | --- |
| A valid prefix under `<base>\envs` failed the generic installer's separation check. | Permit a dedicated direct child of `envs`. Keep data outside the base. Check paired ownership before reusing an existing named environment. |
| Launching through `conda run` made the runtime depend on the package manager. A workstation-specific workaround required machine paths. | Generate a direct, isolated Python command from the installation record. Keep the original registration renderers for guarded upgrades and removal. Scope Conda profile and cache settings to setup. Install Maven only when building the bridge. |
| A Windows host reported write access yet denied creating a session directory. Temporary directory allocation could retry long enough to block MCP startup. | Defer scratch allocation until first use. Retry only actual name collisions. On a write denial, try explicit local host temp directories for the disposable session. Keep configured input and output roots unchanged. |
| A successful bridge check could hide a read-only results directory. | Report `session_storage` and `output_writable` separately in `fiji_status`. Probe output before opening a new image. Stop standalone setup verification when the new server reports a failed write check. |
| The success message could be mistaken for proof of tool availability inside an existing chat. | Distinguish saved configuration, standalone stdio verification and Codex app-server calls. Add `--check` and a separate opt-in [Codex integration test](tests/acceptance_codex.py). |

### Local verification

- Reproduced the named-prefix rejection with 0.3.0. The same paired installation passed the updated read-only plan. The legacy workstation registration matched exactly.
- Built and installed the Python wheel in a disposable test environment using existing dependencies and the bundled bridge. Tested Fiji **2.16.0/1.54p**, Java **21.0.13.1** and protocol **research-1**.
- **43 unit tests passed, 2 skipped**. The host denied creating Windows test junctions. A separate read-only check of an existing Windows compatibility link and the scratch reparse guard both passed.
- **Three synthetic TIFF fixtures passed** (`u8`, `u16`, `u16-white`). Verified paired signals, ratios of 0.5, 1 and 1.5, folds of 1, 2 and 3, zero-control QC, replay, original-file preservation, listener shutdown and normal stdio workspace cleanup.
- A separate restricted stdio test returned `connected=true`, `session_storage=temp` and `output_writable=false` with a readable but unwritable data location. The method list remained available.
- A disposable Codex app server discovered 29 tools and called `fiji_status` and `list_methods` via `mcpServer/tool/call`. Western blot v1 was present. The listener closed. A second run with restricted scratch and writable output reported `session_storage=temp` and `output_writable=true`.

### Remaining limits

- The app-server test uses an isolated configuration. It does not certify a particular desktop conversation. A `server/discover` validation warning preceded successful discovery during investigation. It was not established as the cause of a failed handshake.
- The app server can leave a marked session directory on shutdown even after the listener closes. The integration test removes its disposable root. Normal stdio shutdown cleaned the workspace on all three fixtures. After an interrupted host-temp session, temporary copies may remain under the host's retention policy.
- A clean online installation, the optional Maven rebuild and real biological samples were outside this verification run. No change to the Western blot measurement algorithm or bridge JAR is included.

## 0.3.0 — Windows setup and JVM supervision

The [previous version](https://github.com/PeetaW/fiji-mcp/commit/4fec8b5f61bdc9d13b2915a55c4f8b491b550516) introduced the Windows installer, standalone verification, guarded registration and removal, and direct JVM supervision to avoid leaving a Java child behind a Conda launcher. Its [original Traditional Chinese README](README.zh-TW.md) is preserved verbatim.
