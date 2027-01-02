#requires -Version 5.1
<#
.SYNOPSIS
  仅供本机首装：将 dist\EFI 部署到外置 USB SSD 自有的、尚无 EFI 目录的 FAT32 ESP。
.DESCRIPTION
  默认只预演，不挂载。核对设备并备好独立救援盘后，才可在管理员窗口使用预演输出的命令。
  拒绝内置盘、盘号复用和覆盖旧 EFI。脚本不分区、不抹盘、不制作 Apple 恢复环境。
.EXAMPLE
  powershell -File windows\install-efi.ps1 -DiskNumber 1 -SourceEfi dist\EFI
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][int]$DiskNumber,
    [Parameter(Mandatory = $true)][string]$SourceEfi,
    [string]$ExpectedTarget,
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$espType = '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if ($DiskNumber -eq 0) { throw 'Refusing Disk 0 (internal Windows disk). Point -DiskNumber at the external USB SSD.' }
$disk = Get-Disk -Number $DiskNumber
if (-not $disk) { throw "Disk $DiskNumber not found" }
if ($disk.IsBoot -ne $false -or $disk.IsSystem -ne $false -or $disk.IsOffline -or $disk.IsReadOnly) { throw 'Refusing boot/system, offline or read-only disk.' }
if ([string]$disk.BusType -ne 'USB') { throw 'Refusing non-USB disk.' }
if ([string]$disk.PartitionStyle -ne 'GPT') { throw "Disk $DiskNumber is $($disk.PartitionStyle); an EFI System Partition needs GPT." }

# 盘号和盘符都可能在热插拔后复用；将物理盘唯一标识、GPT 磁盘 GUID 与 ESP GUID 绑定。
if (-not $disk.UniqueId -or -not $disk.Guid) { throw 'Missing disk identity.' }
function Assert-Target([string]$MountedLetter) {
    $current = Get-Disk -Number $DiskNumber
    if ($current.UniqueId -ne $disk.UniqueId -or $current.Guid -ne $disk.Guid -or $current.BusType -ne 'USB' -or
        $current.IsBoot -ne $false -or $current.IsSystem -ne $false -or $current.IsOffline -or $current.IsReadOnly) {
        throw 'Target disk changed; refusing to proceed.'
    }
    if ($MountedLetter) {
        $bound = Get-Partition -DriveLetter $MountedLetter
    } else {
        $bound = Get-Partition -DiskNumber $DiskNumber -PartitionNumber $esp.PartitionNumber
    }
    if ($bound.DiskNumber -ne $DiskNumber -or $bound.Guid -ne $esp.Guid -or $bound.IsBoot -or $bound.IsSystem -or $bound.GptType -ne $espType) {
        throw 'Target partition changed; refusing to proceed.'
    }
}
$partitions = @(Get-Partition -DiskNumber $DiskNumber | Where-Object { [string]$_.GptType -eq $espType })
if ($partitions.Count -ne 1) { throw 'Expected exactly one external EFI System Partition.' }
$esp = $partitions[0]
if ($esp.IsBoot -or $esp.IsSystem -or -not $esp.Guid) { throw 'Unsafe or unidentified ESP.' }

# 把首次预演的磁盘和分区共同绑定，防止换盘后沿用同一个编号。摘要只用于核对，不是凭据。
function Get-TargetFingerprint($DiskInfo, $PartitionInfo) {
    $fields = @([string]$DiskInfo.UniqueId, [string]$DiskInfo.Guid, [string]$PartitionInfo.Guid)
    $bytes = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $fields -Compress))
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }
    finally { $sha.Dispose() }
}
$fingerprint = Get-TargetFingerprint $disk $esp
if ($Execute -and ($ExpectedTarget -ne $fingerprint)) { throw 'Target not confirmed or changed since dry run.' }
if (-not (Test-Path -LiteralPath $SourceEfi)) { throw "SourceEfi not found: $SourceEfi" }
$efiSource = (Resolve-Path -LiteralPath $SourceEfi).Path

Write-Host "Target disk : $DiskNumber  $($disk.FriendlyName)  $([math]::Round($disk.Size/1GB,1)) GB  ($($disk.BusType))"
Write-Host "Target ESP  : partition $($esp.PartitionNumber), $([math]::Round($esp.Size/1GB,3)) GB"
Write-Host "Source EFI  : $efiSource"
Write-Host "Candidate   : $(Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $efiSource 'OC\config.plist')).Hash  (config.plist sha256)"

# 预演与正式写入共用相同的 G0、候选版本和文件完整性检查。
$preflight = Join-Path $repo 'tools\preflight.py'
& python -X utf8 -I -B $preflight --candidate $efiSource
if ($LASTEXITCODE -ne 0) { throw 'Candidate preflight failed. Nothing was mounted.' }

if (-not $Execute) {
    Write-Host ''
    Write-Host 'DRY RUN only. Nothing was mounted, copied or deleted.'
    Write-Host 'To write the EFI to this disk (elevated PowerShell):'
    Write-Host "  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" -DiskNumber $DiskNumber -SourceEfi `"$efiSource`" -ExpectedTarget $fingerprint -Execute"
    exit 0
}

if (-not (Test-IsAdmin)) { throw 'Run this from an elevated PowerShell (Administrator).' }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$receiptDir = Join-Path $repo "backups\esp-disk$DiskNumber-$stamp"
New-Item -ItemType Directory -Force -Path $receiptDir | Out-Null

$used = @(Get-PSDrive -PSProvider FileSystem | ForEach-Object { $_.Name.ToUpper() })
$letter = $null
foreach ($c in @('T','U','V','W','X','Y','Z')) { if ($used -notcontains $c) { $letter = $c; break } }
if (-not $letter) { throw 'No free drive letter for temporary ESP mount' }
$mountPath = "${letter}:\"

$mounted = $false
try {
    Write-Host "Mounting ESP temporarily as $mountPath ..."
    Assert-Target
    Add-PartitionAccessPath -InputObject $esp -AccessPath $mountPath -ErrorAction Stop
    $mounted = $true
    Start-Sleep -Seconds 1
    # 热插拔可能导致磁盘编号变化。挂载后再次校对盘符、分区 GUID 与文件系统。
    Assert-Target $letter
    if ((Get-Volume -DriveLetter $letter).FileSystem -ne 'FAT32') {
        throw 'Mounted partition does not match the selected FAT32 ESP.'
    }

    $targetEfi = Join-Path $mountPath 'EFI'
    # FAT32 上两次改名并非断电安全的交换。首装绝不移开现有启动入口，旧版和救援盘原样保留。
    if (Test-Path -LiteralPath $targetEfi) { throw 'Existing EFI found. Refusing to replace it.' }
    $stage = Join-Path $mountPath "T14P-stage-$stamp"
    if (Test-Path -LiteralPath $stage) { throw 'Staging directory already exists.' }
    Assert-Target $letter
    $rc = Start-Process -FilePath 'robocopy.exe' -ArgumentList @("`"$efiSource`"", "`"$stage`"", '/E', '/R:2', '/W:1', '/NFL', '/NDL', '/NJH', '/NJS') -Wait -PassThru -WindowStyle Hidden
    if ($rc.ExitCode -ge 8) { throw "Staging copy failed (robocopy $($rc.ExitCode)); original EFI unchanged." }
    & python -X utf8 -I -B $preflight --candidate $efiSource --staged $stage
    if ($LASTEXITCODE -ne 0) { throw 'Staged files failed verification. Original EFI unchanged.' }
    Assert-Target $letter
    # Move 在目标已存在时失败；暂存后即使出现新的 EFI，也绝不覆盖或删除它。
    [IO.Directory]::Move($stage, $targetEfi)
    Write-Host "EFI copied to $mountPath"
} finally {
    if ($mounted) {
        try {
            Assert-Target $letter
            Remove-PartitionAccessPath -InputObject $esp -AccessPath $mountPath -ErrorAction Stop
            Write-Host "Removed temporary ESP mount $mountPath"
        } catch {
            Write-Warning "Could not remove temporary mount ${mountPath}: $($_.Exception.Message)"
        }
    }
}

# Leave a manifest of what was installed.
[ordered]@{
    installed_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    disk_number = $DiskNumber
    disk_name = $disk.FriendlyName
    source_efi = $efiSource
    config_sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $efiSource 'OC\config.plist')).Hash
    target_fingerprint = $fingerprint
} | ConvertTo-Json | Set-Content -Path (Join-Path $receiptDir 'install-receipt.json') -Encoding UTF8

Write-Host ''
Write-Host "EFI install complete. Receipt: $receiptDir"
