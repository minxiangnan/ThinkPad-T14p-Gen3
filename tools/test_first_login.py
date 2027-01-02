"""回归测试 Finder 助手在 ASCII locale 下读取中文子进程输出。"""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import verify

ROOT = Path(__file__).resolve().parents[1]


def load_first_login():
    # 被测文件是 py2app 的主脚本，导入时不得执行真机检查；入口现在只在 __main__ 下运行。
    old = os.environ.get('RESOURCEPATH')
    os.environ['RESOURCEPATH'] = str(ROOT)
    try:
        spec = importlib.util.spec_from_file_location('t14p_first_login_test', ROOT / 'macos/first_login.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if old is None:
            os.environ.pop('RESOURCEPATH', None)
        else:
            os.environ['RESOURCEPATH'] = old


class FirstLoginEncoding(unittest.TestCase):
    def setUp(self):
        self.module = load_first_login()

    def test_dialog_decodes_chinese_button(self):
        with patch.object(self.module.subprocess, 'check_output', return_value='启用实验加速') as run:
            self.assertTrue(self.module.dialog('检查通过', '启用实验加速'))
        self.assertEqual(run.call_args.kwargs['encoding'], 'utf-8')
        self.assertEqual(run.call_args.kwargs['errors'], 'strict')

    def test_authorize_decodes_chinese_result(self):
        completed = subprocess.CompletedProcess([], 0, stdout='完成', stderr='')
        with patch.object(self.module.subprocess, 'run', return_value=completed) as run, \
                patch.object(self.module, 'dialog') as dialog:
            self.module.authorize('install')
        self.assertEqual(run.call_args.kwargs['encoding'], 'utf-8')
        self.assertEqual(run.call_args.kwargs['errors'], 'strict')
        self.assertEqual(run.call_args.kwargs['timeout'], 3700)
        self.assertIn('with timeout of 3600 seconds', run.call_args.args[0][2])
        dialog.assert_called_once_with('完成')

    def test_runner_decodes_chinese_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = verify.CheckContext(Path(tmp))
            result = context.run([
                sys.executable,
                '-c',
                "import sys;sys.stdout.buffer.write('检查通过'.encode('utf-8'))",
            ])
        self.assertEqual(result.rc, 0)
        self.assertEqual(result.out, '检查通过')


if __name__ == '__main__':
    unittest.main()
