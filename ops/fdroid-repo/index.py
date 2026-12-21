#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes index.html into an F-Droid repository: how to add it, then one row per app with its icon and newest version.

publish.sh runs it after `fdroid update`, replacing the page fdroid writes there (the QR code and an app count
only). Reads index-v2.json, which `fdroid update` has just written; the key's fingerprint comes from entry.jar's
certificate through openssl, and is left out when openssl is missing.

    python3 index.py <repo>       # <repo> is the folder with index-v2.json, entry.jar and the APKs
"""

import hashlib
import html
import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path


def localized(value) -> str:
    """index-v2.json holds texts per locale; the page is English, so en-US, else whichever there is."""
    if not value:
        return ""
    return value.get("en-US") or next(iter(value.values()))


def fingerprint(repo: Path) -> str | None:
    """The SHA-256 of the certificate that signs entry.jar, as the F-Droid client compares it."""
    try:
        with zipfile.ZipFile(repo / "entry.jar") as jar:
            signature = next(name for name in jar.namelist()
                             if name.startswith("META-INF/") and name.endswith((".RSA", ".DSA", ".EC")))
            pkcs7 = jar.read(signature)
        certificate = subprocess.run(["openssl", "pkcs7", "-inform", "DER", "-print_certs"], input=pkcs7,
                                     check=True, capture_output=True).stdout
        der = subprocess.run(["openssl", "x509", "-outform", "DER"], input=certificate,
                             check=True, capture_output=True).stdout
    except (OSError, StopIteration, zipfile.BadZipFile, subprocess.CalledProcessError):
        return None
    return hashlib.sha256(der).hexdigest().upper()


def megabytes(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB"


def date(milliseconds: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(milliseconds / 1000))


def web_link(url: str | None, text: str) -> str:
    # Only a web address becomes a link: a javascript: URL in an app's metadata would otherwise run on this page.
    if not url or not url.startswith(("https://", "http://")):
        return ""
    return f'<a href="{html.escape(url)}">{html.escape(text)}</a>'


def render(index: dict, key: str | None) -> str:
    escape = html.escape
    repository = index["repo"]
    address = repository["address"]
    rows = []
    apps = sorted(index["packages"].items(), key=lambda item: localized(item[1]["metadata"].get("name")).lower() or item[0])
    for package_id, package in apps:
        metadata = package["metadata"]
        versions = sorted(package["versions"].values(), key=lambda version: version["manifest"]["versionCode"],
                          reverse=True)
        newest = versions[0]
        manifest = newest["manifest"]
        name = localized(metadata.get("name")) or package_id
        icon = localized(metadata.get("icon"))
        icon_tag = f'<img src=".{escape(icon["name"])}" alt="" width="48" height="48">' if icon else ""
        sdk = manifest.get("usesSdk", {})
        facts = [f"API {sdk['minSdkVersion']}+" if "minSdkVersion" in sdk else "",
                 ", ".join(manifest.get("nativecode", [])),
                 escape(localized(metadata.get("license")) if isinstance(metadata.get("license"), dict)
                        else metadata.get("license") or "")]
        links = [web_link(metadata.get("webSite"), "Website"), web_link(metadata.get("sourceCode"), "Source")]
        permissions = "".join(f"<li><code>{escape(permission['name'])}</code></li>"
                              for permission in manifest.get("usesPermission", []))
        older = "".join(
            f'<li><a href=".{escape(version["file"]["name"])}">{escape(version["manifest"]["versionName"])}</a>'
            f' ({version["manifest"]["versionCode"]}) · {date(version["added"])} · {megabytes(version["file"]["size"])}</li>'
            for version in versions[1:])
        rows.append(f"""
<tr id="{escape(package_id)}">
  <td>{icon_tag}</td>
  <td><a href=".{escape(newest["file"]["name"])}"><strong>{escape(name)}</strong></a><br><small>{escape(package_id)}</small></td>
  <td>{escape(manifest["versionName"])}<br><small>{manifest["versionCode"]}</small></td>
  <td>{date(metadata.get("lastUpdated", newest["added"]))}</td>
  <td>{megabytes(newest["file"]["size"])}</td>
  <td>{escape(localized(metadata.get("summary")))}
    <details><summary>Details</summary>
      {f"<p>{escape(localized(metadata.get('description')))}</p>" if metadata.get("description") else ""}
      <p>{" · ".join(fact for fact in facts + links if fact)}</p>
      {f"<p>Permissions:</p><ul>{permissions}</ul>" if permissions else ""}
    </details>{f"<details><summary>{len(versions) - 1} older</summary><ul>{older}</ul></details>" if older else ""}</td>
</tr>""")

    repository_link = f"{address}?fingerprint={key}" if key else address
    key_block = (f"<p class=muted>Signing key (SHA-256): <code>{' '.join(key[i:i + 2] for i in range(0, len(key), 2))}</code></p>"
                 if key else "")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(localized(repository.get("name")) or "F-Droid repository")}</title>
<style>
  :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
  body {{ max-width: 72rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.4; }}
  header {{ display: flex; gap: 1.5rem; align-items: flex-start; }}
  header img {{ background: #fff; padding: .25rem; border-radius: 6px; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ text-align: left; vertical-align: top; padding: .5rem; border-bottom: 1px solid color-mix(in srgb, currentColor 20%, transparent); }}
  td:nth-child(-n+5) {{ white-space: nowrap; }}
  td img {{ border-radius: 10px; }}
  small, .muted {{ opacity: .6; }}
  details {{ margin-top: .25rem; }}
  summary {{ cursor: pointer; opacity: .7; }}
  code {{ background: color-mix(in srgb, currentColor 8%, transparent); padding: .1rem .3rem; border-radius: 4px; overflow-wrap: anywhere; }}
  input {{ width: 100%; padding: .5rem; margin: 1rem 0; font: inherit; box-sizing: border-box; }}
</style>
</head>
<body>
<header>
  <a href="index.png"><img src="index.png" alt="QR code of the repository address" width="140" height="140"></a>
  <div>
    <h1>{escape(localized(repository.get("name")))}</h1>
    <p>{escape(localized(repository.get("description")))}</p>
    <p>{len(apps)} apps · updated {date(repository["timestamp"])}. In F-Droid: Settings → Repositories → +, scan the
       QR code or <a href="https://fdroid.link/#{escape(repository_link)}">open this link</a>:</p>
    <p><code>{escape(repository_link)}</code></p>
    {key_block}
  </div>
</header>
<input type=search placeholder="Filter" aria-label="Filter apps">
<table>
<thead><tr><th></th><th>App</th><th>Version</th><th>Updated</th><th>Size</th><th>Summary</th></tr></thead>
<tbody>{"".join(rows)}
</tbody>
</table>
<script>
  document.querySelector("input").addEventListener("input", event => {{
    const term = event.target.value.toLowerCase();
    for (const row of document.querySelectorAll("tbody tr")) row.hidden = !row.textContent.toLowerCase().includes(term);
  }});
</script>
</body>
</html>
"""


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)

    repo = Path(sys.argv[1])
    index = json.loads((repo / "index-v2.json").read_text(encoding="utf-8"))
    page = render(index, fingerprint(repo))

    # Written next to its target and renamed: nginx never serves half a page, and the new file takes the
    # directory's SELinux label.
    temporary = repo / ".index.html.tmp"
    temporary.write_text(page, encoding="utf-8")
    temporary.chmod(0o644)
    os.replace(temporary, repo / "index.html")


if __name__ == "__main__":
    main()
