#!/usr/bin/env bash
# Topic: one-time Linux container agy -p OAuth login (zero GEMINI_API_KEY, zero host state bleed)
#
# Run ONCE on Mac (192.168.1.3):
#   bash ~/Desktop/Projects/watchman-benchmarks/scripts/agy_container_login.sh
#
# What this does:
# 1. Caches Linux `agy` (`aarch64` and `x86_64`) into `/Users/ravikash/Desktop/Projects/linux-builds/out/`
#    so every Harbor trial installs `agy` instantly from local disk.
# 2. Starts a clean `debian:bookworm-slim` container with an isolated HOME mapped to
#    `/Users/ravikash/Desktop/Projects/linux-builds/agy-oauth` and runs `agy login --no-browser`.
# 3. Verifies `agy -p` runs headless inside a fresh container with ONLY those OAuth files (no GEMINI_API_KEY).
set -euo pipefail
export PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin

BUILD_ROOT=/Users/ravikash/Desktop/Projects/linux-builds
OUT_DIR="$BUILD_ROOT/out"
AUTH_DIR="$BUILD_ROOT/agy-oauth"
mkdir -p "$OUT_DIR" "$AUTH_DIR"
chmod 700 "$AUTH_DIR"

echo "==> 1/3 Caching Linux agy binaries (arm64 + amd64) into $OUT_DIR ..."
if [ ! -x "$OUT_DIR/agy-linux-aarch64" ]; then
  docker run --rm --platform linux/arm64 -v "$OUT_DIR:/out" debian:bookworm-slim \
    bash -c 'apt-get update -qq && apt-get install -y -qq --no-install-recommends curl ca-certificates >/dev/null && curl -fsSL https://antigravity.google/cli/install.sh | bash && cp "$HOME/.local/bin/agy" /out/agy-linux-aarch64 && chmod 755 /out/agy-linux-aarch64 && /out/agy-linux-aarch64 --version'
fi
if [ ! -x "$OUT_DIR/agy-linux-x86_64" ]; then
  docker run --rm --platform linux/amd64 -v "$OUT_DIR:/out" debian:bookworm-slim \
    bash -c 'apt-get update -qq && apt-get install -y -qq --no-install-recommends curl ca-certificates >/dev/null && curl -fsSL https://antigravity.google/cli/install.sh | bash && cp "$HOME/.local/bin/agy" /out/agy-linux-x86_64 && chmod 755 /out/agy-linux-x86_64 && /out/agy-linux-x86_64 --version'
fi

echo "==> 2/3 Signing in once with Linux agy OAuth (isolated auth dir: $AUTH_DIR)..."
echo "    Open the URL below in your browser and paste the code back here:"
docker run --rm -it --platform linux/arm64 \
  -e HOME=/agy-auth \
  -v "$OUT_DIR/agy-linux-aarch64:/usr/local/bin/agy:ro" \
  -v "$AUTH_DIR:/agy-auth" \
  debian:bookworm-slim \
  bash -c 'apt-get update -qq && apt-get install -y -qq --no-install-recommends ca-certificates >/dev/null && /usr/local/bin/agy login --no-browser && /usr/local/bin/agy login --status'

echo "==> 3/3 Verifying headless agy -p works inside a fresh container with ZERO GEMINI_API_KEY ..."
docker run --rm --platform linux/arm64 \
  -e HOME=/agy-auth \
  -v "$OUT_DIR/agy-linux-aarch64:/usr/local/bin/agy:ro" \
  -v "$AUTH_DIR:/agy-auth:ro" \
  debian:bookworm-slim \
  bash -c 'apt-get update -qq && apt-get install -y -qq --no-install-recommends ca-certificates >/dev/null && mkdir -p /tmp/test_home && cp -a /agy-auth/. /tmp/test_home/ && HOME=/tmp/test_home /usr/local/bin/agy --dangerously-skip-permissions --output-format text --model gemini-4-hydrogen -p "Reply with exactly: OK" </dev/null'

echo ""
echo "DONE! Linux agy -p OAuth is ready at $AUTH_DIR (zero GEMINI_API_KEY needed)."
