// Uploads large plans in parts, so that a broken connection only costs the last part. Without this file, the
// ordinary file field works for smaller files.
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const ask = async (url, body) => {
  let answer;
  for (let attempt = 0; ; attempt += 1) {
    try {
      answer = await fetch(url, { method: "POST", body, headers: { Accept: "application/json" } });
      if (answer.status !== 400 && answer.status !== 502 && answer.status !== 504) break;
    } catch {
      // No connection. Phones lose it in lifts and tunnels, so we keep trying for about two minutes.
    }
    if (attempt === 7) throw new Error("Keine Verbindung. Laden Sie die Seite neu und wählen Sie dieselbe Datei nochmals, dann geht es dort weiter.");
    await wait(Math.min(30000, 1000 * 2 ** attempt));
  }
  const data = await answer.json().catch(() => ({}));
  if (!answer.ok && data.next === undefined) throw new Error(data.error || "Das hat nicht geklappt. Bitte versuchen Sie es nochmals.");
  return data;
};

const send = async (form, file, show) => {
  const facts = new URLSearchParams({
    name: file.name,
    groesse: file.size,
    unterlage: form.elements.unterlage.value,
    merkmal: String(file.lastModified),
  });
  let state = await ask(form.dataset.begin, facts);
  if (state.whole) return false;
  const { id, part } = state;
  while (!state.done) {
    show(Math.min(state.next * part, file.size) / file.size);
    const piece = file.slice(state.next * part, (state.next + 1) * part);
    state = await ask(`${form.dataset.begin.replace("beginnen/", "")}${id}/${state.next}/`, piece);
  }
  show(1);
  return true;
};

for (const form of document.querySelectorAll("form.upload")) {
  const input = form.elements.datei;
  form.addEventListener("submit", async (event) => {
    if (!input.files.length || form.dataset.whole) return;
    event.preventDefault();
    const files = [...input.files];
    const button = form.querySelector("button");
    button.disabled = true;
    form.querySelector(".upload-state")?.remove();
    const box = document.createElement("div");
    box.className = "upload-state";
    const text = document.createElement("p");
    text.setAttribute("role", "status");
    const bar = document.createElement("progress");
    bar.max = 1;
    bar.setAttribute("aria-label", "Fortschritt");
    box.append(text, bar);
    form.append(box);
    const problems = [];
    for (const [i, file] of files.entries()) {
      text.textContent = `${file.name} wird hochgeladen (${i + 1} von ${files.length}). Lassen Sie die Seite offen.`;
      try {
        if (!(await send(form, file, (done) => (bar.value = done)))) {
          form.dataset.whole = "1";
          button.disabled = false;
          return form.requestSubmit(button);
        }
      } catch (error) {
        problems.push(`«${file.name}»: ${error.message}`);
      }
    }
    if (problems.length < files.length) sessionStorage.setItem("permit-upload", problems.join("\n"));
    if (!problems.length || problems.length < files.length) {
      const slot = form.elements.unterlage.value || "weitere";
      location.hash = `unterlage-${slot}`;
      return location.reload();
    }
    bar.remove();
    text.className = "error";
    text.setAttribute("role", "alert");
    text.textContent = problems.join(" ");
    button.disabled = false;
  });
}

// Problems of single files survive the reload that shows the others.
try {
  const left = sessionStorage.getItem("permit-upload");
  sessionStorage.removeItem("permit-upload");
  const slot = document.getElementById(location.hash.slice(1)) || document.querySelector(".slot");
  if (left !== null && slot) {
    // Reading goes on at the document that was uploaded, not at the top of the page.
    slot.tabIndex = -1;
    slot.focus({ preventScroll: true });
  }
  if (left) {
    const text = document.createElement("p");
    text.className = "error";
    text.setAttribute("role", "alert");
    text.textContent = left;
    slot?.querySelector("form.upload").after(text);
  }
} catch {
  // Without storage the list of files still shows what arrived.
}
