<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="apps/web/public/branding/lockups/atlas-impact-lockup-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="apps/web/public/branding/lockups/atlas-impact-lockup-light.svg">
    <img alt="Atlas Impact" src="apps/web/public/branding/lockups/atlas-impact-lockup-light.svg" width="480">
  </picture>
</h1>

**Understand what keeps your services running.**

Atlas Impact is a self-hosted operational knowledge platform for homelab
operators and small IT teams. It connects the things you run to the
capabilities they provide and the work those capabilities make possible.
Use it to prepare for maintenance, explain an unfamiliar environment, and
find the gaps in what your team knows.

Start with one question. If the reverse proxy is unavailable, how can people
reach the photo library? Record the proxy, the photo service and the machines
that provide them. Describe whether there is an alternate provider and what
losing the dependency would change. Atlas shows the recorded path and explains
the consequences it can derive. Unknowns stay visible.

<p align="center">
  <a href="docs/screenshots.md#knowledge-graph">
    <img src="docs/assets/screenshots/02-knowledge-graph.png"
         alt="Knowledge Graph connecting Business Functions, Services such as DNS, and their supporting Assets"
         width="800">
  </a>
</p>

- **Build a useful inventory.** Document Assets, Networks and Interfaces. Link
  them to Services such as DNS and to Business Functions such as preserving
  family photos. Start manually or review read-only Proxmox discovery proposals.
- **Understand dependencies.** Explore relationships in the Knowledge Graph,
  inspect network and hosting structure in Infrastructure Topology, and preview
  the hypothetical loss of one Asset or Service using the rules you recorded.
- **Improve the model over time.** Use Knowledge Gaps to find incomplete
  documentation and Reconciliation to review discoveries before accepting
  changes. Review history to see where accepted knowledge came from.
- **Operate it yourself.** Use local accounts, scoped permissions, optional
  authenticator MFA and passphrase-encrypted backup and restore. Guided setup
  helps you build a first Site, with or without discovery.

Atlas uses recorded, accepted knowledge. Availability previews are hypothetical,
and monitoring and recovery verification remain separate operational tasks.

## Impact Analysis and Showcase

| [Impact Analysis](docs/screenshots.md#impact-analysis) | [Showcase](docs/screenshots.md#showcase) |
| --- | --- |
| <img src="docs/assets/screenshots/03-impact-analysis.png" alt="Availability preview marking one AdGuard Home instance unavailable while the DNS Service remains unaffected" width="400"> | <img src="docs/assets/screenshots/05-showcase.png" alt="Exported homelab topology poster showing network devices, hosts and grouped applications" width="400"> |
| Preview how losing one provider would affect Services according to the dependencies you recorded. | Export a shareable topology poster showing how your infrastructure and workloads fit together. |

Explore the [full screenshot gallery](docs/screenshots.md).

## Install Atlas

**0.9.0 beta** is Atlas Impact’s first public beta, with release tag `v0.9.0`.
The [release notes](docs/releases/0.9.0-beta.md) cover compatibility and release
qualification. Once the release appears on GitHub, verify and extract the
package for your installation method, then run the corresponding command below.
Source development has its own [setup guide](docs/development/from-source.md).

| Installation | Command | Guide |
| --- | --- | --- |
| Docker Compose on Linux | `python3 infra/install/compose.py` | [Docker prerequisites and setup](docs/deployment/installation.md#docker-compose) |
| Native on Debian/Ubuntu with systemd | `sudo python3 infra/install/native.py` | [Native prerequisites and setup](docs/deployment/installation.md#nativesystemd) |

PostgreSQL 17 is the minimum. Docker Compose includes it. Both installers
print an Atlas address and a one-time setup code for creating the first
administrator or restoring an existing backup. Start with [official releases](https://github.com/benchristian88/atlas/releases)
and [verify the package](docs/deployment/releases.md#assets-and-validation)
before extraction.

## Documentation

- [Documentation index](docs/README.md) for users, administrators and developers.
- [Model your first homelab](docs/user/operational-model.md) with worked DNS,
  reverse proxy and photo-management examples.
- [Installation and secure first run](docs/deployment/installation.md) and
  [guided setup](docs/user/guided-setup.md).
- [Upgrades](docs/deployment/upgrades.md) and
  [encrypted backup and restore](docs/deployment/backup-restore.md).
- [Administration](docs/admin/administration.md) and
  [implemented architecture](docs/architecture/architecture-v0.md).

## Licence, security and support

Atlas Impact is licensed **AGPL-3.0-only**. Third-party components retain their
own licences. See [LICENSE](LICENSE), [third-party notices](THIRD-PARTY-NOTICES.md)
and [commercial licensing](COMMERCIAL-LICENSING.md).

For help or feedback, see [Support](SUPPORT.md). Report vulnerabilities using the
[security policy](SECURITY.md). Discuss external code contributions with the
maintainer before submission. See [Contributing](CONTRIBUTING.md).
