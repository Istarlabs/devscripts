#!/bin/bash
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The server half of `rpm.py publish`: signs the packages rpm.py copied into incoming/, moves them into
# repo/packages/ and rebuilds the repository's metadata, so the private key never leaves the server.
#
# Copy it next to incoming/ and repo/ on the server (<path>/publish.sh for `repository = "host:<path>"`).
# Needs rpm-sign and createrepo_c there, and a signing key (see the wiki page "RPM packages").
#
#     RPM_SIGNING_KEY   the key's name or fingerprint (default "RPM Signing")
#     RPM_GNUPGHOME     the GnuPG home that holds it (default ~/.gnupg)
#
# Both can also be set in publish.env next to this script, which rpm.py's ssh call cannot pass.
#
# index.py, copied next to it as well, then writes repo/index.html: the packages as a web page.
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")
[[ -f $here/publish.env ]] && source "$here/publish.env"
gpg_home=${RPM_GNUPGHOME:-$HOME/.gnupg}
key_name=${RPM_SIGNING_KEY:-RPM Signing}

fingerprint=$(gpg --homedir "$gpg_home" --batch --with-colons --list-secret-keys "$key_name" | awk -F: '$1 == "fpr" { print $10; exit }')
if [[ -z $fingerprint ]]; then
    echo "refused: no secret key \"$key_name\" in $gpg_home" >&2
    exit 1
fi

shopt -s nullglob
packages=("$here"/incoming/*.rpm)
if (( ${#packages[@]} == 0 )); then
    echo "nothing in $here/incoming"
    exit 0
fi

mkdir -p "$here/repo/packages"

for package in "${packages[@]}"; do
    # rpmsign complains that it cannot set GPG_TTY when it runs without a terminal (over ssh); that is all it says.
    rpmsign --define "_gpg_path $gpg_home" --define "_openpgp_sign_id $fingerprint" --addsign "$package" \
        > /dev/null 2> >(grep -v "Could not set GPG_TTY" >&2)
    # An unsigned package would be refused by every client (gpgcheck=1); better to stop here than publish it.
    signature=$(rpm -qp --queryformat '%{SIGPGP:pgpsig}%{RSAHEADER:pgpsig}' "$package" 2>/dev/null)
    if [[ -z $signature || $signature == *"(none)(none)"* ]]; then
        echo "refused: $(basename "$package") carries no signature after rpmsign" >&2
        exit 1
    fi
    # Under SELinux a web server in a container may only read files with the repository's label (podman's :Z);
    # mv keeps incoming/'s label and install sets the policy default, both answer 403. So: copy, then take the
    # label of the directory.
    target="$here/repo/packages/$(basename "$package")"
    cp "$package" "$target"
    chmod 0644 "$target"
    if command -v selinuxenabled > /dev/null && selinuxenabled; then
        chcon --reference="$here/repo/packages" "$target"
    fi
    rm "$package"
    echo "published $(basename "$package")"
done

createrepo_c --update --quiet "$here/repo"
# The package page (index.html); index.py comes from ops/rpm-repo of the devscripts checkout, copied next to this.
if [[ -f $here/index.py ]]; then
    python3 "$here/index.py" "$here/repo"
fi
