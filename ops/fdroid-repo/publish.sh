#!/bin/bash
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The server half of `fdroid.py publish`: moves the APKs fdroid.py copied into incoming/ into repo/ and runs
# `fdroid update` in the fdroidserver container, which writes the index and signs it with the repository key,
# so the private key never leaves the server.
#
# Copy it next to incoming/, repo/ and config.yml on the server (<path>/publish.sh for
# `repository = "host:<path>"`). Needs podman there, and a key directory with
#
#     keystore.p12   the repository key (keytool, alias as `repo_keyalias` in config.yml)
#     fdroid.env     FDROID_KEY_STORE_PASS=... and FDROID_KEY_PASS=..., which config.yml names as {env: ...}
#
#     FDROID_KEYS    the key directory (default ~/.config/fdroid-repo)
#     FDROID_IMAGE   the fdroidserver image (default the F-Droid project's executable image)
#
# Both can also be set in publish.env next to this script, which fdroid.py's ssh call cannot pass.
#
# index.py, copied next to it as well, then replaces fdroid's repo/index.html with a page listing the apps.
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")
[[ -f $here/publish.env ]] && source "$here/publish.env"
keys=${FDROID_KEYS:-$HOME/.config/fdroid-repo}
image=${FDROID_IMAGE:-registry.gitlab.com/fdroid/docker-executable-fdroidserver:master}

for required in "$keys/keystore.p12" "$keys/fdroid.env" "$here/config.yml"; do
    if [[ ! -f $required ]]; then
        echo "refused: $required is missing" >&2
        exit 1
    fi
done

mkdir -p "$here/incoming" "$here/repo"

shopt -s nullglob
for apk in "$here"/incoming/*.apk; do
    cp "$apk" "$here/repo/"
    rm "$apk"
    echo "added $(basename "$apk")"
done

# label=disable instead of :z, which would relabel the key's folder on the host for good. What this container
# and the cp above write into repo/ takes the directory's label, the shared one the web server's container
# gave it with its own :z, so nginx can read it.
podman run --rm --security-opt label=disable \
    --volume "$here:/repo" \
    --volume "$keys/keystore.p12:/keys/keystore.p12:ro" \
    --env-file "$keys/fdroid.env" \
    "$image" update --create-metadata --use-date-from-apk

# The app page, over the one fdroid wrote; before the chcon below, which then covers it as well.
if [[ -f $here/index.py ]]; then
    python3 "$here/index.py" "$here/repo"
fi

# fdroid signs entry.jar in the container's own /tmp and moves it over; across file systems Python copies the
# extended attributes too, so the file arrives with that container's SELinux categories and nginx answers 403.
if command -v selinuxenabled > /dev/null && selinuxenabled; then
    chcon -R --reference="$here/repo" "$here/repo"
fi
