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

// Filters submit themselves; the button stays for everyone else.
document.addEventListener("change", (event) => {
  const form = event.target.closest("form[data-auto]");
  if (form) form.requestSubmit();
});

// Live suggestions disappear with Escape.
document.addEventListener("keydown", (event) => {
  const box = document.getElementById("suchvorschlaege");
  if (event.key === "Escape" && box) box.replaceChildren();
});
