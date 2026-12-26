// Shows a field only when the earlier answer asks for it. The server applies the same rule.
const conditional = [...document.querySelectorAll("[data-if]")];

const chosen = (key) =>
  [...document.getElementsByName(key)]
    .filter((input) => !input.disabled && (input.tagName === "SELECT" || input.checked))
    .map((input) => input.value);

const update = (first) => {
  // In the order of the page, so that a field below a hidden one is hidden as well.
  for (const field of conditional) {
    const show = chosen(field.dataset.if).includes(field.dataset.value);
    // An error must stay visible until the person has dealt with it.
    if (first && !show && field.classList.contains("wrong")) continue;
    field.hidden = !show;
    for (const input of field.querySelectorAll("input,select,textarea")) input.disabled = !show;
  }
};

// The written condition is only needed without this file.
for (const hint of document.querySelectorAll(".when")) {
  for (const element of document.querySelectorAll(`[aria-describedby~="${hint.id}"]`)) {
    const rest = element.getAttribute("aria-describedby").split(" ").filter((id) => id !== hint.id);
    if (rest.length) element.setAttribute("aria-describedby", rest.join(" "));
    else element.removeAttribute("aria-describedby");
  }
  hint.remove();
}
document.querySelector("form.form")?.addEventListener("change", () => update(false));
// Also after going back, when the browser has restored the answers.
window.addEventListener("pageshow", () => update(true));
