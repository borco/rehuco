// A small copy of a tutorial's title at the top of the window, once the title itself is scrolled out of it.
"use strict";

(() => {
  const bar = document.getElementById("title-bar");
  const title = document.querySelector(".heading h1");
  new IntersectionObserver((entries) => {
    bar.hidden = entries.at(-1).isIntersecting;
  }).observe(title);
})();
