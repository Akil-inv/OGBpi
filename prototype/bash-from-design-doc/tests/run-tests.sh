#!/usr/bin/env bash
# Desk tests for bin/field-offload, run without the Pi: the card and the SSD
# are plain directories (FO_TEST=1). Covers the cases in the design doc plus a
# few more. Needs: bash, rsync, xxhsum (package xxhash), coreutils.
#
#   tests/run-tests.sh
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SCRIPT="$ROOT/bin/field-offload"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT

PASS=0 FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  ok   $*"; }
bad()  { FAIL=$((FAIL + 1)); echo "  FAIL $*"; }
check() { local d="$1"; shift; if "$@"; then ok "$d"; else bad "$d"; fi; }

CARD="$T/card"
VAULT="$T/vault"
STATUS="$T/run"
CONF="$T/field-offload.conf"
mkdir -p "$CARD" "$VAULT" "$STATUS"
cat >"$CONF" <<EOF
VAULT_UUID="AAAA-VAULT"
VAULT_MOUNT="$VAULT"
STATUS_DIR="$STATUS"
FREE_MARGIN_BYTES=1000
VAULT_WAIT=0
AUTO_SHUTDOWN=1
EOF

# run_offload [ENV=VALUE ...]: one run against the test card.
run_offload() {
  env FO_TEST=1 FO_CONFIG="$CONF" FO_TEST_CARD_DIR="$CARD" \
      FO_TEST_UUID="${UUID:-1111-2222}" FO_TEST_LABEL="${LABEL:-EOS_DIGITAL}" \
      "$@" "$SCRIPT" sda1 >"$T/last.log" 2>&1
  RC=$?
  rm -f "$STATUS/poweroff-requested.seen"
  [[ -e "$STATUS/poweroff-requested" ]] && mv "$STATUS/poweroff-requested" "$STATUS/poweroff-requested.seen"
}
state()   { sed -n 's/.*"state":"\([^"]*\)".*/\1/p' "$STATUS/status.json"; }
message() { sed -n 's/.*"message":"\([^"]*\)".*/\1/p' "$STATUS/status.json"; }
led()     { cat "$STATUS/led" 2>/dev/null; }
folders() { find "$VAULT/DUMPS" -mindepth 1 -maxdepth 1 -type d ! -name _logs | sort; }
make_file() { head -c "$2" /dev/urandom >"$CARD/$1"; touch -d "2026-11-0$3 10:00" "$CARD/$1"; }
card_fingerprint() { (cd "$CARD" && find . -type f -printf '%p %s %T@\n' | sort; find . -type f -exec xxhsum -q -H2 {} + | sort); }
same_tree() { diff -r "$CARD" "$1" -x verified.txt >/dev/null; }

mkdir -p "$CARD/DCIM/100CANON" "$CARD/System Volume Information"
for i in 1 2 3 4 5; do make_file "DCIM/100CANON/IMG_000$i.CR3" $((200000 + i * 1000)) "$i"; done
make_file "DCIM/100CANON/clip with spaces.MP4" 500000 6
echo junk >"$CARD/System Volume Information/IndexerVolumeGuid"
BEFORE=$(card_fingerprint)

echo "1. First dump"
run_offload
F1=$(folders | head -n1)
check "exit 0" test "$RC" = 0
check "status success" test "$(state)" = success
check "LED solid" test "$(led)" = solid
check "one folder named <date>_<label>_<id>" bash -c "[[ \$(basename '$F1') == *_EOS_DIGITAL_1111-2222 ]]"
check "all 6 files copied, including the one with spaces" test "$(find "$F1" -type f ! -name verified.txt | wc -l)" = 6
check "copies identical to the card" diff -r "$CARD/DCIM" "$F1/DCIM"
check "System Volume Information skipped" test ! -e "$F1/System Volume Information"
check "verified.txt lists all 6" test "$(wc -l <"$F1/verified.txt")" = 6
check "history line written" grep -q $'\tVERIFIED\t' "$VAULT/DUMPS/history.tsv"
check "log saved to DUMPS/_logs" bash -c "ls '$VAULT/DUMPS/_logs/'*.log >/dev/null"
check "auto power-off requested (AUTO_SHUTDOWN=1)" test -e "$STATUS/poweroff-requested.seen"
check "card untouched" test "$(card_fingerprint)" = "$BEFORE"

echo "2. Same card again"
run_offload
check "success" test "$(state)" = success
check "says nothing new" bash -c "[[ '$(message)' == Nothing\ new* ]]"
check "still one folder" test "$(folders | wc -l)" = 1

echo "3. Incremental dump"
make_file "DCIM/100CANON/IMG_0006.CR3" 210000 7
make_file "DCIM/100CANON/IMG_0007.CR3" 220000 8
run_offload
check "success" test "$(state)" = success
check "2 files copied" grep -q $'\tVERIFIED\tEOS_DIGITAL\t1111-2222\t[^\t]*\t2\t' "$VAULT/DUMPS/history.tsv"
check "verified.txt lists 8" test "$(wc -l <"$F1/verified.txt")" = 8
check "copies identical" diff -r "$CARD/DCIM" "$F1/DCIM"

echo "4. Card reformatted, same file names, new shots"
BACKUP_OF_F1=$(cd "$F1" && find DCIM -type f -exec xxhsum -q -H2 {} + | sort)
rm -rf "${CARD:?}/DCIM"; mkdir -p "$CARD/DCIM/100CANON"
for i in 1 2 3; do make_file "DCIM/100CANON/IMG_000$i.CR3" 150000 "$i"; done
UUID=3333-4444 run_offload
F2=$(folders | grep 3333-4444)
check "success" test "$(state)" = success
check "a second folder" test "$(folders | wc -l)" = 2
check "new shots in the new folder" diff -r "$CARD/DCIM" "$F2/DCIM"
check "earlier dump untouched" test "$(cd "$F1" && find DCIM -type f -exec xxhsum -q -H2 {} + | sort)" = "$BACKUP_OF_F1"

echo "5. SSD full"
make_file "DCIM/100CANON/IMG_0009.CR3" 300000 9
UUID=3333-4444 run_offload FO_TEST_FREE_BYTES=1000
check "fails" test "$RC" != 0
check "status failed" test "$(state)" = failed
check "LED fast blink" test "$(led)" = fast
check "reason says full" bash -c "[[ '$(message)' == *full* ]]"
check "no power-off after a failure" test ! -e "$STATUS/poweroff-requested.seen"
check "nothing copied" test ! -e "$F2/DCIM/100CANON/IMG_0009.CR3"

echo "6. SSD missing"
UUID=3333-4444 run_offload FO_TEST_VAULT_MISSING=1
check "status failed" test "$(state)" = failed
check "reason says SSD not mounted" bash -c "[[ '$(message)' == SSD\ not\ mounted* ]]"

echo "7. Wrong drive mounted as the vault"
UUID=3333-4444 run_offload FO_TEST_VAULT_UUID=BBBB-OTHER
check "status failed" test "$(state)" = failed
check "reason says wrong drive" bash -c "[[ '$(message)' == Wrong\ drive* ]]"

echo "8. The SSD itself is ignored"
before=$(cat "$STATUS/status.json")
UUID=AAAA-VAULT LABEL=VAULT run_offload
check "exit 0" test "$RC" = 0
check "status unchanged" test "$(cat "$STATUS/status.json")" = "$before"
check "logged as ignored" grep -q "this is the vault SSD" "$T/last.log"

echo "9. Not a card filesystem (ext4) is ignored"
run_offload FO_TEST_FSTYPE=ext4
check "exit 0" test "$RC" = 0
check "logged as ignored" grep -q "not a camera card" "$T/last.log"

echo "10. Corrupted copy is caught, deleted, re-copied next run"
make_file "DCIM/100CANON/IMG_0010.CR3" 250000 9
UUID=3333-4444 run_offload FO_TEST_CORRUPT=DCIM/100CANON/IMG_0010.CR3
check "status failed" test "$(state)" = failed
check "mismatch logged" grep -q "MISMATCH: DCIM/100CANON/IMG_0010.CR3" "$T/last.log"
check "bad copy deleted" test ! -e "$F2/DCIM/100CANON/IMG_0010.CR3"
check "not in verified.txt" bash -c "! grep -qx 'DCIM/100CANON/IMG_0010.CR3' '$F2/verified.txt'"
UUID=3333-4444 run_offload
check "next run succeeds" test "$(state)" = success
check "copy now identical" cmp -s "$CARD/DCIM/100CANON/IMG_0010.CR3" "$F2/DCIM/100CANON/IMG_0010.CR3"

echo "11. Power cut during verify: unverified files checked next run"
for i in 1 2 3 4; do make_file "DCIM/100CANON/NEW_000$i.CR3" 120000 "$i"; done
UUID=3333-4444 run_offload FO_TEST_POWER_CUT_AFTER=1
check "run did not finish" test "$RC" != 0
check "files copied" test -e "$F2/DCIM/100CANON/NEW_0004.CR3"
check "only part verified" bash -c "! grep -q NEW_0004 '$F2/verified.txt'"
UUID=3333-4444 run_offload
check "next run succeeds" test "$(state)" = success
check "all verified now" test "$(sort -u "$F2/verified.txt" | wc -l)" = "$(cd "$CARD" && find DCIM -type f | wc -l)"
check "verified without recopying" grep -q "nothing new to copy" "$T/last.log"

echo "12. Power dip is a warning, not a failure"
UUID=3333-4444 run_offload FO_TEST_THROTTLED=0x50005
check "success" test "$(state)" = success
check "warning recorded" grep -q '"warnings":"Power dipped' "$STATUS/status.json"

echo "13. Re-verify hashes every file again"
touch "$STATUS/reverify-sda1"
UUID=3333-4444 run_offload
check "success" test "$(state)" = success
check "every file re-hashed" grep -q "files to verify: $(cd "$CARD" && find DCIM -type f | wc -l) " "$T/last.log"
check "request consumed" test ! -e "$STATUS/reverify-sda1"

echo "14. Card without a format ID is refused"
run_offload FO_TEST_UUID=
check "status failed" test "$(state)" = failed

echo
echo "passed: $PASS  failed: $FAIL"
[[ "$FAIL" == 0 ]]
