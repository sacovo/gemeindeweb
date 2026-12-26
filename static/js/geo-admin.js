// Search for the location of a building notice. Only a click changes the field, and nothing is saved.
document.addEventListener("DOMContentLoaded", () => {
  for (const box of document.querySelectorAll("[data-geo-helper]")) {
    const field = document.getElementById(box.dataset.target);
    const input = box.querySelector("input");
    const result = box.querySelector("[data-geo-result]");
    const token = box.closest("form").querySelector("[name=csrfmiddlewaretoken]").value;
    let timer;
    let turn = 0;

    const ask = async (values, place) => {
      const mine = ++turn;
      let html = "<p>Die Suche geht im Moment nicht. Schreiben Sie den Standort von Hand in das Feld.</p>";
      try {
        const response = await fetch(box.dataset.url, {
          method: "POST",
          headers: { "X-CSRFToken": token },
          body: new URLSearchParams(values),
          redirect: "error",
        });
        if (response.ok) html = await response.text();
      } catch {
        // The field itself keeps working.
      }
      // An older answer must not replace a newer one.
      if (mine !== turn) return false;
      place.innerHTML = html;
      return true;
    };

    box.hidden = false;
    input.addEventListener("input", (event) => {
      // Otherwise the form believes that the notice was changed.
      event.stopPropagation();
      clearTimeout(timer);
      if (input.value.trim().length < 2) {
        turn += 1;
        result.replaceChildren();
        return;
      }
      timer = setTimeout(() => ask({ q: input.value }, result), 250);
    });
    input.addEventListener("change", (event) => event.stopPropagation());
    // Enter would send the whole form.
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") event.preventDefault();
    });
    box.addEventListener("click", async (event) => {
      const button = event.target.closest("button");
      if (button?.dataset.geoAddress) {
        const address = button.dataset.geoAddress;
        if (!(await ask({ address }, result))) return;
        result.querySelector("button")?.focus();
        const canton = result.querySelector("[data-geo-canton]");
        if (canton) await ask({ address, step: "canton" }, canton);
      } else if (button?.dataset.geoFill) {
        field.value = button.dataset.geoFill;
        field.dispatchEvent(new Event("input", { bubbles: true }));
        field.dispatchEvent(new Event("change", { bubbles: true }));
        field.focus();
      }
    });
  }
});
