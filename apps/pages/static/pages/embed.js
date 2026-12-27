// Videos and maps from other providers. The frame waits in a <template>, where browsers load nothing.
for (const embed of document.querySelectorAll("[data-embed]")) {
  const stage = embed.querySelector("[data-stage]");
  const button = embed.querySelector("[data-toggle]");
  const status = embed.querySelector("[data-status]");
  const what = embed.classList.contains("is-video") ? "Video" : "Karte";
  let frame = null;

  button.addEventListener("click", () => {
    if (frame) {
      frame.remove();
      frame = null;
      status.textContent = `${what} geschlossen.`;
    } else {
      frame = embed.querySelector("template").content.firstElementChild.cloneNode(true);
      frame.addEventListener("load", () => {
        status.textContent = `${what} geladen.`;
        // Not if the person has moved on in the meantime.
        if (document.activeElement === button || document.activeElement === document.body) frame.focus();
      }, { once: true });
      status.textContent = `${what} wird geladen.`;
      stage.append(frame);
    }
    embed.classList.toggle("is-open", Boolean(frame));
  });
  // Firefox and Safari do not tell the page that the cursor is inside a frame.
  for (const type of ["blur", "focus"]) {
    window.addEventListener(type, () => {
      setTimeout(() => stage.classList.toggle("has-focus", Boolean(frame) && document.activeElement === frame));
    });
  }
  embed.classList.add("is-ready");
}
