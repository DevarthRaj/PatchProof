for (const carousel of document.querySelectorAll("[data-report-carousel]")) {
  const frames = [...carousel.querySelectorAll(".report-frame")];
  if (frames.length < 2) continue;
  const controls = carousel.querySelector(".report-controls");
  const play = controls.querySelector("[data-play]");
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let playing = !motion.matches;
  let current = 0;
  let timer;

  function render() {
    frames.forEach((frame, index) => {
      const offset = (index - current + frames.length) % frames.length;
      let position = "hidden";
      if (!offset) position = "front";
      else if (offset === 1) position = "right";
      else if (offset === frames.length - 1) position = "left";
      frame.dataset.position = position;
      frame.setAttribute("aria-hidden", String(offset !== 0));
    });
    controls.querySelector("[data-count]").textContent = (current + 1) + " / " + frames.length;
    play.textContent = playing ? "Pause slideshow" : "Play slideshow";
    clearTimeout(timer);
    if (playing && !document.hidden && !carousel.matches(":hover")) {
      timer = setTimeout(() => move(1), 5500);
    }
  }

  function move(step) {
    current = (current + step + frames.length) % frames.length;
    render();
  }

  controls.querySelector("[data-prev]").onclick = () => { playing = false; move(-1); };
  controls.querySelector("[data-next]").onclick = () => { playing = false; move(1); };
  play.onclick = () => { playing = !playing; render(); };
  carousel.addEventListener("pointerenter", () => clearTimeout(timer));
  carousel.addEventListener("pointerleave", render);
  carousel.addEventListener("focusin", event => {
    if (!carousel.contains(event.relatedTarget) && event.target.matches(":focus-visible")) {
      playing = false;
      render();
    }
  });
  document.addEventListener("visibilitychange", render);
  motion.addEventListener("change", () => { playing = !motion.matches; render(); });
  controls.hidden = false;
  render();
}
