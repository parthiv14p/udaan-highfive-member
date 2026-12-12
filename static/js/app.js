/* UDAAN : HIGH FIVE Member App Client Helpers + Phone Push Subscription + Live Alerts */
(function () {
  "use strict";

  function urlBase64ToUint8Array(base64String) {
    var padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    var base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    var rawData = window.atob(base64);
    var outputArray = new Uint8Array(rawData.length);
    for (var i = 0; i < rawData.length; ++i) {
      outputArray[i] = rawData.charCodeAt(i);
    }
    return outputArray;
  }

  function showLiveToast(title, body, href) {
    var stack = document.getElementById("live-toast-stack") || document.querySelector(".toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.id = "live-toast-stack";
      stack.className = "toast-stack";
      var main = document.querySelector(".app-main");
      if (main && main.parentNode) {
        main.parentNode.insertBefore(stack, main);
      } else {
        document.body.prepend(stack);
      }
    }
    var toast = document.createElement("div");
    toast.className = "toast toast-info";
    toast.innerHTML =
      '<div><strong>' +
      escapeHtml(title) +
      "</strong>" +
      (body ? '<div style="font-size:12.5px;margin-top:2px;font-weight:500;">' + escapeHtml(body) + "</div>" : "") +
      "</div>" +
      '<div style="display:flex;align-items:center;gap:8px;">' +
      (href ? '<a class="btn btn-primary btn-sm" href="' + escapeHtml(href) + '">Open</a>' : "") +
      '<button type="button" class="toast-close" onclick="this.closest(\'.toast\').remove()" aria-label="Dismiss">&times;</button>' +
      "</div>";
    stack.prepend(toast);
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function detectDeviceInfo() {
    var ua = navigator.userAgent || "";
    var isIos = /iPhone|iPad|iPod/i.test(ua);
    var isStandalone = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
    var label = isIos ? "iPhone PWA" : /Android/i.test(ua) ? "Android Phone" : "Desktop Browser";
    return { isIos: isIos, isStandalone: isStandalone, label: label };
  }

  function updatePushUiStatus() {
    var box = document.getElementById("push-setup-card");
    if (!box) return;
    var info = detectDeviceInfo();
    var iosSteps = document.getElementById("ios-install-steps");
    var enableWrap = document.getElementById("push-enable-wrap");
    var statusText = document.getElementById("push-status-msg");
    var btnEnable = document.getElementById("btn-enable-push");
    var btnTest = document.getElementById("btn-test-self-push");

    if (info.isIos && !info.isStandalone) {
      if (iosSteps) iosSteps.style.display = "block";
      if (enableWrap) enableWrap.style.display = "none";
      return;
    }
    if (iosSteps) iosSteps.style.display = "none";
    if (enableWrap) enableWrap.style.display = "block";

    if (!("Notification" in window) || !("serviceWorker" in navigator) || !("PushManager" in window)) {
      if (statusText) statusText.textContent = "This browser does not support lock-screen push notifications. Open in Chrome or Safari Home Screen App.";
      if (btnEnable) btnEnable.disabled = true;
      return;
    }

    if (Notification.permission === "denied") {
      if (statusText) statusText.textContent = "Notifications are blocked in your browser/phone settings. Please allow notifications for this site to receive session alerts.";
      if (btnEnable) btnEnable.disabled = false;
      return;
    }

    navigator.serviceWorker.ready
      .then(function (reg) {
        return reg.pushManager.getSubscription();
      })
      .then(function (sub) {
        if (sub) {
          if (statusText) statusText.textContent = "Phone alerts are ACTIVE on this device! You will be notified before conferences & meetings.";
          if (btnEnable) {
            btnEnable.textContent = "Alerts Enabled ✓ (Tap to Refresh)";
            btnEnable.classList.remove("btn-primary");
            btnEnable.classList.add("btn-outline");
          }
          if (btnTest) btnTest.style.display = "inline-flex";
          var homeBanner = document.getElementById("home-push-nudge");
          if (homeBanner) homeBanner.style.display = "none";
        }
      })
      .catch(function () {});
  }

  window.udaanEnablePhoneAlerts = async function () {
    var csrf = document.body.getAttribute("data-csrf") || "";
    var btn = document.getElementById("btn-enable-push");
    var statusText = document.getElementById("push-status-msg");
    var info = detectDeviceInfo();

    try {
      if (info.isIos && !info.isStandalone) {
        alert("On iPhone: tap the Share button at the bottom of Safari, choose 'Add to Home Screen', open the UDAAN app icon from your Home Screen, and then tap Enable Phone Alerts.");
        return;
      }
      if (!("Notification" in window) || !("serviceWorker" in navigator) || !("PushManager" in window)) {
        alert("Your browser does not support lock-screen push. Try Chrome or iPhone Add to Home Screen.");
        return;
      }

      if (btn) btn.disabled = true;
      var perm = await Notification.requestPermission();
      if (perm !== "granted") {
        if (statusText) statusText.textContent = "Permission not granted. Please tap Allow when your phone asks for notifications.";
        return;
      }

      var reg = await navigator.serviceWorker.register("/service-worker.js");
      await navigator.serviceWorker.ready;

      var keyResp = await fetch("/api/push/vapid-public-key", { credentials: "same-origin" });
      var keyData = await keyResp.json();
      if (!keyData.ok || !keyData.publicKey) {
        throw new Error("Push key unavailable right now.");
      }

      var existing = await reg.pushManager.getSubscription();
      var sub =
        existing ||
        (await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(keyData.publicKey),
        }));

      var subResp = await fetch("/api/push/subscribe", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
        },
        body: JSON.stringify({
          subscription: sub.toJSON ? sub.toJSON() : sub,
          device_label: info.label,
          _csrf: csrf,
        }),
      });
      var subJson = await subResp.json();
      if (!subJson.ok) throw new Error(subJson.error || "Could not save subscription.");

      showLiveToast("Phone Notifications Enabled!", "You will receive conference & meeting alerts right on this device.", "/alerts");
      updatePushUiStatus();
      var homeBanner = document.getElementById("home-push-nudge");
      if (homeBanner) homeBanner.style.display = "none";
    } catch (err) {
      if (statusText) statusText.textContent = (err && err.message) || "Could not enable phone alerts.";
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  window.udaanSendSelfTestPush = async function () {
    var csrf = document.body.getAttribute("data-csrf") || "";
    try {
      var resp = await fetch("/api/push/test-self", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
        },
        body: JSON.stringify({ _csrf: csrf }),
      });
      var data = await resp.json();
      if (data.ok) {
        showLiveToast("Test Ping Sent!", "Check your phone lock screen / notification tray.", "/alerts");
      } else {
        showLiveToast("Enable Alerts First", data.error || "Tap Turn On Phone Alerts first.", "/alerts");
      }
    } catch (_) {}
  };

  // Poll for live announcements while app is open so delegates never miss updates
  function startInAppAlertPoll() {
    var lastId = Number(document.body.getAttribute("data-latest-alert-id") || "0");
    var hasMain = Boolean(document.querySelector(".app-main"));
    if (!hasMain) return;

    setInterval(function () {
      fetch("/api/alerts/poll?since_id=" + lastId, { credentials: "same-origin" })
        .then(function (r) {
          return r.ok ? r.json() : null;
        })
        .then(function (data) {
          if (!data || !data.ok) return;
          if (data.latest_id && data.latest_id > lastId) {
            lastId = data.latest_id;
          }
          if (Array.isArray(data.new_alerts) && data.new_alerts.length) {
            data.new_alerts.forEach(function (al) {
              showLiveToast(al.title, al.body, al.link_url || "/alerts");
            });
          }
        })
        .catch(function () {});
    }, 18000);
  }

  function pulseHaptic(el) {
    if (navigator.vibrate) {
      try { navigator.vibrate(10); } catch (_) {}
    }
    if (el) {
      el.classList.remove("pop-bump");
      void el.offsetWidth;
      el.classList.add("pop-bump");
    }
  }

  function setupMoreSwipeGesture() {
    var sheet = document.getElementById("more-sheet");
    if (!sheet) return;
    var startY = 0;
    var curY = 0;
    var dragging = false;

    sheet.addEventListener("touchstart", function (e) {
      if (!e.touches || !e.touches[0]) return;
      startY = e.touches[0].clientY;
      curY = 0;
      dragging = true;
      sheet.style.transition = "none";
    }, { passive: true });

    sheet.addEventListener("touchmove", function (e) {
      if (!dragging || !e.touches || !e.touches[0]) return;
      var dy = e.touches[0].clientY - startY;
      if (dy > 0) {
        curY = dy;
        sheet.style.transform = "translateY(" + Math.min(dy, 360) + "px)";
      }
    }, { passive: true });

    sheet.addEventListener("touchend", function () {
      if (!dragging) return;
      dragging = false;
      sheet.style.transition = "";
      sheet.style.transform = "";
      if (curY > 75) {
        window.udaanToggleMore(false);
      }
    });
  }

  function setupNavProgressBar() {
    var bar = document.getElementById("nav-progress");
    if (!bar) return;
    window.addEventListener("pageshow", function () {
      bar.classList.remove("active");
    });
    document.addEventListener("click", function (e) {
      var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
      if (!a) return;
      var href = a.getAttribute("href") || "";
      if (
        !href ||
        href.startsWith("#") ||
        href.startsWith("tel:") ||
        a.target === "_blank" ||
        a.hasAttribute("download") ||
        href.indexOf(".ics") !== -1
      ) {
        return;
      }
      bar.classList.add("active");
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll(".toast[data-auto-dismiss='1']").forEach(function (el) {
      setTimeout(function () {
        el.style.opacity = "0";
        el.style.transform = "translateY(-6px)";
        setTimeout(function () {
          el.remove();
        }, 260);
      }, 5500);
    });

    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/service-worker.js").catch(function () {});
    }

    updatePushUiStatus();
    startInAppAlertPoll();
    startGamesLiveRefresh();
    setupMoreSwipeGesture();
    setupNavProgressBar();
  });

  // Real-Time High-Five PIN Connect
  window.udaanConnectFriend = async function (event, formEl) {
    if (event) event.preventDefault();
    var csrf = document.body.getAttribute("data-csrf") || "";
    var btn = formEl.querySelector("button[type='submit']");
    var msgBox = document.getElementById("connect-feedback");
    var codeIn = formEl.querySelector("input[name='partner_code']");
    var pinIn = formEl.querySelector("input[name='partner_pin']");
    var payload = {
      _csrf: csrf,
      partner_code: codeIn ? codeIn.value : "",
      partner_pin: pinIn ? pinIn.value : "",
    };

    if (btn) btn.disabled = true;
    try {
      var resp = await fetch(formEl.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
        body: JSON.stringify(payload),
      });
      var data = await resp.json();
      if (!data.ok) {
        if (msgBox) {
          msgBox.style.display = "block";
          msgBox.style.background = "var(--red-soft)";
          msgBox.style.color = "#991b1b";
          msgBox.textContent = data.error || "Could not connect.";
        }
        return false;
      }
      if (msgBox) {
        msgBox.style.display = "block";
        msgBox.style.background = "var(--emerald-soft)";
        msgBox.style.color = "#065f46";
        msgBox.textContent =
          "High-Five Connected with " +
          data.partner_name +
          "! +" +
          data.points_earned +
          " pts" +
          (data.is_cross_zone ? " (Cross-Zone Bonus!)" : "");
      }
      if (codeIn) codeIn.value = "";
      if (pinIn) pinIn.value = "";
      var ptsEl = document.getElementById("my-game-points");
      if (ptsEl) {
        ptsEl.textContent = "⚡ " + data.my_points + " pts";
        pulseHaptic(ptsEl);
      }
      var myConns = document.getElementById("my-conns-list");
      if (myConns) {
        var d = document.createElement("div");
        d.style.cssText = "font-size:13px;padding:7px 10px;border-radius:8px;background:var(--emerald-soft);color:#065f46;font-weight:600;";
        d.textContent = "✓ Connected with " + data.partner_name + " (" + data.partner_zone + ") · +" + data.points_earned + " pts";
        myConns.prepend(d);
      }
      refreshGamesStateOnce();
      showLiveToast("High-Five Connected!", data.partner_name + " · +" + data.points_earned + " pts", "");
    } catch (_) {
      formEl.submit();
    } finally {
      if (btn) btn.disabled = false;
    }
    return false;
  };

  // Real-Time One-Shot Live Trivia Answer
  window.udaanAnswerTrivia = async function (event, btnEl) {
    if (event) event.preventDefault();
    var formEl = btnEl.closest("form");
    var card = btnEl.closest("[data-trivia-card]");
    var csrf = document.body.getAttribute("data-csrf") || "";
    var optIdx = Number(btnEl.value);

    card.querySelectorAll("button.poll-option").forEach(function (b) { b.disabled = true; });
    try {
      var resp = await fetch(formEl.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
        body: JSON.stringify({ _csrf: csrf, option_idx: optIdx }),
      });
      var data = await resp.json();
      if (!data.ok) {
        showLiveToast("Trivia", data.error || "Already answered.", "");
        return false;
      }

      var statusBadge = card.querySelector("[data-trivia-status]");
      if (statusBadge) {
        statusBadge.className = "badge " + (data.is_correct ? "badge-emerald" : "badge-neutral");
        statusBadge.textContent = data.is_correct ? "Spot On! +" + data.points_earned + " pts" : "Played (+" + data.points_earned + " pts)";
      }

      card.querySelectorAll("button.poll-option").forEach(function (b) {
        var idx = Number(b.value);
        b.disabled = true;
        if (idx === Number(data.correct_idx)) {
          b.classList.add("trivia-correct");
          var span = b.querySelector(".poll-option-content");
          if (span) span.insertAdjacentHTML("beforeend", '<span class="badge badge-emerald">Correct ✓</span>');
        } else if (idx === Number(data.my_choice)) {
          b.classList.add("trivia-wrong");
          var spanW = b.querySelector(".poll-option-content");
          if (spanW) spanW.insertAdjacentHTML("beforeend", '<span class="badge badge-plum">Your Pick</span>');
        }
      });

      var ptsEl = document.getElementById("my-game-points");
      if (ptsEl) {
        ptsEl.textContent = "⚡ " + data.my_points + " pts";
        pulseHaptic(ptsEl);
      }
      refreshGamesStateOnce();
    } catch (_) {
      formEl.submit();
    }
    return false;
  };

  function refreshGamesStateOnce() {
    if (!document.getElementById("games-live-root")) return;
    fetch("/api/games/state", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data || !data.ok) return;
        var ptsEl = document.getElementById("my-game-points");
        if (ptsEl) ptsEl.textContent = "⚡ " + data.my_points + " pts";

        var zwList = document.getElementById("zone-war-list");
        if (zwList && Array.isArray(data.zone_wars) && data.zone_wars.length) {
          var topPts = data.zone_wars[0].total_pts || 1;
          zwList.innerHTML = data.zone_wars
            .map(function (zw) {
              var pct = zw.total_pts > 0 ? Math.round((zw.total_pts / topPts) * 100) : 6;
              return (
                '<div><div style="display:flex;justify-content:space-between;font-size:13.5px;font-weight:700;margin-bottom:4px;">' +
                "<span>" + escapeHtml(zw.zone) + ' <span class="muted" style="font-weight:500;">(' + zw.players + " players)</span></span>" +
                '<span class="mono" style="color:var(--plum);">' + zw.total_pts + " pts</span></div>" +
                '<div class="progress-track"><div class="progress-fill" style="width:' + pct + '%;"></div></div></div>'
              );
            })
            .join("");
        }

        var lbList = document.getElementById("top-leaderboard-list");
        if (lbList && Array.isArray(data.leaderboard) && data.leaderboard.length) {
          lbList.innerHTML = data.leaderboard
            .map(function (lp, idx) {
              return (
                '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;padding:8px 11px;background:var(--surface-soft);border-radius:10px;font-size:13.5px;">' +
                '<div><strong class="mono" style="color:var(--plum);margin-right:6px;">#' + (idx + 1) + "</strong><strong>" + escapeHtml(lp.full_name) + '</strong> <span class="muted" style="font-size:12px;">· ' + escapeHtml(lp.zone) + "</span></div>" +
                '<strong class="mono">' + lp.points + " pts</strong></div>"
              );
            })
            .join("");
        }

        var cfList = document.getElementById("live-conns-feed");
        if (cfList && Array.isArray(data.recent_conns) && data.recent_conns.length) {
          cfList.innerHTML = data.recent_conns
            .map(function (c) {
              return (
                '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;padding:9px 11px;background:var(--surface-soft);border-radius:10px;font-size:13px;">' +
                "<div><strong>" + escapeHtml(c.from_name) + "</strong> 🤝 <strong>" + escapeHtml(c.to_name) + "</strong>" +
                (c.is_cross_zone ? ' <span class="badge badge-gold" style="margin-left:4px;">Cross-Zone!</span>' : "") + "</div>" +
                '<span class="mono" style="color:var(--plum);font-weight:700;">+' + c.points_awarded + " pts</span></div>"
              );
            })
            .join("");
        }
      })
      .catch(function () {});
  }

  function startGamesLiveRefresh() {
    if (!document.getElementById("games-live-root")) return;
    setInterval(refreshGamesStateOnce, 9000);
  }

  window.udaanOpenLightbox = function (src, caption) {
    var lb = document.getElementById("photo-lightbox");
    var img = document.getElementById("photo-lightbox-img");
    var cap = document.getElementById("photo-lightbox-caption");
    if (!lb || !img || !src) return;
    img.src = src;
    if (cap) cap.textContent = caption || "";
    lb.classList.add("open");
  };

  window.udaanCloseLightbox = function () {
    var lb = document.getElementById("photo-lightbox");
    if (lb) lb.classList.remove("open");
  };

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      window.udaanCloseLightbox();
      window.udaanToggleMore(false);
    }
  });

  // Smooth Instant Challenge Toggle (No Page Reload)
  window.udaanToggleChallenge = async function (event, formEl) {
    if (event) event.preventDefault();
    var csrf = document.body.getAttribute("data-csrf") || "";
    var row = formEl.closest(".challenge-row");
    var btn = formEl.querySelector("button[type='submit']");
    var taskKey = (formEl.querySelector("input[name='task_key']") || {}).value || "";
    var noteInput = formEl.querySelector("input[name='note']");
    var note = noteInput ? noteInput.value : "";

    if (btn) btn.disabled = true;
    try {
      var resp = await fetch(formEl.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
        body: JSON.stringify({ _csrf: csrf, task_key: taskKey, note: note }),
      });
      var data = await resp.json();
      if (!data.ok) throw new Error("Toggle failed");

      var done = data.state === "done";
      if (row) {
        row.classList.toggle("done", done);
        var badge = row.querySelector("[data-ch-badge]");
        if (badge) {
          badge.className = "badge " + (done ? "badge-emerald" : "badge-neutral");
          badge.textContent = done ? "Completed" : badge.getAttribute("data-orig-label") || "Task";
        }
        var timeEl = row.querySelector("[data-ch-time]");
        if (timeEl) timeEl.textContent = done && data.completed_at ? "Done " + data.completed_at : "";
        var noteEl = row.querySelector("[data-ch-note]");
        if (noteEl) {
          noteEl.textContent = done && data.note ? "Note: " + data.note : "";
          noteEl.style.display = done && data.note ? "block" : "none";
        }
      }
      if (noteInput) noteInput.style.display = done ? "none" : "block";
      if (btn) {
        btn.className = "btn btn-sm " + (done ? "btn-outline" : "btn-primary");
        btn.textContent = done ? "Undo" : "Mark Complete";
        pulseHaptic(btn);
      }

      var cntEl = document.getElementById("challenge-done-count");
      if (cntEl) cntEl.textContent = data.done_cnt + " of " + data.total_cnt + " Completed";
      var pctEl = document.getElementById("challenge-pct-badge");
      if (pctEl) {
        pctEl.className = "badge " + (data.done_cnt >= data.total_cnt ? "badge-emerald" : "badge-plum");
        pctEl.textContent = data.pct + "% Complete";
      }
      var fillEl = document.getElementById("challenge-progress-fill");
      if (fillEl) fillEl.style.width = data.pct + "%";
      var leftEl = document.getElementById("challenge-left-text");
      if (leftEl) {
        var left = data.total_cnt - data.done_cnt;
        leftEl.textContent = left <= 0 ? "HIGH FIVE Finisher unlocked! Show your Certificate screen at the Souvenir Booth." : left + " task" + (left === 1 ? "" : "s") + " left to unlock your Finisher badge.";
      }
    } catch (_) {
      formEl.submit();
    } finally {
      if (btn) btn.disabled = false;
    }
    return false;
  };

  // Smooth Live Stage Poll Vote (No Page Reload)
  window.udaanVotePoll = async function (event, btnEl) {
    if (event) event.preventDefault();
    var formEl = btnEl.closest("form");
    var card = btnEl.closest("[data-poll-card]");
    var csrf = document.body.getAttribute("data-csrf") || "";
    var optIdx = Number(btnEl.value);

    btnEl.disabled = true;
    try {
      var resp = await fetch(formEl.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
        body: JSON.stringify({ _csrf: csrf, option_idx: optIdx }),
      });
      var data = await resp.json();
      if (!data.ok) throw new Error("Vote failed");

      if (card) {
        var totalEl = card.querySelector("[data-poll-total]");
        if (totalEl) totalEl.textContent = data.total_votes + " vote" + (data.total_votes === 1 ? "" : "s");
        data.options.forEach(function (opt) {
          var ob = card.querySelector('.poll-option[value="' + opt.idx + '"]');
          if (!ob) return;
          var chosen = Number(data.my_choice) === Number(opt.idx);
          ob.classList.toggle("voted", chosen);
          var bar = ob.querySelector(".poll-bar");
          if (bar) bar.style.width = opt.pct + "%";
          var lblSpan = ob.querySelector("[data-opt-label]");
          if (lblSpan) lblSpan.textContent = (chosen ? "✓ " : "") + opt.label;
          var statSpan = ob.querySelector("[data-opt-stat]");
          if (statSpan) statSpan.textContent = opt.pct + "% (" + opt.votes + ")";
        });
        pulseHaptic(btnEl);
      }
    } catch (_) {
      formEl.submit();
    } finally {
      btnEl.disabled = false;
    }
    return false;
  };

  // Smooth Stage Q&A Post & Upvote (No Page Reload)
  window.udaanAskQna = async function (event, formEl) {
    if (event) event.preventDefault();
    var csrf = document.body.getAttribute("data-csrf") || "";
    var ta = formEl.querySelector("textarea[name='question']");
    var btn = formEl.querySelector("button[type='submit']");
    var q = ta ? ta.value.trim() : "";
    if (!q) return false;

    if (btn) btn.disabled = true;
    try {
      var resp = await fetch(formEl.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
        body: JSON.stringify({ _csrf: csrf, question: q }),
      });
      var data = await resp.json();
      if (!data.ok || !data.item) throw new Error("Post failed");
      if (ta) ta.value = "";
      var list = document.getElementById("qna-queue-list");
      var emptyMsg = document.getElementById("qna-empty-card");
      if (emptyMsg) emptyMsg.remove();
      if (list) {
        var it = data.item;
        var card = document.createElement("div");
        card.className = "card";
        card.style.padding = "15px 17px";
        card.innerHTML =
          '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;">' +
          '<div style="flex:1;">' +
          '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:5px;">' +
          '<strong style="font-size:13.5px;">' + escapeHtml(it.author_name) + "</strong>" +
          (it.author_zone ? '<span class="badge badge-neutral">' + escapeHtml(it.author_zone) + "</span>" : "") +
          "</div>" +
          '<p style="margin:0;font-size:14.5px;line-height:1.48;color:var(--ink);">' + escapeHtml(it.question) + "</p>" +
          "</div>" +
          '<form method="post" action="/qna/' + it.id + '/upvote" onsubmit="return udaanUpvoteQna(event, this)">' +
          '<input type="hidden" name="_csrf" value="' + escapeHtml(csrf) + '" />' +
          '<button type="submit" class="btn btn-sm btn-primary">&#9650; ' + it.upvotes + "</button>" +
          "</form></div>";
        list.prepend(card);
        pulseHaptic(card);
      }
      showLiveToast("Posted to Stage Wall!", "", "");
    } catch (_) {
      formEl.submit();
    } finally {
      if (btn) btn.disabled = false;
    }
    return false;
  };

  window.udaanUpvoteQna = async function (event, formEl) {
    if (event) event.preventDefault();
    var csrf = document.body.getAttribute("data-csrf") || "";
    var btn = formEl.querySelector("button[type='submit']");
    if (btn) btn.disabled = true;
    try {
      var resp = await fetch(formEl.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
        body: JSON.stringify({ _csrf: csrf }),
      });
      var data = await resp.json();
      if (!data.ok) throw new Error("Upvote failed");
      if (btn) {
        btn.className = "btn btn-sm " + (data.i_upvoted ? "btn-primary" : "btn-outline");
        btn.textContent = "▲ " + data.upvotes;
        pulseHaptic(btn);
      }
    } catch (_) {
      formEl.submit();
    } finally {
      if (btn) btn.disabled = false;
    }
    return false;
  };

  // Smooth Instant Memory Wall Like (No Scroll Jump)
  window.udaanLikeMemory = async function (event, formEl) {
    if (event) event.preventDefault();
    var csrf = document.body.getAttribute("data-csrf") || "";
    var btn = formEl.querySelector("button[type='submit']");
    if (btn) btn.disabled = true;
    try {
      var resp = await fetch(formEl.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
        body: JSON.stringify({ _csrf: csrf }),
      });
      var data = await resp.json();
      if (!data.ok) throw new Error("Like failed");
      if (btn) {
        btn.className = "btn btn-sm " + (data.i_liked ? "btn-primary" : "btn-outline");
        btn.textContent = "❤ " + data.likes;
        pulseHaptic(btn);
      }
    } catch (_) {
      formEl.submit();
    } finally {
      if (btn) btn.disabled = false;
    }
    return false;
  };

  window.udaanShareImage = async function (imgUrl, fileName, title, text) {
    var shareBtn = event && event.currentTarget ? event.currentTarget : null;
    try {
      if (shareBtn) shareBtn.disabled = true;
      var resp = await fetch(imgUrl, { credentials: "same-origin" });
      if (!resp.ok) throw new Error("Could not fetch image");
      var blob = await resp.blob();
      var file = new File([blob], fileName, { type: "image/png" });

      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        await navigator.share({
          files: [file],
          title: title || "UDAAN : HIGH FIVE",
          text: text || "",
        });
        return;
      }

      if (navigator.share) {
        await navigator.share({
          title: title || "UDAAN : HIGH FIVE",
          text: text || "",
          url: window.location.href,
        });
        return;
      }

      var link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = fileName;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () {
        URL.revokeObjectURL(link.href);
      }, 2000);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      window.open(imgUrl, "_blank");
    } finally {
      if (shareBtn) shareBtn.disabled = false;
    }
  };

  window.udaanSelectStars = function (val) {
    var hidden = document.getElementById("feedback-rating-input");
    if (hidden) hidden.value = String(val);
    document.querySelectorAll(".star-btn[data-star]").forEach(function (btn) {
      var s = Number(btn.getAttribute("data-star"));
      btn.classList.toggle("active", s <= val);
    });
  };

  window.udaanPreviewUpload = function (inputEl, previewImgId) {
    var preview = document.getElementById(previewImgId);
    if (!preview || !inputEl || !inputEl.files || !inputEl.files[0]) return;
    var reader = new FileReader();
    reader.onload = function (e) {
      preview.src = e.target.result;
      preview.style.display = "block";
    };
    reader.readAsDataURL(inputEl.files[0]);
  };

  window.udaanToggleMore = function (open) {
    var sheet = document.getElementById("more-sheet-backdrop");
    if (!sheet) return;
    sheet.classList.toggle("open", Boolean(open));
  };
})();
