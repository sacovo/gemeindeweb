// Everything works without this file. It only adds comfort.
document.documentElement.classList.add("js");

const menuButton = document.querySelector("[data-menu]");
const menu = document.getElementById("hauptmenue");
if (menuButton && menu) {
  const toggle = (open) => {
    menuButton.setAttribute("aria-expanded", String(open));
    menu.classList.toggle("open", open);
  };
  menuButton.addEventListener("click", () => toggle(menuButton.getAttribute("aria-expanded") !== "true"));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && menu.classList.contains("open")) {
      toggle(false);
      menuButton.focus();
    }
  });
}

// Filters submit themselves; the button stays for everyone else. Every arrow key changes a closed list: where the
// whole page would load again, the keyboard uses the button.
let typed = false;
document.addEventListener("keydown", () => (typed = true), true);
document.addEventListener("pointerdown", () => (typed = false), true);
document.addEventListener("change", (event) => {
  const form = event.target.closest("form[data-auto]");
  if (form && (!typed || form.hasAttribute("hx-get"))) form.requestSubmit();
});

// Firefox follows a link to a date field without putting the cursor there.
document.addEventListener("click", (event) => {
  const link = event.target.closest('.errors a[href^="#"]');
  const field = link && document.getElementById(link.hash.slice(1));
  if (field) setTimeout(() => field.focus());
});

// Live suggestions disappear with Escape.
document.addEventListener("keydown", (event) => {
  const box = document.getElementById("suchvorschlaege");
  if (event.key === "Escape" && box) box.replaceChildren();
});

// Screen readers often miss a live region that arrives together with its text. This one is always there and
// repeats what a new part of the page says about itself.
const voice = document.createElement("p");
voice.className = "vh";
voice.setAttribute("role", "status");
document.body.append(voice);
document.addEventListener("htmx:beforeRequest", () => (voice.textContent = ""));
document.addEventListener("htmx:load", ({ target }) => {
  const words = target !== document.body && (target.closest("[data-say]") ?? target.querySelector("[data-say]"));
  if (words) voice.textContent = words.textContent;
});
