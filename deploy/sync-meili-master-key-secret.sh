#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# sync-meili-master-key-secret.sh
#
# Materialise the canonical, stable-name Swarm secret `meili_master_key` for
# the hermes_memory_cortex stack from the Infisical `shared` project.
#
# WHY THIS EXISTS
#
#   The hermes_memory_cortex indexer used to mount the Swarm secret
#   `docker-tools-meili-master-key_06dc4e6d`. That name is minted by
#   Doco-CD and encodes sha256(value)[:8] of the credential, so the CONSUMER
#   was coupled to the VALUE of the key: rotating the Meili master key
#   mints a different secret name and the indexer's compose would have to be
#   edited to chase it.
#
#   This script owns the stable alternative. `meili_master_key` is a plain
#   name; the VALUE inside it comes from the Infisical `shared` project via
#   the dedicated shared identity (/etc/agent-vault/infisical-shared.env).
#   A rotation then changes the bytes inside one stable name.
#
#   Swarm secrets are IMMUTABLE, so "changing the bytes inside the name"
#   means: create a new secret object, repoint the consumers, delete the old
#   object. This script does that dance and leaves the cluster in the
#   canonical state.
#
# SECRET HANDLING CONTRACT
#
#   The credential value NEVER appears in argv and NEVER appears in the
#   environment of any process. It is fetched into a 0600 temp file, and
#   handed to `docker secret create` over stdin. Only names, byte lengths and
#   sha256 digests are ever printed.
#
# USAGE
#
#   sync-meili-master-key-secret.sh --status
#       Report what the shared project holds and what the cluster holds.
#       Read-only. Never prints the value.
#
#   sync-meili-master-key-secret.sh --apply [--ssh-host HOST] [--consumer SERVICE]
#       Fetch, materialise, repoint, converge, verify.
#
#       --ssh-host HOST   run the `docker` calls over SSH to HOST (use this
#                         when the shared identity lives on a different host
#                         than the swarm manager).
#       --consumer NAME   swarm service to repoint. Repeatable.
#                         Default: hermes_memory_cortex_indexer
#
# EXIT CODES
#   0  success / no-op
#   2  usage error
#   3  vault unreachable or credential missing
#   4  swarm operation failed
#   5  verification failed (consumer did not converge on the new secret)
# ---------------------------------------------------------------------------
set -euo pipefail

SHARED_ENV_FILE="${SHARED_ENV_FILE:-/etc/agent-vault/infisical-shared.env}"
SECRET_NAME="${SECRET_NAME:-meili_master_key}"
CANONICAL_SECRET_ID_FILE="${CANONICAL_SECRET_ID_FILE:-${HOME}/.local/state/ultron-secrets/meili_master_key.secretid}"
PROBE_IMAGE="${PROBE_IMAGE:-alpine:3}"
PROBE_NODE="${PROBE_NODE:-ironman}"

MODE=""
SSH_HOST=""
CONSUMERS=()

usage() { sed -n '2,80p' "$0"; exit 2; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --status)   MODE="status"; shift ;;
    --apply)    MODE="apply"; shift ;;
    --ssh-host) SSH_HOST="${2:-}"; shift 2 ;;
    --consumer) CONSUMERS+=("${2:-}"); shift 2 ;;
    -h|--help)  usage ;;
    *) echo "ERROR: unknown argument: $1" >&2; usage ;;
  esac
done

[[ -n "$MODE" ]] || usage
if [[ ${#CONSUMERS[@]} -eq 0 ]]; then
  CONSUMERS=("hermes_memory_cortex_indexer")
fi

# --- docker invocation ----------------------------------------------------
# Either local, or over SSH to the swarm manager. The credential is streamed
# over stdin in both cases and never appears in argv.
if [[ -n "$SSH_HOST" ]]; then
  # ssh joins argv with spaces and the REMOTE shell re-parses it, so every
  # argument is shell-quoted here or a quoted Go template / sh -c payload
  # would be mangled on the far side.
  d() {
    local cmd="docker" arg
    for arg in "$@"; do cmd+=" $(printf '%q' "$arg")"; done
    ssh -o BatchMode=yes -o ConnectTimeout=10 "ultron@${SSH_HOST}" "$cmd"
  }
  d_in() {
    local cmd="docker" arg
    for arg in "$@"; do cmd+=" $(printf '%q' "$arg")"; done
    ssh -o BatchMode=yes -o ConnectTimeout=10 "ultron@${SSH_HOST}" "$cmd"
  }
else
  d() { docker "$@"; }
  d_in() { docker "$@"; }
fi

# --- vault fetch ----------------------------------------------------------
# Reads MEILI_MASTER_KEY from the Infisical `shared` project and writes it to
# a 0600 file. Prints the sha256 and byte length; never the value.
fetch_from_vault() {
  local out="$1"
  python3 - "$SHARED_ENV_FILE" "$out" <<'PYEOF'
import hashlib, json, os, sys, urllib.request

env_path, out_path = sys.argv[1], sys.argv[2]

vals = {}
try:
    with open(env_path) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            vals[k] = v.strip().strip('"').strip("'")
except OSError as exc:
    sys.stderr.write("vault: cannot read %s: %s\n" % (env_path, exc))
    sys.exit(3)

base = vals.get('INFISICAL_SHARED_URL', '').rstrip('/')
pid = vals.get('INFISICAL_SHARED_PROJECT_ID', '')
env = vals.get('INFISICAL_SHARED_ENV', 'prod')
cid = vals.get('INFISICAL_SHARED_CLIENT_ID', '')
csec = vals.get('INFISICAL_SHARED_CLIENT_SECRET', '')
if not (base and pid and cid and csec):
    sys.stderr.write("vault: shared identity is incomplete\n")
    sys.exit(3)

try:
    req = urllib.request.Request(
        base + '/api/v1/auth/universal-auth/login',
        data=json.dumps({'clientId': cid, 'clientSecret': csec}).encode(),
        headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=10) as resp:
        token = json.loads(resp.read()).get('accessToken', '') or ''
except Exception as exc:
    sys.stderr.write("vault: auth failed: %s\n" % exc)
    sys.exit(3)
if not token:
    sys.stderr.write("vault: auth returned no token\n")
    sys.exit(3)

url = (base + '/api/v3/secrets/raw/MEILI_MASTER_KEY?workspaceId=' + pid
       + '&environment=' + env + '&secretPath=/')
try:
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read())
except Exception as exc:
    sys.stderr.write("vault: read failed: %s\n" % exc)
    sys.exit(3)

value = ''
# The single-secret endpoint returns {"secret": {...}}; the list endpoint
# returns {"secrets": [...]}. Accept either so the script keeps working if
# the endpoint shape changes.
sec = data.get('secret')
if isinstance(sec, dict):
    value = sec.get('secretValue', '') or ''
else:
    items = data.get('secrets') or []
    if items and isinstance(items[0], dict):
        value = items[0].get('secretValue', '') or ''
if not value:
    sys.stderr.write("vault: MEILI_MASTER_KEY is empty or absent\n")
    sys.exit(3)
if '\n' in value:
    sys.stderr.write("vault: MEILI_MASTER_KEY contains a newline\n")
    sys.exit(3)
if not (16 <= len(value) <= 256):
    sys.stderr.write("vault: MEILI_MASTER_KEY length %d out of range\n" % len(value))
    sys.exit(3)

fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, 'w') as fh:
    fh.write(value)
os.chmod(out_path, 0o600)
sys.stdout.write("%s %d\n" % (hashlib.sha256(value.encode()).hexdigest(), len(value)))
PYEOF
}

# --- swarm helpers --------------------------------------------------------
secret_exists() {
  d secret inspect "$1" >/dev/null 2>&1
}

secret_id_of() {
  d secret inspect "$1" --format '{{.ID}}' 2>/dev/null
}

# Read the sha256 + length of a secret's value WITHOUT exposing it: mount it
# read-only into a throwaway single-shot service and hash it there.
probe_secret_digest() {
  local name="$1"
  local svc="ultron-secretprobe-$$"
  d service rm "$svc" >/dev/null 2>&1 || true
  # --detach: the create must not block on convergence. A probe task that
  # exits 0 with restart-condition none never converges (0 running of 1
  # desired), so a waiting create hangs forever. The default restart policy
  # is used so the task actually runs, and --detach returns immediately.
  d service create --detach --name "$svc" --replicas 1 \
      --constraint "node.labels.hostname == ${PROBE_NODE}" \
      --secret "source=${name},target=probe_secret,mode=0444,uid=0,gid=0" \
      "$PROBE_IMAGE" sh -c \
      'd=$(sha256sum /run/secrets/probe_secret | cut -d" " -f1); l=$(wc -c < /run/secrets/probe_secret); echo "$d $l"' \
      >/dev/null 2>&1 || { d service rm "$svc" >/dev/null 2>&1 || true; return 1; }
  local out="" i=0
  while [[ $i -lt 30 ]]; do
    out="$(d service logs "$svc" 2>/dev/null | grep -oE '[0-9a-f]{64} [0-9]+' | tail -1)"
    [[ -n "$out" ]] && break
    sleep 2; i=$((i+1))
  done
  d service rm "$svc" >/dev/null 2>&1 || true
  [[ -n "$out" ]] || return 1
  printf '%s\n' "$out"
}

# Repoint one consumer onto a secret object, keeping the mount target name
# and the live uid/gid/mode. Swarm has no secret rename, so this is always a
# remove+add inside a single service update.
repoint_consumer() {
  local svc="$1" new_name="$2"
  local spec
  spec="$(d service inspect "$svc" --format '{{json .Spec.TaskTemplate.ContainerSpec.Secrets}}')"
  local mode uid gid target
  mode="$(printf '%s' "$spec" | python3 -c 'import json,sys; s=json.load(sys.stdin)[0]; print(s["File"].get("Mode", 292))')"
  uid="$(printf '%s' "$spec"  | python3 -c 'import json,sys; s=json.load(sys.stdin)[0]; print(s["File"].get("UID","0"))')"
  gid="$(printf '%s' "$spec"  | python3 -c 'import json,sys; s=json.load(sys.stdin)[0]; print(s["File"].get("GID","0"))')"
  target="$(printf '%s' "$spec" | python3 -c 'import json,sys; s=json.load(sys.stdin)[0]; print(s["File"].get("Name","meili_master_key"))')"
  local old_name
  old_name="$(printf '%s' "$spec" | python3 -c 'import json,sys; s=json.load(sys.stdin)[0]; print(s.get("SecretName",""))')"
  [[ "$old_name" == "$new_name" ]] && { echo "  $svc: already on $new_name"; return 0; }
  echo "  $svc: $old_name -> $new_name (target=$target mode=$mode uid=$uid gid=$gid)"
  d service update --detach --secret-rm "$old_name" \
      --secret-add "source=${new_name},target=${target},mode=${mode},uid=${uid},gid=${gid}" \
      "$svc" >/dev/null
}

# Wait until a consumer's SPEC names the expected secret. The spec is
# authoritative; task convergence is not (the indexer is a cron job whose
# task runs to completion and exits).
wait_for_secret() {
  local svc="$1" want="$2" limit="${3:-90}" i=0 got=""
  while [[ $i -lt $limit ]]; do
    got="$(d service inspect "$svc" --format '{{range .Spec.TaskTemplate.ContainerSpec.Secrets}}{{.SecretName}}{{end}}' 2>/dev/null)"
    [[ "$got" == "$want" ]] && { echo "  $svc spec -> $got (${i}s)"; return 0; }
    sleep 1; i=$((i+1))
  done
  echo "  TIMEOUT: $svc spec shows '$got', expected '$want'" >&2
  return 1
}

# --- status ---------------------------------------------------------------
if [[ "$MODE" == "status" ]]; then
  TMPV="$(mktemp -t meili-probe.XXXXXX)"; chmod 600 "$TMPV"; trap 'rm -f "$TMPV"' EXIT
  echo "== shared Infisical project =="
  if read -r vhash vlen < <(fetch_from_vault "$TMPV"); then
    echo "  MEILI_MASTER_KEY  sha256=${vhash}  len=${vlen}"
  else
    echo "  UNAVAILABLE (vault unreachable or credential missing)"
    exit 3
  fi
  echo "== swarm secrets =="
  for n in "$SECRET_NAME" "docker-tools-meili-master-key_06dc4e6d"; do
    if secret_exists "$n"; then
      echo "  $n  id=$(secret_id_of "$n")"
    else
      echo "  $n  ABSENT"
    fi
  done
  echo "== consumers =="
  for c in "${CONSUMERS[@]}"; do
    if d service inspect "$c" >/dev/null 2>&1; then
      d service inspect "$c" --format \
        '  {{.Spec.Name}}  secret={{range .Spec.TaskTemplate.ContainerSpec.Secrets}}{{.SecretName}} id={{.SecretID}} target={{.File.Name}} mode={{.File.Mode}} uid={{.File.UID}} gid={{.File.GID}}{{end}}'
    else
      echo "  $c  ABSENT"
    fi
  done
  exit 0
fi

# --- apply ----------------------------------------------------------------
echo "== fetch =="
TMPV="$(mktemp -t meili-secret.XXXXXX)"; chmod 600 "$TMPV"; trap 'rm -f "$TMPV"' EXIT
if ! read -r WANT_HASH WANT_LEN < <(fetch_from_vault "$TMPV"); then
  echo "vault fetch failed" >&2; exit 3
fi
echo "  shared MEILI_MASTER_KEY  sha256=${WANT_HASH}  len=${WANT_LEN}"

echo "== current state =="
CUR_HASH=""; CUR_LEN="0"
if secret_exists "$SECRET_NAME"; then
  if probe_secret_digest "$SECRET_NAME" >/tmp/probe.$$ 2>/dev/null; then
    read -r CUR_HASH CUR_LEN < /tmp/probe.$$
    rm -f /tmp/probe.$$
  else
    rm -f /tmp/probe.$$
    echo "  could not probe the live value of $SECRET_NAME" >&2
    exit 4
  fi
  echo "  swarm ${SECRET_NAME}  sha256=${CUR_HASH}  len=${CUR_LEN}"
  if [[ "$CUR_HASH" == "$WANT_HASH" ]]; then
    echo "  -> already correct; nothing to do"
    exit 0
  fi
else
  echo "  swarm ${SECRET_NAME}  ABSENT"
fi

echo "== materialise =="
CANDIDATE="${SECRET_NAME}.candidate.$$"
# Value goes over stdin; it is never an argument and never an env var.
d_in secret create "$CANDIDATE" - < "$TMPV" >/dev/null
CANDIDATE_ID="$(secret_id_of "$CANDIDATE")"
echo "  created ${CANDIDATE}  id=${CANDIDATE_ID}"

echo "== repoint consumers =="
for c in "${CONSUMERS[@]}"; do
  repoint_consumer "$c" "$CANDIDATE"
done

echo "== converge =="
for c in "${CONSUMERS[@]}"; do
  d service update --detach --force "$c" >/dev/null 2>&1 || true
done
wait_for_secret "${CONSUMERS[0]}" "$CANDIDATE" 90 || exit 5

echo "== verify candidate =="
for c in "${CONSUMERS[@]}"; do
  got="$(d service inspect "$c" --format '{{range .Spec.TaskTemplate.ContainerSpec.Secrets}}{{.SecretName}}{{end}}')"
  [[ "$got" == "$CANDIDATE" ]] || { echo "  $c did not converge on $CANDIDATE (got $got)" >&2; exit 5; }
  echo "  $c -> ${got}"
done

if secret_exists "$SECRET_NAME"; then
  echo "== retire old object =="
  d secret rm "$SECRET_NAME" >/dev/null
  echo "  removed old ${SECRET_NAME}"
fi

echo "== publish canonical name =="
d_in secret create "$SECRET_NAME" - < "$TMPV" >/dev/null
CANON_ID="$(secret_id_of "$SECRET_NAME")"
echo "  created ${SECRET_NAME}  id=${CANON_ID}"
mkdir -p "$(dirname "$CANONICAL_SECRET_ID_FILE")" 2>/dev/null || true
printf '%s\n' "$CANON_ID" > "$CANONICAL_SECRET_ID_FILE" 2>/dev/null \
  || echo "  (note: could not record the secret id in $CANONICAL_SECRET_ID_FILE)"

echo "== repoint to canonical =="
for c in "${CONSUMERS[@]}"; do
  repoint_consumer "$c" "$SECRET_NAME"
done
for c in "${CONSUMERS[@]}"; do
  d service update --detach --force "$c" >/dev/null 2>&1 || true
done
wait_for_secret "${CONSUMERS[0]}" "$SECRET_NAME" 90 || exit 5

echo "== verify canonical =="
for c in "${CONSUMERS[@]}"; do
  got="$(d service inspect "$c" --format '{{range .Spec.TaskTemplate.ContainerSpec.Secrets}}{{.SecretName}}{{end}}')"
  gotid="$(d service inspect "$c" --format '{{range .Spec.TaskTemplate.ContainerSpec.Secrets}}{{.SecretID}}{{end}}')"
  [[ "$got" == "$SECRET_NAME" && "$gotid" == "$CANON_ID" ]] \
    || { echo "  $c did not converge on ${SECRET_NAME} (got $got/$gotid)" >&2; exit 5; }
  echo "  $c -> ${got}  id=${gotid}"
done

echo "== cleanup =="
d secret rm "$CANDIDATE" >/dev/null 2>&1 || true
echo "  removed ${CANDIDATE}"
echo "OK: ${SECRET_NAME} (id=${CANON_ID}) sha256=${WANT_HASH} len=${WANT_LEN}"
