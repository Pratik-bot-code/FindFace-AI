document.addEventListener("DOMContentLoaded", () => {
  const uploadForm = document.getElementById("bulk-upload-form");
  const dropzone = document.getElementById("photo-dropzone");
  const filesInput = document.getElementById("id_files");
  const zipInput = document.getElementById("id_zip_file");
  const selectedSummary = document.getElementById("selected-files-summary");
  const progressBox = document.getElementById("upload-progress-box");
  const uploadBar = document.getElementById("upload-progress-bar");
  const processingBar = document.getElementById("processing-progress-bar");
  const statusLabel = document.getElementById("batch-live-status");
  const feedbackBox = document.getElementById("upload-feedback");
  const submitBtn = document.getElementById("upload-submit-btn");

  if (!uploadForm) return;

  const updateSummary = () => {
    const fileCount = filesInput && filesInput.files ? filesInput.files.length : 0;
    const zipCount = zipInput && zipInput.files ? zipInput.files.length : 0;
    if (zipCount > 0) {
      selectedSummary.textContent = `Selected ZIP archive: ${zipInput.files[0].name}`;
    } else if (fileCount > 0) {
      selectedSummary.textContent = `Selected ${fileCount} image file(s) ready to upload.`;
    } else {
      selectedSummary.textContent = "No files selected yet.";
    }
  };

  if (filesInput) {
    filesInput.addEventListener("change", () => {
      if (filesInput.files.length > 0 && zipInput) zipInput.value = "";
      updateSummary();
    });
  }

  if (zipInput) {
    zipInput.addEventListener("change", () => {
      if (zipInput.files.length > 0 && filesInput) filesInput.value = "";
      updateSummary();
    });
  }

  if (dropzone && filesInput) {
    dropzone.addEventListener("click", (event) => {
      if (event.target.tagName !== "INPUT") {
        filesInput.click();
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
      const droppedFiles = e.dataTransfer ? Array.from(e.dataTransfer.files) : [];
      if (droppedFiles.length === 0) return;

      const dt = new DataTransfer();
      if (droppedFiles.length === 1 && droppedFiles[0].name.toLowerCase().endsWith(".zip")) {
        dt.items.add(droppedFiles[0]);
        if (zipInput) zipInput.files = dt.files;
        filesInput.value = "";
      } else {
        droppedFiles.forEach((f) => dt.items.add(f));
        filesInput.files = dt.files;
        if (zipInput) zipInput.value = "";
      }
      updateSummary();
    });
  }

  const showFeedback = (message, level = "info") => {
    feedbackBox.className = `alert alert-${level} mt-3 mb-0`;
    feedbackBox.textContent = message;
    feedbackBox.classList.remove("d-none");
  };

  const pollBatchStatus = (statusUrl) => {
    const timer = setInterval(async () => {
      try {
        const resp = await fetch(statusUrl, {
          headers: { Accept: "application/json" },
        });
        if (!resp.ok) {
          clearInterval(timer);
          return;
        }
        const data = await resp.json();
        const pct = data.progress_percent || 0;
        processingBar.style.width = `${pct}%`;
        processingBar.textContent = `${pct}%`;
        statusLabel.textContent =
          `${data.status_display}: ${data.processed_files}/${data.total_files} processed ` +
          `(Unique: ${data.unique_photos_added}, Duplicates: ${data.duplicate_files_count}, Failed: ${data.failed_files_count})`;

        if (["completed", "completed_with_errors", "failed"].includes(data.status)) {
          clearInterval(timer);
          const alertLevel = data.failed_files_count > 0 ? "warning" : "success";
          showFeedback(statusLabel.textContent, alertLevel);
          setTimeout(() => window.location.reload(), 1200);
        }
      } catch {
        clearInterval(timer);
      }
    }, 1000);
  };

  uploadForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const formData = new FormData(uploadForm);
    progressBox.classList.remove("d-none");
    feedbackBox.classList.add("d-none");
    uploadBar.style.width = "0%";
    uploadBar.textContent = "0%";
    processingBar.style.width = "0%";
    processingBar.textContent = "0%";
    statusLabel.textContent = "Uploading files to private storage...";
    if (submitBtn) submitBtn.disabled = true;

    const xhr = new XMLHttpRequest();
    xhr.open("POST", uploadForm.action);
    xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
    xhr.setRequestHeader("Accept", "application/json");

    xhr.upload.addEventListener("progress", (evt) => {
      if (evt.lengthComputable) {
        const pct = Math.round((evt.loaded / evt.total) * 100);
        uploadBar.style.width = `${pct}%`;
        uploadBar.textContent = `${pct}%`;
      }
    });

    xhr.onload = () => {
      if (submitBtn) submitBtn.disabled = false;
      try {
        const payload = JSON.parse(xhr.responseText);
        if (xhr.status >= 200 && xhr.status < 300) {
          uploadBar.style.width = "100%";
          uploadBar.textContent = "100%";
          statusLabel.textContent = "Upload staged. Processing background tasks...";
          pollBatchStatus(payload.status_url);
        } else {
          showFeedback(payload.error || "Upload failed.", "danger");
        }
      } catch {
        showFeedback("Unexpected server response during upload.", "danger");
      }
    };

    xhr.onerror = () => {
      if (submitBtn) submitBtn.disabled = false;
      showFeedback("Network error occurred while uploading files.", "danger");
    };

    xhr.send(formData);
  });
});
