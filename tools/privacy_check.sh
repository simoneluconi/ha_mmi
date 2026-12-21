#!/bin/sh
# Pre-publication check: greps the working tree AND the whole git history for data that must
# never be published (private/public IPs, tokens, passwords, VINs, emails, device identifiers).
# Exit status 1 if anything suspicious is found.
#
#   sh tools/privacy_check.sh
#   EXTRA_PATTERNS='my\.domain|myhostname|My Name' sh tools/privacy_check.sh
#
# Add your own identifiers (domain, hostnames, names, public IP, home coordinates) with
# EXTRA_PATTERNS (an extended regex) before publishing: the built-in list is generic on purpose,
# so that this file itself contains nothing personal.
set -u
cd "$(dirname "$0")/.."
EXCL='^daemon/third_party/|^daemon/build/|^daemon/out/|^dist/|^tools/privacy_check\.sh$'
MARK=$(mktemp)
: > "$MARK"

# One "<extended regex> ## <description>" per line.
PATTERNS='192\.168\.[0-9]+\.[0-9]+ ## LAN IP 192.168.x.x
(^|[^0-9.])10\.[0-9]+\.[0-9]+\.[0-9]+ ## 10.x.x.x address
(^|[^0-9.])172\.(1[6-9]|2[0-9]|3[01])\.[0-9]+\.[0-9]+ ## 172.16-31.x.x address
(^|[^0-9.])([0-9]{1,3}\.){3}[0-9]{1,3}([^0-9.]|$) ## any IPv4 address (review)
eyJ[A-Za-z0-9_-]{20,}\. ## JWT (Home Assistant long-lived token)
car_token=[A-Za-z0-9_-]{20,} ## car_token value
[Tt]oken[^a-z]{0,4}[:=][ ]*["]?[A-Za-z0-9_-]{30,} ## token value
[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+\.[A-Za-z]{2,} ## email address
(^|[^A-Za-z0-9])(WAU|WUA|WA1|TRU|WVW|WVG|WV1|WV2)[A-HJ-NPR-Z0-9]{14}([^A-Za-z0-9]|$) ## VIN
(^|[^0-9A-Fa-f:])([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}([^0-9A-Fa-f:]|$) ## MAC address
(^|[^0-9])[0-9]{15}([^0-9]|$) ## 15-digit number (IMEI/IMSI?)
(^|[^0-9])89[0-9]{17,18}([^0-9]|$) ## ICCID
[Hh]assio ## known password
[Pp]ass(word)?[ ]*[:=][ ]*[^ <$]{4,} ## password value
-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY----- ## private key (only the test PKI may have them)'
if [ -n "${EXTRA_PATTERNS:-}" ]; then
    PATTERNS="$PATTERNS
($EXTRA_PATTERNS) ## custom pattern"
fi

# Known-good matches: documentation ranges and placeholders, Audi's standard addresses.
ALLOW='10\.173\.189\.|10\.64\.64\.64|10\.65\.65\.65|10\.0\.0\.10|172\.16\.250\.|127\.0\.0\.[0-9]|0\.0\.0\.0|1\.2\.3\.4|5\.6\.7\.8|9\.9\.9\.9|1\.1\.1\.1|255\.255\.255\.|ha\.example\.com|ha\.test\.invalid|noreply@anthropic\.com|root@<|root@172\.16\.250\.|PASTE_THE_TOKEN|sandbox-token-|test-token-|^daemon/tests/certs/|SHA-256 fp |icon@2x\.png|logo@2x\.png|github\.com/[A-Za-z0-9-]+/ha_mmi|"codeowners": \['

files=$(git ls-files --cached --others --exclude-standard | grep -Ev "$EXCL")
echo "== working tree ($(echo "$files" | grep -c .) files)"
echo "$PATTERNS" | while IFS= read -r line; do
    pat=${line%% ## *}; desc=${line#* ## }
    [ -n "$pat" ] || continue
    hits=$(echo "$files" | tr '\n' '\0' | xargs -0 grep -I -n -E -e "$pat" 2>/dev/null | grep -Ev "$ALLOW")
    echo "x" | grep -E -e "$pat" >/dev/null 2>&1; [ $? -eq 2 ] && { echo "-- BAD PATTERN: $pat"; echo x >> "$MARK"; }
    if [ -n "$hits" ]; then
        echo "-- $desc:"; echo "$hits" | cut -c1-200 | head -15
        echo x >> "$MARK"
    fi
done

if git rev-parse HEAD >/dev/null 2>&1; then
    echo "== git history ($(git rev-list --all | grep -c .) commits: file contents and messages)"
    LOG=$(mktemp)
    # file contents and commit messages (author names/emails are listed separately below)
    git log --all -p --format='commit %H%n%B' -- . ':!daemon/third_party' > "$LOG"
    echo "$PATTERNS" | while IFS= read -r line; do
        pat=${line%% ## *}; desc=${line#* ## }
        [ -n "$pat" ] || continue
        hits=$(grep -E -e "$pat" "$LOG" | grep -Ev "$ALLOW" | grep -v '^[-+ ]*MII' | grep -Ev '^[+-]?(-----BEGIN|-----END)')
        if [ -n "$hits" ]; then
            echo "-- $desc (history):"; echo "$hits" | cut -c1-200 | head -10
            echo x >> "$MARK"
        fi
    done
    rm -f "$LOG"
    echo "== commit authors (metadata, not file content):"
    git log --all --format='   %an <%ae>' | sort -u
fi

if [ -s "$MARK" ]; then rm -f "$MARK"; echo "RESULT: review the hits above"; exit 1; fi
rm -f "$MARK"
echo "RESULT: clean"
