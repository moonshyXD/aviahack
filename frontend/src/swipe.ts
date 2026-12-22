import { reducedMotion, select } from "./ui";

type Vote = "accepted" | "rejected";
type Drag = { id: number; x: number; y: number; width: number; horizontal: boolean };
const mobile = matchMedia("(max-width: 700px)");

export function bindSwipe(node: HTMLElement, allowed: (vote: Vote) => boolean, decide: (vote: Vote) => void) {
  const paper = select(".review-paper", node);
  const cue = select(".swipe-cue", node);
  const label = select("span", cue);
  const lifetime = new AbortController();
  const options = { signal: lifetime.signal };
  let drag: Drag | undefined;

  function reset() {
    const id = drag?.id;
    drag = undefined;
    if (id !== undefined && paper.hasPointerCapture(id)) {
      paper.releasePointerCapture(id);
    }
    node.removeAttribute("data-direction");
    node.removeAttribute("data-ready");
    node.removeAttribute("data-drag");
    node.style.removeProperty("--distance");
    node.style.removeProperty("--tilt");
    node.style.removeProperty("--progress");
    node.style.removeProperty("--reveal");
    label.textContent = "";
  }

  function cancel() {
    if (drag) {
      reset();
    }
  }

  function start(event: PointerEvent) {
    if (drag || !event.isPrimary || event.pointerType !== "touch" || !mobile.matches) {
      cancel();
      return;
    }
    if (event.clientX < 24 || event.clientX > innerWidth - 24 || !window.getSelection()?.isCollapsed) {
      return;
    }
    if (!(event.target instanceof Element) || event.target.closest("button, a, input, textarea, summary, select")) {
      return;
    }
    if (paper.contains(event.target) && (allowed("accepted") || allowed("rejected"))) {
      drag = { id: event.pointerId, x: event.clientX, y: event.clientY, width: paper.offsetWidth, horizontal: false };
    }
  }

  function move(event: PointerEvent) {
    if (!drag || drag.id !== event.pointerId) {
      return;
    }
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    const distance = Math.abs(dx);
    if (!drag.horizontal) {
      if (Math.max(distance, Math.abs(dy)) < 10) {
        return;
      }
      if (distance < Math.abs(dy) * 1.5 || event.type === "pointerup") {
        reset();
        return;
      }
      drag.horizontal = true;
      paper.setPointerCapture(event.pointerId);
    }
    const accept = dx > 0;
    const vote = accept ? "accepted" : "rejected";
    if (!allowed(vote) || !window.getSelection()?.isCollapsed) {
      reset();
      return;
    }
    const progress = Math.min(1, distance / Math.ceil(drag.width * 0.28));
    const offset = Math.min(distance, drag.width * 0.46);
    const verb = accept ? "принять" : "отклонить";
    const prefix = progress === 1 ? "Отпустите" : accept ? "Вправо" : "Влево";
    const hint = prefix + ", чтобы " + verb;
    if (label.textContent !== hint) {
      label.textContent = hint;
    }
    node.dataset.direction = vote;
    node.toggleAttribute("data-ready", progress === 1);
    node.toggleAttribute("data-drag", true);
    node.style.setProperty("--distance", Math.sign(dx) * offset + "px");
    node.style.setProperty("--tilt", Math.sign(dx) * offset / drag.width * 12 + "deg");
    node.style.setProperty("--progress", progress + "turn");
    node.style.setProperty("--reveal", offset + "px");
  }

  function finish(event: PointerEvent) {
    move(event);
    if (!drag || drag.id !== event.pointerId) {
      return;
    }
    const vote = event.clientX > drag.x ? "accepted" : "rejected";
    if (!drag.horizontal || !node.hasAttribute("data-ready") || !allowed(vote)) {
      reset();
      return;
    }
    drag = undefined;
    node.removeAttribute("data-drag");
    label.textContent = "Сохраняю решение…";
    decide(vote);
  }

  window.addEventListener("pointerdown", start, { ...options, capture: true });
  paper.addEventListener("pointermove", move, options);
  paper.addEventListener("pointerup", finish, options);
  paper.addEventListener("pointercancel", cancel, options);
  paper.addEventListener("lostpointercapture", event => {
    if (event.target === paper && event.pointerId === drag?.id) {
      cancel();
    }
  }, options);
  window.addEventListener("blur", cancel, options);
  window.addEventListener("resize", cancel, options);
  document.addEventListener("visibilitychange", cancel, options);
  return { reset, destroy: () => { lifetime.abort(); reset(); } };
}

export async function dismissPaper(node: HTMLElement, vote: Vote) {
  if (reducedMotion.matches || document.querySelector("dialog[open]")) {
    return;
  }
  const paper = mobile.matches ? select(".review-paper", node) : node;
  const sign = vote === "accepted" ? 1 : -1;
  const x = sign * (innerWidth + paper.offsetWidth) / 2 + sign * 64;
  await paper.animate(
    [{ transform: getComputedStyle(paper).transform },
     { transform: "translate(" + x + "px, -24px) rotate(" + sign * 6 + "deg)" }],
    { duration: 390, easing: "cubic-bezier(.37,.06,.65,.75)", fill: "forwards" },
  ).finished.catch(() => undefined);
}
