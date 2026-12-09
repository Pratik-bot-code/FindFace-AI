# FaceFind AI

Production-oriented, privacy-first AI event photo finder built with Django, PostgreSQL, Celery, Redis, RetinaFace, InsightFace, and FAISS.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full system architecture, storage separation rules, biometric privacy controls, and phased roadmap, and [`docs/PHASE3_4_WINDOWS_SETUP.md`](docs/PHASE3_4_WINDOWS_SETUP.md) for Windows 11 AI model, Celery, and licensing setup.

## Quick Start (Phase 1)

1. Activate the virtual environment:
   - Windows PowerShell: `.venv\Scripts\Activate.ps1`
2. Copy `.env.example` to `.env` and set your environment variables (including `DJANGO_SECRET_KEY` and PostgreSQL settings).
3. Run migrations:
   ```powershell
   python manage.py migrate
   ```
4. Create an admin user:
   ```powershell
   python manage.py createsuperuser
   ```
5. Start the development server:
   ```powershell
   python manage.py runserver
   ```
6. Run tests:
   ```powershell
   pytest
   ```
