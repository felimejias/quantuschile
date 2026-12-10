(() => {
  const key = "quantus.do.radar-prefill";
  const input = document.getElementById("pre-rut");
  if (input) {
    try {
      const saved = JSON.parse(sessionStorage.getItem(key) || "null");
      sessionStorage.removeItem(key);
      if (saved && Date.now() - saved.at < 10 * 60 * 1000 && !input.value) {
        input.value = saved.rut;
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    } catch (_) {
      // Storage may be unavailable; manual entry still works.
    }
  }

  const link = document.querySelector("[data-radar-watch]");
  if (!link) return;
  link.addEventListener("click", () => {
    try {
      sessionStorage.removeItem(key);
      if (link.dataset.rut) {
        sessionStorage.setItem(key, JSON.stringify({ rut: link.dataset.rut, at: Date.now() }));
      }
    } catch (_) {
      // Keep the normal link behavior without storage.
    }
    const token = document.querySelector('input[name="_csrf_token"]');
    if (token) {
      const data = new URLSearchParams({ _csrf_token: token.value });
      navigator.sendBeacon("/do/buscador/vigilar", data);
    }
  });
})();
