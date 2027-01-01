# What the console and the KVM say to each other

Recorded on a Switch 2 with system version 23.0.0. "Seen" means it is in the USB log
(`./switch2 log`). "Read" means it comes from disassembling Sipeed's dock firmware.

## Controller, over USB

The KVM is a Pro Controller, `057E:2009`, with 64-byte reports. Every time it is plugged in the
console goes through the same steps (seen):

| Time | Console | Meaning |
|---|---|---|
| 0.00 s | `80 05`, `80 01`, `80 02` | Leave USB mode, ask for the address, handshake |
| 0.05 s | `01 .. 03 30`, `80 04` | Full reports, stay on USB |
| 0.07 s | `48`, `02`, `08` | Vibration off, device info, shipment state |
| 0.11 s | `10` | Reads flash: serial number (`6000`), colours (`6050`) |
| 0.14 s | `01` | Pairing: the console's Bluetooth address and the name "Nintendo Switch" |
| 0.16 s | `03 30`, `04` | Full reports again, trigger button times |
| 0.19 s | `10` | Reads flash: `6080`, `6098`, `8010`, `603D`, `8028` (stick and motion calibration) |
| 0.28 s | `40 01`, `30 00` | Motion sensor on, player lights off |
| first button | `48 01`, `21 21`, `30 01` | Vibration on, NFC chip to standby, player 1 light |

With "Pro Controller Wired Communication" off, the list ends with `80 05` and `80 03` after the
flash reads, and the console ignores the controller from then on.

Worth knowing:

- **The NFC chip answer needs its checksum.** Command `21 21` expects 34 bytes that end in a
  CRC-8 (`C8` for standby). Without it the console repeated the question about 300 times in five
  seconds. With it, twice.
- **"Connected" does not mean awake.** About 6 s after falling asleep the console sets the
  controller up again, with the player lights off. In the one recording that ran long enough, it let
  go of it after 100 s.
- **A locked or sleeping console still reads the whole controller.** Device info, flash contents
  and pairing data from any USB device are parsed before anybody unlocks the console. That is
  an observation about attack surface. No bug was looked for or found here.
- **The console tells any USB controller its Bluetooth address and name.** Remove that line
  (`01 .. 01 01`) before you publish a log.
- **A HORI Pokkén pad (`0F0D:0092`) was ignored** while the wired setting was off. It was not
  tried again with the setting on.
- USB remote wakeup works: writing `1` to the gadget's `srp` file wakes the link, and HOME then
  wakes the console.

The log has controller reports only. USB enumeration is not in it: the KVM's kernel has no
tracing. USB-C power and display negotiation happen inside the dock chip.

## Dock, over USB-C

Sipeed's firmware for the LT7911EXC chip contains a Switch 2 dock (read):

- It identifies itself as `057E:2062`, the Switch 2 dock, and also knows the Switch 1 dock,
  `057E:2003`.
- It answers the console's vendor messages (`057E0001`): `01`, `02`, `04` and `06` with the same
  data as a real dock, except for an older version number in `02` (`5F`; real docks report
  `6E` and `6F`). `20` and everything else gets an empty reply.
- It offers the charger's own power profiles once a charger is connected to the second port. In
  the test the console sent a picture only after that.

Compared with the [commands measured on a real dock](https://github.com/sap6/s2dock/blob/HEAD/docs/internals.md):

| Command | Real dock | Sipeed's firmware | With the patch |
|---|---|---|---|
| `01 02 04 06` versions | Data | Data, older version | Same |
| `20` status | Zero | Zero | Same |
| `23` display off and on | Lowers and raises the display signal | Empty reply | Like the real dock |
| `29` front light | Light | Takes brightness 0 to 255 as "display off" and 256 to 511 as "display on" | Same |
| `41 44 49 51` USB and LAN switches | Switches | Empty reply, there is nothing to switch | Same |
| `03 05 07 08 18 22 28 30 32 38 3A 40 43 48 50` reads | Data | Empty reply | Same |
| Unknown commands | Error reply | Empty reply | Same |

### What the patch taught

Version 1 raised the display signal whenever command `23` asked for it. The screen stayed black
even when docking normally: the signal came before the console had configured the display link.

Version 2 waited for the configuration. Docking worked, but waking was no better, so `23` is not
what this console relies on.

Version 3, the one in this repository, also clears the "signal is high" flag when the console
leaves display mode, and announces the screen after every new configuration. Waking with HOME
alone still shows no picture, so the exact signal this console waits for is unknown. What did
improve is restarting the chip while the console sleeps: see the numbers in the README.
