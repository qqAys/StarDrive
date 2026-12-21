"""Validate a StarDrive tag and publish the two tested Linux manifests."""

import argparse
import json
import os
import re
import subprocess
import tomllib
from datetime import date
from pathlib import Path

GHCR = "ghcr.io/qqays/stardrive"
HUB = "docker.io/qqays/stardrive"
IMAGETOOLS = ("docker", "buildx", "imagetools")
CALVER = re.compile(r"[0-9]{4}\.[1-9][0-9]?\.[1-9][0-9]?(?:\.[1-9][0-9]*)?")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def version_key(version):
    if not CALVER.fullmatch(version):
        raise ValueError("Expected YYYY.M.D or YYYY.M.D.N")
    parts = tuple(map(int, version.split(".")))
    date(*parts[:3])
    return parts


def check_tag(tag, sha):
    version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    version_key(version)
    if tag != f"v{version}":
        raise ValueError("Tag does not match pyproject.toml")
    main = output("git", "rev-list", "--first-parent", "refs/remotes/origin/main")
    if (
        output("git", "rev-parse", "HEAD") != sha
        or output("git", "rev-parse", f"refs/tags/{tag}^{{commit}}") != sha
        or sha not in main.splitlines()
    ):
        raise ValueError("Tag must point to the checked-out main first-parent commit")
    sections = re.findall(
        rf"^## {re.escape(version)}[ \t]*\n(.*?)(?=^## |\Z)",
        Path("CHANGELOG.md").read_text(),
        re.M | re.S,
    )
    if len(sections) != 1 or not sections[0].strip():
        raise ValueError("Expected one nonempty version section in CHANGELOG.md")
    return version, sections[0].strip()


def confirm_remote(tag, sha):
    ref = f"refs/tags/{tag}"
    refs = output("git", "ls-remote", "--tags", "origin", ref, ref + "^{}")
    targets = {name: oid for oid, name in (line.split() for line in refs.splitlines())}
    if targets.get(ref + "^{}", targets.get(ref)) != sha:
        raise ValueError("Remote tag was deleted or moved")


def manifest(ref):
    result = subprocess.run(
        [*IMAGETOOLS, "inspect", ref, "--format", "{{json .Manifest}}"],
        text=True,
        capture_output=True,
    )
    if result.returncode:
        if result.stderr.strip().endswith(f"{ref}: not found"):
            return None
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout)


def verify_index(index, digests):
    entries = index["manifests"]
    actual = {
        (m["platform"]["os"], m["platform"]["architecture"]): m["digest"]
        for m in entries
    }
    expected = {("linux", arch): digest for arch, digest in digests.items()}
    if len(entries) != 2 or actual != expected or not DIGEST.fullmatch(index["digest"]):
        raise ValueError("Index does not match the two tested images")
    return index["digest"]


def publish_images(version, digests, receipt=None):
    if len(set(digests.values())) != 2 or not all(
        DIGEST.fullmatch(d) for d in digests.values()
    ):
        raise ValueError("Missing or invalid image digests")
    source, target = (f"{repo}:{version}" for repo in (GHCR, HUB))
    original = manifest(source)
    mirror = manifest(target)
    if receipt is not None and (not original or not mirror):
        raise ValueError("Existing GitHub Release is missing a version image")
    if mirror and not original:
        raise ValueError("Docker Hub version already exists without GHCR source")
    if not original:
        output(
            *IMAGETOOLS,
            "create",
            "--tag",
            source,
            *(f"{GHCR}@{digest}" for digest in digests.values()),
        )
        original = manifest(source)
    digest = verify_index(original, digests)
    if not mirror:
        output(
            "skopeo",
            "copy",
            "--all",
            "--preserve-digests",
            f"docker://{GHCR}@{digest}",
            f"docker://{target}",
        )
        mirror = manifest(target)
    if verify_index(mirror, digests) != digest:
        raise ValueError("Registry digests differ")
    return digest


def release_status(tag):
    pages = json.loads(
        output(
            "gh",
            "api",
            "--paginate",
            "--slurp",
            "repos/{owner}/{repo}/releases?per_page=100",
        )
    )
    current = None
    for page in pages:
        for release in page:
            name = release["tag_name"]
            if release["draft"] or release["prerelease"]:
                if name == tag:
                    raise ValueError("Tag already belongs to a draft or prerelease")
                continue
            if name == tag:
                current = release["body"] or ""
            elif name.startswith("v") and CALVER.fullmatch(name[1:]):
                if version_key(name[1:]) > version_key(tag[1:]):
                    raise ValueError("A newer release already exists")
    return current


def needs_latest(repo, version, digest):
    ref = f"{repo}:latest"
    index = manifest(ref)
    if index is None:
        return True
    if index["digest"] == digest:
        return False
    configs = json.loads(
        output(*IMAGETOOLS, "inspect", ref, "--format", "{{json .Image}}")
    )
    # Buildx returns a single configuration for older amd64-only releases.
    for config in [configs] if "config" in configs else configs.values():
        previous = config["config"]["Labels"]["org.opencontainers.image.version"]
        if version_key(previous) >= version_key(version):
            raise ValueError(f"Refusing to replace {ref} ({previous})")
    return True


def publish(tag, sha, version, notes):
    confirm_remote(tag, sha)
    current = release_status(tag)
    digests = {
        arch: os.environ[f"{arch.upper()}_DIGEST"] for arch in ("amd64", "arm64")
    }
    digest = publish_images(version, digests, current)
    pending = [repo for repo in (GHCR, HUB) if needs_latest(repo, version, digest)]
    confirm_remote(tag, sha)
    if current is None:
        body = (
            f"{notes}\n\n## 发布信息\n\n- 源码提交 `{sha}`\n"
            f"- GHCR `{GHCR}:{version}`\n- Docker Hub `{HUB}:{version}`\n"
            f"- 平台 `linux/amd64`、`linux/arm64`\n- 镜像摘要 `{digest}`\n"
        )
        output(
            "gh",
            "release",
            "create",
            tag,
            "--verify-tag",
            "--title",
            f"StarDrive {version}",
            "--notes",
            body,
        )
        current = release_status(tag)
    if not current or sha not in current or digest not in current:
        raise ValueError("Release receipt does not match the commit and index")
    for repo in pending:
        latest = f"{repo}:latest"
        output(*IMAGETOOLS, "create", "--tag", latest, f"{repo}@{digest}")
        if manifest(latest)["digest"] != digest:
            raise ValueError(f"Unexpected digest for {latest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "publish"))
    args = parser.parse_args()
    tag, sha = os.environ["GITHUB_REF_NAME"], os.environ["GITHUB_SHA"]
    version, notes = check_tag(tag, sha)
    if args.command == "check":
        confirm_remote(tag, sha)
    else:
        if (
            os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("GITHUB_EVENT_NAME") != "push"
            or os.getenv("GITHUB_REF") != f"refs/tags/{tag}"
            or os.getenv("GITHUB_REPOSITORY") != "qqAys/StarDrive"
        ):
            parser.error("Publish only from a StarDrive tag push in GitHub Actions")
        publish(tag, sha, version, notes)
