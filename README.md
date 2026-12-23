# Recall Extensions

This repository hosts the official extension catalog for [Recall](https://github.com/recall-org/Recall) and the `recall-probe` binary.
The catalog preserves published download URLs and SHA-256 digests from the original Recall repository.
Business extensions live in separate repositories under `recall-org`.

## Install an extension

Use Recall to install an official extension:

```sh
recall ext install probe
recall probe
```

The probe prints `Recall extension host probe OK`.
Recall verifies archive digests during installation.
See the [Recall extension guide](https://github.com/recall-org/Recall/blob/main/docs/extensions.md) for the CLI protocol and installation options.

## Official repositories

| Extension | Repository |
| --- | --- |
| calibrate | [recall-org/recall-calibrate](https://github.com/recall-org/recall-calibrate) |
| delete | [recall-org/recall-delete](https://github.com/recall-org/recall-delete) |
| nowledge | [recall-org/recall-nowledge](https://github.com/recall-org/recall-nowledge) |
| opendal | [recall-org/recall-opendal](https://github.com/recall-org/recall-opendal) |
| powercontext | [recall-org/recall-powercontext](https://github.com/recall-org/recall-powercontext) |
| probe | [recall-org/extensions](https://github.com/recall-org/extensions) |
| publish | [recall-org/recall-publish](https://github.com/recall-org/recall-publish) |
| r2 | [recall-org/recall-r2](https://github.com/recall-org/recall-r2) |
| recap | [recall-org/recap](https://github.com/recall-org/recap) |
| reflect | [recall-org/recall-reflect](https://github.com/recall-org/recall-reflect) |
| team | [recall-org/team](https://github.com/recall-org/team) |

## Catalog publication

The stable catalog URL is `https://recall-org.github.io/extensions/catalog.json`.
The Pages deployment also provides `https://recall-org.github.io/extensions/extensions/catalog.json` as an alias.
`registry.json` lists the allowed repositories. Dispatch `catalog-sync.yml` on `main` with `extension` and `tag` inputs.

For `probe`, use `recall-probe-v<version>`.
For another extension, use `v<version>` or `recall-<extension>-v<version>`.
Catalog updates accept stable SemVer versions and require all four core platform archives, with optional support for `aarch64-unknown-linux-gnu`.
`delete` is registered with no released versions yet. Installation becomes available after its first stable extension release passes catalog sync.
The workflow calculates SHA-256 digests from the downloaded bytes and runs the Linux manifest.
It preserves the description and refuses changes to any existing version entry.
An identical version entry succeeds without a new commit.

## Build the probe

```sh
cargo build --locked -p recall-probe
cargo run --locked -p recall-probe -- --recall-extension-manifest
cargo run --locked -p recall-probe
```

The probe version remains independent of Recall core.
See [AGENTS.md](AGENTS.md) for local gates and release rules.
The release workflow builds four platform archives from a validated `recall-probe-v<version>` tag.
It publishes checksums and generated release notes without cross-repository write secrets.
