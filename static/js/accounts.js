document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-accounts-print]").forEach((btn) => {
    btn.addEventListener("click", () => window.print());
  });

  document.querySelectorAll("[data-accounts-copy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = document.getElementById(btn.getAttribute("data-accounts-copy"));
      if (!target) return;
      const lines = Array.from(target.querySelectorAll("li"))
        .map((li) => li.textContent.trim())
        .filter(Boolean);
      const status = btn.parentElement?.querySelector(".accounts-copy-status");
      try {
        await navigator.clipboard.writeText(lines.join("\n"));
        if (status) status.textContent = "Kopiert.";
      } catch {
        if (status) status.textContent = "Kopieren fehlgeschlagen.";
      }
    });
  });
});
