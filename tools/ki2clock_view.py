"""Admin-only, bounded read of clock samples. Never run a probe from HTTP."""
import datetime as dt
from html import escape
import json
import math
import os
from pathlib import Path
import time

REPORT = Path("/clock-status/latest.json")
KST = dt.timezone(dt.timedelta(hours=9))
WARN, CRITICAL = 3, 7


def number(x):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError()
    return x


def server(row):
    if row is None:
        return "조회 실패", False
    if row["sync"] is False:
        return "동기화 안 됨", False
    level = number(row["stratum"])
    if row["sync"] is not True or not 1 <= level <= 15:
        raise ValueError()
    delta = abs(number(row["correction"]))
    if delta >= 1:
        return f"시간 보정 중 · {delta:.2f}초", False
    return f"동기화됨 · 계층 {level:.0f}", True


def status(path=REPORT, now=None):
    unavailable = dict(tone="warn", label="수집 확인 필요", build="확인 불가",
                       keycloak="확인 불가", difference="측정 불가", checked="수집 대기")
    try:
        with path.open("rb") as src:
            raw = src.read(4097)
        if len(raw) > 4096:
            raise ValueError()
        data = json.loads(raw)
        timestamp = number(data["time"])
        age = (time.time() if now is None else now) - timestamp
        checked = dt.datetime.fromtimestamp(timestamp, KST).strftime("%m.%d %H:%M:%S KST")
        if not -2 <= age <= 95:
            return dict(unavailable, label="수집 시각 확인 필요", checked=checked)
        build, a = server(data["build"])
        keycloak, b = server(data["keycloak"])
        delta = data["delta"]
        tone, label = ("ok", "정상") if a and b else ("warn", "동기화 확인 필요")
        estimate = data.get("estimate") is True
        if estimate:
            keycloak = "NTP 미확인 · HTTPS 관측"
            if a:
                tone, label = "info", "시차 추정"
        difference = "측정 불가"
        if delta is None:
            tone, label = "warn", "시차 확인 필요"
        else:
            size = abs(number(delta))
            direction = "빠름" if delta > 0 else "느림"
            difference = "0.01초 미만" if size < .01 else f"{size:.2f}초 {direction}"
            if estimate:
                difference = "약 0초" if size < .5 else f"약 {size:.1f}초 {direction}"
            if size >= CRITICAL:
                tone, label = "bad", "SSO 위험"
            elif size >= WARN:
                tone, label = "warn", "시차 주의"
        return dict(tone=tone, label=label, build=build, keycloak=keycloak,
                    difference=difference, checked=checked)
    except (OSError, TypeError, ValueError, KeyError, OverflowError):
        return unavailable


STYLE = """<style>
#ki-clock{--ck:#08785b;--bg:#e6f8f2}
#ki-clock[data-tone=info]{--ck:#1648ba;--bg:#edf3ff}
#ki-clock[data-tone=warn]{--ck:#924b06;--bg:#fff2d9}
#ki-clock[data-tone=bad]{--ck:#ac2436;--bg:#ffeaee}
#ki-clock .ck-head,#ki-clock .ck-info{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
#ki-clock h2{margin:0}#ki-clock .ck-head strong{background:var(--bg);color:var(--ck);padding:4px 10px;border-radius:8px;font-size:13px}
#ki-clock .ck-head small{margin-left:auto;color:#50617b;font-variant-numeric:tabular-nums}
#ki-clock .ck-info{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,216px),1fr));gap:12px;margin:14px 0 10px}
#ki-clock .ck-info div{background:#f5f8fd;border-radius:10px;padding:12px 16px;color:#475a73;font-size:13px}
#ki-clock .ck-info b{display:block;color:#172b4b;margin-top:4px;font-size:16px;font-variant-numeric:tabular-nums}
#ki-clock .ck-info div:last-child b{color:var(--ck)}
#ki-clock p{margin:0;font-size:13px;color:#475a73;line-height:1.65}
</style>"""

SCRIPT = """(() => {
  const root = document.getElementById('ki-clock');
  if (!root) return;
  const fields = root.querySelectorAll('[data-clock]');
  let busy = false;
  async function refresh(){
    if (busy || document.hidden) return;
    busy = true;
    const ac = new AbortController();
    const timeout = setTimeout(() => ac.abort(), 8000);
    try {
      const res = await fetch('/api/clock',{cache:'no-store',redirect:'error',signal:ac.signal});
      if (!res.ok) throw Error();
      const row = await res.json();
      if (!['ok','info','warn','bad'].includes(row.tone)) throw Error();
      fields.forEach(e => { e.textContent = row[e.dataset.clock]; });
      root.dataset.tone = row.tone;
    } catch {
      root.dataset.tone = 'warn';
      fields.forEach(e => { e.textContent = e.dataset.clock === 'label' ? '조회 실패 · 로그인 확인' : '확인 불가'; });
    } finally { clearTimeout(timeout); busy = false; }
  }
  document.addEventListener('visibilitychange',refresh);
  setInterval(refresh,30000);
})();"""


def panel():
    data = status()
    policy = ("<details><summary>관리자 메일 알림 기준</summary>"
              "<p>외부 감시 서버가 30초마다 두 사이트의 HTTPS 응답 시각을 비교합니다. "
              "두 사이트 간 시차 또는 기준 시각과의 차이가 3초 이상 2회 연속이면 주의, "
              "7초 이상이면 첫 감지 시 위험 메일을 보냅니다. 조회 실패는 3회 연속, "
              "정상 복구는 2회 연속 확인합니다. 같은 상태의 메일은 반복하지 않습니다.</p>"
              "<p>메일은 초 단위 응답 시각을 사용하므로 화면의 직접 측정값과 다를 수 있습니다.</p></details>"
              if os.environ.get("KIKI_CLOCK_MAIL") == "1" else "")
    cells = "".join(f'<div>{title}<b data-clock="{key}">{escape(data[key])}</b></div>'
                    for title, key in (("빌드 서버 · NTP", "build"), ("Keycloak · NTP", "keycloak"),
                                       ("Keycloak 시차 · 빌드 서버 기준", "difference")))
    return STYLE + f"""<section class="panel" id="ki-clock" data-tone="{data['tone']}" aria-label="SSO 시간 동기화">
<div class="ck-head"><h2>SSO 시간 동기화</h2><strong role="status" data-clock="label">{escape(data['label'])}</strong>
<small data-clock="checked">{escape(data['checked'])}</small></div>
<div class="ck-info">{cells}</div>
<p>30초마다 갱신 · 시차 3초부터 주의, 7초부터 위험 · SSO 허용 오차 10초</p>
{policy}</section><script src="/api/clock-watch.js" defer></script>"""
