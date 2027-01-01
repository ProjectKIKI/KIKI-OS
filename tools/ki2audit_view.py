"""Read-only admin projection and opt-in, pinned, single-queue security trigger."""
import ast
import datetime as dt
import html
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time

NAMES = ("stable", "minimal", "gnome", "update")
LABELS = {"unknown": "상태 확인 필요", "blocked": "목록 검증 실패 · 기존 목록 유지",
          "checking": "서명·해시 검증 중", "stale": "목록 감시 지연", "pending": "검사 대기",
          "running": "종합 검사 중", "failed": "검사 미완료", "review": "높음·치명 후보 검토 필요",
          "ok": "검사 통과", "overdue": "7일 이상 미검사", "error": "소스 또는 검사 도구 오류"}
JOB = r"[0-9]{8}-[0-9]{6}-[0-9]{4}"
KST = dt.timezone(dt.timedelta(hours=9))


def when(t):
    return dt.datetime.fromtimestamp(t, KST).strftime("%m-%d %H:%M KST")


def bounded(path, limit=16384):
    with path.open("rb") as src:
        raw = src.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("large report")
    return raw


def result(log, manifest):
    counts = {}
    for line in log.splitlines():
        match = re.fullmatch(r"\[inventory\] (stable|minimal|gnome|update) verified=(\d+) source=([0-9a-f]{64}) CPE candidates \(review backports\): (\{.{0,512}\})", line)
        if not match:
            continue
        name, n, sha, values = match.groups()
        item = manifest[name]
        if name in counts or item["source"] != sha or int(n) != item["verified"]:
            return {}
        levels = ast.literal_eval(values)
        if not isinstance(levels, dict) or any(type(v) is not int or v < 0 for v in levels.values()):
            return {}
        counts[name] = [levels.get("Critical", 0), levels.get("High", 0)]
    return counts if len(counts) == 4 else {}


def summary(root, jobs, now):
    folder = root / "security-tools/releases"
    probe = json.loads(bounded(folder / "health.json"))
    doc = json.loads(bounded(folder / "current/verified.json"))
    sha = doc["stable"]["source"]
    checked = int(doc["checked"])
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("index")
    status = "pending"
    data = dict(sha=sha, checked=when(checked), poll=when(probe["at"]),
                generation=checked, sizes=[int(doc[x]["verified"]) for x in NAMES],
                counts={}, job="", finish="", reason="", commit="")
    available = (probe["state"] == "verified" and probe.get("sha") == sha
                 and probe.get("checked") == checked and 0 <= now - probe["at"] <= 900)
    for job in jobs:
        if job.get("pipeline") != "security" or not re.fullmatch(JOB, job["id"]):
            continue
        created = dt.datetime.fromisoformat(job["created_at"]).timestamp()
        if (created < checked or (job.get("source") or {}).get("kind") != "git"
                or (os.getenv("KIKI_AUDIT_PIN") and
                    (job.get("source") or {}).get("commit") != os.getenv("KIKI_AUDIT_PIN"))):
            continue
        data.update(job=job["id"], commit=(job.get("source") or {}).get("commit", "")[:12])
        status = job["status"]
        if status not in ("running", "pending"):
            log = bounded(root / "jobs" / job["id"] / "log.txt", 4 << 20).decode(errors="replace")
            counts = result(log, doc)
            finish = dt.datetime.fromisoformat(job["finished_at"]).timestamp()
            data.update(finish=when(finish), counts=counts)
            if not counts:
                status = "failed"
            elif status == "succeeded" and not any(map(any, counts.values())):
                status = "ok"
            elif any(map(any, counts.values())) and not any(
                    line.startswith("error:") and "KI2/ISO high or critical" not in line
                    for line in log.splitlines()):
                status = "review"
            else:
                status = "error"
            if now - finish > 7 * 86400:
                status = "overdue"
        break
    if not available:
        status = "stale"
        if probe["state"] == "blocked" and now - probe["at"] <= 900:
            status = "blocked"
            data["reason"] = str(probe.get("reason", ""))[:96]
        elif probe["state"] == "checking" and 0 <= now - probe["at"] < 1800:
            status = "checking"
    if status == "pending" and now - checked > 86400:
        status = "overdue"
    return dict(data, state=status, at=int(now), ready=available)


def tick(server, pin):
    root = server.config.artifact_root
    jobs = server.store.list()
    data = summary(root, jobs, time.time())
    if (data["ready"] and not data["job"] and not server.closed and
            re.fullmatch("[0-9a-f]{40}", pin) and server.git and
            not any(j["status"] in ("pending", "running") for j in jobs)):
        with server.store.lock:
            if not any(j["status"] in ("pending", "running") for j in server.store.list()):
                if server.git.status()["current"]["commit"] == pin:
                    job = server.submit("security", source="git", commit=pin)
                    data.update(job=job["id"], commit=pin[:12])
                else:
                    data.update(state="blocked", reason="자동 검사 승인 커밋 확인 필요")
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
        out.write(json.dumps(data).encode())
    os.replace(out.name, root / "audit-status.json")


def start(server):
    pin = os.getenv("KIKI_AUDIT_PIN", "")
    if not pin:
        return

    def monitor():
        import logging
        while not server.closed:
            try:
                tick(server, pin)
            except Exception:
                logging.exception("Release inventory monitor")
            time.sleep(30)
    threading.Thread(target=monitor, daemon=True, name="ki2-audit").start()


def status(root):
    try:
        row = json.loads(bounded(root / "audit-status.json"))
        if not 0 <= time.time() - row["at"] <= 120:
            raise ValueError("stale")
        state = row["state"]
        label = LABELS[state]
        job = row["job"]
        if job and not re.fullmatch(JOB, job):
            raise ValueError("job")
        cells = {}
        for name, size in zip(NAMES, row["sizes"]):
            pair = row["counts"].get(name)
            cells[name] = f"{int(size)}개 · " + (f"{int(pair[0])} / {int(pair[1])}" if pair else "집계 대기")
        return dict(label=label, job=job, tone="good" if state == "ok" else
                    ("muted" if state in ("running", "pending", "checking") else "bad"),
                    index=row["sha"][:16], checked=row["checked"], poll=row["poll"],
                    finish=row["finish"] or "미완료", commit=row["commit"], reason=row["reason"], **cells)
    except (OSError, TypeError, ValueError, KeyError, AttributeError, IndexError):
        return dict(label=LABELS["unknown"], tone="bad", job="")


def panel(root):
    if not os.getenv("KIKI_AUDIT_PIN"):
        return ""
    data = status(root)
    def cell(field):
        return f'<span data-inv="{field}">{html.escape(str(data.get(field, "—")))}</span>'
    cells = "".join(f'<div>{label}<b>{cell(name)}</b></div>' for name, label in
                    zip(NAMES, ("안정 저장소", "Minimal", "GNOME", "업데이트")))
    link = "/jobs/" + data["job"] if data["job"] else "/jobs"
    return f"""<style>#ki-audit .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px}}#ki-audit .grid div{{border-left:3px solid #7697f5;padding:0 10px}}#ki-audit b{{display:block;margin-top:6px}}#ki-audit small{{line-height:1.7}}</style><section class="panel" id="ki-audit" aria-label="배포물 보안 검사">
<div style="display:flex;flex-wrap:wrap;align-items:center;gap:12px"><h2>배포물 보안 검사</h2>
<strong role="status" class="{data['tone']}">{cell('label')}</strong>
<a style="margin-left:auto" href="{link}">검사 로그 ↗</a></div>
<p>안정 인덱스 <code>{cell('index')}</code> · 서명·해시 검증 {cell('checked')} · 최근 확인 {cell('poll')}</p>
<div class="grid">{cells}</div>
<p>패키지 수 · 치명 / 높음 후보 수. 백포트 확인 전 추정치입니다.</p>
<p>Git {cell('commit')} · 검사 종료 {cell('finish')} {cell('reason')}</p>
<small>인덱스 5분 간격 확인 · 변경 시 서명과 전체 파일 검증 후 재검사 · 화면 30초 갱신 · 실패·후보 발견·7일 미검사·복구 시 관리자 알림</small>
</section><script src="/api/audit-watch.js" defer></script>"""


SCRIPT = """(() => {
 const root=document.getElementById('ki-audit');
 if (!root) return;
 async function update() {
  if (document.hidden) return;
  const ctrl=new AbortController(), timer=setTimeout(()=>ctrl.abort(),8000);
  let row={label:'조회 실패',tone:'bad'};
  try {
   const r=await fetch('/api/audit-status',{cache:'no-store',redirect:'error',signal:ctrl.signal});
   if(r.ok) row=await r.json();
  } catch {} finally {clearTimeout(timer);}
  root.querySelectorAll('[data-inv]').forEach(e=>e.textContent=row[e.dataset.inv]||'—');
  root.querySelector('strong').className=row.tone;
  root.querySelector('a').href=row.job?'/jobs/'+row.job:'/jobs';
 }
 setInterval(update,30000);
 document.addEventListener('visibilitychange',update);
})();"""
