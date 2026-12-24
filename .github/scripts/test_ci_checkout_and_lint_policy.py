import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class CheckoutAndLintPolicyTest(unittest.TestCase):
    def test_fork_runner_mappings_avoid_private_groups_and_xlarge_macos(self):
        expected_map = (
            '{"macos-15-xlarge":"macos-15","windows-x64":"windows-2025",'
            '"windows-latest":"windows-2025","windows-arm64":"windows-11-arm"}'
        )
        # Inventory every routed job independently of its current runs-on format.
        routed = {
            "bazel.yml": (
                "test",
                "test-windows-shard",
                "test-windows-native-main",
                "clippy",
                "verify-release-build",
            ),
            "rust-ci.yml": ("argument_comment_lint_prebuilt",),
            "rust-ci-full.yml": (
                "argument_comment_lint_prebuilt",
                "cargo_voice_inputs",
                "lint_build",
                "lint_build_musl",
            ),
            "rust-ci-full-nextest-platform.yml": ("archive", "shard"),
            "sdk.yml": ("python-sdk-installation", "sdks"),
        }
        for filename, jobs in routed.items():
            source = (ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
            anchors = dict(re.findall(r"&([a-zA-Z_][\w-]*)[ \t]+(.+)$", source, re.M))
            blocks = dict(
                re.findall(
                    r"^  ([a-zA-Z_][\w-]*):\n(.*?)(?=^  [a-zA-Z_][\w-]*:|\Z)",
                    source.split("\njobs:\n", 1)[1],
                    re.M | re.S,
                )
            )
            for job in jobs:
                with self.subTest(workflow=filename, job=job):
                    self.assertIn(job, blocks)
                    # A multiline group mapping must fail, even on both SDK jobs.
                    fields = re.findall(r"^    runs-on: (.+)$", blocks[job], re.M)
                    self.assertEqual(len(fields), 1)
                    expr = fields[0]
                    if expr.startswith("*"):
                        expr = anchors[expr[1:]]
                    elif expr.startswith("&"):
                        expr = expr.split(" ", 1)[1]
                    self.assertTrue(
                        expr.startswith("${{ github.repository == 'openai/codex' && "),
                        expr,
                    )
                    if filename == "sdk.yml":
                        self.assertTrue(expr.endswith("|| 'ubuntu-24.04' }}"), expr)
                    elif job in ("test-windows-shard", "test-windows-native-main"):
                        self.assertTrue(expr.endswith("|| 'windows-2025' }}"), expr)
                    else:
                        self.assertIn(f"fromJSON('{expected_map}')", expr)

    def test_windows_zip_adapter_runs_after_checkout_before_installer(self):
        action = "./.github/actions/setup-hosted-windows-unzip"
        expected = {
            "bazel.yml": (
                "test-windows-shard",
                "test-windows-native-main",
                "clippy",
                "verify-release-build",
            ),
            "rust-ci.yml": ("argument_comment_lint_prebuilt",),
            "rust-ci-full.yml": (
                "argument_comment_lint_prebuilt",
                "cargo_voice_inputs",
                "lint_build",
            ),
            "rust-ci-full-nextest-platform.yml": ("archive", "shard"),
        }
        workflows = ROOT / ".github/workflows"
        enabled = {
            path.name
            for path in workflows.glob("*.yml")
            if action in path.read_text(encoding="utf-8")
        }
        self.assertEqual(enabled, set(expected))
        for filename, jobs in expected.items():
            source = (workflows / filename).read_text(encoding="utf-8")
            self.assertEqual(source.count("uses: " + action), len(jobs))
            for job in jobs:
                with self.subTest(workflow=filename, job=job):
                    block = re.search(
                        r"^  " + re.escape(job) + r":\n(.*?)(?=^  [a-zA-Z_][\w-]*:|\Z)",
                        source,
                        re.M | re.S,
                    )
                    self.assertIsNotNone(block)
                    after = block.group(1).split("uses: actions/checkout@", 1)[1]
                    step = after.split("      - ", 2)[1]
                    self.assertIn("uses: " + action, step)
                    self.assertIn(
                        "if: runner.os == 'Windows' && runner.environment == 'github-hosted' && "
                        "github.repository != 'openai/codex'",
                        step,
                    )
                    if filename == "rust-ci.yml":
                        self.assertIn(
                            "&& steps.argument_comment_lint_gate.outputs.run == 'true'",
                            step,
                        )
        source = (ROOT / action / "action.yml").read_text(encoding="utf-8")
        self.assertLess(source.index("type -P unzip"), source.index("mkdir --"))
        self.assertIn('/System32/tar.exe" -xf tmp -- "$@"', source)
        self.assertIn('cygpath -w "$tools" >> "$GITHUB_PATH"', source)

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

    def test_fork_windows_bazel_checks_consent_before_checkout(self):
        for filename in ("bazel.yml", "rust-ci.yml", "rust-ci-full.yml"):
            source = (ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
            for job, block in re.findall(
                r"^  ([a-zA-Z_][\w-]*):\n(.*?)(?=^  [a-zA-Z_][\w-]*:|\Z)",
                source,
                re.M | re.S,
            ):
                if not re.search(
                    r"uses: \./(?:\.github/actions/(?:setup-bazel-windows|"
                    r"run-argument-comment-lint)|third_party/voice/cargo-ci/produce)$",
                    block,
                    re.M,
                ):
                    continue
                with self.subTest(workflow=filename, job=job):
                    before_checkout = block.split("uses: actions/checkout@", 1)[0]
                    if "*require_msvc_consent" in before_checkout:
                        before_checkout = source.split("&require_msvc_consent", 1)[1]
                    check = before_checkout.split("Enable long paths", 1)[0]
                    check = check.split("Check MSVC license consent", 1)[1]
                    self.assertIn("id: msvc_consent", check)
                    self.assertIn("runner.os == 'Windows' &&", check)
                    self.assertIn("github.repository != 'openai/codex' &&", check)
                    self.assertIn(
                        "!github.repository || !github.repository_id ||", check
                    )
                    self.assertIn(
                        "vars.CODEX_BAZEL_MSVC_CI_REPOSITORY != "
                        "format('{0}@{1}', github.repository, github.repository_id)",
                        check,
                    )
                    self.assertIn("exit 1", check)
                    self.assertNotIn("continue-on-error", check)
                    if filename == "rust-ci.yml":
                        self.assertIn(
                            "steps.argument_comment_lint_gate.outputs.run == 'true' &&",
                            check,
                        )

    def test_cleanup_after_bazel_setup_only_excludes_consent_failures(self):
        expected = {
            "bazel.yml": {
                "test-windows-shard": 2,
                "test-windows-native-main": 3,
                "clippy": 3,
                "verify-release-build": 3,
            },
            "rust-ci.yml": {"argument_comment_lint_prebuilt": 1},
        }
        for filename, jobs in expected.items():
            source = (ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
            for job, count in jobs.items():
                with self.subTest(workflow=filename, job=job):
                    block = re.search(
                        r"^  " + re.escape(job) + r":\n(.*?)(?=^  [a-zA-Z_][\w-]*:|\Z)",
                        source,
                        re.M | re.S,
                    )
                    self.assertIsNotNone(block)
                    conditions = re.findall(
                        r"^        if: (always\(\) .+)$", block.group(1), re.M
                    )
                    self.assertEqual(len(conditions), count)
                    for condition in conditions:
                        self.assertTrue(
                            condition.startswith("always() && !cancelled()")
                        )
                        self.assertTrue(
                            condition.endswith(
                                " && steps.msvc_consent.outcome != 'failure'"
                            )
                        )


if __name__ == "__main__":
    unittest.main()
