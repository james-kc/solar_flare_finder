"use strict";
// The light and dark switch. The page head applies the saved choice before anything is drawn.
(() => {
  const button = document.querySelector(".theme");
  const next = { auto: "light", light: "dark", dark: "auto" };
  const root = document.documentElement;
  function label() {
    const now = root.dataset.theme || "auto";
    button.textContent = now[0].toUpperCase() + now.slice(1);
    button.setAttribute("aria-label", `Colours: ${now}. Change to ${next[now]}`);
  }
  button.hidden = false;
  button.onclick = () => {
    const now = next[root.dataset.theme || "auto"];
    if (now === "auto") delete root.dataset.theme;
    else root.dataset.theme = now;
    localStorage.theme = now;
    label();
  };
  label();
})();

// The search form. Without this, it is always open and has a Search button.
(() => {
  const form = document.querySelector(".filters");
  if (!form) return;
  const toggle = document.querySelector(".toggle");
  toggle.onclick = () => toggle.setAttribute("aria-expanded", form.classList.toggle("open"));

  // On a computer the results follow each change. On a phone that would close the filters.
  const wide = matchMedia("(min-width: 74.01rem)");
  let timer;
  form.onchange = (e) => {
    clearTimeout(timer);
    if (!wide.matches) return;
    const input = e.target;
    // A half-typed year such as 0020 is a valid date.
    if (input.type === "date" && input.value && input.value < "1995") return;
    const click = input.type === "checkbox" || input.type === "radio";
    timer = setTimeout(() => {
      sessionStorage.focus = `[name="${input.name}"]` + (click ? `[value="${input.value}"]` : "");
      sessionStorage.scroll = scrollY;
      form.requestSubmit();
    }, click ? 0 : 800);
  };
  if (sessionStorage.focus) form.querySelector(sessionStorage.focus)?.focus({ focusVisible: false, preventScroll: true });
  // The page reloads, but the filters must stay where they were on the screen.
  if (sessionStorage.scroll) scrollTo(0, sessionStorage.scroll);
  sessionStorage.removeItem("focus");
  sessionStorage.removeItem("scroll");
})();
