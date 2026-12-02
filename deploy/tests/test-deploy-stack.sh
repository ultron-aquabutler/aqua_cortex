#!/usr/bin/env bash
# ----------------------------------------------------------------------------
# test-deploy-stack.sh — positive and negative controls for deploy-stack.sh.
#
# The script under test is exercised with a STUBBED `docker` on PATH, so the
# suite never touches a real cluster and never pulls an image.
#
# Every case pins ONE direction. A guard that only proves it can fail is not
# a guard; it has to prove it can also pass.
#
#   case 1  NEGATIVE  internal-registry compose + no auth flag -> refuse (3)
#   case 2  NEGATIVE  ... and docker was NOT called
#   case 3  POSITIVE  --force-no-registry-auth -> allowed, flag absent
#   case 4  NEGATIVE  internal-registry compose + no deployer credential
#                     -> refuse (4)
#   case 5  NEGATIVE  ... and docker was NOT called
#   case 6  POSITIVE  credential present -> deploy proceeds (0)
#   case 7  POSITIVE  ... and --with-registry-auth WAS passed
#   case 8  POSITIVE  compose with NO internal-registry refs -> proceeds (0)
#   case 9  POSITIVE  ... and the flag is still passed
#   case 10 NEGATIVE  missing compose file -> usage error (2)
#
# Run: bash deploy/tests/test-deploy-stack.sh
# ----------------------------------------------------------------------------
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_SCRIPT="$(cd "${SCRIPT_DIR}/.." && pwd)/deploy-stack.sh"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

PASS=0
FAIL=0

ok()   { echo "  PASS  $1"; PASS=$((PASS + 1)); }
bad()  { echo "  FAIL  $1"; FAIL=$((FAIL + 1)); }

# --- stubs ------------------------------------------------------------------

# A docker stub that records its argv to $DOCKER_LOG and exits 0.
make_docker_stub() {
  mkdir -p "$WORK/bin"
  cat > "$WORK/bin/docker" <<'STUB'
#!/usr/bin/env bash
echo "$@" >> "$DOCKER_LOG"
exit 0
STUB
  chmod +x "$WORK/bin/docker"
}

# A docker config containing a credential for the internal registry.
make_good_config() {
  cat > "$WORK/config-good.json" <<'JSON'
{
  "auths": {
    "registry.loc.wallacearizona.us": {
      "auth": "dGVzdDp0ZXN0"
    }
  }
}
JSON
}

# A docker config with NO credential for the internal registry.
make_bad_config() {
  cat > "$WORK/config-bad.json" <<'JSON'
{
  "auths": {
    "someother.registry.example": {
      "auth": "dGVzdDp0ZXN0"
    }
  }
}
JSON
}

# Compose fixtures.
make_composes() {
  cat > "$WORK/with-registry.yml" <<'YML'
services:
  app:
    image: registry.loc.wallacearizona.us/some/app:1.0
YML
  cat > "$WORK/no-registry.yml" <<'YML'
services:
  app:
    image: nginx:1.25
YML
}

# Run the deploy script under test with the stubbed docker.
run_deploy() {
  DOCKER_LOG="$WORK/docker.log"
  : > "$DOCKER_LOG"
  export DOCKER_LOG
  PATH="$WORK/bin:$PATH" \
  DOCKER_CONFIG="$1" \
    bash "$DEPLOY_SCRIPT" "${@:2}" > "$WORK/out.txt" 2>&1
  echo $?
}

setup() {
  make_docker_stub
  make_good_config
  make_bad_config
  make_composes
}

# ---------------------------------------------------------------------------

setup

echo "==> case 1: internal-registry compose + no auth flag (must refuse)"
rc=$(run_deploy "$WORK/config-good.json" --compose "$WORK/with-registry.yml" --stack teststack --no-registry-auth)
if [[ "$rc" == "3" ]]; then
  ok "refuses to deploy an internal-registry compose without auth (exit 3)"
else
  bad "expected exit 3, got $rc"
  sed -n '1,20p' "$WORK/out.txt"
fi

echo "==> case 2: ... and docker must NOT have been called"
if [[ ! -s "$WORK/docker.log" ]]; then
  ok "docker was NOT called"
else
  bad "docker WAS called: $(cat "$WORK/docker.log")"
fi

echo "==> case 3: --force-no-registry-auth escape hatch (allowed, no flag)"
rc=$(run_deploy "$WORK/config-good.json" --compose "$WORK/with-registry.yml" --stack teststack --no-registry-auth --force-no-registry-auth)
if [[ "$rc" == "0" ]]; then
  ok "force escape hatch allows the deploy (exit 0)"
else
  bad "expected exit 0, got $rc"
  sed -n '1,20p' "$WORK/out.txt"
fi
if ! grep -q -- "--with-registry-auth" "$WORK/docker.log"; then
  ok "flag correctly absent"
else
  bad "flag was present: $(cat "$WORK/docker.log")"
fi

echo "==> case 4: internal-registry compose + NO deployer credential (must refuse)"
rc=$(run_deploy "$WORK/config-bad.json" --compose "$WORK/with-registry.yml" --stack teststack)
if [[ "$rc" == "4" ]]; then
  ok "refuses to deploy without a deployer credential (exit 4)"
else
  bad "expected exit 4, got $rc"
  sed -n '1,20p' "$WORK/out.txt"
fi

echo "==> case 5: ... and docker must NOT have been called"
if [[ ! -s "$WORK/docker.log" ]]; then
  ok "docker was NOT called"
else
  bad "docker WAS called: $(cat "$WORK/docker.log")"
fi

echo "==> case 6: credential present (must deploy WITH the flag)"
rc=$(run_deploy "$WORK/config-good.json" --compose "$WORK/with-registry.yml" --stack teststack)
if [[ "$rc" == "0" ]]; then
  ok "deploy proceeds (exit 0)"
else
  bad "expected exit 0, got $rc"
  sed -n '1,20p' "$WORK/out.txt"
fi

echo "==> case 7: ... and --with-registry-auth MUST have been passed"
if grep -q -- "--with-registry-auth" "$WORK/docker.log"; then
  ok "--with-registry-auth was passed"
else
  bad "flag was missing: $(cat "$WORK/docker.log")"
fi

echo "==> case 8: compose with NO internal-registry refs (must still deploy)"
rc=$(run_deploy "$WORK/config-bad.json" --compose "$WORK/no-registry.yml" --stack otherstack)
if [[ "$rc" == "0" ]]; then
  ok "deploy proceeds without needing a credential (exit 0)"
else
  bad "expected exit 0, got $rc"
  sed -n '1,20p' "$WORK/out.txt"
fi

echo "==> case 9: ... and the flag is still passed"
if grep -q -- "--with-registry-auth" "$WORK/docker.log"; then
  ok "--with-registry-auth was passed"
else
  bad "flag was missing: $(cat "$WORK/docker.log")"
fi

echo "==> case 10: missing compose file"
rc=$(run_deploy "$WORK/config-good.json" --compose "$WORK/does-not-exist.yml" --stack teststack)
if [[ "$rc" == "2" ]]; then
  ok "usage error for a missing compose file (exit 2)"
else
  bad "expected exit 2, got $rc"
fi

echo "==> case 11: --context is passed through to docker"
rc=$(run_deploy "$WORK/config-good.json" --compose "$WORK/with-registry.yml" --stack teststack --context home-swarm-manager)
if [[ "$rc" == "0" ]] && grep -q -- "--context home-swarm-manager" "$WORK/docker.log"; then
  ok "--context was passed through"
else
  bad "expected --context passthrough, got exit $rc / $(cat "$WORK/docker.log")"
fi

echo "======================================"
echo "passed: $PASS   failed: $FAIL"
[[ "$FAIL" -eq 0 ]] || exit 1
exit 0
