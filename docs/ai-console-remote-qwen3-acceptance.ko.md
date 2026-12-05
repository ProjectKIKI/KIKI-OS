# ai-console-remote 한글 콘솔 인수 기록

2026년 12월 5일 새 Minimal QEMU/KVM 게스트에서 시험용 Ed25519 서명 인덱스를 검증하고 `ai-console-remote` 그룹을 설치했다. 로컬·원격 콘솔이 공유하는 두 런처는 Windows 체크아웃에서도 LF를 유지한다. 이전 후보에서는 CRLF 때문에 게스트가 셸 인터프리터를 찾지 못했다.

| 시험 후보 | SHA-256 |
|---|---|
| kiki-ai-console-0.1.0-8.x86_64.ki2 | e4cc739da7783d1ea9f5ecc77e6c8fd28d63649aed3fef7ffb653b26a5495a65 |
| kiki-kmscon-10.0.3-4.x86_64.ki2 | 1fa23899a57c3a7ad14f1a1e1a3a1f2c6cd77ec69c0a6d615b68337ee498cc1b |

1. virtio VGA의 DRM 2D 화면에서 kmscon이 FreeType과 NanumGothicCoding을 사용했다. 콘솔에서 Ctrl+Space로 두벌식을 선택하고 가상 키보드로 “한국어로 인사해 주세요”를 입력한 뒤 Enter를 눌렀다.
2. VM의 콘솔은 시험용 호스트 중계를 거쳐 Windows 루프백의 llama-server에 요청했다. 서버의 모델 경로에서 Qwen3-8B-Q4_K_M.gguf를 확인했다. API 별칭은 `kiki-ops`였다. 첫 중계 방식은 EOF로 실패했고 중계를 교체한 뒤 같은 입력으로 재시험했다.
3. 채팅 API가 HTTP 200과 `kiki-ai-message-v1`을 반환했다. VM 화면에서 “안녕하세요! KIKI OS와 함께 작업을 도와드릴 수 있습니다. 무엇을 도와드릴까요?”를 확인했다. 명령 실행 없이 콘솔 프롬프트로 복귀했다.

XKB의 `dead_hamza` 키 인식 경고는 남아 있다. 이 시험에서 두벌식 조합과 한글 표시는 통과했다. 모델은 호스트에서 실행했고, 게스트에 모델 가중치를 설치하지 않았다. 검증 후 시험 VM과 전용 디스크를 정리했다. 운영 시 모델 서버는 Kiki Llama Manager에서 필요할 때 실행한다.
