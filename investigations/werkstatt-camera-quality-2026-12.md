# Werkstatt camera quality investigation

Date: 2026-12-19. Context: the consolidation plan still carried a 2026-10-09 note that Frigate reported `werkstatt` as `poor` (~5 fps), and that the 2026-10-08 router site survey found the shop floor 10–25 dB weaker than the Treppenhaus uplink. The question was whether to move/add an access point or reduce the camera stream resolution/bitrate.

## Conclusion

No change is required. On 2026-12-19 Frigate reports the `werkstatt` camera as `excellent` at 5.1 fps with no skipped frames, reconnects, or stalls in the last hour. The stream is direct over Tailscale at 14 ms, and the shop Pi has low load, normal temperature, and a strong 2.4 GHz client link.

## Evidence (2026-12-19)

Frigate `GET /api/stats` on `opus`:

| Field | `werkstatt` | `printer` |
| --- | --- | --- |
| `connection_quality` | `excellent` | `fair` |
| `camera_fps` | 5.1 | 3.1 |
| `expected_fps` | 5 | 5 |
| `process_fps` | 5.1 | 3.1 |
| `detection_fps` | 3.7 | 0.0 |
| `skipped_fps` | 0.0 | 0.0 |
| `reconnects_last_hour` | 0 | 0 |
| `stalls_last_hour` | 0 | 0 |
| `ffmpeg_cpu` / `capture_cpu` / `detect_cpu` | 3.2 / 2.4 / 5.0 | 2.0 / 0.7 / 1.1 |

Other live checks:

- `opus`: load average 1.40 / 1.18 / 1.05, Frigate container healthy; Tailscale reports `shop` as `active; direct 91.23.39.145:41642`, and `tailscale ping shop` returns a 14 ms pong.
- `shop`: uptime 21h58, load average 0.06 / 0.17 / 0.23, `vcgencmd measure_temp` 37.0 °C, `vcgencmd get_throttled` `0x0`. `mediamtx` is active; the Pi camera process is using ~3% CPU.
- `shop` WiFi client link: 2.4 GHz, signal -56 dBm, rx 65.0 Mbit/s / tx 72.2 Mbit/s. This is the Pi-to-router link, not the router's upstream STA link.
- `shop` mediamtx configuration: `rpiCameraWidth: 1640`, `rpiCameraHeight: 1232`, `rpiCameraFPS: 2`, `rpiCameraBitrate: 1000000`, `rpiCameraIDRPeriod: 10`, `rpiCameraExposure: long`, `rpiCameraGain: 40`, `rpiCameraDenoise: "cdn_hq"`; RTSP on `:8554`; the API and metrics listeners are disabled.

## What changed since the old `poor` report

Commit `65d7f5d` (2026-12-07, “Give the shop camera a keyframe every five seconds”) set `rpiCameraIDRPeriod: 10`. With the 2 fps camera stream and the old default of 60 frames, keyframes appeared only every 30 seconds; Frigate's ffmpeg probe could time out, and after long publisher uptime new readers got no decodable stream (the commit records 94 reconnects/hour and `camera_fps 0`). The five-second IDR interval keeps the stream recoverable across reconnects and matches the current stable stats.

The 2026-10-08 `shop-router` survey still shows the router's upstream STA link is weaker on the shop floor than in the Treppenhaus (`survey.csv`: “Bisheriger Standort” about -71.5 dBm / SNR 19 dB versus “Treppenhaus” about -54.8 dBm / SNR 35 dB). That is a real RF margin limitation, but it is not degrading the current `werkstatt` stream: the Tailscale path is direct rather than relayed, and Frigate records no reconnects or stalls.

## If quality degrades again

Check `reconnects_last_hour`, `stalls_last_hour`, `camera_fps`, and `skipped_fps` in Frigate `/api/stats` first; check `journalctl -u mediamtx` and the shop Pi's WiFi signal/load; check `tailscale status` for a relayed path. If the router uplink is again the bottleneck, consider relocating/adding an access point before lowering camera resolution or bitrate, since the current 1640×1232, 2 fps, 1 Mbps stream leaves little to gain while the direct path is healthy.

The `printer` camera is separate: it reports `fair` at about 3.1 fps because go2rtc transcodes its MJPEG stream to H.264 on `pascal` (a Pi 3); it has no reconnects or stalls and was not changed by this investigation.
