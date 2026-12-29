param(
    [string]$Python = 'python',
    [ValidateRange(1, 3600)][int]$Seconds = 60
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$qa = Join-Path $root ('.codex-local/qa/idle-' + [guid]::NewGuid())
New-Item -ItemType Directory -Force $qa | Out-Null
[IO.File]::WriteAllText((Join-Path $qa 'settings.json'), '{"check_updates":false,"api_key_env_disabled":true}')
$names = @('HELPIE_DATA_DIR','TEMP','TMP','HELPIE_NO_VOICE','HELPIE_NO_HOTKEY','HELPIE_NO_BROWSER','HELPIE_PORT','HELPIE_CONTROL_PORT','GEMINI_API_KEY','HELPIE_API_KEY','OPENAI_KEY')
$saved = @{}
foreach ($name in $names) { $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
$process = $null

function Stop-HelpieProcessTree([System.Diagnostics.Process]$OwnedProcess) {
    if (!$OwnedProcess -or $OwnedProcess.HasExited) { return }
    # Keep the process handle open while checking its identity and stopping its tree.
    $null = $OwnedProcess.Handle
    $current = Get-Process -Id $OwnedProcess.Id -ErrorAction SilentlyContinue
    if (!$current -or $current.StartTime.ToUniversalTime() -ne $OwnedProcess.StartTime.ToUniversalTime()) {
        throw 'The owned process identity changed; cleanup was refused.'
    }
    if ($OwnedProcess.GetType().GetMethod('Kill', [type[]]@([bool]))) {
        $OwnedProcess.Kill($true)
    } else {
        & (Join-Path $env:SystemRoot 'System32/taskkill.exe') /PID $OwnedProcess.Id /T /F | Out-Null
        if ($LASTEXITCODE -ne 0 -and !$OwnedProcess.HasExited) { throw 'Could not stop the owned process tree.' }
    }
    $null = $OwnedProcess.WaitForExit(5000)
}

function Initialize-HelpieProcessTree {
    if ('HelpieProcessTree' -as [type]) { return }
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class HelpieProcessTree {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct Entry {
        public uint Size, Usage, Id;
        public UIntPtr Heap;
        public uint Module, Threads, Parent;
        public int Priority;
        public uint Flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string Name;
    }
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint id);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern bool Process32FirstW(IntPtr snapshot, ref Entry entry);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern bool Process32NextW(IntPtr snapshot, ref Entry entry);
    [DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr handle);
    public static Dictionary<int, List<int>> Children() {
        var result = new Dictionary<int, List<int>>();
        var snapshot = CreateToolhelp32Snapshot(2, 0);
        if (snapshot == new IntPtr(-1)) throw new InvalidOperationException("Process snapshot failed.");
        try {
            var entry = new Entry();
            entry.Size = (uint)Marshal.SizeOf(entry);
            if (Process32FirstW(snapshot, ref entry)) do {
                var parent = (int)entry.Parent;
                if (!result.ContainsKey(parent)) result[parent] = new List<int>();
                result[parent].Add((int)entry.Id);
            } while (Process32NextW(snapshot, ref entry));
            return result;
        } finally { CloseHandle(snapshot); }
    }
}
'@
}

function Get-HelpieProcessSample([int]$RootId) {
    $children = [HelpieProcessTree]::Children()
    $ids = [System.Collections.Generic.Queue[int]]::new()
    $ids.Enqueue($RootId)
    $seen = @{}
    $cpu = @{}
    $memory = 0L
    while ($ids.Count) {
        $id = $ids.Dequeue()
        if ($seen.ContainsKey($id)) { continue }
        $seen[$id] = $true
        $item = Get-Process -Id $id -ErrorAction SilentlyContinue
        if (!$item) { continue }
        $cpu[$id] = $item.TotalProcessorTime.TotalSeconds
        $memory += $item.PrivateMemorySize64
        if ($children.ContainsKey($id)) {
            foreach ($child in $children[$id]) { $ids.Enqueue($child) }
        }
    }
    return @{ Cpu = $cpu; Memory = $memory }
}

try {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    $env:HELPIE_DATA_DIR = $env:TEMP = $env:TMP = $qa
    $env:HELPIE_NO_VOICE = $env:HELPIE_NO_HOTKEY = $env:HELPIE_NO_BROWSER = '1'
    $env:HELPIE_PORT = "$port"
    Initialize-HelpieProcessTree
    foreach ($name in @('HELPIE_CONTROL_PORT','GEMINI_API_KEY','HELPIE_API_KEY','OPENAI_KEY')) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $exe = (Get-Command $Python -ErrorAction Stop).Source
    $process = Start-Process -FilePath $exe -ArgumentList @('-B', 'helpie.py', '--hidden') -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $qa 'out.log') -RedirectStandardError (Join-Path $qa 'err.log')
    $base = "http://127.0.0.1:$port"
    $ready = $false
    for ($attempt = 0; $attempt -lt 100; $attempt++) {
        if ($process.HasExited) { throw 'The isolated Helpie process exited before startup.' }
        try {
            $null = Invoke-RestMethod "$base/api/health" -TimeoutSec 2
            $ready = $true
            break
        } catch { Start-Sleep -Milliseconds 200 }
    }
    if (!$ready) { throw 'The isolated Helpie process did not become ready.' }
    $page = Invoke-WebRequest "$base/" -UseBasicParsing
    $match = [regex]::Match($page.Content, 'name="helpie-api-token" content="([a-f0-9]+)"')
    if (!$match.Success) { throw 'Could not read the isolated session token.' }
    $headers = @{ 'X-Helpie-Token' = $match.Groups[1].Value }
    $initial = Invoke-RestMethod "$base/api/metrics" -Headers $headers
    $previous = Get-HelpieProcessSample $process.Id
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $cpuSeconds = 0.0
    $samples = @()
    for ($i = 1; $i -le $Seconds; $i++) {
        $delay = $i * 1000 - $clock.ElapsedMilliseconds
        if ($delay -gt 0) { Start-Sleep -Milliseconds $delay }
        $current = Get-HelpieProcessSample $process.Id
        $metrics = Invoke-RestMethod "$base/api/metrics" -Headers $headers
        foreach ($id in $current.Cpu.Keys) {
            if ($previous.Cpu.ContainsKey($id)) { $cpuSeconds += [Math]::Max(0.0, $current.Cpu[$id] - $previous.Cpu[$id]) }
        }
        $samples += [pscustomobject]@{ Second = $i; PrivateBytes = $current.Memory; Requests = $metrics.requests - $initial.requests }
        $previous = $current
    }
    $clock.Stop()
    $cores = [Environment]::ProcessorCount
    $average = ($samples | Measure-Object PrivateBytes -Average).Average
    $peak = ($samples | Measure-Object PrivateBytes -Maximum).Maximum
    $samples | Format-Table -AutoSize | Out-String | Write-Output
    [pscustomobject]@{
        Samples = $samples.Count
        ElapsedSeconds = [math]::Round($clock.Elapsed.TotalSeconds, 2)
        CpuSeconds = [math]::Round($cpuSeconds, 3)
        CpuPercent = [math]::Round(100 * $cpuSeconds / $clock.Elapsed.TotalSeconds / $cores, 3)
        MeanPrivateMiB = [math]::Round($average / 1MB, 2)
        PeakPrivateMiB = [math]::Round($peak / 1MB, 2)
        RequestsIncludingProbes = $samples[-1].Requests
    } | Format-List | Out-String | Write-Output
} finally {
    try {
        if ($process) { Stop-HelpieProcessTree $process }
    } finally {
        foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process') }
    }
}
