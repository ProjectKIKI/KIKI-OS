# KIKI OS v1.3 LTS

[한국어 / Bilingual README](README.md) · **English** · [Screenshots](#screenshots)

KIKI OS is a Linux distribution for servers and GNOME desktops. It uses its own KI2 package format and signed repositories. The project aims to take a new VM or bare-metal machine from first boot to a configured Kubernetes node.

**Stable series** v1.3 LTS · **Maintenance branch** `v1.x` · **Support** November 25, 2026 through November 25, 2028

[Release news](NEWS.md) · [Version policy](VERSIONS.md) · [Release plan](RELEASE_PLAN.md) · [Architecture](ARCHITECTURE.md) · [Roadmap](https://www.dustbox.kr/kiki-os/#roadmap)

## Screenshots

| GNOME Wayland · KIKI Operations Console | Minimal installer · Base packages installed |
| --- | --- |
| [![KIKI Operations Console on GNOME Wayland](docs/images/v13/desktop.png)](docs/images/v13/desktop.png) | [![Minimal installer](docs/images/v13/minimal.png)](docs/images/v13/minimal.png) |

## Choose an image

The current stable installation images are **v1.3.0**. Download the image for your task and check its SHA-256 checksum and Ed25519 signature using the [release files and instructions](https://github.com/ProjectKIKI/KIKI-OS/releases/tag/v1.3.0) before booting.

| Image | Use it for |
| --- | --- |
| [GNOME ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-gnome.iso) | Install a desktop with GDM and a GNOME Wayland session. |
| [Minimal ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-minimal.iso) | Install a small server and manage it over SSH with a key. |
| [Offline update ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-update.iso) | Update an existing installation or recover its EFI boot files. |

The [v1.3.1 installer candidate](https://github.com/ProjectKIKI/KIKI-OS/releases/tag/v1.3.1-installer-416e632) is a separate preview. It installs Minimal offline and downloads GNOME packages from the official KI2 repository. See the [Netinstall test notes](docs/kiki-netinstall-candidate.ko.md) for details.

[Project website](https://www.dustbox.kr/kiki-os/) · [Download guide](https://www.dustbox.kr/kiki-os/#download) · [User manual](deploy/kikios-site/manual/index.html) · [KIKI Build console](https://cloud-7-3b778824-09936d.lab.terminal-lab.kr/) (sign-in required)

## Installation

1. Boot the ISO on your target machine. On a Generation 2 Hyper-V test VM, disable Secure Boot before starting the VM. The images support BIOS/MBR and UEFI boot and do not yet carry Secure Boot signatures.
2. Select the target disk and review the partition layout. Automatic partitioning creates an EFI system partition, swap and a root filesystem. **Confirming a whole-disk installation erases that disk.**
3. Choose DHCP or a static IPv4 address. Set up the administrator account and select a profile and packages.
4. Review the YAML installation plan. After installation, eject the ISO and reboot.

The GTK 4 installer runs under Cage on Wayland. If it fails to start, the installer tries the full-screen TUI and then the Stage 1 CLI. You can also select a frontend in GRUB. In the TUI, use the arrow keys or `j` and `k` to move, Enter to select and `:` to enter profile or package commands.

All three frontends and unattended installation share the [InstallPlan contract](distro/specs/kiki-install-plan-v1.yaml). The installer writes the plan to `/run/kiki/install-plan.yaml` and preserves it at `/var/lib/ki2/install-plan.yaml` on the installed system. Passwords are supplied at runtime and excluded from the plan.

<details>
<summary>Partitioning, package selection and system defaults</summary>

- Choose the minimal package set, a Kubernetes role, all packages on the ISO or individual packages from the index. The UI distinguishes package records from unique names.
- The TUI disk menu can launch `cfdisk` or `fdisk` and reuse detected EFI, root and swap partitions. The installer rejects a partition path where a whole disk is required. The `cfdisk` convenience package uses `util-linux` and `ncurses`.
- Filesystem labels are `KIKI_ROOT`, `KIKI_EFI` and `KIKI_SWAP`. UEFI installations include the fallback loader `BOOTX64.EFI`.
- The server defaults use `systemd-networkd` with DHCP on `en*` and `eth*` interfaces, plus `systemd-resolved`. The installer sets up sudo access, locks direct root login and enables core systemd units.
- Console defaults include ANSI colors, `less -R` and systemd color output with URL hyperlinks disabled.

</details>

### Hyper-V graphics

Run this command only for the intended, powered-off test VM.

```powershell
Set-VMFirmware -VMName "test-kiki-os" -EnableSecureBoot Off
```

The graphical installer uses DRM/KMS through `hyperv_drm`. When building a kernel, enable `CONFIG_DRM_HYPERV=y` and `CONFIG_DRM_FBDEV_EMULATION=y` and leave `CONFIG_FB_HYPERV` unset. If `hyperv_fb` claims the same synthetic display, Cage may report `Found 0 GPUs`.

## How KIKI OS works

![KIKI OS wordmark](assets/brand/kikios-kiki-wordmark-v1.png)

The build pipeline turns recipes and profiles into `.ki2` packages, a signed repository, a root filesystem and bootable media. KI2 manages the base OS. The project plans to isolate optional apps and operations tools using Podman and OCI containers. CRI-O is reserved for Kubernetes.

| Component | Responsibility |
| --- | --- |
| Recipes and profiles | Select packages, dependencies and settings for each image. |
| Installer | Collect disk, network, repository trust, runtime and AI settings in one plan. |
| Go TUI preview | Render the plan before installation and test the frontend contract. |
| Runtime | Start systemd as PID 1 and provide D-Bus, logind, networking, SSH and sudo. |
| KIKI agent (planned) | Apply the node profile at first boot, join the cluster and report node health. |

### Node profiles

The intended Kubernetes workflow starts with DHCP or static IPv4, applies the selected packages and units, starts CRI-O or containerd with CNI and kubelet, then uses bootstrap settings or a join token to register the node. Automated lifecycle management, heartbeats and broader physical hardware validation remain development goals.

| Profile | Status | Purpose |
| --- | --- | --- |
| `minimal-systemd` | Default | Minimal systemd server |
| `server-core` | Stage 3 draft | General server with firewall, time synchronization and networking tools |
| `kiki-kube-bootstrap` / `kiki-kube-bootstrap-containerd` | Stage 2 validation | Prepare the first control plane for `kubeadm init` |
| `kiki-kube-control` / `kiki-kube-control-containerd` | Stage 2 validation | Prepare additional control plane nodes |
| `kiki-kube-compute` / `kiki-kube-compute-containerd` | Stage 2 validation | Prepare worker nodes |
| `edge-node` | Planned | Small VMs and remote sites |
| `gpu-node` | Planned | GPU runtimes and device plugins |
| `storage-node` | Planned | Storage workloads and node-local data |

## Build service

KIKI OS 1.x is maintained on [Gitea](https://git.vlab.dustbox.kr/dustbox/kiki-os/src/branch/v1.x) and [GitHub](https://github.com/ProjectKIKI/KIKI-OS/tree/v1.x). The [hosted build console](https://cloud-7-3b778824-09936d.lab.terminal-lab.kr/login) requires an administrator-issued account and appropriate permissions. Operators can sync sources, build packages and kernels, manage versioned ISOs and inspect job logs.

The dedicated Rocky Linux 9 builder runs rootless Podman. Default package and kernel jobs fetch the Gitea `v1.x` branch over HTTPS, pin the commit and run its recipes, settings, patches and tools in a per-job directory. Retries keep the original commit. Builds and checksum checks are separate from installation, boot, desktop login and release approval.

**KIKI Build 1.0.0**, released November 1, 2026, supports one x86_64 Linux builder. It includes package registration, metadata and group editing, signed artifacts, update and security checks, VM validation, and local language model assistance for log analysis and draft recipes.

The [source manifest](distro/manifests/kiki-build-1.0.0/sources.json) links 231 packages to source, recipe and package hashes. Run `python3 tools/ki2sources.py` to check it. Add `--objects SOURCE_OBJECTS` to verify archived objects.

[Operations guide](docs/kiki-build-v1.ko.md) · [Git synchronization](docs/kiki-build-web-git-sync.ko.md) · [Build release validation](docs/kiki-build-v1-ga-validation-20261101.ko.md) · [Native GNOME build order and SDK](tools/gnome_native/README.ko.md)

## Developer quick start

Development uses Windows with WSL and a dedicated Linux builder. Native package builds are preferred. Run these examples from the repository root in a development environment. Most linked guides are in Korean.

### Inspect a build

```bash
python3 tools/kiki_console.py status
python3 tools/kiki_console.py doctor
python3 tools/kiki_console.py plan
python3 tools/kiki_console.py build --dry-run
python3 tools/kiki_console.py pipeline-plan smoke
python3 tools/kiki_console.py jobs
python3 tools/kiki_console.py build-web --jobs 8
```

The local console at `http://127.0.0.1:8090/jobs` provides plan previews, a sequential queue, live logs, cancellation of queued jobs and reruns. See [build automation](docs/kiki-os-build-automation.ko.md).

<details>
<summary>Validate profiles, inspect plans and assemble a root filesystem</summary>

```bash
python tools/ki2build.py validate --profile distro/profiles/world.toml --max-packages 72
python tools/ki2build.py validate --profile distro/profiles/minimal-systemd.toml --max-packages 64
```

```bash
python tools/ki2build.py plan --profile distro/profiles/minimal-systemd.toml
python tools/ki2build.py plan --profile distro/profiles/kiki-kube-compute.yaml
python tools/ki2build.py plan --profile distro/profiles/kiki-kube-compute-containerd.yaml
```

Rebuild selected packages and assemble the Stage 1 root filesystem.

```bash
python tools/ki2build.py build --profile distro/profiles/kiki-kube-compute-containerd.yaml --only runc containerd cni-plugins cri-tools kubelet kubectl kubeadm
```

```bash
python tools/ki2build.py rootfs --profile distro/profiles/bootstrap-stage1.toml --rootfs-dir dist/rootfs/bootstrap-stage1
```

</details>

<details>
<summary>Run the Stage 2 test pipeline and local web builder</summary>

These historical test commands use a disposable HMAC key. Use a fresh test directory for generated keys. Official stable metadata uses Ed25519.

```bash
python tools/ki2build.py repo-index
python tools/ki2repo.py keygen --output build/ki2/keys/stage2-v2-repo.hmac
python tools/ki2repo.py generate --channel stage2-v2 --sign-key build/ki2/keys/stage2-v2-repo.hmac
python tools/ki2repo.py verify --key build/ki2/keys/stage2-v2-repo.hmac
python tools/ki2stage2.py verify-kubernetes --require-signed-metadata
python tools/ki2stage2.py verify-binary-smoke
python tools/ki2stage2.py verify-package-manager
python tools/ki2stage2.py verify-installed-rootfs --root /mnt/target --runtime containerd
```

```bash
python tools/ki2ci.py run smoke
python tools/ki2ci.py run stage2
python tools/ki2ci.py serve --host 127.0.0.1 --port 8090
```

The Stage 2 pipeline runs Go and Python tests, checks CRI-O and containerd plans, validates installer and kubeadm contracts, parses templates, checks installed root filesystems and verifies signed metadata. It does not build an ISO. Binary smoke tests and root filesystem checks require Linux or WSL.

Run the containerized console locally with Podman.

```bash
podman build -f deploy/container/Containerfile -t kiki-buildd:rocky9 .
podman run --rm -it -p 127.0.0.1:8090:8090 -v "$PWD:/work" -e KIKI_JOBS="$(nproc)" kiki-buildd:rocky9
```

</details>

<details>
<summary>Build an installer ISO and test repositories</summary>

```bash
python3 tools/ki2bootiso.py \
  --profile server-core \
  --mode installer
```

By default, the output filename includes the repository channel, date and Git revision count. To test HTTP access, start the server in one terminal and run the client commands on a disposable system. Replace `SERVER` with the server address.

```bash
python tools/ki2build.py repo-index
python -m http.server 8080 --directory dist/ki2
ki2ctl repo set http://SERVER:8080
ki2ctl update
ki2ctl search curl
ki2ctl install curl --dry-run
```

Test a local or offline mirror.

```bash
ki2ctl repo set /run/install-media/kiki
ki2ctl update
ki2ctl --repo file:///srv/kiki-mirror info systemd
ki2ctl repo remove
```

</details>

<details>
<summary>Preview and validate the Go TUI installation plan</summary>

```bash
go test ./cmd/kiki-installer-tui
go run ./cmd/kiki-installer-tui --render
go run ./cmd/kiki-installer-tui --profile kiki-kube-compute --render
go run ./cmd/kiki-installer-tui --write --plan ./install-plan.yaml
python tools/ki2stage2.py verify-install-plan --plan ./install-plan.yaml --runtime cri-o --role compute
```

</details>

## Tools

| Path | Purpose |
| --- | --- |
| `tools/kiki_console.py` | Inspect, validate and build images interactively |
| `tools/ki2build.py` | Plan dependencies, build KI2 packages and assemble root filesystems |
| `tools/ki2repo.py` | Generate repository indexes, metadata and channel files |
| `tools/ki2ci.py` | Run pipelines and the web console |
| `tools/ki2iso.py` | Package a root filesystem and repository into a payload ISO |
| `tools/ki2bootiso.py` | Build BIOS and UEFI boot media |
| `tools/ki2publish.py` | Copy artifacts into a static distribution tree |
| `cmd/kiki-installer-tui` and `cmd/kiki-installer-gtk` | Present the shared installation plan in Go and GTK 4 |
| `cmd/kiki-ai-console` | Provide a Korean-language AI console on `tty1` with command confirmation and a separate recovery shell on `tty2` |

## Project milestones

- **Stage 1** established bootable installation media and a minimal systemd OS.
- **Stage 2** added package installation and updates, unattended installation and offline server deployment.
- **Stage 3** focused on independent builds and cluster automation. The September 29, 2026 baseline used `distro/build-plans/stage3-server-core.yaml` for signed server builds. The [Podman r21 candidate](docs/kiki-podman-r21-release.ko.md) contained 119 signed packages and had a separate validation track.
- **R1** marks the public release of v1.3 LTS. The stable series includes GNOME, Minimal and offline update images. See [validation notes and screenshots](NEWS.md) for subsequent candidate testing.

To check the historical Stage 3 build plan, follow the [Rocky Linux 9 and WSL2 setup guide](docs/kiki-stage3-local-builder.ko.md) and run the following command.

```bash
bash distro/builders/stage3-local-build.sh check
```

## Documentation

- **Operations** · [Operator guide](docs/kiki-os-guide.ko.md) · [Management console](docs/kiki-management-console.ko.md) · [AI console](docs/kiki-ai-console.ko.md) · [Networking](docs/kiki-network-config.ko.md) · [Package repositories](docs/kiki-repository-setup.ko.md)
- **Installation** · [Installer design](docs/kiki-installer.ko.md) · [CLI, TUI and GTK frontends](docs/kiki-installer-frontends.ko.md) · [InstallPlan schema](distro/specs/kiki-install-plan-v1.yaml)
- **Build system** · [Distribution builder](distro/README.md) · [Design review](distro/BUILD-SYSTEM-REVIEW.md) · [Container builder](deploy/container/README.md)
- **KI2 specifications** · [Package](distro/specs/ki2-package-v1.yaml) · [Recipe](distro/specs/ki2-recipe-v1.yaml) · [Profile](distro/specs/ki2-profile-v1.yaml)
- **History** · [Stage definitions](docs/kiki-os-stages.ko.md) · [Stage 1](docs/kiki-stage1-v1-final.ko.md) · [Stage 2](docs/kiki-stage2-v2-progress.ko.md) · [Stage 2 notes](docs/kiki-stage2-plan.ko.md) · [Stage 3 plan](docs/kiki-stage3-v3-plan.ko.md) · [Stage 3 draft](docs/kiki-stage3-v3-draft.ko.md) · [Website content](docs/kiki-homepage-content.ko.md)

<details>
<summary>Legacy BOS and CPM experiments</summary>

The early Go tools remain available for compatibility testing. `bosctl` manages local BOS package data and indexes, `cpmctl` manages container package data and `bosbuild` creates `.bos` archives from `manifest.yaml`, `rootfs/` and `scripts/`. Current distribution packaging uses KI2.

```bash
go mod tidy
go build -o bosctl ./cmd/bosctl
go build -o cpmctl ./cmd/cpmctl
go build -o bosbuild ./cmd/bosbuild
go test ./cmd/... ./internal/...
```

</details>

**Creator** · 최국현 <tang@dustbox.kr>

**Acknowledgments** · 안현, 장경빈
