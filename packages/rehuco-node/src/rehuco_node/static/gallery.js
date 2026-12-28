// A tutorial's screenshots: one large picture over a row of thumbnails, and the same again filling the window when the
// picture is clicked. The two always show the same picture.
"use strict";

(() => {
  const gallery = document.getElementById("gallery");
  if (gallery === null) {
    return;
  }

  const dialog = document.createElement("dialog");
  dialog.className = "lightbox";
  dialog.setAttribute("aria-label", "Screenshots");
  const close = document.createElement("button");
  close.type = "button";
  close.className = "close";
  close.setAttribute("aria-label", "Close");
  const maximized = gallery.cloneNode(true);
  maximized.removeAttribute("id");
  dialog.append(close, maximized);
  document.body.append(dialog);

  const views = [gallery, maximized].map((view) => ({
    link: view.querySelector(".stage a"),
    image: view.querySelector(".stage img"),
    previous: view.querySelector(".previous"),
    next: view.querySelector(".next"),
    strip: view.querySelector(".thumbnails"),
    thumbnails: [...view.querySelectorAll(".thumbnails a")],
  }));
  const count = Math.max(views[0].thumbnails.length, 1); // a single picture has no thumbnail
  let current = 0;

  function reveal(view) {
    const thumbnail = view.thumbnails[current];
    if (thumbnail !== undefined) {
      // the row alone: scrollIntoView would move the page too
      view.strip.scrollLeft = thumbnail.offsetLeft - (view.strip.clientWidth - thumbnail.clientWidth) / 2;
    }
  }

  // The last picture leads to the first and the first to the last.
  function show(index) {
    current = (index + count) % count;
    for (const view of views) {
      const thumbnail = view.thumbnails[current];
      if (thumbnail !== undefined) {
        view.link.href = thumbnail.href;
        view.image.src = thumbnail.href;
        view.image.alt = thumbnail.querySelector("img").alt;
      }
      view.thumbnails.forEach((other, at) => {
        if (at === current) {
          other.setAttribute("aria-current", "true");
        } else {
          other.removeAttribute("aria-current");
        }
      });
      view.previous.hidden = view.next.hidden = count === 1;
      reveal(view);
    }
  }

  // a click that asks for a new tab or window keeps its meaning
  function onPlainClick(link, action) {
    link.addEventListener("click", (event) => {
      if (!event.ctrlKey && !event.metaKey && !event.shiftKey) {
        event.preventDefault();
        action();
      }
    });
  }

  for (const view of views) {
    view.previous.addEventListener("click", () => show(current - 1));
    view.next.addEventListener("click", () => show(current + 1));
    view.thumbnails.forEach((thumbnail, at) => onPlainClick(thumbnail, () => show(at)));
  }
  onPlainClick(views[0].link, () => {
    dialog.showModal();
    reveal(views[1]); // a closed dialog has no size to scroll by
  });
  onPlainClick(views[1].link, () => dialog.close());
  close.addEventListener("click", () => dialog.close());

  document.addEventListener("keydown", (event) => {
    if (dialog.open && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
      event.preventDefault();
      show(current + (event.key === "ArrowLeft" ? -1 : 1));
    }
  });

  show(0);
})();
