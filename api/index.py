"""Vercel entrypoint: the FastAPI backend as one Python function.

vercel.json builds the website (served by Vercel's CDN) and routes /api/*, /docs, /downloads/* and
/.well-known/assetlinks.json here. Dependencies come from requirements.txt. Setup: docs/DEPLOYMENT.md, "Vercel".
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.serverless import configure_environment  # noqa: E402

# The website's "Get the app" buttons: the same public installer location render.yaml uses (the GitHub
# repository is private). Override with APP_DOWNLOADS_URL in the Vercel project settings.
if not os.environ.get("APP_DOWNLOADS_URL"):
    os.environ["APP_DOWNLOADS_URL"] = "https://huggingface.co/datasets/sarthak012/finsight-ai-downloads/resolve/main/"
configure_environment()  # before the settings load: production mode, /tmp paths, database URL

from app.main import app  # noqa: E402,F401  (Vercel serves the ASGI application named `app`)
