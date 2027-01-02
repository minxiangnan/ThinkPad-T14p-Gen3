#requires -Version 5.1
<#
.SYNOPSIS
  Backs up the internal Windows EFI System Partition (read-only on the disk; mounts it briefly).
.DESCRIPTION
  Default is a dry run.  With -Execute (elevated) it mounts Disk 0 Partition 1 (EFI system) with a
  temporary drive letter, copies its files to backups\windows-esp-<timestamp>\, exports BCD with
  bcdedit /export, writes the disk layout JSON, then removes the temporary drive letter.
  It never writes to the ESP and refuses any disk other than Disk 0.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File windows\backup-esp.ps1
  powershell -ExecutionPolicy Bypass -File windows\backup-esp.ps1 -Execute
#>
[CmdletBinding()]
param(
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$dest = Join-Path $repo "backups\windows-esp-$stamp"

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

$disk = Get-Disk -Number 0
if (-not $disk) { throw 'Disk 0 not found' }
$espType = '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
$esp = Get-Partition -DiskNumber 0 | Where-Object { [string]$_.GptType -eq $espType } | Select-Object -First 1
if (-not $esp) { throw 'No EFI System Partition found on Disk 0' }

Write-Host "Disk 0 : $($disk.FriendlyName) $([math]::Round($disk.Size/1GB,1)) GB ($($disk.BusType))"
Write-Host "ESP    : partition $($esp.PartitionNumber), $([math]::Round($esp.Size/1GB,3)) GB, offset $($esp.Offset)"
Write-Host "Target : $dest"

if (-not $Execute) {
    Write-Host ''
    Write-Host 'DRY RUN only. Nothing was mounted or written.'
    Write-Host 'To back up the ESP (needs an elevated PowerShell):'
    Write-Host "  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Execute"
    exit 0
}

if (-not (Test-IsAdmin)) { throw 'Run this from an elevated PowerShell (Administrator).' }

New-Item -ItemType Directory -Force -Path $dest | Out-Null

# Record layout metadata first.
$meta = [ordered]@{
    generated_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    disk = [ordered]@{ number = 0; friendly_name = $disk.FriendlyName; serial = $disk.SerialNumber; size_gb = [math]::Round($disk.Size/1GB, 2); bus_type = [string]$disk.BusType }
    esp = [ordered]@{ partition = $esp.PartitionNumber; offset = $esp.Offset; size_gb = [math]::Round($esp.Size/1GB, 3); gpt_type = [string]$esp.GptType }
    partitions = @(Get-Partition -DiskNumber 0 | ForEach-Object {
        [ordered]@{ partition = $_.PartitionNumber; offset = $_.Offset; size_gb = [math]::Round($_.Size/1GB, 3); type = [string]$_.Type; gpt_type = [string]$_.GptType; drive_letter = if ($_.DriveLetter) { [string]$_.DriveLetter } else { $null } }
    })
}
$meta | ConvertTo-Json -Depth 6 | Set-Content -Path (Join-Path $dest 'disk-layout.json') -Encoding UTF8

# Pick a free drive letter for the temporary mount.
$used = @(Get-PSDrive -PSProvider FileSystem | ForEach-Object { $_.Name.ToUpper() })
$letter = $null
foreach ($c in @('T','U','V','W','X','Y','Z')) {
    if ($used -notcontains $c) { $letter = $c; break }
}
if (-not $letter) { throw 'No free drive letter available for the temporary ESP mount' }
$mountPath = "${letter}:\"

try {
    Write-Host "Mounting ESP temporarily as $mountPath ..."
    Add-PartitionAccessPath -DiskNumber 0 -PartitionNumber $esp.PartitionNumber -DriveLetter $letter -ErrorAction Stop
    Start-Sleep -Seconds 1
    if (-not (Test-Path (Join-Path $mountPath 'EFI'))) { throw "Expected EFI folder not found on $mountPath" }
    $dstEfi = Join-Path $dest 'ESP'
    New-Item -ItemType Directory -Force -Path $dstEfi | Out-Null
    # Read-only copy from the ESP to the backup folder (robocopy exit codes 0-7 are success).
    $rc = Start-Process -FilePath 'robocopy.exe' -ArgumentList @("`"$mountPath`"", "`"$dstEfi`"", '/E', '/COPY:DAT', '/R:2', '/W:1', '/NFL', '/NDL', '/NJH', '/NJS') -Wait -PassThru -WindowStyle Hidden
    if ($rc.ExitCode -ge 8) { throw "robocopy failed with exit code $($rc.ExitCode)" }
    Write-Host "ESP files copied to $dstEfi"
} finally {
    try {
        Remove-PartitionAccessPath -DiskNumber 0 -PartitionNumber $esp.PartitionNumber -AccessPath $mountPath -ErrorAction SilentlyContinue
        Write-Host "Removed temporary ESP mount $mountPath"
    } catch {
        Write-Warning "Could not remove temporary mount ${mountPath}: $($_.Exception.Message)"
    }
}

# Export BCD (read-only export to a file) and boot config.
try {
    & bcdedit.exe /export (Join-Path $dest 'bcd-backup.bcd') | Out-Null
    Write-Host 'BCD exported (bcd-backup.bcd)'
} catch {
    Write-Warning "bcdedit export failed: $($_.Exception.Message)"
}
try {
    & bcdedit.exe /enum all > (Join-Path $dest 'bcdedit-enum-all.txt') 2>&1
} catch { }
Get-ChildItem -Path $dest -Recurse -File | ForEach-Object {
    [ordered]@{ path = $_.FullName.Substring($dest.Length + 1); bytes = $_.Length; sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash }
} | ConvertTo-Json -Depth 4 | Set-Content -Path (Join-Path $dest 'manifest.json') -Encoding UTF8

Write-Host ''
Write-Host "Backup complete: $dest"
Write-Host 'Restore is manual: mount the ESP, copy ESP\EFI back, and import bcd-backup.bcd only if BCD was changed.'
