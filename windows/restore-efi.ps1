#requires -Version 5.1
<#
.SYNOPSIS
  从 E:\EFI_Backups 恢复外置 Tahoe SSD 的单一 EFI，并先备份当前版本。
.DESCRIPTION
  默认只列出并校验快照，不挂载 ESP。-Execute 仍要求管理员、目标指纹完全匹配、
  快照 manifest 完整且所有路径位于快照 EFI 目录内。恢复前先调用 backup-efi.ps1，
  因而错误选择快照也能从 E 盘取回刚才的当前版本。恢复采用暂存、逐文件回读和
  旧 EFI 保留策略；不会写 Disk 0、不会格式化磁盘、不会导入 BCD。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File windows\restore-efi.ps1 -DiskNumber 1 -Snapshot <快照目录>
  powershell -ExecutionPolicy Bypass -File windows\restore-efi.ps1 -DiskNumber 1 -Snapshot <快照目录> -ExpectedTarget <指纹> -Execute
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][int]$DiskNumber,
    [Parameter(Mandatory = $true)][string]$Snapshot,
    [string]$BackupRoot = 'E:\EFI_Backups',
    [string]$ExpectedTarget,
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'efi_backup.psm1') -Force
$target = Get-ExternalTarget $DiskNumber
$snapshotPath = (Resolve-Path -LiteralPath $Snapshot -ErrorAction Stop).Path.TrimEnd('\')
$backupRootPath = (Resolve-Path -LiteralPath $BackupRoot -ErrorAction Stop).Path.TrimEnd('\')
$snapshotEfi = Join-Path $snapshotPath 'EFI'
$manifestPath = Join-Path $snapshotPath 'manifest.json'
$layoutPath = Join-Path $snapshotPath 'disk-layout.json'
$receiptPath = Join-Path $snapshotPath 'receipt.json'

# 只接受 E:\EFI_Backups\external-esp\<当前指纹>\<时间> 目录，避免把任意目录当恢复源。
$expectedPrefix = (Join-Path (Join-Path $backupRootPath 'external-esp') $target.Fingerprint).TrimEnd('\') + '\'
if (-not $snapshotPath.StartsWith($expectedPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw '快照不在当前目标指纹对应的 E:\EFI_Backups 目录内'
}
foreach ($path in @($snapshotEfi, $manifestPath, $layoutPath, $receiptPath)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "快照缺少必要文件：$path" }
}

$layout = Get-Content -LiteralPath $layoutPath -Raw | ConvertFrom-Json
$receipt = Get-Content -LiteralPath $receiptPath -Raw | ConvertFrom-Json
if ([string]$layout.target_fingerprint -ne $target.Fingerprint -or
    [string]$receipt.target_fingerprint -ne $target.Fingerprint -or
    [string]$receipt.operation -ne 'external-efi-backup') {
    throw '快照磁盘布局或完成回执与当前目标指纹不一致'
}
if ([string]$layout.disk.unique_id -ne [string]$target.Disk.UniqueId -or
    [string]$layout.disk.guid -ne [string]$target.Disk.Guid -or
    [string]$layout.esp.guid -ne [string]$target.Esp.Guid) {
    throw '快照中的物理磁盘或 ESP GUID 与当前目标不一致'
}
if ($ExpectedTarget -and $ExpectedTarget -ne $target.Fingerprint) { throw 'ExpectedTarget 与当前目标指纹不一致' }

$parsed = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$manifest = @($parsed)
if ($manifest.Count -eq 0) { throw '快照 manifest 为空' }
$actual = @(Get-TreeManifest $snapshotEfi)
if (-not (Compare-TreeManifest $manifest $actual)) { throw '快照文件与 manifest 逐文件校验不一致' }
Assert-EfiShape $snapshotEfi

Write-Host "目标磁盘 : $DiskNumber  $($target.Disk.FriendlyName)"
Write-Host "目标指纹 : $($target.Fingerprint)"
Write-Host "恢复来源 : $snapshotPath"
Write-Host "文件数量 : $($actual.Count)"
if (-not $Execute) {
    Write-Host ''
    Write-Host 'DRY RUN only：快照、回执、目标身份和逐文件清单均已校验，没有挂载或修改 ESP。'
    Write-Host "正式恢复必须使用管理员 PowerShell，并提供 -ExpectedTarget $($target.Fingerprint) -Execute。"
    exit 0
}
if (-not (Test-IsAdmin)) { throw '请在管理员 PowerShell 中执行 -Execute' }
if ($ExpectedTarget -ne $target.Fingerprint) { throw '必须显式确认当前目标指纹，拒绝恢复' }
if (-not (Test-Path -LiteralPath $BackupRoot -PathType Container)) { throw "备份目录不存在：$BackupRoot" }

# 恢复前再备份当前 EFI，且把父进程已经确认的目标指纹传入子进程。
$backupScript = Join-Path $PSScriptRoot 'backup-efi.ps1'
$backupOutput = @(& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $backupScript -DiskNumber $DiskNumber -BackupRoot $BackupRoot -ExpectedTarget $target.Fingerprint -Execute)
if ($LASTEXITCODE -ne 0) { throw '恢复前当前 EFI 备份失败，拒绝继续' }
if (-not ($backupOutput | Where-Object { $_ -is [string] -and $_.Trim() -like '*external-esp*' })) {
    throw '恢复前备份脚本没有返回完成快照路径，拒绝继续'
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$letter = Get-FreeDriveLetter
$mountPath = "${letter}:\"
$mounted = $false
try {
    Assert-ExternalTarget $target
    Add-PartitionAccessPath -InputObject $target.Esp -AccessPath $mountPath -ErrorAction Stop
    $mounted = $true
    Start-Sleep -Seconds 1
    Assert-ExternalTarget $target $letter
    if ((Get-Volume -DriveLetter $letter -ErrorAction Stop).FileSystem -ne 'FAT32') { throw '目标 ESP 不是 FAT32' }
    $targetEfi = Join-Path $mountPath 'EFI'
    if (-not (Test-Path -LiteralPath $targetEfi -PathType Container)) { throw '目标 ESP 没有现有 EFI；请使用首装脚本' }
    $stage = Join-Path $mountPath "EFI-restore-$stamp"
    $old = Join-Path $mountPath "EFI-before-restore-$stamp"
    if ((Test-Path -LiteralPath $stage) -or (Test-Path -LiteralPath $old)) { throw 'ESP 上已有同名恢复目录' }
    Copy-Tree $snapshotEfi $stage
    $staged = @(Get-TreeManifest $stage)
    if (-not (Compare-TreeManifest $manifest $staged)) { throw '外置 ESP 暂存副本逐文件回读失败' }
    Assert-EfiShape $stage
    Assert-ExternalTarget $target $letter
    [IO.Directory]::Move($targetEfi, $old)
    try {
        [IO.Directory]::Move($stage, $targetEfi)
    } catch {
        if ((Test-Path -LiteralPath $old -PathType Container) -and (-not (Test-Path -LiteralPath $targetEfi))) {
            [IO.Directory]::Move($old, $targetEfi)
        }
        throw
    }
    Write-Host "已从历史快照恢复单一 EFI：$mountPath"
    Write-Host "恢复前旧目录保留为：$old"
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
