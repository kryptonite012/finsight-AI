"""FinSight AI backend."""

import os as _os

if _os.environ.get("VERCEL") and not _os.environ.get("SERVERLESS"):
    # Running on Vercel with backend/ as the project's Root Directory (FastAPI detected, so api/index.py is not
    # used): apply the same serverless defaults before any settings load. See app/serverless.py.
    from app.serverless import configure_environment as _configure_environment

    _configure_environment()
