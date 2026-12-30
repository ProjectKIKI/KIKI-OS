"use strict";

const menuToggle = document.querySelector(".tl-menu-toggle");
function closeBuildMenu() {
  document.body.classList.remove("tl-menu-open");
  menuToggle?.setAttribute("aria-expanded", "false");
  menuToggle?.setAttribute("aria-label", "메뉴 열기");
}
menuToggle?.addEventListener("click", () => {
  const expanded = document.body.classList.toggle("tl-menu-open");
  menuToggle.setAttribute("aria-expanded", String(expanded));
  menuToggle.setAttribute("aria-label", expanded ? "메뉴 닫기" : "메뉴 열기");
  if (expanded) document.querySelector('.tl-navigation a[aria-current="page"]')?.focus();
});

const mobileBuildLayout = window.matchMedia("(max-width:800px)");
const menuSearch = document.getElementById("tl-menu-search");
if (menuSearch) {
  const navigation = document.querySelector(".tl-navigation");
  const entries = [...navigation.querySelectorAll("a")];
  const normalize = value => value.toLowerCase().replace(/\s/g, "");
  menuSearch.hidden = false;
  menuSearch.addEventListener("input", () => {
    const term = normalize(menuSearch.value);
    for (const entry of entries) {
      entry.hidden = !normalize(entry.textContent + entry.pathname).includes(term);
    }
    for (const group of navigation.querySelectorAll(".tl-nav-group")) {
      group.hidden = !group.querySelector("a:not([hidden])");
    }
    navigation.querySelector("[role=status]").hidden = entries.some(entry => !entry.hidden);
  });
  menuSearch.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing) entries.find(entry => !entry.hidden)?.click();
  });
  document.addEventListener("keydown", event => {
    if (event.key !== "/" || event.ctrlKey || event.altKey || event.metaKey ||
        event.target.closest("input,textarea,select,[contenteditable],dialog")) return;
    event.preventDefault();
    if (mobileBuildLayout.matches && !document.body.classList.contains("tl-menu-open")) menuToggle.click();
    menuSearch.focus();
    menuSearch.select();
  });
  const active = navigation.querySelector("[aria-current]");
  if (active) navigation.scrollTop = active.offsetTop - navigation.offsetTop - navigation.clientHeight / 2;
}

const jobFilter = document.querySelector(".tl-job-filter");
if (jobFilter) {
  const status = jobFilter.querySelector("select");
  const query = jobFilter.querySelector("input");
  const rows = document.querySelectorAll("tr[data-job-state]");
  function filterJobs() {
    const term = query.value.trim().toLowerCase();
    let count = 0;
    for (const row of rows) {
      row.hidden = (status.value && row.dataset.jobState !== status.value) ||
                   !row.textContent.toLowerCase().includes(term);
      if (!row.hidden) count++;
    }
    jobFilter.querySelector("output").textContent = count + " / " + rows.length + "건";
  }
  const initial = new URLSearchParams(location.search).get("status");
  if ([...status.options].some(option => option.value === initial)) status.value = initial;
  jobFilter.hidden = false;
  jobFilter.addEventListener("input", filterJobs);
  filterJobs();
}
mobileBuildLayout.addEventListener("change", () => {
  if (!mobileBuildLayout.matches) closeBuildMenu();
});
document.querySelector(".tl-navigation")?.addEventListener("click", event => {
  if (event.target.closest("a")) closeBuildMenu();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && document.body.classList.contains("tl-menu-open")) {
    closeBuildMenu(); menuToggle?.focus();
  }
});
document.addEventListener("click", event => {
  if (!event.target.closest(".tl-sidebar,.tl-menu-toggle")) closeBuildMenu();
});
document.querySelectorAll(".tl-content table").forEach(table => {
  if (table.parentElement.matches(".tl-table-scroll,.table-wrap")) return;
  const wrapper = document.createElement("div");
  wrapper.className = "tl-table-scroll";
  wrapper.setAttribute("role", "region");
  wrapper.setAttribute("aria-label", "표 · 가로로 스크롤할 수 있습니다");
  table.before(wrapper);
  wrapper.append(table);
  const updateOverflow = () => {
    const overflowing = wrapper.scrollWidth > wrapper.clientWidth + 1;
    wrapper.tabIndex = overflowing ? 0 : -1;
    wrapper.toggleAttribute("data-overflow", overflowing);
  };
  new ResizeObserver(updateOverflow).observe(wrapper);
  updateOverflow();
});

async function readConsoleIndex(file) {
  if (!file) return null;
  if (file.size > 16777216) throw Error("16 MiB 이하의 인덱스를 선택하세요.");
  const bytes = await file.arrayBuffer();
  const data = JSON.parse(new TextDecoder("utf-8", {fatal:true}).decode(bytes));
  if (data.arch !== "x86_64" || !Array.isArray(data.packages) || !data.packages.length)
    throw Error("x86_64 패키지 인덱스를 선택하세요.");
  const packages = new Map();
  for (const item of data.packages) {
    if (!item || typeof item.name !== "string" || !item.name || item.arch !== data.arch ||
        typeof item.version !== "string" || !item.version || typeof item.release !== "string" ||
        !item.release || typeof item.file !== "string" || !item.file ||
        typeof item.sha256 !== "string" || !/^[a-f0-9]{64}$/.test(item.sha256) ||
        packages.has(item.name)) throw Error("패키지 정보가 누락되었거나 중복된 인덱스입니다.");
    packages.set(item.name, item);
  }
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return {packages, hash:Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,"0")).join("")};
}

function setupReleaseReview(root) {
  const filter = root.querySelector(".sr-filter");
  const rows = [...root.querySelectorAll(".signing-request")];
  filter.hidden = !rows.length;
  filter.addEventListener("input", () => {
    const state = filter.querySelector("select").value;
    const term = filter.querySelector("input").value.trim().toLowerCase();
    for (const row of rows) {
      const text = row.querySelector("strong").textContent + " " + row.querySelector("dd").textContent;
      row.hidden = Boolean(state && state !== row.dataset.state) || !text.toLowerCase().includes(term);
    }
    root.querySelector(".sr-list [role=status]").hidden = rows.some(row => !row.hidden);
  });

  for (const panel of root.querySelectorAll(".sr-agent")) {
    const form = panel.querySelector("form");
    const file = form.querySelector('[type="file"]');
    const status = form.querySelector('[role="status"]');
    let version = 0;
    file.addEventListener("change", async () => {
      const revision = ++version;
      const fields = ["manifest_sha256","signature","metadata_signature"];
      for (const key of fields) form.elements[key].value = "";
      status.textContent = "";
      const chosen = file.files[0];
      if (!chosen) return;
      try {
        if (!chosen.name.endsWith(".result.json") || chosen.size > 2048) throw Error();
        const data = JSON.parse(await chosen.text());
        if (revision !== version) return;
        if (Object.keys(data).length !== 5 || data.schema !== "kiki-signing-result-v1" ||
            data.request !== form.elements.request.value || data.manifest_sha256 !== panel.dataset.digest ||
            ![data.signature,data.metadata_signature].every(sig =>
              typeof sig === "string" && /^[A-Za-z0-9+/]{86}==$/.test(sig))) throw Error();
        for (const key of fields) form.elements[key].value = data[key];
        status.textContent = "요청 ID와 해시 일치 · 제출 후 두 서명을 검증하세요.";
      } catch {
        if (revision === version) status.textContent = "이 요청에 해당하는 .result.json 파일을 선택하세요.";
      }
    });
    form.addEventListener("submit", event => {
      if (!form.elements.signature.value) event.preventDefault();
    });
  }

  const review = root.querySelector(".sr-review");
  const inputs = [...review.querySelectorAll("input")];
  const status = review.querySelector(".sr-summary");
  const results = review.querySelector(".sr-results");
  const clear = review.querySelector("button:not(.sr-refresh)");
  const liveStatus = review.querySelector(".sr-live");
  let liveIndex = null;
  const opened = rows.find(row => "#" + row.id === location.hash);
  if (opened) opened.open = true;
  let expected = "";
  let revision = 0;
  review.hidden = false;

  function add(parent, tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    parent.append(el);
    return el;
  }

  function ordered(value) {
    if (Array.isArray(value)) return value.map(ordered);
    if (value && typeof value === "object")
      return Object.fromEntries(Object.keys(value).sort().map(key => [key,ordered(value[key])]));
    return value;
  }
  function changes(a,b) {
    return [...new Set([...a.keys(), ...b.keys()])].sort().filter(name =>
      JSON.stringify(ordered(a.get(name))) !== JSON.stringify(ordered(b.get(name))));
  }

  function show(base, previous, candidate) {
    const diff = changes(base,candidate);
    const recent = previous && new Set(changes(previous,candidate));
    status.textContent = "운영 대비 " + diff.length + "개 차이" +
      (recent ? "   ·   직전 후보 대비 " + recent.size + "개 차이" : "") +
      "   ·   후보 전체 " + candidate.size + "개";
    if (!diff.length) return;
    const table = add(results,"table","");
    table.createCaption().textContent = "버전·릴리즈, 파일명 및 SHA-256 비교";
    const header = table.createTHead().insertRow();
    table.classList.toggle("manual", Boolean(inputs[0].files.length));
    for (const label of ["패키지",inputs[0].files.length ? "선택 기준" : "운영 기준","공개 후보","변경 유형"]) add(header,"th",label);
    const body = table.createTBody();
    for (const name of diff) {
      const a = base.get(name), b = candidate.get(name);
      const row = body.insertRow();
      add(row,"th",name).scope = "row";
      for (const item of [a,b]) {
        const cell = row.insertCell();
        if (!item) { cell.textContent = "없음"; continue; }
        add(cell,"strong",item.version + "-" + item.release);
        const detail = add(cell,"details","");
        add(detail,"summary",item.sha256.slice(0,12));
        add(detail,"code",item.file);
        add(detail,"code",item.sha256);
      }
      const same = a && b && a.version === b.version && a.release === b.release;
      const metadataOnly = same && ["file","sha256","size"].every(key => a[key] === b[key]);
      const kind = !a ? "추가" : !b ? "삭제" : metadataOnly ? "패키지 정보 변경" : same ? "동일 버전 파일 변경" : "버전 변경";
      const cell = row.insertCell();
      cell.textContent = kind + (recent && !recent.has(name) ? " · 누적" : "");
      if (same || !b) cell.className = "sr-warning";
    }
  }

  async function update() {
    const id = ++revision;
    results.replaceChildren();
    inputs.forEach(input => input.nextElementSibling.textContent = "");
    status.textContent = "인덱스 확인 중…";
    try {
      const files = await Promise.all(inputs.map(input => readConsoleIndex(input.files[0])));
      if (revision !== id) return;
      if (!files[0]) files[0] = liveIndex;
      files.forEach((file,i) => {
        if (file) inputs[i].nextElementSibling.textContent = file.hash;
      });
      const [base, previous, candidate] = files;
      if (expected && candidate && candidate.hash !== expected)
        throw Error("공개 후보 SHA-256이 선택한 요청과 다릅니다. 후보 파일을 확인하세요.");
      if (!base || !candidate) { status.textContent = base ? "공개 후보를 선택하세요." : "기준 인덱스가 필요합니다."; return; }
      show(base.packages,previous?.packages,candidate.packages);
      if (base !== liveIndex) status.textContent = "수동 비교용 · " + status.textContent.replace("운영 대비", "선택 파일 대비");
    } catch (err) {
      if (id === revision) status.textContent = err.constructor === Error ? err.message : "인덱스를 읽지 못했습니다. JSON 파일과 보안 연결을 확인하세요.";
    }
  }
  function link(button) {
    expected = button?.dataset.index || "";
    review.querySelector(".sr-target").textContent = expected ?
      "요청 " + button.closest("details.signing-request").querySelector("dd").textContent + " · 후보 SHA-256 " + expected : "";
    clear.hidden = !expected;
    review.querySelector("h2").focus();
    update();
  }
  for (const button of root.querySelectorAll("[data-index]")) {
    button.hidden = false;
    button.addEventListener("click", () => link(button));
  }
  clear.addEventListener("click", () => link(null));
  review.addEventListener("change", update);
  const refresh = review.querySelector(".sr-refresh");
  function checkRequests(meta) {
    for (const row of rows) {
      const base = row.querySelector(".sr-baseline");
      if (!base || ["blocked","published","checked"].includes(row.dataset.state)) continue;
      const warning = row.querySelector(".sr-drift");
      const matches = liveIndex?.hash === base.dataset.base && meta === base.dataset.meta;
      warning.hidden = matches;
      warning.textContent = matches ? "" : liveIndex ?
        "운영 기준선이 변경됐습니다. 누적 변경을 다시 검토하고 새 요청을 만드세요." :
        "운영 기준선을 확인하기 전까지 검증, 승인, 공개가 차단됩니다.";
      for (const button of row.querySelectorAll('form:not([action$="/submit-signatures"]) button'))
        button.disabled = !matches;
    }
  }
  async function loadLive() {
    let meta;
    refresh.disabled = true;
    liveIndex = null;
    checkRequests();
    inputs[0].value = "";
    liveStatus.textContent = "공식 채널 확인 중…";
    update();
    try {
      const response = await fetch("/release-signing/baseline.json", {cache:"no-store"});
      if (!response.ok) throw Error();
      meta = response.headers.get("X-KIKI-Metadata-SHA256");
      liveIndex = await readConsoleIndex(await response.blob());
      liveStatus.textContent = "공식 서명 검증 완료 · " + liveIndex.packages.size + "개 · " + liveIndex.hash;
    } catch {
      liveStatus.textContent = "공식 채널 조회 또는 검증 실패 · 서버에서 재확인될 때까지 승인과 공개가 차단됩니다.";
    } finally {
      checkRequests(meta);
      refresh.disabled = false;
      update();
    }
  }
  refresh.addEventListener("click", loadLive);
  loadLive();
}
document.querySelectorAll(".signing-workflow .sr-review").forEach(review =>
  setupReleaseReview(review.closest(".signing-workflow")));

const recipeSummary = document.getElementById("tl-recipe-summary");
if (recipeSummary) {
  const select = document.getElementById("package");
  function showRecipe() {
    const option = select.selectedOptions[0];
    recipeSummary.hidden = !option;
    if (!option) return;
    recipeSummary.replaceChildren();
    for (const [title, names] of [["빌드 의존성", option.dataset.build], ["런타임 의존성", option.dataset.runtime]]) {
      const line = document.createElement("p");
      const label = document.createElement("strong");
      label.textContent = title;
      line.append(label, "  " + (names || "없음"));
      recipeSummary.append(line);
    }
  }
  select.addEventListener("change", showRecipe);
  showRecipe();
}

const capacity = document.getElementById("tl-capacity");
if (capacity) {
  capacity.hidden = false;
  const input = capacity.querySelector("input");
  const output = capacity.querySelector("output");
  input.addEventListener("input", () => {
    const left = Number(capacity.dataset.free) / 1024 ** 3 - input.valueAsNumber;
    output.textContent = input.validity.valid ?
      Math.abs(left).toFixed(2) + (left < 0 ? " GiB 부족" : " GiB 남음") : "0.1 GiB 단위로 입력하세요.";
    output.classList.toggle("bad", left < 0);
  });
}

function setupRecipeComparison(root) {
  const files = [...root.querySelectorAll("input[type=file]")];
  const filter = root.querySelector("input[type=checkbox]");
  const message = root.querySelector("[role=status]");
  const target = root.querySelector(".tl-table-scroll");
  const recipes = [...document.querySelectorAll("#tl-recipes tr")].filter(row => row.querySelector("td b"));
  root.hidden = false;
  let revision = 0;
  let indexes;

  function show() {
    if (!indexes) return;
    const table = document.createElement("table");
    const header = table.createTHead().insertRow();
    for (const title of ["패키지", "소스 레시피", "빌드 후보", "운영 공개본", "비교 결과"]) {
      const th = document.createElement("th");
      th.textContent = title;
      th.scope = "col";
      header.append(th);
    }
    const body = table.createTBody();
    for (const recipe of recipes) {
      const name = recipe.querySelector("td b").textContent;
      const source = recipe.cells[1].textContent;
      const [build, live] = indexes.map(index => index.packages.get(name));
      const version = item => item ? item.version + "-" + item.release : "없음";
      const differences = [];
      if (!build || !live) differences.push("인덱스 누락");
      if (build && source !== version(build)) differences.push("소스·후보 버전 차이");
      if (build && live && version(build) !== version(live)) differences.push("후보·운영 버전 차이");
      if (build && live && build.sha256 !== live.sha256) differences.push("SHA 차이");
      if (filter.checked && !differences.length) continue;
      const row = body.insertRow();
      row.insertCell().textContent = name;
      row.insertCell().textContent = source;
      for (const item of [build, live]) {
        const cell = row.insertCell();
        cell.textContent = version(item);
        if (!item) continue;
        const details = document.createElement("details");
        const summary = document.createElement("summary");
        summary.textContent = item.sha256.slice(0, 12);
        const hash = document.createElement("code");
        hash.textContent = item.sha256;
        details.append(summary, hash);
        cell.append(details);
      }
      row.insertCell().textContent = differences.join(" · ") || "일치";
    }
    labelMobileRows(table);
    target.replaceChildren(table);
    message.textContent = "레시피 " + recipes.length + "개 중 " + body.rows.length + "개 표시";
  }
  filter.addEventListener("change", show);
  async function loadIndexes() {
    const id = ++revision;
    indexes = null;
    target.replaceChildren();
    message.textContent = "빌드 후보와 운영 공개본 파일을 모두 선택하세요.";
    if (files.some(input => !input.files.length)) return;
    message.textContent = "인덱스 확인 중…";
    try {
      const pair = await Promise.all(files.map(input => readConsoleIndex(input.files[0])));
      if (id !== revision) return;
      indexes = pair;
      show();
    } catch (error) {
      if (id === revision) message.textContent = "파일 형식과 중복 패키지를 확인하세요. x86_64 인덱스가 필요합니다.";
    }
  }
  files.forEach(input => input.addEventListener("change", loadIndexes));
}
document.querySelectorAll(".tl-compare").forEach(setupRecipeComparison);

// Preserve original tables, form controls and live log updates on small screens.
function labelMobileRows(table) {
  const first = table.rows[0];
  if (!first || first.cells.length < 2 || ![...first.cells].every(cell => cell.tagName === "TH")) return;
  if (table.querySelector("[colspan],[rowspan],form,input,button,select,textarea") || table.closest("[data-job-id]")) return;
  table.classList.add("tl-responsive");
  for (const row of [...table.rows].slice(1)) {
    [...row.cells].forEach((cell, index) => {
      cell.dataset.label = first.cells[index]?.textContent.trim() || "";
    });
  }
}
document.querySelectorAll(".tl-content table").forEach(labelMobileRows);

// Only collect inputs that apply to the selected candidate path.
for (const form of document.querySelectorAll("form.ki2-pipeline")) {
  const mode = form.elements.mode;
  const update = () => {
    const visible = {
      base: mode.value !== "kubernetes",
      packages: ["build","full","upgrade"].includes(mode.value),
      commit: !["iso","upgrade"].includes(mode.value),
      profile: ["full","iso"].includes(mode.value)
    };
    for (const [key, enabled] of Object.entries(visible)) {
      const field = form.elements[key];
      field.closest("label").hidden = !enabled;
      field.disabled = !enabled;
      field.required = enabled;
    }
  };
  mode.addEventListener("change", update);
  update();
}

const releaseSpace = document.getElementById("storage-release");
if (releaseSpace) {
  fetch("/api/releases/storage", {cache:"no-store"}).then(response => {
    if (!response.ok) throw Error();
    return response.json();
  }).then(rows => {
    if (!Array.isArray(rows) || !rows.length) throw Error();
    const same = releaseSpace.dataset.ledger && rows.every(row => row.ledger_id === releaseSpace.dataset.ledger);
    releaseSpace.textContent = same ? "컴파일러와 릴리즈 워커의 예약 폴더 일치" : "공유 예약 미확인 · 두 워커의 경로를 확인하세요.";
    for (const row of rows) {
      const line = document.createElement("p");
      const size = bytes => (bytes / 1024 ** 3).toFixed(2) + " GiB";
      line.textContent = "릴리즈 워커 · " + row.volume + " · " + row.roles.join(" / ") + " · 여유 " + size(row.free) +
        " / " + size(row.total) + " · 예약 " + size(row.other);
      releaseSpace.append(line);
    }
  }).catch(() => { releaseSpace.textContent = "릴리즈 워커의 저장 공간을 확인할 수 없습니다."; });
}
