"""Offline archive preflight -- standard library only, no daemon or tag lookup."""
import io
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr


class PortableWorker(unittest.TestCase):
    def test_wrong_archive_is_refused_before_tar_or_docker(self):
        from tools.wide_beam_fea import portable_worker
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'wrong.tar'
            path.write_bytes(b'not the qualified image')
            message = io.StringIO()
            with redirect_stdout(message), redirect_stderr(message):
                code = portable_worker.main([str(path)])
            self.assertEqual(code, 1)
            self.assertIn('archive_sha256 mismatch', message.getvalue())
