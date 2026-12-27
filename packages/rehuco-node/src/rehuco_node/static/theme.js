// The page's colors: the device's own (auto), light or dark, one after another at each click of the header's button,
// as in the app, and kept by this browser.
// Loaded in the head, before anything is drawn, so a page never flashes in the other colors.
"use strict";

(() => {
  const KEY = "rehuco-theme";
  const THEMES = ["auto", "light", "dark"];

  function chosen() {
    try {
      const theme = localStorage.getItem(KEY);
      return THEMES.includes(theme) ? theme : "auto";
    } catch {
      return "auto"; // a browser that keeps nothing for the page
    }
  }

  function apply(theme) {
    if (theme === "auto") {
      delete document.documentElement.dataset.theme;
    } else {
      document.documentElement.dataset.theme = theme;
    }
    const button = document.getElementById("theme");
    if (button !== null) {
      button.dataset.shows = theme;
      button.title = `Colors: ${theme}`;
      button.setAttribute("aria-label", button.title);
    }
  }

  apply(chosen());

  document.addEventListener("DOMContentLoaded", () => {
    apply(chosen());
    const button = document.getElementById("theme");
    button.hidden = false;
    button.addEventListener("click", () => {
      const theme = THEMES[(THEMES.indexOf(button.dataset.shows) + 1) % THEMES.length];
      apply(theme);
      try {
        localStorage.setItem(KEY, theme);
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
