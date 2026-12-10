[CmdletBinding()]
param(
    [string]$InstallRoot = 'D:\Fiji-MCP',
    [string]$CondaPrefix = 'D:\miniconda env\fiji_mcp_env',
    [string]$CondaExe = "$env:USERPROFILE\miniconda3\Scripts\conda.exe",
    [string]$FijiSource,
    [switch]$SkipBuild,
    [switch]$DisableCustomScripts,
    [switch]$RegisterCodex,
    [switch]$Plan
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
        throw "$Step failed (exit $LASTEXITCODE)."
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
            throw "Bridge JAR is missing the Fiji Research classes: $Path. Run without -SkipBuild to compile from source."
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
            & robocopy.exe $LocalSource $distribution /E /XJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD java /XF 'fiji-mcp-bridge-*.jar'
            if ($LASTEXITCODE -ge 8) { throw "Copying portable Fiji failed (robocopy exit $LASTEXITCODE)." }
        } else {
            $uri = 'https://downloads.imagej.net/fiji/latest/fiji-latest-portable-nojava.zip'
            $zip = Join-Path $Downloads 'fiji-latest-portable-nojava.zip'
            $checksum = "$zip.sha256"
            Invoke-WebRequest "$uri.sha256" -UseBasicParsing -OutFile $checksum -TimeoutSec 60
            $expectedSha256 = [IO.File]::ReadAllText($checksum).Trim()
            if ($expectedSha256 -notmatch '^[a-fA-F0-9]{64}$') {
                throw 'The official Fiji mirror returned an invalid SHA-256 checksum.'
            }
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
        if ((Split-Path -Parent $staging) -eq $opt -and (Test-Path -LiteralPath $staging)) {
            Remove-Item -LiteralPath $staging -Recurse -Force
        }
    }
}

$InstallRoot = [IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')
$CondaPrefix = [IO.Path]::GetFullPath($CondaPrefix).TrimEnd('\')
$CondaExe = [IO.Path]::GetFullPath($CondaExe)
if ($InstallRoot -match '^[A-Za-z]:$' -or $CondaPrefix -match '^[A-Za-z]:$') {
    throw 'Choose dedicated folders below the drive root.'
}
Assert-SeparatePaths $InstallRoot $CondaPrefix
Assert-SeparatePaths $CondaPrefix $PSScriptRoot
$condaBase = Split-Path -Parent (Split-Path -Parent $CondaExe)
Assert-SeparatePaths $CondaPrefix $condaBase

$sourcePom = Join-Path $PSScriptRoot 'fiji-plugin\pom.xml'
$registrationHelper = Join-Path $PSScriptRoot 'scripts\configure_codex.py'
$acceptance = Join-Path $PSScriptRoot 'tests\acceptance_research.py'
foreach ($required in @($CondaExe, $sourcePom, $registrationHelper, $acceptance, (Join-Path $PSScriptRoot 'pyproject.toml'))) {
    if (!(Test-Path -LiteralPath $required -PathType Leaf)) { throw "Required file not found: $required." }
}
$fijiHome = Join-Path $CondaPrefix 'opt\Fiji.app'
if ($FijiSource) {
    $FijiSource = [IO.Path]::GetFullPath($FijiSource).TrimEnd('\')
    Assert-SeparatePaths $FijiSource $CondaPrefix
    Assert-SeparatePaths $FijiSource $InstallRoot
    Assert-RegularDirectory $FijiSource
    if (!(Test-FijiDistribution $FijiSource)) {
        throw "FijiSource must point to the unpacked Fiji folder containing jars and plugins: $FijiSource."
    }
}

Write-Host "Project data: $InstallRoot"
Write-Host "Conda prefix: $CondaPrefix"
Write-Host "Dedicated Fiji: $fijiHome"
if ($FijiSource) { Write-Host "Copy Fiji from: $FijiSource" }
if ($Plan) {
    Write-Host "Plan only. Build from Java source: $(!$SkipBuild). Register Codex: $($RegisterCodex.IsPresent). Custom scripts enabled: $(!$DisableCustomScripts)."
    return
}

Assert-RegularDirectory $InstallRoot
Assert-RegularDirectory $CondaPrefix
New-Item -Path $InstallRoot -ItemType Directory -Force | Out-Null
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
    FIJI_MCP_JAVA_HOME = $null
    MAVEN_OPTS = $null
    MAVEN_ARGS = $null
    MAVEN_SKIP_RC = '1'
    JAVA_TOOL_OPTIONS = $null
    _JAVA_OPTIONS = $null
    JDK_JAVA_OPTIONS = $null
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
    $statePath = Join-Path $InstallRoot '.install-prefix'
    if (Test-Path -LiteralPath $statePath -PathType Leaf) {
        if (([IO.File]::ReadAllText($statePath)).Trim() -ne $CondaPrefix) {
            throw "$InstallRoot is already paired with a different prefix. Choose another InstallRoot."
        }
    } elseif (Test-Path -LiteralPath $CondaPrefix) {
        throw "The prefix $CondaPrefix already exists. Choose a new prefix to avoid changing another environment."
    } else {
        Write-Utf8 $statePath "$CondaPrefix"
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
    New-Item -Path $downloads -ItemType Directory -Force | Out-Null
    $processSettings.CONDARC = Join-Path $cache 'condarc'
    $processSettings.CONDA_PKGS_DIRS = $condaPackageCache
    $processSettings.CONDA_ENVS_PATH = $condaEnvCache
    Write-Utf8 $processSettings.CONDARC "channels: [conda-forge]$([Environment]::NewLine)register_envs: false"
    Write-Utf8 $mavenSettings '<settings xmlns="http://maven.apache.org/SETTINGS/1.0.0"/>'
    foreach ($name in $processSettings.Keys) {
        Set-ProcessSetting $name $processSettings[$name]
    }

    Write-Host 'Provisioning Python 3.12, OpenJDK 21 and Maven 3.9 from conda-forge.'
    $action = 'create'
    if (Test-Path -LiteralPath (Join-Path $CondaPrefix 'conda-meta\history') -PathType Leaf) { $action = 'install' }
    Invoke-Checked $CondaExe @($action, '--yes', '--prefix', $CondaPrefix, '--override-channels',
        '--channel', 'conda-forge', '--strict-channel-priority', 'python=3.12', 'openjdk=21', 'maven=3.9', 'pip') 'Conda environment setup'

    $javaHome = $null
    $javaCandidates = @((Join-Path $CondaPrefix 'Library'), $CondaPrefix)
    $jdkMetadata = Get-ChildItem -LiteralPath (Join-Path $CondaPrefix 'conda-meta') -Filter 'openjdk-*.json' -File
    foreach ($metadataFile in $jdkMetadata) {
        $jdkFiles = (Get-Content -LiteralPath $metadataFile.FullName -Raw | ConvertFrom-Json).files
        foreach ($file in $jdkFiles) {
            if ($file -match '(^|[/\\])bin[/\\]javac\.exe$') {
                $javac = Join-Path $CondaPrefix $file
                $javaCandidates += Split-Path -Parent (Split-Path -Parent $javac)
            }
        }
    }
    foreach ($candidate in $javaCandidates) {
        if ((Test-Path -LiteralPath (Join-Path $candidate 'bin\java.exe') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $candidate 'bin\javac.exe') -PathType Leaf)) {
            $javaHome = $candidate
            break
        }
    }
    if (!$javaHome) { throw "OpenJDK java.exe and javac.exe not found under $CondaPrefix." }
    $env:JAVA_HOME = $javaHome
    $env:FIJI_MCP_JAVA_HOME = $javaHome
    $python = Join-Path $CondaPrefix 'python.exe'
    $run = @('run', '--no-capture-output', '--prefix', $CondaPrefix)
    Invoke-Checked $CondaExe ($run + @((Join-Path $javaHome 'bin\java.exe'), '-version')) 'Java version check'
    Invoke-Checked $CondaExe ($run + @($python, '-I', '-c', 'import sys; assert sys.version_info[:2] == (3, 12); print(sys.version)')) 'Python version check'

    $buildStage = Join-Path $cache ('.build-' + [guid]::NewGuid().ToString('N'))
    New-Item -Path $buildStage -ItemType Directory | Out-Null
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'pyproject.toml') -Destination $buildStage
    foreach ($metadata in @('README.md', 'LICENSE')) {
        $file = Join-Path $PSScriptRoot $metadata
        if (Test-Path -LiteralPath $file -PathType Leaf) { Copy-Item -LiteralPath $file -Destination $buildStage }
    }
    $stagedSrc = Join-Path $buildStage 'src'
    & robocopy.exe (Join-Path $PSScriptRoot 'src') $stagedSrc /E /XJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD __pycache__
    if ($LASTEXITCODE -ge 8) { throw "Staging the Python package failed (robocopy exit $LASTEXITCODE)." }

    $jarName = 'fiji-mcp-bridge-0.1.0.jar'
    $packageJar = Join-Path $stagedSrc "fiji_mcp\data\$jarName"
    New-Item -Path (Split-Path -Parent $packageJar) -ItemType Directory -Force | Out-Null
    if ($SkipBuild) {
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
        Invoke-Checked $CondaExe ($run + @('mvn', '--batch-mode', '--no-transfer-progress', '--settings',
            $mavenSettings, '--global-settings', $mavenSettings, "-Dmaven.repo.local=$mavenRepository",
            '-Dmaven.test.skip=true', '-f', $sourcePom, 'clean', 'package')) 'Maven build'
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
    Copy-Item -LiteralPath $packageJar -Destination $installedJar -Force
    if ((Get-Sha256 $packageJar) -ne (Get-Sha256 $installedJar)) {
        throw 'The installed Fiji bridge JAR does not match the verified package JAR.'
    }

    Write-Host 'Installing the local Python package.'
    Invoke-Checked $CondaExe ($run + @($python, '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check',
        '--cache-dir', $pipCache, 'install', '--index-url', 'https://pypi.org/simple', $buildStage)) 'Python package installation'

    Write-Host 'Checking the dedicated Fiji bridge and Western blot workflow with synthetic images.'
    Invoke-Checked $CondaExe ($run + @($python, '-I', $acceptance)) 'Fiji Research acceptance test'

    $record = @{
        install_root = $InstallRoot
        conda_prefix = $CondaPrefix
        fiji_home = $fijiHome
        java_home = $javaHome
        python_exe = $python
        conda_exe = $CondaExe
        allow_custom_scripts = !$DisableCustomScripts
    }
    $recordPath = Join-Path $InstallRoot 'install.json'
    Write-Utf8 $recordPath (($record | ConvertTo-Json) + [Environment]::NewLine)
    $helperArgs = $run + @($python, '-I', $registrationHelper, $recordPath)
    if ($RegisterCodex) { $helperArgs += '--register' }
    Invoke-Checked $CondaExe $helperArgs 'MCP stdio smoke test and Codex configuration'

    Write-Host "Install complete. Settings: $recordPath"
    Write-Host "Research folders: $(Join-Path $InstallRoot 'input') and $(Join-Path $InstallRoot 'output')"
} finally {
    if ($buildStage -and (Split-Path -Parent $buildStage) -eq $cache -and (Test-Path -LiteralPath $buildStage)) {
        Remove-Item -LiteralPath $buildStage -Recurse -Force -ErrorAction Continue
    }
    foreach ($name in $environment.Keys) {
        Set-ProcessSetting $name $environment[$name]
    }
    [Net.ServicePointManager]::SecurityProtocol = $previousTls
    $ProgressPreference = $previousProgress
    $lock.Dispose()
}

