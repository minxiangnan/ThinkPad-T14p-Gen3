# Commit t14p-dump and push it to the PUBLIC repository this folder was cloned from. Needs Git for Windows.
# Git opens a browser window for the GitHub sign-in the first time.
# 机主授权本机硬件标识公开；仅允许这台设备的主线采集流程，仍禁止系统密钥和账户凭据。
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$dump = Join-Path $root 't14p-dump'
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Host 'Git is not installed: https://git-scm.com/download/win'; exit 1 }
if (-not (Test-Path (Join-Path $root '.git'))) { Write-Host 'This folder is not a git clone. Use git clone instead of the zip.'; exit 1 }
if (-not (Test-Path (Join-Path $dump 'report.txt'))) { Write-Host 'No dump found. Run collect_windows.ps1 first.'; exit 1 }

# 目录里已收录本机序列号、UUID 和 MAC，不可再按这些字段拒绝整批推送。
# 只接受本机型号和已登记的物理 UUID，授权不得延伸到其他人的设备。
$identity = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $dump 'windows-21ru\physical-identifiers.json') | ConvertFrom-Json
if ($identity.model -ne '21RUA001CD' -or (Get-CimInstance Win32_ComputerSystem).Model -ne $identity.model -or
    -not $identity.hardware_uuid -or (Get-CimInstance Win32_ComputerSystemProduct).UUID -ne $identity.hardware_uuid) {
  throw 'This hardware publication is only authorized for the registered T14p.'
}
if ((git -C $root branch --show-current) -ne 'main') { throw 'Run only on main.' }
foreach ($f in Get-ChildItem -LiteralPath $dump -Recurse -File -Force) {
  if ($f.Name -in 'msdm.dat', 'slic.dat' -or $f.Extension -notin '.txt', '.json', '.dat', '.bin', '.plist') {
    throw "Unexpected or licence-bearing file: $($f.Name)"
  }
  $bytes = [IO.File]::ReadAllBytes($f.FullName)
  $text = [Text.Encoding]::ASCII.GetString($bytes) + [Text.Encoding]::Unicode.GetString($bytes)
  # 固件报告可列出 MSDM 数量，但不能含原始许可表、Windows 产品密钥或 BitLocker 恢复密钥。
  if ($text -match '^(MSDM|SLIC)' -or $text -match '\b(?:[A-Z0-9]{5}-){4}[A-Z0-9]{5}\b|\b(?:\d{6}-){7}\d{6}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:password|access_token|api_key)"?\s*[:=]') {
    throw "Possible credential found: $($f.Name)"
  }
}

function Git-Run { & git -C $root @args; if ($LASTEXITCODE -ne 0) { Write-Host "git $($args[0]) failed"; exit 1 } }
# 只同步 main，分叉时停止，不把其他分支、标签或无关的本地改动一同带入。
Git-Run pull -q --ff-only --no-tags origin main
Git-Run add -- t14p-dump
& git -C $root diff --cached --quiet -- t14p-dump
if ($LASTEXITCODE -ne 0) {
  Git-Run -c user.name=minxiangnan -c user.email=22230245+minxiangnan@users.noreply.github.com commit -q -m '更新本机 T14p 硬件采集与固件记录' -- t14p-dump
}
Git-Run push origin HEAD:main
$remote = git -C $root ls-remote origin refs/heads/main
if (-not $remote -or ($remote -split '\s+')[0] -ne (git -C $root rev-parse HEAD)) { throw 'Remote main verification failed.' }
Write-Host 'Pushed: https://github.com/minxiangnan/ThinkPad-T14p-Gen3/tree/main/t14p-dump'
