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
      var p = Math.min(1, (ts - start) / 1400);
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

/* V22 right rail: real calendar week + capsule chart from real
   saved-project dates (last 7 days). Chart omitted if no project
   was saved in that window - never fake data. */
(function () {
  "use strict";
  var strip = document.getElementById("calendarStrip");
  if (strip) {
    var now = new Date();
    var monday = new Date(now);
    monday.setDate(now.getDate() - ((now.getDay() + 6) % 7));
    var names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    for (var i = 0; i < 7; i++) {
      var d = new Date(monday);
      d.setDate(monday.getDate() + i);
      var cell = document.createElement("span");
      cell.className = "day" +
        (d.toDateString() === now.toDateString() ? " today" : "");
      cell.innerHTML = names[i] + "<strong>" + d.getDate() + "</strong>";
      strip.appendChild(cell);
    }
  }
  var chart = document.getElementById("capsuleChart");
  if (!chart) return;
  fetch("/api/projects").then(function (r) { return r.json(); })
    .then(function (d) {
      var days = [], counts = [];
      for (var i = 6; i >= 0; i--) {
        var day = new Date();
        day.setDate(day.getDate() - i);
        days.push(day); counts.push(0);
      }
      (d.projects || []).forEach(function (p) {
        var when = new Date(p.saved_at);
        if (isNaN(when)) return;
        days.forEach(function (day, idx) {
          if (when.toDateString() === day.toDateString()) counts[idx]++;
        });
      });
      if (!counts.some(function (c) { return c > 0; })) return;
      var max = Math.max.apply(null, counts);
      var names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
      days.forEach(function (day, idx) {
        var today = idx === 6;
        var wrap = document.createElement("div");
        wrap.className = "capsule" + (today ? " today" : "");
        wrap.innerHTML =
          (today ? '<span class="tip">' + counts[idx] + " saved</span>" : "") +
          '<span class="capsule-track"><span class="capsule-fill" ' +
          'style="height:' + Math.max(10, counts[idx] / max * 100) +
          '%"></span></span><small>' + names[day.getDay()] + "</small>";
        chart.appendChild(wrap);
      });
      chart.hidden = false;
    }).catch(function () { /* chart omitted */ });
})();
