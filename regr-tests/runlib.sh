# Shared by run-regression-tests and run-tests-common: run one test under a time limit.
#
# testlib.sh has a watchdog per test.sh, but default_cleanup kills it, so a test that calls
# cleanup between passes (test3b-*_2ant) runs on without one, and the watchdog only kills
# test.sh's shell, not python or station. A test waiting for a station that died then hung
# the whole suite.
#
# timeout(1) runs the test in its own process group and on expiry signals the whole group
# (make, test.sh, python, station and its slaves), then SIGKILLs it 10s later.

REGR_TEST_TIMEOUT=${REGR_TEST_TIMEOUT:-600}   # seconds - the longest test takes ~180s

_regr_tpid=

# The test's process group doesn't get the terminal's Ctrl-C - pass it on (timeout(1)
# forwards TERM to the group).
trap '[[ -n $_regr_tpid ]] && kill -TERM $_regr_tpid 2>/dev/null; exit 130' INT TERM

# run_test_make <variant> <testdir> <logfile> <verbose 0|1>
# Returns make's exit code; 124 (or 137) if the test was killed after REGR_TEST_TIMEOUT.
run_test_make () {
    local variant=$1 testdir=$2 tfile=$3 verbose=$4 rc tailpid=
    TEST_VARIANT=$variant timeout --kill-after=10 "$REGR_TEST_TIMEOUT" \
        make -C "$testdir" >"$tfile" 2>&1 </dev/null &
    _regr_tpid=$!
    if [[ $verbose -eq 1 ]]; then
        tail -n +1 -f --pid=$_regr_tpid "$tfile" &
        tailpid=$!
    fi
    wait $_regr_tpid
    rc=$?
    _regr_tpid=
    [[ -n $tailpid ]] && wait $tailpid
    if [[ $rc -eq 124 || $rc -eq 137 ]]; then
        echo "--- Test TIMEOUT: killed after ${REGR_TEST_TIMEOUT}s ---" | tee -a "$tfile"
    fi
    return $rc
}
