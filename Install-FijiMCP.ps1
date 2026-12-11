[CmdletBinding()]
param(
    [string]$InstallRoot, [string]$CondaPrefix, [string]$CondaExe, [string]$FijiSource,
    [switch]$Uninstall, [switch]$ChooseLocation, [switch]$DownloadFiji, [switch]$PrivateManager,
    [switch]$SkipBuild, [switch]$Build, [switch]$DisableCustomScripts, [switch]$EnableCustomScripts,
    [switch]$RegisterCodex, [switch]$NoRegister, [switch]$Repair, [switch]$Plan
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (Get-Variable PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false
}

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments, [string]$Step)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Step failed (exit $LASTEXITCODE). See the first error above. Re-run the same command after fixing it."
    }
}

function Write-Utf8 {
    param([string]$Path, [string]$Content)
    [IO.File]::WriteAllText($Path, $Content, (New-Object Text.UTF8Encoding($false)))
}

function Get-Sha256 {
    param([string]$Path)
    $stream = [IO.File]::OpenRead($Path)
    $sha256 = [Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha256.ComputeHash($stream)).Replace('-', '')
    } finally {
        $sha256.Dispose()
        $stream.Dispose()
    }
}

function Set-ProcessSetting {
    param([string]$Name, $Value)
    if ($null -eq $Value) {
        Remove-Item -LiteralPath "Env:$Name" -ErrorAction SilentlyContinue
    } else {
        Set-Item -LiteralPath "Env:$Name" -Value $Value
    }
}

function Assert-RegularDirectory {
    param([string]$Path)
    if (Test-Path -LiteralPath $Path) {
        $item = Get-Item -LiteralPath $Path -Force
        if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Expected an ordinary directory at $Path."
        }
    }
}

function Assert-SeparatePaths {
    param([string]$First, [string]$Second)
    if ($First -eq $Second -or $First.StartsWith("$Second\", 'OrdinalIgnoreCase') -or
        $Second.StartsWith("$First\", 'OrdinalIgnoreCase')) {
        throw "Use separate directories for '$First' and '$Second'."
    }
}

function Test-FijiDistribution {
    param([string]$Path)
    if (!(Test-Path -LiteralPath (Join-Path $Path 'jars') -PathType Container) -or
        !(Test-Path -LiteralPath (Join-Path $Path 'plugins') -PathType Container)) {
        return $false
    }
    return [bool](Get-ChildItem -LiteralPath (Join-Path $Path 'jars') -Filter 'ij-*.jar' -File |
        Select-Object -First 1)
}

function Test-BridgeJar {
    param([string]$Path)
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Bridge JAR not found: $Path."
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($Path)
    try {
        if (!$archive.GetEntry('com/fiji/mcp/bridge/ResearchSession.class') -or
            !$archive.GetEntry('com/fiji/mcp/bridge/ResearchMain.class')) {
            throw "Bridge JAR is missing the Fiji Research classes: $Path. Use -Build to compile from source."
        }
    } finally {
        $archive.Dispose()
    }
}

function Install-PortableFiji {
    param([string]$Destination, [string]$LocalSource, [string]$Downloads)
    Assert-RegularDirectory $Destination
    if (Test-Path -LiteralPath $Destination) {
        if (!(Test-FijiDistribution $Destination)) {
            throw "An incomplete or unrelated directory exists at $Destination. Move it aside before retrying."
        }
        Write-Host "Using the existing dedicated Fiji at $Destination."
        return
    }

    $opt = Split-Path -Parent $Destination
    Assert-RegularDirectory $opt
    New-Item -Path $opt -ItemType Directory -Force | Out-Null
    $staging = Join-Path $opt ('.fiji-mcp-fiji-' + [guid]::NewGuid().ToString('N'))
    New-Item -Path $staging -ItemType Directory | Out-Null
    try {
        if ($LocalSource) {
            $distribution = Join-Path $staging 'Fiji.app'
            & "$env:SystemRoot\System32\robocopy.exe" $LocalSource $distribution /E /XJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD java /XF 'fiji-mcp-bridge-*.jar'
            if ($LASTEXITCODE -ge 8) { throw "Copying portable Fiji failed (robocopy exit $LASTEXITCODE)." }
        } else {
            $uri = 'https://downloads.imagej.net/fiji/latest/fiji-latest-portable-nojava.zip'
            $zip = Join-Path $Downloads 'fiji-latest-portable-nojava.zip'
            $checksum = "$zip.sha256"
            Invoke-WebRequest "$uri.sha256" -UseBasicParsing -OutFile $checksum -TimeoutSec 60
            $expectedSha256 = [IO.File]::ReadAllText($checksum).Trim()
            if ($expectedSha256 -notmatch '^([a-fA-F0-9]{64})(?:[ \t]+\*?fiji-latest-portable-nojava\.zip)?$') {
                throw 'The official Fiji mirror returned an invalid SHA-256 checksum.'
            }
            $expectedSha256 = $Matches[1]
            if (!(Test-Path -LiteralPath $zip -PathType Leaf) -or
                (Get-Sha256 $zip) -ne $expectedSha256) {
                Write-Host 'Downloading Fiji Portable (no JDK) from the official mirror.'
                $download = "$zip.partial"
                Invoke-WebRequest $uri -UseBasicParsing -OutFile $download -TimeoutSec 3600
                if ((Get-Sha256 $download) -ne $expectedSha256) {
                    throw "Fiji download failed SHA-256 verification. Run the installer again to retry."
                }
                Move-Item -LiteralPath $download -Destination $zip -Force
            }
            [IO.Compression.ZipFile]::ExtractToDirectory($zip, $staging)
            $distribution = $staging
            if (!(Test-FijiDistribution $distribution)) {
                $candidates = @(Get-ChildItem -LiteralPath $staging -Directory |
                    Where-Object { Test-FijiDistribution $_.FullName })
                if ($candidates.Count -ne 1) {
                    throw "The verified Fiji ZIP did not contain exactly one Fiji distribution."
                }
                $distribution = $candidates[0].FullName
            }
        }
        if (!(Test-FijiDistribution $distribution)) {
            throw 'The staged Fiji copy does not contain the expected ImageJ JAR and plugins folder.'
        }
        [IO.Directory]::Move($distribution, $Destination)
    } finally {
        # Only delete the temporary directory that this invocation created under opt.
        if ((Split-Path -Parent $staging) -eq $opt -and (Test-Path -LiteralPath $staging) -and
            (Resolve-Path -LiteralPath $staging).ProviderPath -eq $staging) {
            Remove-Item -LiteralPath $staging -Recurse -Force
        }
    }
}


. (Join-Path $PSScriptRoot 'scripts\windows-setup.ps1')
if ($env:OS -ne 'Windows_NT' -or ![Environment]::Is64BitOperatingSystem -or
    $env:PROCESSOR_ARCHITECTURE -match 'ARM' -or $env:PROCESSOR_ARCHITEW6432 -match 'ARM') { throw 'Windows x64 is required.' }
if (($Build -and $SkipBuild) -or ($RegisterCodex -and $NoRegister) -or
    ($DisableCustomScripts -and $EnableCustomScripts) -or ($PrivateManager -and $CondaExe) -or
    ($DownloadFiji -and $FijiSource)) { throw 'Conflicting installation options.' }
$auto = !$InstallRoot -and !$CondaPrefix
$pointer = Join-Path $env:LOCALAPPDATA 'FijiResearchMCP\location.txt'
if ($ChooseLocation) {
    if (!$auto) { throw 'Choose a parent or specify paths, not both.' }
    $parent = Select-FijiBaseDirectory
    $InstallRoot = Join-Path $parent 'Fiji-MCP'
    $CondaPrefix = Join-Path $parent 'Fiji-MCP-Env'
}
if (!$InstallRoot) { $InstallRoot = Read-FijiLocation $pointer }
if (!$InstallRoot) { $InstallRoot = Join-Path $env:LOCALAPPDATA 'Fiji-MCP' }
$InstallRoot = [IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')
$statePath = Join-Path $InstallRoot '.install-prefix'
if (!$CondaPrefix -and [IO.File]::Exists($statePath)) {
    $CondaPrefix = [IO.File]::ReadAllText($statePath).Trim()
}
if (!$CondaPrefix) { $CondaPrefix = Join-Path (Split-Path -Parent $InstallRoot) 'Fiji-MCP-Env' }
$CondaPrefix = [IO.Path]::GetFullPath($CondaPrefix).TrimEnd('\')
Assert-LocalFolder $InstallRoot
Assert-LocalFolder $CondaPrefix
Assert-SeparatePaths $InstallRoot $CondaPrefix
Assert-SeparatePaths $InstallRoot $PSScriptRoot
Assert-SeparatePaths $CondaPrefix $PSScriptRoot
if ((Split-Path -Leaf $CondaPrefix) -match '[ #]') { throw 'Use a prefix whose final folder name has no spaces or #.' }
$recordPath = Join-Path $InstallRoot 'install.json'
$hasRecord = Test-SameInstall $recordPath $InstallRoot $CondaPrefix
if ([IO.File]::Exists($statePath)) {
    if ([IO.File]::ReadAllText($statePath).Trim() -ne $CondaPrefix) { throw 'This data directory belongs to another prefix.' }
} elseif (Test-Path -LiteralPath $CondaPrefix) {
    throw 'An unrelated environment already exists at this path. Select a new parent with -ChooseLocation.'
}
if (![IO.File]::Exists($statePath) -and [IO.Directory]::Exists($InstallRoot) -and
    (Get-ChildItem -LiteralPath $InstallRoot -Force | Select-Object -First 1)) {
    throw 'Choose a new or empty data directory. No installation marker found.'
}
if ($Uninstall) {
    Uninstall-FijiResearch -Root $InstallRoot -Prefix $CondaPrefix -SetupFolder $PSScriptRoot -Preview:$Plan
    return
}
$privateExe = Join-Path $InstallRoot '.cache\downloads\micromamba.exe'
if ($hasRecord) {
    $old = [IO.File]::ReadAllText($recordPath) | ConvertFrom-Json
    if (!$EnableCustomScripts -and !$DisableCustomScripts) { $EnableCustomScripts = [bool]$old.allow_custom_scripts }
    if (!$CondaExe -and !$PrivateManager) {
        if ($old.conda_exe -eq $privateExe) { $PrivateManager = $true }
        elseif ($old.conda_exe -match '\\Scripts\\conda\.exe$' -and
                [IO.File]::Exists($old.conda_exe)) { $CondaExe = $old.conda_exe }
    }
}
if (!$PrivateManager -and !$CondaExe) { $CondaExe = Find-CondaProgram }
if ($PrivateManager -or !$CondaExe) {
    $CondaExe = $privateExe
    $PrivateManager = $true
} else {
    $CondaExe = [IO.Path]::GetFullPath($CondaExe)
    if (![IO.File]::Exists($CondaExe)) { throw "Conda not found: $CondaExe" }
    $condaBase = Split-Path -Parent (Split-Path -Parent $CondaExe)
    # Only one dedicated child of <base>\envs is allowed inside the base.
    # Existing prefixes still require the normal data/environment pairing checks.
    if ((Split-Path -Parent $CondaPrefix) -ne (Join-Path $condaBase 'envs')) {
        Assert-SeparatePaths $CondaPrefix $condaBase
    } elseif ((Split-Path -Leaf $CondaPrefix) -in @('base','root')) {
        throw 'Choose a dedicated Conda environment name.'
    } elseif (Test-Path -LiteralPath $CondaPrefix) {
        $stamp = Join-Path $InstallRoot '.install-owner'
        $proof = Join-Path $CondaPrefix '.fiji-mcp-owner'
        if (![IO.File]::Exists($stamp) -or ![IO.File]::Exists($proof) -or
            [IO.File]::ReadAllText($stamp).Trim() -notmatch '^[a-f0-9]{32}$' -or
            [IO.File]::ReadAllText($stamp).Trim() -ne [IO.File]::ReadAllText($proof).Trim()) {
            throw 'Refusing to modify an unverified environment inside the Conda base.'
        }
    }
    Assert-SeparatePaths $InstallRoot $condaBase
}

$sourcePom = Join-Path $PSScriptRoot 'fiji-plugin\pom.xml'
$registrationHelper = Join-Path $PSScriptRoot 'scripts\configure_codex.py'
$acceptance = Join-Path $PSScriptRoot 'tests\acceptance_research.py'
$engineSetup = Join-Path $PSScriptRoot 'scripts\ensure_javascript.py'
foreach ($required in @($sourcePom, $registrationHelper, $acceptance, $engineSetup,
        (Join-Path $PSScriptRoot 'scripts\CheckJavaScript.java'), (Join-Path $PSScriptRoot 'pyproject.toml'))) {
    if (!(Test-Path -LiteralPath $required -PathType Leaf)) { throw "Extract the complete ZIP. Missing $required" }
}
$fijiHome = Join-Path $CondaPrefix 'opt\Fiji.app'
if (!$FijiSource -and !$DownloadFiji -and !(Test-Path -LiteralPath $fijiHome)) {
    $FijiSource = Get-LocalFijiPaths | Select-Object -First 1
}
if ($FijiSource) {
    $FijiSource = [IO.Path]::GetFullPath($FijiSource).TrimEnd('\')
    Assert-SeparatePaths $FijiSource $CondaPrefix
    Assert-SeparatePaths $FijiSource $InstallRoot
    Assert-RegularDirectory $FijiSource
    if (!(Test-FijiDistribution $FijiSource)) { throw "FijiSource must contain jars and plugins: $FijiSource." }
}

Write-Host 'Fiji Research MCP 0.3.2 | Windows x64'
Write-Host "Data: $InstallRoot"
Write-Host "Environment: $CondaPrefix"
Write-Host "Package manager: $CondaExe"
if (Test-FijiDistribution $fijiHome) { Write-Host "Reuse dedicated Fiji: $fijiHome" }
elseif ($FijiSource) { Write-Host "Copy local Fiji: $FijiSource" }
else { Write-Host 'Download Fiji from downloads.imagej.net and check SHA-256.' }
Write-Host 'Check the dedicated Fiji JavaScript engine. Fetch SHA-256-pinned Nashorn from Maven Central if missing.'
Write-Host "Register: $(!$NoRegister) | Custom scripts: $([bool]$EnableCustomScripts) | Maven build: $([bool]$Build)"
if ($Plan) { Write-Host 'Plan only. No changes made.'; return }
Assert-InactiveFiji $InstallRoot $CondaPrefix
[IO.Directory]::CreateDirectory($InstallRoot) | Out-Null
$lock = [IO.File]::Open((Join-Path $InstallRoot '.install.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
$environment = @{}
$processSettings = @{
    CONDARC = $null
    CONDA_PKGS_DIRS = $null
    CONDA_ENVS_PATH = $null
    CONDA_CHANNEL_PRIORITY = 'strict'
    PIP_CONFIG_FILE = 'nul'
    PYTHONNOUSERSITE = '1'
    PYTHONPATH = $null
    PYTHONHOME = $null
    PYTHONDONTWRITEBYTECODE = '1'
    VIRTUAL_ENV = $null
    PIP_USER = $null
    PIP_TARGET = $null
    PIP_PREFIX = $null
    CONDA_AUTO_UPDATE_CONDA = 'false'
    CONDA_NOTIFY_OUTDATED_CONDA = 'false'
    CONDA_SHORTCUTS = 'false'
    CONDA_PREFIX = $null
    CONDA_DEFAULT_ENV = $null
    CONDA_SHLVL = $null
    TEMP = (Join-Path $InstallRoot '.cache\temp')
    TMP = (Join-Path $InstallRoot '.cache\temp')
    TMPDIR = (Join-Path $InstallRoot '.cache\temp')
    FIJI_MCP_JAVA_HOME = $null
    MAVEN_OPTS = $null
    MAVEN_ARGS = $null
    MAVEN_SKIP_RC = '1'
    JAVA_TOOL_OPTIONS = $null
    _JAVA_OPTIONS = $null
    JDK_JAVA_OPTIONS = $null
    MAMBA_ROOT_PREFIX = (Join-Path $InstallRoot '.cache\mamba')
    CONDA_REGISTER_ENVS = 'false'
    PYTHONUTF8 = '1'
    JAVA_HOME = $null
    FIJI_HOME = $fijiHome
    FIJI_MCP_HOME = $InstallRoot
}
foreach ($name in $processSettings.Keys) {
    $environment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
$previousTls = [Net.ServicePointManager]::SecurityProtocol
$previousProgress = $ProgressPreference
$buildStage = $null
$ProgressPreference = 'SilentlyContinue'
try {
    [Net.ServicePointManager]::SecurityProtocol = $previousTls -bor [Net.SecurityProtocolType]::Tls12
    if (![IO.File]::Exists($statePath)) {
        if (Test-Path -LiteralPath $CondaPrefix) { throw 'The selected prefix is already in use.' }
        Write-Utf8 $statePath $CondaPrefix
        Write-Utf8 (Join-Path $InstallRoot '.install-owner') ([guid]::NewGuid().ToString('N'))
    }
    if (!$NoRegister) {
        Assert-LocalFolder (Split-Path -Parent $pointer)
        [IO.Directory]::CreateDirectory((Split-Path -Parent $pointer)) | Out-Null
        Write-Utf8 $pointer $InstallRoot
    }
    $cache = Join-Path $InstallRoot '.cache'
    $mavenRepository = Join-Path $cache 'maven'
    $downloads = Join-Path $cache 'downloads'
    $condaPackageCache = Join-Path $cache 'conda-pkgs'
    $condaEnvCache = Join-Path $cache 'conda-envs'
    $pipCache = Join-Path $cache 'pip'
    $mavenSettings = Join-Path $cache 'maven-settings.xml'
    foreach ($directory in @('input', 'output', '.cache')) {
        $path = Join-Path $InstallRoot $directory
        Assert-RegularDirectory $path
        New-Item -Path $path -ItemType Directory -Force | Out-Null
    }
    Assert-RegularDirectory $processSettings.TEMP
    [void][IO.Directory]::CreateDirectory($processSettings.TEMP)
    Assert-RegularDirectory $downloads
    New-Item -Path $downloads -ItemType Directory -Force | Out-Null
    $processSettings.CONDARC = Join-Path $cache 'condarc'
    $processSettings.CONDA_PKGS_DIRS = $condaPackageCache
    $processSettings.CONDA_ENVS_PATH = $condaEnvCache
    $cacheYaml = $condaPackageCache.Replace("'", "''")
    $lines = @('channels: [conda-forge]', 'register_envs: false', 'auto_update_conda: false',
        'shortcuts: false', 'pkgs_dirs:  #!final', "  - '$cacheYaml'")
    Write-Utf8 $processSettings.CONDARC (($lines -join [Environment]::NewLine) + [Environment]::NewLine)
    if ($PrivateManager) { $processSettings.CONDARC = $null }
    Write-Utf8 $mavenSettings '<settings xmlns="http://maven.apache.org/SETTINGS/1.0.0"/>'
    foreach ($name in $processSettings.Keys) {
        Set-ProcessSetting $name $processSettings[$name]
    }


    $python = Join-Path $CondaPrefix 'python.exe'
    $javaHome = Get-DirectJavaHome $CondaPrefix
    $ready = $javaHome -and [IO.File]::Exists($python) -and [IO.File]::Exists((Join-Path $CondaPrefix 'conda-meta\history'))
    $mavenMissing = $Build -and ![IO.File]::Exists((Join-Path $CondaPrefix 'Library\bin\mvn.cmd'))
    if (!$ready -or $Repair -or $mavenMissing) {
        Write-Host '[1/4] Provisioning a dedicated environment from conda-forge.'
        $action = 'create'
        if ([IO.File]::Exists((Join-Path $CondaPrefix 'conda-meta\history'))) { $action = 'install' }
        $options = @($action, '--yes', '--prefix', $CondaPrefix, '--override-channels',
            '--channel', 'conda-forge', '--strict-channel-priority', 'python=3.12', 'openjdk=21',
            'pip', 'setuptools>=68', 'wheel')
        if ($Build) { $options += 'maven=3.9' }
        if ($PrivateManager) {
            Get-PrivateManager $CondaExe
            $options = @('--no-rc', '--root-prefix', $env:MAMBA_ROOT_PREFIX) + $options
        }
        if ($action -eq 'create' -and (Test-Path -LiteralPath $CondaPrefix)) {
            throw 'An unverified environment appeared during setup. Check the selected prefix.'
        }
        if ($PrivateManager) {
            Invoke-Checked $CondaExe $options 'Environment setup'
        } else {
            Invoke-IsolatedConda $CondaExe $options $cache $condaPackageCache
        }
        $javaHome = Get-DirectJavaHome $CondaPrefix
    } else { Write-Host '[1/4] Reusing Python and OpenJDK from the paired environment.' }

    if (!$javaHome) { throw 'Direct JDK executable or bin\server\jvm.dll missing. Retry with -Repair.' }
    $ownerPath = Join-Path $InstallRoot '.install-owner'
    if ([IO.File]::Exists($ownerPath)) {
        $owner = [IO.File]::ReadAllText($ownerPath).Trim()
        $ownerFile = Join-Path $CondaPrefix '.fiji-mcp-owner'
        if ($owner -notmatch '^[a-f0-9]{32}$') { throw 'Invalid installation identifier.' }
        if ([IO.File]::Exists($ownerFile)) {
            if ([IO.File]::ReadAllText($ownerFile).Trim() -ne $owner) { throw 'Environment ownership mismatch.' }
        } elseif (!$ready) { Write-Utf8 $ownerFile $owner }
    }
    Write-Host "Direct JVM: $javaHome"
    $env:JAVA_HOME = $javaHome
    $env:FIJI_MCP_JAVA_HOME = $javaHome
    $savedPath = $env:PATH
    $env:PATH = "$javaHome\bin;$CondaPrefix;$CondaPrefix\Library\bin;$CondaPrefix\Scripts;$env:SystemRoot\System32;$env:SystemRoot"
    Invoke-Checked (Join-Path $javaHome 'bin\java.exe') @('-version') 'Java version check'
    Invoke-Checked $python @('-I','-B','-c',
        'import pathlib,sys; assert sys.version_info[:2] == (3,12) and pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve(); print(sys.version)',
        $CondaPrefix) 'Python environment identity and version'

    Write-Host '[2/4] Preparing Fiji and the research bridge.'
    $buildStage = Join-Path $cache ('.build-' + [guid]::NewGuid().ToString('N'))
    New-Item -Path $buildStage -ItemType Directory | Out-Null
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'pyproject.toml') -Destination $buildStage
    foreach ($metadata in @('README.md', 'LICENSE')) {
        $file = Join-Path $PSScriptRoot $metadata
        if (Test-Path -LiteralPath $file -PathType Leaf) { Copy-Item -LiteralPath $file -Destination $buildStage }
    }
    $stagedSrc = Join-Path $buildStage 'src'
    & "$env:SystemRoot\System32\robocopy.exe" (Join-Path $PSScriptRoot 'src') $stagedSrc /E /XJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD __pycache__
    if ($LASTEXITCODE -ge 8) { throw "Staging the Python package failed (robocopy exit $LASTEXITCODE)." }

    $jarName = 'fiji-mcp-bridge-0.1.0.jar'
    $packageJar = Join-Path $stagedSrc "fiji_mcp\data\$jarName"
    New-Item -Path (Split-Path -Parent $packageJar) -ItemType Directory -Force | Out-Null
    if (!$Build) {
        Write-Host 'Using the bridge JAR bundled with the source distribution.'
        Test-BridgeJar $packageJar
        if ((Get-Sha256 $packageJar) -ne "D23447452D91F8C379499EF4735E494405955F62461A91CFB35643FA4405C00F") { throw "Unexpected bundled bridge SHA-256. Re-download a clean source ZIP or build from source." }
    } else {
        Write-Host 'Building the Fiji bridge JAR from Java source.'
        $stagedPlugin = Join-Path $buildStage 'fiji-plugin'
        New-Item -Path $stagedPlugin -ItemType Directory | Out-Null
        Copy-Item -LiteralPath $sourcePom -Destination $stagedPlugin
        & robocopy.exe (Join-Path $PSScriptRoot 'fiji-plugin\src') (Join-Path $stagedPlugin 'src') /E /XJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
        if ($LASTEXITCODE -ge 8) { throw "Staging the Java source failed (robocopy exit $LASTEXITCODE)." }
        $sourcePom = Join-Path $stagedPlugin 'pom.xml'
        Invoke-Checked (Join-Path $CondaPrefix 'Library\bin\mvn.cmd') @( '--batch-mode', '--no-transfer-progress', '--settings',
            $mavenSettings, '--global-settings', $mavenSettings, "-Dmaven.repo.local=$mavenRepository",
            '-Dmaven.test.skip=true', '-f', $sourcePom, 'clean', 'package') 'Maven build'
        $builtJar = Join-Path $stagedPlugin "target\$jarName"
        Test-BridgeJar $builtJar
        Copy-Item -LiteralPath $builtJar -Destination $packageJar -Force
    }

    Install-PortableFiji $fijiHome $FijiSource $downloads
    $plugins = Join-Path $fijiHome 'plugins'
    Assert-RegularDirectory $plugins
    $extraBridges = @(Get-ChildItem -LiteralPath $plugins -Filter 'fiji-mcp-bridge-*.jar' -File |
        Where-Object { $_.Name -ne $jarName })
    if ($extraBridges.Count -gt 0) { throw "Remove alternate bridge versions from the dedicated Fiji plugins folder before retrying: $plugins." }
    $installedJar = Join-Path $plugins $jarName
    if (![IO.File]::Exists($installedJar) -or (Get-Sha256 $packageJar) -ne (Get-Sha256 $installedJar)) {
        Copy-Item -LiteralPath $packageJar -Destination $installedJar -Force
    }
    if ((Get-Sha256 $packageJar) -ne (Get-Sha256 $installedJar)) {
        throw 'The installed Fiji bridge JAR does not match the verified package JAR.'
    }


    if ($Repair -or $Build -or !(Test-InstalledPackage $CondaPrefix $buildStage)) {
        Write-Host 'Installing the local package.'
        Invoke-Checked $python @('-I','-m','pip','--isolated','--disable-pip-version-check',
            '--cache-dir',$pipCache,'install','--no-user','--no-build-isolation','--index-url','https://pypi.org/simple',$buildStage) 'Python package installation'
    } else { Write-Host 'Installed package matches this release.' }
    Invoke-Checked $python @('-I','-m','pip','--isolated','--disable-pip-version-check','check') 'Package consistency'
    Invoke-Checked $python @('-I','-B','-X','utf8',$engineSetup) 'Fiji JavaScript engine check'
    Write-Host '[3/4] Testing synthetic Western blots, replay, shutdown and cleanup.'
    Invoke-Checked $python @('-I','-B','-X','utf8',$acceptance) 'Fiji Research acceptance test'

    $record = @{
        install_root = $InstallRoot
        conda_prefix = $CondaPrefix
        fiji_home = $fijiHome
        java_home = $javaHome
        python_exe = $python
        conda_exe = $CondaExe
        allow_custom_scripts = [bool]$EnableCustomScripts
        private_manager = [bool]$PrivateManager
        version = '0.3.2'
        direct_stdio = $true
        tool_timeout_sec = 180
    }
    $pending = Join-Path $InstallRoot '.install-pending.json'
    Write-Utf8 $pending (($record | ConvertTo-Json) + [Environment]::NewLine)
    Write-Host '[4/4] Verifying MCP status and methods using the final command.'
    $helperArgs = @('-I','-B','-X','utf8',$registrationHelper,$pending)
    if (!$NoRegister) { $helperArgs += '--register' }
    if ($hasRecord) { $helperArgs += @('--previous',$recordPath) }
    Invoke-Checked $python $helperArgs 'MCP verification and Codex configuration'
    if ([IO.File]::Exists($recordPath)) {
        [IO.File]::Replace($pending,$recordPath,(Join-Path $InstallRoot ('install-' + [guid]::NewGuid().ToString('N') + '.bak')))
    } else { [IO.File]::Move($pending,$recordPath) }
    Write-Host "Input: $(Join-Path $InstallRoot 'input')"
    Write-Host "Output: $(Join-Path $InstallRoot 'output')"
    if ($NoRegister) { Write-Host 'PASS: standalone verification, Codex registration not requested.' }
    else {
        Write-Host 'PASS: fiji-research registered. Separate stdio test passed.'
        Write-Host 'Restart the client and call fiji_status and list_methods natively in a new local session.'
    }
} finally {
    if (Get-Variable savedPath -Scope Local -ErrorAction SilentlyContinue) { $env:PATH = $savedPath }
    if ($buildStage -and (Split-Path -Parent $buildStage) -eq $cache -and (Test-Path -LiteralPath $buildStage) -and
        (Resolve-Path -LiteralPath $buildStage).ProviderPath -eq $buildStage) {
        Remove-Item -LiteralPath $buildStage -Recurse -Force -ErrorAction Continue
    }
    foreach ($name in $environment.Keys) {
        Set-ProcessSetting $name $environment[$name]
    }
    [Net.ServicePointManager]::SecurityProtocol = $previousTls
    $ProgressPreference = $previousProgress
    $lock.Dispose()
}
