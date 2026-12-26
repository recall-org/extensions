import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.error
import urllib.request


SEMVER = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-(alpha|beta|rc)\.[1-9][0-9]*)?"
CAPABILITY_NAME = r"[a-z][a-z0-9_]{0,63}"
REQUIRED_TARGETS = (
    "aarch64-apple-darwin",
    "x86_64-apple-darwin",
    "x86_64-unknown-linux-gnu",
    "x86_64-pc-windows-msvc",
)
OPTIONAL_TARGETS = (
    "aarch64-unknown-linux-gnu",
)
ALL_TARGETS = REQUIRED_TARGETS + OPTIONAL_TARGETS
TARGETS = REQUIRED_TARGETS


def release_identity(registry, extension, tag, stable=True):
    if extension not in registry:
        raise ValueError(f"unknown extension: {extension}")
    repo = registry[extension]
    if not isinstance(repo, str) or not re.fullmatch(r"recall-org/[a-z0-9-]+", repo):
        raise ValueError(f"invalid repository for {extension}")
    prefixes = (f"recall-{extension}-v",) if extension == "probe" else ("v", f"recall-{extension}-v")
    for prefix in prefixes:
        if tag.startswith(prefix):
            version = tag[len(prefix):]
            if re.fullmatch(SEMVER, version) and (not stable or "-" not in version):
                return repo, version
    raise ValueError(f"invalid {'stable ' if stable else ''}release tag for {extension}: {tag}")


def manifest_metadata(manifest, extension, version):
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be an object")
    if manifest.get("name") != extension or manifest.get("version") != version:
        raise ValueError("manifest name or version does not match the release")
    protocol = manifest.get("protocol")
    minimum = manifest.get("min_recall")
    if type(protocol) is not int or protocol <= 0:
        raise ValueError("invalid manifest protocol")
    if not isinstance(minimum, str) or not re.fullmatch(SEMVER, minimum):
        raise ValueError("invalid manifest min_recall")
    metadata = {"protocol": protocol, "min_recall": minimum}
    if "transport_version" in manifest:
        transport = manifest["transport_version"]
        if type(transport) is not int or not 0 < transport <= 0xFFFFFFFF:
            raise ValueError("invalid manifest transport_version")
        metadata["transport_version"] = transport
    if "capabilities" in manifest:
        capabilities = manifest["capabilities"]
        if not isinstance(capabilities, dict):
            raise ValueError("invalid manifest capabilities")
        for capability, cap_version in capabilities.items():
            if (
                not isinstance(capability, str)
                or not re.fullmatch(CAPABILITY_NAME, capability)
                or type(cap_version) is not int
                or not 0 < cap_version <= 0xFFFFFFFF
            ):
                raise ValueError("invalid manifest capabilities")
        if capabilities:
            metadata["capabilities"] = dict(capabilities)
    return metadata


def asset_url(repo, extension, tag, version, target):
    suffix = "zip" if target.endswith("windows-msvc") else "tar.gz"
    return f"https://github.com/{repo}/releases/download/{tag}/recall-{extension}-v{version}-{target}.{suffix}"


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "recall-extension-catalog"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def archive_manifest(data, extension):
    binary_name = f"recall-{extension}"
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        binary = None
        for member in archive.getmembers():
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or "\\" in member.name:
                raise ValueError(f"unsafe archive path: {member.name}")
            if not (member.isfile() or member.isdir()):
                raise ValueError(f"unsafe archive member: {member.name}")
            if path == PurePosixPath(binary_name) and member.isfile():
                if binary is not None:
                    raise ValueError("duplicate extension binary")
                binary = archive.extractfile(member).read()
        if binary is None:
            raise ValueError(f"archive does not contain {binary_name}")
    with tempfile.TemporaryDirectory(prefix="recall-manifest-") as directory:
        executable = Path(directory) / binary_name
        executable.write_bytes(binary)
        executable.chmod(0o700)
        result = subprocess.run(
            [str(executable), "--recall-extension-manifest"],
            cwd=directory,
            env={"PATH": os.defpath, "HOME": directory},
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
    return json.loads(result.stdout)


def prepare_entry(registry, extension, tag):
    repo, version = release_identity(registry, extension, tag)
    targets = {}
    manifest = None
    for target in REQUIRED_TARGETS:
        url = asset_url(repo, extension, tag, version, target)
        data = download(url)
        targets[target] = {"url": url, "sha256": hashlib.sha256(data).hexdigest()}
        if target == "x86_64-unknown-linux-gnu":
            manifest = archive_manifest(data, extension)
    for target in OPTIONAL_TARGETS:
        url = asset_url(repo, extension, tag, version, target)
        try:
            data = download(url)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                error.close()
                continue
            raise
        targets[target] = {"url": url, "sha256": hashlib.sha256(data).hexdigest()}
    return {**manifest_metadata(manifest, extension, version), "targets": targets}


def validate_entry(entry, registry, extension, tag):
    repo, version = release_identity(registry, extension, tag)
    if not isinstance(entry, dict):
        raise ValueError("version entry must be an object")
    metadata = manifest_metadata({**entry, "name": extension, "version": version}, extension, version)
    if set(entry) != set(metadata) | {"targets"}:
        raise ValueError("unexpected version entry fields")
    targets = entry["targets"]
    if not isinstance(targets, dict):
        raise ValueError("version entry targets must be an object")
    target_keys = set(targets)
    if not set(REQUIRED_TARGETS).issubset(target_keys) or not target_keys.issubset(set(ALL_TARGETS)):
        raise ValueError("version entry must contain all required targets and only supported optional targets")
    for target, asset in targets.items():
        if not isinstance(asset, dict) or set(asset) != {"url", "sha256"}:
            raise ValueError(f"invalid asset for {target}")
        if asset["url"] != asset_url(repo, extension, tag, version, target):
            raise ValueError(f"unexpected asset URL for {target}")
        if not isinstance(asset["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"]):
            raise ValueError(f"invalid sha256 for {target}")
    return version


def update_catalog(catalog, registry, extension, tag, entry):
    version = validate_entry(entry, registry, extension, tag)
    if type(catalog.get("schema")) is not int or catalog["schema"] != 1:
        raise ValueError("unsupported catalog schema")
    record = catalog["extensions"][extension]
    if not isinstance(record.get("description"), str) or not record["description"].strip():
        raise ValueError(f"missing description for {extension}")
    versions = record["versions"]
    if version in versions:
        if versions[version] != entry:
            raise ValueError(f"immutable catalog entry differs: {extension} {version}")
        return False
    versions[version] = entry
    return True


def verify_probe(tag):
    _, version = release_identity({"probe": "recall-org/extensions"}, "probe", tag, stable=False)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    tagged = subprocess.check_output(["git", "rev-parse", f"refs/tags/{tag}^{{commit}}"], text=True).strip()
    if head != tagged:
        raise ValueError("HEAD does not match the release tag")
    package = tomllib.loads(Path("recall-probe/Cargo.toml").read_text())["package"]
    if package["version"] != version:
        raise ValueError("Cargo.toml version does not match the release tag")
    manifest = json.loads(subprocess.check_output(
        ["cargo", "run", "--locked", "-p", "recall-probe", "--", "--recall-extension-manifest"], text=True
    ))
    manifest_metadata(manifest, "probe", version)
    output = f"version={version}\nsha={head}\ntag={tag}\n"
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
            handle.write(output)
    print(output, end="")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("prepare", "apply"):
        sub = commands.add_parser(command)
        sub.add_argument("--extension", required=True)
        sub.add_argument("--tag", required=True)
        sub.add_argument("--entry", required=True, type=Path)
    commands.add_parser("verify-probe").add_argument("--tag", required=True)
    args = parser.parse_args()
    if args.command == "verify-probe":
        verify_probe(args.tag)
        return
    registry = json.loads(Path("registry.json").read_text())
    release_identity(registry, args.extension, args.tag)
    if args.command == "prepare":
        entry = prepare_entry(registry, args.extension, args.tag)
        args.entry.write_text(json.dumps(entry, indent=2, sort_keys=True) + "\n")
        return
    path = Path("catalog.json")
    catalog = json.loads(path.read_text())
    changed = update_catalog(catalog, registry, args.extension, args.tag, json.loads(args.entry.read_text()))
    if changed:
        path.write_text(json.dumps(catalog, indent=2, sort_keys=True) + "\n")
    print("Catalog updated" if changed else "Catalog entry is unchanged")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, tarfile.TarError) as error:
        print(f"catalog-sync: {error}", file=sys.stderr)
        sys.exit(1)
