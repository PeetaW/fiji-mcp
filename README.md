# Fiji Research MCP

[Download for Windows x64](https://github.com/PeetaW/fiji-mcp/archive/refs/heads/main.zip) · [繁體中文原版說明（0.3.0）](README.zh-TW.md) · [Changelog and test results](CHANGELOG.md) · [MIT license](LICENSE)

Use a local MCP client such as Codex to open copies of your images in Fiji, review regions of interest (ROIs), and quantify Western blot bands against a loading control. You can inspect both overlays before approving a batch and replay the analysis from saved inputs, ROIs, and method versions.

## Acknowledgments

Fiji Research MCP is an independently maintained fork of [SteffenPL/fiji-mcp](https://github.com/SteffenPL/fiji-mcp). Thank you to **Steffen Plunder** for creating the original MCP server and Java bridge that connect language models to Fiji and ImageJ.

This fork adds a Windows installer, a dedicated Fiji process for each analysis session, and a paired Western blot workflow that checks Fiji measurements against an independent Python calculation.

## Quick links

[Install on Windows](#install-on-windows) · [Use an existing Conda installation](#locations-and-installation-options) · [Analyze a Western blot](#analyze-a-western-blot) · [Tool reference](#tool-reference) · [Troubleshooting](#troubleshooting-and-maintenance) · [Data handling](#data-handling)

## Install on Windows

Use your normal Windows x64 desktop account. The first installation needs internet access, a writable local disk, and a client that can start local stdio servers. You can use the bundled setup without installing Git, Python, Java, or a separate copy of Fiji first.

1. Extract the complete ZIP into a short local path. Keep the source folder separate from the installation and data folders.
2. Double-click **`Install-FijiMCP.cmd`**. Leave the dedicated Fiji windows alone while the installer runs the synthetic image and shutdown checks.
3. Wait for `PASS: fiji-research registered. Separate stdio test passed.` Save the printed data location. Restart the desktop client and start a **new local session**.
4. Ask the client to use its registered tools directly.

> Use the native tools of fiji-research. Call fiji_status first, then list_methods. Return the raw results. If either tool is unavailable, report the error without switching to a separate client.

| Check | Expected result |
| --- | --- |
| `fiji_status` | `connected: true`, `protocol_version: "research-1"` and the running Fiji and Java versions |
| `session_storage` | `data` for the normal scratch folder, or `temp` when the host denies scratch writes |
| `output_writable` | `true` before importing images or saving results. The check creates and removes a disposable directory and file under `output`. |
| `list_methods` | An entry with `method_id: "western-blot"` and `version: 1` |

The installer verifies the server with a separate stdio client. The two calls above check whether your current chat can use it. A web-only chat may have no access to a local executable. See [Codex MCP configuration](https://developers.openai.com/codex/mcp/).

### Locations and installation options

| Component | Default for a fresh installation |
| --- | --- |
| Research files | `%LOCALAPPDATA%\Fiji-MCP` with separate `input` and `output` directories |
| Environment | `%LOCALAPPDATA%\Fiji-MCP-Env` with Python 3.12, OpenJDK 21 and `opt\Fiji.app` |
| Manager | Setup looks for Conda, then falls back to a private, checksum-verified micromamba executable. Packages come from conda-forge and PyPI. |
| Fiji | Reuse the dedicated copy, copy a detected local distribution without its Java or old bridge, or download the [official portable ZIP](https://downloads.imagej.net/fiji/latest/) and verify its SHA-256. |
| JavaScript | Setup tests the dedicated Fiji classpath. If the engine is missing, it fetches [OpenJDK Nashorn 15.7](https://central.sonatype.com/artifact/org.openjdk.nashorn/nashorn-core/15.7) from Maven Central and checks the pinned SHA-256 before loading it. This does not enable custom MCP scripts. |
| Codex | `config.toml` under `CODEX_HOME` or `%USERPROFILE%\.codex`. Existing settings are backed up before replacement. |
| Runtime | The dedicated `python.exe` runs `-I -B -X utf8 -m fiji_mcp.research` over stdio. No activation, fixed port or manually started bridge is needed. |

Run the following independent examples in PowerShell from the extracted folder. Use `-Plan` to review the selected executables and Fiji source before installing. Use ordinary local directories, avoiding junctions, network drives and synced folders.

```powershell
.\Install-FijiMCP.cmd -Plan
.\Install-FijiMCP.cmd -ChooseLocation
.\Install-FijiMCP.cmd -PrivateManager -DownloadFiji
.\Install-FijiMCP.cmd -NoRegister
```

**To keep the environment under an existing Anaconda or Miniconda installation**, set `$base` to the actual base directory. Choose a new environment name. The installer refuses an unrelated existing environment and checks ownership on upgrades.

```powershell
$base = Join-Path $env:USERPROFILE 'anaconda3'
$options = @(
    '-CondaExe', (Join-Path $base 'Scripts\conda.exe'),
    '-CondaPrefix', (Join-Path $base 'envs\fiji_mcp_env'),
    '-InstallRoot', (Join-Path $env:LOCALAPPDATA 'Fiji-MCP')
)
.\Install-FijiMCP.cmd -Plan @options
# After reviewing the paths
.\Install-FijiMCP.cmd @options
```

Only a direct child of `<base>\envs` is allowed inside the Conda base. Keep the final environment name free of spaces and `#`. Use `-FijiSource` with a trusted Fiji directory to select a local copy. `-NoRegister` performs standalone verification and writes `codex-fiji-mcp.toml` in the data directory. Never replace the entire Codex configuration with this snippet.

## Analyze a Western blot

Place your selected images under `input`. The paired workflow requires single-page, single-channel unsigned 8-bit or 16-bit grayscale TIFFs. Use the original pixel data. Other image tools also accept PNG, JPEG, BMP and GIF.

> Import run01/target.tif and run01/control.tif. Display them side by side. The three lanes run left to right, with dark bands on a light background. Use the first lane as reference. Show both overlays with local backgrounds and wait for my approval.

1. Call `import_image` for each relative path. Use the returned IDs with `open_image_pair` and `prepare_wb`. For automatic proposals use `{"lane_count": 3, "polarity": "dark", "reference": 1}`. Use `bright` for bright bands. A single TIFF can contain both panels.
2. Inspect the target and control previews with `get_workflow_preview`. Confirm polarity, sample order, reference, band boundaries and local backgrounds. To adjust the regions, supply `pairs` to `prepare_wb` again. Each rectangle is `[x, y, width, height]` in pixels from the upper left. Keep ROI dimensions equal.
3. After explicit approval, retain the complete returned `job`, including its `confirmation_token`, set `confirmed` to `true` and send it in `submit_batch(jobs=[...])`. Prepare a fresh job if an image, ROI, parameter or method version changes.
4. Follow `get_batch_status`. Use successful jobs only after checking lane QC and the Fiji comparison. `cancel_batch` stops at a job boundary. `rerun_workflow` uses the saved snapshots and versions and creates new output.

For two images with matching coordinates, you can specify one lane in `pairs` as follows.

```json
[
  {
    "sample": "A",
    "target": [20, 44, 24, 12],
    "target_background": [20, 60, 24, 12],
    "control": [20, 44, 24, 12],
    "control_background": [20, 60, 24, 12]
  }
]
```

### Interpret the results

For a bright band the net signal is its pixel sum minus the sum of its equal-area background. For a dark band the subtraction reverses. The method accounts for inverted lookup tables. The normalized ratio divides the net target signal by the net control signal. Fold change divides each ratio by the reference ratio.

Check flags for saturation, zero pixels and nonpositive net signals. Invalid lanes can have missing ratios. An invalid reference prevents fold calculation. These checks cannot establish exposure linearity, antibody specificity or correct sample pairing.

Under `output/workflows/batches/<batch_id>/`, keep the manifest, snapshots, hashes, method versions, parameters and ROIs together. Western blot results include `results.csv`, `results.xlsx`, `western-result.json`, overlays, an ROI ZIP, the executed macro, `fiji-results.csv` and `fiji-comparison.json`. Python and Fiji measurements must agree within relative and absolute tolerances of `1e-6`. Mismatches fail the job and retain diagnostics.

## Tool reference

Version **0.3.1** exposes **29 tools**. The built-in analysis method is **Western blot target / loading control, v1**. Call `list_methods` to see the methods available on your machine, including any you have added.

| Purpose | Tools |
| --- | --- |
| Health and events | `fiji_status`, `fiji_events`, `fiji_logs` |
| Images | `import_image`, `list_images`, `image_thumbnail`, `open_image_pair`, `get_image_info` |
| Regions and overlays | `set_roi`, `get_roi`, `get_roi_manager`, `set_overlay`, `get_overlay` |
| Methods | `list_methods`, `get_method`, `validate_method`, `create_method`, `version_method` |
| Western blot review | `prepare_wb`, `get_workflow_preview` |
| Batch control | `submit_batch`, `get_batch_status`, `cancel_batch`, `rerun_workflow` |
| Trusted custom execution | `run_macro`, `run_script`, `run_command`, `wait_for_execution`, `kill_execution` |

### Add an analysis method

Custom execution is off on new installations. The built-in Western blot method works with it disabled. Review the exact script, risks and data paths before using `-EnableCustomScripts`. Restore the restriction with `-DisableCustomScripts`. Custom code runs with the Windows account's permissions. Confirmation flags and pattern checks cannot contain malicious code.

`validate_method` checks metadata and the script envelope. Review the syntax and validate the scientific procedure separately. `create_method` saves the first ImageJ macro version. `version_method` requires the previous version and a change note. Use `fijiMcpTarget`, `fijiMcpControl`, `fijiMcpParameters` and `fijiMcpOutput` inside a method. Write new files only to the provided output location. Custom replays require renewed approval.

Methods live under `output/workflows/methods`. Selected actions and script parameters are logged under `output/history`. Keep credentials out of scripts and arguments. Manual interactions with Fiji are not fully recorded.

## Troubleshooting and maintenance

| Symptom | Action |
| --- | --- |
| Registered but the tools are absent | Restart the local client, check that `fiji-research` is enabled, and try a new local session. Compare the active registration with the installation record using `--check` below. |
| Connection closes during initialization | Keep the first server error. Check the Python executable, installed package, and existing input and output directories. An isolated `server/discover` validation message can be followed by successful initialization. Check whether tool discovery and both calls actually succeed. |
| `session_storage: "temp"` | The host refused the normal scratch location. Ensure the host supplies a writable local `TEMP`, `TMP` or `TMPDIR`. Persistent outputs stay in the configured data directory. |
| `output_writable: false` | Grant the MCP process write access to the intended output directory or select an appropriate writable installation location. Avoid broad drive permissions. A bridge connection can succeed while writes fail. |
| `JavaScript engine not found` or `Cannot create plugin` for `JavaScriptScriptLanguage` | Close dedicated sessions and rerun the current installer against the same environment. A working engine is reused. Setup stops on a checksum mismatch or a broken provider. Check the dedicated copy’s `jars` directory and ASM dependencies before retrying. The normal `[fiji-mcp] WebSocket listening` line can still open the Log window. |
| Java remains active or a DLL is locked | Close the dedicated session. Check the printed direct JVM path for `bin\server\jvm.dll`. Do not kill unrelated Java processes. |
| A hand-edited registration conflicts | Compare the saved block and the generated snippet. Keep unrelated settings and backups. The installer refuses to overwrite an unrecognized entry. |

**Upgrade** by closing active sessions, extracting the new source and running `Install-FijiMCP.cmd`. Setup looks for the saved location and prefix. Supply the same `-InstallRoot` and `-CondaExe` if needed. Existing installations retain their script policy. Use `-Repair` to reprovision packages. `-Build` adds Maven 3.9 and rebuilds the Java bridge. The default path uses the checksum-verified JAR.

**Remove** with `Uninstall-FijiMCP.cmd -Plan` to inspect the target, then `Uninstall-FijiMCP.cmd`. Press Enter to cancel, type `UNREGISTER` to remove only a matching entry or `REMOVE` to remove an ownership-verified environment as well. Data, cache and backups remain.

### Local verification

Run from the extracted source. For a custom data location, set `$root` to that directory. The registration check launches a separate stdio client. The optional Codex test runs an isolated app server with a temporary configuration and an ephemeral thread. It makes no model turn and uses no research images.

```powershell
$root = (Get-Content -LiteralPath "$env:LOCALAPPDATA\FijiResearchMCP\location.txt" -Raw -Encoding UTF8).Trim()
$record = Join-Path $root 'install.json'
$cfg = Get-Content -LiteralPath $record -Raw -Encoding UTF8 | ConvertFrom-Json
$env:FIJI_HOME = $cfg.fiji_home
$env:FIJI_MCP_JAVA_HOME = $cfg.java_home
& $cfg.python_exe -I -B -X utf8 scripts/configure_codex.py $record --check
& $cfg.python_exe -I -B -X utf8 -m unittest discover -s tests/unit
foreach ($fixture in 'u8','u16','u16-white') {
    & $cfg.python_exe -I -B -X utf8 tests/acceptance_research.py --fixture $fixture
    if ($LASTEXITCODE) { throw "Acceptance failed ($fixture)" }
}
# Optional when a compatible Codex CLI is installed
$codex = (Get-Command codex.exe -ErrorAction Stop).Source
& $cfg.python_exe -I -B -X utf8 tests/acceptance_codex.py --codex $codex
```

## Data handling

The MCP server starts a dedicated Java process and connects to it through an authenticated loopback bridge. Standard imports use session copies. On normal stdio shutdown the server closes its JVM and removes the session directory. An abrupt host shutdown can leave scratch files. Subsequent use of the data scratch root checks for marked, inactive sessions older than 24 hours. Shared host temp folders are never scanned for deletion.

Keep sensitive images and outputs within your institution's approved boundaries. A cloud-backed client may transmit previews, logs or results to its service. Review the client and data policy before using identifiable material.

For historical context, the [archived upstream documentation](https://github.com/PeetaW/fiji-mcp/tree/main/archive/upstream) describes the fixed-port workflow that this fork no longer uses.
