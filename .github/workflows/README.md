# Workflow Strategy

The workflows in this directory are split so that pull requests get fast, review-friendly signal while `main` still gets the full cross-platform verification pass.

## Pull Requests

- Required checks run against GitHub's synthetic merge commit, not the pull
  request head alone. This includes changes already on `main` and catches
  conflicts before they reach the branch.
- `bazel.yml` is the main pre-merge verification path for Rust code.
  It runs Bazel `test` and Bazel `clippy` on the supported Bazel targets,
  including the generated Rust test binaries needed to lint inline `#[cfg(test)]`
  code.
- `rust-ci.yml` keeps the Cargo-native PR checks intentionally small:
  - `cargo fmt --check`
  - `cargo shear`
  - `argument-comment-lint` on Linux, macOS, and Windows
  - `tools/argument-comment-lint` package tests when the lint or its workflow wiring changes

## Post-Merge On `main`

- `bazel.yml` also runs on pushes to `main`.
  This re-verifies the merged Bazel path and populates the public GCS cache.
- `rust-ci-full.yml` is the full Cargo-native verification workflow.
  It keeps the heavier checks off the PR path while still validating them after merge:
  - the full Cargo `clippy` matrix
  - the full Cargo `nextest` matrix via per-platform archive-backed shards
  - Windows ARM64 nextest archives cross-compiled on Windows x64, then replayed on native Windows ARM64 shards
  - release-profile Cargo builds
  - cross-platform `argument-comment-lint`
  - Linux remote-env tests

## Rule Of Thumb

- If a build/test/clippy check can be expressed in Bazel, prefer putting the PR-time version in `bazel.yml`.
- Keep `rust-ci.yml` fast enough that it usually does not dominate PR latency.
- Reserve `rust-ci-full.yml` for heavyweight Cargo-native coverage that Bazel does not replace yet.

### Public Bazel action cache

Set `CODEX_BAZEL_GCS_BUCKET` and `CODEX_BAZEL_GCS_WORKLOAD_IDENTITY_PROVIDER`
as GitHub Actions secrets in `openai/codex`. They identify the bucket and its
GitHub OIDC provider. The job exchanges its identity for temporary Google
credentials. Protected main pushes populate the cache. Protected main
dispatches and Rust release tags can read it. Pull requests build without
GCS credentials.

After a main push populates the cache and a separate runner reports a remote
cache hit, set the repository variable `CODEX_BAZEL_RELEASES` to `true` to
build the additional Bazel artifacts on Rust release tags. The release
workflow selects one build-system matrix for the build, signing, and
packaging jobs. Cargo artifacts remain the default.

Once public Bazel CI passes, require the `Bazel result` check in the main
branch ruleset. It reports the result of the full Bazel workflow.

## Fork runner selection

The CI jobs in `bazel.yml`, `rust-ci.yml`, `rust-ci-full.yml`,
`rust-ci-full-nextest-platform.yml` and `sdk.yml` keep their existing runner
selection in `openai/codex`. On forks these workflows request the following
[standard GitHub-hosted runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).

| Upstream runner     | Fork runner        | Architecture |
| ------------------- | ------------------ | ------------ |
| Linux x64 group     | `ubuntu-24.04`     | x64          |
| Linux ARM64 group   | `ubuntu-24.04-arm` | ARM64        |
| Windows x64 group   | `windows-2025`     | x64          |
| Windows ARM64 group | `windows-11-arm`   | ARM64        |
| `macos-15-xlarge`   | `macos-15`         | ARM64        |

Job names may still show the upstream matrix label. Check the runner setup
log for the assigned image. The Windows ARM64 nextest archive job uses
`windows-2025` on forks and its shards request `windows-11-arm`.
The macOS x64 voice input job keeps its `macos-15-intel` label.

The `prepare-bazel-ci` action skips Google Cloud Storage (GCS) authentication
on forks. The Bazel wrapper requires both a bucket and credentials to configure
the GCS action cache. Repository cache steps have their own conditions.
Runner availability, job results and cache hits must be verified from each run.

Windows jobs in these workflows enable Git long paths before checkout.
For `rust-ci.yml`, the prebuilt argument comment lint job has a 90-minute
timeout on forks and keeps the 30-minute upstream timeout.

On hosted Windows runners for forks, the four Windows CI workflows use
`setup-hosted-windows-unzip` after checkout. If Git Bash lacks `unzip`,
this action adds a job-local adapter for the pinned installers' `unzip -q tmp`
calls. It uses Windows' `System32/tar.exe` to extract the verified ZIP or a
selected member. The installers retain their existing checksum checks.

### Windows Bazel license prerequisite

Windows jobs that set up native voice dependencies in `bazel.yml`,
`rust-ci.yml` and `rust-ci-full.yml` use the existing MSVC license
declaration, including jobs labeled `gnullvm`. Once the owner confirms that
the applicable Microsoft Visual Studio terms have been accepted for CI,
an authorized administrator can set the Actions repository variable
`CODEX_BAZEL_MSVC_CI_REPOSITORY` to `owner/repository@repository_id`
using the full repository name and numeric GitHub repository ID.
A transfer or rename requires renewed confirmation.

A missing or mismatched value on a fork fails the affected step before
checkout. In that case the job skips log uploads, cache saves and clean
worktree checks that depend on setup. Normal cleanup conditions still
apply after other failures. The `rust-ci.yml` path filter continues to
control whether the argument comment lint step runs.
