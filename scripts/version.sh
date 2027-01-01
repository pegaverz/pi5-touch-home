#!/bin/sh
# .build-version írása a HEAD commitból (a git-hooks/ hívja commit, checkout és merge után;
# kézzel is futtatható: bash scripts/version.sh).
# A kiadási verziót a verziókezelt VERSION fájl tartalmazza (pl. v0.1.0).
cd "$(git rev-parse --show-toplevel 2>/dev/null)" || exit 0
git rev-parse -q --verify HEAD >/dev/null || exit 0
{
    echo "commit $(git rev-parse --short=7 HEAD)"
    echo "date $(git log -1 --format=%cs)"
    git ls-tree -r HEAD setup.sh config.sh android.sh packages.txt packages-retired.txt VERSION src/ |
        awk '$2 == "blob" { print "file", $3, $4 }'
} > .build-version.tmp && mv -f .build-version.tmp .build-version
