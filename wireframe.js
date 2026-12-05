"use strict";

const select = (selector) => document.querySelector(selector);
const home = select("#home");
const thread = select("#thread");
const dialog = select("#detail");
const dialogBody = select("#dialog-body");
const entry = select("#entry");
const reply = select("#reply");
const chatScroll = select("#chat-scroll");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
let pendingReply = null;

const icons = {
  file: '<path d="M6 3h7l5 5v13H6z"/><path d="M13 3v6h5M9 13h6m-6 3h5"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>'
};

function icon(name) {
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + icons[name] + '</svg>';
}

document.querySelectorAll("[data-icon]").forEach(node => { node.innerHTML = icon(node.dataset.icon); });

const sources = {
  r63: {
    name: "Регламент R63", version: 1, color: "blue",
    rule: "Общий срок — раз в",
    explanation: "По общему правилу «Кедр» проверяют раз в год. В пункте p12 сказано, где искать исключения. Для версии Б нужно открыть приложение P84.",
    sections: {
      p12: "Объект Кедр. Интервал контроля: 12 месяцев. Исключения: приложение P84."
    }
  },
  d17: {
    name: "Инструкция D17", version: 2, color: "pink",
    rule: "В инструкции — раз в",
    explanation: "Оба пункта относятся к одной версии изделия «Кедр». В документах её называют «исполнение Б». Один пункт предписывает проверку раз в два года, другой — раз в полтора. Сверьте их с приложением P84.",
    sections: {
      p41: "Объект Кедр. Исполнение Б. Интервал контроля: 24 месяца. Основание: регламент R63.",
      p46: "Объект Кедр. Исполнение Б. Интервал контроля: 18 месяцев. Основание: регламент R63."
    }
  },
  p84v3: {
    name: "Приложение P84", version: 3, color: "green",
    explanation: "В этой версии приложения для исполнения Б указаны 18 месяцев. В инструкции D17 такой срок уже стоит в пункте p46. В пункте p41 указаны 24 месяца.",
    sections: {
      p73: "Объект Кедр. Для исполнения Б интервал контроля: 18 месяцев."
    }
  },
  p84v4: {
    name: "Приложение P84", version: 4, color: "green",
    explanation: "В предыдущей редакции срок для исполнения Б составлял 18 месяцев. В этой его увеличили до 24. Теперь в инструкции D17 нужно исправить пункт p46.",
    sections: {
      p73: "Объект Кедр. Для исполнения Б интервал контроля: 24 месяца."
    }
  },
  r42: {
    name: "Регламент R42", version: 4, color: "blue",
    rule: "Общий срок — раз в",
    explanation: "Регламент задаёт общий срок для «Инея» и отсылает к приложению P16 за исключениями. Этого файла в комплекте нет. Чтобы подтвердить срок для версии Г, запросите приложение.",
    sections: {
      p92: "Объект Иней. Интервал контроля: 8 месяцев. Исключения: приложение P16."
    }
  },
  d53: {
    name: "Инструкция D53", version: 7, color: "pink",
    rule: "В инструкции — раз в",
    explanation: "Для «Инея» в исполнении Г здесь записано 8 месяцев. Такой же срок стоит в регламенте. Проверьте приложение P16, прежде чем согласовать срок: там может быть особое правило для этой версии изделия.",
    sections: {
      p31: "Объект Иней. Исполнение Г. Интервал контроля: 8 месяцев. Основание: регламент R42."
    }
  }
};

let stage = "start";
let verdict = "";
let frostReferred = false;
let packAttached = false;
let dialogOrigin = null;
let returnToFiles = false;
let finishDeparture = null;

let readerKey = "d17";
let sourceOrigin = null;
const notices = [];
const checkNewEdition = "Проверить новую редакцию P84";

function setView(view) {
  select("#chat").dataset.view = view;
  document.querySelectorAll(".workspace-nav [data-view]").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.view === view));
  });
}

function hasRevision() {
  return stage === "revised" || stage === "missing";
}

function inFrostPack(key) {
  return key === "d53" || key === "r42";
}

function renderLibrary() {
  const frost = inFrostPack(readerKey);
  const keys = frost ? ["d53", "r42"] : ["d17", "r63", hasRevision() ? "p84v4" : "p84v3"];
  const pack = frost ? "Иней" : "Кедр";
  select("#file-count").textContent = keys.length;
  select("#pack-line").innerHTML = stage === "missing"
    ? '<select id="library-pack" aria-label="Комплект документов"><option>Кедр</option><option>Иней</option></select>'
    : 'Комплект «' + pack + '»';
  if (stage === "missing") select("#library-pack").value = pack;
  select("#library-list").innerHTML = keys.map(key => {
    const sameDocument = sources[key].name === sources[readerKey].name;
    const displayedKey = sameDocument ? readerKey : key;
    const doc = sources[displayedKey];
    return `<button type="button" class="library-file" data-source="${displayedKey}" aria-current="${sameDocument}">
      <span class="doc-icon ${doc.color}"><span class="icon">${icon("file")}</span></span>
      <span><strong>${doc.name}</strong><small>Редакция ${doc.version}${displayedKey === "p84v3" && hasRevision() ? " · прежняя" : ""}</small></span></button>`;
  }).join("");
  select("#library-actions").innerHTML = stage === "decided" ? action("revision", checkNewEdition) : "";
}

function readerExplanation(key) {
  if (key === "d17" && hasRevision()) {
    return "По редакции 4 приложения P84 версию Б «Кедра» проверяют каждые 24 месяца. В p46 замените 18 месяцев на 24. В p41 срок уже верный.";
  }
  if (key === "d17" && (stage === "analyzed" || stage === "decided")) {
    return "По редакции 3 приложения P84 версию Б «Кедра» проверяют каждые 18 месяцев. В p41 замените 24 месяца на 18. В p46 срок уже верный.";
  }
  return sources[key].explanation;
}

function readingPoints(doc, selectedId, expandQuote) {
  return Object.entries(doc.sections).map(([id, quote]) => {
    const selected = id === selectedId;
    const interval = quote.match(/\d+ месяц(?:а|ев)?/);
    const wording = interval ? `<p>${doc.rule || "Проверять раз в"} <mark>${interval[0]}</mark></p>` : "";
    return `<section class="reading-point${selected ? " is-cited" : ""}" data-point="${id}" tabindex="-1" aria-label="Пункт ${id}">
      <span class="point-code">Пункт ${id}</span>${wording}
      <details class="point-quote"${(selected && expandQuote) || !interval ? " open" : ""}>
        <summary>Точная цитата<span class="sr-only"> из пункта ${id}</span></summary>
        <blockquote>${quote}</blockquote>
      </details></section>`;
  }).join("");
}

function renderReader(key, section) {
  const doc = sources[key];
  readerKey = key;
  const readerSection = section || Object.keys(doc.sections)[0];
  const versions = doc.name === "Приложение P84" && hasRevision()
    ? `<label class="reader-switch">Версия приложения <select id="reader-version"><option value="p84v3">Редакция 3 · прежняя</option><option value="p84v4">Редакция 4 · новая</option></select></label>`
    : "";
  select("#reader-content").innerHTML = `<article class="reader-sheet">
    <div class="paper-meta">Комплект «${inFrostPack(key) ? "Иней" : "Кедр"}» <span>·</span> Редакция ${doc.version}</div>
    <h3>${doc.name}</h3>
    <p class="paper-explanation">${readerExplanation(key)}</p>
    ${readingPoints(doc, readerSection, Boolean(section))}</article>${versions}`;
  if (versions) select("#reader-version").value = key;
  renderLibrary();
}

function openReader(key, section, origin) {
  sourceOrigin = origin;
  renderReader(key, section);
  setView("reader");
  const point = select("#reader-content .is-cited");
  point.focus({preventScroll:true});
  point.scrollIntoView({block:"nearest"});
}

function returnFromReader() {
  const fromLibrary = sourceOrigin?.classList.contains("library-file");
  setView(fromLibrary ? "library" : "conversation");
  const back = fromLibrary ? select('.library-file[aria-current="true"]') : sourceOrigin;
  (back?.isConnected ? back : reply).focus({preventScroll:true});
}

function renderNotices() {
  const count = notices.filter(item => !item.read).length;
  const badge = select("#alert-count");
  badge.hidden = count === 0;
  badge.textContent = count;
  select("#bell").setAttribute("aria-label", count ? "Уведомления, непрочитанных: " + count : "Уведомления");
  select("#notice-list").innerHTML = notices.length ? notices.map(item =>
    `<button class="notice-item${item.read ? "" : " unread"}" data-notice="${item.point}">
    <strong>Инструкция D17 · ${item.point}</strong><span class="notice-message">${item.message}</span>
    <span class="notice-time">Кедр · ${item.time}</span></button>`).join("")
    : '<p class="notice-empty">Уведомлений пока нет. Здесь появятся пункты, которые нужно проверить заново после обновления документов.</p>';
}

function reportRevision() {
  const time = new Intl.DateTimeFormat("ru", {hour:"2-digit", minute:"2-digit"}).format(new Date());
  notices.unshift(
    {point:"p41", message:"Теперь 24 месяца — верный срок. Откройте пункт, чтобы увидеть, почему прежняя правка больше не нужна.", time, read:false},
    {point:"p46", message:"В инструкции осталось 18 месяцев. По новой редакции приложения P84 нужно 24. Откройте пункт для сверки.", time, read:false}
  );
  renderNotices();
}

function openNotice(point) {
  const item = notices.find(note => note.point === point);
  const card = document.getElementById("review-" + point);
  if (!item || !card) return;
  if (card.closest(".answer").hidden) finishReply();
  select("#notices").hidePopover();
  renderReader("d17", point);
  setView("conversation");
  card.scrollIntoView({block:"center"});
  card.focus({preventScroll:true});
  item.read = true;
  renderNotices();
}

select("#notices").addEventListener("toggle", event => {
  select("#bell").setAttribute("aria-expanded", String(event.newState === "open"));
});
select("#document-reader").addEventListener("keydown", event => {
  if (event.key === "Escape") { event.preventDefault(); returnFromReader(); }
});
document.addEventListener("change", event => {
  if (event.target.id === "library-pack") {
    renderReader(event.target.value === "Иней" ? "d53" : "d17");
    select("#library-pack").focus();
  } else if (event.target.id === "reader-version") {
    renderReader(event.target.value, "p73");
    select("#reader-version").focus();
  }
});

function fileTile(key) {
  const doc = sources[key];
  const sections = Object.keys(doc.sections).join(", ");
  return `<button class="doc-tile" data-source="${key}">
    <span class="doc-icon ${doc.color}"><span class="icon">${icon("file")}</span></span>
    <span class="doc-info"><strong>${doc.name}</strong><small>Редакция ${doc.version} · ${sections}</small></span>
    <span class="tile-arrow" aria-hidden="true">↗</span></button>`;
}

function cite(key, section) {
  const doc = sources[key];
  const point = section.replace(/^p(?=\d)/, "");
  return `<button class="cite" data-source="${key}" data-section="${section}" title="Открыть цитату из документа"><span class="icon" aria-hidden="true">${icon("file")}</span><span class="cite-label"><strong>${doc.name}</strong><span>Пункт ${point} · Редакция ${doc.version}</span></span></button>`;
}

function action(name, label, primary = false) {
  return `<button class="action${primary ? " primary" : ""}" data-action="${name}">${label}</button>`;
}

function openDialog(kicker, title, content) {
  select("#dialog-kicker").textContent = kicker;
  select("#dialog-title").textContent = title;
  dialogBody.innerHTML = content;
  if (!dialog.open) {
    dialogOrigin = document.activeElement;
    dialog.showModal();
  }
  dialog.scrollTop = 0;
  select("#close-detail").focus();
}

function showFiles() {
  if (!select("#chat").hidden) {
    setView("library");
    select('.library-file[aria-current="true"]').focus();
    return;
  }
  returnToFiles = true;
  const next = packAttached ? "" : '<div class="actions">' + action("attach", "Прикрепить 3 документа", true) + '</div>';
  openDialog("Документы для демо", "Комплект «Кедр»",
    '<p class="dialog-copy">В инструкции записан срок проверки изделия. Регламент задаёт общее правило, а приложение уточняет его для отдельных версий «Кедра». Откройте любой файл, чтобы прочитать нужные пункты. При первом сообщении Lumo получит все три документа.</p>' +
    ["d17", "r63", "p84v3"].map(fileTile).join("") + next);
}

function showSource(key, section, origin) {
  if (!select("#chat").hidden) {
    openReader(key, section, origin);
    return;
  }
  const doc = sources[key];
  const points = readingPoints(doc, section || Object.keys(doc.sections)[0], true);
  openDialog("Источник · редакция " + doc.version, doc.name,
    `<p class="paper-explanation">${readerExplanation(key)}</p>` + points +
    (returnToFiles ? action("files", "К списку файлов") : action("close", select("#chat").hidden ? "К вопросу" : "Вернуться в чат")));
}

dialog.addEventListener("close", () => {
  if (dialog.open) return;
  returnToFiles = false;
  if (document.activeElement !== document.body && !dialog.contains(document.activeElement)) return;
  if (dialogOrigin?.isConnected && !dialogOrigin.disabled) dialogOrigin.focus({ preventScroll: true });
  else if (!select("#chat").hidden) reply.focus({ preventScroll: true });
});
select("#close-detail").onclick = () => dialog.close();
dialog.addEventListener("click", event => {
  if (event.target !== dialog) return;
  const box = dialog.getBoundingClientRect();
  if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
});

function userSays(text) {
  finishReply();
  const bubble = document.createElement("p");
  bubble.className = "user-message";
  bubble.textContent = text;
  thread.append(bubble);
}

function scrollToReply(message) {
  if (!chatScroll.clientHeight) return;
  const top = message.getBoundingClientRect().top - chatScroll.getBoundingClientRect().top + chatScroll.scrollTop;
  chatScroll.scrollTop = top - 60;
}

function finishReply() {
  if (!pendingReply) return;
  const {message, timer, scrollTop} = pendingReply;
  pendingReply = null;
  clearTimeout(timer);
  const follow = Math.abs(chatScroll.scrollTop - scrollTop) < 2;
  message.querySelector(".typing-dots").remove();
  message.querySelector(".answer").hidden = false;
  if (follow) scrollToReply(message);
}

function agentSays(content) {
  const message = document.createElement("article");
  message.className = "agent-message";
  message.innerHTML = '<div class="speaker">Lumo</div><div class="answer">' + content + '</div>';
  if (!reducedMotion.matches) {
    message.querySelector(".answer").hidden = true;
    message.querySelector(".speaker").insertAdjacentHTML("beforeend",
      '<span class="typing-dots"><span class="sr-only"> готовит ответ</span><i></i><i></i><i></i></span>');
  }
  thread.append(message);
  scrollToReply(message);
  if (!reducedMotion.matches) {
    pendingReply = {message, scrollTop: chatScroll.scrollTop, timer: setTimeout(finishReply, 540)};
  }
}

reducedMotion.addEventListener("change", () => {
  if (reducedMotion.matches) {
    finishReply();
    select("#reply-send svg").getAnimations().forEach(animation => animation.cancel());
  }
});

function retireActions(names) {
  for (const name of names) {
    thread.querySelectorAll('[data-action="' + name + '"]').forEach(button => button.remove());
  }
}

// Results from expert-review-v1 for the bundled demo snapshots.
const reviewThreshold = 0.60;
const dateConflictScore = 0.45;
const missingSourceScore = 0.70;
const formatScore = value => value.toLocaleString("ru-RU", {minimumFractionDigits: 2, maximumFractionDigits: 2});

function reviewAdvice(score, explanation, savedTitle) {
  const recommendation = score >= reviewThreshold ? "Рекомендую передать эксперту" : "Рекомендую принять правку";
  return `<div class="review-advice">
    <h3>${savedTitle || recommendation}</h3><p>${explanation}</p>
    <p class="review-score">Насколько нужен эксперт — <strong>${formatScore(score)} из 1</strong>.
      При <strong>${formatScore(reviewThreshold)}</strong> и выше Lumo рекомендует передать пункт специалисту.</p>
    <details class="score-help"><summary>Как читать эту шкалу?</summary>
      <p>Lumo называет эту оценку индексом участия эксперта. Чем ближе число к 1, тем нужнее проверка специалиста. Если пункты совпадают и источник проверен, оценка равна 0. Если сроки расходятся, но в документе есть прямое указание, оценка равна ${formatScore(dateConflictScore)}. Если нужного документа нет, она поднимается как минимум до ${formatScore(missingSourceScore)}.</p>
    </details>
  </div>`;
}

function cedarAdvice() {
  const reason = "В пункте p73 приложения P84 прямо указаны и версия изделия, и срок.";
  if (stage === "decided") {
    return reviewAdvice(dateConflictScore, reason + " Именно на этот пункт опиралось предложение заменить 24 месяца на 18.", "Почему была предложена правка");
  }
  return reviewAdvice(dateConflictScore, reason + " «Принять правку» сохранит ваше решение заменить 24 месяца на 18. «Передать эксперту» сохранит вопрос, если вы хотите перепроверить вывод.");
}

function frostAdvice() {
  const reason = "Без P16 я не могу проверить, есть ли особое правило для версии Г.";
  if (frostReferred) return reviewAdvice(missingSourceScore, reason + " Вопрос об этом сроке уже сохранён в демо.", "Почему пункт передан эксперту");
  return reviewAdvice(missingSourceScore, reason + " Кнопка «Передать эксперту» сохранит вопрос вместе с двумя пунктами, которые мы уже проверили.");
}

function revisionAdvice() {
  return `<p>Для пункта p41 оценка участия эксперта — ${formatScore(0)}: сроки совпали. Для пункта p46 — ${formatScore(dateConflictScore)}: сроки разные, но новый срок прямо указан в приложении. Обе оценки ниже ${formatScore(reviewThreshold)}, поэтому редактор может принять решение сам.</p>`;
}

function cedarActions() {
  return '<div class="actions decision-actions">' + action("accept", "Принять правку", true) + action("defer", "Передать эксперту") + '</div>';
}

function analyzeInitial() {
  stage = "analyzed";
  renderReader("p84v3","p73");
  retireActions(["analyze"]);
  agentSays(`<h2>«Кедр» в исполнении Б проверяют каждые 18 месяцев</h2>
    <p>Исполнение Б — одна из версий изделия «Кедр». Общее правило для «Кедра» — проверка раз в год. В приложении P84 для версии Б указан особый срок — раз в полтора года.</p>
    <div class="evidence-card redline-card"><small>Инструкция D17 · пункт 41 · Важность правки: средняя</small>
    <dl class="redline-values"><div><dt>Сейчас в инструкции</dt><dd>24 месяца</dd></div>
    <div class="new-value"><dt>Как должно быть</dt><dd>18 месяцев</dd></div></dl>
    <p>Если оставить 24 месяца, следующую проверку назначат на полгода позже положенного.</p>
    <div class="citations">${cite("d17","p41")}${cite("r63","p12")}${cite("p84v3","p73")}</div></div>
    <details class="related-finding"><summary>В пункте 46 срок верный — 18 месяцев</summary>
    <p>Пункт 73 приложения P84 (ред. 3) подтверждает срок из инструкции. Его можно оставить.</p>
    <div class="citations">${cite("d17","p46")}${cite("r63","p12")}${cite("p84v3","p73")}</div></details>
    ${cedarAdvice()}
    ${cedarActions()}`);
}

function recordDecision(accept) {
  if (stage !== "analyzed") return;
  stage = "decided";
  renderLibrary();
  verdict = accept ? "Правка принята" : "Передано эксперту";
  retireActions(["accept", "defer"]);
  userSays(accept ? "Принимаю правку для p41." : "Передаю p41 эксперту.");
  const decision = accept ? "В демо сохранено ваше решение заменить 24 месяца на 18 в пункте p41 инструкции D17. Основание — пункт p73 редакции 3 приложения P84."
    : "В демо сохранён вопрос эксперту: действует ли редакция 3 приложения P84 для этого «Кедра» в исполнении Б? К вопросу приложены спорный пункт инструкции и пункт приложения со сроком.";
  agentSays(`<h2>${verdict}</h2><p>${decision}</p>
    ${accept ? "" : '<div class="citations">' + cite("d17","p41") + cite("p84v3","p73") + '</div>'}
    <p>Теперь доступна редакция 4 — более новая версия того же приложения. Сравните её с инструкцией, чтобы узнать, действует ли прежнее решение.</p>
    <div class="actions">${action("revision", checkNewEdition, true)}</div>`);
}

function revise() {
  if (stage !== "decided") return;
  if (dialog.open) dialog.close();
  stage = "revised";
  setView("conversation");
  renderReader("p84v4", "p73");
  retireActions(["revision"]);
  userSays("Прикладываю P84, редакция 4. Какие решения изменились?");
  agentSays(`<h2>Новый срок для исполнения Б — 24 месяца</h2><p>В редакции 4 приложения P84 интервал между проверками увеличили с 18 до 24 месяцев. Я заново сверил с ним оба пункта исходной инструкции D17.</p>
    <div class="evidence-card alert-target" tabindex="-1" id="review-p41" aria-label="Новый вывод для пункта p41 инструкции D17"><small>Инструкция D17 · пункт p41</small><div class="verdict">Оставить 24 месяца</div>
    <p>В инструкции уже стоят 24 месяца. Ваше прежнее решение «${verdict}» относилось к редакции 3. Теперь сокращать срок до 18 месяцев не нужно.</p><div class="citations">${cite("d17","p41")}</div></div>
    <div class="evidence-card alert-target" tabindex="-1" id="review-p46" aria-label="Новый вывод для пункта p46 инструкции D17"><small>Инструкция D17 · пункт p46</small><div class="verdict">Заменить <del>18</del> на <mark>24 месяца</mark></div>
    <p>Здесь остались 18 месяцев. Этот срок подходил для редакции 3, а по новой редакции проверку проводят раз в два года.</p><div class="citations">${cite("d17","p46")}</div></div>
    <div class="section-label">Открыть пункт p73 в прежней и новой версиях приложения</div><div class="citations">${cite("p84v3","p73")}${cite("p84v4","p73")}</div>
    ${revisionAdvice()}
    <div class="actions">${action("missing", "Проверить комплект «Иней»", true)}</div>`);
  reportRevision();
}

function checkMissing() {
  if (stage !== "revised") return;
  stage = "missing";
  setView("conversation");
  renderReader("d53","p31");
  retireActions(["missing"]);
  select("#set-caption").textContent = "Учебный комплект «Иней»";
  userSays("Проверим комплект «Иней». Можно оставить 8 месяцев?");
  agentSays(`<h2>Чтобы подтвердить срок проверки, нужно приложение P16</h2><p>На этот раз проверяем другое изделие — «Иней» в исполнении Г. И инструкция D53, и регламент R42 указывают 8 месяцев. Но в пункте p92 регламент отсылает к приложению с исключениями для отдельных версий.</p>
    <div class="evidence-card"><small>В комплекте не хватает документа</small><div class="verdict">Приложение P16</div><p>Вопрос для эксперта: можно ли проверять «Иней» в исполнении Г каждые 8 месяцев или в приложении для него указан другой срок?</p>
    <div class="citations">${cite("d53","p31")}${cite("r42","p92")}</div></div>
    ${frostAdvice()}
    <div class="actions decision-actions">${action("refer-frost", "Передать эксперту", true)}${action("files", "Посмотреть комплект")}</div>
    <div class="actions">${action("restart", "Пройти демо сначала")}</div>`);
}

function referFrost() {
  if (stage !== "missing" || frostReferred) return;
  frostReferred = true;
  retireActions(["refer-frost"]);
  userSays("Передаю эксперту вопрос о сроке для исполнения Г.");
  agentSays(`<h2>Вопрос эксперту сохранён в демо</h2>
    <p>К вопросу приложены пункт p31 инструкции D53 и пункт p92 регламента R42. Чтобы закончить сверку, специалисту понадобится действующая редакция P16. Срок в 8 месяцев пока ждёт подтверждения.</p>
    <div class="citations">${cite("d53","p31")}${cite("r42","p92")}</div>`);
}

function answerQuestion(text) {
  userSays(text);
  if (stage === "start") stage = "ready";
  const asksAboutReview = /эксперт|скоринг|\bscore\b|(?:^|\s)скор(?:[.,?!\s]|$)|индекс|балл|порог|почему|обоснован/i.test(text);
  if (stage === "ready" && (asksAboutReview || /срок|месяц|свер|сравн|инструкц|документ|исполнени|кедр|проверь|проверить|p41/i.test(text))) {
    analyzeInitial();
    return;
  }
  if (asksAboutReview) {
    if (stage === "missing") {
      retireActions(["refer-frost"]);
      const next = frostReferred ? "" : '<div class="actions decision-actions">' + action("refer-frost","Передать эксперту",true) + '</div>';
      agentSays(frostAdvice() + '<div class="citations">' + cite("r42","p92") + '</div>' + next);
    } else if (stage === "revised") {
      agentSays(revisionAdvice() + '<div class="citations">' + cite("p84v4","p73") + '</div>');
    } else {
      retireActions(["accept", "defer"]);
      agentSays(cedarAdvice() + '<div class="citations">' + cite("p84v3","p73") + '</div>' + (stage === "analyzed" ? cedarActions() : ""));
    }
    return;
  }
  if (stage === "ready") {
    agentSays(`<h2>Как часто нужно проверять «Кедр»?</h2>
      <p>Сверим срок для одной версии изделия — исполнения Б. В инструкции для неё указаны 24 месяца, а общее правило в регламенте — раз в год.</p>
      <div class="case-options">
        <button class="source-summary" data-source="d17" data-section="p41"><span>Инструкция D17 · p41</span><strong>24 месяца</strong></button>
        <button class="source-summary" data-source="r63" data-section="p12"><span>Регламент R63 · p12</span><strong>12 месяцев</strong></button>
      </div><p>Регламент разрешает исключения. Проверим в приложении P84, есть ли отдельный срок для версии Б.</p>
      <div class="actions">${action("analyze", "Проверить срок", true)}</div>`);
    return;
  }
  if (stage === "analyzed") {
    retireActions(["accept", "defer"]);
    agentSays('<p>В пункте p73 указан срок для исполнения Б. Откройте цитату или выберите, что сделать с пунктом p41.</p><div class="citations">' + cite("p84v3","p73") + '</div>' + cedarActions());
    return;
  }
  const next = {
    decided: ["Для приложения P84 вышла редакция 4. Сравните с ней инструкцию и проверьте, по-прежнему ли нужна правка.", "revision", checkNewEdition],
    revised: ["По редакции 4 верен срок в 24 месяца. Дальше можно проверить документы другого изделия — «Инея».", "missing", "Проверить комплект «Иней»"],
    missing: ["Откройте список документов «Инея», чтобы увидеть, какие источники уже проверены. Для окончательного решения ещё нужно приложение P16.", "files", "Посмотреть комплект"]
  }[stage];
  const evidence = stage === "revised" ? cite("p84v4","p73") : "";
  agentSays('<p>' + next[0] + '</p><div class="actions">' + evidence + action(next[1], next[2], true) + '</div>');
}

function runOffscreen(from) {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  if (reduced.matches || !Element.prototype.animate) {
    home.hidden = true;
    home.classList.remove("departing");
    return;
  }

  const rig = select(".mascot-rig");
  const runner = select(".runner-body");
  const tracks = [];
  const duration = 1360;
  const runningWidth = Math.min(from.width * .78, innerWidth * .6, innerHeight * .58);
  const scale = runningWidth / from.width;
  // The feet extend below the torso. Plant them on the same baseline throughout the run.
  const baseline = innerHeight - 12 - from.height * scale * .15;
  const settleY = baseline - from.bottom;
  const exitX = innerWidth + runningWidth * .6 + 24 - (from.left + from.width / 2);
  home.style.setProperty("--start-x", from.left + "px");
  home.style.setProperty("--start-y", from.top + "px");
  home.style.setProperty("--start-width", from.width + "px");

  function play(node, frames) {
    const track = node.animate(frames, {duration, fill: "both"});
    tracks.push(track);
    return track;
  }

  function pose(offset, x, y, size, lean) {
    return {offset, transform: `translate(${x}px,${y}px) rotate(${lean}deg) scale(${size})`};
  }

  const route = [pose(0, 0, 0, 1, 0), pose(.08, -6, 3, .98, -2), pose(.30, 0, settleY, scale, 0)];
  const steps = 8;
  const lift = Math.min(7, runningWidth * .017);
  for (let step = 1; step <= steps; step++) {
    const progress = step / steps;
    const airborne = step % 2 === 1;
    route.push(pose(.30 + .70 * progress, exitX * progress, settleY - (airborne ? lift : 0), scale, airborne ? -3 : 0));
  }
  const motion = play(rig, route);

  play(select("#entry-form"), [{opacity: 1}, {offset: .11, opacity: 0}, {opacity: 0}]);
  play(select(".paws"), [{opacity: 1}, {offset: .10, opacity: 0}, {opacity: 0}]);
  play(select("#hero-mascot"), [
    {offset: 0, opacity: 1, transform: "perspective(900px) rotateY(0deg)"},
    {offset: .09, opacity: 1, transform: "perspective(900px) rotateY(12deg)"},
    {offset: .23, opacity: 0, transform: "perspective(900px) rotateY(76deg)"},
    {offset: 1, opacity: 0}
  ]);
  play(runner, [
    {offset: 0, opacity: 0, transform: "perspective(900px) rotateY(-62deg)"},
    {offset: .15, opacity: 0, transform: "perspective(900px) rotateY(-62deg)"},
    {offset: .29, opacity: 1, transform: "perspective(900px) rotateY(0deg)"},
    {offset: 1, opacity: 1, transform: "none"}
  ]);
  play(select(".run-feet"), [{opacity: 0}, {offset: .17, opacity: 0}, {offset: .29, opacity: 1}, {opacity: 1}]);
  for (const [i, foot] of select(".run-feet").querySelectorAll("i").entries()) {
    const side = i === 0 ? 1 : -1;
    const frames = [{offset: 0, transform: "rotate(0deg)"}];
    for (let step = 0; step <= steps; step++) {
      const angle = (step % 2 === 0 ? 42 : -48) * side;
      frames.push({offset: .30 + .70 * step / steps,
        transform: `rotate(${angle}deg) scaleY(${angle < 0 ? .85 : 1})`});
    }
    play(foot, frames);
  }

  function finish() {
    motion.onfinish = null;
    home.hidden = true;
    home.classList.remove("departing");
    for (const track of tracks) track.cancel();
    for (const prop of ["--start-x", "--start-y", "--start-width"]) home.style.removeProperty(prop);
    reduced.removeEventListener("change", finish);
    window.removeEventListener("pagehide", finish);
    finishDeparture = null;
  }
  finishDeparture = finish;
  reduced.addEventListener("change", finish);
  window.addEventListener("pagehide", finish);
  motion.onfinish = finish;
}


function startChat(text) {
  if (!text || !select("#chat").hidden) return;
  const from = select(".mascot-rig").getBoundingClientRect();
  packAttached = true;
  home.inert = true;
  home.classList.add("departing");
  select("#chat").hidden = false;
  select("#dock").hidden = false;
  document.body.classList.add("in-chat");
  window.scrollTo(0,0);
  renderReader("d17");
  renderNotices();
  setView("conversation");
  answerQuestion(text);
  runOffscreen(from);
  reply.focus({preventScroll:true});
}

function restart() {
  finishDeparture?.();
  if (pendingReply) {
    clearTimeout(pendingReply.timer);
    pendingReply = null;
  }
  dialog.close();
  stage = "start";
  verdict = "";
  frostReferred = false;
  notices.length = 0;
  sourceOrigin = null;
  packAttached = false;
  select("#attach-label").textContent = "Приложить";
  thread.replaceChildren();
  select("#chat").hidden = true;
  select("#dock").hidden = true;
  select("#set-caption").textContent = "Учебный комплект «Кедр»";
  home.inert = false;
  home.hidden = false;
  document.body.classList.remove("in-chat");
  for (const input of [entry, reply]) {
    input.value = "";
    input.dispatchEvent(new Event("input"));
  }
  entry.focus({preventScroll:true});
  window.scrollTo(0,0);
}

function confirmRestart() {
  openDialog("Учебное демо", "Начать новый диалог?", '<p class="dialog-copy">Переписка, решения и уведомления этого демо будут удалены. Вы вернётесь к первому вопросу о «Кедре».</p><div class="actions">' + action("reset", "Начать сначала",true) + action("close","Продолжить диалог") + '</div>');
}

const commands = {
  files: showFiles,
  attach: () => {
    packAttached = true;
    select("#attach-label").textContent = "3 документа";
    dialog.close();
    entry.focus();
  },
  about: () => openDialog("Lumo · Сборщик правок", "Как пройти демо", '<p class="dialog-copy">Вы редактируете инструкцию к изделию «Кедр». В двух пунктах указаны разные сроки проверки. Спросите Lumo, какой срок оставить. Он покажет нужный пункт приложения, а вы решите, принять правку или запросить второе мнение.</p><p class="dialog-copy">Затем выйдет новая версия приложения. Вы увидите, какие решения изменились. Во втором комплекте, «Иней», одного документа не хватает. Там можно подготовить вопрос эксперту.</p><p class="dialog-copy">В демо используются учебные документы. Решения сохраняются в этом диалоге до обновления страницы.</p>' + action("close","К первому вопросу")),
  close: () => dialog.close(),
  analyze: () => {
    if (stage !== "ready") return;
    userSays("Проверь срок для исполнения Б.");
    analyzeInitial();
  },
  accept: () => recordDecision(true),
  defer: () => recordDecision(false),
  revision: revise,
  missing: checkMissing,
  "refer-frost": referFrost,
  restart: confirmRestart,
  reset: restart
};

document.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (button?.dataset.notice) openNotice(button.dataset.notice);
  else if (button?.dataset.view) setView(button.dataset.view);
  else if (button?.dataset.source) showSource(button.dataset.source, button.dataset.section, button);
  else if (button?.dataset.action) commands[button.dataset.action]();
});

function bindComposer(form, input, sendButton, submit) {
  input.addEventListener("input", () => {
    sendButton.disabled = !input.value.trim();
    if (input === reply) {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight,90) + "px";
    }
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      if (!sendButton.disabled) form.requestSubmit();
    }
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    if (input === reply && !reducedMotion.matches && sendButton.animate) {
      const plane = sendButton.querySelector("svg");
      plane.getAnimations().forEach(animation => animation.cancel());
      plane.animate([
        {transform: "translate(0,0) rotate(0)"},
        {transform: "translate(4px,-3px) rotate(-8deg)", offset: .36},
        {transform: "translate(0,0) rotate(0)"}
      ], {duration: 230, easing: "ease-out"});
    }
    submit(text);
    input.value = "";
    input.dispatchEvent(new Event("input"));
  });
}

bindComposer(select("#entry-form"), entry, select("#first-send"), startChat);
bindComposer(select("#reply-form"), reply, select("#reply-send"), answerQuestion);

if (new URLSearchParams(location.search).get("preview") === "chat") {
  startChat("Какой срок проверки у «Кедра»?");
}
