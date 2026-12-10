(function () {
  "use strict";
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  var T = {}; try { T = JSON.parse(document.body.getAttribute("data-t") || "{}"); } catch (e) {}
  function t(k) { return T[k] || k; }

  // mobile navigation
  document.querySelectorAll("[data-toggle-nav]").forEach(function (b) {
    b.addEventListener("click", function () { document.body.classList.toggle("nav-open"); });
  });
  document.addEventListener("click", function (e) {
    if (document.body.classList.contains("nav-open") && !e.target.closest(".sidebar") && !e.target.closest("[data-toggle-nav]")) {
      document.body.classList.remove("nav-open");
    }
  });

  // auto-submit selects
  document.querySelectorAll("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });

  // dialogs
  document.querySelectorAll("[data-dialog]").forEach(function (b) {
    b.addEventListener("click", function () {
      var d = document.getElementById(b.getAttribute("data-dialog"));
      if (d) { d.showModal(); var f = d.querySelector("input:not([type=hidden]),select"); if (f) f.focus(); }
    });
  });
  document.querySelectorAll("[data-close]").forEach(function (b) {
    b.addEventListener("click", function () { b.closest("dialog").close(); });
  });

  // confirmation for destructive forms (custom dialog, no native confirm())
  var cdlg = document.getElementById("confirm-dialog");
  var pending = null;
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (!f.hasAttribute("data-confirm") || f.dataset.confirmed === "1" || !cdlg) return;
    e.preventDefault();
    pending = f;
    cdlg.querySelector(".cmsg").textContent = f.getAttribute("data-confirm");
    cdlg.showModal();
  }, true);
  if (cdlg) {
    cdlg.querySelector("[data-confirm-ok]").addEventListener("click", function () {
      cdlg.close();
      if (pending) { pending.dataset.confirmed = "1"; pending.submit(); }
    });
  }

  // drag & drop multi upload
  var dz = document.getElementById("dropzone");
  if (dz) {
    var input = document.getElementById("file-input");
    var list = document.getElementById("uplist");
    var form = document.getElementById("upload-meta");
    var maxBytes = parseInt(dz.getAttribute("data-max-mb"), 10) * 1024 * 1024;
    var allowed = (dz.getAttribute("data-allowed") || "").split(",");
    var queue = [], active = 0, done = 0, okCount = 0;
    dz.addEventListener("click", function () { input.click(); });
    dz.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
    ["dragenter", "dragover"].forEach(function (ev) {
      dz.addEventListener(ev, function (e) { e.preventDefault(); dz.classList.add("over"); });
    });
    ["dragleave", "drop"].forEach(function (ev) {
      dz.addEventListener(ev, function (e) { e.preventDefault(); dz.classList.remove("over"); });
    });
    dz.addEventListener("drop", function (e) { addFiles(e.dataTransfer.files); });
    input.addEventListener("change", function () { addFiles(input.files); input.value = ""; });

    function addFiles(files) {
      Array.prototype.forEach.call(files, function (f) {
        var row = document.createElement("div");
        row.className = "upitem";
        row.innerHTML = '<span class="name"></span><span class="progress"><span></span></span><span class="st"></span>';
        row.querySelector(".name").textContent = f.name;
        list.appendChild(row);
        var ext = (f.name.split(".").pop() || "").toLowerCase();
        if (allowed.indexOf(ext) < 0) { fail(row, t("type")); return; }
        if (f.size > maxBytes) { fail(row, t("size")); return; }
        row.querySelector(".st").textContent = t("waiting");
        queue.push({ file: f, row: row });
      });
      pump();
    }
    function fail(row, msg) { row.classList.add("err"); row.querySelector(".st").textContent = msg; row.querySelector(".progress>span").style.width = "100%"; }
    function pump() {
      while (active < 3 && queue.length) { send(queue.shift()); }
      if (!active && !queue.length && okCount) {
        var link = document.getElementById("upload-done");
        if (link) link.classList.remove("hidden");
      }
    }
    function send(item) {
      active++;
      var fd = new FormData(form);
      fd.append("file", item.file);
      var xhr = new XMLHttpRequest();
      xhr.open("POST", dz.getAttribute("data-url"));
      xhr.setRequestHeader("X-CSRFToken", csrf);
      xhr.upload.onprogress = function (e) {
        if (e.lengthComputable) item.row.querySelector(".progress>span").style.width = Math.round(e.loaded / e.total * 100) + "%";
      };
      item.row.querySelector(".st").textContent = t("uploading");
      xhr.onload = function () {
        active--; done++;
        var r = {};
        try { r = JSON.parse(xhr.responseText); } catch (e) { r = { ok: false, error: t("failed") }; }
        if (xhr.status === 200 && r.ok) {
          okCount++;
          item.row.classList.add("ok");
          item.row.querySelector(".progress>span").style.width = "100%";
          var st = item.row.querySelector(".st");
          st.textContent = "";
          var a = document.createElement("a");
          a.href = r.url; a.textContent = t("done");
          st.appendChild(a);
          if (r.duplicate_of) {
            var w = document.createElement("span");
            w.className = "badge soon"; w.textContent = t("dup");
            w.title = "#" + r.duplicate_of;
            st.appendChild(document.createTextNode(" "));
            st.appendChild(w);
          }
        } else {
          fail(item.row, r.error || t("failed"));
        }
        pump();
      };
      xhr.onerror = function () { active--; fail(item.row, t("failed")); pump(); };
      xhr.send(fd);
    }
  }

  // import: folder vs zip
  document.querySelectorAll("[data-src-toggle]").forEach(function (r) {
    r.addEventListener("change", function () {
      document.querySelectorAll("[data-src]").forEach(function (el) {
        el.classList.toggle("hidden", el.getAttribute("data-src") !== r.value);
      });
    });
  });

  // highlight search terms
  var hl = document.body.getAttribute("data-highlight");
  if (hl) {
    var toks = hl.split(" ").filter(function (x) { return x.length > 1; });
    document.querySelectorAll("[data-hl]").forEach(function (el) {
      toks.forEach(function (tok) {
        var walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
        var nodes = [];
        while (walker.nextNode()) nodes.push(walker.currentNode);
        nodes.forEach(function (n) {
          var i = n.nodeValue.toLowerCase().indexOf(tok);
          if (i < 0) return;
          var m = document.createElement("mark");
          var after = n.splitText(i);
          after.splitText(tok.length);
          m.textContent = after.nodeValue;
          after.parentNode.replaceChild(m, after);
        });
      });
    });
  }
})();
(function () {
  var s = document.querySelector("[data-switch]");
  if (s) s.addEventListener("change", function () { s.form.action = s.value; s.form.submit(); });
})();
// Custom fields tied to a category: show them only when that category is selected.
(function () {
  document.querySelectorAll("form").forEach(function (form) {
    var items = form.querySelectorAll("[data-cf-cat]");
    var sel = form.querySelector("select[name=category_id]");
    if (!items.length || !sel) return;
    function sync() {
      items.forEach(function (el) {
        var on = el.getAttribute("data-cf-cat") === sel.value;
        el.classList.toggle("hidden", !on);
        el.querySelectorAll("input,select").forEach(function (i) { i.disabled = !on; });
      });
    }
    sel.addEventListener("change", sync);
    sync();
  });
})();
