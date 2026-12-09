# KI2 그룹 패키지 안정 채널 승격 검토

2026년 12월 9일 기준. 후보 소스는 Gitea `stage3`의 `b87be8b0670a8991ec35510ecfb729eec1892f0f`다. D 드라이브의 `KIKI-OS-Build/group-rebuild-b87be8b-publication-candidate`에 빌드 로그, 후보 인덱스, 시험 결과 및 `SHA256SUMS`가 있다.

## 확인 결과

- 후보 KI2 18개 재빌드와 SHA-256 재대조를 완료했다.
- 일반 후보 인덱스 93개 중 77개는 공개 안정 인덱스와 패키지 이름 및 SHA-256이 일치한다. 나머지 16개는 신규 추가이며, 안정 인덱스와 합쳤을 때 선언된 직접 런타임 의존성이 모두 해소된다.
- 시험 키로 후보 저장소 메타데이터 서명을 확인한 뒤 Minimal VM에 그룹 5개를 설치했다. containerd, CRI-O, Kubernetes 도구, 저널 확장, Xorg 런타임 시험이 모두 통과했다. 일반 시험 VM과 시험 작업 이미지를 정리했다.
- 일반 후보는 안정 커널 `linux-6.12.118-4`를 사용한다. Kubernetes 전용 `linux-6.12.118-6`과 선택형 `kube-node-config-containerd`는 일반 그룹 승격 목록에서 제외한다.

## 공개 검토 대상

`cni-plugins`, `conmon`, `containerd`, `cri-o`, `cri-tools`, `crun`, `kiki-kubeadm`, `kiki-x11-runtime`, `kube-node-config`, `kubeadm`, `kubectl`, `kubelet`, `libmicrohttpd`, `runc`, `systemd-journal-gatewayd`, `systemd-journal-transport`.

공개 직전에 안정 인덱스를 다시 읽고 기존 항목의 해시와 신규 이름을 대조한다. 검증된 신규 항목만 추가하고, 전용 커널 채널은 별도로 승인한다. 공개 승인 후 공식 서명 환경에서 신규 인덱스에 대응하는 메타데이터를 서명한다. 이전 서명 인덱스와 아티팩트를 유지해 복구 시 이전 세대로 전환할 수 있도록 한다.

Kubernetes 전용 후보로 `kubeadm init`·`join`, 두 노드 `Ready`, Flannel 적용, 양방향 Pod HTTP 통신 3회 및 CoreDNS 서비스 이름 조회를 확인했다. 재부팅 직후 서비스 이름으로 보낸 첫 HTTP 요청은 시간 초과됐다. 최종 시험에서는 API `/readyz`, 두 노드와 시험 Pod의 `Ready`, Pod IP 양방향 HTTP를 확인했다. kube-proxy와 CoreDNS 배포가 완료된 뒤 서비스 이름으로 보낸 HTTP 요청도 통과했다. `two-node/reboot.log`에 `REBOOT_ACCEPTANCE_PASS`가 기록됐다. 시험 VM, 두 시험 디스크 및 임시 키를 정리했다.

## 안정 채널 반영

승인 후 신규 KI2 16개를 추가하고 공식 Ed25519 키 `4878c129fce37c1a`로 저장소 메타데이터를 서명했다. 기존 238개 항목과 실제 파일 SHA-256을 서버에서 대조했다. 인덱스 SHA-256은 `7c08e68cf57f54dfa1abbb8507e94bf27f013f90dda3fb29405f9771e31dbc46`이다. 이전 저장소 세대는 `/srv/kikios/.ki2-stable-before-groups-7c08e68c`에 보존했다. 안정 커널은 `linux-6.12.118-4`이며 Kubernetes 전용 커널은 후보에 남겼다.

공개 HTTPS에서 받은 메타데이터의 공식 서명과 신규 KI2 16개의 다운로드 SHA-256을 검증했다. 공개 저장소에서 Minimal과 그룹 5개를 격리 설치했고 `PUBLIC_ACCEPTANCE_PASS`를 확인했다. 로그는 `stable-signing/public-acceptance.log`에 보존했으며 시험 디스크는 정리했다.
