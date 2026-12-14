/* Dashboard stat cards (admin-dashboard-ui pattern, real numbers
   only): saved projects + saved videos counted live from the API,
   count-up on load. Tools = 7 real pages. No fake stats. */
(function () {
  "use strict";
  function countUp(el, target) {
    if (!el) return;
    var start = null;
    function step(ts) {
      if (!start) start = ts;
      var p = Math.min(1, (ts - start) / 700);
      el.textContent = String(Math.round(target * p));
      if (p < 1) requestAnimationFrame(step);
    }
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      el.textContent = String(target);
    } else {
      requestAnimationFrame(step);
    }
  }
  function loadStats() {
    var proj = document.getElementById("statProjects");
    var vids = document.getElementById("statVideos");
    if (!proj && !vids) return;
    fetch("/api/projects").then(function (r) { return r.json(); })
      .then(function (d) {
        countUp(proj, Array.isArray(d) ? d.length
          : (d.projects || []).length);
      }).catch(function () { if (proj) proj.textContent = "0"; });
    fetch("/api/crop/videos").then(function (r) { return r.json(); })
      .then(function (d) {
        countUp(vids, Array.isArray(d) ? d.length : 0);
      }).catch(function () { if (vids) vids.textContent = "0"; });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", loadStats);
  } else { loadStats(); }
})();

/* Dashboard activity: running jobs + recent real work. */
(function () {
  "use strict";
  function loadActivity() {
    var now = document.getElementById("activityNow");
    var list = document.getElementById("activityList");
    if (!now || !list) return;
    fetch("/api/activity").then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.running && d.running.length) {
          now.textContent = "Running now: " + d.running.map(
            function (j) {
              return j.stage + " " +
                Math.round((j.progress || 0) * 100) + "%";
            }).join(" · ");
        } else {
          now.textContent = "Nothing running right now.";
        }
        list.innerHTML = "";
        var items = d.recent || [];
        if (!items.length) {
          var li = document.createElement("li");
          li.className = "activity-empty";
          li.textContent = "No activity yet. Make your first " +
            "video in Main, or pick a tool.";
          list.appendChild(li);
          return;
        }
        items.forEach(function (item) {
          var li = document.createElement("li");
          li.textContent = item.label +
            (item.when ? " — " + item.when : "");
          list.appendChild(li);
        });
      }).catch(function () { /* dashboard stays usable offline */ });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", loadActivity);
  } else { loadActivity(); }
})();
