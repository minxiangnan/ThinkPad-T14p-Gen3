#requires -Version 5.1
<#
.SYNOPSIS
  备份外置 Tahoe SSD 的 EFI 到 E:\EFI_Backups。
.DESCRIPTION
  默认只预演，不挂载、不复制、不写入 ESP。使用 -Execute 后，脚本会严格核对
  USB/GPT/非 Disk 0/唯一 ESP 以及磁盘与分区 GUID，然后把完整 EFI 树、隐藏文件、
  磁盘布局和逐文件 SHA-256 清单保存到 E:\EFI_Backups\external-esp\<指纹>\<时间>。
  这是外置 macOS EFI 的备份；windows\backup-esp.ps1 仍专门备份 Disk 0 Windows ESP。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File windows\backup-efi.ps1 -DiskNumber 1
  powershell -ExecutionPolicy Bypass -File windows\backup-efi.ps1 -DiskNumber 1 -Execute
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][int]$DiskNumber,
    [string]$BackupRoot = 'E:\EFI_Backups',
    [string]$ExpectedTarget,
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
$module = Join-Path $PSScriptRoot 'efi_backup.psm1'
Import-Module $module -Force
$target = Get-ExternalTarget $DiskNumber
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$dest = Join-Path (Join-Path (Join-Path $BackupRoot 'external-esp') $target.Fingerprint) $stamp

Write-Host "目标磁盘 : $DiskNumber  $($target.Disk.FriendlyName) $([math]::Round($target.Disk.Size/1GB,1)) GB"
Write-Host "目标 ESP  : partition $($target.Esp.PartitionNumber), $([math]::Round($target.Esp.Size/1GB,3)) GB"
Write-Host "目标指纹 : $($target.Fingerprint)"
Write-Host "备份目录 : $dest"
if ($ExpectedTarget -and $ExpectedTarget -ne $target.Fingerprint) { throw 'ExpectedTarget 与当前目标指纹不一致，拒绝备份' }

if (-not $Execute) {
    Write-Host ''
    Write-Host 'DRY RUN only：没有挂载 ESP，也没有创建或写入备份。'
    Write-Host '确认目标磁盘和备份盘后，用管理员 PowerShell 加 -Execute 执行。'
    exit 0
}
if (-not (Test-IsAdmin)) { throw '请在管理员 PowerShell 中执行 -Execute' }
if (-not (Test-Path -LiteralPath $BackupRoot -PathType Container)) {
    throw "备份盘目录不存在：$BackupRoot。请先确认 E: 已连接，不自动创建盘符或格式化磁盘。"
}
$backupRootItem = Get-Item -LiteralPath $BackupRoot -Force -ErrorAction Stop
if ($backupRootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '备份根目录不能是重解析点' }
$backupDriveLetter = ([IO.Path]::GetPathRoot($backupRootItem.FullName)).TrimEnd('\').TrimEnd(':')
if ($backupDriveLetter -notmatch '^[A-Za-z]$') { throw '备份根目录必须位于带盘符的独立卷上' }
$backupPartition = Get-Partition -DriveLetter $backupDriveLetter -ErrorAction Stop
if ($backupPartition.DiskNumber -eq $target.Disk.Number) { throw 'E:\EFI_Backups 不能位于待修改的目标磁盘上' }

$snapshotParent = Split-Path -Parent $dest
New-Item -ItemType Directory -Force -Path $snapshotParent -ErrorAction Stop | Out-Null
if (Test-Path -LiteralPath $dest) { throw "备份目录已存在，拒绝覆盖快照：$dest" }
New-Item -ItemType Directory -Path $dest -ErrorAction Stop | Out-Null
$mounted = $false
$letter = $null
try {
    Assert-ExternalTarget $target
    $letter = Get-FreeDriveLetter
    $mountPath = "${letter}:\"
    Add-PartitionAccessPath -InputObject $target.Esp -AccessPath $mountPath -ErrorAction Stop
    $mounted = $true
    Start-Sleep -Seconds 1
    Assert-ExternalTarget $target $letter
    if ((Get-Volume -DriveLetter $letter -ErrorAction Stop).FileSystem -ne 'FAT32') {
        throw '挂载后的目标分区不是 FAT32'
    }
    $sourceEfi = Join-Path $mountPath 'EFI'
    if (-not (Test-Path -LiteralPath $sourceEfi -PathType Container)) {
        throw "目标 ESP 没有 EFI 目录：$sourceEfi。不会把空目录当作可回滚快照。"
    }
    $backupEfi = Join-Path $dest 'EFI'
    Copy-Tree $sourceEfi $backupEfi
    Assert-EfiShape $sourceEfi
    Assert-EfiShape $backupEfi
    $sourceManifest = @(Get-TreeManifest $sourceEfi)
    $manifest = @(Get-TreeManifest $backupEfi)
    if ($manifest.Count -eq 0 -or -not (Compare-TreeManifest $sourceManifest $manifest)) {
        throw 'EFI 源树与备份副本逐文件校验不一致，拒绝生成可恢复快照'
    }
    Write-JsonFile $manifest (Join-Path $dest 'manifest.json')

    $layout = [ordered]@{
        generated_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        target_fingerprint = $target.Fingerprint
        disk = [ordered]@{
            number = $target.Disk.Number; unique_id = [string]$target.Disk.UniqueId
            guid = [string]$target.Disk.Guid; friendly_name = $target.Disk.FriendlyName
            serial = [string]$target.Disk.SerialNumber; size_bytes = $target.Disk.Size
            bus_type = [string]$target.Disk.BusType; partition_style = [string]$target.Disk.PartitionStyle
        }
        esp = [ordered]@{
            partition = $target.Esp.PartitionNumber; guid = [string]$target.Esp.Guid
            gpt_type = [string]$target.Esp.GptType; offset = $target.Esp.Offset; size_bytes = $target.Esp.Size
        }
    }
    Write-JsonFile $layout (Join-Path $dest 'disk-layout.json')
    $receipt = [ordered]@{
        operation = 'external-efi-backup'; completed_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        target_fingerprint = $target.Fingerprint; disk_number = $DiskNumber
        backup_root = (Resolve-Path -LiteralPath $BackupRoot).Path; file_count = $manifest.Count
        source = 'external ESP EFI'; note = '此快照可由 windows/restore-efi.ps1 经过同一目标指纹校验后恢复'
    }
    Write-JsonFile $receipt (Join-Path $dest 'receipt.json')
    # 回读三份元数据和清单，只有完整快照才向调用方返回成功。
    $null = Get-Content -LiteralPath (Join-Path $dest 'manifest.json') -Raw | ConvertFrom-Json
    $null = Get-Content -LiteralPath (Join-Path $dest 'disk-layout.json') -Raw | ConvertFrom-Json
    $checkReceipt = Get-Content -LiteralPath (Join-Path $dest 'receipt.json') -Raw | ConvertFrom-Json
    if ([string]$checkReceipt.target_fingerprint -ne $target.Fingerprint -or
        [string]$checkReceipt.operation -ne 'external-efi-backup') { throw '备份回执回读失败' }
    Write-Host "已完成外置 EFI 备份：$dest（$($manifest.Count) 个文件）"
    Write-Output $dest
} finally {
    if ($mounted) {
        try {
            Assert-ExternalTarget $target $letter
            Remove-PartitionAccessPath -InputObject $target.Esp -AccessPath "${letter}:\" -ErrorAction Stop
            Write-Host "已卸载临时 ESP 盘符 ${letter}:\"
        } catch {
            Write-Warning "无法移除临时 ESP 盘符 ${letter}:\：$($_.Exception.Message)"
        }
    }
}
