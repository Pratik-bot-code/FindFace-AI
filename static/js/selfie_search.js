document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("selfie-search-form");
  const dropzone = document.getElementById("selfie-dropzone");
  const fileInput = document.getElementById("id_selfie_file");
  const cameraHiddenInput = document.getElementById("id_camera_data_url");
  const previewContainer = document.getElementById("selfie-preview-container");
  const previewImg = document.getElementById("selfie-preview-img");
  const replaceBtn = document.getElementById("replace-selfie-btn");
  const startCamBtn = document.getElementById("start-camera-btn");
  const captureBtn = document.getElementById("capture-photo-btn");
  const stopCamBtn = document.getElementById("stop-camera-btn");
  const videoEl = document.getElementById("camera-video");
  const canvasEl = document.getElementById("camera-canvas");
  const cameraBox = document.getElementById("camera-box");
  const cameraError = document.getElementById("camera-error");
  const submitBtn = document.getElementById("selfie-submit-btn");
  const loadingBox = document.getElementById("selfie-loading-state");

  let activeStream = null;

  const stopCamera = () => {
    if (activeStream) {
      activeStream.getTracks().forEach((t) => t.stop());
      activeStream = null;
    }
    if (cameraBox) cameraBox.classList.add("d-none");
  };

  const showPreview = (src) => {
    if (!previewImg || !previewContainer) return;
    previewImg.src = src;
    previewContainer.classList.remove("d-none");
  };

  const resetSelection = () => {
    if (fileInput) fileInput.value = "";
    if (cameraHiddenInput) cameraHiddenInput.value = "";
    if (previewContainer) previewContainer.classList.add("d-none");
    if (previewImg) previewImg.src = "";
  };

  const handleSelectedFile = (file) => {
    if (!file) return;
    stopCamera();
    if (cameraHiddenInput) cameraHiddenInput.value = "";
    const reader = new FileReader();
    reader.onload = (e) => showPreview(e.target.result);
    reader.readAsDataURL(file);
  };

  if (fileInput) {
    fileInput.addEventListener("change", () => {
      if (fileInput.files && fileInput.files[0]) {
        handleSelectedFile(fileInput.files[0]);
      }
    });
  }

  if (dropzone && fileInput) {
    dropzone.addEventListener("click", (e) => {
      if (e.target.tagName !== "INPUT" && e.target.tagName !== "BUTTON") {
        fileInput.click();
      }
    });
    ["dragenter", "dragover"].forEach((evtName) => {
      dropzone.addEventListener(evtName, (e) => {
        e.preventDefault();
        dropzone.classList.add("drag-over");
      });
    });
    ["dragleave", "drop"].forEach((evtName) => {
      dropzone.addEventListener(evtName, (e) => {
        e.preventDefault();
        dropzone.classList.remove("drag-over");
      });
    });
    dropzone.addEventListener("drop", (e) => {
      const dropped = e.dataTransfer ? Array.from(e.dataTransfer.files) : [];
      if (dropped.length === 0) return;
      const dt = new DataTransfer();
      dt.items.add(dropped[0]);
      fileInput.files = dt.files;
      handleSelectedFile(dropped[0]);
    });
  }

  if (replaceBtn) {
    replaceBtn.addEventListener("click", resetSelection);
  }

  if (startCamBtn) {
    startCamBtn.addEventListener("click", async () => {
      if (cameraError) cameraError.classList.add("d-none");
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        if (cameraError) {
          cameraError.textContent = "Camera capture is not supported in this browser. Please upload a selfie file.";
          cameraError.classList.remove("d-none");
        }
        return;
      }
      try {
        activeStream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: "user", width: { ideal: 1280 }, height: { ideal: 720 } },
          audio: false,
        });
        videoEl.srcObject = activeStream;
        cameraBox.classList.remove("d-none");
      } catch {
        if (cameraError) {
          cameraError.textContent = "Camera access was denied or unavailable. You can upload a selfie file instead.";
          cameraError.classList.remove("d-none");
        }
      }
    });
  }

  if (captureBtn && videoEl && canvasEl) {
    captureBtn.addEventListener("click", () => {
      canvasEl.width = videoEl.videoWidth || 640;
      canvasEl.height = videoEl.videoHeight || 480;
      const ctx = canvasEl.getContext("2d");
      ctx.drawImage(videoEl, 0, 0, canvasEl.width, canvasEl.height);
      const dataUrl = canvasEl.toDataURL("image/jpeg", 0.92);
      if (cameraHiddenInput) cameraHiddenInput.value = dataUrl;
      if (fileInput) fileInput.value = "";
      stopCamera();
      showPreview(dataUrl);
    });
  }

  if (stopCamBtn) {
    stopCamBtn.addEventListener("click", stopCamera);
  }

  if (form) {
    form.addEventListener("submit", () => {
      if (submitBtn) submitBtn.disabled = true;
      if (loadingBox) loadingBox.classList.remove("d-none");
    });
  }
});
