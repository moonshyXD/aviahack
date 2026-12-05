import { newOperationId } from "./operation-id";
import { previewFile, publishFile, submitSet, type Snapshot, type UploadFile } from "./agent";
import { escapeHtml, select } from "./ui";

const panel = select<HTMLDialogElement>("#upload");
const form = select<HTMLFormElement>("#upload-form");
const fields = select<HTMLFieldSetElement>("#upload-fields");
const name = select<HTMLInputElement>("#upload-name");
const date = select<HTMLInputElement>("#upload-date");
const picker = select<HTMLInputElement>("#upload-files");
const list = select("#upload-list");
const fileStatus = select("#upload-file-status");
const status = select("#upload-status");
const submit = select<HTMLButtonElement>("#upload-submit");
const localSubmit = select<HTMLButtonElement>("#upload-local-submit");
const files = new Map<HTMLElement, File>();
const operations = new Map<boolean, string>();
let active: AbortController | undefined;

let base: Snapshot | undefined;
let previewed = false;
const replacement = select<HTMLSelectElement>("#replace-file");

export function openUpload(revision?: Snapshot) {
  const changed = base?.run_id !== revision?.run_id;
  if (changed) {
    list.replaceChildren();
    fileStatus.textContent = "";
    files.clear();
    previewed = false;
    status.textContent = "";
  }
  base = revision;
  select("#upload-title").textContent = base ? "Новая редакция" : "Загрузить комплект";
  select("#replace-field").hidden = !base;
  name.parentElement!.hidden = Boolean(base);
  localSubmit.hidden = Boolean(base);
  picker.multiple = !base;
  if (base) {
    date.value = base.analysis_date;
    replacement.replaceChildren(new Option("Добавить новый документ", ""));
    for (const key of base.report.comparison?.uploads || []) replacement.add(new Option(key, key));
  }
  draftChanged(!changed && !base && Boolean(date.value));
  if (!date.value) {
    const now = new Date();
    date.valueAsDate = new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()));
  }
  panel.showModal();
}

export function attachFiles() {
  openUpload();
  picker.click();
}

function draftChanged(keepLocalOperation = false) {
  operations.delete(true);
  if (!keepLocalOperation) operations.delete(false);
  status.textContent = "";
  previewed = false;
  submit.textContent = base ? "Показать последствия" : "Проверить набор";
  localSubmit.textContent = "Проверить только загруженные файлы";
  submit.disabled = files.size === 0;
  localSubmit.disabled = submit.disabled;
}

function validateBatch(batch: File[]) {
  const all = [...files.values(), ...batch];
  if (base && all.length > 1) return "Для одной редакции выберите один файл.";
  if (all.length > 32) {
    return "Можно загрузить до 32 файлов за одну сверку.";
  }
  if (all.reduce((total, file) => total + file.size, 0) > 16 * 1024 ** 2) {
    return "Суммарный размер файлов превышает 16 МиБ.";
  }
  const names = new Set<string>();
  for (const file of all) {
    if (!/\.(txt|pdf|docx)$/i.test(file.name)) {
      return "Для «" + file.name + "» нужен формат TXT, PDF или DOCX.";
    }
    if (file.size === 0) {
      return "Файл «" + file.name + "» пуст.";
    }
    if (names.has(file.name)) {
      return "Файл «" + file.name + "» уже есть в списке. Удалите прежний файл для замены.";
    }
    names.add(file.name);
  }
}

function addFile(file: File) {
  const row = document.createElement("li");
  const title = escapeHtml(file.name);
  row.innerHTML = '<div class="upload-row"><strong>' + title + '</strong>' +
    '<button type="button" class="upload-remove" aria-label="Удалить ' + title + '">Удалить</button></div>';
  if (/\.pdf$/i.test(file.name)) {
    row.insertAdjacentHTML("beforeend", `<fieldset class="pdf-fields"><legend>Происхождение PDF (по желанию)</legend>
      <label>URL источника<input type="url" name="source_url" pattern="https?://.+" placeholder="https://"></label>
      <label>Время получения (местное)<input type="datetime-local" name="observed_at" step="1"></label></fieldset>`);
  }
  select("button", row).addEventListener("click", () => {
    files.delete(row);
    row.remove();
    fileStatus.textContent = "Файлов в комплекте: " + files.size;
    draftChanged();
    picker.focus();
  });
  list.append(row);
  files.set(row, file);
}

picker.addEventListener("change", () => {
  const batch = Array.from(picker.files || []);
  picker.value = "";
  if (batch.length === 0) {
    return;
  }
  const error = validateBatch(batch);
  if (error) {
    fileStatus.textContent = error + " Выбранная группа не добавлена.";
    return;
  }
  batch.forEach(addFile);
  draftChanged();
  fileStatus.textContent = "Файлов в комплекте: " + files.size;
});

form.addEventListener("input", (event) => {
  if (event.target !== picker) {
    draftChanged();
  }
});

async function encodeFile(row: HTMLElement, file: File): Promise<UploadFile> {
  const content = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Не удалось прочитать «" + file.name + "». Выберите файл заново."));
    reader.onload = () => {
      const url = String(reader.result);
      resolve(url.slice(url.indexOf(",") + 1));
    };
    reader.readAsDataURL(file);
  });
  const result: UploadFile = { name: file.name, content_base64: content };
  const url = row.querySelector<HTMLInputElement>('[name="source_url"]')?.value.trim();
  const time = row.querySelector<HTMLInputElement>('[name="observed_at"]')?.value;
  if (url) {
    result.source_url = url;
  }
  if (time) {
    result.observed_at = new Date(time).toISOString();
  }
  return result;
}

select("#close-upload").addEventListener("click", () => panel.close());
panel.addEventListener("close", () => {
  active?.abort();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (active || files.size === 0) {
    return;
  }
  if (!name.value.trim()) {
    status.textContent = "Введите название комплекта.";
    name.focus();
    return;
  }
  const controller = new AbortController();
  const button = event.submitter === localSubmit ? localSubmit : submit;
  const includeCorpus = button === submit;
  active = controller;
  fields.disabled = true;
  status.textContent = includeCorpus ? "Сверяем документы между собой и с опубликованным корпусом…"
    : "Сверяем загруженные файлы…";
  try {
    const operationId = operations.get(includeCorpus) ?? newOperationId();
    operations.set(includeCorpus, operationId);
    const encoded = await Promise.all(Array.from(files, ([row, file]) => encodeFile(row, file)));
    controller.signal.throwIfAborted();
    if (base && !previewed) {
      const result = await previewFile(base, date.value, encoded[0], replacement.value || null, controller.signal);
      controller.signal.throwIfAborted();
      status.textContent = [result.cards.length ? "Изменения: " + result.cards.map(card =>
        card.case_id + " — " + (card.after?.reason || "пункт снят")).join("; ") : "Выводы не изменились.",
        ...result.warnings].join(" ");
      previewed = true;
      submit.textContent = "Сохранить новую редакцию";
      return;
    }
    const run = base ? await publishFile(base, date.value, encoded[0], replacement.value || null, operationId, controller.signal)
      : await submitSet(name.value.trim(), date.value, encoded, operationId, controller.signal, includeCorpus);
    controller.signal.throwIfAborted();
    const url = new URL(location.pathname, location.origin);
    url.searchParams.set("run", run.run_id);
    url.searchParams.set("chat", "1");
    url.searchParams.set("review", "1");
    location.assign(url);
  } catch (error) {
    if (!controller.signal.aborted) {
      status.textContent = error instanceof Error ? error.message : "Не удалось запустить сверку.";
    } else {
      status.textContent = "Запрос прерван. Можно повторить сверку.";
    }
    button.textContent = includeCorpus ? "Повторить сверку" : "Повторить сверку загруженных файлов";
  } finally {
    active = undefined;
    fields.disabled = false;
  }
});
