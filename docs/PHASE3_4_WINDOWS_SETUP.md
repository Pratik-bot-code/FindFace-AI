# Windows 11 Setup Guide — Phase 3 (SCRFD) & Phase 4 (ArcFace + FAISS)

## 1. Python Environment & Dependencies
From the project root in PowerShell:

```powershell
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Installed AI libraries:
- `insightface` (SCRFD face detection + ArcFace 512-D recognition)
- `onnxruntime` (CPU execution provider by default; `onnxruntime-gpu` optional for CUDA)
- `opencv-python-headless` & `Pillow` (EXIF-corrected image decoding & annotated previews)
- `numpy` & `faiss-cpu` (normalized float32 vector operations & `IndexFlatIP` similarity search)

---

## 2. InsightFace Model Installation & Offline Caching
By default, InsightFace downloads the configured model pack (`INSIGHTFACE_MODEL_NAME=buffalo_l`) into:
`INSIGHTFACE_MODEL_ROOT=models/insightface`

On first run (with internet access), InsightFace downloads `buffalo_l.zip` (~280–320 MB) into `models/insightface/models/buffalo_l/`.
For offline or air-gapped Windows servers, pre-populate `models/insightface/models/buffalo_l/` with the ONNX files (`det_10g.onnx`, `w600k_r50.onnx`, etc.).

---

## 3. Model Licensing Notice (Important)
- **Code**: `insightface` (Python package) and `faiss-cpu` are **MIT-licensed**.
- **Pre-trained Weights**: InsightFace's `buffalo_l` / SCRFD / ArcFace pre-trained weights are provided for **non-commercial research purposes only** unless you obtain a commercial license from InsightFace / the original model authors. Verify licensing before commercial deployment.

---

## 4. Running Celery & Redis on Windows 11
For asynchronous background processing:
1. Run Redis (via Docker Desktop, WSL2, or Memurai for Windows) on `127.0.0.1:6379`.
2. In `.env`, set `CELERY_TASK_ALWAYS_EAGER=False`.
3. Start the Celery worker with `--pool=solo` (recommended on Windows):
   ```powershell
   celery -A config worker --pool=solo -l info
   ```
4. For local development without Redis, keep `CELERY_TASK_ALWAYS_EAGER=True` in `.env`.
