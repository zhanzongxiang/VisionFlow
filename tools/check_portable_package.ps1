param(
    [Parameter(Mandatory)][string]$Package,
    [Parameter(Mandatory)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
$packagePath = (Resolve-Path -LiteralPath $Package).Path
$outputRoot = [IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path -LiteralPath $outputRoot) { throw "Check directory already exists: $outputRoot" }
[void][IO.Directory]::CreateDirectory($outputRoot)
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($packagePath, $outputRoot)
$manifests = @(Get-ChildItem -LiteralPath $outputRoot -Directory |
    ForEach-Object { Join-Path $_.FullName 'package-manifest.json' } |
    Where-Object { Test-Path -LiteralPath $_ })
if ($manifests.Count -ne 1) { throw 'Expected one packaged application directory' }
$releaseRoot = Split-Path -Parent $manifests[0]
$releasePrefix = $releaseRoot.TrimEnd('\') + '\'
$manifest = Get-Content -Raw -LiteralPath $manifests[0] | ConvertFrom-Json
$verified = 0
foreach ($entry in $manifest.files.PSObject.Properties) {
    $path = [IO.Path]::GetFullPath((Join-Path $releaseRoot $entry.Name))
    if (-not $path.StartsWith($releasePrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Invalid manifest path: $($entry.Name)"
    }
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) {
        throw "Hash mismatch after extracting: $($entry.Name)"
    }
    $verified++
}
$keys = @('PATH', 'PYTHONHOME', 'PYTHONPATH', 'PYTHONNOUSERSITE',
    'PYTHONDONTWRITEBYTECODE', 'VISIONFLOW_ONMYOJI_PYTHON', 'VISIONFLOW_RESOURCE_ROOT')
$saved = @{}
foreach ($key in $keys) { $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process') }
$report = Join-Path $outputRoot 'relocated-smoke.log'
$executable = Join-Path $releaseRoot 'VisionFlow.exe'
try {
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:PYTHONHOME = $null
    $env:PYTHONPATH = $null
    $env:VISIONFLOW_ONMYOJI_PYTHON = $null
    $env:VISIONFLOW_RESOURCE_ROOT = $null
    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $process = Start-Process -FilePath $executable -WorkingDirectory $outputRoot `
        -ArgumentList @('--visionflow-package-check', "`"$report`"") -WindowStyle Hidden -PassThru
    try {
        $deadline = (Get-Date).AddSeconds(120)
        while (-not $process.WaitForExit(1000)) {
            if ((Get-Date) -gt $deadline) { throw 'Relocated EXE check timed out' }
        }
        if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $report) -or
            (Get-Content -LiteralPath $report -Tail 1) -ne 'PASS') {
            if (Test-Path -LiteralPath $report) { Get-Content -LiteralPath $report -Tail 35 }
            throw "Relocated EXE failed with code $($process.ExitCode)"
        }
    } finally {
        if (-not $process.HasExited) { Stop-Process -InputObject $process -Force }
    }
    & (Join-Path $PSScriptRoot 'check_packaged_startup.ps1') -Executable $executable `
        *> (Join-Path $outputRoot 'relocated-startup.log')
} finally {
    foreach ($key in $keys) { [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process') }
}
$result = [ordered]@{
    package = $packagePath; relocated_directory = $releaseRoot
    verified_files = $verified; formal_exe_check = 'PASS'; startup = 'PASS'
    developer_python_paths_removed = $true; live_game_tested = $false
}
$result | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $outputRoot 'relocation-result.json') -Encoding utf8
Write-Output "PORTABLE RELOCATION PASS; $verified file hashes verified"
