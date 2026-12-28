// A tutorial's video player: its own controls, the position written to the node while it plays, and the tutorial's other
// videos opened in place, so that the full screen and the speed stay.
// Nothing is asked of the node while the page is idle.
"use strict";

(() => {
  const player = document.getElementById("player");
  if (player === null) {
    return;
  }

  const WRITE_MS = 5000;
  const PATIENCE_MS = 1000;
  const MOVED_SECONDS = 0.25; // less than this is where the player was put, not a move
  const ELSEWHERE_SECONDS = 1;
  const SKIP_SECONDS = 10;
  const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2]; // the app's own
  const BOTTOM = 0.8; // the picture below this hides and shows the controls
  const ROOM_PIXELS = 48; // the least black below the picture that a finger finds
  const LEFT_KEY = "rehuco-left-at";
  const CANNOT_PLAY = "This device cannot play this video.";
  const CANNOT_READ = "The video cannot be read now.";

  const find = (selector) => player.querySelector(selector);
  const video = find("video");
  const picture = find(".player-picture");
  const controls = find(".player-controls");
  const seek = find(".player-seek");
  const fullButton = find(".player-full");
  const offer = find(".player-offer");
  const unsaved = find(".player-unsaved");
  const refused = find(".player-refused");

  // --- the video shown

  let shown = read(player);
  let ready = false; // whether the video is where it starts: a position before that is nobody's
  let position = shown.start;
  let speed = 1;
  let dragging = false;
  let going = false; // whether it plays, a drag that reached the end while it did included
  let wanted = 0; // the latest video asked for

  function read(element) {
    const { key, progress, stored, start } = element.dataset;
    return { key, progress, stored: Number(stored), start: Number(start) };
  }

  function clock(seconds) {
    const whole = Math.max(0, Math.floor(seconds));
    const two = (number) => String(number).padStart(2, "0");
    const [hours, minutes] = [Math.floor(whole / 3600), Math.floor(whole / 60) % 60];
    return hours > 0 ? `${hours}:${two(minutes)}:${two(whole % 60)}` : `${minutes}:${two(whole % 60)}`;
  }

  function length() {
    return Number.isFinite(video.duration) && video.duration > 0 ? video.duration : null;
  }

  function name(button, text) {
    button.title = text;
    button.setAttribute("aria-label", text);
  }

  function showPosition() {
    const total = length();
    seek.max = total ?? 0;
    if (!dragging) {
      seek.value = position;
    }
    const at = dragging ? Number(seek.value) : position;
    seek.setAttribute("aria-valuetext", clock(at));
    find(".player-clock").textContent = `${clock(at)} / ${total === null ? "-:--" : clock(total)}`;
  }

  function showPlaying() {
    for (const button of player.querySelectorAll(".player-play")) {
      button.classList.toggle("player-pause", !video.paused);
      name(button, video.paused ? "Play" : "Pause");
    }
  }

  function refuse(text) {
    write(); // how far a file that broke off was watched
    ready = false;
    video.pause();
    refused.textContent = text;
    refused.hidden = false;
    video.hidden = true;
  }

  function load(source, start) {
    ready = false;
    position = start;
    shown.start = start;
    refused.hidden = true;
    video.hidden = false;
    // a new file starts at the default speed
    video.defaultPlaybackRate = speed;
    video.src = source;
    going = false;
    showPosition();
    showPlaying(); // a new file is paused, and no event says so
  }

  function onMetadata() {
    if (video.videoWidth === 0) {
      // some browsers play the sound of a picture they cannot decode
      refuse(CANNOT_PLAY);
      return;
    }
    player.style.setProperty("--ratio", video.videoWidth / video.videoHeight);
    if (shown.start > 0) {
      video.currentTime = shown.start;
    }
    position = known = video.currentTime;
    ready = true;
    showPosition();
  }

  async function onError() {
    const { key } = shown;
    const code = video.error?.code;
    let readable = code !== MediaError.MEDIA_ERR_NETWORK;
    if (readable) {
      // the same error stands for a file that does not answer
      try {
        readable = (await fetch(video.currentSrc, { method: "HEAD" })).ok;
      } catch {
        readable = false;
      }
    }
    if (key === shown.key && video.error !== null) {
      refuse(readable ? CANNOT_PLAY : CANNOT_READ);
    }
  }

  // --- the position, written and heard

  let known = shown.start; // where this page put the player or last wrote it: only a move from there is written
  let ours = [shown.stored]; // the positions the node may hold without another device having written
  let waiting = null; // the latest position not sent yet
  let line = Promise.resolve(); // one request at a time, so that an older position never lands on a newer
  let timer = null;
  const percents = new Map();

  // As the node writes it: a check mark in place of 100%.
  function mark(row, percent) {
    row.querySelector("small")?.remove();
    if (percent !== null) {
      const small = document.createElement("small");
      small.textContent = percent === 100 ? "✓" : `${percent}%`;
      if (percent === 100) {
        small.className = "watched";
        small.setAttribute("role", "img");
        small.setAttribute("aria-label", "Watched");
      }
      row.append(" ", small);
    }
  }

  function showPercents() {
    for (const link of find(".tree").querySelectorAll("a[data-video]")) {
      const percent = percents.get(link.dataset.video);
      if (percent !== undefined) {
        mark(link, percent);
      }
    }
    for (const folder of find(".tree").querySelectorAll("details")) {
      const videos = [...folder.querySelectorAll("a[data-video]")];
      const watched = videos.length > 0 && videos.every((link) => link.querySelector(".watched") !== null);
      mark(folder.querySelector("summary"), watched ? 100 : null);
    }
  }

  function heard(key, answer) {
    if (answer.percent !== null) {
      percents.set(key, answer.percent);
      showPercents();
    }
  }

  // What to send, when this page moved the video since it last did.
  function move() {
    const at = video.ended ? (length() ?? position) : video.currentTime; // the last timeupdate may be old
    // where a drag passes is not where the user is
    if (!ready || dragging || Math.abs(at - known) < MOVED_SECONDS) {
      return null;
    }
    known = at;
    ours.push(at);
    const body = new URLSearchParams({ file: shown.key, position: at });
    if (length() !== null) {
      body.set("duration", length());
    }
    return { video: shown, at, body };
  }

  async function send() {
    const sent = waiting;
    waiting = null;
    if (sent === null) {
      return;
    }
    let saved = false;
    try {
      // kept alive: the page may be left right after a pause
      const response = await fetch(sent.video.progress, { method: "POST", body: sent.body, keepalive: true });
      if (response.ok) {
        saved = true;
        heard(sent.video.key, await response.json());
      }
    } catch {
      // the node does not answer
    }
    unsaved.hidden = saved;
    if (sent.video === shown) {
      if (saved) {
        ours = ours.slice(ours.indexOf(sent.at));
      } else {
        known = NaN; // is written again at the next occasion, moved or not
      }
    }
  }

  function write() {
    const moved = move();
    if (moved !== null) {
      if (waiting !== null && waiting.video !== moved.video) {
        const { video: { progress }, body } = waiting;
        navigator.sendBeacon(progress, body); // another video's last position is never replaced
      }
      waiting = moved;
      line = line.then(send);
    }
  }

  // The page may be gone before an answer: a beacon outlives it.
  function leave() {
    const moved = move();
    if (moved !== null && waiting !== null && waiting.video !== moved.video) {
      navigator.sendBeacon(waiting.video.progress, waiting.body);
    }
    const last = moved ?? waiting;
    waiting = null;
    if (last !== null) {
      navigator.sendBeacon(last.video.progress, last.body);
      try {
        sessionStorage.setItem(LEFT_KEY, JSON.stringify([last.video.progress, last.video.key, last.at]));
      } catch {
        // a page loaded again may then offer this position as another device's
      }
    }
  }

  // A page loaded again was read by the node before the beacon of the one it replaces landed: that position is ours.
  function recall() {
    try {
      const [progress, key, at] = JSON.parse(sessionStorage.getItem(LEFT_KEY)) ?? [];
      if (progress === shown.progress && key === shown.key) {
        ours.push(at);
      }
    } catch {
      // a browser that keeps nothing for the page
    }
  }

  // Ask whether another device moved this video, and offer its position.
  function ask() {
    const asked = shown;
    line = line.then(async () => {
      try {
        const response = await fetch(`${asked.progress}?file=${encodeURIComponent(asked.key)}`);
        if (!response.ok || asked !== shown) {
          return;
        }
        const answer = await response.json();
        if (asked !== shown || ours.some((at) => Math.abs(at - answer.position) < ELSEWHERE_SECONDS)) {
          return;
        }
        heard(asked.key, answer);
        ours.push(answer.position); // offered once
        offer.dataset.position = answer.position;
        offer.querySelector("span").textContent = clock(answer.position);
        offer.hidden = false;
      } catch {
        // the node does not answer: a write says so
      }
    });
  }

  function stopTimer() {
    clearInterval(timer);
    timer = null;
  }

  // --- playing

  async function play() {
    if (!refused.hidden) {
      load(video.src.split("#")[0], position);
    }
    try {
      await video.play();
    } catch {
      // refused without a tap, or a file that does not play, which its error tells
    }
  }

  function toggle() {
    if (video.paused) {
      ask();
      play();
    } else {
      video.pause();
    }
  }

  function jump(to) {
    if (ready) {
      video.currentTime = Math.min(Math.max(to, 0), length() ?? to);
    }
  }

  function changeSpeed(by) {
    const at = SPEEDS.indexOf(speed) + by;
    speed = SPEEDS[Math.min(Math.max(at, 0), SPEEDS.length - 1)];
    video.playbackRate = speed;
    showSpeed();
  }

  function showSpeed() {
    find(".player-speed").textContent = `${speed}x`;
    // not disabled: a tap on a disabled button lands on the row, which hides the controls
    find(".player-faster").setAttribute("aria-disabled", speed === SPEEDS.at(-1));
    find(".player-slower").setAttribute("aria-disabled", speed === SPEEDS[0]);
  }

  // Open another of the tutorial's videos in place: its page is fetched, and what differs is taken from it.
  async function open(address, { playing = false } = {}) {
    write();
    wanted += 1;
    const asked = wanted;
    let page = null;
    // what was just written is in the page, unless the node is slow to write it
    await Promise.race([line, new Promise((resolve) => setTimeout(resolve, PATIENCE_MS))]);
    try {
      const response = await fetch(address);
      page = response.ok ? new DOMParser().parseFromString(await response.text(), "text/html") : null;
    } catch {
      // the browser says it better
    }
    if (asked !== wanted) {
      return;
    }
    const other = page?.getElementById("player") ?? null;
    if (other === null) {
      // the session ended, or the file is gone: the whole page says so
      location.assign(address);
      return;
    }
    write(); // the video went on while the page was fetched
    stopTimer();
    shown = read(other);
    known = shown.start;
    ours = [shown.stored];
    offer.hidden = true;
    for (const step of [".player-previous", ".player-next"]) {
      const href = other.querySelector(step).getAttribute("href");
      if (href === null) {
        find(step).removeAttribute("href");
      } else {
        find(step).setAttribute("href", href);
      }
    }
    find(".player-name").textContent = other.querySelector(".player-name").textContent;
    document.getElementById("file-name").textContent = page.getElementById("file-name").textContent;
    find(".tree").replaceWith(other.querySelector(".tree"));
    showPercents();
    history.replaceState(null, "", address);
    load(other.querySelector("video").getAttribute("src").split("#")[0], playing ? 0 : shown.start);
    if (playing) {
      play();
    }
  }

  video.addEventListener("loadedmetadata", onMetadata);
  video.addEventListener("error", onError);
  video.addEventListener("durationchange", showPosition);
  video.addEventListener("timeupdate", () => {
    if (ready) {
      position = video.currentTime;
      showPosition();
    }
  });
  video.addEventListener("play", () => {
    going = true;
    showPlaying();
    if (timer === null) {
      timer = setInterval(write, WRITE_MS);
    }
  });
  video.addEventListener("pause", () => {
    showPlaying();
    stopTimer();
    going &&= video.ended; // the end pauses it too, just before it is told
    if (ready) {
      position = video.currentTime;
      write();
    }
  });
  video.addEventListener("seeked", () => {
    if (ready && !dragging) {
      position = video.currentTime;
      showPosition();
      write();
    }
  });
  video.addEventListener("ended", () => {
    if (dragging) {
      return; // letting go there ends it
    }
    const played = going;
    going = false;
    const next = find(".player-next").getAttribute("href");
    write();
    if (played && next !== null && find(".player-continuous").getAttribute("aria-pressed") === "true") {
      open(next, { playing: true });
    }
  });

  addEventListener("pagehide", leave);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      leave();
    } else {
      ask();
    }
  });

  // --- the controls

  for (const button of player.querySelectorAll(".player-play")) {
    button.addEventListener("click", toggle);
  }
  find(".player-back").addEventListener("click", () => jump(video.currentTime - SKIP_SECONDS));
  find(".player-forward").addEventListener("click", () => jump(video.currentTime + SKIP_SECONDS));
  find(".player-faster").addEventListener("click", () => changeSpeed(1));
  find(".player-slower").addEventListener("click", () => changeSpeed(-1));
  offer.querySelector("button").addEventListener("click", () => {
    offer.hidden = true;
    jump(Number(offer.dataset.position));
  });

  seek.addEventListener("input", () => {
    dragging = true;
    showPosition();
    if (!video.seeking) {
      jump(Number(seek.value)); // the picture follows, one seek at a time
    }
  });
  seek.addEventListener("change", () => {
    const to = Number(seek.value);
    dragging = false;
    jump(to);
    if (going && video.paused && to < length()) {
      play(); // dragged to the end and back
    }
  });
  // a drag that ends where it began changes nothing
  for (const end of ["pointerup", "pointercancel"]) {
    seek.addEventListener(end, () => {
      dragging = false;
    });
  }

  // --- the full screen

  function isFull() {
    return document.fullscreenElement === player;
  }

  function showSize() {
    player.classList.toggle("filled", isFull());
    if (!isFull()) {
      player.classList.remove("bare");
    }
    fullButton.classList.toggle("player-exit", isFull());
    name(fullButton, isFull() ? "Exit full screen" : "Full screen");
  }

  fullButton.addEventListener("click", async () => {
    try {
      await (isFull() ? document.exitFullscreen() : player.requestFullscreen());
    } catch {
      // the browser said no
    }
  });
  document.addEventListener("fullscreenchange", showSize);

  // --- taps

  document.addEventListener("click", (event) => {
    const link = event.target.closest(".tree a[data-video], .bar-middle a[href]");
    // a click that asks for a new tab or window keeps its meaning
    if (link === null || event.ctrlKey || event.metaKey || event.shiftKey) {
      return;
    }
    event.preventDefault();
    if (new URL(link.href).searchParams.get("file") !== shown.key) {
      open(link.getAttribute("href"));
    }
  });

  player.addEventListener("click", (event) => {
    if (event.target === player) {
      player.classList.toggle("bare");
    } else if (controls.contains(event.target)) {
      if (event.target.closest("button, input") === null) {
        player.classList.add("bare");
      }
    } else if (picture.contains(event.target)) {
      const box = picture.getBoundingClientRect();
      const low = event.clientY > box.top + box.height * BOTTOM;
      const room = innerHeight - box.bottom >= ROOM_PIXELS;
      if (low && !room) {
        player.classList.toggle("bare");
      } else {
        toggle();
      }
    }
  });

  // --- ready

  video.controls = false;
  controls.hidden = false;
  fullButton.hidden = !document.fullscreenEnabled;
  find(".bar-middle .player-play").hidden = false;
  recall();
  showSize();
  showSpeed();
  showPosition();
  showPlaying();
  if (video.error !== null) {
    onError();
  } else if (video.readyState >= HTMLMediaElement.HAVE_METADATA) {
    onMetadata();
  }
})();
