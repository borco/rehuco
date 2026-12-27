// The bar of a tutorial's pages: the files dropped down from it, and whether videos follow one another.
"use strict";

(() => {
  const KEY = "rehuco-continuous-play";

  const filesButton = document.querySelector(".files-button");
  const panel = document.querySelector(".files-panel");
  const shade = document.querySelector(".files-shade");
  const continuousButton = document.querySelector(".player-continuous");

  // --- the files

  function closePanel() {
    if (panel.contains(document.activeElement)) {
      filesButton.focus(); // or the keyboard starts again at the page's top
    }
    panel.hidden = true;
    shade.hidden = true;
    filesButton.setAttribute("aria-expanded", "false");
  }

  function openPanel() {
    panel.hidden = false;
    shade.hidden = false;
    filesButton.setAttribute("aria-expanded", "true");
    const current = panel.querySelector("[aria-current]");
    if (current !== null) {
      // the panel alone: scrollIntoView would move the page too
      const from = current.getBoundingClientRect().top - panel.getBoundingClientRect().top;
      panel.scrollTop = from - panel.clientHeight / 2;
    }
  }

  // a tutorial that cannot be read has no files to show
  if (panel !== null) {
    filesButton.hidden = false;
    filesButton.addEventListener("click", () => (panel.hidden ? openPanel() : closePanel()));
    shade.addEventListener("click", closePanel); // Safari tells no tap on what listens to none

    // Before anything else hears it: a tap outside the open panel only closes it.
    document.addEventListener(
      "click",
      (event) => {
        if (!panel.hidden && !panel.contains(event.target) && !filesButton.contains(event.target)) {
          event.preventDefault();
          event.stopPropagation();
          closePanel();
        }
      },
      true,
    );
    panel.addEventListener("click", (event) => {
      if (event.target.closest("a") !== null) {
        closePanel(); // a video opens in place, under it
      }
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !panel.hidden) {
        closePanel();
      }
    });
  }

  // --- continuous play

  function setContinuous(on) {
    continuousButton.setAttribute("aria-pressed", String(on));
    continuousButton.title = `Continuous play: ${on ? "on" : "off"}`;
    continuousButton.setAttribute("aria-label", continuousButton.title);
  }

  // a tutorial with no video has none to follow
  if (continuousButton !== null) {
    try {
      setContinuous(localStorage.getItem(KEY) !== "false");
    } catch {
      setContinuous(true); // a browser that keeps nothing for the page
    }
    continuousButton.hidden = false;
    continuousButton.addEventListener("click", () => {
      const on = continuousButton.getAttribute("aria-pressed") !== "true";
      setContinuous(on);
      try {
        localStorage.setItem(KEY, on);
      } catch {
        // the choice holds for this page alone
      }
    });
  }
})();
