#!/bin/bash
# Writes a page next to the statistics, for cron on a server that uses docker/tunnel.yml.
# alerts: attack patterns CrowdSec has seen. vulnerabilities: known holes in the Docker images.
set -uo pipefail
cd "$(dirname "$0")/../docker" || exit 1

TRIVY=aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 # 0.77.0

alerts() {
    # An empty list only means something if the log is being read.
    docker compose exec -T crowdsec cscli metrics show acquisition &&
        docker compose exec -T crowdsec cscli alerts list --limit 200
}

vulnerabilities() {
    local images image folder result=0
    images=$(docker compose --profile public config --images | sort -u) && [[ $images ]] || return 1
    folder=$(mktemp -d -p /var/tmp) || return 1 # /tmp can be in memory, and too small
    for image in $images; do
        echo "=== $image"
        # Trivy gets a file, because access to Docker would give it control of the server.
        docker save "$image" -o "$folder/image.tar" &&
            docker run --rm -v "$folder:/scan:ro" -v trivy_cache:/root/.cache "$TRIVY" image \
                --input /scan/image.tar --quiet --scanners vuln --ignore-unfixed \
                --severity HIGH,CRITICAL --table-mode summary || result=1
        rm -f "$folder/image.tar"
    done
    rmdir "$folder"
    return $result
}

case "${1:-}" in
alerts | vulnerabilities) ;;
*)
    echo "Usage: $0 alerts|vulnerabilities" >&2
    exit 2
    ;;
esac

if text=$("$1" 2>&1); then state="Check finished"; else state="CHECK FAILED"; fi
printf '%s: %s\n\n%s\n' "$state" "$(date -u '+%Y-%m-%d %H:%M UTC')" "$text" |
    docker compose exec -T goaccess sh -c "cat > /stats/$1.new && mv /stats/$1.new /stats/$1.txt" || exit 1
[[ $state == "Check finished" ]]
