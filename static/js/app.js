document.addEventListener("DOMContentLoaded", () => {
  const toastContainer = document.getElementById("ff-toast-container");

  const showToastMessage = (text, level = "success") => {
    if (!toastContainer) return;
    toastContainer.innerHTML = "";
    const alert = document.createElement("div");
    alert.className = `alert alert-${level} alert-dismissible fade show shadow-sm`;
    alert.setAttribute("role", "status");
    alert.textContent = text;
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn-close";
    closeBtn.setAttribute("data-bs-dismiss", "alert");
    closeBtn.setAttribute("aria-label", "Close");
    alert.appendChild(closeBtn);
    toastContainer.appendChild(alert);
  };

  const copyTextSafe = async (text) => {
    if (!text) return false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        // Fallback below
      }
    }
    try {
      const temp = document.createElement("textarea");
      temp.value = text;
      temp.setAttribute("readonly", "");
      temp.style.position = "fixed";
      temp.style.opacity = "0";
      document.body.appendChild(temp);
      temp.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(temp);
      return ok;
    } catch {
      return false;
    }
  };

  // Copy buttons targeting either an input selector or a literal value
  document.querySelectorAll("[data-copy-target], [data-copy-value]").forEach((button) => {
    button.addEventListener("click", async () => {
      let valueToCopy = button.getAttribute("data-copy-value") || "";
      const targetSelector = button.getAttribute("data-copy-target");
      if (!valueToCopy && targetSelector) {
        const input = document.querySelector(targetSelector);
        if (input) valueToCopy = input.value || input.textContent || "";
      }

      const label = button.getAttribute("data-copy-label") || "Link";
      const ok = await copyTextSafe(valueToCopy.trim());
      if (ok) {
        const originalText = button.textContent;
        button.textContent = "Copied!";
        showToastMessage(`${label} copied to clipboard.`, "success");
        setTimeout(() => {
          button.textContent = originalText;
        }, 1800);
      } else {
        showToastMessage(
          `Unable to access clipboard automatically. Please copy the ${label.toLowerCase()} manually.`,
          "warning"
        );
      }
    });
  });

  // Web Share API with clipboard fallback
  document.querySelectorAll("[data-share-url]").forEach((button) => {
    button.addEventListener("click", async () => {
      const url = button.getAttribute("data-share-url") || "";
      const title = button.getAttribute("data-share-title") || "FaceFind AI Event Gallery";
      const text = `Find your photos from ${title} on FaceFind AI:`;

      if (navigator.share) {
        try {
          await navigator.share({ title, text, url });
          showToastMessage("Event link shared successfully.", "success");
          return;
        } catch (err) {
          if (err && err.name === "AbortError") return;
        }
      }

      const copied = await copyTextSafe(url);
      if (copied) {
        showToastMessage(
          "Web Share is unavailable on this browser; event link copied to clipboard instead.",
          "info"
        );
      } else {
        showToastMessage(
          "Sharing is unavailable in this browser. Please use the Open Event or Copy Link button.",
          "warning"
        );
      }
    });
  });

  // Toggle passcode input hint/visibility on EventForm based on access_mode
  const accessModeSelect = document.getElementById("id_access_mode");
  const passcodeGroup = document.getElementById("passcode-field-group");
  if (accessModeSelect && passcodeGroup) {
    const syncPasscodeVisibility = () => {
      const isPasscode = accessModeSelect.value === "passcode";
      passcodeGroup.classList.toggle("d-none", !isPasscode);
    };
    syncPasscodeVisibility();
    accessModeSelect.addEventListener("change", syncPasscodeVisibility);
  }
});
