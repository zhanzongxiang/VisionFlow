param(
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]+$')]
    [string]$ReleaseName = ('VisionFlow-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-windows-x64')
)
$ErrorActionPreference = 'Stop'
$workspaceRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$artifactRoot = Join-Path $workspaceRoot 'artifacts'
$releaseRoot = Join-Path $artifactRoot "releases\$ReleaseName"
$buildRoot = Join-Path $artifactRoot "build\$ReleaseName"
$checkRoot = Join-Path $artifactRoot "checks\$ReleaseName"
$packageRoot = Join-Path $artifactRoot 'packages'
$mainPython = Join-Path $workspaceRoot '.venv\Scripts\python.exe'
$originalLocation = Get-Location
$environmentKeys = @('AUTOMATION_BUILD_SMOKE', 'PYTHONHOME', 'PYTHONPATH',
    'PYTHONNOUSERSITE', 'PYTHONDONTWRITEBYTECODE', 'VISIONFLOW_ONMYOJI_PYTHON',
    'VISIONFLOW_RESOURCE_ROOT')
$savedEnvironment = @{}
foreach ($key in $environmentKeys) { $savedEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process') }

function Invoke-CheckedCommand([string]$Program, [string[]]$Arguments, [string]$Log) {
    & $Program @Arguments *> $Log
    if ($LASTEXITCODE -ne 0) {
        Get-Content -LiteralPath $Log -Tail 40
        throw "Command failed with exit code $LASTEXITCODE; log: $Log"
    }
}

function Invoke-PackageCheck([string]$Executable, [string]$Report) {
    $process = Start-Process -FilePath $Executable -WorkingDirectory $env:TEMP `
        -ArgumentList @('--visionflow-package-check', "`"$Report`"") `
        -WindowStyle Hidden -PassThru
    try {
        $deadline = (Get-Date).AddSeconds(120)
        while (-not $process.WaitForExit(1000)) {
            if ((Get-Date) -gt $deadline) { throw "Package check timed out: $Report" }
        }
        if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $Report) -or
            (Get-Content -LiteralPath $Report -Tail 1) -ne 'PASS') {
            if (Test-Path -LiteralPath $Report) { Get-Content -LiteralPath $Report -Tail 35 }
            throw "Package check failed: $Report"
        }
    } finally {
        if (-not $process.HasExited) { Stop-Process -InputObject $process -Force }
    }
}

try {
    Set-Location -LiteralPath $workspaceRoot
    if (-not (Test-Path -LiteralPath $mainPython)) { throw "Missing build interpreter: $mainPython" }
    if (Test-Path -LiteralPath $releaseRoot) { throw "Release already exists: $releaseRoot" }
    foreach ($folder in @($releaseRoot, $buildRoot, $checkRoot, $packageRoot)) {
        [void][IO.Directory]::CreateDirectory($folder)
    }
    $env:PYTHONHOME = $null
    $env:PYTHONPATH = $null
    $env:VISIONFLOW_ONMYOJI_PYTHON = $null
    $env:VISIONFLOW_RESOURCE_ROOT = $null
    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:AUTOMATION_BUILD_SMOKE = '0'
    $workerPython = & $mainPython -c 'from onmyoji_environment import worker_python; print(worker_python())'
    if ($LASTEXITCODE -ne 0) { throw 'Install the task worker with tools/setup_onmyoji_worker.py first' }
    $basePython = & $workerPython -c 'import sys; print(sys.base_prefix)'
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $basePython 'python.exe'))) {
        throw 'Could not locate the standalone CPython 3.10 installation'
    }
    $baseItem = Get-Item -LiteralPath $basePython
    if ($baseItem.LinkType) { $basePython = $baseItem.ResolveLinkTarget($true).FullName }
    $runtimeRoot = Join-Path $releaseRoot 'runtime\onmyoji'
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $runtimeRoot))
    Write-Output 'Copying standalone CPython and installing hash-locked task dependencies...'
    Copy-Item -LiteralPath $basePython -Destination $runtimeRoot -Recurse
    $uv = (Get-Command uv -ErrorAction Stop).Source
    # The managed marker belongs to the copy; the original installation is untouched.
    Invoke-CheckedCommand $uv @('pip', 'install', '--python', (Join-Path $runtimeRoot 'python.exe'),
        '--system', '--break-system-packages', '--require-hashes',
        '-r', (Join-Path $workspaceRoot 'requirements-onmyoji-worker.lock')) `
        (Join-Path $checkRoot 'worker-install.log')
    Invoke-CheckedCommand (Join-Path $runtimeRoot 'python.exe') @(
        (Join-Path $workspaceRoot 'tools\check_onmyoji_runtime.py'), '--output',
        (Join-Path $checkRoot 'worker-runtime-check.json')) (Join-Path $checkRoot 'worker-check.log')
    Invoke-CheckedCommand $mainPython @('packaging_smoke.py',
        (Join-Path $checkRoot 'source-smoke.log')) (Join-Path $checkRoot 'source-smoke-console.log')
    Write-Output 'Building the Windows application...'
    Invoke-CheckedCommand $mainPython @('-m', 'PyInstaller', '--noconfirm', '--clean',
        '--workpath', $buildRoot, '--distpath', $releaseRoot, 'AutomationTool-small.spec') `
        (Join-Path $checkRoot 'pyinstaller.log')
    $executable = Join-Path $releaseRoot 'VisionFlow.exe'
    Move-Item -LiteralPath (Join-Path $releaseRoot 'AutomationTool-small.exe') -Destination $executable
    Write-Output 'Checking the formal EXE, portable worker, OCR and file IPC...'
    Invoke-PackageCheck $executable (Join-Path $checkRoot 'frozen-smoke.log')
    & (Join-Path $PSScriptRoot 'check_packaged_startup.ps1') -Executable $executable `
        *> (Join-Path $checkRoot 'startup.log')
    Invoke-CheckedCommand $mainPython @('tools/update_onmyoji_progress.py', '--package-check',
        (Join-Path $checkRoot 'frozen-smoke.log')) (Join-Path $checkRoot 'progress-update.log')

    $sourceRoot = Join-Path $releaseRoot 'source'
    $licenseRoot = Join-Path $releaseRoot 'licenses'
    [void][IO.Directory]::CreateDirectory($sourceRoot)
    [void][IO.Directory]::CreateDirectory($licenseRoot)
    Copy-Item -LiteralPath (Join-Path $workspaceRoot 'onmyoji_pack\COPYING') -Destination (Join-Path $licenseRoot 'OAS-GPL-3.0.txt')
    Copy-Item -LiteralPath (Join-Path $workspaceRoot 'onmyoji_pack\NOTICE.md') -Destination $licenseRoot
    Copy-Item -LiteralPath (Join-Path $workspaceRoot 'assets\fonts\OFL.txt') -Destination (Join-Path $licenseRoot 'NotoSansSC-OFL.txt')
    Copy-Item -LiteralPath (Join-Path $workspaceRoot 'docs\onmyoji-migration\implementation.md') -Destination (Join-Path $releaseRoot 'ONMYOJI.md')
    $releaseReadme = @"
# VisionFlow portable Windows application

Build: $ReleaseName

Run VisionFlow.exe. Keep the runtime folder beside the EXE; it contains the
portable CPython 3.10 interpreter and all hash-locked task dependencies.
No system Python installation is required. Extract the complete ZIP before use.

Open the Onmyoji page and select one MuMu instance. Perform the read-only check
before executing a task. Full task integration is not live game acceptance.
The current device adapter supports MuMu ADB. See ONMYOJI.md for task limits.

source/VisionFlow-source.zip contains the corresponding source, manifests,
dependency lock and packaging scripts. Third-party notices are in licenses,
the included source, the interpreter LICENSE.txt and installed package metadata.
The package manifest records SHA-256 for the files shipped in this folder.
"@
    [IO.File]::WriteAllText((Join-Path $releaseRoot 'README.txt'), $releaseReadme, [Text.UTF8Encoding]::new($false))
    $sourceZip = Join-Path $sourceRoot 'VisionFlow-source.zip'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::Open($sourceZip, [IO.Compression.ZipArchiveMode]::Create)
    try {
        $sourceFiles = @(& git -c core.quotepath=false ls-files --cached --others --exclude-standard)
        if ($LASTEXITCODE -ne 0) { throw 'Could not enumerate corresponding source' }
        foreach ($relative in ($sourceFiles | Sort-Object -Unique)) {
            $path = Join-Path $workspaceRoot $relative
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $archive, $path, $relative.Replace('\', '/'), [IO.Compression.CompressionLevel]::Optimal)
        }
    } finally {
        $archive.Dispose()
    }
    Write-Output 'Recording hashes and creating the portable ZIP...'
    $files = [ordered]@{}
    foreach ($file in (Get-ChildItem -LiteralPath $releaseRoot -Recurse -File | Sort-Object FullName)) {
        $relative = [IO.Path]::GetRelativePath($releaseRoot, $file.FullName).Replace('\', '/')
        $files[$relative] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $manifest = [ordered]@{
        schema = 1; build = $ReleaseName; created = (Get-Date).ToString('o')
        source_commit = (& git rev-parse HEAD); includes_uncommitted_source = $true
        task_commit = 'f1ba2a5c504876b200a8bf4416a94c5631a870bb'
        bundled_worker = 'runtime/onmyoji/python.exe'
        checks = @('source-smoke', 'formal-exe-smoke', '54-task-worker-audit', 'formal-startup')
        files = $files
    }
    $manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $releaseRoot 'package-manifest.json') -Encoding utf8
    $package = Join-Path $packageRoot ($ReleaseName + '-portable.zip')
    if (Test-Path -LiteralPath $package) { throw "Package already exists: $package" }
    [IO.Compression.ZipFile]::CreateFromDirectory($releaseRoot, $package,
        [IO.Compression.CompressionLevel]::Optimal, $true)
    $checksums = @(
        "$((Get-FileHash -LiteralPath $executable -Algorithm SHA256).Hash.ToLowerInvariant())  releases/$ReleaseName/VisionFlow.exe"
        "$((Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant())  packages/$([IO.Path]::GetFileName($package))"
    )
    $checksums | Set-Content -LiteralPath (Join-Path $artifactRoot ('SHA256SUMS-' + $ReleaseName + '.txt')) -Encoding ascii
    Write-Output "APP: $executable"
    Write-Output "ZIP: $package"
    Write-Output "CHECKS: $checkRoot"
} finally {
    foreach ($key in $environmentKeys) { [Environment]::SetEnvironmentVariable($key, $savedEnvironment[$key], 'Process') }
    Set-Location -LiteralPath $originalLocation.Path
}
