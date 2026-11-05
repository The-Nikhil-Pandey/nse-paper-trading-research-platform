#!/usr/bin/env bash
# SSH hardening with a dead-man switch: auto-rollback after 180 s unless the timer is cancelled
# from a NEW, successful key-based login (`systemctl stop ssh-hardening-rollback.timer`).
set -euo pipefail

LAPTOP_FP="SHA256:Cn6TWI6/xaAzri2Ky0b1hhmIMVDz7tuKMLKCyqp+DYA"   # careerofnikhil@gmail.com (this laptop)
KEEP_FPS="$LAPTOP_FP SHA256:FwF59JI3yS1FO0C1z5ZZxGxdx/Kv4XUlnrMsmxVcPC8"  # + astrapeak@Nikhil (owner approved)
AK=/root/.ssh/authorized_keys

TS=$(date +%Y%m%d-%H%M%S)
BK=/root/security-backup-$TS
mkdir -p "$BK" && chmod 700 "$BK"
cp -a "$AK" "$BK/authorized_keys"
cp -a /etc/ssh/sshd_config.d "$BK/sshd_config.d"

cat > "$BK/rollback.sh" <<EOF
#!/bin/bash
cat "$BK/authorized_keys" > "$AK"
rm -f /etc/ssh/sshd_config.d/01-hardening.conf
systemctl reload sshd
echo "rolled back \$(date -u)" >> "$BK/rollback.log"
EOF
chmod 700 "$BK/rollback.sh"
systemctl stop ssh-hardening-rollback.timer 2>/dev/null || true
systemd-run --quiet --unit=ssh-hardening-rollback --on-active=180 /bin/bash "$BK/rollback.sh"
echo "dead-man rollback armed (180s), backup: $BK"

# --- keep only approved keys (write in place: preserves inode + SELinux context)
NEW="$BK/authorized_keys.new"
: > "$NEW"
while IFS= read -r line || [ -n "$line" ]; do
  [ -z "${line// }" ] && continue
  fp=$(printf '%s\n' "$line" | ssh-keygen -lf - 2>/dev/null | awk '{print $2}' || true)
  for k in $KEEP_FPS; do
    if [ "$fp" = "$k" ]; then printf '%s\n' "$line" >> "$NEW"; fi
  done
done < "$AK"
if ! ssh-keygen -lf "$NEW" | grep -q "$LAPTOP_FP"; then
  echo "ABORT: laptop key missing from new file"; exit 1
fi
cat "$NEW" > "$AK"
chmod 600 "$AK"
restorecon -F "$AK" 2>/dev/null || true
echo "authorized_keys now:"; ssh-keygen -lf "$AK"

# --- sshd: keys only (01- sorts before 50-cloud-init.conf, and sshd uses the first value it sees)
cat > /etc/ssh/sshd_config.d/01-hardening.conf <<'EOF'
# Managed by trade-automation/deploy/security/harden_ssh.sh
PermitRootLogin prohibit-password
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
PermitEmptyPasswords no
MaxAuthTries 3
LoginGraceTime 30
X11Forwarding no
EOF
chmod 600 /etc/ssh/sshd_config.d/01-hardening.conf
sshd -t
systemctl reload sshd
echo "effective:"; sshd -T | grep -Ei '^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication|pubkeyauthentication|maxauthtries) '
