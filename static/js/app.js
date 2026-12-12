/* UDAAN : HIGH FIVE Member App Client Helpers */
(function () {
  "use strict";

  // Auto-dismiss non-error toasts gently after 5.5s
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

    // Register Service Worker cleanly for iOS/Android PWA support
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/service-worker.js").catch(function () {});
    }
  });

  // Native iPhone / Android Image Share (Pass PNG / Certificate PNG)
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

      // Fallback: direct PNG download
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

  // Interactive 5-Star Rating Control on Feedback page
  window.udaanSelectStars = function (val) {
    var hidden = document.getElementById("feedback-rating-input");
    if (hidden) hidden.value = String(val);
    document.querySelectorAll(".star-btn[data-star]").forEach(function (btn) {
      var s = Number(btn.getAttribute("data-star"));
      btn.classList.toggle("active", s <= val);
    });
  };

  // Live Image Upload Preview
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

  // Mobile "More" Bottom Sheet Toggle
  window.udaanToggleMore = function (open) {
    var sheet = document.getElementById("more-sheet-backdrop");
    if (!sheet) return;
    sheet.classList.toggle("open", Boolean(open));
  };
})();
