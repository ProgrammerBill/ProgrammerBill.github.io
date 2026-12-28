#!/usr/bin/env bash
# Build the site into _site with the same gem set GitHub Pages uses.
# With --fixtures, build into _site_fixtures using the tutorials in tests/fixtures.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
image="ruby:3.3"
src="$root"
out="$root/_site"

if [[ "${1:-}" == "--fixtures" ]]; then
  src="$(mktemp -d)"
  trap 'rm -rf "$src"' EXIT
  out="$root/_site_fixtures"
  tar -C "$root" --exclude=./.git --exclude=./_site --exclude=./_site_fixtures \
    --exclude=./.superpowers --exclude=./_tutorials -cf - . | tar -C "$src" -xf -
  cp -r "$root/tests/fixtures/tutorials" "$src/_tutorials"
  sed -i -E 's/^donate:.*/donate: [{name: 测试币, network: 测试网络, address: "0xTEST0000000000000000000000000000000000", qr: \/img\/icon_wechat.png}]/; /^donate:/,/^$/{/^  - /d}' "$src/_config.yml"
fi

mkdir -p "$out"

# Host networking lets the container reach a proxy bound to 127.0.0.1.
docker run --rm --network host \
  -e http_proxy -e https_proxy -e no_proxy \
  -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
  -e JEKYLL_ENV=production -e LANG=C.UTF-8 -e PAGES_REPO_NWO=ProgrammerBill/ProgrammerBill.github.io \
  -v "$src":/src:ro -v "$out":/out \
  -v billblog-gems:/usr/local/bundle \
  -w /tmp "$image" bash -euc '
    gem list -i github-pages -v 232 >/dev/null || gem install --no-document github-pages -v 232
    printf "source \"https://rubygems.org\"\ngem \"github-pages\", \"232\"\n" > /tmp/Gemfile
    BUNDLE_GEMFILE=/tmp/Gemfile bundle exec jekyll build --safe \
      --source /src --destination /out
    chown -R "$HOST_UID:$HOST_GID" /out
  '
