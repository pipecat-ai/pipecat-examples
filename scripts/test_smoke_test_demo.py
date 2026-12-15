"""Exercise the smoke runner with short-lived local demos."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.smoke_test_demo import run_demo_with_timeout


class TestSmokeDemo(unittest.TestCase):
    @patch("subprocess.run")
    def test_partial_line_cannot_block_timeout(self, sync):
        sync.return_value.returncode = 0
        with TemporaryDirectory() as root:
            demo = Path(root) / "demo"
            demo.mkdir()
            (demo / "bot.py").write_text(
                "import time, pathlib\n"
                "print('starting...', end='', flush=True)\n"
                "time.sleep(2)\n"
                "pathlib.Path('finished').touch()\n"
            )
            result = run_demo_with_timeout("demo", f'"{sys.executable}" bot.py', 1, Path(root))
            self.assertEqual(result, 0)
            self.assertFalse((demo / "finished").exists())
