"""Stage checksum-verified alternatives to two unreliable Linux archive hosts."""

import hashlib
import os
import shlex
import subprocess
from pathlib import Path

# Use the original filenames and hashes so Bazel independently verifies each
# file against its own repository rule. A new dependency pin takes precedence.
ARCHIVES = {
    # hermetic-llvm d27493f, runtimes/musl/extension/musl.bzl
    "musl-1.2.6.tar.gz": (
        "d585fd3b613c66151fc3249e8ed44f77020cb5e6c1e635a616d3f9f82460512a",
        ("https://sources.buildroot.net/musl", "https://distfiles.macports.org/musl"),
    ),
    # Bazel Central Registry, modules/libcap/2.27.bcr.1/source.json
    "libcap-2.27.tar.gz": (
        "260b549c154b07c3cdc16b9ccc93c04633c39f4fb6a4a3b8d1fa5b8a9c3f5fe8",
        (
            "https://cdn.kernel.org/pub/linux/libs/security/linux-privs/libcap2",
            "https://mirrors.mit.edu/kernel/linux/libs/security/linux-privs/libcap2",
        ),
    ),
}


def prefetch(distdir: Path) -> None:
    for name, (sha256, mirrors) in ARCHIVES.items():
        for mirror in mirrors:
            url = f"{mirror}/{name}"
            result = subprocess.run(
                [
                    "curl",
                    "--disable",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "--location",
                    "--proto",
                    "=https",
                    "--connect-timeout",
                    "5",
                    "--max-time",
                    "15",
                    "--max-filesize",
                    "2097152",
                    url,
                ],
                stdout=subprocess.PIPE,
                check=False,
            )
            if result.returncode:
                continue
            if hashlib.sha256(result.stdout).hexdigest() != sha256:
                print(f"::warning::Ignoring SHA-256 mismatch for {url}")
                continue
            (distdir / name).write_bytes(result.stdout)
            print(f"Verified {url}")
            break
        else:
            print(
                f"::warning::No verified mirror for {name}. Using normal Bazel fetch."
            )


def main() -> None:
    distdir = Path(os.environ["RUNNER_TEMP"]) / "linux-bazel-dist"
    distdir.mkdir()
    prefetch(distdir)

    # Apply to query and build invocations without editing the checkout.
    rc = distdir / "distdir.bazelrc"
    rc.write_text(f"common --distdir={shlex.quote(str(distdir))}\n", encoding="utf-8")
    previous = os.environ.get("BAZELRC")
    with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as env:
        print(f"BAZELRC={previous + ',' if previous else ''}{rc}", file=env)


if __name__ == "__main__":
    main()
