param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'bench_idle.ps1'), [ref]$tokens, [ref]$errors)
$function = $ast.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Stop-HelpieProcessTree' }, $true)
if (!$function) { throw 'Owned process tree cleanup is missing.' }
Invoke-Expression $function.Extent.Text
$qa = Join-Path $root ('.codex-local/qa/tree-test-' + [guid]::NewGuid())
New-Item -ItemType Directory -Force $qa | Out-Null
$fixture = Join-Path $qa 'fixture.py'
$receipt = Join-Path $qa 'child.txt'
[IO.File]::WriteAllText($fixture, @'
import subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
Path(sys.argv[1]).write_text(str(child.pid))
time.sleep(120)
'@)
$old = @{}
foreach ($name in @('TEMP','TMP','HELPIE_DATA_DIR','HELPIE_NO_VOICE','HELPIE_NO_HOTKEY','HELPIE_NO_BROWSER')) {
    $old[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
$process = $null
$child = $null
try {
    $env:TEMP = $env:TMP = $env:HELPIE_DATA_DIR = $qa
    $env:HELPIE_NO_VOICE = $env:HELPIE_NO_HOTKEY = $env:HELPIE_NO_BROWSER = '1'
    $process = Start-Process -FilePath (Get-Command $Python).Source -ArgumentList @('-B', ('"' + $fixture + '"'), ('"' + $receipt + '"')) -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 100 -and !(Test-Path -LiteralPath $receipt); $i++) { Start-Sleep -Milliseconds 100 }
    if (!(Test-Path -LiteralPath $receipt)) { throw 'Synthetic child did not start.' }
    $child = Get-Process -Id ([int](Get-Content -LiteralPath $receipt))
    $null = $child.Handle
    Stop-HelpieProcessTree $process
    if (!$process.WaitForExit(5000) -or !$child.WaitForExit(5000)) { throw 'Owned tree remains running.' }
    'Owned synthetic process tree stopped.'
} finally {
    if ($process -and !$process.HasExited) { $process.Kill() }
    if ($child -and !$child.HasExited) { $child.Kill() }
    foreach ($name in $old.Keys) { [Environment]::SetEnvironmentVariable($name, $old[$name], 'Process') }
}
