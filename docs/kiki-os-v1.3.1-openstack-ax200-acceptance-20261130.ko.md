# KIKI OS v1.3.1 OpenStack 및 AX200 인수 기록

## AX200 펌웨어와 드라이버

GNOME 후보 ISO `eb0d6c5b487a9619a850d9c2f9bde40398ccc3828d51e4b56b9007222da04652`에서 재추출한 서명 저장소를 검증했다. 설치 프로필에 `NetworkManager`, `wpa-supplicant`, `wireless-regdb`, `firmware-intel-ax200`가 포함된다. 커널 `6.12.119-kiki-vm-uio-landlock-wifi`는 `cfg80211`과 `mac80211`을 내장하고 `iwlwifi`와 `iwlmvm`을 모듈로 제공한다. `modules.alias`에서 PCI `8086:2723`이 `iwlwifi`에 연결된다.

`iwlwifi.ko`가 선언한 `iwlwifi-cc-a0-77.ucode` 파일이 `firmware-intel-ax200` KI2에 들어 있다. 펌웨어 SHA-256은 `1866a58a1daee56b120362122d5f7548b443b53d33f2558a7e4407d58fd27dab`이다. 재배포 라이선스, `regulatory.db`와 `regulatory.db.p7s`, `wpa_supplicant` 서비스 및 D-Bus 구성이 포함된다.

물리 시험 환경에서 확인된 무선 장치는 AX210이다. AX200 인수 범위는 펌웨어와 드라이버의 패키지 구성 검증까지이며, 실장치 펌웨어 로드·검색·WPA 인증·재연결 항목은 미시험으로 기록한다.

## OpenStack 무인 설치 사전 검증

GNOME 최종 ISO의 무인 설치 시드 공개 키와 도우미, KI2 서명 인덱스, 설치 카탈로그를 대조했다. 기존 initramfs에는 Cinder 디스크의 파티션 서명을 검사할 `blkid` 실행 파일이 없었다. 설치기가 빈 디스크를 확인할 수 있도록 서명된 `util-linux`에서 해당 실행 파일을 포함시키는 소스 변경을 적용했다. `blkid` 회귀 및 기존 무인 설치·보고서 테스트 13건이 통과했다.

OpenStack 시험에는 `blkid`만 추가하고 UEFI·BIOS 카탈로그를 재생성한 별도 ISO를 사용한다. 원본 ISO, 서명된 저장소 메타데이터·인덱스, 설치기 실행 파일과 시드 신뢰 키를 보존했다. 시험용 설치 선택은 GNOME과 `security-audit`의 의존 패키지 226개 및 주요 파일 35개를 포함한다.

원본 ISO의 입력 기준은 Gitea `stage3`의 `86dd392dfd50b0638170d7a0841bddb67074d6d6`이며, 실제 소스는 동결한 `modified-candidate` 아카이브로 기록됐다. OpenStack 보완 ISO는 그 산출물에 `blkid`를 추가한 시험용 파생본이다. 이 변경을 반영한 커밋으로 정식 ISO를 다시 조립할 경우 새 커밋·SHA-256을 기록하고 해당 바이트의 인수 시험을 갱신한다.

- 후보 파일 `kiki-os-1.3.1-gnome-openstack-candidate.iso`
- 후보 SHA-256 `53a5fcdf47d475492d157261ac4ff50710ed6645ab039acbc583ff2773ddebcd`
- 시험 프로젝트 `custom-lab-user-7`
- 빌드 서버 후보 경로 `/build-kikios/kiki-build/candidates/v131-offline-fix-20261130/openstack-stage4`

## OpenStack 실행 기록

첫 작업 `f2323a89458b4822a57fb6372616430c`은 ISO 수신·Glance 등록 단계에서 `terminated`로 종료됐다. VM과 볼륨은 생성되지 않았다. 중단 지점을 더 세분할 로그는 확보하지 못했다.

재시도 `080b4b99096443f4ae6b92845e299b85`에서는 전송 단위를 48 MiB로 줄이고 동일한 SHA-256과 1,241,503,744바이트의 ISO를 사용했다. 검증기가 전체 ISO를 수신했고, Glance 이미지 `8660be97-a76f-4257-9745-ea1833ed3e32` 등록 이후 전용 설치 VM `f61c81b5-6b98-421f-82eb-b1341f9eb97a`와 대상 볼륨 `835111f9-60e3-470d-82fe-c8a404ddd548`이 생성됐다. 자동 검증기는 설치 완료 신호를 검증한 뒤 디스크 스냅샷 및 부팅 VM 전환을 시작했다.

### 최종 결과

2026-11-30 07:10 KST에 자동 검증이 `passed`로 종료됐다. 부팅 VM `b48e0cf5-d94c-472d-8779-5cb32580ff35`에서 첫 디스크 부팅 및 재부팅 후 각각 SSH 키 로그인이 성공했다. 검증기는 무인 설치 완료 신호의 SSH 호스트 키와 대조하고 동일 VM의 다른 부팅 ID 두 개를 확인했다.

| 검증 항목 | 첫 부팅 | 재부팅 후 |
| --- | --- | --- |
| 부팅 ID | `a37ba5b7-d325-4426-b85f-3c7c27367edd` | `243388b0-bd1f-4308-9ad7-4770e88e1d8d` |
| 설치 패키지 SHA-256 일치 | 226개 | 226개 |
| 주요 파일 SHA-256 일치 | 35개 | 35개 |
| OpenSCAP 규칙 | 9/9 통과 | 9/9 통과 |

두 부팅에서 실행 중인 `6.12.119-kiki-vm-uio-landlock-wifi`의 설정을 읽었다. OpenSCAP의 passwd·shadow 권한, UID 0 계정 유일성, SSH root 로그인·빈 암호 제한, 하드링크·심볼릭 링크 보호, 시간 동기화, 방화벽 검사가 각각 통과했다. 별도 보고서 검증기로 ISO·VM·설치 카탈로그 식별자, 패키지·파일 수, 정책 해시와 결과를 대조했다.

- 검증 API 보고서 `report-public.json` (빌드 서버 후보 경로 상대)
- 보고서 SHA-256 `5b1ebb49719aa331d365690efbbdd3bef4ad9fe43a4bbae8d7dbefd3e1bf3daa`
- 기존 VM·볼륨·ISO 보존. 정식 서명과 안정 채널 공개 보류.
