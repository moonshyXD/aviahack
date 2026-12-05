"use strict";
const el = id => document.getElementById(id);
const part = encodeURIComponent;
const labels = {
  norm_limits: "Совместимость норм", norm_priority: "Приоритет нормы", norm_comparison_removed: "Оснований для сравнения больше нет",
  conflict: "Расхождение", compatible: "Совместимо", needs_expert: "Нужно решение",
  dates: "Даты и сроки", numeric: "Числовое значение", units: "Единицы измерения",
  revision: "Редакция", terminology: "Терминология", modality: "Обязательность",
  high: "высокая", medium: "средняя", low: "низкая", review: "уточняет эксперт", info: "информационная",
  decision_changed: "Решение изменилось", evidence_lost: "Утрачено основание",
  instruction_removed: "Пункт удалён", new_finding: "Новая находка", dependency_rechecked: "Основание перепроверено"
};
const nameOf = key => labels[key] || key || "—";
const state = {sets: [], cards: [], files: [], set: "", run: "", selected: "", generation: 0, selection: 0};
let mode = "new", operation = "", proposed = null, busy = false;

function node(tag, text, cls) {
  const element = document.createElement(tag);
  if (text != null) element.textContent = text;
  if (cls) element.className = cls;
  return element;
}
function button(text, fn) {
  const b = node("button", text);
  b.type = "button";
  b.addEventListener("click", () => Promise.resolve(fn()).catch(showError));
  return b;
}
function showError(error) {
  el("feedback").hidden = false;
  el("feedback").textContent = error.message || String(error);
}
async function api(path, method = "GET", data) {
  const headers = data ? {"Content-Type": "application/json"} : {};
  const res = await fetch("/api" + path, {method, headers, body: data ? JSON.stringify(data) : undefined});
  if (!res.ok) {
    let detail = "Ошибка запроса " + res.status;
    try { const json = await res.json(); if (typeof json.detail === "string") detail = json.detail; } catch {}
    throw new Error(detail);
  }
  return res.json();
}
function locationOf(f) {
  const e = f?.evidence?.find(item => item.role === "target_instruction") || f?.evidence?.[0];
  return e ? (e.source_file || e.doc_id) + " · п. " + e.section_id : f?.case_id || "Пункт снят";
}
const formatScore = (value, maximum = 1) => (value * 100 / maximum).toLocaleString("ru-RU", {maximumFractionDigits: maximum === 1 ? 8 : 0});
const reviewReasons = {
  uncertain_authority: "Для выбора между источниками нужно подтвердить приоритет.",
  uncertain_scope: "Условия применения исключения требуют уточнения.",
  uncertain_revision: "Действующая редакция или нужный пункт требуют подтверждения.",
  different_parameter: "Цитаты нормируют разные параметры.",
  insufficient_evidence: "Для решения не хватает применимого основания.",
  wording_interpretation: "Эксперту нужно сверить смысл формулировок."
};
function reviewText(review) {
  const action = review.required ? "Нужно решение эксперта" : "Эксперт не требуется";
  return action + " · индекс " + formatScore(review.score, review.scale_max) + " из 100";
}
function findingBlock(f, title) {
  const block = node("section");
  block.append(node("h3", title));
  if (!f) { block.append(node("p", "Пункт отсутствует в этой редакции.")); return block; }
  block.append(node("span", nameOf(f.verdict), "tag " + f.verdict),
    node("p", f.reason), node("p", [nameOf(f.type), "Критичность: " + nameOf(f.severity),
      "Уверенность: " + nameOf(f.confidence)].join(" · "), "muted"));
  const review = f.expert_review;
  if (review) {
    block.append(node("p", reviewText(review) + " · граница очереди " + formatScore(review.threshold, review.scale_max) + " включительно",
      review.required ? "notice" : "muted"));
    if (review.base_score != null && review.uncertainty_minimum != null) {
      const details = node("details");
      details.append(node("summary", "Как рассчитан балл"), node("p", review.reason_code === "verified_match"
        ? "Совпадение подтверждено, поэтому балл равен нулю."
        : "За тип расхождения — " + formatScore(review.base_score, review.scale_max) + ", минимум при неопределённости — "
          + formatScore(review.uncertainty_minimum, review.scale_max) + ". Берём большее значение."));
      block.append(details);
    }
    if (review.required && reviewReasons[review.reason_code]) block.append(node("p", reviewReasons[review.reason_code]));
    if (review.question) block.append(node("p", review.question));
  } else {
    block.append(node("p", "В этом прогоне индекс участия эксперта не рассчитывался.", "muted"));
  }
  if (f.proposal) block.append(node("p", f.proposal));
  for (const e of f.evidence || []) {
    block.append(node("div", (e.source_file || e.doc_id) + " · п. " + e.section_id + " · ред. " + e.version, "source"));
    if (e.scope_quote) block.append(node("blockquote", e.scope_quote));
    block.append(node("blockquote", e.quote));
  }
  return block;
}
function renderDetail(card) {
  const d = el("detail");
  d.replaceChildren(node("h2", card ? locationOf(card.after || card.before) : "Карточка проверки"));
  if (!card) { d.append(node("p", "Выберите пункт в результатах сверки.")); return; }
  if (card.reason) d.append(node("p", nameOf(card.reason), "notice"));
  if (card.before) d.append(findingBlock(card.before, "До изменения"));
  d.append(findingBlock(card.after, card.reason ? "После изменения" : "Результат"));
}
function renderCards() {
  const target = el("cards"), filter = el("filter").value;
  const list = state.cards.filter(c => {
    const f = c.after || c.before;
    if (filter === "expert") return c.after && (f.expert_review?.required ?? (f.verdict === "needs_expert"));
    return !filter || f?.verdict === filter;
  });
  target.replaceChildren(); el("count").textContent = String(list.length);
  if (!list.length) target.append(node("p", state.run ? "По выбранному фильтру карточек нет." : "Загрузите комплект для первой проверки.", "muted"));
  for (const card of list) {
    const f = card.after || card.before;
    const b = button("", () => selectCard(card.case_id));
    b.classList.toggle("current", card.case_id === state.selected);
    b.append(node("span", nameOf(f?.verdict), "tag " + (f?.verdict || "")),
      node("span", locationOf(f), "card-title"), node("span", nameOf(card.reason || f?.type), "muted"));
    if (f?.expert_review?.required) b.append(node("span", reviewText(f.expert_review), "source"));
    target.append(b);
  }
}
function hashFor(run, id) {
  const p = new URLSearchParams({run});
  if (id) p.set("card", id);
  return "#" + p.toString();
}
async function selectCard(id, update = true) {
  const run = state.run;
  const generation = state.generation;
  const selection = ++state.selection;
  const card = await api("/runs/" + part(run) + "/cards/" + part(id));
  if (state.run !== run || generation !== state.generation || selection !== state.selection) return false;
  state.selected = id;
  renderDetail(card); renderCards();
  if (update) history.replaceState(null, "", hashFor(run, id));
  return true;
}
function coverageGroups(coverage, run) {
  const groups = new Map();
  for (const row of [...(coverage.unprocessed || []), ...(coverage.context_pages || [])]) {
    const name = row.source_file || row.doc_id || "Документ";
    if (!groups.has(name)) {
      const group = node("details");
      group.append(node("summary", name));
      groups.set(name, group);
    }
    const point = row.section_id;
    const label = !point || point === "unverified-document" ? "Документ целиком"
      : /^page-\d+$/.test(point) ? "Страница " + point.slice(5) : "Пункт " + point;
    const item = node("p", label + " · " + row.reason);
    if (run && row.page && row.source_file) {
      const text = node("blockquote");
      const open = button("Открыть страницу " + row.page, async () => {
        const value = await api("/runs/" + part(run) + "/files/" + part(row.source_file) + "/text?page=" + row.page);
        text.textContent = value.text;
      });
      item.append(open, text);
    }
    groups.get(name).append(item);
  }
  return [...groups.values()];
}
async function openRun(set, run, focus = "", update = true) {
  const generation = ++state.generation;
  const [cards, files, meta] = await Promise.all(["/cards", "/files", ""].map(s => api("/runs/" + part(run) + s)));
  if (generation !== state.generation) return false;
  set = meta.set_id || set;
  Object.assign(state, {set, run, selected: "", cards: cards.items, files: files.items});
  el("sets").value = set; el("revise").disabled = !files.items.length;
  el("filter").value = ""; el("matches").hidden = true;
  el("subtitle").textContent = "На дату " + meta.analysis_date;
  const report = meta.report || {}, coverage = report.coverage || {};
  const notes = [...(report.warnings || [])];
  const groups = coverageGroups(coverage, run);
  if (coverage.empty_reason) notes.push(coverage.empty_reason);
  if (meta.index_status === "pending") notes.push("Индекс поиска ожидает синхронизации.");
  el("coverage").hidden = !notes.length && !groups.length;
  el("coverage").replaceChildren(...notes.map(s => node("p", s)), ...groups);
  renderCards(); renderDetail(null);
  if (focus) return selectCard(focus, update);
  if (update) history.replaceState(null, "", hashFor(run));
  return true;
}
async function loadSets() {
  state.sets = (await api("/sets")).items;
  el("sets").replaceChildren(...state.sets.map(s => new Option(s.name, s.set_id)));
}
async function loadAlerts() {
  const {items, unread_count} = await api("/alerts");
  el("badge").textContent = String(unread_count);
  el("badge").hidden = !unread_count;
  el("bell").setAttribute("aria-label", "Уведомления, непрочитанных: " + unread_count);
  el("alerts").replaceChildren();
  for (const a of items) {
    const b = button("", async () => {
      if (!await openRun(a.set_id, a.run_id, a.case_id)) return;
      toggleInbox(false);
      const heading = el("detail").querySelector("h2");
      heading.tabIndex = -1;
      heading.focus();
      await api("/alerts/" + part(a.id) + "/read", "PUT");
      await loadAlerts();
    });
    b.classList.toggle("unread", !a.read_at);
    b.append(node("strong", nameOf(a.reason)), node("div", [a.source_file, a.section_id].filter(Boolean).join(" · ") || a.case_id, "source"));
    const when = node("time", new Date(a.created_at).toLocaleString("ru-RU"));
    when.dateTime = a.created_at;
    b.append(when);
    el("alerts").append(b);
  }
  if (!items.length) el("alerts").append(node("p", "Уведомлений пока нет."));
}
function toggleInbox(open) {
  el("inbox").hidden = !open; el("bell").setAttribute("aria-expanded", String(open));
}
async function showForm(next) {
  mode = next; proposed = null; operation = crypto.randomUUID();
  el("upload-form").reset(); el("preview").hidden = true; el("form-feedback").textContent = "";
  const isNew = mode === "new";
  el("form-title").textContent = isNew ? "Загрузить комплект" : "Новая редакция";
  el("name-row").hidden = !isNew; el("set-name").required = isNew;
  el("old-row").hidden = isNew;
  el("old-file").replaceChildren(...state.files.filter(f => f.collection !== "corpus").map(f => new Option("Заменить " + f.name, f.name)),
    new Option("Добавить отдельный файл поправки и сохранить прежнюю редакцию", ""));
  el("files").multiple = isNew;
  const today = new Date();
  el("as-of").value = new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0,10);
  el("submit").textContent = isNew ? "Запустить сверку" : "Показать последствия";
  el("upload").showModal();
}
async function encodeFile(f) {
  const bytes = new Uint8Array(await f.arrayBuffer());
  let raw = "";
  for (let i = 0; i < bytes.length; i += 8192) raw += String.fromCharCode(...bytes.subarray(i, i + 8192));
  return {name:f.name, content_base64:btoa(raw)};
}
function renderPreview(data) {
  const p = el("preview"); p.hidden = false;
  p.replaceChildren(node("h3","Последствия изменения"));
  for (const warning of data.warnings || []) p.append(node("p", warning, "notice"));
  if (data.coverage) p.append(...coverageGroups(data.coverage));
  if (!data.cards.length) p.append(node("p","В проверенных пунктах изменений решений нет."));
  for (const c of data.cards) {
    const item = node("div", null, "preview-item");
    item.append(node("strong",locationOf(c.after || c.before)), node("div",nameOf(c.reason)));
    for (const [label, f] of [["Было", c.before], ["Станет", c.after]]) {
      item.append(node("p", label + ": " + (f ? nameOf(f.verdict) + ". " + (f.proposal || f.reason) : "Пункта нет")));
      if (f?.expert_review) item.append(node("p", reviewText(f.expert_review), "muted"));
    }
    if (c.after?.expert_review?.question) item.append(node("p", c.after.expert_review.question));
    p.append(item);
  }
}
async function submitForm(e) {
  e.preventDefault(); if (busy) return;
  busy = true; el("submit").disabled = true; el("form-feedback").textContent = "Выполняется сверка…";
  try {
    let done;
    if (mode === "new") {
      const files = await Promise.all(Array.from(el("files").files, encodeFile));
      done = await api("/sets","POST",{operation_id:operation,name:el("set-name").value.trim(),analysis_date:el("as-of").value,files,include_corpus:true});
    } else {
      const base = "/sets/" + part(state.set);
      if (!proposed) {
        const body = {base_run_id:state.run,analysis_date:el("as-of").value,replace_name:el("old-file").value || null,file:await encodeFile(el("files").files[0])};
        const preview = await api(base + "/revision-preview","POST",body);
        renderPreview(preview); proposed = body;
        el("submit").textContent = "Применить редакцию"; el("form-feedback").textContent = ""; return;
      }
      done = await api(base + "/revisions","POST",{...proposed, operation_id:operation});
    }
    await loadSets(); await openRun(done.set_id,done.run_id); await loadAlerts(); el("upload").close();
  } catch (error) { el("form-feedback").textContent = error.message; }
  finally { busy = false; el("submit").disabled = false; }
}
el("upload-form").addEventListener("submit",submitForm);
el("upload-form").addEventListener("input",() => {
  proposed = null; el("preview").hidden = true;
  if (mode === "revision") el("submit").textContent = "Показать последствия";
});
el("create").onclick = () => showForm("new");
el("revise").onclick = () => showForm("revision");
el("close").onclick = () => el("upload").close();
el("filter").onchange = renderCards;
el("sets").onchange = () => {
  const set = state.sets.find(s => s.set_id === el("sets").value);
  if (set) openRun(set.set_id,set.run_id).catch(showError);
};
el("bell").onclick = () => { toggleInbox(el("inbox").hidden); if (!el("inbox").hidden) loadAlerts().catch(showError); };
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !el("inbox").hidden) { toggleInbox(false); el("bell").focus(); }
});
el("search").onsubmit = async e => {
  e.preventDefault(); if (!state.run || !el("query").value.trim()) return;
  const run = state.run;
  try {
    const {items} = await api("/runs/" + part(run) + "/search?q=" + part(el("query").value.trim()));
    if (run !== state.run) return;
    const matches = el("matches"); matches.hidden = false;
    matches.replaceChildren(node("h2","Поиск по документам"),button("Закрыть",() => {matches.hidden = true;}));
    if (!items.length) matches.append(node("p","Совпадений нет."));
    for (const i of items) matches.append(node("h3", [i.source_file || i.doc_id, i.section_id].join(" · ")), node("blockquote",i.text));
  } catch (error) { showError(error); }
};
async function openLocation() {
  const hash = new URLSearchParams(location.hash.slice(1));
  if (hash.get("run")) {
    await openRun("",hash.get("run"),hash.get("card") || "",false);
  } else if (state.sets.length) {
    await openRun(state.sets[0].set_id,state.sets[0].run_id);
  } else renderCards();
}
async function initial() {
  await loadSets(); await loadAlerts();
  window.addEventListener("hashchange", () => openLocation().catch(showError));
  await openLocation();
}
initial().catch(showError);
setInterval(() => { if (!document.hidden) loadAlerts().catch(showError); }, 20000);
