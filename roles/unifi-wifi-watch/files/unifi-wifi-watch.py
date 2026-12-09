#!/usr/bin/env python3
"""UniFi WiFi downlink watchdog.

Reads the UniFi controller's per-client 5-minute stats from its local Mongo,
writes them to the node_exporter textfile collector, and (when armed) reboots
the AP serving a client whose downlink has stalled.

The detection is deliberately narrow: the watched client must be sending
enough traffic to prove it is awake, must show a near-zero AP-to-client byte
ratio and a high retry ratio, and must fail ICMP from this host for several
consecutive checks. A healthy link, an idle client, or a client on another AP
never matches. The AP is the client's current uplink, so the watchdog follows
the client across the house.
"""

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CONFIG_PATH = "/etc/unifi-wifi-watch/config.json"
PROM_FILE = "unifi_wifi_watch.prom"

# Mongo shell helper: time values are BSON Long objects in the controller DB.
# This shell returns an empty string for String(Long), so the object's toNumber()
# (and a Date's getTime()) must be used. Keeps the JSON output free of
# ISODate/NumberLong wrappers so Python can parse it.
MS_FN = (
    "function ms(v){"
    "if(v===null||v===undefined)return 0;"
    "if(typeof v==='number')return v;"
    "if(typeof v.toNumber==='function')return v.toNumber();"
    "if(typeof v.getTime==='function')return v.getTime();"
    "return NumberLong(String(v)).toNumber();}"
)


def log(message):
    print(time.strftime("%Y-%m-%dT%H:%M:%S%z") + " " + message, flush=True)


def load_config(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def mongo_json(cfg, database, script):
    docker = shutil.which("docker")
    if not docker:
        raise RuntimeError("docker not found")
    command = [
        docker,
        "exec",
        cfg["container"],
        "mongo",
        "--port",
        str(cfg["mongo_port"]),
        database,
        "--quiet",
        "--eval",
        script,
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=25)
    if result.returncode != 0:
        raise RuntimeError(f"mongo query failed: {result.stderr.strip()[:300]}")
    text = result.stdout.strip()
    if not text or text == "null":
        return None
    return json.loads(text)


def query_user(cfg):
    mac = cfg["client_mac"]
    script = (
        MS_FN
        + f'var d=db.user.findOne({{mac:"{mac}"}});'
        + 'if(!d){print("null")}else{print(JSON.stringify({'
        + 'last_ip:d.last_ip||"",last_seen:ms(d.last_seen||0),'
        + 'last_uplink_mac:d.last_uplink_mac||"",'
        + 'last_uplink_name:d.last_uplink_name||""}))}'
    )
    return mongo_json(cfg, cfg["db"], script)


def query_stats(cfg):
    mac = cfg["client_mac"]
    script = (
        MS_FN
        + f'var d=db.stat_5minutes.find({{user:"{mac}"}}).sort({{time:-1}}).limit(1).toArray()[0];'
        + 'if(!d){print("null")}else{print(JSON.stringify({'
        + 'time:ms(d.time),aps:d["x-set-ap_macs"]||[],'
        + 'rx_bytes:d.rx_bytes||0,tx_bytes:d.tx_bytes||0,'
        + 'rx_packets:d.rx_packets||0,tx_packets:d.tx_packets||0,'
        + 'tx_attempts:d.wifi_tx_attempts||0,tx_retries:d.tx_retries||0,'
        + 'tx_dropped:d.wifi_tx_dropped||0,signal:d.signal||0}))}'
    )
    return mongo_json(cfg, cfg["stat_db"], script)


def query_ap(cfg, ap_mac):
    script = (
        f'var d=db.device.findOne({{mac:"{ap_mac}"}});'
        + 'print(JSON.stringify({ip:(d&&d.ip)||"",name:(d&&d.name)||""}));'
    )
    return mongo_json(cfg, cfg["db"], script) or {"ip": "", "name": ""}


def query_ssh_user(cfg):
    script = (
        'var d=db.setting.findOne({key:"mgmt"});'
        + 'print(JSON.stringify({u:(d&&d.x_ssh_username)||""}));'
    )
    return (mongo_json(cfg, cfg["db"], script) or {}).get("u", "")


def ping(ip, count, timeout):
    ping_bin = shutil.which("ping")
    if not ip or not ping_bin:
        return False
    try:
        result = subprocess.run(
            [ping_bin, "-c", str(count), "-W", str(timeout), ip],
            capture_output=True,
            text=True,
            timeout=count * (timeout + 2) + 2,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def select_ap(cfg, user, stats):
    if not stats:
        return None
    aps = stats.get("aps", [])
    if not aps:
        return None
    current = (user or {}).get("last_uplink_mac", "")
    if current and current in aps:
        ap_mac = current
    elif len(aps) == 1:
        ap_mac = aps[0]
    else:
        return None
    allowed = cfg.get("allowed_aps") or []
    if allowed and ap_mac not in allowed:
        return None
    return ap_mac


def evaluate(cfg, stats, ap_mac, ping_ok, now):
    if not stats:
        return False, "no stats"
    if not ap_mac:
        return False, "no AP selected"
    age = now - (stats["time"] / 1000.0)
    if age > cfg["stats_max_age_seconds"]:
        return False, f"stats age {age:.0f}s > {cfg['stats_max_age_seconds']}s"
    if ap_mac not in stats["aps"]:
        return False, "client not on selected AP"
    rx = float(stats["rx_bytes"])
    tx = float(stats["tx_bytes"])
    attempts = float(stats["tx_attempts"])
    retries = float(stats["tx_retries"])
    if rx < cfg["rx_min_bytes"]:
        return False, f"rx {rx:.0f} < {cfg['rx_min_bytes']}"
    if attempts < cfg["tx_attempts_min"]:
        return False, f"tx attempts {attempts:.0f} < {cfg['tx_attempts_min']}"
    tx_ratio = tx / rx if rx else 1.0
    retry_ratio = retries / attempts if attempts else 1.0
    if tx_ratio > cfg["tx_ratio_max"]:
        return False, f"downlink ratio {tx_ratio:.3f} > {cfg['tx_ratio_max']}"
    if retry_ratio < cfg["retry_ratio_max"]:
        return False, f"retry ratio {retry_ratio:.3f} < {cfg['retry_ratio_max']}"
    if ping_ok:
        return False, "icmp ok"
    return True, (
        f"downlink stall: rx={rx:.0f} tx={tx:.0f} "
        f"tx_ratio={tx_ratio:.3f} retries={retry_ratio:.3f} icmp=fail"
    )


def fmt(value):
    if isinstance(value, float):
        if value != value:
            return "0"
        text = f"{value:.6f}".rstrip("0").rstrip(".")
        return text or "0"
    return str(int(value))


def prom_line(name, labels, value):
    if labels:
        label_text = ",".join(
            f'{key}={json.dumps(str(label_value))}' for key, label_value in labels.items()
        )
        return f"{name}{{{label_text}}} {value}"
    return f"{name} {value}"


def write_metrics(cfg, lines):
    directory = Path(cfg["textfile_dir"])
    directory.mkdir(parents=True, exist_ok=True)
    final = directory / PROM_FILE
    temp = directory / f".{PROM_FILE}.{os.getpid()}.tmp"
    temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(temp, 0o644)
    os.replace(temp, final)


def read_int(path, default=0):
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return default


def write_int(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(int(value)), encoding="utf-8")


def read_reboots_today(state_dir, today):
    try:
        data = json.loads((state_dir / "reboots_today").read_text())
        if data.get("date") == today:
            return int(data.get("count", 0))
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return 0


def bump_reboots_today(state_dir, today):
    count = read_reboots_today(state_dir, today) + 1
    (state_dir / "reboots_today").write_text(
        json.dumps({"date": today, "count": count}), encoding="utf-8"
    )
    return count


def notify_ha(cfg, message, event):
    url = cfg.get("ha_webhook_url", "")
    if not url:
        return
    payload = json.dumps({"message": message, "event": event}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=cfg.get("ha_webhook_timeout", 3)) as response:
            response.read(100)
    except Exception as exc:  # noqa: BLE001
        # Do not log the URL: it carries the local-only webhook id.
        log(f"HA notification failed: {type(exc).__name__}")


def reboot_ap(cfg, ap_ip):
    user = query_ssh_user(cfg)
    if not user:
        raise RuntimeError("controller has no AP SSH user")
    ssh = shutil.which("ssh")
    key = cfg.get("ssh_key", "")
    if not ssh:
        raise RuntimeError("ssh not installed")
    if not key or not Path(key).exists():
        raise RuntimeError("AP SSH key is not installed")
    command = [
        ssh,
        "-i",
        key,
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "ConnectTimeout=10",
        f"{user}@{ap_ip}",
        "reboot",
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=cfg["reboot_timeout_seconds"],
    )
    output = (result.stdout + result.stderr).strip().replace("\n", " ")[:300]
    return result.returncode, output


def run(cfg):
    now = time.time()
    now_int = int(now)
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    state_dir = Path(cfg["state_dir"])
    state_dir.mkdir(parents=True, exist_ok=True)
    failed_path = state_dir / "failed_checks"
    previous_failed = read_int(failed_path, 0)
    failed = previous_failed

    up = 1
    user = {}
    stats = None
    ap_mac = None
    ap_ip = ""
    ap_name = ""
    ap_up = 0
    stalled = False
    reason = "not evaluated"

    try:
        user = query_user(cfg) or {}
        stats = query_stats(cfg)
        ap_mac = select_ap(cfg, user, stats)
        if ap_mac:
            ap = query_ap(cfg, ap_mac) or {}
            ap_ip = ap.get("ip", "")
            ap_name = ap.get("name", "") or user.get("last_uplink_name", "") or ap_mac
    except Exception as exc:  # noqa: BLE001
        up = 0
        reason = f"controller query failed: {exc}"
        log(reason)

    if up:
        if ap_ip:
            ap_up = 1 if ping(ap_ip, 1, 1) else 0
        client_ip = user.get("last_ip", "")
        ping_ok = ping(client_ip, cfg["ping_count"], cfg["ping_timeout"]) if client_ip else False
        stalled, reason = evaluate(cfg, stats, ap_mac, ping_ok, now)
        if not client_ip and stats:
            stalled = False
            reason = "client has no ip"
        if stalled:
            failed = min(previous_failed + 1, 999)
        else:
            failed = 0
        if failed != previous_failed:
            write_int(failed_path, failed)
        if previous_failed and not failed:
            log(f"downlink healthy again after {previous_failed} stalled check(s)")
            notify_ha(
                cfg,
                f"Downlink recovered on {ap_name or 'the AP'} after {previous_failed} stalled check(s).",
                "recovered",
            )

    if up and stalled and failed >= cfg["fail_threshold"]:
        if not cfg["reboot_enabled"]:
            if failed == cfg["fail_threshold"]:
                message = (
                    f"Downlink stall on {ap_name or 'the AP'} ({ap_ip or 'no ip'}): "
                    f"{reason}. Reboot disabled (dry-run)."
                )
                log(message)
                notify_ha(cfg, message, "stalled")
        elif not ap_ip or not ap_up:
            if failed == cfg["fail_threshold"]:
                message = (
                    f"Downlink stall on {ap_name or 'the AP'} ({ap_ip or 'no ip'}): "
                    f"{reason}. AP is not reachable, not rebooting."
                )
                log(message)
                notify_ha(cfg, message, "stalled")
        else:
            last = read_int(state_dir / "last_reboot", 0)
            count = read_reboots_today(state_dir, today)
            cooldown = int(cfg["reboot_cooldown_seconds"])
            if last and now_int - last < cooldown:
                remaining = cooldown - (now_int - last)
                if failed == cfg["fail_threshold"] or failed % 5 == 0:
                    log(f"{reason}; reboot cooldown active ({remaining}s left)")
            elif count >= int(cfg["reboot_max_per_day"]):
                if failed == cfg["fail_threshold"] or failed % 5 == 0:
                    log(
                        f"{reason}; daily reboot limit reached "
                        f"({count}/{cfg['reboot_max_per_day']})"
                    )
            else:
                try:
                    rc, output = reboot_ap(cfg, ap_ip)
                    message = (
                        f"Rebooted {ap_name} ({ap_ip}) after a downlink stall: "
                        f"{reason} (rc={rc})."
                    )
                    log(message + f" {output}")
                    notify_ha(cfg, message, "reboot")
                except Exception as exc:  # noqa: BLE001
                    message = f"Reboot of {ap_name or 'the AP'} ({ap_ip or 'no ip'}) failed: {exc}"
                    log(message)
                    notify_ha(cfg, message, "reboot_failed")
                write_int(state_dir / "last_reboot", now_int)
                write_int(
                    state_dir / "reboot_total",
                    read_int(state_dir / "reboot_total", 0) + 1,
                )
                bump_reboots_today(state_dir, today)
                failed = 0
                write_int(failed_path, 0)

    labels = {"mac": cfg["client_mac"], "ssid": cfg["client_ssid"]}
    lines = [
        "# HELP unifi_wifi_watch_up 1 if the controller Mongo queries succeeded.",
        "# TYPE unifi_wifi_watch_up gauge",
        f"unifi_wifi_watch_up {up}",
        "# HELP unifi_wifi_watch_last_run_timestamp_seconds Unix time of this watchdog run.",
        "# TYPE unifi_wifi_watch_last_run_timestamp_seconds gauge",
        f"unifi_wifi_watch_last_run_timestamp_seconds {now_int}",
        "# HELP unifi_wifi_watch_reboot_enabled 1 if automatic AP reboots are armed.",
        "# TYPE unifi_wifi_watch_reboot_enabled gauge",
        f"unifi_wifi_watch_reboot_enabled {1 if cfg['reboot_enabled'] else 0}",
        "# HELP unifi_wifi_watch_failed_checks Consecutive confirmed-stall checks.",
        "# TYPE unifi_wifi_watch_failed_checks gauge",
        f"unifi_wifi_watch_failed_checks {failed}",
        "# HELP unifi_wifi_watch_reboot_total Automatic AP reboots issued by this watchdog.",
        "# TYPE unifi_wifi_watch_reboot_total counter",
        f"unifi_wifi_watch_reboot_total {read_int(state_dir / 'reboot_total', 0)}",
        "# HELP unifi_wifi_watch_reboots_today Automatic AP reboots issued today.",
        "# TYPE unifi_wifi_watch_reboots_today gauge",
        f"unifi_wifi_watch_reboots_today {read_reboots_today(state_dir, today)}",
        "# HELP unifi_wifi_watch_last_reboot_timestamp_seconds Unix time of the last automatic AP reboot (0 if never).",
        "# TYPE unifi_wifi_watch_last_reboot_timestamp_seconds gauge",
        f"unifi_wifi_watch_last_reboot_timestamp_seconds {read_int(state_dir / 'last_reboot', 0)}",
        "# HELP unifi_wifi_watch_stalled Whether the watched client looks downlink-stalled.",
        "# TYPE unifi_wifi_watch_stalled gauge",
        prom_line("unifi_wifi_watch_stalled", {**labels, "ap": ap_name}, 1 if stalled else 0),
    ]
    if up and ap_ip:
        lines += [
            "# HELP unifi_wifi_watch_ap_up Whether the target AP answered ICMP.",
            "# TYPE unifi_wifi_watch_ap_up gauge",
            prom_line(
                "unifi_wifi_watch_ap_up",
                {"ap": ap_name, "ip": ap_ip, "ap_mac": ap_mac or ""},
                ap_up,
            ),
        ]
    if stats:
        age = now - (stats["time"] / 1000.0)
        rx = float(stats["rx_bytes"])
        tx = float(stats["tx_bytes"])
        attempts = float(stats["tx_attempts"])
        retries = float(stats["tx_retries"])
        tx_ratio = tx / rx if rx else 1.0
        retry_ratio = retries / attempts if attempts else 1.0
        client_labels = {
            "mac": cfg["client_mac"],
            "hostname": cfg["client_name"],
            "ssid": cfg["client_ssid"],
            "ip": user.get("last_ip", ""),
            "ap": ap_name,
            "ap_mac": ap_mac or "",
        }
        lines += [
            "# HELP unifi_wifi_watch_client_info Watched client identity.",
            "# TYPE unifi_wifi_watch_client_info gauge",
            prom_line("unifi_wifi_watch_client_info", client_labels, 1),
            "# HELP unifi_wifi_watch_client_stats_age_seconds Age of the latest 5-minute stats bucket.",
            "# TYPE unifi_wifi_watch_client_stats_age_seconds gauge",
            f"unifi_wifi_watch_client_stats_age_seconds {age:.0f}",
        ]
        for name, help_text, value in [
            (
                "unifi_wifi_watch_client_rx_bytes",
                "Client-to-AP bytes in the latest 5-minute bucket.",
                stats["rx_bytes"],
            ),
            (
                "unifi_wifi_watch_client_tx_bytes",
                "AP-to-client bytes in the latest 5-minute bucket.",
                stats["tx_bytes"],
            ),
            (
                "unifi_wifi_watch_client_rx_packets",
                "Client-to-AP packets in the latest 5-minute bucket.",
                stats["rx_packets"],
            ),
            (
                "unifi_wifi_watch_client_tx_packets",
                "AP-to-client packets in the latest 5-minute bucket.",
                stats["tx_packets"],
            ),
            (
                "unifi_wifi_watch_client_tx_attempts",
                "AP tx attempts to the client in the latest 5-minute bucket.",
                stats["tx_attempts"],
            ),
            (
                "unifi_wifi_watch_client_tx_retries",
                "AP tx retries to the client in the latest 5-minute bucket.",
                stats["tx_retries"],
            ),
            (
                "unifi_wifi_watch_client_tx_dropped",
                "AP tx drops to the client in the latest 5-minute bucket.",
                stats["tx_dropped"],
            ),
            (
                "unifi_wifi_watch_client_signal_dbm",
                "Client signal in the latest 5-minute bucket.",
                stats["signal"],
            ),
        ]:
            lines += [
                f"# HELP {name} {help_text}",
                f"# TYPE {name} gauge",
                prom_line(name, labels, fmt(value)),
            ]
        lines += [
            "# HELP unifi_wifi_watch_client_downlink_ratio AP-to-client bytes divided by client-to-AP bytes.",
            "# TYPE unifi_wifi_watch_client_downlink_ratio gauge",
            prom_line("unifi_wifi_watch_client_downlink_ratio", labels, fmt(tx_ratio)),
            "# HELP unifi_wifi_watch_client_tx_retry_ratio AP tx retries divided by tx attempts.",
            "# TYPE unifi_wifi_watch_client_tx_retry_ratio gauge",
            prom_line("unifi_wifi_watch_client_tx_retry_ratio", labels, fmt(retry_ratio)),
        ]
    write_metrics(cfg, lines)
    return 0


def self_test():
    cfg = {
        "client_mac": "5c:e9:1e:be:19:08",
        "allowed_aps": [],
        "rx_min_bytes": 100000,
        "tx_ratio_max": 0.05,
        "retry_ratio_max": 0.30,
        "tx_attempts_min": 20,
        "stats_max_age_seconds": 900,
    }
    now = time.time()
    target = "b4:fb:e4:c6:e9:98"
    cases = [
        (
            "stalled",
            {
                "time": int(now * 1000),
                "aps": [target],
                "rx_bytes": 584896,
                "tx_bytes": 1659,
                "tx_attempts": 82,
                "tx_retries": 61,
            },
            False,
            True,
        ),
        (
            "healthy",
            {
                "time": int(now * 1000),
                "aps": [target],
                "rx_bytes": 3580190,
                "tx_bytes": 1597203,
                "tx_attempts": 4598,
                "tx_retries": 178,
            },
            True,
            False,
        ),
        (
            "idle",
            {
                "time": int(now * 1000),
                "aps": [target],
                "rx_bytes": 5000,
                "tx_bytes": 800,
                "tx_attempts": 15,
                "tx_retries": 5,
            },
            False,
            False,
        ),
        (
            "other-ap",
            {
                "time": int(now * 1000),
                "aps": ["74:ac:b9:26:7b:d8"],
                "rx_bytes": 584896,
                "tx_bytes": 1659,
                "tx_attempts": 82,
                "tx_retries": 61,
            },
            False,
            False,
        ),
        (
            "stale",
            {
                "time": int((now - 3600) * 1000),
                "aps": [target],
                "rx_bytes": 584896,
                "tx_bytes": 1659,
                "tx_attempts": 82,
                "tx_retries": 61,
            },
            False,
            False,
        ),
        ("no-stats", None, False, False),
    ]
    failures = 0
    for name, stats, ping_ok, expected in cases:
        got, reason = evaluate(cfg, stats, target, ping_ok, now)
        status = "PASS" if got == expected else "FAIL"
        if got != expected:
            failures += 1
        print(f"{status} {name}: stalled={got} expected={expected} ({reason})")
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=CONFIG_PATH)
    parser.add_argument("--dry-run", action="store_true", help="never reboot")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    cfg = load_config(args.config)
    if args.dry_run:
        cfg["reboot_enabled"] = False
    state_dir = Path(cfg["state_dir"])
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / "lock", "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("another instance is running; skipping")
            return 0
        return run(cfg)


if __name__ == "__main__":
    sys.exit(main())
