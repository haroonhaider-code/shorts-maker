/* Sidebar V11 (code.xr reel, Haroon 2026-12-14): floating pill
   sidebar, sliding white active pill, working search (Ctrl+K),
   collapse to icon rail, real-count badge, profile row.
   Colours stay locked navy/pink/gold. Enhances the existing
   header markup on every page; no fake controls. */
(function () {
  "use strict";
  var KEYWORDS = {
    "/": "dashboard home activity tools overview",
    "/main": "main find hooks upload clips export shorts",
    "/download": "download youtube tiktok snapchat pinterest mp3",
    "/create": "create voiceover script topic stock ai images",
    "/islamic": "islamic hadees quran caption urdu",
    "/doodle": "doodle song lyrics cartoon shayari typography",
    "/editor": "editor edit clip trim filter captions cuts",
    "/auto-editor": "auto editor clipcut silence hook punchy pill captions automatic",
    "/motion": "motion graphics numbered cards kinetic reference style preset",
    "/batch": "batch many videos bulk",
    "/crop": "crop trim resize cut parts",
    "/history": "history saved projects recent",
    "/settings": "settings api key pixabay coverr cloudflare",
    "/user-guide.pdf": "guide help user guide"
  };
  function init() {
    var header = document.querySelector(".site-header");
    var nav = document.querySelector(".page-nav");
    if (!header || !nav) return;
    var links = Array.prototype.slice.call(nav.querySelectorAll("a"));
    var reduced = window.matchMedia(
      "(prefers-reduced-motion: reduce)").matches;

    /* Wrap label text so collapse can hide it cleanly. */
    links.forEach(function (a) {
      var label = document.createElement("span");
      label.className = "nav-label";
      label.textContent = a.textContent.trim().replace(/^[^A-Za-z]+/, "");
      a.textContent = "";
      a.appendChild(label);
      a.title = label.textContent;
    });

    /* Collapse button in brand row. */
    var brand = header.querySelector(".brand");
    var collapseBtn = document.createElement("button");
    collapseBtn.type = "button";
    collapseBtn.className = "collapse-btn";
    collapseBtn.setAttribute("aria-label", "Collapse sidebar");
    collapseBtn.innerHTML = "&#8249;";
    if (brand) brand.appendChild(collapseBtn);
    function setCollapsed(on) {
      document.body.classList.toggle("sidebar-collapsed", on);
      collapseBtn.setAttribute("aria-expanded", String(!on));
      collapseBtn.innerHTML = on ? "&#8250;" : "&#8249;";
      try { localStorage.setItem("sm-sidebar-collapsed", on ? "1" : "0"); }
      catch (e) { /* private mode */ }
      requestAnimationFrame(placePill);
    }
    collapseBtn.addEventListener("click", function () {
      setCollapsed(!document.body.classList.contains("sidebar-collapsed"));
    });

    /* Working search pill: filters menu, Enter jumps, Ctrl+K focus. */
    var search = document.createElement("div");
    search.className = "sidebar-search";
    search.innerHTML =
      '<span aria-hidden="true">&#128269;</span>' +
      '<input type="search" placeholder="Search..." ' +
      'aria-label="Search pages and tools">' +
      '<kbd>Ctrl K</kbd>';
    nav.parentNode.insertBefore(search, nav);
    var input = search.querySelector("input");
    function matches(a, q) {
      var hay = (a.textContent + " " +
        (KEYWORDS[a.getAttribute("href")] || "")).toLowerCase();
      return hay.indexOf(q) !== -1;
    }
    input.addEventListener("input", function () {
      var q = input.value.trim().toLowerCase();
      links.forEach(function (a) {
        a.style.display = (!q || matches(a, q)) ? "" : "none";
      });
      requestAnimationFrame(placePill);
    });
    input.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      var q = input.value.trim().toLowerCase();
      var hit = links.filter(function (a) {
        return a.style.display !== "none" && (!q || matches(a, q));
      })[0];
      if (hit) hit.click();
    });
    document.addEventListener("keydown", function (ev) {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        if (document.body.classList.contains("sidebar-collapsed")) {
          setCollapsed(false);
        }
        input.focus();
        input.select();
      }
    });

    /* Sliding white active pill (signature V11 morph). */
    var pill = document.createElement("span");
    pill.className = "nav-pill";
    pill.setAttribute("aria-hidden", "true");
    nav.insertBefore(pill, nav.firstChild);
    var active = nav.querySelector("a.current") || links[0];
    function placePill() {
      if (!active || active.style.display === "none") {
        pill.style.opacity = "0";
        return;
      }
      pill.style.opacity = "1";
      pill.style.width = active.offsetWidth + "px";
      pill.style.height = active.offsetHeight + "px";
      pill.style.transform = "translate(" + active.offsetLeft +
        "px," + active.offsetTop + "px)";
    }
    var activeIdx = links.indexOf(active);
    var prevIdx = null;
    try {
      prevIdx = sessionStorage.getItem("sm-nav-prev");
      sessionStorage.setItem("sm-nav-prev", String(activeIdx));
    } catch (e) { /* ignore */ }
    links.forEach(function (a, i) {
      a.addEventListener("click", function () {
        try { sessionStorage.setItem("sm-nav-prev", String(i)); }
        catch (e) { /* ignore */ }
      });
    });
    if (!reduced && prevIdx !== null &&
        Number(prevIdx) !== activeIdx && links[Number(prevIdx)]) {
      var from = links[Number(prevIdx)];
      pill.style.transition = "none";
      pill.style.width = from.offsetWidth + "px";
      pill.style.height = from.offsetHeight + "px";
      pill.style.transform = "translate(" + from.offsetLeft +
        "px," + from.offsetTop + "px)";
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          pill.style.transition = "";
          placePill();
        });
      });
    } else {
      placePill();
    }
    window.addEventListener("resize", placePill);

    /* Real-count badge on History (saved projects), never fake. */
    fetch("/api/projects").then(function (r) { return r.json(); })
      .then(function (d) {
        var n = (d.projects || []).length;
        if (!n) return;
        var hist = links.filter(function (a) {
          return a.getAttribute("href") === "/history";
        })[0];
        if (!hist) return;
        var badge = document.createElement("span");
        badge.className = "nav-badge";
        badge.textContent = String(n);
        badge.setAttribute("aria-label", n + " saved projects");
        hist.appendChild(badge);
      }).catch(function () { /* badge simply omitted */ });

    /* Bottom profile row -> Settings (real target). */
    var profile = document.createElement("a");
    profile.className = "sidebar-profile";
    profile.href = "/settings";
    profile.innerHTML =
      '<img src="logo.png?v=20261215f" alt="" width="38" height="38">' +
      '<span class="profile-text"><strong>Haroon Haider</strong>' +
      "<small>Developed by Haroon Haider</small></span>" +
      '<span class="profile-chevron" aria-hidden="true">&#8250;</span>';
    header.querySelector(".header-inner").appendChild(profile);

    var saved = null;
    try { saved = localStorage.getItem("sm-sidebar-collapsed"); }
    catch (e) { /* ignore */ }
    if (saved === "1") setCollapsed(true);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else { init(); }
})();
