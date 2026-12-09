// Native details remain usable without JavaScript; this keeps each group tidy.
document.querySelectorAll('[data-exclusive-group]').forEach((group) => {
  group.addEventListener('toggle', (event) => {
    const opened = event.target;
    if (!(opened instanceof HTMLDetailsElement) || !opened.open || opened.parentElement !== group) return;
    group.querySelectorAll(':scope > details[open]').forEach((item) => {
      if (item !== opened) item.open = false;
    });
  }, true);
});
