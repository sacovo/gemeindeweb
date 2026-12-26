// The page editor and its preview, without a library. Order is the order of the elements, so nothing is renumbered.
(() => {
  // Our own, shorter toolbar. Paragraphs instead of <div>, as the website shows them.
  if (window.Trix) {
    Trix.config.blockAttributes.default.tagName = "p";
    document.addEventListener("trix-before-initialize", () => {
      const toolbar = document.getElementById("trix-toolbar");
      if (toolbar) Trix.config.toolbar.getDefaultHTML = () => toolbar.innerHTML;
    });
    document.addEventListener("trix-file-accept", (event) => event.preventDefault());
  }

  const uid = () => Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, "0")).join("");
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

  function showNeeded(root) {
    const answer = $("[name$=personal_data]", root);
    const day = $("[data-needs-yes]", root);
    if (answer && day) day.hidden = answer.value !== "yes";
  }

  function start(editor) {
    const form = editor.closest("form");
    const list = $("[data-blocks]", editor);
    const palette = $("[data-palette]", editor);
    const library = $("[data-library]", editor);
    const removed = new Map();
    let insertAfter = null;
    let mediaField = null;

    const say = (text) => { $("[data-status]", editor).textContent = text; };
    const nameOf = (block) => $(".pb-name", block)?.textContent || $(".pb-item-fields", block)?.getAttribute("aria-label");
    const rows = (parent) => [...parent.children].filter((c) => c.matches("[data-block], [data-item]"));
    // Unfold warns before leaving once a field reports input.
    const changed = (node) => ($("input", node) || $("[name=title]", form)).dispatchEvent(new Event("input", { bubbles: true }));

    function refresh() {
      const blocks = rows(list);
      $("[data-empty]", editor).hidden = blocks.length > 0;
      for (const parent of [list, ...$$("[data-items]", list)]) {
        const all = rows(parent);
        all.forEach((row, index) => {
          const tools = row.matches("[data-block]") ? $(".pb-head .pb-tools", row) : $(":scope > .pb-tools", row);
          $("[data-do=up]", tools).disabled = index === 0;
          $("[data-do=down]", tools).disabled = index === all.length - 1;
        });
      }
      for (const field of $$("[data-show-source]", list)) {
        const scope = field.closest("[data-item]") || field.closest("[data-block]");
        const source = $(`[data-field="${field.dataset.showSource}"]`, scope);
        field.hidden = source?.value !== field.dataset.showValue;
      }
    }

    function open(block, isOpen) {
      $(".pb-body", block).hidden = !isOpen;
      block.toggleAttribute("data-open", isOpen);
      $("[data-do=toggle]", block).setAttribute("aria-expanded", String(isOpen));
      if (!isOpen) {
        const texts = $$("[data-field]", block)
          .filter((f) => ["title", "body", "term", "question", "label", "caption", "text"].includes(f.dataset.field) && f.value)
          .map((f) => new DOMParser().parseFromString(f.value.replaceAll("<", " <"), "text/html").body.textContent.trim());
        $("[data-excerpt]", block).textContent = texts.slice(0, 4).join(" · ").slice(0, 140);
      }
    }

    function fromTemplate(selector, blockUid, itemUid = uid()) {
      const holder = document.createElement("template");
      holder.innerHTML = $(selector, editor).innerHTML.replaceAll("bbbb", blockUid).replaceAll("iiii", itemUid);
      return holder.content.firstElementChild;
    }

    const newItem = (block) => fromTemplate(`[data-item-template="${block.dataset.type}"]`, block.dataset.uid);

    function newBlock(type) {
      const block = fromTemplate(`[data-block-template="${type}"]`, uid());
      const items = $("[data-items]", block);
      if (items) items.append(newItem(block));
      return block;
    }

    function place(node, parent, after) {
      after ? after.after(node) : parent.append(node);
      refresh();
      changed(node);
    }

    const focusFirst = (node) => {
      const target = $("input:not([type=hidden]), textarea, select, trix-editor, [data-do=media]", node);
      target?.focus();
      node.scrollIntoView({ block: "nearest" });
    };

    function copyValues(from, to) {
      const sources = $$("[data-field]", from);
      $$("[data-field]", to).forEach((field, index) => {
        const source = sources[index];
        const media = field.closest("[data-media-field]");
        if (media) media.innerHTML = source.closest("[data-media-field]").innerHTML;
        // A text editor reads its hidden field once, when it is inserted.
        if (media) $("input", media).name = field.name;
        if (media) $("input", media).value = source.value;
        else if (field.type === "hidden") field.setAttribute("value", source.value);
        else field.value = source.value;
      });
    }

    function duplicate(block) {
      const copy = newBlock(block.dataset.type);
      const items = $("[data-items]", copy);
      if (items) items.replaceChildren(...rows($("[data-items]", block)).map(() => newItem(copy)));
      copyValues(block, copy);
      place(copy, list, block);
      focusFirst(copy);
      say(`${nameOf(block)} kopiert. Die Kopie steht darunter.`);
    }

    function move(row, step) {
      const all = rows(row.parentElement);
      const target = all[all.indexOf(row) + step];
      if (!target) return;
      const button = document.activeElement;
      step < 0 ? target.before(row) : target.after(row);
      refresh();
      changed(row);
      // At the end of the list the button is off, so the other one takes the focus.
      (button.disabled ? $(`[data-do=${step < 0 ? "down" : "up"}]`, button.parentElement) : button).focus();
      say(`${nameOf(row)} ist jetzt an Stelle ${rows(row.parentElement).indexOf(row) + 1} von ${all.length}.`);
    }

    function remove(row) {
      const note = $("[data-gone-template]", editor).content.firstElementChild.cloneNode(true);
      const name = nameOf(row);
      $("span", note).textContent = `${name} gelöscht.`;
      removed.set(note, row);
      changed(row);
      row.replaceWith(note);
      refresh();
      $("button", note).focus();
      say(`${name} gelöscht. Rückgängig ist möglich.`);
    }

    // Library

    async function loadChoices() {
      const query = new URLSearchParams({ kind: mediaField.dataset.kind, q: $("[data-library-search]", library).value });
      const target = $("[data-library-list]", library);
      try {
        const response = await fetch(`${editor.dataset.chooseUrl}?${query}`);
        if (!response.ok) throw new Error(response.status);
        target.innerHTML = await response.text();
      } catch {
        target.innerHTML = '<p class="pb-error">Die Mediathek ist gerade nicht erreichbar. Bitte versuchen Sie es noch einmal.</p>';
      }
    }

    function showUpload(isUpload) {
      $("[data-library-choose]", library).hidden = isUpload;
      $("[data-library-upload]", library).hidden = !isUpload;
      $("[data-library-question]", library).replaceChildren();
      $("[data-library-question]", library).hidden = true;
      if (isUpload) {
        const isPdf = mediaField.dataset.kind === "pdf";
        for (const name of ["alt", "is_decorative"]) $(`.pb-field-${name}`, library).hidden = isPdf;
        $("[type=file]", library).accept = isPdf ? ".pdf" : ".jpg,.jpeg,.png,.webp";
        showNeeded(library);
        $("[type=file]", library).focus();
      }
    }

    function useMedia({ id, title, thumb, info }) {
      $("input", mediaField).value = id;
      $("[data-media-title]", mediaField).textContent = title;
      $("[data-media-info]", mediaField).textContent = info;
      $("[data-media-verb]", mediaField).textContent = "Ersetzen";
      const image = $("img", mediaField);
      image.hidden = !thumb;
      if (thumb) image.src = thumb;
      mediaField.classList.remove("is-empty");
      changed(mediaField);
      library.close();
      $("button", mediaField).focus();
    }

    async function upload(button) {
      // These fields must not travel with the page itself, so they are collected by hand.
      const data = new FormData();
      for (const field of $$("[data-upload-fields] [name]", library)) {
        if (field.type === "file") field.files[0] && data.append(field.name, field.files[0]);
        else if (field.type !== "checkbox" || field.checked) data.append(field.name, field.value);
      }
      data.append("kind", mediaField.dataset.kind);
      const chosen = $("[type=file]", library).files;
      button.disabled = true;
      button.textContent = "Wird hochgeladen …";
      try {
        const response = await fetch(editor.dataset.uploadUrl, {
          method: "POST",
          body: data,
          headers: { "X-CSRFToken": $("[name=csrfmiddlewaretoken]", form).value },
        });
        if (response.ok) {
          for (const field of $$("[data-upload-fields] [name]", library)) {
            field.type === "checkbox" ? (field.checked = false) : (field.value = "");
          }
          await proceed(response);
        } else if (response.status === 422) {
          $("[data-upload-fields]", library).innerHTML = await response.text();
          detach();
          $("[type=file]", library).files = chosen;
          showUpload(true);
          $(".has-error :is(input, textarea, select)", library)?.focus();
        } else throw new Error(response.status);
      } catch {
        const note = document.createElement("p");
        note.className = "pb-error";
        note.textContent = "Das Hochladen hat nicht geklappt. Bitte versuchen Sie es noch einmal.";
        $("[data-upload-fields]", library).prepend(note);
      }
      button.disabled = false;
      button.textContent = "Hochladen und einfügen";
    }

    // The file is stored. Either it can be used, or a question about personal data is still open.
    async function proceed(response) {
      if (response.status !== 202) {
        const media = await response.json();
        return media.deleted ? (showUpload(false), loadChoices()) : useMedia(media);
      }
      const html = await response.text();
      $("[data-library-choose]", library).hidden = $("[data-library-upload]", library).hidden = true;
      const box = $("[data-library-question]", library);
      box.innerHTML = html;
      box.hidden = false;
      detach();
      ($("[type=date]", box) || box).focus();
    }

    async function answer(button) {
      const box = $("[data-library-question]", library);
      const data = new FormData();
      for (const field of $$("[name]", box)) data.append(field.name, field.value);
      data.append("_pii_answer", button.dataset.answer);
      button.disabled = true;
      try {
        const response = await fetch($("[data-answer-url]", box).dataset.answerUrl, {
          method: "POST",
          body: data,
          headers: { "X-CSRFToken": $("[name=csrfmiddlewaretoken]", form).value },
        });
        if (!response.ok) throw new Error(response.status);
        await proceed(response);
      } catch {
        button.disabled = false;
        const note = document.createElement("p");
        note.className = "pb-error";
        note.textContent = "Das hat nicht geklappt. Bitte versuchen Sie es noch einmal.";
        box.append(note);
      }
    }

    // Fields of the library belong to no form: otherwise they would overwrite the title of the page.
    function detach() {
      for (const field of $$("input, select, textarea", library)) field.setAttribute("form", "keine");
    }

    const actions = {
      toggle: (button, block) => open(block, $(".pb-body", block).hidden),
      up: (button, block, item) => move(item || block, -1),
      down: (button, block, item) => move(item || block, 1),
      duplicate: (button, block) => duplicate(block),
      remove: (button, block, item) => remove(item || block),
      undo: (button) => {
        const note = button.closest("[data-gone]");
        const row = removed.get(note);
        note.replaceWith(row);
        refresh();
        $("button", row).focus();
        say(`${nameOf(row)} ist wieder da.`);
      },
      "add-item": (button, block) => {
        const item = newItem(block);
        place(item, $("[data-items]", block));
        focusFirst(item);
      },
      insert: (button, block) => { insertAfter = block; palette.showModal(); },
      append: () => { insertAfter = null; palette.showModal(); },
      pick: (button) => {
        const block = newBlock(button.dataset.type);
        palette.close();
        place(block, list, insertAfter);
        focusFirst(block);
        say(`${nameOf(block)} eingefügt.`);
      },
      close: (button) => button.closest("dialog").close(),
      media: (button) => {
        mediaField = button.closest("[data-media-field]");
        $("[data-library-title]", library).textContent = mediaField.dataset.kind === "pdf" ? "PDF wählen" : "Bild wählen";
        $("[data-library-search]", library).value = "";
        showUpload(false);
        loadChoices();
        library.showModal();
      },
      "show-upload": () => showUpload(true),
      "show-choose": () => { showUpload(false); loadChoices(); },
      choose: (button) => useMedia(button.dataset),
      upload,
      answer,
    };

    editor.addEventListener("click", (event) => {
      if (event.target.matches("dialog")) return event.target.close();
      const button = event.target.closest("[data-do]");
      if (button) actions[button.dataset.do](button, button.closest("[data-block]"), button.closest("[data-item]"));
    });
    editor.addEventListener("change", (event) => {
      if (library.contains(event.target)) showNeeded(library);
      else refresh();
    });
    let timer;
    $("[data-library-search]", library).addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(loadChoices, 250);
    });
    editor.addEventListener("keydown", (event) => {
      // Enter in a single line would send the whole page.
      if (event.key !== "Enter" || !event.target.matches("input")) return;
      const link = event.target.closest("[data-trix-dialog]");
      if (!link) event.preventDefault();
    });

    window.pageEditor = {
      moved: (parent) => { refresh(); changed(parent); },
    };
    detach();
    refresh();
    const wrong = $(".pb-block.has-error", list);
    if (wrong) wrong.scrollIntoView({ block: "center" });
  }

  function startPreview(root) {
    const frame = $("iframe", root);
    const holder = $(".pb-frame", root);
    // A computer screen is wider than the space left here, so it is scaled as a whole. The page itself does not notice.
    function fit() {
      const width = Number($("[name=breite]:checked", root).value);
      const height = width === 390 ? 844 : 860;
      const scale = Math.min(1, holder.clientWidth / width);
      frame.width = width;
      frame.height = height;
      frame.style.transform = `scale(${scale})`;
      frame.style.marginInline = `${Math.max(0, (holder.clientWidth - width * scale) / 2)}px`;
      holder.style.height = `${height * scale}px`;
    }
    root.addEventListener("change", fit);
    new ResizeObserver(fit).observe(holder);
    $("[data-copy]", root)?.addEventListener("click", async () => {
      const field = $("[data-share]", root);
      field.select();
      try {
        await navigator.clipboard.writeText(field.value);
        $("[data-copied]", root).textContent = "Kopiert.";
      } catch {
        $("[data-copied]", root).textContent = "Markiert. Kopieren Sie mit Ctrl + C.";
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    $$("[data-page-editor]").forEach(start);
    $$("[data-preview]").forEach(startPreview);
    for (const form of $$(".pb-form")) {
      showNeeded(form);
      form.addEventListener("change", () => showNeeded(form));
    }
  });
})();
