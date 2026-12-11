# Windows PowerShell 5.1 compatible. Detection does not run a discovered executable.
function Get-LocalFijiPaths {
    $bases = @($env:USERPROFILE, $env:LOCALAPPDATA, $env:ProgramFiles)
    foreach ($drive in [IO.DriveInfo]::GetDrives()) {
        if ($drive.DriveType -eq 'Fixed' -and $drive.IsReady) {
            $bases += $drive.RootDirectory.FullName
        }
    }
    foreach ($base in $bases) {
        if ($base) {
            foreach ($tail in @('Fiji.app', 'Fiji', 'Fiji imagej\Fiji.app', 'Fiji\Fiji.app')) {
                $path = [IO.Path]::Combine($base, $tail)
                if (Test-FijiDistribution $path) { $path }
            }
        }
    }
}

function Find-CondaProgram {
    $paths = @($env:CONDA_EXE)
    foreach ($base in @($env:USERPROFILE, $env:LOCALAPPDATA, $env:ProgramData)) {
        if ($base) {
            foreach ($name in @('miniconda3', 'miniforge3', 'anaconda3', 'mambaforge')) {
                $paths += [IO.Path]::Combine($base, $name, 'Scripts', 'conda.exe')
            }
        }
    }
    $paths += @((Get-Command conda.exe -CommandType Application -All -ErrorAction SilentlyContinue) |
        ForEach-Object { $_.Source })
    foreach ($path in $paths) {
        if ($path -and [IO.Path]::IsPathRooted($path) -and
            $path -match '\\Scripts\\conda\.exe$' -and [IO.File]::Exists($path)) {
            return [IO.Path]::GetFullPath($path)
        }
    }
}

function Invoke-IsolatedConda {
    param([string]$Program, [string[]]$Options, [string]$Cache, [string]$PackageCache)
    # Scope Conda profile writes to setup. Codex registration must use the real profile.
    $profileDir = Join-Path $Cache 'profile'
    $manager = Split-Path -Parent (Split-Path -Parent $Program)
    $scoped = @{
        HOME = $profileDir
        USERPROFILE = $profileDir
        APPDATA = (Join-Path $profileDir 'AppData\Roaming')
        LOCALAPPDATA = (Join-Path $profileDir 'AppData\Local')
        PATH = "$manager;$manager\Library\bin;$manager\Scripts;$env:SystemRoot\System32;$env:SystemRoot;$env:SystemRoot\System32\Wbem"
    }
    foreach ($dir in @($profileDir, (Join-Path $profileDir 'AppData'), $scoped.APPDATA, $scoped.LOCALAPPDATA)) {
        Assert-RegularDirectory $dir
        [void][IO.Directory]::CreateDirectory($dir)
    }
    $saved = @{}
    Push-Location -LiteralPath $Cache
    try {
        foreach ($name in $scoped.Keys) {
            $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
            Set-ProcessSetting $name $scoped[$name]
        }
        $raw = & $Program config --show pkgs_dirs register_envs --json
        if ($LASTEXITCODE -ne 0) { throw 'Conda cache check failed. Check your Conda version or use -PrivateManager.' }
        $cfg = ($raw -join [Environment]::NewLine) | ConvertFrom-Json
        if (@($cfg.pkgs_dirs).Count -ne 1 -or $cfg.pkgs_dirs[0] -ne $PackageCache -or $cfg.register_envs) {
            throw 'Unexpected shared package cache or registration setting. No environment changes made.'
        }
        Invoke-Checked $Program $Options 'Environment setup'
    } finally {
        foreach ($name in $saved.Keys) { Set-ProcessSetting $name $saved[$name] }
        Pop-Location
    }
}

function Get-PrivateManager {
    param([string]$Target)
    $uri = 'https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-win-64.exe'
    $digest = 'f8b4284bd4eb1134122eaf93b3ea6c7be567e596de5829e1a6f478e34e41974a'
    if (!(Test-Path -LiteralPath $Target -PathType Leaf)) {
        Write-Host 'Fetching the private micromamba bootstrap (Windows x64).'
        $part = "$Target.$([guid]::NewGuid().ToString('N')).part"
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $part -TimeoutSec 600
            if ((Get-Sha256 $part) -ne $digest) { throw 'Micromamba SHA-256 mismatch.' }
            [IO.File]::Move($part, $Target)
        } finally {
            if ([IO.File]::Exists($part)) { [IO.File]::Delete($part) }
        }
    }
    if ((Get-Sha256 $Target) -ne $digest) { throw 'Unverified micromamba executable. Installation stopped.' }
}

function Select-FijiBaseDirectory {
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = 'Select a writable parent for Fiji-MCP and Fiji-MCP-Env'
    try {
        if ($dialog.ShowDialog() -ne 'OK') { throw 'Folder selection cancelled.' }
        return $dialog.SelectedPath
    } finally {
        $dialog.Dispose()
    }
}

function Read-FijiLocation {
    param([string]$Pointer)
    if ([IO.File]::Exists($Pointer)) {
        $root = [IO.File]::ReadAllText($Pointer).Trim()
        if ([IO.Path]::IsPathRooted($root) -and [IO.File]::Exists([IO.Path]::Combine($root, '.install-prefix'))) {
            return $root
        }
    }
    foreach ($parent in @($env:LOCALAPPDATA, 'D:\')) {
        $root = [IO.Path]::Combine($parent, 'Fiji-MCP')
        if ([IO.File]::Exists([IO.Path]::Combine($root, '.install-prefix'))) { return $root }
    }
}

function Assert-LocalFolder {
    param([string]$Directory)
    if ($Directory -notmatch '^[A-Za-z]:\\.+') { throw "Choose a local directory, not a drive root: $Directory" }
    $current = $Directory
    while ($current -and $current.Length -gt 3) {
        Assert-RegularDirectory $current
        $current = [IO.Path]::GetDirectoryName($current)
    }
}

function Get-DirectJavaHome {
    param([string]$Prefix)
    # A Conda shim in Library\bin starts a grandchild. Supervise the actual JVM.
    foreach ($tail in @('Library\lib\jvm', 'Library', '')) {
        $homePath = [IO.Path]::Combine($Prefix, $tail)
        if ([IO.File]::Exists([IO.Path]::Combine($homePath, 'bin\java.exe')) -and
            [IO.File]::Exists([IO.Path]::Combine($homePath, 'bin\javac.exe')) -and
            [IO.File]::Exists([IO.Path]::Combine($homePath, 'bin\server\jvm.dll'))) {
            return $homePath
        }
    }
}

function Test-InstalledPackage {
    param([string]$Prefix, [string]$Source)
    $installed = Join-Path $Prefix 'Lib\site-packages\fiji_mcp'
    $pkg = Join-Path $Source 'src\fiji_mcp'
    foreach ($item in Get-ChildItem -LiteralPath $pkg -Recurse -File) {
        if ($item.Extension -notin @('.py', '.ijm', '.jar')) { continue }
        $dest = Join-Path $installed $item.FullName.Substring($pkg.Length + 1)
        if (![IO.File]::Exists($dest) -or (Get-Sha256 $item.FullName) -ne (Get-Sha256 $dest)) { return $false }
    }
    return [IO.File]::Exists((Join-Path $Prefix 'Lib\site-packages\fiji_mcp-0.3.2.dist-info\METADATA'))
}

function Test-SameInstall {
    param([string]$Record, [string]$DataPath, [string]$Prefix)
    if (![IO.File]::Exists($Record)) { return $false }
    $info = [IO.File]::ReadAllText($Record) | ConvertFrom-Json
    if ($info.install_root -ne $DataPath -or $info.conda_prefix -ne $Prefix -or
        $info.python_exe -ne (Join-Path $Prefix 'python.exe') -or
        $info.fiji_home -ne (Join-Path $Prefix 'opt\Fiji.app')) {
        throw 'The installation record disagrees with the selected directories.'
    }
    return $true
}

function Assert-InactiveFiji {
    param([string]$DataPath, [string]$Prefix)
    $scratch = Join-Path $DataPath '.session-scratch'
    if (Test-Path -LiteralPath $scratch -PathType Container) {
        foreach ($session in Get-ChildItem -LiteralPath $scratch -Directory -Filter 'session-*') {
            $marker = Join-Path $session.FullName '.fiji-research-owner'
            if ([IO.File]::Exists($marker)) {
                $owner = [IO.File]::ReadAllLines($marker)
                if ($owner.Count -ge 2 -and $owner[1] -match '^[0-9]+$' -and
                    (Get-Process -Id ([int]$owner[1]) -ErrorAction SilentlyContinue)) {
                    throw 'Close active Fiji Research sessions before changing this installation.'
                }
            }
        }
    }
    foreach ($process in Get-Process -Name java,python -ErrorAction SilentlyContinue) {
        if ($process.Path -and $process.Path.StartsWith("$Prefix\", 'OrdinalIgnoreCase')) {
            throw 'Close applications using the dedicated Fiji environment and retry.'
        }
    }
}

function Uninstall-FijiResearch {
    param([string]$Root, [string]$Prefix, [string]$SetupFolder, [switch]$Preview)
    $state = Join-Path $Root '.install-prefix'
    $record = Join-Path $Root 'install.json'
    $pythonExe = Join-Path $Prefix 'python.exe'
    if (![IO.File]::Exists($state) -or [IO.File]::ReadAllText($state).Trim() -ne $Prefix -or
        !(Test-SameInstall $record $Root $Prefix) -or ![IO.File]::Exists($pythonExe)) {
        throw 'No complete, paired installation found here. Nothing removed.'
    }
    $stamp = Join-Path $Root '.install-owner'
    $proof = Join-Path $Prefix '.fiji-mcp-owner'
    $owns = [IO.File]::Exists($stamp) -and [IO.File]::Exists($proof) -and
        [IO.File]::ReadAllText($stamp).Trim() -match '^[a-f0-9]{32}$' -and
        [IO.File]::ReadAllText($stamp).Trim() -eq [IO.File]::ReadAllText($proof).Trim() -and
        [IO.File]::Exists((Join-Path $Prefix 'conda-meta\history')) -and
        [IO.File]::Exists((Join-Path $Prefix 'Lib\site-packages\fiji_mcp\research.py'))
    Write-Host "Data and results will be kept: $Root"
    Write-Host "Dedicated environment: $Prefix"
    if (!$owns) { Write-Host 'Legacy installation or missing ownership proof. Only unregister is available.' }
    if ($Preview) { Write-Host "Plan only. Managed environment removal available: $owns"; return }
    $handle = [IO.File]::Open((Join-Path $Root '.install.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    try {
        Assert-InactiveFiji $Root $Prefix
        $prompt = 'Type UNREGISTER to remove the Codex entry only'
        if ($owns) { $prompt += ', or REMOVE to also delete the dedicated environment above' }
        $answer = Read-Host "$prompt. Enter cancels"
        if ($answer -ne 'UNREGISTER' -and !($owns -and $answer -eq 'REMOVE')) {
            Write-Host 'Cancelled. No registration or environment removed.'
            return
        }
        if ($answer -eq 'REMOVE') {
            Assert-LocalFolder $Prefix
            $resolved = (Resolve-Path -LiteralPath $Prefix).ProviderPath
            if ($resolved -ne $Prefix -or (Get-ChildItem -LiteralPath $Prefix -Recurse -Force -Attributes ReparsePoint |
                Select-Object -First 1)) { throw 'Unexpected links in environment. Nothing removed.' }
            foreach ($reserved in @($env:USERPROFILE,$env:SystemRoot,$env:ProgramFiles,$env:ProgramData,
                $env:LOCALAPPDATA,$env:TEMP,$env:CODEX_HOME,$Root,$SetupFolder)) {
                if ($reserved -and ($reserved -eq $Prefix -or $reserved.StartsWith("$Prefix\", 'OrdinalIgnoreCase'))) {
                    throw 'Unsafe environment location.'
                }
            }
        }
        $helper = Join-Path $SetupFolder 'scripts\configure_codex.py'
        Invoke-Checked $pythonExe @('-I','-B','-X','utf8',$helper,$record,'--unregister') 'Unregister'
        if ($answer -eq 'REMOVE') {
            Assert-InactiveFiji $Root $Prefix
            if ((Resolve-Path -LiteralPath $Prefix).ProviderPath -ne $resolved -or
                [IO.File]::ReadAllText($stamp).Trim() -ne [IO.File]::ReadAllText($proof).Trim()) {
                throw 'Environment changed. Stopped before deletion.'
            }
            Remove-Item -LiteralPath $resolved -Recurse -Force
            [IO.File]::Move($record,(Join-Path $Root ('uninstalled-' + [guid]::NewGuid().ToString('N') + '.bak')))
        }
        Write-Host 'PASS: unregistered. Research files, package cache and settings backups were retained.'
    } finally {
        $handle.Dispose()
    }
}
