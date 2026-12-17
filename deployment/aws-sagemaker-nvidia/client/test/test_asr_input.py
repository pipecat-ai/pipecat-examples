"""Offline checks for the Magpie-to-Nemotron test client handoff."""

import os
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_asr_ws import _resolve_pcm
from test_magpie_http import _save_wav


class TestAsrInput(unittest.TestCase):
    def test_magpie_wav_fallback(self):
        with TemporaryDirectory() as root, chdir(root):
            samples = b"\x10\x00\x20\x00"
            _save_wav(samples, 24000, Path("tmp/magpie-test.wav"))

            pcm, rate, _ = _resolve_pcm(None, 16000)
            self.assertEqual((pcm, rate), (samples, 24000))

    @patch.dict(os.environ, MAGPIE_SAMPLE_RATE_HZ="22050")
    def test_existing_pcm_and_explicit_input_take_precedence(self):
        with TemporaryDirectory() as root, chdir(root):
            _save_wav(b"\x01\x00", 24000, Path("tmp/magpie-test.wav"))
            Path("tmp/magpie-test.pcm").write_bytes(b"\x02\x00")

            self.assertEqual(_resolve_pcm(None, 16000)[:2], (b"\x02\x00", 22050))
            self.assertEqual(_resolve_pcm("tmp/magpie-test.wav", 16000)[:2], (b"\x01\x00", 24000))
