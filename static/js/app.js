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
    refreshGamesStateOnce();
    startGamesLiveRefresh();
    setupMoreSwipeGesture();
    setupNavProgressBar();
    if (document.getElementById("selfie-canvas")) {
      window.udaanRenderSelfieFrame();
    }
  });

  window.udaanOpenCaptureModal = function (data) {
    var modal = document.getElementById("capture-modal");
    if (!modal || !data) return;
    var rarityEl = document.getElementById("capture-rarity-pill");
    var avatarEl = document.getElementById("capture-avatar");
    var nameEl = document.getElementById("capture-name");
    var metaEl = document.getElementById("capture-meta");
    var clubEl = document.getElementById("capture-club");
    var xpEl = document.getElementById("capture-xp");
    var igEl = document.getElementById("capture-ig");
    var rankEl = document.getElementById("capture-rank-line");

    var rar = String(data.rarity || "Common");
    if (rarityEl) {
      rarityEl.textContent = "✦ " + rar.toUpperCase() + " CATCH ✦";
      rarityEl.className = "rarity-pill " + rar.toLowerCase();
    }
    if (avatarEl) {
      if (data.partner_avatar) {
        avatarEl.innerHTML = '<img src="' + escapeHtml(data.partner_avatar) + '" alt="" style="width:100%;height:100%;object-fit:cover;border-radius:50%;">';
      } else {
        avatarEl.textContent = data.partner_initials || "U5";
      }
    }
    if (nameEl) nameEl.textContent = data.partner_name || "Fellow Delegate";
    if (metaEl) metaEl.textContent = (data.partner_zone || "Zone") + " · " + (data.partner_slab || "Delegate");
    if (clubEl) clubEl.textContent = data.partner_club || data.partner_bio || "UDAAN : HIGH FIVE Jaisalmer";
    if (xpEl) xpEl.textContent = "+" + (data.points_earned || 25) + " XP" + (data.is_cross_zone ? " (Cross-Zone Bonus!)" : "");
    if (igEl) {
      if (data.partner_ig) {
        var cleanIg = String(data.partner_ig).replace(/^@+/, "");
        igEl.href = "https://instagram.com/" + encodeURIComponent(cleanIg);
        igEl.textContent = "@" + cleanIg;
        igEl.style.display = "inline-flex";
      } else {
        igEl.style.display = "none";
      }
    }
    if (rankEl && data.trainer_rank) {
      rankEl.textContent = "Lv." + (data.trainer_level || 1) + " · " + data.trainer_rank + " (" + (data.my_points || 0) + " XP)";
    }
    modal.classList.add("open");
    if (navigator.vibrate) {
      try { navigator.vibrate([20, 35, 30]); } catch (_) {}
    }
  };

  window.udaanCloseCaptureModal = function () {
    var modal = document.getElementById("capture-modal");
    if (modal) modal.classList.remove("open");
  };

  // Real-Time UDAAN CATCH Connect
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
          msgBox.textContent = data.error || "Could not catch delegate.";
        }
        return false;
      }
      if (msgBox) {
        msgBox.style.display = "block";
        msgBox.style.background = "var(--emerald-soft)";
        msgBox.style.color = "#065f46";
        msgBox.textContent =
          "GOTCHA! Caught " +
          data.partner_name +
          " (" +
          (data.rarity || "Common") +
          ") · +" +
          data.points_earned +
          " XP!";
      }
      if (codeIn) codeIn.value = "";
      if (pinIn) pinIn.value = "";
      var ptsEl = document.getElementById("my-game-points");
      if (ptsEl) {
        ptsEl.textContent = "⚡ " + data.my_points + " XP";
        pulseHaptic(ptsEl);
      }
      var lvEl = document.getElementById("trainer-level-label");
      if (lvEl && data.trainer_rank) {
        lvEl.textContent = "Lv." + (data.trainer_level || 1) + " · " + data.trainer_rank;
      }
      var caughtCntEl = document.getElementById("my-caught-count");
      if (caughtCntEl && data.caught_count !== undefined) {
        caughtCntEl.textContent = String(data.caught_count) + " Caught";
      }
      var dexGrid = document.getElementById("caught-dex-grid");
      if (dexGrid) {
        var emptyNote = document.getElementById("empty-dex-note");
        if (emptyNote) emptyNote.remove();
        var wildEl = dexGrid.querySelector('.dex-card.silhouette[data-pass-code="' + String(data.partner_pass || "").replace(/"/g, "") + '"]');
        if (wildEl) wildEl.remove();

        var rarCls = "rarity-" + String(data.rarity || "common").toLowerCase();
        var card = document.createElement("div");
        card.className = "dex-card " + rarCls;
        var avHtml = data.partner_avatar
          ? '<img src="' + escapeHtml(data.partner_avatar) + '" alt="" style="width:42px;height:42px;border-radius:50%;object-fit:cover;">'
          : '<div class="avatar" style="width:42px;height:42px;font-size:15px;">' + escapeHtml(data.partner_initials || "U5") + "</div>";
        card.innerHTML =
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">' +
          '<span class="rarity-pill ' + escapeHtml(String(data.rarity || "common").toLowerCase()) + '">' + escapeHtml(data.rarity || "Common") + "</span>" +
          '<span class="mono" style="font-size:11.5px;font-weight:800;color:var(--plum);">+' + escapeHtml(String(data.points_earned || 25)) + " XP</span></div>" +
          '<div style="display:flex;align-items:center;gap:10px;margin-top:2px;">' + avHtml +
          '<div style="min-width:0;"><div style="font-weight:800;font-size:14px;">' + escapeHtml(data.partner_name) + '</div>' +
          '<div class="muted" style="font-size:11.5px;">' + escapeHtml(data.partner_zone || "Zone") + "</div></div></div>" +
          '<div class="muted" style="font-size:12px;">' + escapeHtml(data.partner_club || data.partner_pass || "") + "</div>";
        dexGrid.prepend(card);
      }
      var myConns = document.getElementById("my-conns-list");
      if (myConns) {
        var d = document.createElement("div");
        d.style.cssText = "font-size:13px;padding:7px 10px;border-radius:8px;background:var(--emerald-soft);color:#065f46;font-weight:600;";
        d.textContent = "✓ Caught " + data.partner_name + " (" + (data.rarity || "Common") + ") · +" + data.points_earned + " XP";
        myConns.prepend(d);
      }
      window.udaanOpenCaptureModal(data);
      refreshGamesStateOnce();
      showLiveToast("GOTCHA!", data.partner_name + " · +" + data.points_earned + " XP", "");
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
        ptsEl.textContent = "⚡ " + data.my_points + " XP";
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
        if (ptsEl) ptsEl.textContent = "⚡ " + data.my_points + " XP";
        var lvEl = document.getElementById("trainer-level-label");
        if (lvEl && data.trainer_rank) {
          lvEl.textContent = "Lv." + (data.trainer_level || 1) + " · " + data.trainer_rank;
        }

        var podGrid = document.getElementById("zone-podium-grid");
        if (podGrid && Array.isArray(data.zone_wars) && data.zone_wars.length) {
          podGrid.innerHTML = data.zone_wars
            .slice(0, 3)
            .map(function (zw, idx) {
              var medal = idx === 0 ? "👑" : idx === 1 ? "🥈" : "🥉";
              return (
                '<div class="podium-card' + (idx === 0 ? " rank-1" : "") + '">' +
                '<div style="font-size:20px;">' + medal + "</div>" +
                '<div style="font-size:13px;font-weight:800;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">' + escapeHtml(zw.zone) + "</div>" +
                '<div class="mono" style="font-size:18px;font-weight:900;color:#fbbf24;margin-top:2px;">' + zw.total_pts + "</div>" +
                '<div class="neon-sub" style="font-size:11px;">' + zw.players + " players</div></div>"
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
                '<strong class="mono">' + lp.points + " XP</strong></div>"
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
                "<div><strong>" + escapeHtml(c.from_name) + "</strong> ⚡ <strong>" + escapeHtml(c.to_name) + "</strong>" +
                (c.rarity ? ' <span class="rarity-pill ' + escapeHtml(String(c.rarity).toLowerCase()) + '" style="margin-left:4px;">' + escapeHtml(c.rarity) + "</span>" : "") + "</div>" +
                '<span class="mono" style="color:var(--plum);font-weight:700;">+' + c.points_awarded + " XP</span></div>"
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
      window.udaanCloseCaptureModal();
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
        if (btn.classList.contains("ig-heart-pill")) {
          btn.classList.toggle("liked", Boolean(data.i_liked));
        } else {
          btn.className = "btn btn-sm " + (data.i_liked ? "btn-primary" : "btn-outline");
        }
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

  // ── In-App QR Scanner for UDAAN CATCH ──
  var _qrStream = null;
  var _qrTimer = null;

  window.udaanStopQrScan = function () {
    if (_qrTimer) {
      clearInterval(_qrTimer);
      _qrTimer = null;
    }
    if (_qrStream) {
      _qrStream.getTracks().forEach(function (t) { t.stop(); });
      _qrStream = null;
    }
    var box = document.getElementById("qr-scan-box");
    if (box) box.style.display = "none";
  };

  window.udaanStartQrScan = async function () {
    var box = document.getElementById("qr-scan-box");
    var vid = document.getElementById("qr-scan-video");
    var st = document.getElementById("qr-scan-status");
    if (!box || !vid) return;
    window.udaanStopQrScan();
    box.style.display = "block";
    if (st) st.textContent = "Starting camera… point at a fellow delegate's Pass QR";

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      if (st) st.textContent = "Camera preview unavailable here — type Pass ID & 4-digit PIN below.";
      return;
    }
    try {
      _qrStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      vid.srcObject = _qrStream;
      await vid.play();
    } catch (_) {
      if (st) st.textContent = "Camera permission declined — type Pass ID below or scan with iPhone Camera app.";
      return;
    }

    if (!("BarcodeDetector" in window)) {
      if (st) st.textContent = "Point your iPhone Camera app directly at the Pass QR, or enter Pass ID below.";
      return;
    }

    var detector;
    try {
      detector = new window.BarcodeDetector({ formats: ["qr_code"] });
    } catch (_) {
      if (st) st.textContent = "Use your phone camera or enter Pass ID below.";
      return;
    }

    if (st) st.textContent = "Scanning… hold QR inside frame";
    _qrTimer = setInterval(async function () {
      if (!vid || vid.readyState < 2) return;
      try {
        var codes = await detector.detect(vid);
        if (!codes || !codes.length) return;
        var raw = String(codes[0].rawValue || "");
        var match = raw.match(/connect=([A-Za-z0-9_-]+)/i) || raw.match(/(UDAAN-[A-Za-z0-9-]+)/i);
        if (match && match[1]) {
          var codeIn = document.getElementById("catch-partner-code");
          if (codeIn) codeIn.value = match[1].toUpperCase();
          window.udaanStopQrScan();
          var pinIn = document.getElementById("catch-partner-pin");
          if (pinIn) pinIn.focus();
          showLiveToast("Pass Scanned!", match[1].toUpperCase() + " — now ask their 4-digit PIN!", "");
        }
      } catch (_) {}
    }, 350);
  };

  // ── UDAAN Branded Selfie Frame Studio ──
  var _selfieState = {
    theme: "sunset",
    stream: null,
    sourceCanvas: null,
  };

  function _drawRoundedRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  window.udaanSetSelfieTheme = function (theme, btnEl) {
    _selfieState.theme = theme || "sunset";
    document.querySelectorAll(".selfie-theme-btn[data-theme]").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-theme") === _selfieState.theme);
    });
    if (btnEl) pulseHaptic(btnEl);
    window.udaanRenderSelfieFrame();
  };

  window.udaanStartSelfieCam = async function () {
    var vid = document.getElementById("selfie-video");
    var canvas = document.getElementById("selfie-canvas");
    var snapBtn = document.getElementById("btn-snap-selfie");
    if (!vid || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showLiveToast("Use Gallery", "Pick any photo from your Camera Roll to apply the UDAAN Frame!", "");
      return;
    }
    try {
      if (_selfieState.stream) {
        _selfieState.stream.getTracks().forEach(function (t) { t.stop(); });
      }
      _selfieState.stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "user", width: { ideal: 900 }, height: { ideal: 1125 } },
      });
      vid.srcObject = _selfieState.stream;
      vid.style.display = "block";
      if (canvas) canvas.style.display = "none";
      if (snapBtn) snapBtn.style.display = "inline-flex";
      await vid.play();
    } catch (_) {
      showLiveToast("Camera Blocked", "Tap Choose Photo to apply the UDAAN Frame to any gallery photo.", "");
    }
  };

  window.udaanSnapSelfie = function () {
    var vid = document.getElementById("selfie-video");
    var canvas = document.getElementById("selfie-canvas");
    var snapBtn = document.getElementById("btn-snap-selfie");
    if (!vid) return;
    var w = vid.videoWidth || 900;
    var h = vid.videoHeight || 1125;
    var off = document.createElement("canvas");
    off.width = w;
    off.height = h;
    var octx = off.getContext("2d");
    // Mirror front camera naturally
    octx.translate(w, 0);
    octx.scale(-1, 1);
    octx.drawImage(vid, 0, 0, w, h);
    _selfieState.sourceCanvas = off;
    if (_selfieState.stream) {
      _selfieState.stream.getTracks().forEach(function (t) { t.stop(); });
      _selfieState.stream = null;
    }
    vid.style.display = "none";
    if (snapBtn) snapBtn.style.display = "none";
    if (canvas) canvas.style.display = "block";
    window.udaanRenderSelfieFrame();
  };

  window.udaanLoadSelfieFile = function (inputEl) {
    if (!inputEl || !inputEl.files || !inputEl.files[0]) return;
    if (_selfieState.stream) {
      _selfieState.stream.getTracks().forEach(function (t) { t.stop(); });
      _selfieState.stream = null;
    }
    var vid = document.getElementById("selfie-video");
    var canvas = document.getElementById("selfie-canvas");
    var snapBtn = document.getElementById("btn-snap-selfie");
    if (vid) vid.style.display = "none";
    if (snapBtn) snapBtn.style.display = "none";
    if (canvas) canvas.style.display = "block";

    var reader = new FileReader();
    reader.onload = function (ev) {
      var img = new Image();
      img.onload = function () {
        var off = document.createElement("canvas");
        off.width = img.naturalWidth || img.width || 900;
        off.height = img.naturalHeight || img.height || 1125;
        off.getContext("2d").drawImage(img, 0, 0);
        _selfieState.sourceCanvas = off;
        window.udaanRenderSelfieFrame();
      };
      img.src = ev.target.result;
    };
    reader.readAsDataURL(inputEl.files[0]);
  };

  window.udaanRenderSelfieFrame = function () {
    var canvas = document.getElementById("selfie-canvas");
    var studio = document.getElementById("selfie-studio");
    if (!canvas) return;
    var ctx = canvas.getContext("2d");
    var W = canvas.width;
    var H = canvas.height;
    var theme = _selfieState.theme || "sunset";
    var mName = (studio && studio.getAttribute("data-member-name")) || "UDAAN Delegate";
    var mZone = (studio && studio.getAttribute("data-member-zone")) || "District 3060";
    var mPass = (studio && studio.getAttribute("data-member-pass")) || "UDAAN";

    // Outer metallic/sunset frame gradient
    var grad = ctx.createLinearGradient(0, 0, W, H);
    if (theme === "gold") {
      grad.addColorStop(0, "#4d0f2e");
      grad.addColorStop(0.45, "#d97706");
      grad.addColorStop(1, "#fef08a");
    } else if (theme === "neon") {
      grad.addColorStop(0, "#0d0818");
      grad.addColorStop(0.5, "#c81e6a");
      grad.addColorStop(1, "#38bdf8");
    } else {
      grad.addColorStop(0, "#6d133e");
      grad.addColorStop(0.55, "#c81e6a");
      grad.addColorStop(1, "#f59e0b");
    }
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, W, H);

    // Inner photo viewport
    var pad = 28;
    var ix = pad;
    var iy = pad;
    var iw = W - pad * 2;
    var ih = H - pad * 2;

    ctx.save();
    _drawRoundedRect(ctx, ix, iy, iw, ih, 32);
    ctx.clip();

    if (_selfieState.sourceCanvas) {
      var src = _selfieState.sourceCanvas;
      var scale = Math.max(iw / src.width, ih / src.height);
      var dw = src.width * scale;
      var dh = src.height * scale;
      var dx = ix + (iw - dw) / 2;
      var dy = iy + (ih - dh) / 2;
      ctx.drawImage(src, dx, dy, dw, dh);
    } else {
      var ph = ctx.createLinearGradient(ix, iy, ix + iw, iy + ih);
      ph.addColorStop(0, "#1c0f33");
      ph.addColorStop(1, "#4d1244");
      ctx.fillStyle = ph;
      ctx.fillRect(ix, iy, iw, ih);
      ctx.fillStyle = "rgba(255,255,255,0.88)";
      ctx.textAlign = "center";
      ctx.font = "700 32px sans-serif";
      ctx.fillText("Tap Camera or Choose Photo", W / 2, H / 2 - 20);
      ctx.fillStyle = "rgba(255,255,255,0.62)";
      ctx.font = "500 22px sans-serif";
      ctx.fillText("to stamp your UDAAN Jaisalmer Frame", W / 2, H / 2 + 22);
    }

    // Top subtle badge inside frame
    ctx.fillStyle = "rgba(18, 8, 32, 0.72)";
    _drawRoundedRect(ctx, ix + 24, iy + 24, 290, 48, 24);
    ctx.fill();
    ctx.fillStyle = "#f5b942";
    ctx.font = "800 20px sans-serif";
    ctx.textAlign = "left";
    ctx.fillText("✦ UDAAN : HIGH FIVE", ix + 44, iy + 55);

    // Bottom dark gradient + editorial ribbon
    var bGrad = ctx.createLinearGradient(0, iy + ih - 240, 0, iy + ih);
    bGrad.addColorStop(0, "rgba(16, 8, 28, 0)");
    bGrad.addColorStop(1, "rgba(16, 8, 28, 0.92)");
    ctx.fillStyle = bGrad;
    ctx.fillRect(ix, iy + ih - 240, iw, 240);

    ctx.fillStyle = "#ffffff";
    ctx.font = "800 38px sans-serif";
    ctx.fillText(mName, ix + 30, iy + ih - 86);

    ctx.fillStyle = "#fbbf24";
    ctx.font = "700 23px sans-serif";
    ctx.fillText(mZone + "  •  JAISALMER 2026", ix + 30, iy + ih - 44);

    ctx.textAlign = "right";
    ctx.fillStyle = "rgba(255,255,255,0.75)";
    ctx.font = "700 20px monospace";
    ctx.fillText(mPass, ix + iw - 30, iy + ih - 44);
    ctx.restore();

    // Sync hidden base64 field whenever user selected or snapped a real photo
    var hidden = document.getElementById("selfie-photo-data");
    if (hidden) {
      hidden.value = _selfieState.sourceCanvas ? canvas.toDataURL("image/jpeg", 0.9) : "";
    }
    var postBtn = document.getElementById("btn-post-selfie");
    if (postBtn && _selfieState.sourceCanvas) {
      postBtn.disabled = false;
    }
  };

  window.udaanDownloadSelfie = function () {
    var canvas = document.getElementById("selfie-canvas");
    if (!canvas) return;
    if (!_selfieState.sourceCanvas) {
      showLiveToast("Pick a Photo First", "Tap Camera or Choose Photo above first.", "");
      return;
    }
    var a = document.createElement("a");
    a.href = canvas.toDataURL("image/jpeg", 0.92);
    a.download = "UDAAN-HIGH-FIVE-Selfie.jpg";
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  window.udaanShareSelfie = async function () {
    var canvas = document.getElementById("selfie-canvas");
    if (!canvas || !_selfieState.sourceCanvas) {
      showLiveToast("Pick a Photo First", "Take a selfie or pick one from Gallery first.", "");
      return;
    }
    canvas.toBlob(async function (blob) {
      if (!blob) return;
      var file = new File([blob], "UDAAN-HIGH-FIVE-Selfie.jpg", { type: "image/jpeg" });
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        try {
          await navigator.share({
            files: [file],
            title: "UDAAN : HIGH FIVE — Jaisalmer",
            text: "Making memories at UDAAN : HIGH FIVE Jaisalmer!",
          });
          return;
        } catch (_) {}
      }
      window.udaanDownloadSelfie();
    }, "image/jpeg", 0.92);
  };
})();
