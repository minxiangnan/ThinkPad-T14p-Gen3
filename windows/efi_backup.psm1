# EFI 外置 ESP 备份工具函数。
# 所有调用方都必须先核对 USB/GPT/非 Disk 0，随后再用磁盘和分区 GUID 复核，
# 不能因为盘号或盘符变化而把备份写到错误设备。
$ErrorActionPreference = 'Stop'

$script:EspType = '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'

function Get-TargetFingerprint($DiskInfo, $PartitionInfo) {
    $fields = @([string]$DiskInfo.UniqueId, [string]$DiskInfo.Guid, [string]$PartitionInfo.Guid)
    $bytes = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $fields -Compress))
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }
    finally { $sha.Dispose() }
}

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($id)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-ExternalTarget([int]$DiskNumber) {
    if ($DiskNumber -eq 0) { throw '拒绝 Disk 0：它是内置 Windows 磁盘' }
    $disk = Get-Disk -Number $DiskNumber -ErrorAction Stop
    if ($disk.IsBoot -or $disk.IsSystem -or $disk.IsOffline -or $disk.IsReadOnly) {
        throw '拒绝启动盘、系统盘、脱机盘或只读盘'
    }
    if ([string]$disk.BusType -ne 'USB') { throw '目标磁盘不是 USB 外置盘' }
    if ([string]$disk.PartitionStyle -ne 'GPT') { throw '目标磁盘不是 GPT，不能作为 EFI 外置盘' }
    if (-not $disk.UniqueId -or -not $disk.Guid) { throw '目标磁盘缺少唯一身份' }
    $parts = @(Get-Partition -DiskNumber $DiskNumber -ErrorAction Stop |
        Where-Object { [string]$_.GptType -eq $script:EspType })
    if ($parts.Count -ne 1) { throw '目标外置盘必须有且只有一个 EFI System Partition' }
    $esp = $parts[0]
    if ($esp.IsBoot -or $esp.IsSystem -or -not $esp.Guid) { throw '目标 ESP 身份不完整或被标记为启动/系统分区' }
    [pscustomobject]@{ Disk = $disk; Esp = $esp; Fingerprint = (Get-TargetFingerprint $disk $esp) }
}

function Assert-ExternalTarget($Target, [string]$MountedLetter) {
    $current = Get-Disk -Number $Target.Disk.Number -ErrorAction Stop
    if ([string]$current.UniqueId -ne [string]$Target.Disk.UniqueId -or
        [string]$current.Guid -ne [string]$Target.Disk.Guid -or
        [string]$current.BusType -ne 'USB' -or $current.IsBoot -or $current.IsSystem -or
        $current.IsOffline -or $current.IsReadOnly) {
        throw '目标磁盘在操作期间发生变化，拒绝继续'
    }
    if ($MountedLetter) {
        $bound = Get-Partition -DriveLetter $MountedLetter -ErrorAction Stop
    } else {
        $bound = Get-Partition -DiskNumber $Target.Disk.Number -PartitionNumber $Target.Esp.PartitionNumber -ErrorAction Stop
    }
    if ([string]$bound.Guid -ne [string]$Target.Esp.Guid -or
        $bound.DiskNumber -ne $Target.Disk.Number -or [string]$bound.GptType -ne $script:EspType -or
        $bound.IsBoot -or $bound.IsSystem) {
        throw '目标 ESP 在操作期间发生变化，拒绝继续'
    }
}

function Get-FreeDriveLetter {
    $used = @(Get-PSDrive -PSProvider FileSystem | ForEach-Object { $_.Name.ToUpperInvariant() })
    foreach ($c in @('T','U','V','W','X','Y','Z')) {
        if ($used -notcontains $c) { return $c }
    }
    throw '没有可用的临时盘符挂载 ESP'
}

function Get-RelativePath([string]$Root, [string]$Path) {
    return $Path.Substring($Root.TrimEnd('\').Length + 1).Replace('\', '/')
}

function Get-TreeManifest([string]$Root) {
    $rootPath = (Resolve-Path -LiteralPath $Root -ErrorAction Stop).Path.TrimEnd('\')
    if (-not (Test-Path -LiteralPath $Root -PathType Container)) { return @() }
    $rootItem = Get-Item -LiteralPath $Root -Force -ErrorAction Stop
    if ($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "EFI 根目录不能是链接：$Root" }
    $items = @()
    $pending = New-Object System.Collections.Generic.Queue[object]
    $pending.Enqueue($rootItem)
    while ($pending.Count -gt 0) {
        $directory = $pending.Dequeue()
        foreach ($item in @(Get-ChildItem -LiteralPath $directory.FullName -Force -ErrorAction Stop)) {
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "EFI 树不能包含链接或重解析点：$($item.FullName)"
            }
            if ($item.PSIsContainer) {
                $pending.Enqueue($item)
            } else {
                $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $item.FullName).Hash.ToLowerInvariant()
                $items += [ordered]@{ path = Get-RelativePath $rootPath $item.FullName; bytes = $item.Length; sha256 = $hash }
            }
        }
    }
    return @($items | Sort-Object path)
}

function Compare-TreeManifest($Expected, $Actual) {
    $expectedMap = @{}
    $actualMap = @{}
    foreach ($item in @($Expected)) {
        if ($expectedMap.ContainsKey([string]$item.path)) { return $false }
        $expectedMap[[string]$item.path] = "$($item.bytes):$($item.sha256.ToLowerInvariant())"
    }
    foreach ($item in @($Actual)) {
        if ($actualMap.ContainsKey([string]$item.path)) { return $false }
        $actualMap[[string]$item.path] = "$($item.bytes):$($item.sha256.ToLowerInvariant())"
    }
    if ($expectedMap.Count -ne $actualMap.Count) { return $false }
    foreach ($key in $expectedMap.Keys) {
        if (-not $actualMap.ContainsKey($key) -or $actualMap[$key] -ne $expectedMap[$key]) { return $false }
    }
    return $true
}

function Assert-EfiShape([string]$Root) {
    foreach ($relative in @('BOOT\BOOTx64.efi', 'BOOT\.contentVisibility', 'OC\OpenCore.efi', 'OC\config.plist')) {
        $path = Join-Path $Root $relative
        if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or (Get-Item -LiteralPath $path).Length -eq 0) {
            throw "EFI 快照缺少必要文件：$relative"
        }
    }
    $visibility = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes((Join-Path $Root 'BOOT\.contentVisibility')))
    if ($visibility -ne 'Disabled') { throw 'EFI/BOOT/.contentVisibility 内容异常' }
}

function Copy-Tree([string]$Source, [string]$Destination) {
    $sourcePath = (Resolve-Path -LiteralPath $Source -ErrorAction Stop).Path.TrimEnd('\')
    $destinationParent = (Resolve-Path -LiteralPath (Split-Path -Parent $Destination) -ErrorAction Stop).Path.TrimEnd('\')
    $destinationPath = Join-Path $destinationParent (Split-Path -Leaf $Destination)
    if ($sourcePath -eq $destinationPath -or $destinationPath.StartsWith($sourcePath + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw '禁止把 EFI 复制到源目录或源目录的子目录'
    }
    New-Item -ItemType Directory -Path $Destination -ErrorAction Stop | Out-Null
    $rc = Start-Process -FilePath 'robocopy.exe' -ArgumentList @(
        "`"$Source`"", "`"$Destination`"", '/E', '/COPY:DAT', '/DCOPY:DAT', '/XJ', '/R:2', '/W:1',
        '/NFL', '/NDL', '/NJH', '/NJS') -Wait -PassThru -WindowStyle Hidden
    if ($rc.ExitCode -ge 8) { throw "robocopy 复制失败，退出码 $($rc.ExitCode)" }
}

function Write-JsonFile($Value, [string]$Path) {
    ConvertTo-Json -InputObject $Value -Depth 12 | Set-Content -LiteralPath $Path -Encoding UTF8
}

Export-ModuleMember -Function *
