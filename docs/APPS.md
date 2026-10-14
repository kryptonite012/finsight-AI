# FinSight apps: Windows, macOS and Android

FinSight can be installed in two ways. Both open your live FinSight site, so accounts, portfolios and alerts are the
same everywhere, and website updates reach every app without reinstalling.

| | What it is | How people get it |
|---|---|---|
| **Installable web app** | The site itself, installed with its own icon and window | Chrome/Edge: **Install app** button in FinSight's header, or the browser menu → *Install FinSight AI*. iPhone/iPad Safari: Share → *Add to Home Screen* |
| **Native installers** | `FinSight-AI-Setup.exe` (Windows), `FinSight-AI.dmg` (macOS, Apple silicon and Intel), `FinSight-AI.apk` (Android 7+) | Download buttons in the landing page's *Get the app* section |

The native apps live in `apps/`:

* `apps/desktop`: an Electron shell. It keeps navigation on the FinSight site, opens other links in the normal
  browser, grants only notification and clipboard permissions, and shows a retry page when the site cannot be reached.
* `apps/android`: a Trusted Web Activity (`androidbrowserhelper`). The site runs full-screen in the phone's Chrome
  engine, so sign-in, file uploads, report downloads and live updates behave exactly as on the web.

## Publishing the installers

The site must be live first (see `docs/DEPLOYMENT.md`).

1. In GitHub → repository **Settings → Secrets and variables → Actions → Variables**, set `APP_URL` to the site
   address, for example `https://your-hf-username-finsight-ai.hf.space`. If you deploy with a Hugging Face Space and
   `HF_SPACE` is already set, you can skip this; the address is derived from it.
2. **Actions → Build apps → Run workflow**. Pushing a tag such as `v1.0.0` does the same.
3. After about 15 minutes the three files are on the GitHub release page (private while the repository is private)
   and, when `HF_TOKEN` is set, in the public Hugging Face dataset `<user>/finsight-ai-downloads`. The website's
   download buttons (`/downloads/<file>`) redirect to that dataset; the Space deploy sets `APP_DOWNLOADS_URL`.

Pull requests that change `apps/` build all three apps as a check but publish nothing.

## Android signing key (do this once before sharing the APK widely)

Android only installs updates signed with the same key, and the app hides the browser address bar only when the
site vouches for that key. Without the secrets below, each build uses a one-off key: the app works, but it shows a
small address bar and updating requires uninstalling first.

1. Create a key on your computer (Java's `keytool` is included with Android Studio or any JDK):
   ```bash
   keytool -genkeypair -keystore finsight-release.jks -storetype PKCS12 -alias finsight \
     -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=FinSight AI"
   ```
   Keep the file and its password safe. If it is lost, existing users cannot receive updates.
2. Add four repository **secrets**:
   * `ANDROID_KEYSTORE_BASE64`: output of `base64 -w0 finsight-release.jks` (macOS: `base64 -i finsight-release.jks`);
   * `ANDROID_KEYSTORE_PASSWORD` and `ANDROID_KEY_PASSWORD`: the password you chose;
   * `ANDROID_KEY_ALIAS`: `finsight`.
3. Run **Build apps** again. Its summary prints the certificate's SHA-256 fingerprint. Put that value in the
   server's `ANDROID_CERT_SHA256` setting (Hugging Face: Space settings → secret). The server then publishes
   `/.well-known/assetlinks.json`, and the app opens full-screen.

For Google Play, the same key works as the upload key. Play needs a developer account (one-time US$25) and
an app bundle (`gradle :app:bundleRelease`).

## Code signing for Windows and macOS

The installers are not code-signed, so first launches show a warning. The release notes tell users what to click:

* **Windows**: SmartScreen → *More info* → *Run anyway*. Signing needs a code-signing certificate.
* **macOS**: the app is ad-hoc signed, so it runs on Apple silicon. First open: right-click → *Open*, or
  System Settings → Privacy & Security → *Open Anyway*. Removing the warning needs an Apple Developer ID
  (US$99/year) and notarization. electron-builder supports both through the `CSC_*` and `APPLE_*` secrets.

## Building locally

```bash
cd apps/desktop && npm ci && FINSIGHT_URL=http://localhost:5173/app npm start   # run the desktop shell
npm run dist:win    # or dist:mac / dist:linux (each on its own OS)

cd apps/android && gradle :app:assembleRelease -PappUrl=https://your-site.example/app   # needs the Android SDK
```
