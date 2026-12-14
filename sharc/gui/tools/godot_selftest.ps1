# Runs the hybrid-view Godot project headless on a scene.json and prints the engine log (parse errors show up here).
# Usage: powershell -File godot_selftest.ps1 <scene.json> [seconds]
param([string]$Scene, [int]$Seconds = 25)
$exe = "C:\tools\godot\4.4.1\Godot_v4.4.1-stable_win64.exe"
$proj = Join-Path (Split-Path $PSScriptRoot -Parent) "godot_view"
$out = Join-Path $env:TEMP "gd_selftest.out"; $err = Join-Path $env:TEMP "gd_selftest.err"
Remove-Item $out, $err -ErrorAction SilentlyContinue
$p = Start-Process $exe -ArgumentList @("--headless", "--path", $proj, "--", "--scene", $Scene, "--orbit", "1", "--selftest", "1", "--quit", "1") `
    -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
$null = $p.WaitForExit($Seconds * 1000)
if (-not $p.HasExited) { "TIMEOUT (killed)"; Stop-Process $p -Force }
"--- OUT"; Get-Content $out -Tail 30
"--- ERR"; Get-Content $err | Where-Object { $_ -notmatch "already registered|bind_integer_constant" } | Select-Object -First 40
