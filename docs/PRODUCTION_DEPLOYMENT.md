# FaceFind AI — Production Deployment, Security & Privacy Guide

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
