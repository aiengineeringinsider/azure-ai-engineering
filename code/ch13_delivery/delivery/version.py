"""Section 13.5: image versions that cannot lie.

A tag is a name; a digest is the content. Builds get an immutable, traceable tag
(<semver>-<git sha>), releases deploy by digest, and the same digest moves from test to
production, so what was evaluated is exactly what runs."""
import re
import subprocess

SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def image_tag(version: str, git_sha: str) -> str:
    if not SEMVER.match(version):
        raise ValueError(f"not a semantic version: {version}")
    if not re.fullmatch(r"[0-9a-f]{7,40}", git_sha):
        raise ValueError("git sha must be hex")
    return f"{version}-{git_sha[:7]}"


def revision_suffix(tag: str) -> str:
    """Container Apps revision suffixes allow lower-case letters, digits, and hyphens."""
    return re.sub(r"[^a-z0-9-]", "-", tag.lower())[:40].strip("-")


def by_digest(login_server: str, repository: str, digest: str) -> str:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("digest must be sha256:<64 hex>")
    return f"{login_server}/{repository}@{digest}"


def resolve_digest(registry: str, repository: str, tag: str) -> str:
    """Digest of a pushed tag (az acr repository show)."""
    out = subprocess.run(["az", "acr", "repository", "show", "-n", registry, "--image", f"{repository}:{tag}",
                          "--query", "digest", "-o", "tsv"], check=True, capture_output=True, text=True)
    return out.stdout.strip()


def bump(version: str, change: str) -> str:
    major, minor, patch = map(int, SEMVER.match(version).groups())
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[change]


if __name__ == "__main__":
    import sys

    cmd, *args = sys.argv[1:]
    print({"tag": lambda: image_tag(*args), "suffix": lambda: revision_suffix(*args),
           "bump": lambda: bump(*args)}[cmd]())
