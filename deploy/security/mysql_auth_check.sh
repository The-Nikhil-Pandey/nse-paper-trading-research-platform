#!/usr/bin/env bash
# Read-only: summarize failed MariaDB logins.
LOG=/var/log/mariadb/mariadb.log
grep 'Access denied' "$LOG" | tail -2
echo "--- failed logins by source host"
grep -oE "Access denied for user '[^']*'@'[^']*'" "$LOG" | sed -E "s/.*@'([^']*)'$/\1/" | sort | uniq -c | sort -rn | head -10
echo "--- by user"
grep -oE "Access denied for user '[^']*'" "$LOG" | sort | uniq -c | sort -rn | head -10
echo "--- first entry date"
grep 'Access denied' "$LOG" | head -1 | cut -c1-20
