# FaceFind AI — System Architecture & Engineering Blueprint

## 1. High-Level Overview
FaceFind AI is a production-oriented, privacy-first event photo discovery web platform built with **Django**, **PostgreSQL**, **Celery + Redis**, **RetinaFace**, **InsightFace**, and **FAISS**.

It allows event organizers/admins to ingest 50,000–100,000+ event photographs per event, index faces asynchronously in background workers, and enable authorized guests to find their photos via a selfie upload or live camera capture—without ever exposing private galleries via public URLs or storing raw images/embeddings in relational database columns.

---

## 2. Clean Modular Django Architecture

```
FaceFind AI/
├── config/                     # Django project configuration
│   ├── settings/
│   │   ├── base.py             # Shared settings, logging, storage contracts
│   │   ├── dev.py              # Local development settings
│   │   └── prod.py             # Production security, Postgres, S3/object storage
│   ├── celery.py               # Celery application & task autodiscovery
│   ├── urls.py                 # Root URL routing
│   ├── asgi.py
│   └── wsgi.py
├── apps/
│   ├── core/                   # Shared abstractions, private storage helpers, mixins, home view
│   ├── accounts/               # Admin/organizer authentication & custom User model
│   ├── events/                 # Event lifecycle, authorization policies, consent settings
│   ├── photos/                 # [Phase 2] Bulk ingestion, SHA-256 deduplication, authorized downloads
│   ├── indexing/               # [Phase 3] Celery workers, RetinaFace, InsightFace, FAISS index builder
│   └── search/                 # [Phase 4] Biometric consent gate, selfie search, matched gallery
├── templates/                  # Bootstrap 5 base & app templates
├── static/                     # CSS, JS, brand assets (publicly servable UI assets only)
├── private_media/              # Local non-public storage for event photos & thumbnails (gitignored)
├── vector_store/               # Local storage for .npy embeddings & FAISS indexes (gitignored)
├── requirements/
│   ├── base.txt                # Web, DB, Celery, Redis, storage dependencies
│   ├── dev.txt                 # Pytest, Ruff, Coverage
│   └── ai.txt                  # RetinaFace, InsightFace, ONNX Runtime, FAISS
├── docs/
│   └── ARCHITECTURE.md
├── .env.example
└── manage.py
```

---

## 3. Data & Storage Separation Rules (Strict Compliance)

1. **PostgreSQL (Relational Metadata Only)**
   - Stores users, events, access policies, photo metadata (storage key, SHA-256 hash, dimensions, processing status), face bounding boxes, and `faiss_vector_id` integers.
   - **Never** stores original image binary blobs (`BinaryField`) or raw float embedding arrays in ordinary relational columns.

2. **Private Photo Storage (`private_media/` in dev → S3/MinIO/GCS in prod)**
   - Completely isolated from `STATIC_ROOT` and never mapped to a public `/media/` URL.
   - Served exclusively through Django authorization views (`FileResponse` / `X-Accel-Redirect` / time-limited signed URLs) after verifying event access.
   - Uses content-addressed / deterministic keys (`events/<event_uuid>/originals/<sha256_prefix>/<sha256>.<ext>`) to prevent duplicate storage and processing.

3. **Vector & Embedding Storage (`vector_store/` in dev → Shared NVMe / Object Storage in prod)**
   - 512-D normalized face embeddings are persisted in memory-mapped NumPy shards (`.npy`) and indexed into per-event FAISS indexes (`IndexFlatIP` for small/medium events, `IndexIVFFlat` / `IndexHNSWFlat` for 50k–100k+ photos).
   - Stored outside PostgreSQL and backed up independently.

---

## 4. Security, Privacy & Biometric Compliance

- **Secrets Management**: All secrets (`SECRET_KEY`, database credentials, Redis URL, object storage keys) are injected via environment variables (`.env` locally, secret manager in production).
- **Event-Level Authorization**:
  - Admins manage only events they own (or any event if superuser).
  - Events define an access mode (`passcode`, `invite_only`, or `open_with_link`) using hashed passcodes—never plaintext secrets—and session-scoped event authorization tokens.
- **Biometric Consent & Ephemeral Query Processing**:
  - Every event enforces an explicit biometric consent check before a guest can upload or capture a selfie.
  - Guest selfies are processed transiently in memory (or short-lived encrypted temp buffer) solely to compute a query vector and are deleted immediately after search.
- **Model Licensing Verification**:
  - Before any commercial deployment, verify licenses for **RetinaFace** weights and **InsightFace** (`buffalo_l` / ArcFace) pre-trained models, as several InsightFace models carry non-commercial research restrictions unless commercially licensed.

---

## 5. Phased Delivery Roadmap

| Phase | Scope | Status |
| :--- | :--- | :--- |
| **Phase 1** | Architecture, folder structure, `.venv`, requirements, Django config, Admin Auth, Event Management | **Current** |
| **Phase 2** | Bulk photo upload (chunked/manifest), SHA-256 deduplication, private storage serving, thumbnails | Planned |
| **Phase 3** | Celery + Redis workers, RetinaFace + InsightFace pipeline, FAISS index builder, Admin indexing progress dashboard | Planned |
| **Phase 4** | Customer selfie upload & WebRTC camera capture, explicit biometric consent gate, FAISS similarity search, individual & streaming ZIP downloads | Planned |
| **Phase 5** | Production hardening, S3/object storage adapter, Nginx `X-Accel-Redirect`, load/performance tuning for 100k photos | Planned |
