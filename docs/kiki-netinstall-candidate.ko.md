# KIKI OS Netinstall 1차 후보

이 후보의 GUI·TUI·CLI는 `minimal-systemd`와 `desktop-gnome`을 기존 `package-groups.json`에서 확장한다. 공식 KI2 안정 채널을 읽고, 설치 미디어에 내장한 공식 Ed25519 공개 키로 메타데이터 서명을 검증한다. 메타데이터가 가리키는 인덱스의 크기와 SHA-256을 검사한 뒤 선택한 프로필의 런타임 의존성만 내려받아 각각 크기와 SHA-256을 검사한다. 부팅 미디어가 제공하는 커널 패키지의 SHA-256과 저장소의 커널 패키지가 일치해야 한다.

## 후보 사용

- GUI는 **패키지 소스 → 공식 온라인 KI2 저장소**에서 선택한다. TUI는 **Package source → online**, CLI는 **5) Package source / trust → 2) Official online KI2 repository** 이후 **10) Start install**에서 Minimal 또는 GNOME을 고른다.
- **네트워크**에서 유선 장치와 **자동(DHCP)** 또는 **고정 IP**를 선택한다. 고정 IP에는 주소/CIDR, 게이트웨이, DNS가 필요하다. DNS 설정은 **직접 입력**을 선택한다. 여러 유선 장치가 검색되면 장치명 하나를 지정한다. 온라인 설치의 파티션 구성은 가이드 자동 구성이다.
- 다운로드는 디스크 파티션 생성 전에 진행한다. 연결·서명·무결성·커널 일치 검사에 실패하면 디스크 설치 단계로 넘어가지 않는다. 설치 계획에는 실제 저장소 채널과 SHA-256을 기록하고, ISO에 내장된 기존 오프라인 설치는 로컬 미디어 모드로 실행한다.
- 표준 ISO 조립에서 `--netinstall-public-key`로 기능을 명시적으로 활성화한다. 키의 DER SHA-256은 프로젝트가 공개한 공식 지문과 일치해야 한다. 후보 부팅 커널의 KI2는 미디어 인덱스와 실제 바이트를 고정한다.

## YAML 무인 설치의 수동 IPv4

기존 OpenStack 설치 시드에 아래 항목을 넣는다. 예시 주소는 시험망에서 할당한 값으로 교체한다.

```yaml
source: online
network:
  mode: static
  interface: eth0
  address: 192.0.2.20/24
  gateway: 192.0.2.1
  dns: [192.0.2.53]
```

PyYAML이 설치된 프로비저닝 호스트에서 `umask 077`을 적용한 후 `python3 tools/ki2cloudseed.py compile-yaml < seed.yaml > payload.json`으로 전체 시드를 변환한다. 생성한 JSON 바이트를 기존 시드 서명 절차로 서명해 config-drive에 넣는다. 대상 볼륨 ID, 빈 디스크 확인, 시드 만료 시간, 설치할 패키지 목록 검사는 그대로 적용된다.

## 저장소 검증

공개 안정 채널 `v13-lts-stable`에서 내려받은 Minimal 47개(142,848,980바이트)와 GNOME 218개(461,469,256바이트)의 SHA-256을 검증했다. 인덱스 SHA-256은 `b9bb60198bfcacb7d4510d3c7ecc86d01c74cde80efdfda920da207d19765462`이다. 저장소와 부팅 미디어의 호환성을 위해 공개 v1.3.0의 `linux-6.12.118-4.x86_64.ki2`를 사용한다.

후보 경로는 `D:\KIKI-OS-Build\windows\kiki-netinstall-candidate-20261130`이다. 안정 채널과 기존 ISO를 변경하지 않았다.

## Hyper-V 검증

- `kiki-os-v1.3-netinstall-candidate.iso`로 GUI Minimal 온라인 설치 47/47과 ISO 분리 후 설치 디스크의 콘솔 로그인 화면을 확인했다. 증거는 후보 경로의 `hyperv/09-minimal-outcome.png` 및 `hyperv/10-minimal-installed-reboot.png`이다.
- r2에서 소스 변경 후 GTK 프로필 목록을 새로 표시하도록 보완했다. 같은 VM에서 온라인 소스를 고르면 Minimal과 GNOME이 선택 가능하고 다른 프로필은 비활성화되는 것을 확인했다. 증거는 `hyperv/11-r2-online-profiles.png`이다.
- r2의 GUI에서 GNOME 온라인 설치 218/218과 ISO 분리 후 GDM 화면 진입을 확인했다. 증거는 `hyperv/16-r2-gnome-status.png`와 `hyperv/17-r2-gnome-disk-boot.png`이다.
- r2 TUI의 온라인 설치 유형 목록과 Minimal 47/47 완료를 확인했다. 증거는 `hyperv/19-r2-tui-profiles.png`와 `hyperv/22-r2-tui-install-outcome.png`이다.
- r2 CLI에서 공식 저장소 검증 성공 이후 `INSTALL /dev/sda`를 입력해야 설치를 시작하며, Minimal 47/47 설치와 소유권 DB 기록이 완료되는 것을 확인했다. 증거는 `hyperv/24-r2-cli-preflight.png`와 `hyperv/25-r2-cli-install-outcome.png`이다.
- r2 ISO `kiki-os-v1.3-netinstall-r2-candidate.iso`의 SHA-256은 `cf50a4cadeaa5d786e0d0cb4ece876f317db4e3978d63f6706e0c3607a7ca2d1`이다.
- r3는 CLI에서 온라인 소스를 표시하고 8바이트 미만의 관리자 암호를 디스크 변경 전에 차단한다. r3 ISO 부팅 후 두 동작을 확인했으며 시험 VHDX의 크기와 마지막 쓰기 시각은 같았다. 증거는 `hyperv/27-r3-cli-online-source.png`와 `hyperv/28-r3-cli-password-guard.png`이다. 전체 설치 인수는 r1/r2에서 수행했다.
- 최종 후보 ISO `kiki-os-v1.3-netinstall-r3-candidate.iso`의 SHA-256은 `f5d0d7b01ed810367eefa3945513c3aa8ec6a912c266560473e0aa47f4184530`이다. 이 시험 ISO는 네트워크 없는 경우를 위해 기존 Minimal 오프라인 페이로드를 함께 담고 있다.
- CLI 시험에서 계정 생성 중 메일함 파일 경고가 나왔다. 관리자 계정 생성과 암호 설정, 설치 완료는 이어서 성공했다. 시험에 사용한 전용 VM과 VHDX만 정리했다.

## 최종 r3 재시험

아래 VM 증거는 평가 작업본에서 조립한 r3 ISO를 대상으로 한다. `stage3`에는 온라인 설치 변경을 반영하고 기존 설치기 동작과 무관한 평가 작업본 변경은 제외했다. `stage3`에서 새 ISO를 조립하면 그 SHA-256으로 인수 시험을 다시 수행한다.

최종 후보의 SHA-256을 다시 계산한 뒤 D 드라이브의 새 Hyper-V VM과 빈 32GiB 전용 디스크에서 실행했다. GUI GNOME 온라인 설치 218/218을 확인했고, ISO를 분리한 뒤 GDM에서 시험 계정으로 로그인해 GNOME과 KIKI 운영 화면을 열었다. 설치된 `InstallPlan`의 공식 저장소 주소와 인덱스 SHA-256도 검증했다. 증거는 후보 경로의 `r3-retest/05-gnome-install-check.png`, `r3-retest/07-gnome-desktop-login.png`, `r3-retest/09-gnome-wayland-index.png`이다. 마지막 화면의 `loginctl … self`는 세션을 찾지 못했으므로 Wayland 유형 판정에는 사용하지 않았다.

같은 VM에서 TUI로 온라인 Minimal 47/47을 설치했다. ISO 미연결 상태로 재부팅하고 시험 계정으로 로그인한 뒤 설치된 `InstallPlan`의 공식 저장소 주소를 읽었다. 증거는 `r3-retest/13-tui-minimal-complete.png`와 `r3-retest/15-tui-minimal-login-source.png`이다.

CLI에서도 온라인 Minimal 47/47을 완료했다. 패키지를 검증한 후 `INSTALL /dev/sda`를 요구했으며, 확인을 입력한 뒤 설치와 패키지 소유권 DB 기록이 완료됐다. 계정 생성 중 메일함 경고가 재현됐고 암호 설정은 성공했다. 증거는 `r3-retest/17-cli-minimal-confirmation.png`와 `r3-retest/18-cli-minimal-complete.png`이다.

CLI 설치 디스크도 ISO 분리 후 콘솔 로그인 화면으로 부팅했다. 증거는 `r3-retest/19-cli-minimal-disk-boot.png`이다. KI2·미디어·무인 설치 회귀 17건과 Go TUI 테스트가 통과했다. 공식 v1.3.0 Minimal·GNOME 오프라인 ISO의 SHA-256을 기존 목록과 대조했고, 빌드 서버와 안정 저장소에는 변경을 적용하지 않았다. 시험 전용 VM·VHDX와 임시 자격 증명을 제거하고 후보 ISO 및 화면 증거를 보존했다.
