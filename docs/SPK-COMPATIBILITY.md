# Official SPK compatibility development record

## Git Server

Target artifact: `Git-x86_64-2.39.1-1079.spk`, as user-repacked plaintext TAR with `INFO` at root and a `package.tgz` payload. The original encrypted package remains unsupported by the SPK installer. The repacked artifact was not available in this workspace.

At baseline `6a2b93a`, the supplied regression test failed because `Git` generated `sc-Git`. The installer now generates `sc-git` for the default user and group, and retains `Git` in package identity, environment, service name and filesystem locations. Explicit usernames and groups retain their validation. Existing generated accounts are reusable only with a matching case-sensitive package home and an eligible system UID. A generated group must match the accepted account's primary GID. A differently cased package using that account, or a group with no matching account, is refused. Existing explicit shared group rules remain in place for packages that use them.

The synthetic test installs and upgrades an x86-64 package named `Git`, checks that target files change while app data persists, and uninstalls while retaining data. No Synology scripts, binaries, shims, privileged account operations or real service transitions are exercised by that test.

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

## First Debian 13 VM run

1. Snapshot the VM. Start without the native Git service configured, so package effects are attributable.
2. Confirm that the VM is running the intended `spk-compatibility` SHA. In Package Center, use Manual Install with the repacked archive. Record the staging summary, root privilege indication and dependency warnings.
3. If staging is clean and the package is trusted, install. Check that `getent passwd sc-git` reports `/var/packages/Git/home`, record the package unit journal, and check start, stop and restart. Verify an actual Git clone, push and pull using a dedicated test user.
4. Check any failure against the exact script, missing library or DSM resource. Exercise upgrade and uninstall with disposable repository data, then examine leftovers and whether native Git setup can still be configured cleanly. The first successful install should be recorded separately from verified runtime compatibility.
