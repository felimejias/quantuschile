(() => {
  const disclosure = document.querySelector(".qd-disclosure");
  if (!disclosure) return;
  const trigger = disclosure.querySelector("summary");

  document.addEventListener("click", (event) => {
    if (disclosure.open && !disclosure.contains(event.target)) disclosure.open = false;
  });

  disclosure.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !disclosure.open) return;
    disclosure.open = false;
    trigger.focus();
  });

  disclosure.addEventListener("click", (event) => {
    if (event.target.closest("a")) disclosure.open = false;
  });
})();
