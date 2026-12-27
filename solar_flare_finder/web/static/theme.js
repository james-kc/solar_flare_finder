"use strict";
// Loaded without defer, so that the saved colours apply before anything is drawn.
document.documentElement.classList.add("js");
if (["light", "dark"].includes(localStorage.theme)) document.documentElement.dataset.theme = localStorage.theme;
