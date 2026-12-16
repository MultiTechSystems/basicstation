# GPS/PPS Recovery for SX1302/SX1303

This document describes the GPS/PPS recovery feature for SX1302/SX1303 gateways.

## Overview

This feature improves timing reliability by detecting and recovering from GPS/PPS synchronization issues on SX1302/SX1303 hardware. It also provides LNS control over GPS functionality via the `gps_enable` field in `router_config`.

## Features

### 1. GPS Control via LNS (`gps-conf`)

The LNS can enable or disable GPS processing via the `gps_enable` field in `router_config`:

```json
{
  "msgtype": "router_config",
  "gps_enable": false,
  ...
}
```

**Feature Flag:** `gps-conf` - Indicates station supports LNS-controlled GPS enable/disable.

**Use Cases:**
- Disable GPS when hardware issues are detected
- Reduce power consumption when GPS is not needed
- Troubleshoot timing issues by isolating GPS from PPS

**Behavior:**
- When disabled: GPS device connection is stopped, no NMEA parsing
- PPS processing continues based on HAL availability (independent of GPS)
- Station logs: `"GPS disabled by LNS via router_config"`

### 2. Session Change Detection (Slave Restart)

When a slave process restarts (session ID changes), the station detects this and resets timing state:

- Detects session change via `ral_xtime2sess()` comparison
- Resets drift statistics for affected txunit
- For primary slave (txunit 0): resets PPS/GPS sync state entirely
- Logs: `"Primary slave restarted - PPS/GPS sync reset, will re-acquire"`

This prevents timing errors caused by comparing xtimes from different sessions.

### 3. PPS Reset Recovery (SX1302/SX1303 only)

When the PPS (Pulse Per Second) signal is lost for an extended period, the station will attempt to recover by resetting the GPS synchronization:

- **Detection**: If PPS is lost for more than 90 seconds (`NO_PPS_RESET_THRES`)
- **Recovery**: Reset GPS synchronization by calling `sx1302_gps_enable(false)` then `sx1302_gps_enable(true)`
- **Retry**: Attempt reset every 5 seconds until recovery
- **Failsafe**: Force restart if GPS cannot recover after 6 reset attempts (`NO_PPS_RESET_FAIL_THRES`)

### 2. Excessive Clock Drift Detection

When the clock drift between MCU and SX130X cannot stabilize:

- **Detection**: Track consecutive excessive drift measurements
- **Tolerance**: Allow up to 2 × QUICK_RETRIES (6) attempts before increasing threshold
- **Failsafe**: Force restart after 5 × QUICK_RETRIES (15) consecutive failures

## Configuration

The following thresholds are defined in `src/timesync.c`:

| Define | Value | Description |
|--------|-------|-------------|
| `NO_PPS_RESET_THRES` | 90 | Seconds without PPS before attempting reset |
| `NO_PPS_RESET_FAIL_THRES` | 6 | Maximum reset attempts before restart |
| `QUICK_RETRIES` | 3 | Base retry count for drift detection |

## Compatibility

- **Hardware**: SX1302/SX1303 gateways only (guarded by `CFG_sx1302` or `CFG_gps_recovery`)
- **HAL**: Compatible with lora-net/sx1302_hal (uses `sx1302_gps_enable()` function)
- **Simulation**: testsim1302/testms1302 variants use `CFG_gps_recovery` with a mock
- **SX1301**: No changes - existing behavior preserved

## Use Cases

This feature is particularly useful in environments where:

1. GPS signal may be temporarily obstructed
2. GPS antenna connections are intermittent
3. The gateway operates in conditions with variable GPS reception
4. Long-running deployments where GPS synchronization may drift

## Behavior

### Normal Operation
- PPS pulses are tracked and used for precise timing
- Clock drift is monitored and compensated

### PPS Loss Detection
```
[SYN:XDEBUG] PPS: Rejecting PPS (xtime/pps_xtime spread): ...
```

### GPS Reset Attempt (SX1302/SX1303)
When PPS is lost for >90 seconds, the station attempts to reset GPS synchronization.

### Recovery Failure
```
[SYN:CRITICAL] XTIME/PPS out-of-sync need restart, forcing reset
```
Station exits to allow external process manager to restart.

### Excessive Drift Failure
```
[SYN:CRITICAL] Clock drift could not recover, forcing reset
```
Station exits after 15 consecutive drift failures.

## Implementation Details

### Source Files

- `src/timesync.c` - PPS recovery, session detection, drift monitoring
- `src/s2e.c` - `gps_enable` field parsing from router_config
- `src-linux/sys_linux.c` - GPS device control, `gps-conf` feature flag

### Key Changes

1. Added `loragw_sx1302.h` include for `sx1302_gps_enable()`
2. Added session change detection via `ral_xtime2sess()` comparison
3. Added static variables to track reset state
4. Added PPS reset logic in the PPS rejection path
5. Added excessive drift exit after threshold exceeded
6. Added `gps_enable` field parsing in `handle_router_config()`
7. Added `sys_setGPSEnabled()` for LNS GPS control

### router_config Fields

| Field | Type | Description |
|-------|------|-------------|
| `gps_enable` | boolean | Enable/disable GPS processing (default: current state) |

## Fuzzy PPS Mode (NTP-Only Gateways)

For gateways without GPS/PPS hardware, Fuzzy PPS mode enables Class B operation using NTP-synchronized time.

### Configuration

Enable in `station.conf`:

```json
{
  "station_conf": {
    "pps": "fuzzy"
  }
}
```

**Important:** Use `"pps": "fuzzy"`, not `"gps": "fuzzy"`. The `gps` field sets the GPS device path.

### How It Works

1. **MuxTime starts the sync**: When `router_config` carries `MuxTime`, station sets `ppsOffset=0` and starts sending timesync requests to the LNS (`ts_initServerTime`). The GPS time derived from `MuxTime` in `s2e.c` is passed in but not used: `gpsOffset` is not set from `MuxTime`.

2. **Round-trip timesync with the LNS**: Station sends `{"msgtype":"timesync","txtime":...}` (protobuf `MSG_TIMESYNC` in NS-GW mode) every 71 ms (`TIMESYNC_LNS_RETRY`), up to 10 per volley (`TIMESYNC_LNS_BURST`), then pauses 5 s (`TIMESYNC_LNS_PAUSE`). It applies the first reply whose round trip is under 2 s. It maps the concentrator `xtime` at the midpoint of the round trip to the LNS `gpstime` (`ts_processTimesyncLns` → `ts_setTimesyncLns`), which sets both `gpsOffset` and the reference point for GPS time conversions. If the reply arrives before the first MCU/SX130X sync (common: the concentrator takes a few seconds to start), it is stored with the time of its round-trip midpoint. On that sync, the stored `gpstime` is advanced by the time elapsed since then and applied.

3. **Periodic refresh**: Once `gpsOffset` is set, the burst stops. GPS time conversions only accept the sync point for `PPS_VALID_INTV` (10 min), and fuzzy mode has no PPS to renew it. So when the last sync is older than `TIMESYNC_FUZZY_REFRESH` (default 5 min), station sends one timesync request every `TIMESYNC_LNS_PAUSE` (5 s) until a reply is applied. The timer checks every 5 s, so a refresh starts up to 5 s late. A refresh at or above `PPS_VALID_INTV` falls back to half of it. Set it in `station_conf`, e.g. `"TIMESYNC_FUZZY_REFRESH": "2m"`. A timesync the LNS sends on its own with `xtime` and `gpstime` (`ts_setTimesyncLns`, e.g. ChirpStack Gateway Bridge `timesync_interval`) also renews the sync point and postpones the next refresh.

4. **Reconnects restart the sync**: On every reconnect, `router_config` resets the sync (`ts_iniTimesync`) and steps 1–2 run again.

5. **Deferred beacon scheduling**: Beacon jobs are created only 5 seconds before TX (not minutes ahead), so `xtime` is calculated with the latest `gpsOffset`.

6. **TIMESTAMPED TX mode**: Beacons use `TIMESTAMPED` mode (internal counter) instead of `ON_GPS` mode.

### Requirements

- LNS that sends `MuxTime` in `router_config` (standard for TTS, TTN, ChirpStack) and answers timesync requests
- LNS clock synchronized to GPS/UTC time. The gateway's own NTP time is not used to derive GPS time.
- No server-side patches or periodic LNS timesync required

### Supported Features

| Feature | Status | Notes |
|---------|--------|-------|
| Class B beacons | ✓ | Deferred scheduling for accuracy |
| Class B ping slots | ✓ | Full support |
| Class C deterministic (CDC) | ✓ | Absolute time scheduling |
| Class A | ✓ | No timing requirements |

### Limitations

- Accuracy is set by the timesync round trip. Station assumes the LNS stamped `gpstime` at the midpoint, so an asymmetric path is off by up to half the round trip (tens to hundreds of ms on cellular).
- Between syncs (5 min by default), error grows with the SX130X crystal drift.
- Each refresh is one timesync exchange: about 300–400 B on the backhaul with TLS, ~3 MB a month at the 5 min default.
- Not suitable for multi-gateway Class B deployments requiring GPS-level sync
- Round trips of 2 s or more are rejected. Station then keeps sending volleys of 10 requests every ~5.6 s until one succeeds, which costs backhaul data on slow links.

### Troubleshooting

**Logs to look for:**

```
[SYN:INFO] Fuzzy mode: initialized ppsOffset=0, waiting for timesync to establish gpsOffset
[SYN:DEBU] Timesync #N sent to server
[SYN:DEBU] Timesync #N sent to server (fuzzy refresh)
[SYN:INFO] Timesync with LNS - fuzzy PPS: tx/rx=0x...0x... xtime=0x... gpsOffset=0x...
[SYN:INFO] Server time sync: xtime=0x... gpstime=0x... ppsOffset=... gpsOffset=0x...
[SYN:INFO] Fuzzy mode: established gpsOffset from timesync on first MCU sync
[S2E:DEBU] Beacon deferred: ...s until TX, scheduling 5s ahead
[RAL:INFO] Beacon using TIMESTAMPED mode (no PPS)
```

The `first MCU sync` line appears only when the LNS reply arrives before the first MCU/SX130X sync.

**Common issues:**

| Symptom | Cause | Fix |
|---------|-------|-----|
| "Cannot convert GPS time - missing GPS time sync" | No timesync reply applied yet, or no `MuxTime` in `router_config` so sync never started | Check LNS connection and that it answers timesync |
| "last PPS sync to old" / "too old" | No timesync reply applied for 10 min: the LNS isn't answering, or every round trip is ≥ 2 s | Check LNS connection and backhaul latency |
| `Timesync #N sent` keeps climbing | Round trip ≥ 2 s, replies rejected | Check backhaul latency |
| Device not receiving beacons | Sync expired, or round-trip asymmetry too large | Check the rows above |

### Feature Flag

`pps-fuzzy` is not currently advertised: `startupMaster2` in `sys_linux.c` adds no fuzzy-mode flag via `rt_addFeature`. The LNS can't detect fuzzy mode from the `features` field.
