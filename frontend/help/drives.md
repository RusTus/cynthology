# When a drive fails

Drives wear out - every few years, one will. With SHR, RAID 1, 5, 6 or 10 the NAS keeps working when one drive
(SHR-2 / RAID 6: two drives) fails. What matters is replacing it soon.

## What you'll see

- A **notification** (if set up in Control Panel > Notifications) and **System Health** on the desktop turning red.
- **Storage Manager**: the pool shows **degraded**; the drive is marked **Failed** or is missing. Drives that report
  problems (bad sectors, too hot) are flagged in Drives before they fail - replace those too.

Don't restart again and again, don't pull other drives. Make sure your backup is current if you can.

## Replacing the drive

1. **Find the drive**: Storage Manager > Drives shows each drive's serial number - it's printed on its label. Note it.
2. Shut the NAS down (Main menu > Shut down) unless your case supports hot-swap, swap the drive for one at least as
   large, and start the NAS again.
3. **Storage Manager** > the pool > **Repair** > choose the new drive. The pool rebuilds in the background; you can
   keep using it. It takes hours for large drives.

If the pool shows **not available** (more drives failed than it can lose): stop, don't create anything new on those
drives, and restore from your backup to new drives.

## Bigger drives

Replace drives one at a time with bigger ones: Storage Manager > Drives > **Replace** (the new drive is copied while
the pool stays protected). With SHR, the extra space becomes usable once enough drives are bigger - e.g. with two
drives, after both have been replaced. Then **Expand** the pool.

You can also add a drive to a pool, or change RAID 1 → RAID 5 → RAID 6, while it's in use.

## Checking the drives

Storage Manager > Drives shows health, temperature and hours in use. The NAS runs regular **data scrubbing**: it
reads everything and checks it against its checksums, so silent errors are found before you need the data. The
pool's page shows the last result, and you can start one by hand there.
