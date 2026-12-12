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
  });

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
