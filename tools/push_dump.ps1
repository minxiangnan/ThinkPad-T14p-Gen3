# Push t14p-dump (report.txt and acpi\*.dat) to the PRIVATE repository. Needs Git for Windows.
# Git opens a browser window for the GitHub sign-in the first time.
param([string]$Repo = 'https://github.com/minxiangnan/ThinkPad-T14p-Gen3-dump.git')
$dump = Join-Path (Split-Path -Parent $PSScriptRoot) 't14p-dump'
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Host 'Git is not installed: https://git-scm.com/download/win'; exit 1 }
if (-not (Test-Path (Join-Path $dump 'report.txt'))) { Write-Host 'No dump found. Run collect_windows.ps1 first.'; exit 1 }
foreach ($t in 'msdm', 'slic') {
  if (Test-Path (Join-Path $dump "acpi\$t.dat")) { Write-Host "$t.dat must not be uploaded. Delete it first."; exit 1 }
}
function Git-Run { & git -C $dump @args; if ($LASTEXITCODE -ne 0) { Write-Host "git $($args[0]) failed"; exit 1 } }
Set-Content -Encoding ASCII (Join-Path $dump '.gitattributes') '* -text'
if (-not (Test-Path (Join-Path $dump '.git'))) { Git-Run init -q }
Git-Run add -A
& git -C $dump diff --cached --quiet
if ($LASTEXITCODE -ne 0) {
  Git-Run -c user.name=minxiangnan -c user.email=22230245+minxiangnan@users.noreply.github.com commit -q -m 'T14p hardware dump'
}
Git-Run push $Repo HEAD:main
Write-Host 'Pushed to the private repository.'
