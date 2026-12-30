"""Independent SSO clock observer. No application login or OIDC credentials."""
import datetime as dt
import email.utils
from email.message import EmailMessage
import http.client
import json
import math
import os
from pathlib import Path
import smtplib
import ssl
import subprocess
import sys
import tempfile
import time

ENDPOINTS = (("admin.build.kikios.kr", "/login"),
             ("auth.kikios.kr", "/realms/kiki/.well-known/openid-configuration"))
STATE = Path.home() / ".local/state/kiki-clock/watch.json"
KST = dt.timezone(dt.timedelta(hours=9))
TITLES = {"ok": "정상", "warn": "시차 주의", "critical": "시차 위험",
          "unknown": "시각 조회 실패", "observer": "감시 서버 동기화 이상"}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, allow_nan=False)
    os.replace(tmp.name, path)


def measure(host, path):
    conn = http.client.HTTPSConnection(host, timeout=4, context=ssl.create_default_context())
    try:
        conn.connect()
        start = time.time()
        conn.request("GET", path, headers={"Cache-Control": "no-cache, no-store",
                                          "User-Agent": "KIKI-clock/1.0"})
        response = conn.getresponse()
        end = time.time()
        dates = response.headers.get_all("Date", [])
        if (response.status != 200 or not 0 <= end - start <= 1 or len(dates) != 1
                or response.getheader("Age", "0") != "0"):
            raise ValueError("invalid time sample")
        stamp = email.utils.parsedate_to_datetime(dates[0])
        if stamp.tzinfo is None:
            raise ValueError("time zone required")
        # HTTP dates are whole seconds. Use the centre of the one-second interval.
        return round(stamp.timestamp() + .5 - (start + end) / 2, 3)
    finally:
        conn.close()


def observe():
    result = []
    for endpoint in ENDPOINTS:
        try:
            result.append(measure(*endpoint))
        except (OSError, http.client.HTTPException, TypeError, ValueError, OverflowError):
            result.append(None)
    try:
        synced = subprocess.check_output(["timedatectl", "show", "-p", "NTPSynchronized",
                                          "--value"], timeout=3, text=True).strip() == "yes"
    except (OSError, subprocess.SubprocessError):
        synced = False
    return dict(build=result[0], keycloak=result[1], synced=synced)


def classify(row, old):
    a, b = row["build"], row["keycloak"]
    if a is None or b is None or not all(map(math.isfinite, [a, b])):
        return "unknown"
    gap = abs(b-a)
    peak = max(abs(a), abs(b), gap) if row["synced"] else gap
    if peak >= 7 or (old == "critical" and peak >= 6):
        return "critical"
    if peak >= 3 or (old in ("critical", "warn") and peak >= 2):
        return "warn"
    return "ok" if row["synced"] else "observer"


def message(row, level, previous, now):
    title = "동기화 복구" if level == "ok" else TITLES[level]
    desc = [f"[KIKI OS] SSO 시간 감시 · {title}",
            dt.datetime.fromtimestamp(now, KST).strftime("%Y-%m-%d %H:%M:%S KST"),
            f"{TITLES[previous]} → {TITLES[level]}"]
    def fmt(x):
        return "확인 불가" if x is None else f"{x:+.1f}초"
    a, b = row["build"], row["keycloak"]
    desc += ["HTTPS 응답 시각 추정치 (초 단위 헤더)",
             f"빌드 서버 {fmt(a)} / Keycloak {fmt(b)}",
             "Keycloak과 빌드 서버 간 차이 " + fmt(None if None in (a,b) else b-a),
             "주의 3초 · 위험 7초 · SSO 허용 오차 10초",
             "운영 대시보드에서 두 서버의 시간 동기화와 연결을 확인하세요.",
             "https://admin.build.kikios.kr/"]
    return "\n".join(desc)


def deliver(body):
    # Only the mail host has this local policy and its protected configuration.
    sys.path.insert(0, str(Path.home()/".local/lib/terminal-lab-ops"))
    import backup_watch
    path = backup_watch.MAIL
    if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        raise PermissionError("mail policy")
    config = json.loads(path.read_bytes())
    cfg = config["settings"]
    if (cfg["mailEnabled"] != "true" or cfg["mailSmtpHost"] != "smtp.gmail.com"
            or str(cfg["mailSmtpPort"]) != "587" or len(config["admins"]) != 1):
        raise ValueError("mail policy")
    msg = EmailMessage()
    msg["Subject"] = body.splitlines()[0]
    msg["From"] = cfg["mailFromAddress"]
    msg["To"] = "undisclosed-recipients:;"
    msg.set_content(body)
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=10) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(cfg["mailSmtpUser"], cfg["mailSmtpPassword"])
        if smtp.send_message(msg, to_addrs=config["admins"]):
            raise RuntimeError("recipient refused")


def update(state, row, now, send):
    previous = state.get("notified", "ok")
    level = classify(row, previous)
    count = (state.get("count", 0) + 1 if level == state.get("level")
             and 0 <= now - state.get("time", 0) <= 95 else 1)
    new = dict(row, level=level, count=count, time=now, notified=previous,
               last=state.get("last", 0), failed=False)
    required = {"critical": 1, "unknown": 3, "observer": 3}.get(level, 2)
    if count >= required and level != previous:
        try:
            send(message(row, level, previous, now))
        except Exception:
            new["failed"] = True
        else:
            new.update(notified=level, last=now)
    return new


def main():
    row = observe()
    if sys.argv[1:] == ["--check"]:
        print(row, classify(row, "ok"))
        return
    if sys.argv[1:] == ["--test"]:
        if classify(row, "ok") != "ok":
            raise RuntimeError("check clock before mail test")
        deliver("[KIKI OS] SSO 시차 감시 시험 · 실제 장애 없음\n"
                "운영 대시보드의 시간 감시 알림 전달을 확인합니다.\n"
                "https://admin.build.kikios.kr/")
        print("test accepted")
        return
    if sys.argv[1:]:
        raise ValueError("unknown option")
    try:
        state = json.loads(STATE.read_bytes())
    except (FileNotFoundError, ValueError):
        state = {}
    result = update(state, row, time.time(), deliver)
    save(STATE, result)
    print(result["level"], "delivery failed" if result["failed"] else "checked")
    if result["failed"]:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("clock monitor failure:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
