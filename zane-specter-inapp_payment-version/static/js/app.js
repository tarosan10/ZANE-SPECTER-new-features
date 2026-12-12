// Small UI helpers: mobile menu toggle and dismissible flash messages.
(function () {
  "use strict";

  var nav = document.querySelector(".navbar");
  var toggle = document.querySelector(".nav-toggle");
  if (nav && toggle) {
    toggle.addEventListener("click", function () {
      var open = nav.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  document.querySelectorAll(".flash-close").forEach(function (button) {
    button.addEventListener("click", function () {
      button.parentElement.remove();
    });
  });
})();
