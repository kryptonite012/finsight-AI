// electron-builder afterPack hook: ad-hoc sign the final macOS app. Apple-silicon Macs refuse to run code with no
// signature at all, and electron-builder skips signing in some builds (pull requests, no Developer ID). An ad-hoc
// signature lets the app run; users confirm the first launch once (right-click -> Open). With an Apple Developer ID
// configured, electron-builder's own signing replaces this one.
"use strict";
const { execFileSync } = require("node:child_process");
const path = require("node:path");

const UNIVERSAL = 4; // builder-util Arch.universal

exports.default = async function adhocSign(context) {
  if (context.electronPlatformName !== "darwin") return;
  // the x64 and arm64 halves are merged into the universal app afterwards; sign only the merged result
  if (context.arch !== UNIVERSAL) return;
  const app = path.join(context.appOutDir, `${context.packager.appInfo.productFilename}.app`);
  execFileSync("codesign", ["--force", "--deep", "--sign", "-", app], { stdio: "inherit" });
  execFileSync("codesign", ["--verify", "--deep", "--strict", app], { stdio: "inherit" });
  console.log(`  • ad-hoc signed  app=${app}`);
};
