#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TOOL="$ROOT/bin/devkit-diff-budget"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

git -C "$TMP" init -q
git -C "$TMP" config user.email "test@example.com"
git -C "$TMP" config user.name "Test"

mkdir -p "$TMP/src" "$TMP/tests" "$TMP/docs"
printf 'line\n' > "$TMP/src/app.py"
printf 'doc\n' > "$TMP/docs/readme.md"
git -C "$TMP" add .
git -C "$TMP" commit -q -m "base"

# 1. Bare invocation with no estimates reports unchecked (never disguises unchecked as passed)
printf 'def ok():\n    return 1\n' >> "$TMP/src/app.py"
out=$("$TOOL" --repo "$TMP" --base HEAD --json)
python3 - "$out" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
assert d["status"] == "unchecked", d
assert d["triggers"] == [], d
assert d["investigate"] is False, d
PY

# 2. Clean small edit with estimates reports within_budget
out=$("$TOOL" --repo "$TMP" --base HEAD --est-main 30 --est-test 30 --json)
python3 - "$out" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
assert d["status"] == "within_budget", d
assert d["buckets"]["main"]["added"] == 2, d
assert d["triggers"] == [], d
PY

# 3. Independent test bloat triggers even when main stays tiny
python3 - "$TMP/tests/test_app.py" <<'PY'
from pathlib import Path
import sys
Path(sys.argv[1]).write_text("\n".join(f"assert {i} == {i}" for i in range(350)) + "\n")
PY
out=$("$TOOL" --repo "$TMP" --base HEAD --est-main 30 --est-test 80 --json)
python3 - "$out" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
names = {t["trigger"] for t in d["triggers"]}
assert d["status"] == "investigate", d
assert "test_exceeds_estimate" in names, d
assert "test_dwarfs_main" in names, d
assert "main_exceeds_estimate" not in names, d
PY

# 4. Syntax hints are advisory only (do not trigger --strict failure alone); symlinks are skipped; path scoping works
cat > "$TMP/src/sync.kt" <<'KT'
import androidx.annotation.VisibleForTesting
class Coordinator {
    private val webGen = 0
    @VisibleForTesting
    var onBeforeWrite: (() -> Unit)? = null
    fun close() = synchronized(this) { }
}
KT
ln -s /etc/hosts "$TMP/src/symlinked.py"
printf 'unrelated\n' > "$TMP/src/unrelated.py"
out=$("$TOOL" --repo "$TMP" --base HEAD --est-main 50 --strict --json -- src/sync.kt src/symlinked.py)
python3 - "$out" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
kinds = {h["kind"] for h in d["syntax_hints"]}
assert {"concurrency_lock", "epoch_or_generation", "prod_test_hook"}.issubset(kinds), d
assert d["status"] == "within_budget", d
assert d["triggers"] == [], d
assert d["buckets"]["main"]["added"] == 7, d  # symlinked.py skipped, unrelated.py excluded
PY

# 5. Net-deletion simplification refactor does not fire main_exceeds_estimate
git -C "$TMP" reset --hard -q
rm -f "$TMP/tests/test_app.py" "$TMP/src/sync.kt" "$TMP/src/symlinked.py" "$TMP/src/unrelated.py"
python3 - "$TMP/src/big.py" <<'PY'
from pathlib import Path
import sys
Path(sys.argv[1]).write_text("\n".join(f"x_{i} = {i}" for i in range(300)) + "\n")
PY
git -C "$TMP" add "$TMP/src/big.py"
git -C "$TMP" commit -q -m "add big file"
python3 - "$TMP/src/big.py" <<'PY'
from pathlib import Path
import sys
Path(sys.argv[1]).write_text("\n".join(f"y_{i} = {i}" for i in range(180)) + "\n")
PY
out=$("$TOOL" --repo "$TMP" --base HEAD --est-main 40 --json)
python3 - "$out" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
assert d["buckets"]["main"]["net"] < 0, d
assert d["status"] == "within_budget", d
assert d["triggers"] == [], d
PY

# 6. Repair-round expansion trigger fires and --strict exits 1
python3 - "$TMP/src/big.py" <<'PY'
from pathlib import Path
import sys
with open(sys.argv[1], "a") as f:
    for i in range(400):
        f.write(f"z_{i} = {i}\n")
PY
set +e
out=$("$TOOL" --repo "$TMP" --base HEAD --prev-main 100 --strict --json)
rc=$?
set -e
test "$rc" -eq 1
python3 - "$out" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
names = {t["trigger"] for t in d["triggers"]}
assert d["status"] == "investigate", d
assert "repair_round_main_expansion" in names, d
PY

echo "diff-budget tests passed"
