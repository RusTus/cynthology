# Web filter appliance - hardware survey

For the future web filter (an open alternative to a web security gateway, running in-line as a fail-open bridge).
Target hardware includes second-hand Barracuda Web Security Gateway 310/410 boxes - reused with our own OS only
(no Barracuda software, drivers, category data or branding) - and ordinary x86 machines with 2-4 Intel ports.

## Survey a unit

Boot it from a Debian live USB (clear the BIOS password by CMOS jumper/battery if needed; serial or VGA console),
then collect:

```bash
sudo lspci -nnk
```

```bash
sudo dmidecode -t system -t baseboard -t processor -t memory
```

```bash
ip -br link; for i in $(ls /sys/class/net | grep -v lo); do echo "== $i"; sudo ethtool -i $i; done
```

```bash
ls /dev/watchdog* ; sudo dmesg | grep -iE "wdt|watchdog|bypass|i2c|smbus|gpio"
```

Also note which ports are labelled WAN / LAN (and management), and photograph any add-in network card.

## What we look for

- The fail-open (bypass) pair: a bypass NIC (e.g. Silicom, Portwell - open Linux drivers exist) or a relay held by a
  watchdog timer (filter alive = pets the watchdog; hang or power loss = WAN and LAN connected directly).
- NIC chipsets (Intel igb/e1000e/ixgbe expected), CPU, RAM, disk (often a small SSD/HDD to replace).
