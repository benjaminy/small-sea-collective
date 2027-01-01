// While a person's click is being carried out, turn its button off and say so next to it.
// Some steps take a minute on slow cloud storage. Without this, the page looks
// dead, and a second click would do the whole thing again.
// The Manager and Files each have a copy of this file; a micro test keeps them the same.
(() => {
  const WORDS = [[400, "Working…"], [5000, "Still working. Cloud storage can take a minute or more."]];
  const running = new Map();

  function buttonOf(detail) {
    if (detail.requestConfig.verb === "get") return null;
    if (detail.elt.matches("button")) return detail.elt;
    if (!detail.elt.matches("form")) return null; // the page asked by itself
    return detail.elt.querySelector("button:not([type=button])");
  }

  document.addEventListener("htmx:beforeSend", ({ detail }) => {
    const button = buttonOf(detail);
    if (!button) return;
    const note = document.createElement("span");
    note.className = "busy-note";
    note.setAttribute("role", "status");
    button.after(note);
    button.disabled = true;
    const timers = WORDS.map(([wait, words]) => setTimeout(() => { note.textContent = words; }, wait));
    running.set(detail.xhr, () => {
      timers.forEach(clearTimeout);
      note.remove();
      button.disabled = false;
    });
  });

  // htmx also sends this after a request that failed or was dropped.
  document.addEventListener("htmx:afterRequest", ({ detail }) => {
    const done = running.get(detail.xhr);
    running.delete(detail.xhr);
    if (done) done();
  });
})();
