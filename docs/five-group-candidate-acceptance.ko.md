# 선택 그룹 5종 후보 인수 기록

2026년 12월 6일 x86_64 Minimal 시험 루트에 후보 저장소의 Ed25519 서명을 검증한 후 아래 순서로 그룹을 함께 설치했다. 기본 패키지를 포함한 인덱스는 93개이며 SHA-256은 `efada0acbb1ca0e21e7c06849b37d5d6ff3e3e798df6fe294f0180f298a0db93`이다. 네트워크 어댑터가 없는 QEMU/KVM 게스트에서 3 vCPU와 RAM 3072 MiB로 부팅했다.

| 그룹 | 확인한 동작 |
|---|---|
| container-containerd | containerd 기동, ctr 클라이언트·서버 버전, runc 버전, CRI 소켓의 crictl info |
| container-crio | CRI-O 기동, crio 버전, 노드 설정에 지정된 /var/run/crio/crio.sock의 crictl info |
| kubernetes-node | kubelet, kubectl, kubeadm 버전 및 kiki-kubeadm 도움말 실행 |
| systemd-journal-extensions | upload·remote 실행 파일 버전 및 수동 시작한 gatewayd 소켓의 /machine HTTP 응답 |
| xorg-runtime | ELF 의존성 검사, Xvfb 디스플레이에서 xterm 실행, xdpyinfo로 640×480 확인 |

CNI 안내 파일의 패키지 간 소유권을 분리하고 kiki-kubeadm의 LF 줄 끝을 고정했다. journal-transport 후보는 기존 검증 바이너리를 다시 패키징했으며, 기본 systemd가 제공하는 업로더와 서비스 유닛은 기본 패키지 소유로 유지한다. X11 후보는 Rocky 9 호스트에서 준비한 X.Org 라이브러리를 전용 경로에 두고 대상 시스템의 glibc 및 xkeyboard-config를 사용한다.

후보는 클러스터 CNI 구성을 지정하지 않는다. 시험에서는 CRI 소켓이 응답했고 Pod 네트워크는 NetworkPluginNotReady였다. 실제 kubeadm init/join, Pod 간 통신, 물리 디스플레이의 Xorg 로그인은 별도 인수 항목이다. Xvfb 시험 중 xterm의 로케일 경고가 있었다.

## 후속 Kubernetes 두 노드 시험

2026년 12월 6일 D 드라이브에서 별도 Minimal VM 두 대에 Kubernetes 1.36.1과 containerd 2.1.0을 구성했다. 기본 후보로는 CNI 바이너리가 0644로 설치됐고 커널의 레거시 netfilter 사전 검사 및 nftables 서비스 규칙 생성이 실패했다. 후속 후보는 CNI 실행 권한과 portmap, kubelet의 kubeadm 설정 인자, containerd의 cgroup 위임 설정을 패키지에 반영했다. 시험용 linux-6.12.118-6에는 nftables numgen과 kubeadm 검사에 필요한 REDIRECT·COMMENT 옵션을 포함했다.

최종 시험에서는 사전 검사 예외 없이 kubeadm init과 join을 완료했다. 전용 링크 192.168.178.0/24에서 Flannel 0.28.10 VXLAN과 nftables kube-proxy를 사용했다. 두 노드 모두 Ready를 보고했다. 컨트롤 플레인의 10.244.0.3과 워커의 10.244.1.2에서 상대 Pod IP로 각각 세 번 HTTP 요청을 보내 매번 상대 Pod 이름을 확인했다. 시험 노드의 hosts 파일에 양쪽 호스트 이름을 지정했고, 외부 DNS가 없는 환경에 맞춰 CoreDNS의 루프백 upstream 전달을 제거했다. 이후 CoreDNS 두 복제본과 클러스터 DNS 이름을 사용한 서비스 요청도 통과했다.

최종 시험은 containerd 조합에 해당한다. 후보 KI2, 커널 설정, SHA256SUMS, init-final.log, join-final.log, final.log, dns.log, evidence-final.log는 D 드라이브의 KIKI-OS-Build/windows/kube-two-node-20261206에 보관했다. 시험 VM 두 대와 전용 디스크, 임시 SSH 키는 정리했다.

## 두 노드 시험 후보 SHA-256

커널 후보 레시피는 `distro/recipe-variants/v13-kubernetes/linux.toml`이며, 저장된 최종 커널 설정을 사용한다. 아래 해시는 실제 시험 산출물의 값이다.

~~~text
05d5e87bb7de741b707ed71573ffb1d665a9e7fcb2c387e5346d15e4bfa3652c  packages/x86_64/cni-plugins-1.7.0-4.x86_64.ki2
4fe57b1ffec7717a953adf96b8254226754ae269f2a0ee0746fa3767a0548e70  packages/x86_64/containerd-2.1.0-4.x86_64.ki2
28cfb5172715fe1eeb407f5befe4778cdffbdc976259691b06c5a47d4fe0ff5c  packages/x86_64/kubelet-1.36.1-4.x86_64.ki2
25deb40209d7714bb54b9330f343287bf4b2cd09836855a16fbefeca26797060  packages/x86_64/linux-6.12.118-6.x86_64.ki2
ea3a307997abd177f42bf208c21ad7316dac07921c9118246908768cc4ea5c7f  candidate/repo/index.x86_64.json
cce50415108fbd0f56fbc226b482857c63ceb64e3f97b532e672a0ef605052d1  candidate/repo/metadata.x86_64.json
3df6c26da5294fbd7bd36c0265e619f64c1004b4fea00c7f5be1ee096aedd3bb  kernel-k8s.config
~~~
