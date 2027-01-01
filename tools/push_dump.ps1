# Commit t14p-dump and push it to the PUBLIC repository this folder was cloned from. Needs Git for Windows.
# Git opens a browser window for the GitHub sign-in the first time.
# Stops if a file contains this machine's serial number, UUID or a MAC address.
$root = Split-Path -Parent $PSScriptRoot
$dump = Join-Path $root 't14p-dump'
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Host 'Git is not installed: https://git-scm.com/download/win'; exit 1 }
if (-not (Test-Path (Join-Path $root '.git'))) { Write-Host 'This folder is not a git clone. Use git clone instead of the zip.'; exit 1 }
if (-not (Test-Path (Join-Path $dump 'report.txt'))) { Write-Host 'No dump found. Run collect_windows.ps1 first.'; exit 1 }

$private = @()
$private += (Get-CimInstance Win32_BIOS).SerialNumber
$private += (Get-CimInstance Win32_BaseBoard).SerialNumber
$private += (Get-CimInstance Win32_ComputerSystemProduct).UUID
Get-CimInstance Win32_NetworkAdapter | Where-Object { $_.MACAddress } | ForEach-Object {
  $private += $_.MACAddress; $private += $_.MACAddress -replace ':', '-'; $private += $_.MACAddress -replace ':', ''
}
$private = $private | Where-Object { $_ -and $_.Trim().Length -ge 6 } | ForEach-Object { $_.Trim() } | Select-Object -Unique
foreach ($f in Get-ChildItem $dump -Recurse -File) {
  if ($f.Name -in 'msdm.dat', 'slic.dat') { Write-Host "$($f.Name) holds a Windows licence. Delete it first."; exit 1 }
  $bytes = [IO.File]::ReadAllBytes($f.FullName)
  $text = [Text.Encoding]::ASCII.GetString($bytes) + [Text.Encoding]::Unicode.GetString($bytes)
  foreach ($p in $private) {
    if ($text.IndexOf($p, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
      Write-Host "$($f.Name) contains a serial number, UUID or MAC address. Nothing was pushed."; exit 1
    }
  }
}

function Git-Run { & git -C $root @args; if ($LASTEXITCODE -ne 0) { Write-Host "git $($args[0]) failed"; exit 1 } }
Git-Run add -- t14p-dump
& git -C $root diff --cached --quiet -- t14p-dump
if ($LASTEXITCODE -ne 0) {
  Git-Run -c user.name=minxiangnan -c user.email=22230245+minxiangnan@users.noreply.github.com commit -q -m 'Add T14p hardware dump' -- t14p-dump
}
Git-Run pull -q --rebase
Git-Run push origin HEAD:main
Write-Host 'Pushed: https://github.com/minxiangnan/ThinkPad-T14p-Gen3/tree/main/t14p-dump'
