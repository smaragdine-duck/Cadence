"""Offline tests for double-click startup and the one-time dependency setup."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import runtime_setup as setup


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="Cadence test ")
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        self.runtime = self.home / "runtime"
        self.requirements = self.home / "requirements.txt"
        self.requirements.write_text("test==1")
        for item in [
            patch.dict(os.environ, CADENCE_HOME=str(self.home), CADENCE_PYTHON=""),
            patch.object(setup, "REQUIREMENTS", self.requirements),
            patch.object(setup, "_check_platform"),
        ]:
            item.start()
            self.addCleanup(item.stop)
        disk = patch.object(setup.shutil, "disk_usage")
        self.disk = disk.start().return_value
        self.addCleanup(disk.stop)
        self.disk.free = 5_000_000_000
        self.status = []

    def install(self):
        return setup.model_python(self.status.append)

    def test_override(self):
        os.environ["CADENCE_PYTHON"] = sys.executable
        self.assertEqual(self.install(), Path(sys.executable))
        os.environ["CADENCE_PYTHON"] = str(self.home / "missing")
        with self.assertRaisesRegex(RuntimeError, "CADENCE_PYTHON"):
            self.install()
        self.assertFalse(self.runtime.exists())

    def test_low_space_stops_before_any_download(self):
        self.disk.free = 500_000_000
        with patch.object(setup.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "4 GB"):
                self.install()
            run.assert_not_called()

    def test_retry_after_interruption_and_reuse_offline(self):
        attempted = []

        def installer(args, **kwargs):
            attempted.append(args)
            if args[-1] == "--ensure-uv":
                tool = self.runtime / "tools" / ("uv.exe" if setup.WINDOWS else "uv")
                tool.parent.mkdir()
                tool.touch()
            elif args[1] == "venv":
                python = args[-1] / ("Scripts/python.exe" if setup.WINDOWS else "bin/python")
                python.parent.mkdir(parents=True)
                python.touch()
            elif len(attempted) == 3:
                raise subprocess.CalledProcessError(1, args)

        with patch.object(setup.subprocess, "run", side_effect=installer):
            with self.assertRaisesRegex(RuntimeError, "try again"):
                self.install()
            python = self.install()
            self.assertTrue(python.is_file())
            self.assertEqual(len(attempted), 4)
            self.assertIn(self.requirements, attempted[-1])
            self.assertIn(python, attempted[-1])
            self.assertEqual("--torch-backend" in attempted[-1], sys.platform != "darwin")
            self.disk.free = 200_000_000
            self.assertEqual(self.install(), python)
            self.assertEqual(len(attempted), 4)
            self.requirements.write_text("test==2")
            self.disk.free = 5_000_000_000
            self.assertEqual(self.install(), python)
            self.assertEqual(len(attempted), 5)

    @unittest.skipIf(os.name == "nt", "POSIX launchers")
    def test_launch_from_another_directory_with_spaces(self):
        shutil.copy2(setup.APP / "start.sh", self.home / "start.sh")
        (self.home / "start.sh").chmod(0o644)
        (self.home / "server.py").write_text("import sys\nprint('SERVER', sys.argv[1:])\n")
        env = dict(os.environ, PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
        run = subprocess.run(
            ["/bin/sh", self.home / "start.sh"], env=env,
            cwd=self.home.parent, capture_output=True, text=True, check=True,
        )
        self.assertIn("SERVER ['--open']", run.stdout)
        self.assertFalse(self.runtime.exists())

    @unittest.skipIf(os.name == "nt", "POSIX launcher")
    def test_invalid_download_never_runs(self):
        curl = self.home / "curl"
        curl.write_text('#!/bin/sh\nwhile [ "$1" != "-o" ]; do shift; done\necho corrupt > "$2"\n')
        curl.chmod(0o700)
        env = dict(os.environ, PATH=str(self.home) + os.pathsep + os.environ["PATH"])
        run = subprocess.run(
            ["/bin/sh", setup.APP / "start.sh", "--ensure-uv"],
            capture_output=True, text=True, env=env,
        )
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("could not be verified", run.stderr)
        self.assertFalse((self.runtime / "tools" / "uv").exists())
