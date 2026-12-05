#!/usr/bin/env bash
set -euo pipefail

# Launch the read-only MCP inside a bubblewrap user namespace.
# This is a process/filesystem sandbox, not a wallet or network sandbox.

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BWRAP="/usr/bin/bwrap"

if [[ ! -x "$BWRAP" || "$(realpath "$BWRAP")" != "/usr/bin/bwrap" ]]; then
  echo "bwrap is required; refusing to launch the MCP without a sandbox" >&2
  exit 78
fi

BWRAP_MODE="$(stat -c '%a' "$BWRAP")"
if (( 8#$BWRAP_MODE & 18 )); then
  echo "bwrap is writable by group or other users; refusing to trust it" >&2
  exit 78
fi

if [[ ! -f "$PROJECT_DIR/mcp_server.py" || ! -f "$PROJECT_DIR/intake.py" \
   || ! -f "$PROJECT_DIR/keccak.py" || ! -x "$PROJECT_DIR/.venv/bin/python" ]]; then
  echo "MCP source files or the local MCP virtualenv are missing from $PROJECT_DIR" >&2
  echo "or .venv/bin/python is not installed; run: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 78
fi

# Invoice files may only come from this explicitly mounted directory. The MCP
# itself never receives an arbitrary host path through the sandbox launcher.
INPUT_DIR="${VERTICE_INPUT_DIR:-$PROJECT_DIR/sandbox-input}"
INVOICE_PATH="${VERTICE_INVOICES_PATH:-}"
if [[ -n "$INVOICE_PATH" ]]; then
  if ! INPUT_DIR="$(realpath -e -- "$INPUT_DIR")"; then
    echo "VERTICE_INPUT_DIR does not exist" >&2
    exit 78
  fi
  if ! INVOICE_PATH="$(realpath -e -- "$INVOICE_PATH")"; then
    echo "VERTICE_INVOICES_PATH does not exist" >&2
    exit 78
  fi
  case "$INVOICE_PATH" in
    "$INPUT_DIR"/*) ;;
    *) echo "VERTICE_INVOICES_PATH must be inside VERTICE_INPUT_DIR" >&2; exit 78 ;;
  esac
  INVOICE_RELATIVE="${INVOICE_PATH#"$INPUT_DIR"/}"
else
  INVOICE_RELATIVE=""
fi

# /etc is bound read-only, but on a systemd-resolved host /etc/resolv.conf is
# a symlink into /run, which is not bound: inside the sandbox it dangles and
# every DNS lookup fails with "Name or service not known", so every network
# tool fails even though --share-net is set. The target is bound at its own
# path so the existing symlink resolves; binding over /etc/resolv.conf itself
# is not possible, because bwrap cannot create a mountpoint inside the
# read-only /etc bind.
RESOLV_CONF="$(realpath -e /etc/resolv.conf 2>/dev/null || true)"

ARGS=(
  --clearenv
  --ro-bind /usr /usr
  --ro-bind /bin /bin
  --ro-bind /lib /lib
  --ro-bind /lib64 /lib64
  --ro-bind /etc /etc
  --dir /app
  --ro-bind "$PROJECT_DIR/mcp_server.py" /app/mcp_server.py
  --ro-bind "$PROJECT_DIR/intake.py" /app/intake.py
  --ro-bind "$PROJECT_DIR/keccak.py" /app/keccak.py
  --ro-bind "$PROJECT_DIR/.venv" /app/.venv
  --chmod 0555 /app
  --tmpfs /home
  --tmpfs /tmp
  --proc /proc
  --dev /dev
  --dir /tmp/home
  --setenv PATH /usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
  --setenv HOME /tmp/home
  --setenv VIRTUAL_ENV /app/.venv
  --setenv PYTHONDONTWRITEBYTECODE 1
  --setenv PYTHONUNBUFFERED 1
  --chdir /app
  --unshare-user
  --unshare-pid
  --unshare-ipc
  --unshare-uts
  --unshare-cgroup
  --disable-userns
  --assert-userns-disabled
  --share-net
  --die-with-parent
  --new-session
  --cap-drop ALL
  --uid 65534
  --gid 65534
)

if [[ -z "$RESOLV_CONF" || ! -f "$RESOLV_CONF" ]]; then
  echo "warning: /etc/resolv.conf does not resolve to a file; DNS will fail inside the sandbox" >&2
elif [[ "$RESOLV_CONF" != "/etc/resolv.conf" ]]; then
  # A plain /etc/resolv.conf is already covered by the /etc bind.
  ARGS+=(--ro-bind "$RESOLV_CONF" "$RESOLV_CONF")
fi

# Bound the MCP process even if a malformed fixture or RPC response reaches a
# dependency. These are resource limits, not correctness or authorization.
ulimit -c 0
ulimit -f 10240
ulimit -n 256
ulimit -t 120

for name in \
  ARBITRUM_RPC_URL \
  ARGT_ADDRESS \
  PAYMENT_BATCH_ADDRESS \
  PAYMENT_RECEIPT_REGISTRY_ADDRESS \
  BRAT_ADDRESS \
  BRAT_PAYMENT_BATCH_ADDRESS \
  BRAT_PAYMENT_RECEIPT_REGISTRY_ADDRESS \
  VERTICE_MIN_CONFIRMATIONS \
  VERTICE_PAYMENT_BATCH_FROM_BLOCK \
  MAX_AMOUNT_PER_PAYMENT \
  MAX_AMOUNT_PER_BATCH \
  VERTICE_POLICY_JSON; do
  value="${!name-}"
  if [[ -n "$value" ]]; then
    ARGS+=(--setenv "$name" "$value")
  fi
done

for name in VERTICE_IMAP_HOST VERTICE_IMAP_USER; do
  value="${!name-}"
  if [[ -n "$value" ]]; then
    ARGS+=(--setenv "$name" "$value")
  fi
done

# Pass the password through a file descriptor so it never appears in bwrap's
# command-line arguments (visible to process listings). The inner environment
# points to a private, read-only file instead.
if [[ -n "${VERTICE_IMAP_PASSWORD-}" ]]; then
  exec 3< <(printf '%s' "$VERTICE_IMAP_PASSWORD")
  unset VERTICE_IMAP_PASSWORD
  ARGS+=(
    --dir /run
    --dir /run/secrets
    --perms 0444
    --ro-bind-data 3 /run/secrets/imap-password
    --setenv VERTICE_IMAP_PASSWORD_FILE /run/secrets/imap-password
  )
fi

if [[ -n "$INVOICE_RELATIVE" ]]; then
  ARGS+=(
    --ro-bind "$INPUT_DIR" /sandbox-input
    --setenv VERTICE_INVOICES_PATH "/sandbox-input/$INVOICE_RELATIVE"
  )
fi

exec "$BWRAP" "${ARGS[@]}" /app/.venv/bin/python /app/mcp_server.py
