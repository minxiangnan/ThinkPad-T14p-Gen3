#requires -Version 5.1
<#
.SYNOPSIS
  Syncs the loop state between D:\macos-t14p\state and the shared exFAT partition T14P-SHARED.
.DESCRIPTION
  The shared partition is the bridge between Windows and the macOS side (mounted as
  /Volumes/T14P-SHARED/t14p/state on macOS).  Only one OS is running at a time, so a mirror copy is
  safe: run -Push before shutting down Windows to boot macOS, and -Pull after booting back to Windows.
  The scripts on macOS pull at login and push automatically (every 5 min and after verify).

  -Push : local state -> shared (local is authoritative). Requires state\state.json.
  -Pull : shared -> local (shared is authoritative). Refuses if shared state is empty.
  Choose exactly one direction. Never mirror to an arbitrary folder.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File windows\sync-state.ps1 -Push
  powershell -ExecutionPolicy Bypass -File windows\sync-state.ps1 -Pull
#>
[CmdletBinding()]
param(
    [switch]$Push,
    [switch]$Pull
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$localState = Join-Path $repo 'state'

if ([bool]$Push -eq [bool]$Pull) { throw 'Select exactly one direction: -Push or -Pull.' }

function Invoke-Robocopy {
    param([string]$Source, [string]$Destination)
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    # 本机身份、整份 EFI 快照、原始实采和可执行探针只留本机，双向同步均不复制或清理这些目录。
    $args = @("`"$Source`"", "`"$Destination`"", '/MIR', '/XJ', '/XF', 'smbios.json', '/XD', 'local', 'evidence', 'bin', 'lkg', 'windows-preflight', 'g0', '/R:2', '/W:1', '/NFL', '/NDL', '/NJH', '/NJS')
    $p = Start-Process -FilePath 'robocopy.exe' -ArgumentList $args -Wait -PassThru -WindowStyle Hidden
    if ($p.ExitCode -ge 8) { throw "robocopy failed with exit code $($p.ExitCode): $Source -> $Destination" }
}

# /MIR 会删除目标多余文件，因此只接受唯一外置 USB 数据卷上的固定子目录。
$vols = @(Get-Volume | Where-Object { $_.FileSystemLabel -eq 'T14P-SHARED' })
if ($vols.Count -ne 1 -or -not $vols[0].DriveLetter -or $vols[0].FileSystem -ne 'exFAT') { throw 'Expected exactly one mounted T14P-SHARED exFAT volume.' }
$vol = $vols[0]
$disk = Get-Partition -DriveLetter $vol.DriveLetter | Get-Disk
if ($disk.Number -eq 0 -or $disk.IsSystem -or $disk.IsBoot -or $disk.BusType -ne 'USB') { throw 'Expected external USB data disk.' }
$sharedState = Join-Path "$($vol.DriveLetter):\" 't14p\state'
$source = if ($Push) { $localState } else { $sharedState }
$metadata = Get-Content -LiteralPath (Join-Path $source 'state.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$config = Get-Content -LiteralPath (Join-Path $repo 'config\loop.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($metadata.schema -ne 1 -or $metadata.device -ne $config.device -or $config.gates -notcontains $metadata.current_gate) { throw 'Source state does not belong to this loop.' }
if ($Pull) {
    $local = Get-Content -LiteralPath (Join-Path $localState 'state.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $local.created_at -or $local.created_at -ne $metadata.created_at -or $local.attempt_seq -ne $metadata.attempt_seq -or $local.active_attempt -ne $metadata.active_attempt) { throw 'Shared attempt does not match local state. Refusing to mirror.' }
}

Write-Host "local state : $localState"
Write-Host "shared state: $sharedState"

if ($Push) {
    if (-not (Test-Path (Join-Path $localState 'state.json'))) {
        throw "Local state is not initialized ($localState\state.json missing). Run: python hackctl.py init"
    }
    # 同名卷并不代表同一套实验。已有目录要核对初始化时间、设备和实验序号，再备份。
    if ((Test-Path -LiteralPath $sharedState) -and (Get-ChildItem -LiteralPath $sharedState -Force | Select-Object -First 1)) {
        $prior = Get-Content -LiteralPath (Join-Path $sharedState 'state.json') -Encoding UTF8 -Raw | ConvertFrom-Json
        if ($prior.schema -ne 1 -or -not $prior.created_at -or $prior.created_at -ne $metadata.created_at -or
            $prior.device -ne $metadata.device -or $prior.attempt_seq -gt $metadata.attempt_seq) {
            throw 'Foreign or newer shared state. Back it up and reconcile before pushing.'
        }
        $backup = Join-Path $repo ('backups\state-before-push-' + [guid]::NewGuid().ToString('N'))
        New-Item -Type Directory -Path $backup -ErrorAction Stop | Out-Null
        Copy-Item -LiteralPath $sharedState -Destination $backup -Recurse -Force -ErrorAction Stop
    }
    Invoke-Robocopy -Source $localState -Destination $sharedState
    Write-Host 'PUSH ok: local -> shared'
}

if ($Pull) {
    if (-not (Test-Path (Join-Path $sharedState 'state.json'))) {
        throw "Shared state is empty or uninitialized ($sharedState\state.json missing). Run -Push first; refusing to wipe local state."
    }
    # Safety: keep a snapshot of the current local state before mirroring from shared.
    if (Test-Path $localState) {
        $bak = Join-Path $repo ("backups\state-before-pull-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        New-Item -ItemType Directory -Force -Path $bak | Out-Null
        Copy-Item -Path (Join-Path $localState '*') -Destination $bak -Recurse -Force -ErrorAction Stop
        Write-Host "previous local state saved: $bak"
    }
    Invoke-Robocopy -Source $sharedState -Destination $localState
    Write-Host 'PULL ok: shared -> local'
}

$st = Get-Content (Join-Path $localState 'state.json') -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
if ($st) {
    Write-Host ("state: current_gate={0} active_attempt={1} gates={2}" -f $st.current_gate, $st.active_attempt, (($st.gates.PSObject.Properties | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ' '))
}
