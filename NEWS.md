# KIKI OS 업데이트 소식

## 2026년 12월 18일 · v1.3 LTS 설치와 업데이트 시험 결과

**v1.3 LTS는 2028년 11월 25일까지 지원합니다.** 이번에 시험한 KI2 58 통합 ISO는 아직 공개하지 않았습니다. 설치하려면 [현재 공개된 이미지](https://github.com/ProjectKIKI/KIKI-OS/releases/tag/v1.3.0)를 이용하세요.

![GNOME Wayland 로그인 직후 자동으로 열린 KIKI 운영 콘솔](docs/images/v13/desktop.png)

GNOME은 네트워크 연결 없이 219개 패키지를 설치했습니다. 설치 매체를 분리해 재부팅한 뒤 GDM에서 로그인하고 Wayland 세션과 KIKI 운영 콘솔, GNOME Console 실행을 확인했습니다.

![Minimal 인스톨러에서 기본 시스템 패키지 57개 설치 완료](docs/images/v13/minimal.png)

Minimal은 기본 패키지 57개를 설치하고 콘솔 로그인까지 통과했습니다. 네트워크가 끊긴 상태에서는 네트워크 대기 서비스가 실패했습니다. DHCP 연결 후 재부팅하면 실패한 서비스가 없었습니다.

### 업데이트와 복구

이전 일반 서버 설치본에서 업데이트 ISO로 ki2ctl 57 → 58, firewalld 12 → 13, kiki-minimal-security 3 → 4를 적용했습니다. SSH 호스트 키를 유지했고 방화벽 포트 차단·허용·재차단을 확인했습니다. Hyper-V 체크포인트로 복구한 뒤 패키지 DB와 SSH 호스트 키 해시도 원래 값과 일치했습니다.

다음 목표는 오프라인 부팅 보완과 KI2 자체 복구 검증입니다. 개발 이력인 Stage 3을 마치고 1.x 유지보수는 `v1.x` 브랜치에서 진행합니다.

[릴리즈 계획](RELEASE_PLAN.md) · [버전 정책](VERSIONS.md) · [아키텍처](ARCHITECTURE.md)
