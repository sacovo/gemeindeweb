// Maps of reports. Without this file they work as well: every button sends the form and the server answers with the page.

// A map shows more than a phone is wide. The point comes first, otherwise the middle.
const centre = (scroll) => {
  if (scroll.scrollWidth <= scroll.clientWidth) return;
  const pin = scroll.querySelector("g.pin");
  const x = pin ? pin.transform.baseVal.consolidate().matrix.e : scroll.scrollWidth / 2;
  scroll.scrollLeft = x - scroll.clientWidth / 2;
};
document.querySelectorAll("[data-map-scroll]").forEach(centre);

const mapBox = document.getElementById("karte");
const mapForm = mapBox && mapBox.closest("form");

if (mapForm) {
  const status = document.querySelector("[data-map-status]");

  // Once the point is there, nothing says any more that it is missing.
  const forgetError = () => {
    if (!mapBox.querySelector("[name=ost]")) return;
    const place = document.getElementById("f-ort");
    place.classList.remove("wrong");
    place.querySelectorAll(".error").forEach((text) => text.remove());
    const link = document.querySelector('#fehler a[href="#f-ort"]');
    if (link) link.closest("li").remove();
    const summary = document.getElementById("fehler");
    if (summary && !summary.querySelector("li")) summary.remove();
  };

  const update = async (data, button) => {
    mapBox.setAttribute("aria-busy", "true");
    try {
      const answer = await fetch(mapForm.getAttribute("action"), { method: "POST", body: data });
      const page = new DOMParser().parseFromString(await answer.text(), "text/html");
      const fresh = page.getElementById("karte");
      if (!fresh) return false;
      const label = button && button.textContent.trim();
      const inside = button && mapBox.contains(button);
      mapBox.replaceChildren(...fresh.childNodes);
      centre(mapBox.querySelector("[data-map-scroll]"));
      forgetError();
      const note = mapBox.querySelector("[data-map-note]");
      status.textContent = note ? note.textContent : "Ausschnitt geändert.";
      if (inside) {
        const same = label && [...mapBox.querySelectorAll("button")].find((b) => b.textContent.trim() === label);
        (same || mapBox.querySelector("input[type=image]")).focus({ preventScroll: true });
      }
      return true;
    } catch {
      return false;
    } finally {
      mapBox.removeAttribute("aria-busy");
    }
  };

  const say = (text) => {
    const note = Object.assign(document.createElement("p"), { className: "map-note", textContent: text });
    mapBox.querySelectorAll(".map-note").forEach((old) => old.remove());
    mapBox.prepend(note);
    status.textContent = text;
  };

  mapForm.addEventListener("submit", async (event) => {
    const button = event.submitter;
    if (!button || !button.hasAttribute("data-map")) return;
    event.preventDefault();
    // The browser adds the position of the click on the image.
    const done = await update(new FormData(mapForm, button), button);
    if (!done) say("Das hat nicht geklappt. Bitte versuchen Sie es nochmals, oder beschreiben Sie den Ort.");
  });

  const locate = document.querySelector("[data-locate]");
  if (locate && navigator.geolocation) {
    locate.parentElement.hidden = false;
    locate.addEventListener("click", () => {
      status.textContent = "Standort wird gesucht.";
      navigator.geolocation.getCurrentPosition(
        ({ coords }) => {
          const data = new FormData(mapForm);
          data.set("standort", `${coords.latitude},${coords.longitude}`);
          update(data, null);
        },
        () => say("Ihr Gerät gibt den Standort nicht bekannt. Tippen Sie auf die Karte."),
        { enableHighAccuracy: true, timeout: 10000 },
      );
    });
  }
}
