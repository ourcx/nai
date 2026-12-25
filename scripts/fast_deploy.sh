#!/usr/bin/env bash
set -euo pipefail

# Fast atomic release deployment tool for nailong-bot / nailong-web / nailong-qwen.
# Solves the production PYTHONPATH drop-in trap where syncing /opt/nailong-bot/src
# alone was silently shadowed by 90-voice-client.conf pointing to voice-releases/.

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REMOTE_BASE="/opt/nailong-bot"
RELEASES_DIR="${REMOTE_BASE}/voice-releases"
CURRENT_LINK="${REMOTE_BASE}/current-src"
PREVIOUS_LINK="${REMOTE_BASE}/previous-src"
DROPIN_FILE="/etc/systemd/system/nailong-bot.service.d/90-voice-client.conf"
DROPIN_BACKUP_DIR="/var/backups/nailong-voice-client"
KEEP_RELEASES=10
HEALTH_TIMEOUT_SEC=35

MODE="deploy"
HOST="tx"
QWEN_HOST=""
DRY_RUN=false
SKIP_CHECKS=false

usage() {
  cat <<'EOF'
Usage:
  ./scripts/fast_deploy.sh [options] [host=tx]
  ./scripts/fast_deploy.sh --rollback [options] [host=tx]
  ./scripts/fast_deploy.sh --status [options] [host=tx]
  ./scripts/fast_deploy.sh --qwen [qwen_host] [options]

Modes:
  (default)             Fast atomic release deploy for nailong-bot & nailong-web
  --rollback            Flip back to the previous release, reload, restart & verify
  --status              Show active release, service status, and live PID PYTHONPATH
  --qwen [qwen_host]    Sync deploy/qwen/service.py to /srv/nailong-qwen and restart nailong-qwen

Options:
  --dry-run             Preview all steps safely without SSH/rsync side effects
  --skip-checks         Skip local preflight (ruff, architecture check, smoke pytest)
  -h, --help            Show this help message
EOF
}

log() {
  printf '[fast_deploy] %s\n' "$*"
}

die() {
  printf '[fast_deploy] ERROR: %s\n' "$*" >&2
  exit 1
}

# Parse CLI arguments
POSITIONAL=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --rollback)
      MODE="rollback"
      shift
      ;;
    --status)
      MODE="status"
      shift
      ;;
    --qwen)
      MODE="qwen"
      if [[ $# -ge 2 && "$2" != -* ]]; then
        QWEN_HOST="$2"
        shift 2
      else
        shift
      fi
      ;;
    --qwen=*)
      MODE="qwen"
      QWEN_HOST="${1#*=}"
      shift
      ;;
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    --skip-checks)
      SKIP_CHECKS=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      die "Unknown option: $1 (use --help for usage)"
      ;;
    *)
      POSITIONAL+=("$1")
      shift
      ;;
  esac
done

if [[ ${#POSITIONAL[@]} -gt 0 ]]; then
  HOST="${POSITIONAL[0]}"
fi

if [[ "$MODE" == "qwen" && -z "$QWEN_HOST" ]]; then
  QWEN_HOST="$HOST"
fi

compute_release_name() {
  local tag ts
  if git -C "$PROJECT_DIR" rev-parse --short HEAD >/dev/null 2>&1; then
    tag="$(git -C "$PROJECT_DIR" rev-parse --short HEAD | tr -cd 'a-zA-Z0-9._-')"
  else
    tag="release"
  fi
  ts="$(date -u +%Y%m%d%H%M%S)"
  printf '%s-%s' "${tag:-release}" "$ts"
}

run_local_preflight() {
  if "$SKIP_CHECKS"; then
    log "Skipping local preflight checks (--skip-checks)."
    return 0
  fi

  log "Step 1/5: Running local preflight checks..."
  if "$DRY_RUN"; then
    log "[dry-run] Would run: uv run ruff check <changed/core files>"
    log "[dry-run] Would run: uv run python scripts/check_architecture.py"
    log "[dry-run] Would run: uv run python -m pytest <smoke tests> -q"
    return 0
  fi

  cd "$PROJECT_DIR"

  # Collect changed Python files or fall back to core application modules
  local ruff_targets=()
  if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    while IFS= read -r file; do
      [[ -n "$file" && -f "$file" ]] && ruff_targets+=("$file")
    done < <(git status --porcelain | awk '{print $NF}' | grep -E '\.py$' || true)
  fi
  if [[ ${#ruff_targets[@]} -eq 0 ]]; then
    ruff_targets=("scripts/check_architecture.py" "src/nailong_classifier/application")
  fi

  log "Preflight: ruff check (${#ruff_targets[@]} target(s))..."
  uv run ruff check "${ruff_targets[@]}"

  log "Preflight: architecture boundary check..."
  uv run python scripts/check_architecture.py

  local smoke_tests=()
  for candidate in \
    tests/test_architecture_boundaries.py \
    tests/test_deploy_scripts.py \
    tests/test_christmas_event.py \
    tests/test_mod_architecture.py; do
    if [[ -f "$candidate" ]]; then
      smoke_tests+=("$candidate")
    fi
  done

  if [[ ${#smoke_tests[@]} -gt 0 ]]; then
    log "Preflight: smoke pytest (${smoke_tests[*]})..."
    uv run python -m pytest "${smoke_tests[@]}" -q
  fi
}

do_deploy() {
  local release_name release_src
  release_name="$(compute_release_name)"
  release_src="${RELEASES_DIR}/${release_name}/src"

  log "Target host: ${HOST}"
  log "Release ID:  ${release_name}"
  log "Release src: ${release_src}"

  run_local_preflight

  log "Step 2/5: Syncing src/nailong_classifier/ to release dir and ${REMOTE_BASE}/src/..."
  if "$DRY_RUN"; then
    log "[dry-run] Would run: ssh ${HOST} \"install -d -m 0755 '${release_src}/nailong_classifier' '${REMOTE_BASE}/src/nailong_classifier'\""
    log "[dry-run] Would run: rsync -az --delete --exclude='__pycache__/' --exclude='*.pyc' --exclude='.DS_Store' '${PROJECT_DIR}/src/nailong_classifier/' '${HOST}:${release_src}/nailong_classifier/'"
    log "[dry-run] Would run: rsync -az --delete --exclude='__pycache__/' --exclude='*.pyc' --exclude='.DS_Store' '${PROJECT_DIR}/src/nailong_classifier/' '${HOST}:${REMOTE_BASE}/src/nailong_classifier/'"
    log "Step 3/5: [dry-run] Would atomically flip ${CURRENT_LINK} -> ${release_src} (saving previous in ${PREVIOUS_LINK}), update ${DROPIN_FILE} (preserving EnvironmentFile & ExecStart), and run systemctl daemon-reload && systemctl restart nailong-bot nailong-web"
    log "Step 4/5: [dry-run] Would wait up to ${HEALTH_TIMEOUT_SEC}s for nailong-bot & nailong-web active, 'Feishu gateway startup fast-forward' in journalctl, and verify live PID PYTHONPATH == ${release_src}"
    log "Step 5/5: [dry-run] Would prune old releases in ${RELEASES_DIR}, keeping latest ${KEEP_RELEASES} (never deleting current or previous)"
    log "Dry-run complete. No remote changes made."
    return 0
  fi

  ssh "$HOST" "install -d -m 0755 '${release_src}/nailong_classifier' '${REMOTE_BASE}/src/nailong_classifier'"

  rsync -az --delete \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='.DS_Store' \
    "${PROJECT_DIR}/src/nailong_classifier/" \
    "${HOST}:${REMOTE_BASE}/src/nailong_classifier/"

  rsync -az --delete \
    --link-dest="${REMOTE_BASE}/src/nailong_classifier" \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='.DS_Store' \
    "${PROJECT_DIR}/src/nailong_classifier/" \
    "${HOST}:${release_src}/nailong_classifier/"

  log "Step 3-5/5: Switching atomic release, restarting services, verifying health, and pruning..."
  ssh "$HOST" bash -s -- \
    "$release_src" \
    "$RELEASES_DIR" \
    "$CURRENT_LINK" \
    "$PREVIOUS_LINK" \
    "$DROPIN_FILE" \
    "$DROPIN_BACKUP_DIR" \
    "$KEEP_RELEASES" \
    "$HEALTH_TIMEOUT_SEC" <<'REMOTE'
set -euo pipefail

NEW_SRC="$1"
RELEASES_DIR="$2"
CURRENT_LINK="$3"
PREVIOUS_LINK="$4"
DROPIN_FILE="$5"
DROPIN_BACKUP_DIR="$6"
KEEP_RELEASES="$7"
HEALTH_TIMEOUT_SEC="$8"

chmod -R a+rX "$NEW_SRC" /opt/nailong-bot/src/nailong_classifier

# Determine previous release path before flipping current-src
OLD_SRC=""
if [[ -L "$CURRENT_LINK" ]]; then
  OLD_SRC="$(readlink -f "$CURRENT_LINK" || true)"
elif [[ -f "$DROPIN_FILE" ]]; then
  OLD_SRC="$(sed -n 's/^Environment=PYTHONPATH=//p' "$DROPIN_FILE" | tail -n 1 || true)"
fi

if [[ -n "$OLD_SRC" && "$OLD_SRC" != "$NEW_SRC" && -d "$OLD_SRC" ]]; then
  ln -sfn "$OLD_SRC" "${PREVIOUS_LINK}.tmp"
  mv -Tf "${PREVIOUS_LINK}.tmp" "$PREVIOUS_LINK"
fi

# Atomic symlink swap for current-src
ln -sfn "$NEW_SRC" "${CURRENT_LINK}.tmp"
mv -Tf "${CURRENT_LINK}.tmp" "$CURRENT_LINK"

# Update 90-voice-client.conf while preserving EnvironmentFile and ExecStart
install -d -m 0755 "$(dirname "$DROPIN_FILE")" "$DROPIN_BACKUP_DIR"
if [[ -f "$DROPIN_FILE" ]]; then
  cp -p "$DROPIN_FILE" "${DROPIN_BACKUP_DIR}/dropin.$(date -u +%Y%m%d%H%M%S).bak"
  python3 - "$DROPIN_FILE" "$NEW_SRC" <<'PY'
import sys
from pathlib import Path

dropin = Path(sys.argv[1])
new_src = sys.argv[2]
lines = dropin.read_text(encoding="utf-8").splitlines()
out: list[str] = []
replaced = False
for line in lines:
    if line.strip().startswith("Environment=PYTHONPATH="):
        out.append(f"Environment=PYTHONPATH={new_src}")
        replaced = True
    else:
        out.append(line)
if not replaced:
    inserted = False
    rebuilt: list[str] = []
    for line in out:
        rebuilt.append(line)
        if not inserted and line.strip() == "[Service]":
            rebuilt.append(f"Environment=PYTHONPATH={new_src}")
            inserted = True
    if not inserted:
        rebuilt.insert(0, "[Service]")
        rebuilt.insert(1, f"Environment=PYTHONPATH={new_src}")
    out = rebuilt
dropin.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
else
  cat > "$DROPIN_FILE" <<CONF
[Service]
EnvironmentFile=/etc/nailong-tts-client.env
Environment=PYTHONPATH=${NEW_SRC}
ExecStart=
ExecStart=/opt/nailong-bot/.venv/bin/python -m nailong_classifier.application.bot
CONF
fi

DEPLOY_START_TS="$(date '+%Y-%m-%d %H:%M:%S')"
systemctl daemon-reload
systemctl restart nailong-bot nailong-web

# Health verification (up to HEALTH_TIMEOUT_SEC)
echo "[remote] Waiting up to ${HEALTH_TIMEOUT_SEC}s for nailong-bot & nailong-web health..."
DEADLINE=$((SECONDS + HEALTH_TIMEOUT_SEC))
HEALTHY=false
LIVE_PID="0"
LIVE_PYTHONPATH=""

while (( SECONDS < DEADLINE )); do
  if systemctl is-active --quiet nailong-bot && systemctl is-active --quiet nailong-web; then
    LIVE_PID="$(systemctl show nailong-bot -p MainPID --value)"
    if [[ "$LIVE_PID" =~ ^[1-9][0-9]*$ && -r "/proc/${LIVE_PID}/environ" ]]; then
      LIVE_PYTHONPATH="$(tr '\0' '\n' < "/proc/${LIVE_PID}/environ" | sed -n 's/^PYTHONPATH=//p' | head -n 1 || true)"
    fi
    if [[ "$LIVE_PYTHONPATH" == "$NEW_SRC" ]] && \
       journalctl -u nailong-bot --since "$DEPLOY_START_TS" --no-pager 2>/dev/null | grep -q "Feishu gateway startup fast-forward"; then
      HEALTHY=true
      break
    fi
  fi
  sleep 2
done

if ! "$HEALTHY"; then
  echo "[remote] ERROR: Health verification timed out after ${HEALTH_TIMEOUT_SEC}s!" >&2
  echo "[remote] nailong-bot active: $(systemctl is-active nailong-bot || true)" >&2
  echo "[remote] nailong-web active: $(systemctl is-active nailong-web || true)" >&2
  echo "[remote] Live PID: ${LIVE_PID}, Live PYTHONPATH: ${LIVE_PYTHONPATH} (expected: ${NEW_SRC})" >&2
  echo "[remote] Recent nailong-bot journal:" >&2
  journalctl -u nailong-bot --since "$DEPLOY_START_TS" -n 40 --no-pager >&2 || true
  echo "[remote] Tip: run './scripts/fast_deploy.sh --rollback' to revert immediately." >&2
  exit 1
fi

echo "[remote] Health verified! PID=${LIVE_PID} PYTHONPATH=${LIVE_PYTHONPATH}"

# Prune old releases, keeping latest KEEP_RELEASES and never deleting current or previous
CUR_REL_DIR="$(dirname "$(readlink -f "$CURRENT_LINK" 2>/dev/null || echo "$NEW_SRC")")"
PREV_REL_DIR=""
if [[ -L "$PREVIOUS_LINK" ]]; then
  PREV_REL_DIR="$(dirname "$(readlink -f "$PREVIOUS_LINK" 2>/dev/null || true)")"
fi

if [[ -d "$RELEASES_DIR" ]]; then
  mapfile -t ALL_RELEASES < <(ls -1dt "${RELEASES_DIR}"/*/ 2>/dev/null | sed 's:/$::' || true)
  COUNT=0
  for rel_dir in "${ALL_RELEASES[@]}"; do
    COUNT=$((COUNT + 1))
    if (( COUNT <= KEEP_RELEASES )); then
      continue
    fi
    if [[ "$rel_dir" == "$CUR_REL_DIR" || "$rel_dir" == "$PREV_REL_DIR" ]]; then
      continue
    fi
    echo "[remote] Pruning old release: ${rel_dir}"
    rm -rf "$rel_dir"
  done
fi
REMOTE
  log "Deploy succeeded: ${release_name} is live on ${HOST}."
}

do_rollback() {
  log "Mode: rollback on ${HOST}"
  if "$DRY_RUN"; then
    log "[dry-run] Would resolve previous release from ${PREVIOUS_LINK} (or second-newest dir in ${RELEASES_DIR}) on ${HOST}"
    log "[dry-run] Would flip ${CURRENT_LINK}, sync ${REMOTE_BASE}/src/nailong_classifier/, update ${DROPIN_FILE}, run systemctl daemon-reload && systemctl restart nailong-bot nailong-web"
    log "[dry-run] Would verify nailong-bot & nailong-web active, 'Feishu gateway startup fast-forward', and live PID PYTHONPATH"
    log "Dry-run complete. No remote changes made."
    return 0
  fi

  ssh "$HOST" bash -s -- \
    "$RELEASES_DIR" \
    "$CURRENT_LINK" \
    "$PREVIOUS_LINK" \
    "$DROPIN_FILE" \
    "$HEALTH_TIMEOUT_SEC" <<'REMOTE'
set -euo pipefail

RELEASES_DIR="$1"
CURRENT_LINK="$2"
PREVIOUS_LINK="$3"
DROPIN_FILE="$4"
HEALTH_TIMEOUT_SEC="$5"

CUR_SRC=""
if [[ -L "$CURRENT_LINK" ]]; then
  CUR_SRC="$(readlink -f "$CURRENT_LINK" || true)"
elif [[ -f "$DROPIN_FILE" ]]; then
  CUR_SRC="$(sed -n 's/^Environment=PYTHONPATH=//p' "$DROPIN_FILE" | tail -n 1 || true)"
fi

TARGET_SRC=""
if [[ -L "$PREVIOUS_LINK" ]]; then
  CANDIDATE="$(readlink -f "$PREVIOUS_LINK" || true)"
  if [[ -n "$CANDIDATE" && "$CANDIDATE" != "$CUR_SRC" && -d "$CANDIDATE/nailong_classifier" ]]; then
    TARGET_SRC="$CANDIDATE"
  fi
fi

if [[ -z "$TARGET_SRC" && -d "$RELEASES_DIR" ]]; then
  mapfile -t ROLLBACK_CANDIDATES < <(ls -1dt "${RELEASES_DIR}"/*/ 2>/dev/null | sed 's:/$::' || true)
  for rel_dir in "${ROLLBACK_CANDIDATES[@]}"; do
    cand="${rel_dir}/src"
    if [[ "$cand" != "$CUR_SRC" && -d "$cand/nailong_classifier" ]]; then
      TARGET_SRC="$cand"
      break
    fi
  done
fi

if [[ -z "$TARGET_SRC" ]]; then
  echo "[remote] ERROR: No previous release found in ${RELEASES_DIR} to roll back to." >&2
  exit 1
fi

echo "[remote] Rolling back from ${CUR_SRC:-<unknown>} -> ${TARGET_SRC}"

if [[ -n "$CUR_SRC" && -d "$CUR_SRC" ]]; then
  ln -sfn "$CUR_SRC" "${PREVIOUS_LINK}.tmp"
  mv -Tf "${PREVIOUS_LINK}.tmp" "$PREVIOUS_LINK"
fi
ln -sfn "$TARGET_SRC" "${CURRENT_LINK}.tmp"
mv -Tf "${CURRENT_LINK}.tmp" "$CURRENT_LINK"

rsync -a --delete "${TARGET_SRC}/nailong_classifier/" /opt/nailong-bot/src/nailong_classifier/

python3 - "$DROPIN_FILE" "$TARGET_SRC" <<'PY'
import sys
from pathlib import Path

dropin = Path(sys.argv[1])
target_src = sys.argv[2]
lines = dropin.read_text(encoding="utf-8").splitlines() if dropin.exists() else [
    "[Service]",
    "EnvironmentFile=/etc/nailong-tts-client.env",
    "ExecStart=",
    "ExecStart=/opt/nailong-bot/.venv/bin/python -m nailong_classifier.application.bot",
]
out: list[str] = []
replaced = False
for line in lines:
    if line.strip().startswith("Environment=PYTHONPATH="):
        out.append(f"Environment=PYTHONPATH={target_src}")
        replaced = True
    else:
        out.append(line)
if not replaced:
    inserted = False
    rebuilt: list[str] = []
    for line in out:
        rebuilt.append(line)
        if not inserted and line.strip() == "[Service]":
            rebuilt.append(f"Environment=PYTHONPATH={target_src}")
            inserted = True
    if not inserted:
        rebuilt.insert(0, "[Service]")
        rebuilt.insert(1, f"Environment=PYTHONPATH={target_src}")
    out = rebuilt
dropin.write_text("\n".join(out) + "\n", encoding="utf-8")
PY

ROLLBACK_START_TS="$(date '+%Y-%m-%d %H:%M:%S')"
systemctl daemon-reload
systemctl restart nailong-bot nailong-web

DEADLINE=$((SECONDS + HEALTH_TIMEOUT_SEC))
HEALTHY=false
LIVE_PID="0"
LIVE_PYTHONPATH=""

while (( SECONDS < DEADLINE )); do
  if systemctl is-active --quiet nailong-bot && systemctl is-active --quiet nailong-web; then
    LIVE_PID="$(systemctl show nailong-bot -p MainPID --value)"
    if [[ "$LIVE_PID" =~ ^[1-9][0-9]*$ && -r "/proc/${LIVE_PID}/environ" ]]; then
      LIVE_PYTHONPATH="$(tr '\0' '\n' < "/proc/${LIVE_PID}/environ" | sed -n 's/^PYTHONPATH=//p' | head -n 1 || true)"
    fi
    if [[ "$LIVE_PYTHONPATH" == "$TARGET_SRC" ]] && \
       journalctl -u nailong-bot --since "$ROLLBACK_START_TS" --no-pager 2>/dev/null | grep -q "Feishu gateway startup fast-forward"; then
      HEALTHY=true
      break
    fi
  fi
  sleep 2
done

if ! "$HEALTHY"; then
  echo "[remote] ERROR: Rollback health verification failed!" >&2
  journalctl -u nailong-bot --since "$ROLLBACK_START_TS" -n 30 --no-pager >&2 || true
  exit 1
fi

echo "[remote] Rollback verified! PID=${LIVE_PID} PYTHONPATH=${LIVE_PYTHONPATH}"
REMOTE
  log "Rollback succeeded on ${HOST}."
}

do_status() {
  log "Mode: status on ${HOST}"
  if "$DRY_RUN"; then
    log "[dry-run] Would query ${CURRENT_LINK}, ${PREVIOUS_LINK}, ${DROPIN_FILE}, systemctl status for nailong-bot & nailong-web, and live PID PYTHONPATH on ${HOST}"
    return 0
  fi

  ssh "$HOST" bash -s -- "$CURRENT_LINK" "$PREVIOUS_LINK" "$DROPIN_FILE" <<'REMOTE'
set -euo pipefail
CURRENT_LINK="$1"
PREVIOUS_LINK="$2"
DROPIN_FILE="$3"

echo "=== Active Release ==="
echo "current-src symlink:  $(readlink -f "$CURRENT_LINK" 2>/dev/null || echo '<not set>')"
echo "previous-src symlink: $(readlink -f "$PREVIOUS_LINK" 2>/dev/null || echo '<not set>')"
if [[ -f "$DROPIN_FILE" ]]; then
  echo "drop-in PYTHONPATH:   $(sed -n 's/^Environment=PYTHONPATH=//p' "$DROPIN_FILE" | tail -n 1 || echo '<not set>')"
else
  echo "drop-in PYTHONPATH:   <drop-in missing>"
fi

echo ""
echo "=== Service Status ==="
for svc in nailong-bot nailong-web; do
  state="$(systemctl show "$svc" -p ActiveState --value 2>/dev/null || echo unknown)"
  sub="$(systemctl show "$svc" -p SubState --value 2>/dev/null || echo unknown)"
  pid="$(systemctl show "$svc" -p MainPID --value 2>/dev/null || echo 0)"
  printf '%-14s state=%s (%s) pid=%s\n' "$svc" "$state" "$sub" "$pid"
done

BOT_PID="$(systemctl show nailong-bot -p MainPID --value 2>/dev/null || echo 0)"
echo ""
echo "=== Live Process Environment ==="
if [[ "$BOT_PID" =~ ^[1-9][0-9]*$ && -r "/proc/${BOT_PID}/environ" ]]; then
  LIVE_PP="$(tr '\0' '\n' < "/proc/${BOT_PID}/environ" | sed -n 's/^PYTHONPATH=//p' | head -n 1 || true)"
  echo "nailong-bot PID ${BOT_PID} PYTHONPATH=${LIVE_PP:-<unset>}"
else
  echo "nailong-bot is not running (PID=${BOT_PID})"
fi
REMOTE
}

do_qwen() {
  local qwen_src="${PROJECT_DIR}/deploy/qwen/service.py"
  [[ -f "$qwen_src" ]] || die "Missing ${qwen_src}"

  log "Mode: qwen deploy to ${QWEN_HOST}"
  if "$DRY_RUN"; then
    log "[dry-run] Would run: rsync -az '${qwen_src}' '${QWEN_HOST}:/srv/nailong-qwen/service.py'"
    log "[dry-run] Would run: ssh '${QWEN_HOST}' 'systemctl restart nailong-qwen && systemctl is-active nailong-qwen'"
    log "Dry-run complete. No remote changes made."
    return 0
  fi

  rsync -az "$qwen_src" "${QWEN_HOST}:/srv/nailong-qwen/service.py"
  ssh "$QWEN_HOST" "systemctl restart nailong-qwen && sleep 2 && systemctl is-active nailong-qwen"
  log "Qwen service updated and active on ${QWEN_HOST}."
}

case "$MODE" in
  deploy)   do_deploy ;;
  rollback) do_rollback ;;
  status)   do_status ;;
  qwen)     do_qwen ;;
  *)        die "Unsupported mode: ${MODE}" ;;
esac
