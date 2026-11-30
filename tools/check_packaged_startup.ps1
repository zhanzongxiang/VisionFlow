param([Parameter(Mandatory)][string]$Executable)
$ErrorActionPreference = 'Stop'
Add-Type @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class VisionFlowStartup {
    public delegate bool Callback(IntPtr window, IntPtr data);
    [DllImport("user32.dll")] static extern bool EnumWindows(Callback callback, IntPtr data);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr window, StringBuilder text, int count);
    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr window, uint message, IntPtr wparam, IntPtr lparam);
    public static string[] Inspect(int[] processes, bool close) {
        var titles = new List<string>();
        EnumWindows((window, data) => {
            uint process;
            GetWindowThreadProcessId(window, out process);
            if (Array.IndexOf(processes, (int)process) < 0) return true;
            var text = new StringBuilder(2048);
            GetWindowText(window, text, text.Capacity);
            if (text.Length > 0) titles.Add(text.ToString());
            if (close && text.ToString().Contains("VisionFlow"))
                PostMessage(window, 0x10, IntPtr.Zero, IntPtr.Zero);
            return true;
        }, IntPtr.Zero);
        return titles.ToArray();
    }
}
'@
$started = Start-Process -FilePath $Executable -WindowStyle Hidden -PassThru
$owned = [Collections.Generic.List[int]]::new()
$owned.Add($started.Id)
$processName = [IO.Path]::GetFileName($Executable).Replace("'", "''")
try {
    $deadline = (Get-Date).AddSeconds(35)
    $found = $false
    while ((Get-Date) -lt $deadline) {
        foreach ($child in (Get-CimInstance Win32_Process -Filter "Name='$processName'")) {
            if ($owned.Contains([int]$child.ParentProcessId) -and -not $owned.Contains([int]$child.ProcessId)) {
                $owned.Add([int]$child.ProcessId)
            }
        }
        $titles = [VisionFlowStartup]::Inspect($owned.ToArray(), $false)
        if ($titles -match 'Failed to execute|Unhandled|Traceback') { throw "Startup error: $titles" }
        if ($titles -match 'VisionFlow') { $found = $true; break }
        if ($started.HasExited) { throw "Application exited during startup: $($started.ExitCode)" }
        Start-Sleep -Milliseconds 400
    }
    if (-not $found) { throw 'Main window did not appear' }
    [void][VisionFlowStartup]::Inspect($owned.ToArray(), $true)
    if (-not $started.WaitForExit(10000)) { throw 'Application did not close cleanly' }
    if ($started.ExitCode -ne 0) { throw "Application exited with code $($started.ExitCode)" }
    Write-Output 'FORMAL STARTUP PASS'
} finally {
    for ($index = $owned.Count - 1; $index -ge 0; $index--) {
        $remaining = Get-Process -Id $owned[$index] -ErrorAction SilentlyContinue
        if ($null -ne $remaining) { Stop-Process -InputObject $remaining -Force }
    }
}
