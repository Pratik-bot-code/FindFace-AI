# FaceFind AI — Production Deployment, Security & Privacy Guide

## 0. Split Production Architecture (Vercel Web + Dedicated AI Worker)

Vercel Serverless Functions enforce a **500 MB** bundle limit (`LAMBDA_SIZE_EXCEEDED`), whereas the AI/ML stack (`opencv-python-headless`, `scipy`, `faiss-cpu`, `onnxruntime`, `numpy`, `insightface`, `scikit-image`) exceeds 800 MB when bundled together. FaceFind AI separates the deployment cleanly:

- **Vercel Web Function (`DEPLOYMENT_ROLE=web`)**: Installs only `requirements.txt` (`requirements/base.txt`) and `[project].dependencies` in `pyproject.toml`. Serves Django auth, event management, photo uploads, Pillow thumbnails, Pillow bounding-box previews, customer galleries, ZIP downloads, and enqueues background jobs to Redis.
- **Dedicated AI Worker (`DEPLOYMENT_ROLE=worker`)**: Runs `Dockerfile.worker` (`requirements/worker.txt` = `base.txt` + `ai.txt`) on a persistent host (Railway, Render, Fly.io, AWS ECS, or Docker VM). Executes Celery tasks for SCRFD face detection, ArcFace 512-D embedding extraction, FAISS index synchronization/rebuild, selfie matching, and periodic cleanup (`clean_expired_search_data`).
- **Shared Infrastructure Required for Split Deployment**:
  1. **PostgreSQL** (`DATABASE_URL` or `DB_*`) reachable by both Vercel and the AI worker.
  2. **Managed TLS Redis** (`CELERY_BROKER_URL=rediss://...`, `CELERY_RESULT_BACKEND`, `REDIS_CACHE_URL`) reachable by both Vercel and the AI worker.
  3. **Private S3-Compatible Object Storage** (`STORAGE_BACKEND=s3`, `AWS_STORAGE_BUCKET_NAME`, `AWS_S3_REGION_NAME`, `AWS_S3_ENDPOINT_URL`, credentials) so uploaded originals, thumbnails, and temporary selfies are shared privately without relying on Vercel's ephemeral filesystem.
  4. **Embeddings & FAISS Persistence**: Set `EMBEDDING_STORAGE_BACKEND=database` on Vercel & Worker so 512-D float32 vectors persist in PostgreSQL (`FaceEmbedding.embedding_data`), while the AI worker mounts a persistent volume at `/app/vector_store` (`VECTOR_STORE_ROOT`) for `index.faiss` / `mapping.json` and `/app/models` (`INSIGHTFACE_MODEL_ROOT`) for `buffalo_l` weights.

### Migration Plan (Monolith -> Split Vercel + AI Worker)
1. Provision managed **PostgreSQL**, managed **Redis**, and a **private S3/R2 bucket** (`Block Public Access` enabled).
2. Run migrations once from CI or a setup shell: `python manage.py migrate --noinput`.
3. Configure Vercel Environment Variables (`DEPLOYMENT_ROLE=web`, `DJANGO_SETTINGS_MODULE=config.settings.prod`, `DJANGO_SECRET_KEY`, `DATABASE_URL`, `STORAGE_BACKEND=s3`, `AWS_*`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `REDIS_CACHE_URL`, `EMBEDDING_STORAGE_BACKEND=database`, `PUBLIC_BASE_URL=https://your-domain.vercel.app`) and deploy Vercel (`.vercelignore` excludes `.venv*`, `models/`, `vector_store/`, `private_media/`).
4. Deploy `Dockerfile.worker` (or `docker-compose.worker.yml`) to your worker host with the **same** `DJANGO_SECRET_KEY`, `DATABASE_URL`, `STORAGE_BACKEND=s3`, `AWS_*`, `CELERY_*`, `EMBEDDING_STORAGE_BACKEND=database`, and `DEPLOYMENT_ROLE=worker`, plus persistent volumes for `/app/models` and `/app/vector_store`.
5. On the worker host, download/verify `buffalo_l` weights under `INSIGHTFACE_MODEL_ROOT` and trigger an initial index sync/rebuild if migrating existing embeddings.

### Local Development (Python 3.12, All-in-One)
```bash
python3.12 -m venv .venv312
# Windows PowerShell: .\.venv312\Scripts\Activate.ps1
# Linux/macOS: source .venv312/bin/activate
pip install -r requirements/worker.txt -r requirements/dev.txt
python manage.py migrate
python manage.py runserver
```

---

## 1. Environment & Secrets Management
Never commit `.env`, `DJANGO_SECRET_KEY`, database passwords, or object storage keys.
Copy `.env.example` to `.env` (or inject via systemd/Docker/secret manager) and set:
- `DJANGO_SETTINGS_MODULE=config.settings.prod`
- `DJANGO_SECRET_KEY` (>= 32 random chars)
- `DJANGO_DEBUG=False`
- `DJANGO_ALLOWED_HOSTS=photos.yourdomain.com`
- `CSRF_TRUSTED_ORIGINS=https://photos.yourdomain.com`
- `DB_ENGINE=postgresql` with `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`
- `CELERY_BROKER_URL=redis://127.0.0.1:6379/0`
- `CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/1`
- `REDIS_CACHE_URL=redis://127.0.0.1:6379/2`
- `CELERY_TASK_ALWAYS_EAGER=False`

---

## 2. Linux Production Setup (PostgreSQL, Redis, Celery, Gunicorn, Nginx)

### Install Dependencies & Collect Static Files
```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate --noinput
python manage.py collectstatic --noinput
```

### Gunicorn Service (`/etc/systemd/system/facefind-web.service`)
```ini
[Unit]
Description=FaceFind AI Gunicorn Web Server
After=network.target postgresql.service redis.service

[Service]
User=facefind
WorkingDirectory=/opt/facefind-ai
EnvironmentFile=/opt/facefind-ai/.env
ExecStart=/opt/facefind-ai/.venv/bin/gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 4 --timeout 120
Restart=always

[Install]
WantedBy=multi-user.target
```

### Celery Worker & Beat Services
```bash
# Worker (runs SCRFD detection, ArcFace embeddings, FAISS sync, and selfie search)
celery -A config worker -l info --concurrency=2 --max-tasks-per-child=200

# Periodic cleanup of expired temporary selfies (clean_expired_search_data)
celery -A config beat -l info
```

### Nginx Reverse Proxy with HTTPS
```nginx
server {
    listen 443 ssl http2;
    server_name photos.yourdomain.com;

    ssl_certificate /etc/letsencrypt/live/photos.yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/photos.yourdomain.com/privkey.pem;

    client_max_body_size 520M;

    location /static/ {
        alias /opt/facefind-ai/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }

    # NEVER expose /private_media/ or /vector_store/ publicly!
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

---

## 3. Backup & Recovery (PostgreSQL & FAISS)
- **PostgreSQL**: Schedule daily `pg_dump -Fc facefind_db > backup_$(date +%F).dump` and verify restores into a staging DB.
- **Private Media & Vector Store**: Back up `PRIVATE_MEDIA_ROOT` and `VECTOR_STORE_ROOT` together. If `VECTOR_STORE_ROOT/indexes/` is lost, you can rebuild the FAISS index from stored embeddings via the Admin **Rebuild Index** button or `rebuild_faiss_index.delay()`.

---

## 4. Biometric Privacy & Regulatory Compliance (India DPDP Act 2023 & GDPR)
- **Explicit Informed Consent**: Both event organizers (`Event.require_biometric_consent`) and customers (`SelfieSearchForm.consent_granted`) must grant explicit consent before facial processing, logged in `AuditLog`.
- **Purpose Limitation & Ephemeral Selfies**: Customer selfies are stored only in private temporary storage during search and deleted immediately upon completion (or by `clean_expired_search_data` after `SELFIE_RETENTION_MINUTES`). Selfies are never used for model training.
- **Right to Erasure**: Customers can delete all search history and temporary files at `/accounts/customer/delete-data/`, and deleting an unreferenced photo cascades to `DetectedFace`, `FaceEmbedding`, and external `.npy` vector files.
- **Model Licensing**: InsightFace pre-trained weights (`buffalo_l` SCRFD + ArcFace) are restricted to **non-commercial research** unless commercially licensed. Obtain commercial model rights before commercial launch.
