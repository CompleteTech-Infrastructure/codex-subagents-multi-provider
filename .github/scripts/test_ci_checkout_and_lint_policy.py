import re
import unittest
from pathlib import Path
from unittest.mock import patch

import verify_cargo_workspace_manifests as manifests

ROOT = Path(__file__).resolve().parents[2]


class CheckoutAndLintPolicyTest(unittest.TestCase):
    def test_fork_runner_mappings_avoid_private_groups_and_xlarge_macos(self):
        # Every blocking and postmerge workflow job must fall back to standard
        # GitHub-hosted runners outside openai/codex.
        expected_map = (
            '{"macos-15-xlarge":"macos-15","windows-x64":"windows-2025",'
            '"windows-latest":"windows-2025","windows-arm64":"windows-11-arm"}'
        )
        workflows = (
            "bazel.yml",
            "rust-ci.yml",
            "rust-ci-full.yml",
            "rust-ci-full-nextest-platform.yml",
            "sdk.yml",
        )
        for filename in workflows:
            source = (ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
            anchors = dict(re.findall(r"&([a-zA-Z_][\w-]*)\s+(.+)$", source, re.M))
            for job, block in re.findall(
                r"^  ([a-zA-Z_][\w-]*):\n(.*?)(?=^  [a-zA-Z_][\w-]*:|\Z)",
                source,
                re.M | re.S,
            ):
                runs_on = re.search(r"^    runs-on: (.+)$", block, re.M)
                if not runs_on:
                    continue
                expr = runs_on.group(1)
                if expr.startswith("*"):
                    expr = anchors[expr[1:]]
                elif expr.startswith("&"):
                    expr = expr.split(" ", 1)[1]
                with self.subTest(workflow=filename, job=job):
                    if (
                        "macos-15-xlarge" in block
                        or "runners" in block
                        or "runner_group" in block
                        or "matrix." in expr
                    ):
                        self.assertIn("github.repository == 'openai/codex'", expr)
                        if "fromJSON('{" in expr:
                            self.assertIn(f"fromJSON('{expected_map}')", expr)
                        else:
                            self.assertTrue(
                                expr.endswith("|| 'windows-2025' }}")
                                or expr.endswith("|| 'ubuntu-24.04' }}"),
                                expr,
                            )

    def test_fork_cold_build_budgets_preserve_upstream_and_short_jobs(self):
        policies = {
            "bazel.yml": {
                "test": "120",
                "test-windows-shard": "90",
                "test-windows-native-main": "90",
                "clippy": "90",
                "verify-release-build": "90",
            },
            "rust-ci.yml": {
                "argument_comment_lint_prebuilt": "${{ github.repository == 'openai/codex' && matrix.timeout_minutes || 90 }}",
            },
            "sdk.yml": {
                "python-sdk-installation": "10",
                "sdks": "90",
            },
        }
        for filename, jobs in policies.items():
            source = (ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
            actual = {}
            for job, block in re.findall(
                r"^  ([a-zA-Z_][\w-]*):\n(.*?)(?=^  [a-zA-Z_][\w-]*:|\Z)",
                source,
                re.M | re.S,
            ):
                timeout = re.search(r"^    timeout-minutes: (.+)$", block, re.M)
                if timeout:
                    actual[job] = timeout.group(1)
            self.assertEqual(set(actual), set(jobs), filename)
            for job, expected in jobs.items():
                self.assertEqual(actual[job], expected, f"{filename}/{job}")
        matrix = (ROOT / ".github/workflows/rust-ci.yml").read_text(encoding="utf-8")
        self.assertEqual(
            re.findall(r"^            timeout_minutes: (\d+)$", matrix, re.M),
            ["30"] * 3,
        )

    def test_windows_jobs_enable_long_paths_before_checkout(self):
        # Include both reusable nextest jobs and cargo_voice_inputs: every
        # Windows-capable job checks out the repository independently.
        windows_jobs = {
            "bazel.yml": [
                "test-windows-shard",
                "test-windows-native-main",
                "clippy",
                "verify-release-build",
            ],
            "rust-ci.yml": ["argument_comment_lint_prebuilt"],
            "rust-ci-full.yml": [
                "argument_comment_lint_prebuilt",
                "cargo_voice_inputs",
                "lint_build",
            ],
            "rust-ci-full-nextest-platform.yml": ["archive", "shard"],
        }
        for filename, jobs in windows_jobs.items():
            source = (ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
            for job in jobs:
                with self.subTest(workflow=filename, job=job):
                    block = re.search(
                        r"^  " + re.escape(job) + r":\n(.*?)(?=^  [a-zA-Z_][\w-]*:|\Z)",
                        source,
                        re.M | re.S,
                    )
                    self.assertIsNotNone(block)
                    steps = block.group(1).split("    steps:", 1)[1]
                    before_checkout = steps.split("uses: actions/checkout@", 1)[0]
                    self.assertIn("if: runner.os == 'Windows'", before_checkout)
                    self.assertIn("shell: pwsh", before_checkout)
                    self.assertIn(
                        "working-directory: ${{ runner.temp }}", before_checkout
                    )
                    self.assertIn(
                        "run: git config --global core.longpaths true", before_checkout
                    )

    def test_code_mode_cannot_reintroduce_feature_exception(self):
        manifest = {
            "package": {
                "name": "codex-code-mode",
                **{k: {"workspace": True} for k in manifests.WORKSPACE_PACKAGE_FIELDS},
            },
            "lints": {"workspace": True},
            "features": {"sandbox": ["v8/v8_enable_sandbox"]},
        }
        with patch.object(manifests, "load_manifest", return_value=manifest):
            errors = manifests.manifest_errors(
                manifests.CARGO_RS_ROOT / "code-mode/Cargo.toml",
                set(),
                set(),
                set(),
                set(),
            )
        self.assertIn(
            "remove `[features]`; new workspace crate features are not allowed", errors
        )

    def test_stale_feature_exceptions_remain_errors(self):
        errors = {}
        with patch.object(
            manifests, "MANIFEST_FEATURE_EXCEPTIONS", {"obsolete/Cargo.toml": {}}
        ):
            manifests.add_unused_exception_errors(errors, set(), set(), set())
        self.assertIn(
            "remove the stale `[features]` exception", errors["obsolete/Cargo.toml"][0]
        )


if __name__ == "__main__":
    unittest.main()
