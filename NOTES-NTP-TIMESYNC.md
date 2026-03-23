# NTP-Based Time Synchronization for Fuzzy PPS Mode

## Overview

This documents changes to enable scheduled downlinks (CDC, Class B) on gateways without GPS/PPS hardware, using NTP-synchronized server time.

## Problem

BasicStation requires `gpsOffset` to convert GPS time to concentrator xtime for scheduled transmissions. Without GPS/PPS hardware:
- `ppsOffset` stays at -1 (uninitialized)
- `ts_processTimesyncLns()` returns early
- `gpsOffset` is never established
- Scheduled downlinks fail with "Cannot convert GPS time - missing PPS time sync"

## Solution

### Use Standard `MuxTime` from `router_config`

Every LNS already sends `MuxTime` (Unix timestamp) in the `router_config` message. GPS time can be derived from this:

```
gpstime = (MuxTime - GPS_EPOCH + LEAP_SECONDS) * 1e6
        = (MuxTime - 315964800 + 18) * 1e6
```

Where:
- GPS epoch = Jan 6, 1980 = Unix timestamp 315964800
- Leap seconds = 18 (UTC is behind GPS time)

**No LNS modifications required** - works with any standard LNS (TTN, Chirpstack, TTS, etc.)

### BasicStation Changes

#### 1. Initialize fuzzy mode from `MuxTime` in `handle_router_config()`

**`src/s2e.c`:**
```c
ts_iniTimesync();
// Initialize fuzzy PPS from MuxTime - derive GPS time from Unix timestamp
// GPS epoch = 315964800 (Jan 6, 1980), leap seconds = 18 (UTC behind GPS)
if( sys_modePPS == PPS_FUZZY && s2ctx->muxtime > 0 ) {
    sL_t gpstime = (sL_t)((s2ctx->muxtime - 315964800 + 18) * 1e6);
    ts_initServerTime(gpstime, s2ctx->muxtime);
}
```

#### 2. `ts_initServerTime()` function

**`src/timesync.c`:**
```c
void ts_initServerTime (sL_t gpstime, double muxtime) {
    if( sys_modePPS != PPS_FUZZY ) return;
    if( gpstime == 0 ) return;
    
    // Initialize ppsOffset to 0 for fuzzy mode
    if( ppsOffset < 0 ) {
        ppsOffset = 0;
        syncLnsCnt = 1;
        rt_yieldTo(&syncLnsTmr, onTimesyncLns);
    }
    // Set gpsOffset if xtime sync already available
    if( timesyncs[0].xtime != 0 && !gpsOffset ) {
        ustime_t now = rt_getTime();
        sL_t xtime = timesyncs[0].xtime + (now - timesyncs[0].ustime);
        ts_setTimesyncLns(xtime, gpstime);
    } else if( !gpsOffset ) {
        pendingServerGpstime = gpstime;  // Wait for MCU sync
    }
}
```

## Gateway Configuration

Enable fuzzy PPS mode in `station.conf`:

```json
{
    "station_conf": {
        "pps": "fuzzy",
        ...
    }
}
```

**Important:** Use `"pps": "fuzzy"`, NOT `"gps": "fuzzy"`. The `gps` field sets the GPS device path.

## Protocol Flow

1. Gateway connects, sends `version`
2. LNS responds with `router_config` containing `MuxTime`
3. GPS time derived from MuxTime, `ts_initServerTime()` initializes `ppsOffset = 0`
4. LNS sends periodic timesync messages with `gpstime`
5. `gpsOffset` established and continuously updated
6. Beacons and scheduled downlinks work

## Class B Beacon and Ping Slot Support

Class B beacons **work** in fuzzy PPS mode with deferred scheduling:

1. Beacon jobs are created only 5 seconds before TX (not minutes ahead)
2. This ensures `xtime` is calculated with current `gpsOffset`
3. Continuous `gpsOffset` updates track NTP drift for ping slots

**Validated:** Beacons received by end device, ping slot downlinks successful.

Key timing fixes:
- `TX_RADIO_LEAD` (20ms) guard for near-AIM_GAP edge timing
- Re-check TX window after timesync recalc
- `TIMESTAMPED` mode for beacons when PPS unavailable

## Deployment

Use the deploy script to build and deploy to MTCAP3 gateways:

```bash
# Deploy pre-built binary
./deploy-mtcap3.sh 172.16.33.111

# Build and deploy
./deploy-mtcap3.sh 172.16.33.111 --build
```

### Gateway Paths Reference

| Item | Path |
|------|------|
| Station binary | `/opt/lora/station-sx1303` |
| Station config | `/opt/lora/station-sx1303.conf` |
| Init script | `/etc/init.d/lora-network-server` |
| Log file | `/var/log/lora-station.log` |

### Manual Deployment

```bash
# Stop service
sudo /etc/init.d/lora-network-server stop

# Replace binary
sudo mv /opt/lora/station-sx1303 /opt/lora/station-sx1303.backup
sudo cp station /opt/lora/station-sx1303
sudo chmod +x /opt/lora/station-sx1303

# Start service
sudo /etc/init.d/lora-network-server start

# Check logs
tail -f /var/log/lora-station.log
```

## Testing

Verified with:
- TTS (The Things Stack) - uses standard `MuxTime`, no server modifications needed
- MTCAP3 gateway in fuzzy mode without GPS/PPS
- xDot end device with Class B enabled (AT+DC=B, AT+PP=4)
- Successful beacon reception and beacon-lock
- Successful Class B ping slot downlinks (multiple consecutive)
- Successful Class C deterministic (CDC) downlinks

## Compatibility

Works with any LNS that sends `MuxTime` in `router_config`:
- The Things Stack (TTS)
- The Things Network (TTN) - to be tested
- ChirpStack
- Any standard LNS implementation

No server-side patches or extensions required.
