/*
 * --- Revised 3-Clause BSD License ---
 * Copyright Semtech Corporation 2022. All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without modification,
 * are permitted provided that the following conditions are met:
 *
 *     * Redistributions of source code must retain the above copyright notice,
 *       this list of conditions and the following disclaimer.
 *     * Redistributions in binary form must reproduce the above copyright notice,
 *       this list of conditions and the following disclaimer in the documentation
 *       and/or other materials provided with the distribution.
 *     * Neither the name of the Semtech corporation nor the names of its
 *       contributors may be used to endorse or promote products derived from this
 *       software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
 * WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
 * DISCLAIMED. IN NO EVENT SHALL SEMTECH CORPORATION. BE LIABLE FOR ANY DIRECT,
 * INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING,
 * BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 * DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
 * LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE
 * OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF
 * ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#include "selftests.h"
#include "s2conf.h"
#include "timesync.h"

// MCU/SX130X drift check against an NTP-slewed system clock.
// Time syncs are fed with the SX130X counter as reference: rawtime follows the MCU oscillator,
// ustime the system clock which ntpd may slew by up to ~500ppm.

#define SLEW_PPM 400

static timesync_t ts;

static void startSyncs () {
    ts_iniTimesync();
    ts.xtime   = 0x10000000;
    ts.ustime  = 0x20000000;
    ts.rawtime = 0x30000000;
    ts.pps_xtime = 0;
}

// Advance by one sync interval, the clocks off the SX130X counter by the given ppm
static ustime_t nextSync (int sys_ppm, int raw_ppm, int withRaw) {
    ustime_t step = TIMESYNC_RADIO_INTV;
    ts.xtime   += step;
    ts.ustime  += step + step*sys_ppm/1000000;
    ts.rawtime += step + step*raw_ppm/1000000;
    timesync_t curr = ts;
    if( !withRaw )
        curr.rawtime = 0;
    return ts_updateTimesync(0, 10, &curr);
}

void selftest_timesync () {
    // NTP slewing the system clock is not MCU/SX130X drift: never counted as excessive
    startSyncs();
    for( int i=0; i < 25; i++ )
        TCHECK(nextSync(0, 0, 1) == TIMESYNC_RADIO_INTV);   // first call only primes, then thres tightens
    for( int i=0; i < 60; i++ )
        TCHECK(nextSync(SLEW_PPM, 0, 1) == TIMESYNC_RADIO_INTV);
    // Slew changes direction/size as ntpd follows a noisy source
    for( int i=0; i < 40; i++ )
        TCHECK(nextSync(i%2 ? -SLEW_PPM : 2*SLEW_PPM, 1, 1) == TIMESYNC_RADIO_INTV);
    // Timespan conversion and UTC correction still follow the system clock: mean of the last 20 = +200ppm
    ustime_t span = ts_normalizeTimespanMCU(1000000);
    TCHECK(span > 999790 && span < 999810);

    // A real drift between the MCU oscillator and the SX130X counter is still detected
    startSyncs();
    for( int i=0; i < 25; i++ )
        TCHECK(nextSync(0, 0, 1) == TIMESYNC_RADIO_INTV);
    // 15 in a row would force a restart. Excessive syncs are not taken as the last sync,
    // so the drift is measured from the last good one and does not clear at once.
    for( int i=0; i < 14; i++ )
        TCHECK(nextSync(SLEW_PPM, SLEW_PPM, 1) == TIMESYNC_RADIO_INTV/2);

    // Without raw time stamps the system clock is checked as before
    startSyncs();
    for( int i=0; i < 25; i++ )
        TCHECK(nextSync(0, 0, 0) == TIMESYNC_RADIO_INTV);
    TCHECK(nextSync(SLEW_PPM, 0, 0) == TIMESYNC_RADIO_INTV/2);

    ts_iniTimesync();
}
