"""Publish FinSight to a Hugging Face Space and wait until the site answers.

Run by .github/workflows/deploy-huggingface.yml:  python deploy/huggingface/deploy.py <assembled-space-folder>
Environment: HF_TOKEN (write token), HF_SPACE ("user/space"), optional ADMIN_EMAILS, optional WAIT=0.
First run creates the Space (Docker, public) with a random JWT_SECRET; later runs keep that secret.
"""

from __future__ import annotations

import os
import secrets
import sys
import time
import urllib.request

from huggingface_hub import HfApi

TERMINAL_ERRORS = {"BUILD_ERROR", "CONFIG_ERROR", "RUNTIME_ERROR", "NO_APP_FILE"}


def space_host(space: str) -> str:
    return space.lower().replace("/", "-").replace("_", "-").replace(".", "-") + ".hf.space"


def downloads_url(space: str) -> str:
    owner = space.split("/")[0]
    return f"https://huggingface.co/datasets/{owner}/finsight-ai-downloads/resolve/main/"


def main(folder: str) -> int:
    token, space = os.environ["HF_TOKEN"], os.environ["HF_SPACE"]
    admins = os.environ.get("ADMIN_EMAILS", "").strip()
    api = HfApi(token=token)
    print(f"Signed in to Hugging Face as {api.whoami()['name']}")

    if not api.repo_exists(space, repo_type="space"):
        print(f"Creating Space {space}")
        api.create_repo(space, repo_type="space", space_sdk="docker", private=False,
                        space_secrets=[{"key": "JWT_SECRET", "value": secrets.token_urlsafe(48)}])
    else:
        print(f"Space {space} exists; keeping its JWT_SECRET")
    if admins:
        api.add_space_secret(space, "ADMIN_EMAILS", admins, description="Only these emails become admins")
        print("ADMIN_EMAILS secret set")
    api.add_space_variable(space, "APP_DOWNLOADS_URL", downloads_url(space),
                           description="Where the website's app download buttons point")

    info = api.upload_folder(repo_id=space, repo_type="space", folder_path=folder, delete_patterns="*",
                             commit_message=f"Deploy {os.environ.get('GITHUB_SHA', 'local')[:12]}")
    print(f"Uploaded: {info.commit_url}")

    if os.environ.get("WAIT", "1") == "0":
        return 0
    url = f"https://{space_host(space)}"
    deadline = time.time() + 40 * 60
    last = None
    time.sleep(30)  # let the new build register before reading its stage
    while time.time() < deadline:
        stage = api.get_space_runtime(space).stage
        if stage != last:
            print(f"Space stage: {stage}", flush=True)
            last = stage
        if stage in TERMINAL_ERRORS:
            print(f"::error::Space failed with {stage}. Logs: https://huggingface.co/spaces/{space}?logs=container")
            return 1
        if stage == "RUNNING":
            try:
                with urllib.request.urlopen(f"{url}/api/v1/health", timeout=20) as r:  # noqa: S310 (fixed https URL)
                    if r.status == 200:
                        print(f"Live: {url}")
                        summary = os.environ.get("GITHUB_STEP_SUMMARY")
                        if summary:
                            with open(summary, "a", encoding="utf-8") as fh:
                                fh.write(f"### FinSight is live: {url}\n")
                        return 0
            except OSError as e:
                print(f"waiting for the site to answer: {e}")
        time.sleep(20)
    print(f"::error::Timed out waiting for {url}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
