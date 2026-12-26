// The editor for form fields: order without a mouse, and only the settings that fit the kind of field.
(() => {
  const SETTINGS = {
    text: ["maximum", "autofill"],
    long: ["maximum"],
    email: ["send_confirmation"],
    number: ["minimum", "maximum"],
    date: ["days", "autofill"],
    choice: ["options"],
    multi: ["options", "maximum"],
    file: ["maximum"],
  };
  const EXTRAS = ["options", "minimum", "maximum", "days", "autofill", "send_confirmation"];

  const list = () => document.getElementById("fields-data");
  const rows = () => [...list().querySelectorAll(":scope > .form-group:not(.empty-form)")];
  const input = (row, name) => row.querySelector(`[name$="-${name}"]`);

  const number = () => rows().forEach((row, index) => (input(row, "position").value = index));

  const fit = (row) => {
    const wanted = SETTINGS[input(row, "kind").value] || [];
    for (const name of EXTRAS) {
      const line = input(row, name)?.closest(".field-line");
      if (line) line.style.display = wanted.includes(name) ? "" : "none";
    }
  };

  const say = (text) => {
    let status = document.getElementById("field-order-status");
    if (!status) {
      status = document.createElement("div");
      status.id = "field-order-status";
      status.setAttribute("role", "status");
      status.className = "sr-only";
      document.body.append(status);
    }
    status.textContent = text;
  };

  const move = (row, step, button) => {
    const all = rows();
    const other = all[all.indexOf(row) + step];
    if (!other) return;
    step < 0 ? other.before(row) : other.after(row);
    number();
    button.focus();
    say(`Jetzt an Stelle ${rows().indexOf(row) + 1} von ${all.length}.`);
  };

  const prepare = (row) => {
    if (row.querySelector(".field-move")) return;
    const box = document.createElement("span");
    box.className = "field-move";
    for (const [step, sign, text] of [[-1, "↑", "Nach oben"], [1, "↓", "Nach unten"]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = sign;
      button.title = text;
      button.setAttribute("aria-label", `${text}: ${input(row, "label").value || "neues Feld"}`);
      button.addEventListener("click", () => move(row, step, button));
      box.append(button);
    }
    const title = row.querySelector("h3");
    title.insertBefore(box, title.lastElementChild);
    // The title opens the field, also with the keyboard.
    const name = title.querySelector("strong");
    name.setAttribute("role", "button");
    name.tabIndex = 0;
    name.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      name.click();
    });
    input(row, "position").closest(".field-line").style.display = "none";
    fit(row);
  };

  window.addEventListener("load", () => {
    if (!list()) return;
    // After an error the server sends the fields back in their old order.
    const place = (row) => (input(row, "position").value === "" ? Infinity : Number(input(row, "position").value));
    const sorted = rows().sort((a, b) => place(a) - place(b));
    const template = list().querySelector(":scope > .empty-form");
    sorted.forEach((row) => list().insertBefore(row, template));
    rows().forEach(prepare);
    list().addEventListener("change", (event) => {
      if (event.target.name?.endsWith("-kind")) fit(event.target.closest(".form-group"));
    });
    list().closest("form").addEventListener("submit", number);
    document.addEventListener("formset:removed", () => rows().forEach(prepare));
    document.addEventListener("formset:added", (event) => {
      const row = event.target.closest?.(".form-group");
      if (!row) return;
      // Alpine has to know the new row before it can open it.
      setTimeout(() => {
        prepare(row);
        window.Alpine.$data(row).openRow = true;
        number();
        window.Alpine.nextTick(() => setTimeout(() => input(row, "label").focus(), 50));
      }, 0);
    });
  });
})();
