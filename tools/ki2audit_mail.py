"""Minimal release-check observer. SMTP stays on the existing alert host."""
import json
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
TITLES = {"ok": "정상 복구", "review": "치명 또는 높음 후보 검토 필요", "blocked": "검사 목록 검증 차단",
          "failed": "배포물 검사 미완료", "error": "소스 검사 또는 도구 오류", "stale": "목록 감시 지연",
          "overdue": "장기 미검사", "unknown": "상태 조회 실패", "timeout": "검사 대기 시간 초과"}


def sample():
    try:
        result = subprocess.run(["/usr/bin/ssh", "-F", "/dev/null", "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "UserKnownHostsFile=" + str(HERE/"known_hosts"), "-i", str(HERE/"observer"),
            "lab@" + (HERE/"target").read_text().strip(), "status"], timeout=12,
            capture_output=True, text=True, check=True)
        value = result.stdout.strip()
        if value in TITLES or value in ("running", "pending", "checking"):
            return value
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def update(old, value, now, deliver):
    state = old.copy()
    if value in ("running", "pending", "checking"):
        if now - state.setdefault("since", now) < 2700:
            return state
        value = "timeout"
    else:
        state.pop("since", None)
    hits = state.get("hits", 0) + 1 if state.get("seen") == value else 1
    state.update(seen=value, hits=hits)
    if hits >= (3 if value == "unknown" else 1) and value != state.get("sent", "ok"):
        deliver("[KIKI OS] 웹 빌드 보안 검사 · " + TITLES[value] +
                "\n운영 콘솔에서 검사 기준과 로그를 확인하세요. 취약점 후보는 백포트 대조가 필요합니다."
                "\nhttps://admin.build.kikios.kr/security")
        state["sent"] = value
    return state


if __name__ == "__main__":
    sys.path.insert(0, str(Path.home()/".local/lib/kiki-clock"))
    from ki2clock_watch import save, deliver
    value = sample()
    print(value, flush=True)
    if sys.argv[1:] == ["--test"]:
        if value == "unknown":
            raise SystemExit("probe failed")
        with (HERE/"test-once").open("x") as out:
            deliver("[KIKI OS] 보안 검사 알림 연동 시험\n실제 장애 알림이 아닙니다.\nhttps://admin.build.kikios.kr/security")
            out.write("accepted")
        print("test accepted")
    elif not sys.argv[1:]:
        path = HERE/"state.json"
        previous = json.loads(path.read_text()) if path.exists() else {}
        save(path, update(previous, value, time.time(), deliver))
