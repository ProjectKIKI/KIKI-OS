# KIKI OS v1.3 LTS

[한국어](#한국어) · [English](#english) · [스크린샷 / Screenshots](#screenshots)

KIKI OS는 서버와 GNOME 데스크톱을 위한 리눅스 배포판입니다. KI2 패키지와 서명된 저장소를 사용합니다.

KIKI OS is a Linux distribution for servers and GNOME desktops. It uses KI2 packages and signed repositories.

**안정 계열 / Stable series** v1.3 LTS · **지원 기간 / Support** 2026-11-25 – 2028-11-25 · **Branch** `v1.x`

[GNOME ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-gnome.iso) · [Minimal ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-minimal.iso) · [업데이트 / Offline update](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-update.iso) · [검증 파일 / Verification files](https://github.com/ProjectKIKI/KIKI-OS/releases/tag/v1.3.0)

## Screenshots

| GNOME Wayland · KIKI 운영 콘솔 / Operations Console | Minimal · 기본 패키지 설치 완료 / Base packages installed |
| --- | --- |
| [![KIKI 운영 콘솔 / Operations Console](docs/images/v13/desktop.png)](docs/images/v13/desktop.png) | [![Minimal 인스톨러 / Minimal installer](docs/images/v13/minimal.png)](docs/images/v13/minimal.png) |

<!-- Add verified captures with bilingual captions here. -->

## 한국어

[English ↓](#english) · [스크린샷 ↑](#screenshots)

![KIKI · 키키 로고](assets/brand/kikios-kiki-wordmark-v1.png)

[업데이트 뉴스](NEWS.md) · [버전 정책](VERSIONS.md) · [릴리즈 계획](RELEASE_PLAN.md) · [아키텍처](ARCHITECTURE.md)

**2026.12.18**　Minimal·GNOME 설치와 KI2 58 업데이트, Hyper-V 체크포인트 복구를 검증했습니다. 오프라인 부팅 문제를 보완 중이며 새 ISO는 공개 전입니다. [검증 결과와 스크린샷](NEWS.md)

### 다운로드와 지원

기본 설치 매체는 **v1.3.0**이며 [v1.3.1 인스톨러](https://github.com/ProjectKIKI/KIKI-OS/releases/tag/v1.3.1-installer-416e632)는 별도 공개했습니다. 안정 채널은 2026년 11월 25일부터
2028년 11월 25일까지 24개월간 지원합니다.

- [공식 홈페이지](https://www.dustbox.kr/kiki-os/)
- [Stage 1~3 → R1 웹 로드맵](https://www.dustbox.kr/kiki-os/#roadmap)
- [공식 다운로드 안내](https://www.dustbox.kr/kiki-os/#download) · [GitHub 릴리즈 및 검증 파일](https://github.com/ProjectKIKI/KIKI-OS/releases/tag/v1.3.0)
- [Netinstall 평가 후보 사용 방법과 재시험 기록](docs/kiki-netinstall-candidate.ko.md)
- [GNOME 설치 ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-gnome.iso) · [Minimal 설치 ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-minimal.iso) · [오프라인 업데이트 ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-update.iso)
- [KIKI Build 웹 콘솔](https://cloud-7-3b778824-09936d.lab.terminal-lab.kr/) · 로그인 필요

Stage 1~3은 개발 이력이며 웹 로드맵의 R1은 v1.3 LTS 정식 공개 시점입니다.
[Gitea `v1.x`](https://git.vlab.dustbox.kr/dustbox/kiki-os/src/branch/v1.x)와 [GitHub `v1.x`](https://github.com/ProjectKIKI/KIKI-OS/tree/v1.x)에서 1.x를 관리합니다.

**첫 부팅부터 쿠버네티스 노드까지.**

KIKI OS는 새 VM 또는 베어메탈 머신을 쿠버네티스 노드로 바꾸기 위한 자동화
OS입니다. ISO 또는 디스크 이미지로 부팅하면 네트워크 준비, 노드 프로필 적용, CRI-O 또는 containerd 기반 kubelet 구성, 클러스터 조인, 상태 보고까지 이어지는 흐름을 목표로 합니다.

현재 저장소는 KIKI OS의 빌드 시스템, `.ki2` 패키지 형식, 서명 저장소, 루트
파일시스템 조립, BIOS/UEFI 설치 미디어, CLI/TUI/GUI 인스톨러와 빌드 웹 콘솔을 함께 다룹니다.

### 빌드 서비스

로그인 후 패키지·커널 빌드, 릴리즈별 패키지·ISO 생성 및 버전 관리,
Gitea 소스 동기화와 빌드 진행·로그 조회를 이용할 수 있습니다.
빌드 작업과 계정 관리는 관리자가 발급한 계정과 해당 권한이 필요합니다.

- [빌드 서비스 운영 안내](docs/kiki-build-v1.ko.md)
- [Git 소스 동기화와 빌드 방법](docs/kiki-build-web-git-sync.ko.md)

**제작자**
최국현<tang@dustbox.kr>

**지원자(Thanks for)**
안현, 장경빈

### KIKI Build 1.0.0 (2026-11-01)

빌드 도구의 정식 버전입니다. 패키지 등록·메타정보 편집·그룹 관리, 서명 산출물,
업데이트·보안 검사, VM 검증과 Local LLM 로그 분석·레시피 초안을 제공합니다.
지원 범위는 x86_64 단일 Linux 빌더이며 KIKI OS 전체의 범용 하드웨어 GA 선언과 구분합니다.

- [운영 안내](docs/kiki-build-v1.ko.md)
- [정식 릴리즈 검증](docs/kiki-build-v1-ga-validation-20261101.ko.md)
- [릴리즈 전체 소스 명세](distro/manifests/kiki-build-1.0.0/sources.json): 231개 패키지의 소스·레시피·패키지 SHA 연결
- `python3 tools/ki2sources.py`: 명세 검사. 보관 객체까지 검사하려면 `--objects SOURCE_OBJECTS`를 추가합니다.

소스와 Build 릴리즈 안내는 공개 GitHub·Gitea 저장소에서 제공합니다. 빌드 웹 콘솔은 로그인이 필요합니다. Native GNOME의 빌드 순서와
보존 SDK 요구사항은 [native 빌드 안내](tools/gnome_native/README.ko.md)를 따릅니다.

### 개발 이력 · Stage 3 초기 기준선 (2026-09-29)

Stage 1에서 부팅·설치 기준선을, Stage 2에서 패키지 관리자와 Kubernetes 노드 준비 기준선을 잡았습니다.
2026년 9월의 Stage 3 초기 기준선은 `distro/build-plans/stage3-server-core.yaml`을 통해
일반 서버 빌드의 Ed25519 서명과 루트 파일시스템을 다뤘습니다.
Podman r21은 119개 서명 KI2가 포함된 별도 시험용 ISO 후보이며, KIKI VM에서의
설치·부팅·컨테이너·Quadlet 검증 전이다. [r21 상태와 해시](docs/kiki-podman-r21-release.ko.md)를 확인한다.

로컬 Rocky 9/WSL2 빌드 서버 준비와 자동화는
[Stage3 로컬 빌드 서버 가이드](docs/kiki-stage3-local-builder.ko.md)를 따른다.
빠른 계획 확인:

```bash
bash distro/builders/stage3-local-build.sh check
```

### 개발 환경 및 진행 상황

[사용 매뉴얼](deploy/kikios-site/manual/index.html) · [빌드 콘솔 로그인](https://cloud-7-3b778824-09936d.lab.terminal-lab.kr/login)

#### 빌드 서버와 Git 연동 (2026-10-27)

별도 Rocky Linux 9 빌드 서버의 rootless Podman 환경에서 패키지·커널 빌드와
릴리즈별 ISO 보관을 운영합니다. Git 전송은 Gitea `v1.x`의 HTTPS만 사용합니다.
기본 패키지·커널 빌드는 실행 직전에 최신 커밋을 가져와 고정하고, 해당 커밋의
명세·설정·패치·빌드 도구를 작업별 경로에서 실행합니다. 재시도는 실제 사용한
커밋을 유지합니다. [Git 빌드 사용 방법](docs/kiki-build-web-git-sync.ko.md)을 확인하세요.

기존 설치기·원본 패키지·고정 릴리즈·ISO는 별도로 보존합니다. 빌드 성공과
SHA 검사가 실제 VM 설치·커널 부팅·GNOME 로그인 검증을 대신하지 않으며,
완료한 산출물을 자동으로 운영 릴리즈에 승격하지 않습니다.

개발 PC의 Windows/WSL과 별도 Linux 빌드 서버를 함께 사용합니다. 최대한 크로스 컴파일을 배제하고 네이티브 패키지를 지향하면서 패키지와 운영체제를 구성하고 있습니다. 현재 진행 상황은 다음과 같습니다.

- [x] 기본 부팅 경로
- [x] systemd로 PID 1을 넘기는 단순 init 경로
- [X] systemd-initramfs 구현
- [X] 원격 패키지 저장소 HTTP/HTTPS 구현
- [X] GNOME·GDM·Wayland 데스크톱 및 KIKI 운영 콘솔
- [X] 로컬·원격 AI 콘솔 후보 검증
- [ ] Minimal 오프라인 대기 정책 보완 및 KI2 장애 복구 검증


### 저장소

- 개발자 Gitea: <https://git.vlab.dustbox.kr/dustbox/kiki-os>
- 개발자 GitHub: <https://github.com/ProjectKIKI/KIKI-OS>

### 구현 기반과 개발 방향

v1.3 LTS는 GNOME·Minimal 설치 ISO, 오프라인 업데이트 ISO와 서명된 KI2 안정 채널을 제공합니다.
쿠버네티스 노드 수명주기 자동화는 계속 개발하고 있으며, 클러스터 초기화·조인과
실장비 호환성은 다음 검증 범위입니다.

- 1단계 설치기가 있습니다.
- `.ki2 패키지 -> 저장소 -> 루트 파일시스템 -> 부팅 미디어` 파이프라인이 있습니다.
- `minimal-systemd` 프로필로 systemd 기반 최소 서버 이미지를 구성합니다.
- 쿠버네티스 역할 프로필은 `kiki-kube-bootstrap`, `kiki-kube-control`, `kiki-kube-compute`로 모델링 중입니다.
- 코어 OS는 `ki2`로 유지하고, 사용자 확장 앱과 운영 도구는 2단계 이후
  Podman/OCI 모델로 분리합니다. CRI-O는 쿠버네티스 전용 런타임으로 둡니다.
- 기본 네트워크는 DHCP 기반 `systemd-networkd`와 `systemd-resolved`이며, 설치 시 고정 IPv4도 선택할 수 있습니다.
- 기본 실험 계정은 `kiki / kiki`이며 root 직접 로그인은 잠급니다.
- `sudo`, `systemctl`, `dbus`, `systemd-logind`를 일반 운영 기본 기능으로 맞추고 있습니다.
- 콘솔 기본값은 ANSI 색상, `less -R`, systemd 색상 활성화, systemd URL 하이퍼링크 비활성화를 적용합니다.
- 1단계부터 Go 기반 `kiki-installer-tui` 미리보기를 포함해 설치 계획서 TUI를 테스트합니다.

### 첫 부팅 흐름

1. **부팅 이미지**: ISO 또는 디스크 이미지로 VM/베어메탈을 부팅합니다.
2. **네트워크 준비**: DHCP 또는 고정 IPv4로 기본 네트워크를 확보합니다.
3. **프로필 적용**: OS 패키지, systemd 유닛, 런타임 설정을 재현 가능하게 적용합니다.
4. **런타임 시작**: CRI-O/containerd, CNI, systemd, kubelet 구성을 정리하고 서비스를 올립니다.
5. **클러스터 조인**: 부트스트랩 설정과 조인 토큰을 사용해 쿠버네티스 컨트롤 플레인에 등록합니다.
6. **상태 보고**: `kiki-agent`가 노드 상태와 하트비트를 보고합니다.

### 구조

| 영역 | 역할 |
| --- | --- |
| 레시피 + 프로필 | `.ki2` 패키지와 OS 이미지를 재현 가능하게 만듭니다. |
| VM / 베어메탈 | 같은 부팅 미디어를 여러 환경에서 테스트하고 설치합니다. |
| TUI 설치기 | 디스크 파티셔닝, 패키지 선택, 사용자 생성, 네트워크 기본값을 적용합니다. |
| CLI/TUI/GTK 설치 화면 | 지역화, 디스크, 네트워크, 소스 신뢰, 프로필, 런타임과 AI 설정을 하나의 InstallPlan으로 작성하고 GTK에서 설치 진행·완료 확인·재부팅까지 처리합니다. |
| systemd 기반 런타임 | `dbus`, `logind`, `networkd`, `resolved`, `sshd`, `sudo`를 운영 기본값으로 구성합니다. |
| Go TUI 미리보기 | 선언형 설치 계획서를 상태판 형태로 렌더링하고 2단계 설치기 전환을 검증합니다. |
| KIKI 에이전트 | 첫 부팅 자동화, 노드 프로필 적용, 클러스터 조인, 상태 보고를 담당할 예정입니다. |

### 노드 프로필

| 프로필 | 상태 | 설명 |
| --- | --- | --- |
| `minimal-systemd` | 기본 | 최소 systemd 서버 OS를 만들기 위한 기본 프로필입니다. |
| `server-core` | 3단계 초안 | 쿠버네티스 없이 일반 서버 OS 기능, 방화벽, 시간 동기화, 네트워크 도구를 제공하는 프로필입니다. |
| `kiki-kube-bootstrap` | 2단계 검증 | 첫 쿠버네티스 컨트롤 플레인을 kubeadm init 대상으로 준비하는 프로필입니다. |
| `kiki-kube-bootstrap-containerd` | 2단계 검증 | 첫 컨트롤 플레인을 containerd 런타임으로 준비하는 프로필입니다. |
| `kiki-kube-control` | 2단계 검증 | 부트스트랩 이후 추가 컨트롤 플레인 노드를 준비하는 프로필입니다. |
| `kiki-kube-control-containerd` | 2단계 검증 | 추가 컨트롤 플레인을 containerd 런타임으로 준비하는 프로필입니다. |
| `kiki-kube-compute` | 2단계 검증 | 쿠버네티스 컴퓨트 노드 부트스트랩을 위한 프로필입니다. |
| `kiki-kube-compute-containerd` | 2단계 검증 | 쿠버네티스 컴퓨트 노드를 containerd 런타임으로 준비하는 프로필입니다. |
| `edge-node` | 예정 | 작은 VM과 원격 지점을 위한 경량 노드 프로필입니다. |
| `gpu-node` | 예정 | GPU 런타임과 장치 플러그인 구성을 포함하는 계산 노드 프로필입니다. |
| `storage-node` | 예정 | 스토리지 워크로드와 노드 로컬 데이터 구성을 위한 프로필입니다. |

### 주요 도구

- `tools/kiki_console.py`: ISO 사전 상태·검증·빌드를 통합한 대화형 관리 콘솔
- `cmd/kiki-ai-console`: 설치 후 `tty1`에서 명령 확인을 거치는 한국어 AI 관리 콘솔 (`tty2`는 독립 복구 셸)
- `tools/ki2build.py`: `.ki2` 패키지 빌드, 의존성 계획, 루트 파일시스템 조립
- `tools/ki2repo.py`: HTTP 패키지 저장소 인덱스, 메타데이터, 채널 파일 생성
- `tools/ki2ci.py`: 명령줄 파이프라인과 빌드 웹 콘솔
- [빌드 웹 Git 소스 동기화](docs/kiki-build-web-git-sync.ko.md): Gitea 브랜치 가져오기·커밋 고정·작업별 패키지 빌드
- `tools/ki2iso.py`: 루트 파일시스템과 패키지 저장소를 담는 페이로드 ISO 생성
- `tools/ki2bootiso.py`: BIOS/UEFI 부팅 ISO, 1단계 TUI 설치 ISO 생성
- `tools/ki2publish.py`: 패키지, 저장소, ISO, 디스크 이미지를 정적 배포 트리로 복사
- `cmd/kiki-installer-tui`: Go 기반 선언형 설치 계획서 TUI
- `cmd/kiki-installer-gtk`: 같은 InstallPlan 생성기를 호출하는 GTK 4 설치 GUI
- `bosctl`, `cpmctl`, `bosbuild`: 초기 BOS/CPM 실험용 Go 도구

### 주요 문서

- [KIKI OS 운영자 가이드](docs/kiki-os-guide.ko.md)
- [KIKI OS 개발 단계 정의](docs/kiki-os-stages.ko.md)
- [KIKI OS 1단계 V1 최종 문서](docs/kiki-stage1-v1-final.ko.md)
- [KIKI OS 2단계 V2 완료 문서](docs/kiki-stage2-v2-progress.ko.md)
- [KIKI OS 3단계 V3 전환 계획](docs/kiki-stage3-v3-plan.ko.md)
- [KIKI OS 3단계 V3 초안](docs/kiki-stage3-v3-draft.ko.md)
- [KIKI OS 관리 콘솔](docs/kiki-management-console.ko.md)
- [KIKI OS 인스톨러 구성 및 동작](docs/kiki-installer.ko.md)
- [KIKI OS CLI/TUI/GTK 설치 프런트엔드](docs/kiki-installer-frontends.ko.md)
- [KIKI OS 온디바이스 AI 관리 콘솔](docs/kiki-ai-console.ko.md)
- [KIKI OS 홈페이지 콘텐츠 기준](docs/kiki-homepage-content.ko.md)
- [KIKI OS 네트워크 설정 도구](docs/kiki-network-config.ko.md)
- [KIKI 패키지 저장소 구성 가이드](docs/kiki-repository-setup.ko.md)
- [KIKI OS 2단계 상세 작업 메모](docs/kiki-stage2-plan.ko.md)

### 빠른 시작

ISO 사전 관리 콘솔:

```bash
python3 tools/kiki_console.py status
python3 tools/kiki_console.py doctor
python3 tools/kiki_console.py plan
python3 tools/kiki_console.py build --dry-run
python3 tools/kiki_console.py pipeline-plan smoke
python3 tools/kiki_console.py jobs
python3 tools/kiki_console.py build-web --jobs 8
```

웹 빌드 콘솔은 `http://127.0.0.1:8090/jobs`에서 실행 계획 미리보기, 순차 대기열,
실시간 진행·로그, 대기 작업 취소와 전체 재실행을 제공한다.
[빌드 실행·기록·CLI 사용법](docs/kiki-os-build-automation.ko.md)을 참고한다.

프로필 검증:

```bash
python tools/ki2build.py validate --profile distro/profiles/world.toml --max-packages 72
python tools/ki2build.py validate --profile distro/profiles/minimal-systemd.toml --max-packages 64
```

빌드 계획 확인:

```bash
python tools/ki2build.py plan --profile distro/profiles/minimal-systemd.toml
python tools/ki2build.py plan --profile distro/profiles/kiki-kube-compute.yaml
python tools/ki2build.py plan --profile distro/profiles/kiki-kube-compute-containerd.yaml
```

선택 패키지만 다시 빌드:

```bash
python tools/ki2build.py build --profile distro/profiles/kiki-kube-compute-containerd.yaml --only runc containerd cni-plugins cri-tools kubelet kubectl kubeadm
```

루트 파일시스템 조립:

```bash
python tools/ki2build.py rootfs --profile distro/profiles/bootstrap-stage1.toml --rootfs-dir dist/rootfs/bootstrap-stage1
```

패키지 저장소 인덱스 생성:

```bash
python tools/ki2build.py repo-index
python tools/ki2repo.py keygen --output build/ki2/keys/stage2-v2-repo.hmac --force
python tools/ki2repo.py generate --channel stage2-v2 --sign-key build/ki2/keys/stage2-v2-repo.hmac
python tools/ki2repo.py verify --key build/ki2/keys/stage2-v2-repo.hmac
python tools/ki2stage2.py verify-kubernetes --require-signed-metadata
python tools/ki2stage2.py verify-binary-smoke
python tools/ki2stage2.py verify-package-manager
python tools/ki2stage2.py verify-installed-rootfs --root /mnt/target --runtime containerd
```

빌드 웹 콘솔:

```bash
python tools/ki2ci.py run smoke
python tools/ki2ci.py run stage2
python tools/ki2ci.py serve --host 127.0.0.1 --port 8090
```

`stage2` 파이프라인은 ISO를 만들지 않고 Go/Python 테스트, CRI-O/containerd
쿠버네티스 프로필 계획, Go TUI 계획서 작성과 계약 검증, kubeadm init/join 계약이 포함된
2단계 쿠버네티스 준비도, 런타임/쿠버네티스 바이너리 스모크, kubeadm 템플릿
파싱, CRI-O/containerd 설치 루트 파일시스템 검증, 서명된 저장소 메타데이터 생성과 검증을
묶어 확인한다. 바이너리 스모크와 루트 파일시스템 검증은 Linux/WSL 빌더에서 실행해야 한다.

컨테이너 기반 빌드 콘솔:

```bash
podman build -f deploy/container/Containerfile -t kiki-buildd:rocky9 .
podman run --rm -it -p 8090:8090 -v "$PWD:/work" -e KIKI_JOBS="$(nproc)" kiki-buildd:rocky9
```

Stage 3 GUI/TUI/CLI 설치 ISO 생성:

```bash
python3 tools/ki2bootiso.py \
  --profile server-core \
  --mode installer
```

`--output`을 지정하지 않으면 ISO 파일명은 저장소 채널, 날짜, Git 리비전 수를
포함한다. Stage 3 설치 ISO의 기본 부팅 순서는 GTK GUI → 전체 화면 TUI →
Stage-1 CLI다. GUI 또는 TUI가 시작되지 않으면 다음 단계로 자동 전환하며,
GRUB에서 원하는 프런트엔드를 직접 선택할 수도 있다.

HTTP 패키지 저장소 테스트:

```bash
python tools/ki2build.py repo-index
python -m http.server 8080 --directory dist/ki2
ki2ctl repo set http://SERVER:8080
ki2ctl update
ki2ctl search curl
ki2ctl install curl --dry-run
```

오프라인/로컬 미러 테스트:

```bash
ki2ctl repo set /run/install-media/kiki
ki2ctl update
ki2ctl --repo file:///srv/kiki-mirror info systemd
ki2ctl repo remove
```

Go TUI:

```bash
go test ./cmd/kiki-installer-tui
go run ./cmd/kiki-installer-tui --render
go run ./cmd/kiki-installer-tui --profile kiki-kube-compute --render
go run ./cmd/kiki-installer-tui --write --plan ./install-plan.yaml
python tools/ki2stage2.py verify-install-plan --plan ./install-plan.yaml --runtime cri-o --role compute
```

### 설치 프런트엔드

설치기는 GTK 4 GUI, 전체 화면 TUI, 안전 CLI와 무인 설치가 동일한
`kiki-install-plan-v1` 계약을 사용합니다. 현재 기능은 다음과 같습니다.

- `minimal-systemd` 기본 패키지 선택
- `kiki-kube-bootstrap`, `kiki-kube-control`, `kiki-kube-compute` 쿠버네티스 역할별 패키지 세트 선택
- ISO에 포함된 전체 패키지 선택
- 저장소 인덱스의 패키지 레코드 수와 고유 패키지 이름 수 구분 표시
- 저장소 인덱스에서 개별 패키지 이름 추가
- 자동 디스크 구성: ESP + swap + root
- 수동 디스크 구성: TUI의 Disk 메뉴에서 `cfdisk`/`fdisk` 실행 후
  ESP/root/swap 후보를 설치 단계 기본값으로 사용
- `cfdisk`는 별도 편의 패키지로 제공하며, 실제 바이너리는
  `util-linux`, TUI 라이브러리는 `ncurses` 패키지가 담당합니다.
- fstab 안정화: `LABEL=KIKI_ROOT`, `LABEL=KIKI_EFI`, `LABEL=KIKI_SWAP` 기반 mount/swap
- 네트워크 기본값: `systemd-networkd` DHCP, 인터페이스 일치 조건 `en* eth*`, 선택 시 고정 IPv4
- 전체 디스크 대신 파티션 경로를 대상으로 입력하는 실수 차단
- 관리자 사용자 생성, root 직접 로그인 잠금 기본값
- `sudo` 그룹 정책 생성
- 기본 systemd 유닛 활성화
- UEFI 대체 부팅 경로 `BOOTX64.EFI` 설치
- 설치 전 선언형 YAML 설치 계획서 미리보기

GTK GUI는 Cage/Wayland 키오스크로 실행되며 Xorg를 요구하지 않습니다. 전체 화면
TUI에서는 방향키 또는 j/k로 이동하고 Enter로 항목을 선택하며, `:` 키로 프로필과
패키지 그룹을 포함한 세부 설정 명령을 입력합니다. 자세한 실행 및 폴백 규칙은
[설치 프런트엔드 문서](docs/kiki-installer-frontends.ko.md)를 참고합니다.

설치 계획서는 설치 전 `/run/kiki/install-plan.yaml`에 생성되고, 패키지 설치 후
설치된 시스템의 `/var/lib/ki2/install-plan.yaml`에 보존됩니다. 비밀번호는 계획서에
저장하지 않고 런타임 입력값으로만 처리합니다.

### 개발 단계

KIKI OS는 1단계부터 3단계까지 진행합니다.

- **1단계 V1**: 부팅 가능한 설치 미디어와 최소 systemd OS를 검증한 최종 기준선입니다.
- **2단계 V2**: 운영 가능한 최소 서버 배포판, 패키지 설치/업데이트 기반, 무인 설치, 오프라인 설치를 검증한 기준선입니다.
- **3단계 V3**: 자체 빌드가 가능하고 쿠버네티스/클러스터 운영을 자동화하는 독립 배포판으로 확장합니다.

자세한 기준은 [KIKI OS 개발 단계 정의](docs/kiki-os-stages.ko.md)를 따릅니다.

### Hyper-V 참고

생성된 미디어는 BIOS/MBR과 UEFI 부팅을 지원하지만 보안 부팅 서명은 아직 없습니다.
Hyper-V 2세대 가상 머신에서 테스트할 때는 보안 부팅을 끕니다.

```powershell
Set-VMFirmware -VMName "test-kiki-os" -EnableSecureBoot Off
```

그래픽 설치기는 Xorg가 아니라 `hyperv_drm`의 DRM/KMS 장치를 직접 사용합니다.
커널은 `CONFIG_DRM_HYPERV=y`, `CONFIG_DRM_FBDEV_EMULATION=y`,
`# CONFIG_FB_HYPERV is not set` 조합이어야 합니다. `hyperv_fb`와
`hyperv_drm`을 동시에 활성화하면 같은 합성 비디오 장치를 선점해 Cage가
`Found 0 GPUs`로 실패할 수 있습니다.

### 문서

- [KIKI OS 운영자 가이드](docs/kiki-os-guide.ko.md)
- [KIKI OS 개발 단계 정의](docs/kiki-os-stages.ko.md)
- [KIKI OS 1단계 V1 최종 문서](docs/kiki-stage1-v1-final.ko.md)
- [KIKI OS 2단계 V2 완료 문서](docs/kiki-stage2-v2-progress.ko.md)
- [KIKI OS 3단계 V3 전환 계획](docs/kiki-stage3-v3-plan.ko.md)
- [KIKI OS 3단계 V3 초안](docs/kiki-stage3-v3-draft.ko.md)
- [KIKI OS 홈페이지 콘텐츠 기준](docs/kiki-homepage-content.ko.md)
- [KIKI OS 네트워크 설정 도구](docs/kiki-network-config.ko.md)
- [배포판 빌드 시스템 문서](distro/README.md)
- [빌드 시스템 검토](distro/BUILD-SYSTEM-REVIEW.md)
- [컨테이너 빌더 문서](deploy/container/README.md)
- [ki2 패키지 스펙](distro/specs/ki2-package-v1.yaml)
- [ki2 레시피 스펙](distro/specs/ki2-recipe-v1.yaml)
- [ki2 프로파일 스펙](distro/specs/ki2-profile-v1.yaml)
- [KIKI 설치 계획서 스펙](distro/specs/kiki-install-plan-v1.yaml)

### 기존 BOS/CPM 실험 도구

초기 Go 도구는 아직 남겨두었습니다. `bosctl`은 로컬 BOS 패키지 DB와 저장소
인덱스를 다루고, `cpmctl`은 컨테이너 패키지 DB를 다루며, `bosbuild`는
`manifest.yaml`, `rootfs/`, `scripts/`를 포함한 `.bos` 아카이브를 만듭니다.

```bash
go mod tidy
go build -o bosctl ./cmd/bosctl
go build -o cpmctl ./cmd/cpmctl
go build -o bosbuild ./cmd/bosbuild
go test ./cmd/... ./internal/...
```

앞으로의 배포판 패키징 중심 이름은 `ki2`이며, BOS/CPM은 과거 실험과 호환 검토용
코드로 취급합니다.

---

## English

[한국어 ↑](#한국어) · [Screenshots ↑](#screenshots) · [English only](README.en.md)

The project aims to take a new VM or bare-metal machine from first boot to a configured Kubernetes node.

[Release news](NEWS.md) · [Version policy](VERSIONS.md) · [Release plan](RELEASE_PLAN.md) · [Architecture](ARCHITECTURE.md) · [Roadmap](https://www.dustbox.kr/kiki-os/#roadmap)

### Choose an image

The current stable installation images are **v1.3.0**. Download the image for your task and check its SHA-256 checksum and Ed25519 signature using the [release files and instructions](https://github.com/ProjectKIKI/KIKI-OS/releases/tag/v1.3.0) before booting.

| Image | Use it for |
| --- | --- |
| [GNOME ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-gnome.iso) | Install a desktop with GDM and a GNOME Wayland session. |
| [Minimal ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-minimal.iso) | Install a small server and manage it over SSH with a key. |
| [Offline update ISO](https://github.com/ProjectKIKI/KIKI-OS/releases/download/v1.3.0/kiki-os-1.3.0-update.iso) | Update an existing installation or recover its EFI boot files. |

The [v1.3.1 installer candidate](https://github.com/ProjectKIKI/KIKI-OS/releases/tag/v1.3.1-installer-416e632) is a separate preview. It installs Minimal offline and downloads GNOME packages from the official KI2 repository. See the [Netinstall test notes](docs/kiki-netinstall-candidate.ko.md) for details.

[Project website](https://www.dustbox.kr/kiki-os/) · [Download guide](https://www.dustbox.kr/kiki-os/#download) · [User manual](deploy/kikios-site/manual/index.html) · [KIKI Build console](https://cloud-7-3b778824-09936d.lab.terminal-lab.kr/) (sign-in required)

### Installation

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

#### Hyper-V graphics

Run this command only for the intended, powered-off test VM.

```powershell
Set-VMFirmware -VMName "test-kiki-os" -EnableSecureBoot Off
```

The graphical installer uses DRM/KMS through `hyperv_drm`. When building a kernel, enable `CONFIG_DRM_HYPERV=y` and `CONFIG_DRM_FBDEV_EMULATION=y` and leave `CONFIG_FB_HYPERV` unset. If `hyperv_fb` claims the same synthetic display, Cage may report `Found 0 GPUs`.

### How KIKI OS works

The build pipeline turns recipes and profiles into `.ki2` packages, a signed repository, a root filesystem and bootable media. KI2 manages the base OS. The project plans to isolate optional apps and operations tools using Podman and OCI containers. CRI-O is reserved for Kubernetes.

| Component | Responsibility |
| --- | --- |
| Recipes and profiles | Select packages, dependencies and settings for each image. |
| Installer | Collect disk, network, repository trust, runtime and AI settings in one plan. |
| Go TUI preview | Render the plan before installation and test the frontend contract. |
| Runtime | Start systemd as PID 1 and provide D-Bus, logind, networking, SSH and sudo. |
| KIKI agent (planned) | Apply the node profile at first boot, join the cluster and report node health. |

#### Node profiles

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

### Build service

KIKI OS 1.x is maintained on [Gitea](https://git.vlab.dustbox.kr/dustbox/kiki-os/src/branch/v1.x) and [GitHub](https://github.com/ProjectKIKI/KIKI-OS/tree/v1.x). The [hosted build console](https://cloud-7-3b778824-09936d.lab.terminal-lab.kr/login) requires an administrator-issued account and appropriate permissions. Operators can sync sources, build packages and kernels, manage versioned ISOs and inspect job logs.

The dedicated Rocky Linux 9 builder runs rootless Podman. Default package and kernel jobs fetch the Gitea `v1.x` branch over HTTPS, pin the commit and run its recipes, settings, patches and tools in a per-job directory. Retries keep the original commit. Builds and checksum checks are separate from installation, boot, desktop login and release approval.

**KIKI Build 1.0.0**, released November 1, 2026, supports one x86_64 Linux builder. It includes package registration, metadata and group editing, signed artifacts, update and security checks, VM validation, and local language model assistance for log analysis and draft recipes.

The [source manifest](distro/manifests/kiki-build-1.0.0/sources.json) links 231 packages to source, recipe and package hashes. Run `python3 tools/ki2sources.py` to check it. Add `--objects SOURCE_OBJECTS` to verify archived objects.

[Operations guide](docs/kiki-build-v1.ko.md) · [Git synchronization](docs/kiki-build-web-git-sync.ko.md) · [Build release validation](docs/kiki-build-v1-ga-validation-20261101.ko.md) · [Native GNOME build order and SDK](tools/gnome_native/README.ko.md)

### Developer quick start

Development uses Windows with WSL and a dedicated Linux builder. Native package builds are preferred. Run these examples from the repository root in a development environment. Most linked guides are in Korean.

#### Inspect a build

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

### Tools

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

### Project milestones

- **Stage 1** established bootable installation media and a minimal systemd OS.
- **Stage 2** added package installation and updates, unattended installation and offline server deployment.
- **Stage 3** focused on independent builds and cluster automation. The September 29, 2026 baseline used `distro/build-plans/stage3-server-core.yaml` for signed server builds. The [Podman r21 candidate](docs/kiki-podman-r21-release.ko.md) contained 119 signed packages and had a separate validation track.
- **R1** marks the public release of v1.3 LTS. The stable series includes GNOME, Minimal and offline update images. See [validation notes and screenshots](NEWS.md) for subsequent candidate testing.

To check the historical Stage 3 build plan, follow the [Rocky Linux 9 and WSL2 setup guide](docs/kiki-stage3-local-builder.ko.md) and run the following command.

```bash
bash distro/builders/stage3-local-build.sh check
```

### Documentation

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
