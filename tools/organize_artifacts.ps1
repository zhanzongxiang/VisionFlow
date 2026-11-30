param()
$ErrorActionPreference = 'Stop'
$workspaceRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$artifactRoot = Join-Path $workspaceRoot 'artifacts'
$workspacePrefix = $workspaceRoot.TrimEnd('\') + '\'
$artifactPrefix = $artifactRoot.TrimEnd('\') + '\'
$plan = [Collections.Generic.List[object]]::new()

foreach ($item in (Get-ChildItem -LiteralPath $workspaceRoot -Force)) {
    $category = $null
    $targetName = $item.Name
    if ($item.PSIsContainer) {
        if ($item.Name -eq 'build-onmyoji-python310') {
            $category = 'environments'
            $targetName = 'onmyoji-python310'
        } elseif ($item.Name -eq 'build-onmyoji-dependencies') {
            $category = 'downloads'
        } elseif ($item.Name -match '^build-oas-audit') {
            $category = 'archive\research'
        } elseif ($item.Name -match '^build($|-)') {
            $category = 'archive\build'
        } elseif ($item.Name -match '^dist($|-)') {
            $category = if ($item.Name -match 'smoke|qa|verify') { 'archive\checks' } else { 'archive\releases' }
        }
    } elseif ($item.Extension -match '^\.(exe|zip|7z|rar|pkg)$') {
        $category = 'archive\releases\loose-files'
    } elseif ($item.Extension -in @('.log', '.reg') -or
              $item.Name -match '^(after-|current-ui|template-library-preview|template-page-audit|ui-preview-|yolo-first-ui-preview).*\.png$') {
        $category = 'archive\diagnostics'
    }
    if (-not $category) { continue }
    $source = [IO.Path]::GetFullPath($item.FullName)
    $destination = [IO.Path]::GetFullPath((Join-Path (Join-Path $artifactRoot $category) $targetName))
    if (-not $source.StartsWith($workspacePrefix, [StringComparison]::OrdinalIgnoreCase) -or
        [IO.Path]::GetDirectoryName($source) -ne $workspaceRoot -or
        -not $destination.StartsWith($artifactPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Move outside the intended workspace: $source -> $destination"
    }
    if (Test-Path -LiteralPath $destination) {
        if ($item.PSIsContainer -and @(Get-ChildItem -LiteralPath $source -Force).Count -eq 0) {
            try { [IO.Directory]::Delete($source) } catch [IO.IOException] {
                Write-Warning "Previously archived directory remains empty and in use: $source"
            }
            continue
        }
        throw "Destination already exists: $destination"
    }
    $tracked = @(& git -C $workspaceRoot ls-files -- $item.Name)
    if ($LASTEXITCODE -ne 0 -or $tracked.Count -gt 0) {
        throw "Refusing to move tracked source files: $source"
    }
    $plan.Add([ordered]@{ source = $source; destination = $destination; category = $category })
}

[void][IO.Directory]::CreateDirectory($artifactRoot)
if ($plan.Count -eq 0) { Write-Output 'All legacy packaging files are already organized'; return }
$journal = Join-Path $artifactRoot ('organization-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.json')
$completed = [Collections.Generic.List[object]]::new()
try {
    foreach ($entry in $plan) {
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($entry.destination))
        try {
            Move-Item -LiteralPath $entry.source -Destination $entry.destination
        } catch [IO.IOException] {
            if (-not (Test-Path -LiteralPath $entry.source -PathType Container)) { throw }
            # A shell may hold the directory itself while its contents remain movable.
            [void][IO.Directory]::CreateDirectory($entry.destination)
            foreach ($child in (Get-ChildItem -LiteralPath $entry.source -Force)) {
                $childTarget = [IO.Path]::GetFullPath((Join-Path $entry.destination $child.Name))
                if (-not $childTarget.StartsWith($artifactPrefix, [StringComparison]::OrdinalIgnoreCase)) {
                    throw "Invalid child destination: $childTarget"
                }
                Move-Item -LiteralPath $child.FullName -Destination $childTarget
            }
            if (@(Get-ChildItem -LiteralPath $entry.source -Force).Count -eq 0) {
                try { [IO.Directory]::Delete($entry.source) } catch [IO.IOException] {
                    $entry['empty_source_directory_retained'] = $true
                    Write-Warning "Contents archived; empty directory is in use: $($entry.source)"
                }
            }
        }
        $completed.Add($entry)
        $completed | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $journal -Encoding utf8
    }
} finally {
    Write-Output "Moved $($completed.Count)/$($plan.Count) entries into $artifactRoot"
    Write-Output "Move journal: $journal"
}
