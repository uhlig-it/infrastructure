# OctoPrint migration — reflashing pascal

pascal runs OctoPi 1.0.x on Raspbian 11 (bullseye) with Python 3.9.2. OctoPrint 2.0.x still supports Python 3.9, but OctoPrint 2.1.x / 1.13.x (planned for 2027) requires Python 3.11–3.15, so pascal has to move off bullseye. The OctoPrint FAQ's recommended path is backup, flash a fresh OctoPi image, restore; this runbook turns that into the exact steps for pascal and records the host-local state that the playbooks do **not** recreate on a blank SD card.

State audited on 2026-12-17: Raspberry Pi 3 Model B Rev 1.2, 32-bit Raspbian 11, OctoPi 1.0.x, OctoPrint 2.0.3 in `/home/pi/oprint`, Python 3.9.2, WiFi `uhlig.shop` (wlan0 MAC `b8:27:eb:43:5f:be`, reserved `192.168.1.3` by the shop router), Logitech C270 webcam (USB serial `1A255C00`), only the bundled plugins (FileCheck, FirmwareCheck, PiSupport), printer currently off. The migration also drops the `pi` OS user: the new image's first user (UID 1000) is `suhlig`, created by Raspberry Pi Imager like every other fresh SD card.

## What the playbooks recreate

These come back from Ansible alone; nothing to copy off the old card.

| Component | Provisioned by | Notes |
| --- | --- | --- |
| Baseline (upgrades, journald, timezone, NTP, zsh/dotfiles, apt tools, unattended upgrades, hostname) | `playbooks/machines/pascal.yml` (`thorian93.main.*`, `suhlig.foundation.main`) | Run after the first boot (Imager creates `suhlig`). `minimal` runs a full apt upgrade; reboot if it pulled a new kernel, then re-run. |
| `log2ram` (`/var/log` in RAM, journald capped at 64M) | `suhlig.foundation.raspberry_pi` (pulls in `suhlig.foundation.log2ram`) via `playbooks/machines/pascal.yml` | Keeps log and journal writes off the SD card, same as the other Pis. |
| nginx reverse proxy (`/` → `127.0.0.1:5000`, `/webcam/` → `127.0.0.1:8080`), haproxy removal, legacy cert cleanup | `roles/octoprint` via `playbooks/machines/pascal.yml` | The OctoPrint service itself is not managed by this role. |
| go2rtc + static ffmpeg + config + systemd unit | `roles/go2rtc` + `inventory/host_vars/pascal.yml` | **Flash the 32-bit armhf OctoPi 1.1.0 image**; `go2rtc_ffmpeg_url` in host_vars is the armhf static build. If you choose arm64, update that URL to the arm64 static build first. |
| shop-health probe script, service and timer | `roles/shop-health` via `playbooks/machines/pascal.yml` | Needs `ping`; verify `shop_health{mode="lan"}` after a minute. |
| node_exporter, mountinfo_metric, `node-exp` user, `/var/lib/node_exporter` | `playbooks/fleet/metrics.yml` (`nodeexporters` group) | Run with `--limit pascal`; needs the vault's `node_exporter_password`. |
| CI deploy account `ci-deploy` and its key in `authorized_keys` | `playbooks/fleet/deploy_key.yml` | Run with `--limit pascal` after first boot. |
| Tailscale package install | `playbooks/fleet/tailscale.yml` | `tailscale_up_skip: true` fleet-wide, so this does **not** run `tailscale up`. |
| Tailscale tags and `svc:octoprint` publish | `playbooks/fleet/tailscale_tags.yml`, `playbooks/fleet/tailscale.yml --tags service` | Tags applied via API by hostname; service auto-approved for `tag:appliance`. |
| go2rtc stream, metrics scrape targets, Frigate `printer` source | Repo config (`host_vars/opus`, `roles/victoriametrics`) | Use `pascal.tailnet-204f.ts.net` / `pascal:9100`; no change needed if the node name stays `pascal`. |

## Host-local state to carry over

None of this is in Ansible, the vault, or the OctoPrint backup. Copy it off the old card or recreate it deliberately on the new one.

| Item | Where it lives now | Why it is not recreated | Action |
| --- | --- | --- | --- |
| Tailscale node identity | `/var/lib/tailscale/tailscaled.state` (root-only, secret — contains the node private key) | A fresh image generates a new node key and joins as a new machine (`pascal-1` if the old node still exists). | Copy it for Option A below, or delete the old node and join fresh for Option B. |
| OS user `suhlig` (UID 1000), passwordless sudo, SSH key | Created by Raspberry Pi Imager on the fresh SD card (same convention as `suhlig.foundation.local_user` on the other hosts) | Ansible's first playbook needs `ansible_user: suhlig` to exist; no infrastructure role creates OS users. | In Imager set username `suhlig` and your SSH public key. After boot verify `id -u suhlig` is `1000`; if `/etc/sudoers.d/suhlig` is missing, create it with `suhlig ALL=(ALL) NOPASSWD: ALL` (same as `local_user`). |
| `pi` OS user | OctoPi 1.0 image, `/home/pi`, `/boot/userconf.txt` | **Deliberately dropped.** OctoPi 1.1.0's `octoprint.service` runs as `User=1000`, its venv lives in `/opt/octopi/oprint`, and its first-boot `user-fix.service` rewrites the baked-in `pi` references in the sudoers files and scripts once the first user is renamed. The OctoPrint *web* login `pi` in `users.yaml` is separate from the OS user and survives the backup. | Do not create `pi`; let the image's first-boot user rename/fix run. Optionally delete the OctoPrint web login `pi` after restore. |
| WiFi SSID/PSK/country | `/etc/wpa_supplicant/wpa_supplicant.conf` (bullseye) | Bookworm drops wpa_supplicant; OctoPi 1.1.0 uses NetworkManager (`wifi.nmconnection`). The PSK is not in the repo. | Set WiFi in Raspberry Pi Imager (SSID `uhlig.shop`, PSK from the old file, country `GB`) or write `/boot/firmware/wifi.nmconnection`. The `wlan0` MAC is unchanged, so the router still reserves `192.168.1.3`. |
| System hostname | `/etc/hostname` currently `pascal.tailnet-204f.ts.net` | Fresh image defaults to `raspberrypi`/`octopi`; Tailscale and Frigate/HA depend on the name `pascal`. | Set hostname `pascal` in Imager (or `hostnamectl set-hostname pascal`) before `tailscale up`. |
| OctoPrint installation + Python venv | Old image: `/home/pi/oprint`; OctoPi 1.1.0: `/opt/octopi/oprint` with `/home/<firstuser>/oprint` as a symlink | Not installed by Ansible. | Comes from OctoPi 1.1.0 (Python 3.11). Use `/opt/octopi/oprint/bin/octoprint` (or the symlink `/home/suhlig/oprint/bin/octoprint`) after migration. Update OctoPrint to 2.0.3 before restoring the backup. |
| OctoPrint config, users, API key, printer profiles, uploads | Old: `/home/pi/.octoprint`; new: `/home/suhlig/.octoprint` (OctoPrint runs as UID 1000) | Not in Ansible. | Built-in backup/restore. The backup includes `config.yaml` (with `api.key` and the classicwebcam URLs), `users.yaml` (`fpu`, `pi`, `suhlig` — web logins, all admins), `printerProfiles`, `uploads/servo-holder.gcode`, and everything else in the base dir; default excludes are `generated`, `logs`, `watched`. There are no `/home/pi` paths in the OctoPrint data to rewrite. |
| OctoPrint systemd unit | Old: `User=pi`, `ExecStart=/home/pi/oprint/bin/octoprint ...`; OctoPi 1.1.0: `User=1000`, `ExecStart=/opt/octopi/oprint/bin/octoprint serve --host=${HOST} --port=${PORT}` | Provided by the image, not Ansible; `HOST=127.0.0.1`, `PORT=5000`; UID 1000 is `suhlig`. | Verify after flashing; if the new image binds differently or has no unit, recreate it to match (or adjust nginx). |
| OctoPi sudoers for OctoPrint's restart/shutdown buttons and user-fix | `/etc/sudoers.d/octoprint-service`, `octoprint-shutdown`, `/root/bin/user-fix` | Image writes them for `pi`; the first-boot `user-fix.service` rewrites them to the first user (`suhlig`) when the image is booted. | Let the first boot finish (it may reboot itself once), then verify both sudoers files start with `suhlig`, not `pi`. |
| Webcamd device pin | `/boot/octopi.txt` (on bookworm the boot files live under `/boot/firmware/`) | Host-local; OctoPi webcamd picks the first `/dev/video*` at daemon start and does not follow a renumbered camera. | Recreate `camera_usb_options="-r 640x480 -d /dev/v4l/by-id/usb-046d_0825_1A255C00-video-index0"`; the rest of the current file is stock (`enable_network_monitor=0`, `destination_host=192.168.1.1`). |
| SSH host keys | `/etc/ssh/ssh_host_*` | New image generates new ones. | Optional: copy them to avoid `known_hosts` warnings; otherwise run `ssh-keygen -R pascal.tailnet-204f.ts.net`. |
| HA OctoPrint integration config entry | Home Assistant `.storage/core.config_entries` (manual; re-add procedure below) | It points at `https://octoprint.tailnet-204f.ts.net` and uses the restored OctoPrint API key. | No change if the backup restores `api.key` and the node name is `pascal`; verify the integration loads and sensors update, or re-add it using [Home Assistant OctoPrint integration recovery](#home-assistant-octoprint-integration-recovery). |
| Frigate camera source | `inventory/host_vars/opus/main.yml` | Uses `rtsp://pascal.tailnet-204f.ts.net:8554/printer`. | No change if the node name is `pascal`; verify `camera_fps` > 0 after. |

Nothing else was found custom on the old instance (checked on 2026-12-17): no crontabs for the old `pi` or `suhlig` users, no custom udev rules, `/boot/config.txt` and `/boot/cmdline.txt` carry only stock OctoPi settings (the CSI camera settings are unused by the USB webcam), `/etc/default/tailscaled` is the package default (`PORT=41641`), and `/etc/machine-id` is not used by any service here.

## Before you wipe the old card

1. Create an OctoPrint backup and copy it off the Pi. There is no stored backup on pascal today (`/home/pi/.octoprint/data/backup` is empty). The old instance still runs as `pi`; use Settings → Backup → Create backup and download the zip, or run the CLI as `pi` and copy the file:
   ```
   sudo -u pi /home/pi/oprint/bin/octoprint plugins backup:backup --path /home/pi/octoprint-backup.zip
   ```
   Uploads and timelapse are included by default (current uploads are ~1.7 MB; timelapse is empty). Tick any exclude options off if you want them.
2. Copy these off the Pi to a safe place outside the repo (the Tailscale state is a secret; the WiFi PSK too):
   - `/var/lib/tailscale/tailscaled.state` (only needed for Option A below)
   - `/boot/octopi.txt`
   - the WiFi SSID/PSK from `/etc/wpa_supplicant/wpa_supplicant.conf`
   - optionally `/etc/ssh/ssh_host_*`
   - the OctoPrint backup zip
   Have your SSH public key ready for the Imager setup; the old card's `/home/suhlig/.ssh/authorized_keys` (keys `suhlig@lux`, `suhlig@lima`, `suhlig@iPhone`) shows what you used there, but the `suhlig` account itself is recreated by Imager, not copied.
3. Keep the old SD card intact until the new card is verified. Do not wipe it while setting up the new one.

## Flash the new card

1. Download **OctoPi 1.1.0**, 32-bit armhf (`octopi-bookworm-armhf-lite-1.1.0.zip`) to match `go2rtc_ffmpeg_url` in `inventory/host_vars/pascal.yml` and the current `arm_64bit=0`. If you choose the arm64 image instead, change `go2rtc_ffmpeg_url` to the arm64 static ffmpeg release before running the playbooks.
2. Write it to a fresh SD card with Raspberry Pi Imager and use Imager's customization for: hostname `pascal`, **username `suhlig`** (UID 1000; this replaces `pi`), a known password and your SSH public key, WiFi `uhlig.shop` with the PSK from the old card, country `GB`, timezone `Europe/Berlin`, and SSH enabled. Bookworm's NetworkManager does not read the old `wpa_supplicant.conf` or `octopi-wpa-supplicant.txt`; if Imager does not write the WiFi settings, create `/boot/firmware/wifi.nmconnection` as OctoPi 1.1.0 documents.
3. Boot it. On first boot Raspberry Pi OS applies the Imager user (renames the baked-in `pi` account to `suhlig`), and OctoPi's `user-fix.service` rewrites its `pi`-referencing sudoers and scripts before rebooting itself. Let that first boot finish (it may reboot once), then confirm it gets `192.168.1.3` (the router reservation keys off `wlan0` MAC `b8:27:eb:43:5f:be`), that `hostname` returns `pascal`, and that `id -u suhlig` is `1000`. SSH in as `suhlig`.

## First-boot checks and Ansible access

The `suhlig` account comes from Imager, like every other fresh SD card; `suhlig.foundation.main` later changes the shell to zsh and clones the dotfiles, but the account itself is not created by Ansible (and unlike `shop`/`pi5`, `playbooks/machines/pascal.yml` does not pass `github_user`, so the Imager SSH key is the bootstrap access). Check the image's first-boot fixup worked and the fleet's passwordless-sudo convention is present:

```
id -u suhlig                                  # 1000
getent passwd suhlig                          # home is /home/suhlig
sudo -n true && echo passwordless-sudo-ok    # else create /etc/sudoers.d/suhlig as in local_user
grep -E 'User=|ExecStart=' /etc/systemd/system/octoprint.service   # User=1000, /opt/octopi/oprint/...
sudo grep -R . /etc/sudoers.d/octoprint-service /etc/sudoers.d/octoprint-shutdown   # both must say suhlig
ls -l /home/suhlig/oprint /opt/octopi/oprint/bin/octoprint
getent passwd pi || true                      # should print nothing
```

If `sudo -n true` fails, add the same file the `local_user` role creates (`suhlig ALL=(ALL) NOPASSWD: ALL` in `/etc/sudoers.d/suhlig`, mode 0440, validated with `visudo -cf`). If the OctoPrint sudoers files still say `pi`, run `sudo /root/bin/user-fix` (and reboot) or rewrite the first column to `suhlig` by hand.

Run Ansible from the infrastructure repo (with the vault password available as usual), first with `ansible_host=192.168.1.3` because the name `pascal` does not resolve until Tailscale is up. Use the narrow playbooks, not `site.yml` (which would also touch Tailscale across the fleet):

```
ansible-playbook playbooks/machines/pascal.yml -e ansible_host=192.168.1.3
ansible-playbook playbooks/fleet/metrics.yml --limit pascal -e ansible_host=192.168.1.3
ansible-playbook playbooks/fleet/deploy_key.yml --limit pascal -e ansible_host=192.168.1.3
ansible-playbook playbooks/fleet/tailscale.yml --limit pascal --skip-tags service -e ansible_host=192.168.1.3
```

Reboot if the machine playbook updated the kernel, then re-run it. `--skip-tags service` installs Tailscale without trying to publish `svc:octoprint` before the node has joined.

## Tailscale identity: replacement, not an additional host

Tailscale's identity is the node key in `/var/lib/tailscale/tailscaled.state`, not the hostname. A pristine image gets a new key, joins as a new machine, and — because the old `pascal` entry still exists — becomes `pascal-1` with a new IP, no tag, and no service approval. `tailscale_tags.yml` matches devices by hostname (`tailscale_api.py find_device()`), so it would act on the old node. Choose one of these:

### Option A — restore the identity (recommended)

1. Before Tailscale joins (the install playbook above starts an unjoined `tailscaled`, or stop it first), stop the daemon and put the old state in place:
   ```
   sudo systemctl stop tailscaled
   sudo install -o root -g root -m 0600 /path/to/saved-tailscaled.state /var/lib/tailscale/tailscaled.state
   sudo systemctl start tailscaled
   ```
2. Verify the node resumed its identity: `tailscale status --json` should show `HostName: pascal`, `Tags: ["tag:appliance"]`, the same Tailscale IP `100.107.217.47`, and `KeyExpiry: null`, and no `pascal-1` should appear in the admin console.
3. Publish the service and confirm the tag:
   ```
   ansible-playbook playbooks/fleet/tailscale.yml --limit pascal --tags service
   ansible-playbook playbooks/fleet/tailscale_tags.yml -e '{"tailscale_tag_targets": ["pascal"]}'
   ```
   The tag run should report `unchanged`. Never boot the old card with the same state while the new one is live — two hosts with one node key fight over the node.

### Option B — new identity, delete the old node first

1. In the Tailscale admin console delete the old `pascal` machine before joining, so the name `pascal` is free and no extra host appears.
2. Confirm `hostname` is `pascal`, then join interactively:
   ```
   sudo tailscale up
   ```
   Complete the login URL as `suhlig`. Do **not** pass `--accept-routes` (pascal is on the shop LAN and must not hairpin it through `shop`), and do not pass `--advertise-tags`; tags are applied by the API.
3. If the node still came up as `pascal-1`, delete the stale old node and rename the new one first (`sudo tailscale set --hostname pascal`, or the admin console) so the API helper matches it. Then run `tailscale_tags.yml -e '{"tailscale_tag_targets": ["pascal"]}'` and `playbooks/fleet/tailscale.yml --limit pascal --tags service`.
4. A new `100.x` IP is harmless: Frigate (`rtsp://pascal.tailnet-204f.ts.net:8554/printer`), OctoPrint (`octoprint.tailnet-204f.ts.net`), HA's integration, and metrics (`pascal:9100`) all address the node by name.

Either option ends with `sudo tailscale serve status` showing `https://octoprint.tailnet-204f.ts.net (tailnet only) (svc:octoprint)` proxying to `http://127.0.0.1:8000`; the policy's `autoApprovers.services` already approves `svc:octoprint` for `tag:appliance`. If it is unapproved, clear and re-publish as in `docs/tailscale-identity-migration.md`.

## Restore OctoPrint and the webcam

1. The OctoPi 1.1.0 image ships an older OctoPrint. Update it to 2.0.3 **before** restoring the backup (OctoPrint cannot restore a newer configuration into an older version), from the web UI's Settings → Software Update, then confirm with `sudo -u suhlig /opt/octopi/oprint/bin/octoprint --version` (the `/home/suhlig/oprint/bin/octoprint` symlink works too).
2. Restore the backup from the web UI (Settings → Backup → Restore) or with OctoPrint stopped, as the `suhlig` user:
   ```
   sudo systemctl stop octoprint
   sudo -u suhlig /opt/octopi/oprint/bin/octoprint plugins backup:restore /path/to/octoprint-backup.zip
   sudo systemctl start octoprint
   ```
   The restored files land in `/home/suhlig/.octoprint` because OctoPrint now runs as UID 1000. Wait for the server restart and reload the browser. Confirm `fpu` and `suhlig` can log in, the API key is present for HA, `uploads/servo-holder.gcode` and the printer profiles are back, and the classic webcam settings still point at snapshot `http://127.0.0.1:8080/?action=snapshot` and stream `/webcam/?action=stream`. `users.yaml` also restores the OctoPrint web login `pi`; it is not the OS user — delete it in OctoPrint's user management if you want the name gone there too.
3. Check the OctoPrint unit binds as nginx expects and runs as `suhlig`:
   ```
   systemctl cat octoprint | grep -E 'HOST=|PORT=|User=|ExecStart='
   ss -ltnp | grep 5000
   ```
   Expected `HOST=127.0.0.1`, `PORT=5000`, `User=1000` (OctoPi 1.1.0 uses the UID, which is `suhlig`) and `ExecStart=/opt/octopi/oprint/bin/octoprint serve ...`. If the new image changed it, restore that unit (or adjust nginx, but the repo's `roles/octoprint` assumes `127.0.0.1:5000`). Also check `/etc/sudoers.d/octoprint-service` and `octoprint-shutdown` start with `suhlig` (the image's `user-fix` should have done this) if the restart/shutdown buttons are used.
4. Recreate the webcam device pin. OctoPi 1.1.0's webcamd reads `/boot/firmware/octopi.txt` first (falling back to `/boot/octopi.txt`); add:
   ```
   camera_usb_options="-r 640x480 -d /dev/v4l/by-id/usb-046d_0825_1A255C00-video-index0"
   ```
   Restart webcamd (`sudo systemctl restart webcamd`). If the camera was replaced, take the new by-id path from `ls /dev/v4l/by-id/`. The by-id path keeps the pin valid if USB re-enumeration renumbers `/dev/video*`.
5. Verify the camera chain end to end:
   ```
   ps -o cmd -C mjpg_streamer          # resolves to /dev/video1 (by-id link)
   curl -sS -o /tmp/s.jpg -w '%{http_code} %{size_download}\n' 'http://127.0.0.1:8080/?action=snapshot'
   curl -sS -o /tmp/f.jpg -w '%{http_code} %{size_download}\n' 'http://127.0.0.1:1984/api/frame.jpeg?src=printer'
   ```
   Both must be `200` with a non-empty JPEG.

## Verify the migration

On pascal:

```
id -u suhlig                          # 1000
getent passwd pi || true              # empty: the pi OS user is gone
systemctl is-active octoprint nginx webcamd go2rtc node_exporter shop-health.timer tailscaled
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5000/     # 302
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/     # 302
tailscale status
sudo tailscale serve status
```

From the tailnet:

- `curl -fsSI https://octoprint.tailnet-204f.ts.net/` → `302` (the login page is reachable).
- Frigate `/api/stats` shows `cameras.printer.camera_fps` > 0; HA `camera.printer` is `recording` and Frigate has no repeated ffmpeg errors.
- HA's OctoPrint integration loads with the restored API key; the printer shows whatever OctoPrint reports (offline while the printer is powered off).
- VictoriaMetrics sees `up{instance="pascal:9100"} == 1`, and `shop_health{mode="lan"}` appears after the first minute — confirming `node_exporter`, its basic-auth config, and the shop-health timer.
- The CI deploy key works (run a deploy that targets pascal, or check that `deploy_key.yml` reported the key task changed).
- If you did not copy the SSH host keys, remove the stale entries on the machines you SSH from: `ssh-keygen -R pascal.tailnet-204f.ts.net` (and `ssh-keygen -R pascal` if used).

Only then retire the old SD card.

## Rollback

Keep the old card untouched until the checks above pass. If the new card fails before you changed Tailscale identity, swap the old card back. If you restored `tailscaled.state` to the new card (Option A), the old card still carries the same node key: do not boot it while the new card is online; restore or re-authenticate it deliberately instead. If you chose Option B and deleted the old node, the old card would need an interactive `tailscale login` to rejoin.

## Home Assistant OctoPrint integration recovery

The OctoPrint integration is a Home Assistant config entry in `/opt/homeassistant/.storage/core.config_entries`; it is not a YAML package and the `homeassistant` role does not manage `.storage`. The current entry uses host `octoprint.tailnet-204f.ts.net`, port `443`, SSL on, verify SSL off, path `/`, and an OctoPrint application API key.

If Home Assistant was rebuilt from scratch without restoring the `.storage` backup, re-add the integration through the UI:

1. Verify from the Home Assistant host that `curl -fsSI https://octoprint.tailnet-204f.ts.net/` reaches OctoPrint and that `pascal` is running the OctoPrint service.
2. In Home Assistant open **Settings → Devices & services → Add integration** and choose **OctoPrint**.
3. Enter an OctoPrint admin username (the restored OctoPrint backup has `fpu`, `pi`, and `suhlig` logins) and these connection values:
   - **Host:** `octoprint.tailnet-204f.ts.net`
   - **Port:** `443`
   - **Path:** `/`
   - **Use SSL:** on
   - **Verify SSL certificate:** off
4. While Home Assistant retrieves the application API key, open the OctoPrint UI when prompted and select **Allow** on the **Home Assistant** access request (the application key is valid for 300 seconds).
5. Confirm the integration finishes and its sensors update. The resulting entry should have host `octoprint.tailnet-204f.ts.net` and port `443`; there is no need to edit `.storage` by hand.

If restoring a Home Assistant backup, the existing entry may already be present; check **Settings → Devices & services** first and only re-add it if it is missing.

## Repo gaps this migration exposes

- The webcam `camera_usb_options` line in `/boot/firmware/octopi.txt` is host-local; `roles/octoprint` could manage it.
- The `suhlig` OS account and its SSH key come from Raspberry Pi Imager (the fleet convention), not from Ansible; `playbooks/machines/pascal.yml` also omits `github_user: suhlig` (which `shop`, `pi5`, and `ha-kiosk` set).
- The OctoPrint systemd unit and its bind address are image-provided and unverified by Ansible; OctoPi 1.1.0's `User=1000` convention and first-boot `user-fix` are what make dropping `pi` work, so verify them after flashing.
- The HA OctoPrint config entry is still manual; the [recovery procedure](#home-assistant-octoprint-integration-recovery) above records it.
- Tailscale identity is intentionally not automated (`tailscale_up_skip: true`); the two identity paths above remain manual.
