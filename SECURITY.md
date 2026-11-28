# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's
[private vulnerability reporting](https://github.com/pburkhalter/phonon-wyoming-tts/security/advisories/new) of
this repository, not in a public issue. Include the image version or digest, what you observed and how to
reproduce it. You should get an answer within a week.

A vulnerability in the server code itself belongs upstream at
[gradium-ai/xn-ptts](https://github.com/gradium-ai/xn-ptts); a report here is still welcome, and a fixed upstream
commit goes into a new image.

## Supported versions

Only the latest release gets fixes.

## Network exposure: no authentication

Neither of the two ports has authentication:

- **Wyoming (10200)**: anyone who can reach the port can make the server speak any text and keep it busy. Publish
  it only on a trusted LAN address (`192.168.1.10:10200:10200`, not `0.0.0.0`), never to the internet, and
  ideally firewall it to the Home Assistant host.
- **HTTP (10201)**: the same. Keep it on `127.0.0.1` or an internal container network, and put an authenticating
  proxy or gateway in front if other clients need it.

One generation runs at a time, so a flood of requests delays Home Assistant's answers (Wyoming waits) rather
than overloading the machine; an input is at most 4096 characters.

## What the image does to limit damage

- Runs as uid/gid 568, not root; works with a read-only root file system, all capabilities dropped and
  `no-new-privileges` (as in the README's compose example); writes only to `/tmp`.
- Offline at runtime: `HF_HUB_OFFLINE=1` and a local model and voice catalog, so it needs no outbound network.
- Mount the model and voices read-only.
- Build inputs are pinned: the upstream source by commit and archive sha256, both base images by digest, Rust
  crates by `Cargo.lock` (`--locked`), Debian packages through a fixed snapshot.debian.org state, every GitHub
  Action by commit SHA. Release images are signed keyless with cosign and carry provenance and an SBOM.

## Scope

In scope: the Dockerfile, the image layout and defaults, the tests and the CI and release workflows of this
repository. Out of scope: the Phonon models and voices, Home Assistant, and deployments that publish the ports
beyond a trusted network.
