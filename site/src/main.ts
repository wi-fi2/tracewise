import "@fontsource/newsreader/latin-400.css";
import "@fontsource/newsreader/latin-400-italic.css";
import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "@fontsource/ibm-plex-mono/latin-500.css";
import "./style.css";

document.documentElement.classList.add("js");

// Highlighter marks draw in once, the first time they scroll into view.
const marks = document.querySelectorAll<HTMLElement>("mark.hl");
if ("IntersectionObserver" in window) {
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) { e.target.classList.add("on"); io.unobserve(e.target); }
  }, { rootMargin: "0px 0px -15% 0px" });
  marks.forEach((m) => io.observe(m));
} else marks.forEach((m) => m.classList.add("on"));

// The interactive loads only when its section comes near the viewport.
const app = document.getElementById("app");
if (app) {
  let started = false;
  const start = () => {
    if (started) return;
    started = true;
    import("./app").then((m) => m.mount(app)).catch(() => {
      app.innerHTML = '<p class="empty">The case files did not load. Reload the page to try again.</p>';
    });
  };
  if ("IntersectionObserver" in window) {
    const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); start(); } }, { rootMargin: "400px" });
    io.observe(app);
  } else start();
  if (location.hash === "#try") start();
}
