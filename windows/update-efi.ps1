#requires -Version 5.1
<#
.SYNOPSIS
  在自动备份当前外置 EFI 后，更新外置 Tahoe SSD 的唯一 EFI 目录。
.DESCRIPTION
  这是首装脚本之外的显式更新入口。它始终先调用 backup-efi.ps1 把当前 ESP 保存到
  E:\EFI_Backups，再预检新的 SourceEfi，最后将其暂存到目标 ESP 并逐文件回读。
  默认仍是 DRY RUN；只有管理员窗口同时提供 -ExpectedTarget 和 -Execute 才会写入。
  现有 EFI 会被保留为同一 ESP 上的 EFI-before-update-* 临时回退目录，更新成功后不删除，
  方便在 Windows 中先人工取证；正式回滚请使用 restore-efi.ps1。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File windows\update-efi.ps1 -DiskNumber 1 -SourceEfi dist\EFI
  powershell -ExecutionPolicy Bypass -File windows\update-efi.ps1 -DiskNumber 1 -SourceEfi dist\EFI -ExpectedTarget <指纹> -Execute
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][int]$DiskNumber,
    [Parameter(Mandatory = $true)][string]$SourceEfi,
    [string]$BackupRoot = 'E:\EFI_Backups',
    [string]$ExpectedTarget,
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Import-Module (Join-Path $PSScriptRoot 'efi_backup.psm1') -Force
$target = Get-ExternalTarget $DiskNumber
if (-not (Test-Path -LiteralPath $SourceEfi -PathType Container)) { throw "SourceEfi 不存在：$SourceEfi" }
$efiSource = (Resolve-Path -LiteralPath $SourceEfi).Path
$preflight = Join-Path $repo 'tools\preflight.py'
& python -X utf8 -I -B $preflight --candidate $efiSource
if ($LASTEXITCODE -ne 0) { throw '新的单一 EFI 预检失败，尚未挂载目标 ESP' }

Write-Host "目标磁盘 : $DiskNumber  $($target.Disk.FriendlyName)"
Write-Host "目标指纹 : $($target.Fingerprint)"
Write-Host "EFI 来源 : $efiSource"
if (-not $Execute) {
    Write-Host ''
    Write-Host 'DRY RUN only：没有备份、挂载、复制或修改外置 ESP。'
    Write-Host "正式更新必须使用管理员 PowerShell，并同时提供 -ExpectedTarget $($target.Fingerprint) -Execute。"
    exit 0
}
if (-not (Test-IsAdmin)) { throw '请在管理员 PowerShell 中执行 -Execute' }
if ($ExpectedTarget -ne $target.Fingerprint) { throw '目标指纹未确认或目标磁盘已变化，拒绝更新' }
if (-not (Test-Path -LiteralPath $BackupRoot -PathType Container)) { throw "备份目录不存在：$BackupRoot" }

# 任何 EFI 改动前先独立完成 E 盘快照；备份失败时不会继续写 ESP。
$backupScript = Join-Path $PSScriptRoot 'backup-efi.ps1'
& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $backupScript -DiskNumber $DiskNumber -BackupRoot $BackupRoot -ExpectedTarget $target.Fingerprint -Execute
if ($LASTEXITCODE -ne 0) { throw '更新前 EFI 备份失败，拒绝修改目标 ESP' }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$letter = Get-FreeDriveLetter
$mountPath = "${letter}:\"
$mounted = $false
$oldEfi = $null
$stage = $null
$published = $false
try {
    Assert-ExternalTarget $target
    Add-PartitionAccessPath -InputObject $target.Esp -AccessPath $mountPath -ErrorAction Stop
    $mounted = $true
    Start-Sleep -Seconds 1
    Assert-ExternalTarget $target $letter
    if ((Get-Volume -DriveLetter $letter -ErrorAction Stop).FileSystem -ne 'FAT32') { throw '目标 ESP 不是 FAT32' }
    $targetEfi = Join-Path $mountPath 'EFI'
    if (-not (Test-Path -LiteralPath $targetEfi -PathType Container)) { throw '目标 ESP 没有现有 EFI；首装请使用 install-efi.ps1' }
    $oldEfi = Join-Path $mountPath "EFI-before-update-$stamp"
    $stage = Join-Path $mountPath "EFI-update-$stamp"
    if ((Test-Path -LiteralPath $oldEfi) -or (Test-Path -LiteralPath $stage)) { throw 'ESP 上已有同名更新暂存目录' }
    Copy-Tree $efiSource $stage
    & python -X utf8 -I -B $preflight --candidate $efiSource --staged $stage
    if ($LASTEXITCODE -ne 0) { throw '外置 ESP 暂存副本预检失败，原 EFI 未改变' }
    Assert-ExternalTarget $target $letter
    # 目录改名不是严格断电原子交换；旧目录先保留，异常时立即恢复，且 E 盘已有完整备份。
    [IO.Directory]::Move($targetEfi, $oldEfi)
    try {
        [IO.Directory]::Move($stage, $targetEfi)
        $published = $true
    } catch {
        if ((Test-Path -LiteralPath $oldEfi -PathType Container) -and
            (-not (Test-Path -LiteralPath $targetEfi))) {
            [IO.Directory]::Move($oldEfi, $targetEfi)
        }
        throw
    }
    Write-Host "单一 EFI 已更新到 $mountPath"
    Write-Host "同一 ESP 保留旧目录：$oldEfi；需要回滚时优先使用 E:\EFI_Backups 快照。"
} finally {
    if ($mounted) {
        try {
            Assert-ExternalTarget $target $letter
            Remove-PartitionAccessPath -InputObject $target.Esp -AccessPath $mountPath -ErrorAction Stop
            Write-Host "已卸载临时 ESP 盘符 $mountPath"
        } catch {
            Write-Warning "无法移除临时 ESP 盘符 $mountPath：$($_.Exception.Message)"
        }
    }
}
