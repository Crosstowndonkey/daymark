#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
version="$(cat "$root/VERSION")"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { printf 'Invalid VERSION\n' >&2; exit 1; }
dist="$root/dist"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
name="daymark-$version"
archive="$name-linux.tar.gz"
stage="$work/$name"
install -d "$dist" "$stage/daymark" "$stage/packaging"
install -m 644 "$root"/daymark/*.py "$stage/daymark/"
install -m 644 "$root"/{VERSION,README.md,daymark.svg,io.daymark.Daymark.desktop} "$stage/"
install -m 755 "$root/install.sh" "$stage/"
install -m 755 "$root/packaging/daymark" "$stage/packaging/"
epoch="${SOURCE_DATE_EPOCH:-0}"
tar --sort=name --mtime="@$epoch" --owner=0 --group=0 --numeric-owner \
    -C "$work" -cf - "$name" | gzip -n > "$work/$archive"
checksum="$(sha256sum "$work/$archive")"
checksum="${checksum%% *}"
sed -e "s/@VERSION@/$version/g" -e "s/@SHA256@/$checksum/g" \
    "$root/packaging/PKGBUILD.in" > "$work/PKGBUILD"
(
    cd "$work"
    makepkg --clean --noconfirm
)
shopt -s nullglob
packages=("$work"/daymark-"$version"-1-any.pkg.tar.*)
if (( ${#packages[@]} != 1 )); then
    printf 'Expected one Arch package, found %s\n' "${#packages[@]}" >&2
    exit 1
fi
install -m 644 "$work/$archive" "${packages[0]}" "$dist/"
(
    cd "$dist"
    sha256sum "$archive" "${packages[0]##*/}" > "SHA256SUMS-$version"
)
printf 'Built Daymark %s in %s\n' "$version" "$dist"
