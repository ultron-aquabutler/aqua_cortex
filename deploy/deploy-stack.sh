#!/usr/bin/env bash
# ----------------------------------------------------------------------------
# deploy-stack.sh — the ONLY sanctioned way to deploy the aqua_cortex stack.
#
# WHY THIS EXISTS
#
#   The Swarm agent's registry credential comes EXCLUSIVELY from the task spec
#   (ContainerSpec.PullOptions.RegistryAuth). It is NOT read from any
#   node-side file — the agent never looks at /root/.docker/config.json, and
#   there is no daemon-level credential store in this path.
#
#   `docker stack deploy` has a flag for this, and its DEFAULT IS FALSE:
#
#       --with-registry-auth   Send registry authentication details to
#                              Swarm agents
#
#   That flag has NO compose-file equivalent. Compose YAML cannot express it.
#   So a plain `docker stack deploy -c foo.yml <stack>` of an otherwise
#   perfectly correct compose file re-creates the services with NO agent
#   credential. Every task that then needs to pull the image performs an
#   ANONYMOUS pull, the registry answers 401, and the task is Rejected with
#   "pull access denied ... may require authorization: authorization ***
#   no basic auth credentials".
#
#   The service then only starts on nodes that happen to have the blob cached.
#   It wedges on: node replacement, image prune, reboot onto a fresh disk, or
#   a --force re-drive onto any node without the blob.
#
#   aqua_cortex pins its image by DIGEST
#   (registry.loc.wallacearizona.us/aqua_cortex_indexer@sha256:...), so the
#   blob is always required — the agent can never satisfy it from a local
#   build. That makes the flag mandatory here, not optional.
#
#   THIS IS THE REGRESSION THAT KEEPS COMING BACK. See:
#     - kanban t_23420511  (root cause + live proof)
#     - kanban t_3ce7b50b  (durable deploy-path fix, WallaceArizona-Server)
#     - kanban t_e69924a9  (fleet-wide re-deploy of all 25 services)
#     - kanban t_ddf559e1  (durable deploy-path enforcement, this repo)
#     - runbook Homelab/40-Operations/runbooks/Registry_Swarm_Agent_Cold_Pull_Auth_Fault.md
#
#   The WallaceArizona-Server repo carries the fleet-wide wrapper of the same
#   name (infrastructure/scripts/deploy-stack.sh). This file is the aqua_cortex
#   local equivalent: aqua_cortex is a standalone repository and does not
#   vendor that repo's tree. The two contracts are identical:
#     - refuse to deploy an internal-registry compose without the flag
#     - refuse to deploy when the deployer holds no credential for the
#       registry (passing the flag with no local credential produces the
#       SAME anonymous pull as not passing it)
#
# USAGE
#
#   deploy-stack.sh --compose <file> [--stack <name>] [--extra-arg ...]
#   deploy-stack.sh -c <file> -s <name>
#
#   Options:
#     -c, --compose FILE   compose file to deploy (required)
#     -s, --stack NAME     stack name (default: derived from compose filename)
#     -d, --detach         passed through to docker stack deploy
#         --context NAME   docker context to deploy through (e.g.
#                          home-swarm-manager). Passed through untouched.
#         --no-registry-auth
#                          ESCAPE HATCH. Deploy WITHOUT --with-registry-auth.
#                          Only valid for stacks that pull nothing from the
#                          internal registry; the script refuses it otherwise
#                          unless --force-no-registry-auth is also given.
#         --force-no-registry-auth
#                          Combine with --no-registry-auth to bypass the
#                          "compose file references the internal registry"
#                          safety check. Use only when you are deliberately
#                          re-creating a broken service to test the failure
#                          mode (that is exactly how the 401 was reproduced).
#
# EXIT CODES
#   0  deploy succeeded
#   2  usage error
#   3  internal-registry reference detected but registry auth not honoured
#   4  deployer's docker config has no credential for the internal registry
#   5  docker stack deploy failed
#
# The deployer's OWN $HOME/.docker/config.json supplies the credential header.
# `sudo` resets HOME to /root, so `sudo docker stack deploy` and
# `docker stack deploy` can use DIFFERENT credentials. Run this script as the
# same user whose config holds the registry entry (on the manager that is
# `ultron`), and never under sudo.
# ----------------------------------------------------------------------------

set -euo pipefail

INTERNAL_REGISTRY="${INTERNAL_REGISTRY:-registry.loc.wallacearizona.us}"

COMPOSE_FILE=""
STACK_NAME=""
DETACH=0
WITH_REGISTRY_AUTH=1
FORCE_NO_REGISTRY_AUTH=0
DOCKER_CONTEXT=""
EXTRA_ARGS=()

usage() {
  sed -n '2,102p' "$0"
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -c|--compose)   COMPOSE_FILE="${2:-}"; shift 2 ;;
    -s|--stack)     STACK_NAME="${2:-}"; shift 2 ;;
    -d|--detach)    DETACH=1; shift ;;
    --context)      DOCKER_CONTEXT="${2:-}"; shift 2 ;;
    --no-registry-auth)          WITH_REGISTRY_AUTH=0; shift ;;
    --force-no-registry-auth)    FORCE_NO_REGISTRY_AUTH=1; shift ;;
    -h|--help)     usage ;;
    --)             shift; EXTRA_ARGS+=("$@"); break ;;
    *)             EXTRA_ARGS+=("$1"); shift ;;
  esac
done

if [[ -z "$COMPOSE_FILE" ]]; then
  echo "ERROR: --compose <file> is required." >&2
  usage
fi

if [[ ! -f "$COMPOSE_FILE" ]]; then
  echo "ERROR: compose file not found: $COMPOSE_FILE" >&2
  exit 2
fi

if [[ -z "$STACK_NAME" ]]; then
  # docker-compose-<stack>.yml -> <stack>
  base="$(basename "$COMPOSE_FILE")"
  STACK_NAME="${base#docker-compose-}"
  STACK_NAME="${STACK_NAME%.yml}"
  STACK_NAME="${STACK_NAME%.yaml}"
  if [[ -z "$STACK_NAME" || "$STACK_NAME" == "docker-compose" ]]; then
    echo "ERROR: could not derive stack name from '$COMPOSE_FILE'; pass --stack." >&2
    exit 2
  fi
fi

# ---------------------------------------------------------------------------
# Check 1 — does this compose file pull from the internal registry?
# ---------------------------------------------------------------------------
REF_COUNT="$(grep -c "${INTERNAL_REGISTRY}/" "$COMPOSE_FILE" || true)"
echo "==> compose file       : $COMPOSE_FILE"
echo "==> stack name         : $STACK_NAME"
[[ -n "$DOCKER_CONTEXT" ]] && echo "==> docker context      : $DOCKER_CONTEXT"
echo "==> internal-registry refs in compose file: ${REF_COUNT}"

if [[ "$WITH_REGISTRY_AUTH" -eq 0 && "$REF_COUNT" -gt 0 && "$FORCE_NO_REGISTRY_AUTH" -eq 0 ]]; then
  cat >&2 <<EOF
ERROR: '$COMPOSE_FILE' references ${INTERNAL_REGISTRY} (${REF_COUNT} ref(s)) but
       --with-registry-auth was disabled.

       Deploying it that way re-creates those services with NO agent registry
       credential. Any task on a node without the cached blob will pull
       anonymously, get HTTP 401, and be Rejected with
       "no basic auth credentials".

       Re-run without --no-registry-auth, or pass --force-no-registry-auth if
       you are deliberately reproducing that failure mode.
EOF
  exit 3
fi

# ---------------------------------------------------------------------------
# Check 2 — does the deployer's own docker config carry the credential?
#          (fail closed: deploying with --with-registry-auth but no local
#           credential produces the SAME anonymous pull as not passing the flag)
# ---------------------------------------------------------------------------
if [[ "$WITH_REGISTRY_AUTH" -eq 1 && "$REF_COUNT" -gt 0 ]]; then
  DOCKER_CONFIG_FILE="${DOCKER_CONFIG:-${HOME}/.docker/config.json}"
  if [[ ! -r "$DOCKER_CONFIG_FILE" ]]; then
    echo "ERROR: cannot read docker config at $DOCKER_CONFIG_FILE" >&2
    echo "       The registry credential is supplied by the DEPLOYER's own" >&2
    echo "       docker config. Without it, --with-registry-auth sends nothing." >&2
    exit 4
  fi
  if ! python3 - "$DOCKER_CONFIG_FILE" "$INTERNAL_REGISTRY" <<'PY'
import json, sys

path, registry = sys.argv[1], sys.argv[2]
try:
    d = json.load(open(path))
except Exception as exc:
    print(f"       docker config is not valid JSON: {exc}", file=sys.stderr)
    sys.exit(1)

helpers = d.get("credHelpers") or {}
store = d.get("credsStore")

# A credsStore/credHelper can supply the credential even with no inline
# "auths" entry. Only fail when there is neither.
if store or any(registry in k for k in helpers):
    sys.exit(0)

auths = d.get("auths") or {}
for key, val in auths.items():
    # Docker matches on the registry host, with or without a scheme/port.
    host = key.split("://")[-1].split("/")[0].split(":")[0]
    if host == registry and (val.get("auth") or val.get("identitytoken")):
        sys.exit(0)

print(f"       no credential entry for {registry} in {path}", file=sys.stderr)
sys.exit(1)
PY
  then
    echo "ERROR: no credential for ${INTERNAL_REGISTRY} in ${DOCKER_CONFIG_FILE}" >&2
    echo "       Run 'docker login ${INTERNAL_REGISTRY}' as this user first." >&2
    echo "       The password lives in the 'shepherd_registry_password' Swarm secret." >&2
    exit 4
  fi
  echo "==> deployer credential : present for ${INTERNAL_REGISTRY} (fingerprint only, no secret material shown)"
fi

# ---------------------------------------------------------------------------
# Deploy
# ---------------------------------------------------------------------------
DEPLOY_ARGS=()
if [[ -n "$DOCKER_CONTEXT" ]]; then
  DEPLOY_ARGS+=(--context "$DOCKER_CONTEXT")
fi
DEPLOY_ARGS+=(stack deploy)
[[ "$DETACH" -eq 1 ]] && DEPLOY_ARGS+=(--detach)
[[ "$WITH_REGISTRY_AUTH" -eq 1 ]] && DEPLOY_ARGS+=(--with-registry-auth)
DEPLOY_ARGS+=(-c "$COMPOSE_FILE")
DEPLOY_ARGS+=("$STACK_NAME")
[[ ${#EXTRA_ARGS[@]} -gt 0 ]] && DEPLOY_ARGS+=("${EXTRA_ARGS[@]}")

echo "==> running: docker ${DEPLOY_ARGS[*]}"
echo
if docker "${DEPLOY_ARGS[@]}"; then
  echo
  echo "==> deployed '$STACK_NAME'."
  if [[ "$WITH_REGISTRY_AUTH" -eq 1 && "$REF_COUNT" -gt 0 ]]; then
    echo "==> agent registry credential WAS supplied to the tasks."
    echo "==> NOTE: this is not yet proof the agent can pull. The image is"
    echo "==>       digest-pinned, so a task on a node without the blob will"
    echo "==>       pull anonymously and get HTTP 401. Verify a cold pull."
  fi
  exit 0
else
  echo "ERROR: docker stack deploy failed for '$STACK_NAME'" >&2
  exit 5
fi
