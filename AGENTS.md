# Recall Extensions

This repository owns the official Recall catalog and `recall-probe`.
Business extensions have separate repositories under `recall-org`.
`registry.json` lists the approved sources for catalog updates.

## Boundaries

- Consume Recall through its CLI JSON/JSONL protocol. Do not read `recall.db` or import Recall internals.
- Keep progress and warnings on stderr. Machine output must contain only the requested data.
- Keep `--recall-extension-manifest` fields compatible with the published extension protocol.
- Keep `protocol` separate from `transport_version`. Remote providers declare a supported `transport_version`.
- Do not add code comments or documentation comments. Preserve shebangs and license headers.
- Keep `CLAUDE.md` as a symlink to this file.

## Catalog updates

Dispatch `catalog-sync.yml` on `main` with an official extension name and a stable release tag.
The workflow resolves the repository from `registry.json` and downloads the four required release archives plus the optional `aarch64-unknown-linux-gnu` archive when present.
The inspection job runs the Linux manifest with read-only repository permissions and no persisted Git credentials.
The publication job accepts only validated catalog metadata and pushes the catalog to `main`.
It then dispatches `pages.yml` because pushes with `GITHUB_TOKEN` do not start another push workflow.

Preserve descriptions and every published version entry.
An identical version entry is a no-op. A conflicting entry must fail.
Keep historical URLs and SHA-256 digests that point to `samzong/Recall` unchanged.
Do not add prerelease extension versions to the stable catalog.

## Local gates

Run these commands before a commit or push:

```sh
cargo install cargo-audit --locked --version 0.22.2
cargo audit --file Cargo.lock
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
cargo run --locked -p recall-probe -- --recall-extension-manifest
cargo run --locked -p recall-probe
python3 -m unittest discover -s scripts -p 'test_*.py'
```

Run workflow syntax validation with `actionlint` when it is available.
Use an isolated directory for archive probes. Do not run an unreleased Recall binary against the live user index.
Tests cover catalog inputs, archive paths, manifest fields, and immutable versions.
CI also runs dependency audit, formatting, Clippy, Rust tests, and the probe manifest.
Human review covers real cross-platform execution, Pages deployment, and release assets.

## Probe releases

`recall-probe/Cargo.toml` owns the probe version. The binary reads `CARGO_PKG_VERSION`.
Use `recall-probe-v<version>` tags with SemVer versions.
Prereleases use `-alpha.N`, `-beta.N`, or `-rc.N`, where `N` starts at 1.
The release workflow validates tag syntax, commit identity, package version, and manifest before its build jobs start.
It builds Linux, Intel macOS, Apple Silicon macOS, and Windows archives from the validated commit.
GitHub generates release notes. Stable probe releases update `Latest`, and prereleases stay outside `Latest`.
Never replace a published asset or move a published tag. Use a new version for changed contents.
Publishing a probe release does not update the catalog. Dispatch `catalog-sync.yml` after a stable release passes acceptance.
