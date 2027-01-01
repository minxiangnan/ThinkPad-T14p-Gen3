# ThinkPad T14p Gen 3: read-only hardware collector for Windows.
# Run in an elevated PowerShell, with Windows started from the firmware (F12), not through OpenCore:
#   powershell -ExecutionPolicy Bypass -File .\collect_windows.ps1
# Writes t14p-dump\report.txt and t14p-dump\acpi\*.dat in the repository folder. It uploads nothing and changes no setting.
# Serial numbers, MAC addresses and the MSDM table (Windows product key) are not collected.
# The acpi folder holds Lenovo firmware code: keep it private, do not commit it.
param([string]$Out = (Join-Path (Split-Path -Parent $PSScriptRoot) 't14p-dump'))
$ErrorActionPreference = 'Continue'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Write-Warning 'Not elevated: BIOS settings and some ACPI data may be missing.' }
$acpi = Join-Path $Out 'acpi'
New-Item -ItemType Directory -Force -Path $acpi | Out-Null
$report = New-Object System.Collections.Generic.List[string]
function Section($t) { $report.Add(''); $report.Add("## $t") }

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class Fw {
  [DllImport("kernel32.dll", SetLastError=true)]
  public static extern uint EnumSystemFirmwareTables(uint provider, byte[] buffer, uint size);
  [DllImport("kernel32.dll", SetLastError=true)]
  public static extern uint GetSystemFirmwareTable(uint provider, uint id, byte[] buffer, uint size);
}
'@
$skip = 'MSDM', 'SLIC'
$provider = [uint32]0x41435049

Section 'ACPI tables'
$size = [Fw]::EnumSystemFirmwareTables($provider, $null, 0)
$list = New-Object byte[] $size
[void][Fw]::EnumSystemFirmwareTables($provider, $list, $size)
$seen = @{}
for ($i = 0; $i + 4 -le $list.Length; $i += 4) {
  $sig = [Text.Encoding]::ASCII.GetString($list, $i, 4)
  if ($seen[$sig] -or $skip -contains $sig -or $sig -eq 'SSDT') { continue }
  $seen[$sig] = $true
  $id = [BitConverter]::ToUInt32($list, $i)
  $n = [Fw]::GetSystemFirmwareTable($provider, $id, $null, 0)
  if ($n -eq 0) { continue }
  $buf = New-Object byte[] $n
  [void][Fw]::GetSystemFirmwareTable($provider, $id, $buf, $n)
  [IO.File]::WriteAllBytes((Join-Path $acpi ($sig.Trim().ToLower() + '.dat')), $buf)
  $report.Add("$sig $n bytes")
}
# GetSystemFirmwareTable only returns the first SSDT; the registry holds all of them (SSDT, SSD1, SSD2, ...).
$k = 0
Get-ChildItem 'HKLM:\HARDWARE\ACPI' -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -like 'SSD*' } | Sort-Object PSChildName | ForEach-Object {
  Get-ChildItem $_.PSPath -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
    foreach ($v in $_.GetValueNames()) {
      $d = $_.GetValue($v)
      if ($d -is [byte[]] -and $d.Length -ge 36) {
        $k++
        [IO.File]::WriteAllBytes((Join-Path $acpi "ssdt$k.dat"), $d)
        $report.Add(('SSDT {0} {1} bytes' -f $k, $d.Length))
      }
    }
  }
}

Section 'System'
$cs = Get-CimInstance Win32_ComputerSystem; $bios = Get-CimInstance Win32_BIOS; $cpu = Get-CimInstance Win32_Processor
$report.Add("Model $($cs.Model) / $($cs.SystemFamily)")
$report.Add("BIOS $($bios.SMBIOSBIOSVersion)")
$report.Add("CPU $($cpu.Name) cores=$($cpu.NumberOfCores) threads=$($cpu.NumberOfLogicalProcessors)")

# Hardware IDs only: instance IDs can contain serial numbers and MAC-derived values.
Section 'Devices (class | status | name | hardware ID | location)'
Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match '^(PCI|ACPI|HID|USB|HDAUDIO|INTELAUDIO|SWC|DISPLAY)\\' } | Sort-Object Class, FriendlyName | ForEach-Object {
  $hw = @($_.HardwareID)[0]
  $loc = ''
  if ($_.InstanceId -like 'PCI\*' -or $_.InstanceId -like 'ACPI\*') {
    $loc = @((Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName 'DEVPKEY_Device_LocationPaths' -ErrorAction SilentlyContinue).Data)[0]
  }
  $report.Add(('{0} | {1} | {2} | {3} | {4}' -f $_.Class, $_.Status, $_.FriendlyName, $hw, $loc))
}

Section 'BIOS settings (read only)'
Get-CimInstance -Namespace root\wmi -ClassName Lenovo_BiosSetting -ErrorAction SilentlyContinue |
  Where-Object { $_.CurrentSetting -and $_.CurrentSetting -match 'Secure|Virtual|VTd|DMA|VMD|Thunderbolt|USB4|Sleep|Ethernet|LAN|TrackPoint|TouchPad|FnCtrl|BIOSUpdate|ThirdParty|3rd|Graphics|Hyper' } |
  ForEach-Object { $report.Add($_.CurrentSetting) }

Section 'Encryption state'
Get-CimInstance -Namespace root\cimv2\Security\MicrosoftVolumeEncryption -ClassName Win32_EncryptableVolume -ErrorAction SilentlyContinue |
  ForEach-Object { $report.Add(('{0} ProtectionStatus={1}' -f $_.DriveLetter, $_.ProtectionStatus)) }

$report | Set-Content -Encoding UTF8 (Join-Path $Out 'report.txt')
Write-Host "Done: $Out"
Write-Host 'Read report.txt before sharing it. Do not publish the acpi folder.'
