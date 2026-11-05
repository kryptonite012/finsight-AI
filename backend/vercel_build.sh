#!/bin/sh
# Vercel build step for a project whose Root Directory is backend/ (backend/vercel.json runs it). Only backend/ is
# deployed then, so copy in what the API needs from the rest of the repository: the built website (served by the
# API itself, as in the single-service Docker image), the config files and the public-demo seed script.
# A project rooted at the repository root uses ../vercel.json and api/index.py instead and never runs this.
set -e
if [ -f ../frontend/package.json ]; then
  npm ci --prefix ../frontend --no-audit --no-fund
  npm run build --prefix ../frontend
  rm -rf web
  cp -R ../frontend/dist web
else
  echo "vercel_build.sh: ../frontend is not available; deploying the API without the website"
fi
rm -rf _repo
mkdir -p _repo/scripts
cp -R ../configs _repo/configs
cp ../scripts/seed_demo_data.py _repo/scripts/
