"use strict";
// Everything works without this file. It saves taps and page loads.
document.documentElement.classList.add("js");

// The reader's own date, since the server may be in another time zone.
function fillToday(root) {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const today = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  for (const input of root.querySelectorAll("[data-today]")) input.value = today;
}
fillToday(document);
document.addEventListener("submit", (event) => fillToday(event.target), true);

// A cover that can't be loaded gives way to the title underneath it.
function dropBroken(img) {
  const choices = img.closest(".covers");
  if (!choices) return img.remove();
  img.closest("li").remove();
  document.getElementById("no-covers").hidden = choices.children.length > 0;
}
document.addEventListener("error", (event) => {
  if (event.target.matches?.(".cover img")) dropBroken(event.target);
}, true);
for (const img of document.querySelectorAll(".cover img")) {
  if (img.complete && !img.naturalWidth && img.loading !== "lazy") dropBroken(img);
}

// Switching to "Year only" keeps the year of the date that was there.
for (const box of document.querySelectorAll(".dates [type=checkbox]")) {
  box.addEventListener("change", () => {
    const field = box.closest("fieldset");
    const day = field.querySelector(".day");
    if (box.checked && day.value) field.querySelector(".year").value = day.value.slice(0, 4);
  });
}

// Ratings save as soon as a star is tapped.
for (const form of document.querySelectorAll("[data-autosave]")) {
  const status = form.querySelector("[role=status]");
  const clear = form.querySelector("[data-clear]");
  const chosen = () => form.querySelector("input:checked");
  let latest = 0;
  const save = async () => {
    const turn = ++latest;
    clear.hidden = !chosen();
    status.textContent = "Saving";
    let ok = false;
    try {
      const answer = await fetch(form.action, {
        method: "POST",
        headers: { "X-Autosave": "1" },
        body: new URLSearchParams({ half_stars: chosen()?.value ?? "" }),
      });
      ok = answer.status === 204;
    } catch { /* offline: reported below */ }
    if (turn === latest) status.textContent = ok ? "Saved" : "Not saved. Check your connection and tap again.";
  };
  clear.hidden = !chosen();
  form.addEventListener("change", save);
  clear.addEventListener("click", () => { chosen().checked = false; save(); });
}

// Picking an image uploads it.
for (const form of document.querySelectorAll("[data-upload]")) {
  form.addEventListener("change", () => {
    if (!form.querySelector("input").files.length) return;
    form.querySelector("label").firstChild.data = "Uploading… ";
    form.requestSubmit();
  });
}

for (const button of document.querySelectorAll("[data-share]")) {
  const field = document.getElementById(button.dataset.share);
  if (!navigator.share && !navigator.clipboard) continue;
  if (!navigator.share) button.textContent = "Copy link";
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      if (navigator.share) await navigator.share({ url: field.value });
      else { await navigator.clipboard.writeText(field.value); button.textContent = "Copied"; }
    } catch { field.select(); }
  });
}

const find = document.querySelector(".find");
if (find) {
  const input = find.querySelector("input");
  const results = document.getElementById("results");
  const searching = document.getElementById("searching");
  let timer, running;

  const address = (q) => {
    const fields = new URLSearchParams(new FormData(find));
    fields.set("q", q);
    return `/search?${fields}`;
  };

  // Fetches results into the page, saying so if it takes `patience` ms or more.
  const search = async (q, patience) => {
    clearTimeout(timer);
    running?.abort();
    const turn = running = new AbortController();
    const show = () => {
      searching.querySelector("span").textContent = `Searching for “${q}”`;
      searching.hidden = false;
      results.classList.add("old");
    };
    const notice = q ? setTimeout(show, patience) : 0;
    let page = null;
    try {
      const answer = await fetch(`${address(q)}&part=1`, { signal: turn.signal });
      if (answer.ok && !answer.redirected) page = await answer.text();
    } catch { /* a newer search took over, or the phone is offline */ }
    clearTimeout(notice);
    if (turn !== running) return true;
    searching.hidden = true;
    results.classList.remove("old");
    if (page !== null) results.innerHTML = page;
    return page !== null;
  };

  find.addEventListener("submit", async (event) => {
    const q = input.value.trim();
    event.preventDefault();
    if (!q) return;
    input.blur();
    const url = address(q);
    // If it fails, load the page in full, which can show what went wrong.
    if (await search(q, 0)) history.replaceState(null, "", url);
    else location.assign(url);
  });

  // Results as you type, only when the fast index is installed.
  if ("live" in find.dataset) {
    input.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const q = input.value.trim();
        if (q && q.length < 3) return;
        const url = address(q);
        if (await search(q, 200) && input.value.trim() === q) history.replaceState(null, "", url);
      }, 180);
    });
  }
}

// What's typed into these forms is easy to lose, so it is kept on this device
// until it's saved, and leaving without saving asks first.
const DRAFTS = "betterreads-draft ";
const kept = [...document.querySelectorAll("form[data-keep]")];
if (kept.length) {
  const asking = document.getElementById("leaving");
  let pending = []; // The forms being asked about,
  let leave = null; // and where the reader was going.
  let left = false; // They've saved, or chose not to.
  let guarded = Boolean(history.state?.kept); // Still so after a reload.

  const fields = (form) => [...form.elements].filter((field) => field.name && field.type !== "hidden");
  const now = (field) => (field.type === "checkbox" ? field.checked : field.value);
  const before = (field) => (field.type === "checkbox" ? field.defaultChecked : field.defaultValue);
  const changed = (form) => fields(form).filter((field) => now(field) !== before(field));
  const unsaved = () => (left ? [] : kept.filter((form) => changed(form).length));
  const place = (form) => `${DRAFTS}${form.dataset.reader} ${new URL(form.action).pathname}`;
  const years = (form) => `${changed(form).length} ${changed(form).length === 1 ? "year" : "years"}`;

  const store = (form) => {
    const draft = changed(form).map((field) => [field.name, before(field), now(field)]);
    try {
      if (draft.length) localStorage.setItem(place(form), JSON.stringify(draft));
      else localStorage.removeItem(place(form));
    } catch { /* storage is turned off */ }
  };
  const update = (form, note = "Not saved yet") => {
    const some = changed(form).length > 0;
    const button = form.querySelector("button");
    form.querySelector("[data-unsaved]").textContent = some ? note : "";
    if (form.dataset.keep === "years") {
      form.querySelector(".savebar").classList.toggle("unsaved", some);
      button.textContent = some ? `Save ${years(form)}` : "Save years";
    } else if (form.dataset.keep === "dates") {
      button.classList.toggle("main", some);
    }
    store(form);
    if (some && !guarded) {
      guarded = true;
      history.pushState({ kept: true }, ""); // So that going back can be asked about too.
    }
  };
  const ask = (forms, go) => {
    [pending, leave] = [forms, go];
    const what = [...new Set(forms.map((form) => form.dataset.keep === "years" ? years(form) : form.dataset.keep))];
    asking.querySelector("p").textContent = `You haven’t saved your ${what.join(" or ")}.`;
    if (!asking.open) asking.showModal();
  };

  for (const form of kept) {
    let restored = false;
    try {
      const draft = JSON.parse(localStorage.getItem(place(form))) ?? [];
      for (const field of fields(form)) {
        // Only where nothing newer has been saved since.
        const [, was, value] = draft.find(([name]) => name === field.name) ?? [];
        if (value === undefined || was !== before(field)) continue;
        if (field.type === "checkbox") field.checked = value;
        else field.value = value;
        restored = true;
      }
    } catch { /* nothing usable was kept */ }
    if (restored && form.closest("details")) form.closest("details").open = true;
    update(form, restored ? "Not saved last time" : undefined);
    form.addEventListener("input", () => update(form));
    form.addEventListener("change", () => update(form));
  }

  document.addEventListener("click", (event) => {
    const link = event.target.closest?.("a[href]");
    if (!link || !unsaved().length) return;
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    ask(unsaved(), () => location.assign(link.href));
  });
  document.addEventListener("submit", (event) => {
    if (left || event.defaultPrevented) return;
    const [form, button] = [event.target, event.submitter];
    const others = unsaved().filter((other) => other !== form);
    if (!others.length) left = true;
    else {
      // Any button here loads a new page, which would lose the other forms.
      event.preventDefault();
      ask(others, () => form.requestSubmit(button));
    }
  });
  addEventListener("popstate", () => {
    if (!guarded) return;
    if (!unsaved().length) return history.back();
    history.pushState({ kept: true }, "");
    ask(unsaved(), () => history.go(-2));
  });
  // Closing or reloading the page can only show the browser's own question.
  addEventListener("beforeunload", (event) => { if (unsaved().length) event.preventDefault(); });
  addEventListener("pageshow", (event) => { if (event.persisted) left = false; });

  const save = async (form) => {
    const answer = await fetch(form.action, {
      method: "POST", body: new URLSearchParams(new FormData(form)),
    }).catch(() => null);
    return answer?.ok && new URL(answer.url).pathname !== "/login";
  };
  asking.addEventListener("click", async (event) => {
    const choice = event.target.value;
    if (!choice) return;
    asking.close();
    if (choice === "stay") return;
    if (choice === "save") {
      if (!pending.every((form) => form.reportValidity())) return;
      for (const form of pending) {
        if (await save(form)) continue;
        left = true;
        return form.requestSubmit(); // In full, which shows what went wrong.
      }
    }
    left = true;
    for (const form of pending) {
      try { localStorage.removeItem(place(form)); } catch { /* storage is turned off */ }
    }
    leave();
  });
}

// Nothing typed is left behind for whoever uses this device next.
document.querySelector("form[action='/logout']")?.addEventListener("submit", () => {
  try {
    for (const key of Object.keys(localStorage)) if (key.startsWith(DRAFTS)) localStorage.removeItem(key);
  } catch { /* storage is turned off */ }
});
