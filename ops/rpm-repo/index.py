#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes index.html into an RPM repository: one row per package, its newest release first, older ones folded.

publish.sh runs it after createrepo_c, so the page is as current as the metadata dnf sees. Reads the packages'
headers with `rpm -qp` (a few milliseconds for a hundred packages), needs nothing but python3 and rpm.

    python3 index.py <repo>       # <repo> holds packages/*.rpm and, if there is one, <name>.repo
"""

import html
import json
import os
import subprocess
import sys
import time
from pathlib import Path

FIELDS = ["name", "version", "release", "arch", "summary", "description", "url", "license", "buildtime"]


def read_packages(repo: Path) -> dict[str, list[dict]]:
    files = sorted((repo / "packages").glob("*.rpm"))
    if not files:
        return {}

    # :json escapes every value, so a tab or a newline inside a description cannot split a field or a row.
    query = "\t".join(f"%{{{field.upper()}:json}}" for field in FIELDS) + "\n"
    output = subprocess.run(["rpm", "-qp", "--qf", query, *map(str, files)],
                            check=True, capture_output=True, text=True).stdout
    packages: dict[str, list[dict]] = {}
    for file, line in zip(files, output.splitlines(), strict=True):
        # A tag the package does not carry comes out as (none), not as JSON.
        values = [None if value == "(none)" else json.loads(value) for value in line.split("\t")]
        package = dict(zip(FIELDS, values, strict=True))
        package["file"] = file.name
        package["bytes"] = file.stat().st_size
        packages.setdefault(package["name"], []).append(package)

    for releases in packages.values():
        # The release is a build timestamp, so build time orders them as dnf does.
        releases.sort(key=lambda package: package["buildtime"], reverse=True)
    return dict(sorted(packages.items()))


def megabytes(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB"


def date(timestamp: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(timestamp))


def render(packages: dict[str, list[dict]], repo_file: str | None) -> str:
    escape = html.escape
    rows = []
    for name, releases in packages.items():
        newest = releases[0]
        homepage = newest["url"] or ""
        # Only a web address becomes a link: a javascript: URL in a spec would otherwise run on this page.
        link = f'<a href="{escape(homepage)}">{escape(homepage)}</a>' if homepage.startswith(("https://", "http://")) else ""
        older = "".join(
            f'<li><a href="packages/{escape(package["file"])}">{escape(package["version"])}-{escape(package["release"])}</a>'
            f' · {date(package["buildtime"])} · {megabytes(package["bytes"])}</li>'
            for package in releases[1:])
        older_block = (f"<details><summary>{len(releases) - 1} older release{'s' if len(releases) > 2 else ''}</summary>"
                       f"<ul>{older}</ul></details>") if older else ""
        rows.append(f"""
<tr id="{escape(name)}">
  <td><a href="packages/{escape(newest["file"])}"><strong>{escape(name)}</strong></a></td>
  <td>{escape(newest["version"])}<small>-{escape(newest["release"])}</small></td>
  <td>{date(newest["buildtime"])}</td>
  <td>{megabytes(newest["bytes"])}</td>
  <td>{escape(newest["summary"] or "")}
    <details><summary>Details</summary>
      <p>{escape(newest["description"] or "")}</p>
      <p>{escape(newest["license"] or "")} · {escape(newest["arch"])} {link}</p>
      <code>sudo dnf install {escape(name)}</code>
    </details>{older_block}</td>
</tr>""")

    setup = (f"<pre>sudo curl -o /etc/yum.repos.d/{escape(repo_file)} "
             f"<span class=origin></span>/{escape(repo_file)}\nsudo dnf install &lt;package&gt;</pre>") if repo_file else ""
    count = sum(len(releases) for releases in packages.values())
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Packages</title>
<style>
  :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
  body {{ max-width: 72rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.4; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ text-align: left; vertical-align: top; padding: .5rem; border-bottom: 1px solid color-mix(in srgb, currentColor 20%, transparent); }}
  td:nth-child(-n+4) {{ white-space: nowrap; }}
  small, .muted {{ opacity: .6; }}
  details {{ margin-top: .25rem; }}
  summary {{ cursor: pointer; opacity: .7; }}
  pre, code {{ background: color-mix(in srgb, currentColor 8%, transparent); padding: .1rem .3rem; border-radius: 4px; }}
  pre {{ padding: .75rem; overflow-x: auto; }}
  input {{ width: 100%; padding: .5rem; margin: 1rem 0; font: inherit; box-sizing: border-box; }}
</style>
</head>
<body>
<h1>Packages</h1>
<p class=muted>{len(packages)} packages, {count} releases · updated {date(int(time.time()))}</p>
{setup}
<input type=search placeholder="Filter" aria-label="Filter packages" autofocus>
<table>
<thead><tr><th>Package</th><th>Version</th><th>Built</th><th>Size</th><th>Summary</th></tr></thead>
<tbody>{"".join(rows)}
</tbody>
</table>
<script>
  for (const origin of document.querySelectorAll(".origin")) origin.textContent = location.origin;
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
    repo_file = next((file.name for file in sorted(repo.glob("*.repo"))), None)
    page = render(read_packages(repo), repo_file)

    # Written next to its target and renamed: nginx never serves half a page, and the new file takes the
    # directory's SELinux label (a file moved in from elsewhere would keep its own and answer 403).
    temporary = repo / ".index.html.tmp"
    temporary.write_text(page, encoding="utf-8")
    temporary.chmod(0o644)
    os.replace(temporary, repo / "index.html")


if __name__ == "__main__":
    main()
