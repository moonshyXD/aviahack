export function select<T extends Element = HTMLElement>(selector: string, root: ParentNode = document): T {
  const node = root.querySelector<T>(selector);
  if (!node) throw new Error("На странице отсутствует элемент " + selector);
  return node;
}
export const home = select("#home");
export const thread = select("#thread");
export const dialog = select<HTMLDialogElement>("#detail");
const dialogBody = select("#dialog-body");
export const entry = select<HTMLTextAreaElement>("#entry");
export const reply = select<HTMLTextAreaElement>("#reply");
const chatScroll = select("#chat-scroll");
export const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
let dialogOrigin: HTMLElement | null = null;
let finishDeparture: (() => void) | null = null;
let busy = false;

const icons: Record<string, string> = {
  folder: '<path d="M3 7V5.8a2 2 0 0 1 2-2h5l2 2.7h7a2 2 0 0 1 2 2v9.7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM3 10h18"/>',
  book: '<path d="M12 6c-3-1.6-6.5-2-10-1v14c3.5-1 7-.6 10 1 3-1.6 6.5-2 10-1V5c-3.5-1-7-.6-10 1Zm0 0v14"/>',
  expert: '<circle cx="9.5" cy="7.5" r="4"/><path d="M2.5 21v-2a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v2M19 6v6M16 9h6"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  file: '<path d="M6 3h7l5 5v13H6z"/><path d="M13 3v6h5M9 13h6m-6 3h5"/>',
  sheet: '<path fill="white" d="M5 1.8h9l6.5 6.5v12a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V3.8A2 2 0 0 1 5 1.8Z"/>' +
    '<path fill="var(--tile)" d="M14 1.8v4.5a2 2 0 0 0 2 2h4.5Z"/><path d="M7.5 12.5h9m-9 4h6"/>',
  checklist: '<path d="m3 7 2 2 4-5m3 3h8M3 16l2 2 4-5m3 3h8"/>',
  chat: '<path d="M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  upload: '<path d="M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5"/>',
  arrow: '<path d="M4 12h15m-6-6 6 6-6 6"/>',
  thumb: '<path d="M3 10h3.5v11H3z M9 10l4.6-6.7c.8-1.2 2.8-.5 2.6.9l-.8 5H20c1.4 0 2.2 1.1 1.9 2.4l-1.6 7.3A2.6 2.6 0 0 1 17.8 21h-6.4L9 20.2z"/>',
  pencil: '<path d="m4 20 4.7-1 12-12a1.8 1.8 0 0 0 0-2.5l-1.2-1.2a1.8 1.8 0 0 0-2.5 0l-12 12L4 20ZM15.5 5.8l3.6 3.6"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
};

export function icon(name: string) {
  return (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    icons[name] +
    "</svg>"
  );
}

document.querySelectorAll<HTMLElement>("[data-icon]").forEach((node) => {
  node.innerHTML = icon(node.dataset.icon || "");
});

const libraryPanel = select<HTMLDialogElement>("#document-library");
const readerPanel = select<HTMLDialogElement>("#document-reader");

export function setView(view: string) {
  select("#chat").dataset.view = view;
  for (const [panel, name] of [[libraryPanel, "library"], [readerPanel, "reader"]] as const) {
    if (name !== view && panel.open) {
      panel.close();
    }
  }
  const next = view === "library" ? libraryPanel : view === "reader" ? readerPanel : null;
  if (next && !next.open) {
    next.showModal();
  }
}

for (const panel of [libraryPanel, readerPanel]) {
  panel.addEventListener("click", event => {
    if (event.target !== panel) {
      return;
    }
    const box = panel.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) {
      setView("conversation");
    }
  });
  panel.addEventListener("close", () => {
    if (!readerPanel.open && !libraryPanel.open) {
      setView("conversation");
    }
  });
}

export function openDialog(kicker: string, title: string, content: string, placement: "center" | "side" = "center") {
  dialog.classList.toggle("side-panel", placement === "side");
  select("#dialog-kicker").textContent = kicker;
  select("#dialog-title").textContent = title;
  dialogBody.innerHTML = content;
  if (!dialog.open) {
    dialogOrigin = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dialog.showModal();
  }
  dialog.scrollTop = 0;
  select("#close-detail").focus();
}

export function closeDetail() {
  dialog.close();
  return dialogOrigin;
}

dialog.addEventListener("close", () => {
  if (dialog.open) return;
  if (document.activeElement !== document.body && !dialog.contains(document.activeElement)) return;
  if (dialogOrigin?.isConnected && !dialogOrigin.matches(":disabled"))
    dialogOrigin.focus({ preventScroll: true });
  else if (!select("#chat").hidden) reply.focus({ preventScroll: true });
});
select("#close-detail").onclick = () => dialog.close();
dialog.addEventListener("click", (event) => {
  if (event.target !== dialog) return;
  const box = dialog.getBoundingClientRect();
  if (
    event.clientX < box.left ||
    event.clientX > box.right ||
    event.clientY < box.top ||
    event.clientY > box.bottom
  )
    dialog.close();
});

export function userSays(text: string) {
  const bubble = document.createElement("p");
  bubble.className = "user-message";
  bubble.textContent = text;
  thread.append(bubble);
}

function scrollToReply(message: HTMLElement) {
  if (!chatScroll.clientHeight) return;
  const previous = message.previousElementSibling;
  const receipt = previous?.matches(".receipt-message") ? previous : null;
  const anchor = receipt ?? message;
  const top = anchor.getBoundingClientRect().top - chatScroll.getBoundingClientRect().top + chatScroll.scrollTop;
  chatScroll.scrollTop = top - (receipt ? 14 : 60);
}

function runOffscreen(from: DOMRect) {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  if (reduced.matches || !Element.prototype.animate) {
    home.hidden = true;
    home.classList.remove("departing");
    return;
  }

  const rig = select(".mascot-rig");
  const runner = select(".runner-body");
  const tracks: Animation[] = [];
  const duration = 1360;
  const runningWidth = Math.min(from.width * 0.78, innerWidth * 0.6, innerHeight * 0.58);
  const scale = runningWidth / from.width;
  // The feet extend below the torso. Plant them on the same baseline throughout the run.
  const baseline = innerHeight - 12 - from.height * scale * 0.15;
  const settleY = baseline - from.bottom;
  const exitX = innerWidth + runningWidth * 0.6 + 24 - (from.left + from.width / 2);
  home.style.setProperty("--start-x", from.left + "px");
  home.style.setProperty("--start-y", from.top + "px");
  home.style.setProperty("--start-width", from.width + "px");

  function play(node: Element, frames: Keyframe[]) {
    const track = node.animate(frames, { duration, fill: "both" });
    tracks.push(track);
    return track;
  }

  function pose(offset: number, x: number, y: number, size: number, lean: number) {
    return { offset, transform: `translate(${x}px,${y}px) rotate(${lean}deg) scale(${size})` };
  }

  const route = [pose(0, 0, 0, 1, 0), pose(0.08, -6, 3, 0.98, -2), pose(0.3, 0, settleY, scale, 0)];
  const steps = 8;
  const lift = Math.min(7, runningWidth * 0.017);
  for (let step = 1; step <= steps; step++) {
    const progress = step / steps;
    const airborne = step % 2 === 1;
    route.push(
      pose(0.3 + 0.7 * progress, exitX * progress, settleY - (airborne ? lift : 0), scale, airborne ? -3 : 0),
    );
  }
  const motion = play(rig, route);

  play(select<HTMLFormElement>("#entry-form"), [
    { opacity: 1 },
    { offset: 0.11, opacity: 0 },
    { opacity: 0 },
  ]);
  play(select(".paws"), [{ opacity: 1 }, { offset: 0.1, opacity: 0 }, { opacity: 0 }]);
  play(select("#hero-mascot"), [
    { offset: 0, opacity: 1, transform: "perspective(900px) rotateY(0deg)" },
    { offset: 0.09, opacity: 1, transform: "perspective(900px) rotateY(12deg)" },
    { offset: 0.23, opacity: 0, transform: "perspective(900px) rotateY(76deg)" },
    { offset: 1, opacity: 0 },
  ]);
  play(runner, [
    { offset: 0, opacity: 0, transform: "perspective(900px) rotateY(-62deg)" },
    { offset: 0.15, opacity: 0, transform: "perspective(900px) rotateY(-62deg)" },
    { offset: 0.29, opacity: 1, transform: "perspective(900px) rotateY(0deg)" },
    { offset: 1, opacity: 1, transform: "none" },
  ]);
  play(select(".run-feet"), [
    { opacity: 0 },
    { offset: 0.17, opacity: 0 },
    { offset: 0.29, opacity: 1 },
    { opacity: 1 },
  ]);
  for (const [i, foot] of select(".run-feet").querySelectorAll("i").entries()) {
    const side = i === 0 ? 1 : -1;
    const frames = [{ offset: 0, transform: "rotate(0deg)" }];
    for (let step = 0; step <= steps; step++) {
      const angle = (step % 2 === 0 ? 42 : -48) * side;
      frames.push({
        offset: 0.3 + (0.7 * step) / steps,
        transform: `rotate(${angle}deg) scaleY(${angle < 0 ? 0.85 : 1})`,
      });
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

export function bindComposer(
  form: HTMLFormElement,
  input: HTMLTextAreaElement,
  sendButton: HTMLButtonElement,
  submit: (text: string) => void,
) {
  input.addEventListener("input", () => {
    sendButton.disabled = !input.value.trim() || (input === reply && busy);
    if (input === reply) {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 90) + "px";
    }
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      if (!sendButton.disabled) form.requestSubmit();
    }
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text || sendButton.disabled) return;
    if (input === reply && !reducedMotion.matches && typeof sendButton.animate === "function") {
      const plane = select<SVGSVGElement>("svg", sendButton);
      plane.getAnimations().forEach((animation) => animation.cancel());
      plane.animate(
        [
          { transform: "translate(0,0) rotate(0)" },
          { transform: "translate(4px,-3px) rotate(-8deg)", offset: 0.36 },
          { transform: "translate(0,0) rotate(0)" },
        ],
        { duration: 230, easing: "ease-out" },
      );
    }
    submit(text);
    input.value = "";
    input.dispatchEvent(new Event("input"));
  });
}

export function escapeHtml(value: string) {
  return value.replace(
    /[&<>"']/g,
    (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch] || ch,
  );
}
const actionIcons: Record<string, string> = {
  results: "checklist",
  "full-report": "checklist",
  files: "file",
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  upload: "upload",
  "upload-revision": "upload",
};

export function termHelp(label: string, value: string, explanation: string) {
  const title = value ? label + " · " + value : label;
  return `<details class="term-help"><summary aria-label="${escapeHtml(title + ". Пояснение")}"><span>${escapeHtml(label)}${value ? " · <strong>" + escapeHtml(value) + "</strong>" : ""}</span><b aria-hidden="true">?</b></summary><p>${escapeHtml(explanation)}</p></details>`;
}

export function action(id: string, label: string, primary = false, runId?: string, symbol: string | null = actionIcons[id]) {
  const leading = symbol ? `<span class="icon">${icon(symbol)}</span>` : "";
  const run = runId ? ` data-run="${escapeHtml(runId)}"` : "";
  const navigation = ["files", "results", "full-report", "upload-revision"].includes(id);
  const arrow = navigation ? "" : `<span class="action-arrow icon">${icon("arrow")}</span>`;
  return `<button type="button" class="action${navigation ? " chat-nav-action" : ""}${primary ? " primary" : ""}" data-action="${escapeHtml(id)}"${run}>
    ${leading}<span>${escapeHtml(label)}</span>${arrow}</button>`;
}
export function agentSays(content: string) {
  const item = document.createElement("article");
  item.className = "agent-message";
  item.innerHTML = '<div class="speaker">Lumo</div><div class="answer">' + content + "</div>";
  thread.append(item);
  scrollToReply(item);
  return item;
}
export function thinking(label: string) {
  const row = document.createElement("article");
  row.className = "agent-message";
  row.innerHTML =
    '<div class="speaker">Lumo <span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span></div>';
  const content = document.createElement("p");
  content.textContent = label;
  row.append(content);
  thread.append(row);
  scrollToReply(row);
  return row;
}
export function setBusy(value: boolean) {
  busy = value;
  select<HTMLButtonElement>("#reply-send").disabled = busy || !reply.value.trim();
  select("#conversation").toggleAttribute("data-loading", busy);
}
export function openChat(animate = true) {
  if (!select("#chat").hidden) return;
  const from = select(".mascot-rig").getBoundingClientRect();
  home.inert = true;
  home.classList.add("departing");
  select("#chat").hidden = false;
  select("#dock").hidden = false;
  document.body.classList.add("in-chat");
  window.scrollTo(0, 0);
  setView("conversation");
  if (animate) runOffscreen(from);
  else {
    home.hidden = true;
    home.classList.remove("departing");
  }
  reply.focus({ preventScroll: true });
}
export function resetShell() {
  finishDeparture?.();
  dialog.close();
  setView("conversation");
  thread.replaceChildren();
  select("#chat").hidden = true;
  select("#dock").hidden = true;
  home.inert = false;
  home.hidden = false;
  home.classList.remove("departing");
  document.body.classList.remove("in-chat");
  setBusy(false);
  for (const input of [entry, reply]) {
    input.value = "";
    input.dispatchEvent(new Event("input"));
  }
  select("#attach-label").textContent = "Приложить";
  entry.focus({ preventScroll: true });
  window.scrollTo(0, 0);
}
