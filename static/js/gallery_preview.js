document.addEventListener("DOMContentLoaded", () => {
  // Select All / Deselect All checkboxes for ZIP download
  const selectAllBox = document.getElementById("select-all-matches");
  const matchCheckboxes = Array.from(document.querySelectorAll(".match-select-checkbox"));
  if (selectAllBox && matchCheckboxes.length > 0) {
    selectAllBox.addEventListener("change", () => {
      matchCheckboxes.forEach((cb) => {
        cb.checked = selectAllBox.checked;
      });
    });
  }

  // Live polling when a search is pending/processing
  const statusBanner = document.getElementById("search-polling-banner");
  if (statusBanner) {
    const statusUrl = statusBanner.getAttribute("data-status-url");
    if (statusUrl) {
      const timer = setInterval(async () => {
        try {
          const resp = await fetch(statusUrl, { headers: { Accept: "application/json" } });
          if (!resp.ok) {
            clearInterval(timer);
            return;
          }
          const data = await resp.json();
          if (data.status === "completed" || data.status === "failed") {
            clearInterval(timer);
            window.location.reload();
          }
        } catch {
          clearInterval(timer);
        }
      }, 1200);
    }
  }

  // Full-screen photo preview modal with Prev/Next and Zoom
  const previewTriggers = Array.from(document.querySelectorAll("[data-preview-index]"));
  const modalEl = document.getElementById("photoPreviewModal");
  if (!modalEl || previewTriggers.length === 0) return;

  const modalImg = document.getElementById("modal-preview-img");
  const modalTitle = document.getElementById("modal-preview-title");
  const modalMeta = document.getElementById("modal-preview-meta");
  const modalDownload = document.getElementById("modal-download-link");
  const prevBtn = document.getElementById("modal-prev-btn");
  const nextBtn = document.getElementById("modal-next-btn");
  const zoomInBtn = document.getElementById("modal-zoom-in");
  const zoomOutBtn = document.getElementById("modal-zoom-out");
  const zoomResetBtn = document.getElementById("modal-zoom-reset");

  let currentIndex = 0;
  let zoomScale = 1.0;

  const applyZoom = () => {
    modalImg.style.transform = `scale(${zoomScale})`;
  };

  const renderSlide = (idx) => {
    currentIndex = (idx + previewTriggers.length) % previewTriggers.length;
    const item = previewTriggers[currentIndex];
    zoomScale = 1.0;
    applyZoom();
    modalImg.src = item.getAttribute("data-original-url");
    modalTitle.textContent = item.getAttribute("data-filename") || "Photograph";
    modalMeta.textContent = item.getAttribute("data-meta") || "";
    modalDownload.href = item.getAttribute("data-download-url") || "#";
  };

  previewTriggers.forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = parseInt(btn.getAttribute("data-preview-index"), 10) || 0;
      renderSlide(idx);
    });
  });

  if (prevBtn) prevBtn.addEventListener("click", () => renderSlide(currentIndex - 1));
  if (nextBtn) nextBtn.addEventListener("click", () => renderSlide(currentIndex + 1));
  if (zoomInBtn) {
    zoomInBtn.addEventListener("click", () => {
      zoomScale = Math.min(3.0, zoomScale + 0.25);
      applyZoom();
    });
  }
  if (zoomOutBtn) {
    zoomOutBtn.addEventListener("click", () => {
      zoomScale = Math.max(0.5, zoomScale - 0.25);
      applyZoom();
    });
  }
  if (zoomResetBtn) {
    zoomResetBtn.addEventListener("click", () => {
      zoomScale = 1.0;
      applyZoom();
    });
  }
});
