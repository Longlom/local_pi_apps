(function () {
  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } finally { document.body.removeChild(ta); }
  }
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).catch(function () { fallbackCopy(text); });
    }
    fallbackCopy(text);
    return Promise.resolve();
  }
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("button[data-action]");
    if (!btn) return;
    var card = btn.closest(".card");
    var text;
    if (btn.dataset.action === "copy-text") {
      var el = card.querySelector("[data-copy-text]");
      text = el ? el.textContent : "";
    } else {
      text = Array.prototype.map.call(card.querySelectorAll("[data-copy-link]"),
        function (a) { return a.href; }).join("\n");
    }
    var label = btn.textContent;
    copy(text).then(function () {
      btn.textContent = "Copied ✓";
      setTimeout(function () { btn.textContent = label; }, 1200);
    });
  });
})();
