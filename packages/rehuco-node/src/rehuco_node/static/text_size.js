// The size of the pages' text, in percent of the browser's own, one after another at each click of the header's button
// and kept by this browser.
// Loaded in the head, before anything is drawn, so a page never flashes in another size.
"use strict";

(() => {
  const KEY = "rehuco-text-size";
  const SIZES = [100, 115, 130, 85];

  function chosen() {
    try {
      const size = Number(localStorage.getItem(KEY));
      return SIZES.includes(size) ? size : SIZES[0];
    } catch {
      return SIZES[0]; // a browser that keeps nothing for the page
    }
  }

  function apply(size) {
    document.documentElement.style.setProperty("--text-size", `${size}%`);
    const button = document.getElementById("text-size");
    if (button !== null) {
      button.dataset.shows = size;
      button.title = `Text size: ${size}%`;
      button.setAttribute("aria-label", button.title);
    }
  }

  apply(chosen());

  document.addEventListener("DOMContentLoaded", () => {
    apply(chosen());
    const button = document.getElementById("text-size");
    button.hidden = false;
    button.addEventListener("click", () => {
      const size = SIZES[(SIZES.indexOf(Number(button.dataset.shows)) + 1) % SIZES.length];
      apply(size);
      try {
        localStorage.setItem(KEY, size);
      } catch {
        // the choice holds for this page alone
      }
    });
  });

  // another page of this browser changed it
  addEventListener("storage", () => apply(chosen()));
  // a page brought back by the browser's Back button is not loaded again
  addEventListener("pageshow", () => apply(chosen()));
})();
