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

/* Daily Tasks (Haroon 2026-12-15): add a task for a day, it
   shows on that day. Saved on this laptop via /api/tasks. */
(function () {
  "use strict";
  var form = document.getElementById("taskForm");
  if (!form) return;
  var textEl = document.getElementById("taskText");
  var dateEl = document.getElementById("taskDate");
  var timeEl = document.getElementById("taskTime");
  var errEl = document.getElementById("taskError");
  var badge = document.getElementById("tasksBadge");

  function todayStr() {
    var d = new Date();
    function p(n) { return (n < 10 ? "0" : "") + n; }
    return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" +
      p(d.getDate());
  }
  dateEl.value = todayStr();

  function showError(msg) {
    errEl.textContent = msg || "";
    errEl.hidden = !msg;
  }
  function fmtDate(iso) {
    var d = new Date(iso + "T00:00:00");
    if (isNaN(d)) return iso;
    var names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
    var mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul",
      "Aug", "Sep", "Oct", "Nov", "Dec"];
    return names[d.getDay()] + " " + d.getDate() + " " +
      mon[d.getMonth()];
  }
  function call(method, url, body) {
    return fetch(url, {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) {
      return r.json().then(function (d) {
        if (!r.ok) throw new Error(d.error || "Something went wrong.");
        return d;
      });
    });
  }
  function taskRow(task, overdue) {
    var li = document.createElement("li");
    li.className = "task-row" + (task.done ? " task-done" : "") +
      (overdue ? " task-row-overdue" : "");
    var tick = document.createElement("input");
    tick.type = "checkbox";
    tick.checked = !!task.done;
    tick.setAttribute("aria-label", "Done: " + task.text);
    tick.addEventListener("change", function () {
      call("PATCH", "/api/tasks/" + task.id, { done: tick.checked })
        .then(render).catch(function (e) { showError(e.message); });
    });
    var main = document.createElement("span");
    main.className = "task-main";
    var label = document.createElement("span");
    label.className = "task-text";
    label.textContent = task.text;
    main.appendChild(label);
    var meta = [];
    if (task.date !== todayStr()) meta.push(fmtDate(task.date));
    if (task.time) meta.push(task.time);
    if (task.note) meta.push(task.note);
    if (meta.length) {
      var small = document.createElement("small");
      small.className = "task-meta";
      small.textContent = meta.join(" · ");
      main.appendChild(small);
    }
    var edit = document.createElement("button");
    edit.type = "button";
    edit.className = "task-btn";
    edit.textContent = "Edit";
    edit.addEventListener("click", function () {
      var next = window.prompt("Edit task", task.text);
      if (next === null) return;
      call("PATCH", "/api/tasks/" + task.id, { text: next })
        .then(render).catch(function (e) { showError(e.message); });
    });
    var del = document.createElement("button");
    del.type = "button";
    del.className = "task-btn task-btn-del";
    del.textContent = "Delete";
    del.addEventListener("click", function () {
      call("DELETE", "/api/tasks/" + task.id)
        .then(render).catch(function (e) { showError(e.message); });
    });
    li.appendChild(tick);
    li.appendChild(main);
    li.appendChild(edit);
    li.appendChild(del);
    return li;
  }
  function fill(id, wrapId, tasks, overdue) {
    var list = document.getElementById(id);
    list.innerHTML = "";
    (tasks || []).forEach(function (t) {
      list.appendChild(taskRow(t, overdue));
    });
    if (wrapId) {
      document.getElementById(wrapId).hidden = !(tasks || []).length;
    }
    return (tasks || []).length;
  }
  function render(d) {
    showError("");
    fill("taskOverdue", "taskOverdueWrap", d.overdue, true);
    var todayCount = fill("taskToday", null, d.today, false);
    document.getElementById("taskTodayEmpty").hidden = todayCount > 0;
    fill("taskUpcoming", "taskUpcomingWrap", d.upcoming, false);
    var left = d.today_remaining || 0;
    var over = d.overdue_count || 0;
    if (left || over) {
      badge.hidden = false;
      badge.textContent = left + " left today" +
        (over ? " · " + over + " overdue" : "");
    } else {
      badge.hidden = true;
    }
  }
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var text = textEl.value.trim();
    if (!text) { showError("Write the task first."); return; }
    call("POST", "/api/tasks", {
      text: text,
      date: dateEl.value || todayStr(),
      time: timeEl.value || ""
    }).then(function (d) {
      textEl.value = "";
      timeEl.value = "";
      dateEl.value = todayStr();
      render(d);
      textEl.focus();
    }).catch(function (e2) { showError(e2.message); });
  });
  call("GET", "/api/tasks").then(render)
    .catch(function () { /* dashboard stays usable */ });
})();

/* Clear activity (Haroon 2026-12-15): empties only the list,
   never deletes projects/videos/files. */
(function () {
  "use strict";
  var btn = document.getElementById("activityClear");
  if (!btn) return;
  btn.addEventListener("click", function () {
    if (!window.confirm(
        "Clear the activity list?\n\n" +
        "Only this list will empty. Saved projects and " +
        "videos will stay safe.")) return;
    fetch("/api/activity/clear", { method: "POST" })
      .then(function (r) { return r.json(); })
      .then(function () {
        var list = document.getElementById("activityList");
        if (list) {
          list.innerHTML = "";
          var li = document.createElement("li");
          li.className = "activity-empty";
          li.textContent = "Activity cleared. New work will " +
            "show here.";
          list.appendChild(li);
        }
      }).catch(function () { /* keep list as it is */ });
  });
})();
