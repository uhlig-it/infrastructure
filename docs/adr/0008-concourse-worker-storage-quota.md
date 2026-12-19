# ADR 0008: Cap Concourse worker storage with ext4 project quota on the root filesystem

- **Status:** Accepted — implementation deferred
- **Date:** 2026-12-18
- **Decision owners:** Steffen Uhlig
- **Related:** [Concourse service playbook](../../playbooks/services/concourse.yml), [soda machine playbook](../../playbooks/machines/soda.yml), [soda host vars](../../inventory/host_vars/soda.yml), worker host `soda`
- **Moved from:** `uhlig-it/concourse-deployment` `docs/adr/0001-concourse-worker-storage-quota.md` when that repository was archived (2026-12-19).

## 1. Context

`soda` is a Hetzner Cloud `cx32` server: 4 cores, 8 GB RAM, and a 75 GB ext4 root filesystem on `/dev/sda1` (80 GB nominal local disk). As observed on 2026-12-18, the root filesystem uses 20 GB and has 53 GB free. The Concourse worker's work directory (`concourse_work_dir: /mnt/concourse-worker-dir` in `playbooks/services/concourse.yml`) uses a separate 50 GB network-attached Hetzner Cloud Volume (`101084105`, named `concourse-worker-dir`), mounted from `/dev/sdb` via `/etc/fstab` and currently holding about 28 GB (61% used).

The Volume was introduced to cap Concourse's storage: if the worker fills its disk, the worker should fail with `ENOSPC` rather than filling the host root filesystem and taking the system down. The cap works, but the Volume is network-attached and incurs a monthly charge. `cx32` is also marked deprecated by Hetzner.

The decision owner rejected moving to a `cpx32` server type: it provides 160 GB of local disk, but costs €35.49/month net (€42.23 gross) in `nbg1` versus €8.49/month net (€10.10 gross) for the current `cx32`, a 4.2x increase. Hetzner Cloud has no attachable local or ephemeral volume; local storage is only the server's built-in disk.

## 2. Decision

Move the Concourse worker's work directory onto `soda`'s local root filesystem and enforce the storage cap with an **ext4 project quota** on that directory.

- Keep the existing path `/mnt/concourse-worker-dir` (now a plain directory on `/dev/sda1`, not a Volume mount) to avoid changing the playbook and its commands, or change the path consistently if preferred during implementation.
- Enable ext4 project quotas on the root filesystem and assign a dedicated project ID and hard quota to the worker directory. The initial target is **40 GiB**, leaving about 15 GiB of headroom on the 75 GiB root filesystem after the current 20 GB system footprint; confirm the number before enabling.
- Once the quota is verified and the worker runs from local storage, detach and remove Volume `101084105` and its `/etc/fstab` entry, keeping a backup until verification is complete.
- This is a recorded decision only; implementation is deferred.

## 3. Why

The worker still needs a hard cap: the local disk is larger than the current worker data, but an unbounded worker could eventually fill the root filesystem and take down Concourse, Postgres, and the rest of the host. An ext4 project quota gives the same `ENOSPC` behavior as the Volume while keeping the existing host.

Using the root filesystem removes the 50 GB Volume charge and should improve throughput and latency by keeping build I/O on local storage instead of a network block device. Project quotas add negligible runtime overhead and avoid the loop-device overhead of a file-backed image. The 40 GiB budget is larger than the roughly 28 GB currently in use, while the remaining root headroom preserves the safety margin the Volume was intended to provide.

## 4. Consequences

### Positive

- Concourse remains capped: when it reaches the quota it gets `ENOSPC`, while the host root filesystem keeps its reserved headroom.
- Eliminates the 50 GB Volume monthly cost.
- Build I/O runs on the server's local disk instead of network-attached storage, which should be faster; benchmark before and after if the difference matters operationally.
- Avoids a server-type migration and a 4x price increase to `cpx32`.

### Negative and risks

- `/dev/sda1` currently lacks the ext4 `project`/`quota` filesystem features and the host has no quota tools installed. Implementation requires enabling those features, adding the `prjquota` mount option (and the corresponding initramfs/fstab handling so it survives boot), and rebooting; schedule a maintenance window and back up first.
- Existing files in the worker directory must be assigned to the project ID before the quota is enforced; new files inherit it from the directory. Verify that all worker paths, including containerd and overlay volumes, are covered.
- The root filesystem is shared with the OS, Postgres, and logs. The quota protects against Concourse runaway growth only; a separate root-disk problem could still fill the host, so disk usage monitoring and worker cleanup remain useful.
- If enabling project quotas on the root filesystem proves disruptive, fall back to a capped ext4 loopback image on the root disk; the fallback was considered but was not chosen because of loop overhead.
- `cx32` is deprecated, so Hetzner may eventually require a server-type migration independent of this decision.

## 5. Alternatives considered

| Alternative | Why rejected |
|---|---|
| Keep Hetzner Volume `101084105` (status quo) | Gives an independent cap, but is network-attached and has an ongoing monthly cost; retained only until the quota implementation is done. |
| `cpx32` server type with 160 GB local disk | 4x monthly price increase (€35.49 vs €8.49 net/month in `nbg1`) for local disk space that is not needed. |
| Loopback ext4 image on the root disk | Simple drop-in cap without enabling filesystem quotas, but adds loop-device overhead; recorded as the fallback if project quotas are impractical. |
| Unbounded directory on the root disk | Faster and free, but a full worker disk could fill `/` and take the whole host down. |
| `tmpfs` with a size limit | Limited by the server's 8 GB RAM, far below the roughly 28 GB the worker currently uses. |
| Local root disk plus periodic cleanup/monitoring only | No hard cap; a runaway build can still fill the disk between cleanups. |
| Additional local or ephemeral volume | Hetzner Cloud does not offer attachable local or ephemeral disks; local storage is fixed by server type. |

## 6. Follow-up work

1. Schedule a maintenance window and back up the worker data and current Volume configuration.
2. On `soda`, verify ext4 project/quota support, enable the `project` and `quota` features with `tune2fs`, install quota tools, add `prjquota` to the root mount options, and reboot. Verify `findmnt` shows the option after boot.
3. Assign a project ID and a 40 GiB hard quota to `/mnt/concourse-worker-dir`, copy the existing worker data from the Volume, and confirm new files inherit the project ID.
4. Point `concourse_work_dir` at the local directory, remove the Volume's `/etc/fstab` entry, detach Volume `101084105`, and verify the worker starts and runs a build.
5. Test the cap by writing until `ENOSPC` in a temporary project or directory, confirm the host root retains headroom, and then verify normal cleanup of worker volumes.
6. Confirm the volume cost is gone and compare worker build performance with the Volume if useful.

## 7. References

- [`playbooks/services/concourse.yml`](../../playbooks/services/concourse.yml)
- [`playbooks/machines/soda.yml`](../../playbooks/machines/soda.yml)
- [`inventory/host_vars/soda.yml`](../../inventory/host_vars/soda.yml)
- `hcloud server describe soda --output json`
- `hcloud volume describe 101084105 --output json`
- Hetzner Cloud server-type pricing observed in `nbg1` on 2026-12-18
