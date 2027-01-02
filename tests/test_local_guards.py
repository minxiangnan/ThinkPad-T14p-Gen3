"""装机前只在临时目录中演练，不调用真实挂载、引导或镜像命令。"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class LocalGuards(unittest.TestCase):
    @unittest.skipUnless(shutil.which('powershell.exe'), '需 Windows PowerShell')
    def test_windows_refuses_unsafe_targets_and_wrong_sync_direction(self):
        # 即使断言失效也绝不能触及物理存储：拦截系统查询和写入入口，使用不存在的源目录。
        script = r'''
$ErrorActionPreference = 'Stop'
function Get-Disk { param($Number) [pscustomobject]@{Number=$Number;BusType=$bus;IsBoot=$boot;IsSystem=$false;PartitionStyle='GPT';UniqueId=$identity;Guid='fixed-guid'} }
function Get-Partition { param($DiskNumber) 1..$count | ForEach-Object { [pscustomobject]@{GptType='{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}';Guid='test'} } }
function Get-Volume { throw 'unexpected volume lookup' }
function Add-PartitionAccessPath { throw 'unexpected mount' }
function Start-Process { throw 'unexpected copy' }
function Refuses($block,$message) {
  try { & $block } catch { if ($_.Exception.Message -like "*$message*") { return }; throw }
  throw "unexpected success: $message"
}
$bus='USB'; $boot=$false; $count=1
$install={ & ./windows/install-efi.ps1 -DiskNumber 99 -SourceEfi 'missing' }
Refuses { & ./windows/install-efi.ps1 -DiskNumber 0 -SourceEfi 'missing' } 'Disk 0'
$bus='NVMe'; Refuses $install 'non-USB'
$bus='USB'; $boot=$true; Refuses $install 'boot/system'
$boot=$false; $count=2; Refuses $install 'Missing disk identity'
$identity='test-disk'; Refuses $install 'exactly one'
# 只验证预演身份的绑定条件，模拟磁盘，禁止实际挂载或复制。
$count=1
Refuses { & ./windows/install-efi.ps1 -DiskNumber 99 -SourceEfi 'missing' -Execute -ExpectedTarget 'stale' } 'Target not confirmed'
# 只加载目标复核函数，模拟盘号相同、设备已更换；不执行写入。
$ast=[Management.Automation.Language.Parser]::ParseFile((Resolve-Path windows/install-efi.ps1),[ref]$null,[ref]$null)
$fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Assert-Target'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
$fp=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-TargetFingerprint'},$true)
. ([scriptblock]::Create($fp.Extent.Text))
$token=Get-TargetFingerprint (Get-Disk -Number 99) ([pscustomobject]@{Guid='esp-one'})
if ($token.Length -ne 64 -or $token -eq (Get-TargetFingerprint (Get-Disk -Number 99) ([pscustomobject]@{Guid='esp-two'}))) { throw 'ESP identity lost' }
$DiskNumber=99; $disk=Get-Disk -Number 99; $identity='changed'
Refuses { Assert-Target } 'Target disk changed'
Refuses { & ./windows/sync-state.ps1 -Push -Pull } 'one direction'
Refuses { & ./windows/sync-state.ps1 } 'one direction'
'guards-ok'
'''
        p = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                            '-Command', script], cwd=ROOT, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(b'guards-ok', p.stdout)

    @unittest.skipUnless(shutil.which('bash'), '需 Bash')
    def test_boot_marker_is_bound_to_current_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 只载入函数；用隔离路径和模拟 UUID 测试上一次启动的标记不能通过。
            script = '''set -eu
T14P_LOOP_HOME="$PWD" T14P_SHARED_STATE="$PWD/not-mounted" source "$1"
boot_session() { printf 0123abcd98765432; }
printf 20270101-010203-11111111 > boot-collect.done
if current_boot_id; then exit 2; fi
printf 20270102-010203-0123abcd > boot-collect.done
[ "$(current_boot_id)" = 20270102-010203-0123abcd ]
if sync_pull || sync_push; then exit 3; fi
[ ! -e not-mounted ]
'''
            p = subprocess.run(['bash', '-c', script, 'test', (ROOT / 'macos/scripts/common.sh').as_posix()],
                               cwd=tmp, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)
