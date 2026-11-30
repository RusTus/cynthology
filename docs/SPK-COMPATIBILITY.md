# Official SPK compatibility development record

## Git Server

Target artifact: `Git-x86_64-2.39.1-1079.spk`, as user-repacked plaintext TAR with `INFO` at root and a `package.tgz` payload. The original encrypted package remains unsupported by the SPK installer. The uploaded repack was inspected. Its SHA-256 was `00f8d8a273909dd46a3f91a0beae94a611882e75c185d81f086eb4703f8f85a6`.

At baseline `6a2b93a`, the supplied regression test failed because `Git` generated `sc-Git`. The installer now generates `sc-git` for the default user and group, and retains `Git` in package identity, environment, service name and filesystem locations. Explicit usernames and groups retain their validation. Existing generated accounts are reusable only with a matching case-sensitive package home and an eligible system UID. A generated group must match the accepted account's primary GID. A differently cased package using that account, or a group with no matching account, is refused. Existing explicit shared group rules remain in place for packages that use them.

The synthetic test installs and upgrades an x86-64 package named `Git`, checks that target files change while app data persists, and uninstalls while retaining data. No Synology scripts, binaries, shims, privileged account operations or real service transitions are exercised by that test.

## Uploaded package validation

The actual uploaded SPK staged cleanly and reported no dependencies, wizard, or root requirement. It generated `sc-git:sc-git`. Cynthology dev mode unpacked the XZ-compressed `package.tgz`, installed the package into its simulated `Git` paths, and uninstalled it. Dev mode skipped package scripts, Linux account changes and systemd. The package bytes were not added to the repository.

Static review found three real-install blockers:

- The archive has no `conf/privilege`. Cynthology therefore runs package scripts as `sc-git`, but the post-install hook tries to append to `/etc/shells` and the start/stop hook manages links in `/usr/bin`. The shell wrappers can return success even when individual administrative operations fail. An installed or running status does not establish working Git access.
- The startup logic uses host-wide binary names. Stop removes symlinks by name without checking that their targets belong to this package. Running these hooks as root risks changing Debian-managed Git paths and interfering with native Git Server.
- Static ELF inspection shows x86-64 Git executables with the standard glibc loader and direct zlib/glibc dependencies. `tool/resetgitshell` and `webapi/SYNO.Git.so` also require DSM libraries including `libsynocore.so.7`, `libsynolocalaccount.so.7` and `libsynosdk.so.7`. The web API plugin also needs `libwebapi-DSM5.so`. The package ships the DSM UI and registration descriptors, but Cynthology has no handlers for its `webapi-desc`, `indexdb` or `start_dep_services` declarations.

**VM observation at `70610c9`:** Package Center listed Git Server `2.39.1-1079` as installed and Running. The VM reported `sc-git` with UID/GID 981, package home `/var/packages/Git/home` and shell `/usr/sbin/nologin`. The SPK shell path was absent from `/etc/shells`. The generated unit is oneshot with `RemainAfterExit=yes`, so its active state does not verify Git-over-SSH. The live post-install log and service journal are the next evidence needed to confirm the hook failures.

**Disposition:** The account and archive compatibility fixes are verified with this artifact in dev mode, and account provisioning also passed on the VM. The official DSM Git Server package remains unsupported as a complete application. Use Cynthology's native Git Server for Debian Git-over-SSH. Do not elevate the SPK lifecycle scripts to work around the account boundary.

## Compatibility surface

| Area | Current implementation and limitations |
| --- | --- |
| Archive and metadata | Plaintext TAR staging with root `INFO`, a nested package payload, and the tar data filter. Staging and installation use the same architecture and DSM-only dependency checks. Architecture labels are a coarse filter. ELF interpreter, CPUID and libc compatibility remain to be checked on the actual package. |
| Identity and ownership | Package paths are case-sensitive under `/var/packages` and the volume's `@app*` trees. Generated account names normalize to lowercase only. This can deliberately reject a case collision. An orphan group from interrupted provisioning needs manual ownership review before reuse. Upgrades that change explicit account/group declarations have no supported UID/GID migration procedure. |
| Scripts and environment | `_env` exposes core `SYNOPKG_*` variables, package data and stage paths, a DSM version/architecture profile and wizard answers. The backend runs bash lifecycle hooks, with package user or root per the package's privilege metadata, and uses sandboxing for dynamic wizards. Static staging success does not establish that lifecycle order, privileges or DSM-specific variables will satisfy an official package. |
| Layout and service management | `target`, `var`, `home`, `tmp` and `etc` are mapped under the volume. A generated systemd unit wraps `start-stop-status`. Cynthology supports a subset of DSM resources, with public command shims for selected package, user, group, share, service and ACL operations. Calls to DSM's private binaries, paths, APIs and platform resources need package-specific review. |
| Dependencies | Package Center recognizes declared dependencies and can use native stand-ins for selected services and runtimes. Confirm each package's required versions independently. The dependency parser extracts names and does not enforce complete DSM version expressions. There is no established binary compatibility with proprietary DSM libraries. |
| Recovery and isolation | Fresh install and upgrade have cleanup and rollback paths for package files, with selected resource cleanup. Lifecycle scripts can change external state and the recovery is not transactional. The package unit's isolation is limited. Global links and service resources require review. |
| Native Git Server | `gitserver.py` and `git-login` implement Git-over-SSH using Debian Git, existing users and shared-folder permissions. It is a functional alternative. The official Git SPK may also try to configure user shells, Git binaries or SSH behavior. Do not infer side-by-side compatibility from package-name casing. |

## Future Debian 13 VM run

Use this checklist only after a compatibility implementation addresses the host-wide hooks and DSM dependencies above.

1. Snapshot the VM. Start without the native Git service configured, so package effects are attributable.
2. Confirm that the VM is running the intended `spk-compatibility` SHA. In Package Center, use Manual Install with the repacked archive. Record the staging summary, root privilege indication and dependency warnings.
3. If staging is clean and the package is trusted, install. Check that `getent passwd sc-git` reports `/var/packages/Git/home`, record the package unit journal, and check start, stop and restart. Verify an actual Git clone, push and pull using a dedicated test user.
4. Check any failure against the exact script, missing library or DSM resource. Exercise upgrade and uninstall with disposable repository data, then examine leftovers and whether native Git setup can still be configured cleanly. The first successful install should be recorded separately from verified runtime compatibility.

## Synology contributor catalog

Package Center → Synology contributors browses the stable catalog using a fixed DS920+ / DSM 7.2.2 profile. The service prefers the listed distributor and falls back to the maintainer if no distributor is listed. It skips records without publisher metadata and entries published by Synology, including Synology-distributed packages marked third-party. Availability reflects the selected catalog profile.

Live verification returned 19 vendor listings, including GoodSync, Emby Server and Domotz. **Try install** is an administrator-initiated action. It selects the displayed version, downloads from Synology's package CDN, verifies the catalog's size and SHA-256, and passes a matching standard SPK to the normal confirmation flow. The catalog is not used for automatic updates or dependency lookup.

GoodSync's Synology catalog build `12.5.8.8-137500` passed checksum verification and was blocked at staging because it uses Synology's encrypted container. The **Vendor download** link opens GoodSync's own Synology download page. Its standard DSM 7 package `12.11.9.9-164370` staged without problems and installed in dev mode. No hooks or binaries were executed. A test VM can upload that package through **Manual Install** and check the service and its declared Web UI port, TCP 11000. Live startup and browser access remain unverified.

### Optional Linux decoder on the test VM

The branch can preprocess encrypted SPKs through an administrator-installed [SynoXtract](https://github.com/prt1999/SynoXtract) executable. The catalog download is still checked against the advertised size and SHA-256. Cynthology runs the helper with a transient systemd service using a dynamic user, a private temp directory, no network access, and resource limits. Its TAR output goes through the normal archive filter and catalog identity checks before the install confirmation.

Upstream does not provide a license file in the tested revision, so Cynthology does not redistribute its source or binary. To enable it on the Debian 13 test VM, build the reviewed revision from upstream and install the resulting executable at the fixed, root-owned path:

```bash
sudo apt install git g++ libsodium-dev libmsgpack-cxx-dev
git clone https://github.com/prt1999/SynoXtract.git
cd SynoXtract
git checkout --detach 158aa98995282b1da809a83318e26b2fcc878e69
g++ -DMSGPACK_NO_BOOST -std=c++17 -O2 main.cpp -lsodium -o synoxtract
sudo install -o root -g root -m 0755 synoxtract /usr/local/bin/synoxtract
```

Then use **Package Center → Synology contributors → GoodSync → Try install**. The same helper applies to encrypted administrator uploads. SynoXtract emits the outer package entries with normalized file modes and leaves the nested payload intact. It decoded the catalog GoodSync package in a non-root Linux workspace. The decoded package staged and installed in dev mode, where no hooks or services ran. The catalog build requests root for its lifecycle and service, while the vendor’s standard DSM 7 package requests its package account. Full service sandbox and package startup still require the test VM. Decoding exposes the package files and does not supply DSM libraries, emulate services, or change licensing.
