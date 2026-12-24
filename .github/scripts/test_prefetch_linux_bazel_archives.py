import base64
import hashlib
import io
import os
import re
import shlex
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import prefetch_linux_bazel_archives as archives


class PrefetchLinuxBazelArchivesTest(unittest.TestCase):
    def test_pins_match_repository_rules(self) -> None:
        expected = {
            "musl-1.2.6.tar.gz": "1YX9O2E8ZhUfwySejtRPdwIMtebB5jWmFtP5+CRgUSo=",
            "libcap-2.27.tar.gz": "JgtUnBVLB8PNwWuczJPARjPDn0+2pKO40fpbipw/X+g=",
        }
        self.assertEqual(archives.ARCHIVES.keys(), expected.keys())
        for name, (digest, mirrors) in archives.ARCHIVES.items():
            self.assertEqual(digest, base64.b64decode(expected[name]).hex())
            self.assertGreaterEqual(len(set(mirrors)), 2)
            self.assertTrue(all(url.startswith("https://") for url in mirrors))

    def test_only_verified_files_are_exposed_to_bazel(self) -> None:
        data = b"expected archive"
        sha256 = hashlib.sha256(data).hexdigest()
        mirrors = ("https://first.example", "https://second.example")
        files = {name: (sha256, mirrors) for name in ("a.tar.gz", "b.tar.gz")}
        with TemporaryDirectory(prefix="runner temp ") as temp:
            env_file = Path(temp) / "env"
            env = {"GITHUB_ENV": str(env_file), "RUNNER_TEMP": temp, "BAZELRC": "ci.rc"}
            with (
                patch.dict(os.environ, env),
                patch.object(archives, "ARCHIVES", files),
                patch.object(subprocess, "run") as curl,
                patch("sys.stdout", new_callable=io.StringIO) as output,
            ):
                curl.side_effect = [
                    subprocess.CompletedProcess([], 0, b"wrong checksum"),
                    subprocess.CompletedProcess([], 0, data),
                    subprocess.CompletedProcess([], 28, data),
                    subprocess.CompletedProcess([], 0, b"truncated"),
                ]
                archives.main()
            self.assertIn("No verified mirror for b.tar.gz", output.getvalue())
            self.assertEqual(
                [call.args[0][-1] for call in curl.call_args_list],
                [f"{url}/{name}" for name in files for url in mirrors],
            )
            setting, rc = env_file.read_text().strip().split(",")
            self.assertEqual(setting, "BAZELRC=ci.rc")
            distdir = Path(rc).parent
            self.assertEqual(
                shlex.split(Path(rc).read_text()), ["common", f"--distdir={distdir}"]
            )
            self.assertEqual((distdir / "a.tar.gz").read_bytes(), data)
            self.assertFalse((distdir / "b.tar.gz").exists())

    def test_only_hosted_fork_linux_jobs_prefetch_before_bazel(self) -> None:
        path = Path(__file__).resolve().parents[1] / "workflows/bazel.yml"
        source = path.read_text(encoding="utf-8")
        self.assertIn(
            "if: runner.os == 'Linux' && runner.environment == 'github-hosted' && "
            "github.repository != 'openai/codex'\n"
            "        run: python3 .github/scripts/prefetch_linux_bazel_archives.py",
            source,
        )
        jobs = re.findall(
            r"^  ([\w-]+):\n(.*?)(?=^  [\w-]+:|\Z)",
            source.split("\njobs:\n", 1)[1],
            re.M | re.S,
        )
        enabled = {
            job: block for job, block in jobs if "prefetch_linux_archives" in block
        }
        self.assertEqual(set(enabled), {"test", "clippy", "verify-release-build"})
        for block in enabled.values():
            step = block.index("prefetch_linux_archives")
            self.assertLess(block.index("actions/prepare-bazel-ci"), step)
            self.assertLess(step, block.index("run-bazel-ci.sh"))

    def test_linux_prefetch_precedes_rust_and_sdk_bazel_actions(self) -> None:
        workflows = Path(__file__).resolve().parents[1] / "workflows"
        lint = "uses: ./.github/actions/run-argument-comment-lint"
        jobs = {
            "rust-ci.yml": {"argument_comment_lint_prebuilt": lint},
            "rust-ci-full.yml": {
                "argument_comment_lint_prebuilt": lint,
                "cargo_voice_inputs": "uses: ./third_party/voice/cargo-ci/produce",
            },
            "sdk.yml": {"sdks": "run-bazel-ci.sh"},
        }
        for filename, expected in jobs.items():
            source = (workflows / filename).read_text(encoding="utf-8")
            guard = (
                "runner.os == 'Linux' && runner.environment == 'github-hosted' "
                "&& github.repository != 'openai/codex'"
            )
            if filename == "rust-ci.yml":
                guard += " && steps.argument_comment_lint_gate.outputs.run == 'true'"
            command = "run: python3 .github/scripts/prefetch_linux_bazel_archives.py"
            self.assertEqual(source.count(command), 1, filename)
            self.assertIn(f"if: {guard}\n        {command}", source)
            blocks = re.findall(
                r"^  ([\w-]+):\n(.*?)(?=^  [\w-]+:|\Z)",
                source.split("\njobs:\n", 1)[1],
                re.M | re.S,
            )
            enabled = {
                job: block.replace("*prefetch_linux_archives", command)
                for job, block in blocks
                if command in block or "*prefetch_linux_archives" in block
            }
            self.assertEqual(enabled.keys(), expected.keys(), filename)
            for job, block in enabled.items():
                with self.subTest(workflow=filename, job=job):
                    self.assertEqual(block.count(command), 1)
                    start = block.index(command)
                    before = (
                        "actions/prepare-bazel-ci"
                        if job == "sdks"
                        else "actions/checkout@"
                    )
                    self.assertLess(block.index(before), start)
                    self.assertLess(start, block.index(expected[job]))
