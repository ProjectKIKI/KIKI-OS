# KIKI OS 네트워크 설정 도구

Minimal과 서버의 기본 네트워크 관리는 `systemd-networkd`와
`systemd-resolved`가 담당한다. `kiki-netconfig`는 설치 후에도 DHCP와 고정 IP 설정을
변경할 수 있다. GNOME에서는 NetworkManager가 연결을 관리한다.

## 포함 프로필

`kiki-netconfig`는 다음 프로필에 기본 포함된다.

- `minimal-systemd`
- `node-network-tools`
- `world`
- `kiki-kube-bootstrap`
- `kiki-kube-control`
- `kiki-kube-compute`
- `kiki-kube-bootstrap-containerd`
- `kiki-kube-control-containerd`
- `kiki-kube-compute-containerd`

패키지 레시피는 `distro/recipes/core.toml`의 `kiki-netconfig` 항목이며, 실제
소스는 `distro/sources/kiki-netconfig/usr/bin/kiki-netconfig`다.

## 기본 DHCP

기본 유선 인터페이스 매칭은 `en* eth*`다.

```bash
sudo kiki-netconfig dhcp --apply
```

위 명령은 `/etc/systemd/network/20-kiki.network`를 다음 의미로 렌더링한다.

- `Name=en* eth*`
- `DHCP=ipv4`
- `IPv6AcceptRA=yes`
- `RequiredForOnline=routable`

설치 대상 루트 파일시스템에 미리 기록할 때는 다음처럼 쓴다.

```bash
sudo kiki-netconfig --root /mnt/target dhcp
```

`--root`가 `/`가 아니면 `--apply`를 붙여도 실제 서비스 재시작은 하지 않는다.

## 고정 IPv4

정적 주소는 주소/프리픽스만 필수이고, 게이트웨이/DNS/NTP는 선택이다.

```bash
sudo kiki-netconfig static \
  --match eth0 \
  --address 192.168.122.50/24 \
  --gateway 192.168.122.1 \
  --dns 1.1.1.1,8.8.8.8 \
  --ntp time.cloudflare.com \
  --apply
```

DNS 값을 `systemd-resolved` drop-in으로도 기록하려면 다음 옵션을 추가한다.

```bash
sudo kiki-netconfig static \
  --address 10.10.10.20/24 \
  --gateway 10.10.10.1 \
  --dns 10.10.10.53 \
  --write-resolved-dropin \
  --apply
```

정적 IPv4 기본값은 `IPv6AcceptRA=no`다. IPv6 RA를 함께 받고 싶으면
`--ipv6-ra`를 사용한다.

## 자동 설정 끄기

무인 설치, 오프라인 실험, 혹은 수동 `ip` 설정 테스트가 필요하면 networkd
자동 구성을 끌 수 있다.

```bash
sudo kiki-netconfig off --match eth0 --apply
```

이 명령은 `DHCP=no`, `LinkLocalAddressing=no`, `IPv6AcceptRA=no`를 기록한다.

## 점검

현재 렌더링된 설정만 확인한다.

```bash
kiki-netconfig show
```

실행 중인 OS에서는 `networkctl`과 `resolvectl` 상태까지 함께 확인할 수 있다.

```bash
kiki-netconfig status
```

설정을 파일에 쓰기 전에 미리 볼 때는 `--dry-run`을 쓴다.

```bash
kiki-netconfig static \
  --address 192.168.10.20/24 \
  --gateway 192.168.10.1 \
  --dns 192.168.10.1 \
  --dry-run
```

## 2단계 검증

`kiki-netconfig`는 2단계 네트워크 사용자 공간 검증 대상에 포함된다.

```bash
python tools/ki2stage2.py verify-network-userspace --strict-production
python tools/test_kiki_netconfig.py
```

ISO를 만들기 전에 위 검증을 통과하면 다음을 확인한 것이다.

- 패키지 레시피가 존재한다.
- `.ki2` 패키지 안에 `/usr/bin/kiki-netconfig`가 포함된다.
- DHCP/고정/비활성 렌더링 규칙이 깨지지 않는다.
## v1.3 GNOME 및 Minimal 후보 빌드

`kiki-netconfig`는 실행 중인 백엔드를 확인합니다. GNOME에서는 `kiki-netconfig status`와 `kiki-netconfig wifi`로 상태를 보고 GNOME 설정에서 연결을 바꿉니다. Minimal과 서버에서는 `systemd-networkd` 프로필을 관리합니다. GNOME 후보가 포함하는 무선 펌웨어 범위는 Intel AX200입니다.

`tools/ki2network_candidate.py`는 공식 v1.3.0 설치 ISO와 별도 신뢰 공개 키의 SHA-256을 고정합니다. 서명 인덱스와 원래 KI2를 검증한 후 `stage3` 커밋에서 필요한 패키지를 별도 경로에 재빌드합니다. GNOME은 `distro/recipe-variants/v13-gnome`의 6.12 커널 레시피를 쓰고, Minimal은 서명된 기본 커널을 재사용합니다.

빌드 서버에서 Python 3.9 이상과 TOML 모듈, GCC, 커널 빌드 도구, OpenSSL, xorriso 및 인스톨러 조립 도구를 사용합니다. `--work-dir`는 공간이 충분한 Linux 파일시스템 아래의 새 경로로 지정합니다. `--baseline-key`에는 `kiki-os-release-ed25519.pub.pem`을 사용합니다.

```sh
python3 -B tools/ki2network_candidate.py gnome \
  --baseline-iso "$input/kiki-os-1.3.0-gnome.iso" \
  --baseline-key "$input/kiki-os-release-ed25519.pub.pem" \
  --work-dir "$candidate/gnome" --source-cache "$candidate/upstream" \
  --toolchain-id rocky9-gcc11 --jobs 4
```

Minimal은 `gnome` 인수와 ISO 경로를 `minimal`로 바꿔 실행합니다. 각 결과의 `verification.json`에 소스 커밋과 ISO SHA-256, 서명 검증 패키지 수를 기록합니다. 후보마다 검증용 키가 새로 생성되므로 이전 시험 ISO와 바이트 단위 SHA는 달라집니다.

## Kubernetes 설치 프로필의 유선 bond 설계

현재 GTK와 TUI는 단일 인터페이스 또는 이름 패턴으로 DHCP, 고정 IP, 오프라인을 설정한다. Kubernetes bootstrap, control, compute 프로필에서는 기존 단일 NIC 선택을 유지하고, 첫 bond 지원 범위를 systemd-networkd의 active-backup으로 둔다. 802.3ad는 스위치 LACP 구성이 필요한 별도 모드로 다룬다.

- 설치 화면에서 bond 이름(기본값 bond0), 서로 다른 유선 NIC 두 개 이상, DHCP 또는 고정 IP를 선택한다. 중복 장치, 존재하지 않는 장치, 이름 충돌, 오프라인과 bond의 동시 선택은 설치 전 검사에서 거부한다. 링크가 내려간 대기 포트도 선택할 수 있다.
- GTK 요청과 TUI 설치 계획에 bond 이름, 모드, 멤버 이름 및 MAC 주소를 전달한다. 공통 설치 백엔드에서 검증한 뒤 대상 루트에 .netdev, 멤버별 .network, bond용 .network를 생성한다. 멤버는 MAC 기준으로 먼저 매칭하고, IP·기본 경로·DNS는 bond에 설정한다.
- 대상 커널에서 bonding 드라이버를 확인한다. 모듈이면 대상 시스템에 포함해 부팅 시 로드한다. 설치 도중 원격 저장소 접속에 bond가 필요하다면 라이브 설치 환경에서도 드라이버와 활성화 경로가 필요하다.
- 첫 부팅에서 bond 주소와 경로가 준비된 뒤 Kubernetes 초기화 또는 가입을 시작한다. 다중 NIC 환경의 kubelet node-ip, bootstrap API advertiseAddress, CNI의 노드 간 인터페이스가 bond를 사용하도록 구성한다. 클러스터의 controlPlaneEndpoint에는 별도의 VIP 또는 로드밸런서 주소도 지정할 수 있게 한다.
- Hyper-V에서 NIC 두 개씩 연결한 bootstrap·compute VM을 ISO로 새로 설치한다. 재부팅 후 bond 주소 및 기본 경로를 확인하고, 실제 가입과 Ready=True를 검증한다. 활성 NIC를 끊은 뒤 같은 노드 주소와 UID로 API 연결이 복구되고, 재실행 시 가입이 생략되는지 확인한다. Pod 간 통신과 CoreDNS도 확인한다.
