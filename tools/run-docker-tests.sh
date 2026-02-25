#!/bin/bash
# Run regression tests in parallel Docker containers
#
# Each test category runs in its own container, 4 containers at a time (one per variant).
# This avoids port conflicts while maximizing parallelism.
#
# Usage:
#   ./tools/run-docker-tests.sh              # Build and run all tests
#   ./tools/run-docker-tests.sh --no-cache   # Force Docker rebuild
#   ./tools/run-docker-tests.sh --quick      # Run only core tests
#   ./tools/run-docker-tests.sh --shell      # Interactive shell

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
IMAGE_NAME="basicstation-test"
RESULTS_DIR="$PROJECT_DIR/docker-test-results"

cd "$PROJECT_DIR"

BUILD_ARGS=""
QUICK=0
SHELL_MODE=0

while [[ $# -gt 0 ]]; do
    case $1 in
        --no-cache) BUILD_ARGS="--no-cache"; shift ;;
        --quick) QUICK=1; shift ;;
        --shell) SHELL_MODE=1; shift ;;
        --help|-h)
            echo "Usage: $0 [OPTIONS]"
            echo ""
            echo "Options:"
            echo "  --no-cache    Force Docker rebuild"
            echo "  --quick       Run only core tests"
            echo "  --shell       Interactive shell"
            exit 0
            ;;
        *) echo "Unknown option: $1"; exit 1 ;;
    esac
done

echo "=== Building Docker image ==="
docker build $BUILD_ARGS -t "$IMAGE_NAME" .

if [[ $SHELL_MODE -eq 1 ]]; then
    docker run -it --rm "$IMAGE_NAME" bash
    exit 0
fi

mkdir -p "$RESULTS_DIR"
rm -f "$RESULTS_DIR"/*.log

VARIANTS="testsim testms testsim1302 testms1302"

if [[ $QUICK -eq 1 ]]; then
    CATEGORIES="core"
else
    CATEGORIES="core tls-cups updn pps"
fi

echo ""
echo "=== Running tests (4 variants in parallel per category) ==="

TOTAL_FAILED=0

for category in $CATEGORIES; do
    echo ""
    echo "--- Category: $category ---"
    
    PIDS=""
    declare -A PID_TO_VARIANT
    
    # Launch 4 containers in parallel (one per variant)
    for variant in $VARIANTS; do
        log_file="$RESULTS_DIR/${category}-${variant}.log"
        docker run --rm "$IMAGE_NAME" \
            bash -c "cd regr-tests && ./run-tests-${category} --nohw -V${variant}" \
            > "$log_file" 2>&1 &
        pid=$!
        PIDS="$PIDS $pid"
        PID_TO_VARIANT[$pid]="$variant"
        echo "  Started: $variant (pid $pid)"
    done
    
    # Wait for all 4 to complete
    FAILED=0
    for pid in $PIDS; do
        variant="${PID_TO_VARIANT[$pid]}"
        wait $pid
        log_file="$RESULTS_DIR/${category}-${variant}.log"
        # Check for actual test failures (not just exit code, which can be non-zero due to caching)
        if grep -q "Failed:  0" "$log_file" 2>/dev/null; then
            echo "  PASS: $variant"
        else
            echo "  FAIL: $variant (see $log_file)"
            ((FAILED++))
        fi
    done
    
    unset PID_TO_VARIANT
    
    if [[ $FAILED -gt 0 ]]; then
        echo "  $FAILED variant(s) failed in $category"
        ((TOTAL_FAILED+=FAILED))
    fi
done

echo ""
echo "=== SUMMARY ==="
echo "Results in: $RESULTS_DIR/"

if [[ $TOTAL_FAILED -gt 0 ]]; then
    echo "FAILED: $TOTAL_FAILED test(s)"
    exit 1
else
    echo "ALL TESTS PASSED"
    exit 0
fi
