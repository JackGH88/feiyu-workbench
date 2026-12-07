"""Build a local verification candidate; never silently overwrite an installed app.

Public distribution additionally requires Developer ID signing and notarization.
"""
import argparse
import json
import platform
import plistlib
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build(out, arch, identity="-", dmg=False):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stage = out / "payload"
    stage.mkdir(exist_ok=False)
    bundle = stage / "工作台助手.app"
    contents = bundle / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    info = {
        "CFBundleIdentifier": "cc.qqtoken.feiyu.workbench.assistant",
        "CFBundleName": "工作台助手", "CFBundleDisplayName": "工作台助手",
        "CFBundleExecutable": "WorkbenchAssistant", "CFBundlePackageType": "APPL",
        "CFBundleVersion": "4", "CFBundleShortVersionString": "0.4.0",
        "LSMinimumSystemVersion": "12.0", "LSUIElement": True,
        "NSHighResolutionCapable": True,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run([
        "xcrun", "swiftc", "-O", "-target", f"{arch}-apple-macos12.0",
        str(HERE / "SendPolicy.swift"), str(HERE / "NativeSender.swift"),
        str(HERE / "helper/main.swift"), "-o", str(contents / "MacOS/WorkbenchAssistant"),
    ], check=True)
    subprocess.run(["codesign", "--force", "--sign", identity, str(bundle)], check=True)
    subprocess.run(["codesign", "--verify", "--strict", str(bundle)], check=True)
    (stage / "Applications").symlink_to("/Applications")
    manifest = {"version": "0.4.0", "architecture": arch, "verificationCandidate": True,
                "signing": "ad-hoc" if identity == "-" else "identity", "notarized": False,
                "automaticSendVerified": False, "bundle": str(bundle)}
    (out / "candidate.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    if dmg:
        subprocess.run(["hdiutil", "create", "-volname", "工作台助手验证版", "-srcfolder",
                        str(stage), "-format", "UDZO", str(out / "工作台助手验证版.dmg")], check=True)
    return bundle


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--arch", choices=["arm64", "x86_64"], default=platform.machine())
    parser.add_argument("--identity", default="-")
    parser.add_argument("--dmg", action="store_true")
    args = parser.parse_args()
    print(build(args.out, args.arch, args.identity, args.dmg))
