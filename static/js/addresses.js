// Suggests addresses of the commune while typing. Without this file the field is an ordinary text field.
// <span hidden data-addresses="URL" data-street="id" data-parcel="id"></span>
document.querySelectorAll("[data-addresses]").forEach((setup) => {
  const input = document.getElementById(setup.dataset.street);
  const parcel = document.getElementById(setup.dataset.parcel || "");
  if (!input) return;

  const make = (tag, values) => Object.assign(document.createElement(tag), values);
  const wrap = make("div", { className: "combo" });
  const box = make("div", { className: "combo-box", hidden: true });
  const note = make("p", { className: "suggest-note", hidden: true });
  const list = make("ul", { id: `${input.id}-vorschlaege`, role: "listbox" });
  const status = make("p", { className: "vh", role: "status" });
  list.setAttribute("aria-label", "Adressen");
  box.append(note, list);
  input.replaceWith(wrap);
  wrap.append(input, box, status);
  input.autocomplete = "off";
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id);
  input.setAttribute("aria-expanded", "false");

  let rows = [];
  let active = -1;
  let timer;
  let request;
  let filled = null; // the parcel number we wrote ourselves

  const mark = (index) => {
    active = index;
    [...list.children].forEach((item, i) => {
      item.setAttribute("aria-selected", String(i === index));
      if (i === index) item.scrollIntoView({ block: "nearest" });
    });
    if (index < 0) input.removeAttribute("aria-activedescendant");
    else input.setAttribute("aria-activedescendant", list.children[index].id);
  };
  const close = () => {
    clearTimeout(timer);
    if (request) request.abort();
    mark(-1);
    box.hidden = true;
    input.setAttribute("aria-expanded", "false");
  };
  const choose = (index) => {
    const row = rows[index];
    input.value = row.value;
    status.textContent = "";
    // Several numbers in the field were typed on purpose.
    if (parcel && row.parcel && !parcel.value.includes(",")) {
      parcel.value = filled = row.parcel;
      status.textContent = `Parzellennummer ${row.parcel} eingetragen.`;
    }
    close();
  };
  const show = (found) => {
    rows = found.rows;
    note.hidden = !found.missing;
    note.textContent = found.missing ? `Hausnummer ${found.missing} steht nicht im Register. Bekannt sind:` : "";
    list.replaceChildren(
      ...rows.map((row, i) => {
        const item = make("li", { id: `${list.id}-${i}`, role: "option", textContent: row.value });
        item.setAttribute("aria-selected", "false");
        item.append(make("small", { textContent: row.note }));
        item.addEventListener("click", () => choose(i));
        return item;
      }),
    );
    active = -1;
    input.removeAttribute("aria-activedescendant");
    box.hidden = !rows.length;
    input.setAttribute("aria-expanded", String(rows.length > 0));
    const count = rows.length === 1 ? "1 Vorschlag" : `${rows.length} Vorschläge`;
    status.textContent = rows.length ? `${note.textContent} ${count}, mit Pfeiltasten wählen.`.trim() : "";
  };
  const search = async () => {
    if (request) request.abort();
    request = new AbortController();
    const { signal } = request;
    try {
      // By POST, so that no address ends up in a log.
      const answer = await fetch(setup.dataset.addresses, {
        method: "POST",
        body: new URLSearchParams({ q: input.value }),
        signal,
      });
      const found = answer.ok ? await answer.json() : { rows: [], missing: "" };
      if (!signal.aborted && document.activeElement === input) show(found);
    } catch {
      if (!signal.aborted) close();
    }
  };

  input.addEventListener("input", () => {
    // The number belonged to the address that is being changed now.
    if (parcel && filled !== null && parcel.value === filled) parcel.value = "";
    filled = null;
    close();
    status.textContent = "";
    if (input.value.trim().length >= 2) timer = setTimeout(search, 200);
  });
  input.addEventListener("keydown", (event) => {
    if (box.hidden || event.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      // One place more than rows: back in the text field
      const next = (((active + 1 + step) % (rows.length + 1)) + rows.length + 1) % (rows.length + 1);
      mark(next - 1);
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      choose(active);
    } else if (event.key === "Escape") {
      event.preventDefault();
      close();
    }
  });
  // A click on the list must not take the focus away before it counts.
  box.addEventListener("pointerdown", (event) => event.preventDefault());
  box.addEventListener("mousedown", (event) => event.preventDefault());
  input.addEventListener("blur", close);
});
