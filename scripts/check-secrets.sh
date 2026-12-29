#!/bin/bash
# Scan added diff lines for secrets. Matched values are never printed.
#
#   scripts/check-secrets.sh staged
#   scripts/check-secrets.sh range <base>..<head>
#
# Exit: 0 clean, 1 something flagged (file:line list), 2 usage or git error.
set -u
set -o pipefail
export LC_ALL=C

usage() {
    echo "usage: $0 staged | range <base>..<head>" >&2
    exit 2
}

run_diff() {
    git -c core.quotePath=false diff --no-color --no-ext-diff --no-textconv \
        --src-prefix=a/ --dst-prefix=b/ -U0 "$@" --
}

run_show() {
    git -c core.quotePath=false show --format= -m --no-color --no-ext-diff --no-textconv \
        --src-prefix=a/ --dst-prefix=b/ -U0 "$1" --
}

scan() {
    awk '
    function repeat(s, n,   out) { out = ""; while (n-- > 0) out = out s; return out }

    # Fake placeholder: only zeros and at most one letter.
    function is_placeholder(v,   rest) {
        rest = v
        gsub(/[0-]/, "", rest)
        return rest ~ /^[a-f]?$/
    }

    function has_token(text,   v) {
        while (match(text, token_re)) {
            v = substr(text, RSTART, RLENGTH)
            if (!is_placeholder(v)) return 1
            text = substr(text, RSTART + RLENGTH)
        }
        return 0
    }

    function has_assignment(text,   v) {
        while (match(text, assign_re)) {
            v = substr(text, RSTART, RLENGTH)
            text = substr(text, RSTART + RLENGTH)
            sub(name_re, "", v)
            v = substr(v, 2, length(v) - 2)
            if (v !~ ("^" token_re "$") || !is_placeholder(v)) return 1
        }
        return 0
    }

    function report(kind) { printf "%s:%d: %s\n", file, line, kind }

    BEGIN {
        hex = "[0-9a-f]"
        # Intervals such as {20} are spelled out: old awk versions lack them.
        token_re = repeat(hex, 8) hex "?" hex "?-" repeat(hex, 20)
        q = "[\"\047]"
        name_re = "(token|apikey|api_key|secret|password)[a-z0-9_]*" q "?[ \t]*" \
                  "(:[ \t]*[a-z_]+[ \t]*)?[:=][ \t]*"
        long = repeat("[^\"\047]", 16) "[^\"\047]*"
        assign_re = name_re "(\"" long "\"|\047" long "\047)"
        key_re = "-----begin (.* )?private key-----"
    }

    # Inside a hunk every line is content, even one that looks like a header.
    old_left > 0 && /^-/ { old_left--; next }
    new_left > 0 && /^\+/ {
        new_left--
        text = tolower(substr($0, 2))
        gsub(/\\/, "", text)
        if (has_token(text)) report("confirmation token")
        if (text ~ key_re) report("private key header")
        if (has_assignment(text)) report("secret assignment")
        line++
        next
    }
    /^\+\+\+ / {
        file = substr($0, 5)
        sub(/\t$/, "", file)
        sub(/^b\//, "", file)
        next
    }
    /^@@ / {
        split($2, o, ",")
        split($3, n, ",")
        old_left = ($2 ~ /,/) ? o[2] + 0 : 1
        new_left = ($3 ~ /,/) ? n[2] + 0 : 1
        line = substr(n[1], 2) + 0
    }
    '
}

[ $# -ge 1 ] || usage
case "$1" in
    staged)
        [ $# -eq 1 ] || usage
        findings=$(run_diff --cached | scan)
        status=$?
        ;;
    range)
        [ $# -eq 2 ] || usage
        case "$2" in
            -*) usage ;;
            ?*..?*) ;;
            *) usage ;;
        esac
        findings=$(run_diff "$2" | scan)
        status=$?
        if [ "$status" -eq 0 ]; then
            commits=$(git rev-list --reverse "$2")
            status=$?
        fi
        if [ "$status" -eq 0 ] && [ -n "$commits" ]; then
            while IFS= read -r commit; do
                [ -n "$commit" ] || continue
                commit_findings=$(run_show "$commit" | scan)
                status=$?
                if [ "$status" -ne 0 ]; then
                    break
                fi
                if [ -n "$commit_findings" ]; then
                    if [ -n "$findings" ]; then
                        findings="${findings}
${commit_findings}"
                    else
                        findings=$commit_findings
                    fi
                fi
            done <<EOF
$commits
EOF
        fi
        if [ "$status" -eq 0 ] && [ -n "$findings" ]; then
            findings=$(printf '%s\n' "$findings" | awk '!seen[$0]++')
            status=$?
        fi
        ;;
    *) usage ;;
esac

if [ "$status" -ne 0 ]; then
    echo "check-secrets: git diff failed, nothing was verified" >&2
    exit 2
fi
if [ -n "$findings" ]; then
    echo "check-secrets: possible secrets in added lines (values are hidden):"
    printf '%s\n' "$findings"
    exit 1
fi
exit 0
