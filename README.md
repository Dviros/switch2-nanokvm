# switch2-nanokvm

See and control a Nintendo Switch 2 from your computer, or let an AI agent do it, through a
[Sipeed NanoKVM Go or Go+](https://github.com/sipeed/NanoKVM-Go) and one USB-C cable.

The KVM takes the place of the dock and of the controller. It receives the console's picture
(1080p at 60 fps) and is a wired Pro Controller at the same time. The console needs no
modification.

```console
$ ./switch2 press HOME wait:1000 'RIGHT*2' A
done
$ ./switch2 shot
switch2.jpg
```

## What works

Tested on one Switch 2 with system version 23.0.0 and one NanoKVM Go+ (image v1.0.10,
app 0.2.7), on 1 January 2027.

| | Result |
|---|---|
| Picture | 1920x1080, 60.0 fps in the browser, no dropped frames in 8 s |
| Buttons | All 16 in the console's own "Test Controller Buttons", plus HOME |
| Sticks | Left and right, checked by moving through menus |
| Screenshots | 1080p JPEG, also while someone watches in the browser |
| Sleep and wake | Works remotely, also from deep sleep, see [below](#sleep-and-wake) |
| MCP server | Screenshot, buttons, wake, USB log, and the KVM's own tools |

Motion, rumble and NFC are not included. CAPTURE, SL and SR are untested.

**The POWER button cannot be pressed over USB.** You can put the console to sleep and wake it,
but not turn it off, restart it or start it from off. That takes a finger, or a device that
presses the button. `./switch2 check ADDRESS` tells a frozen console from a busy or sleeping one
(HOME press, screen comparison, ping) and says when the long press is needed.

## What you need

- A Nintendo Switch 2.
- A NanoKVM Go or Go+ with SSH switched on (web page, Settings > Device). I only have the Go+.
- **A USB-C charger for the KVM's second port.** Without it the console sends no picture. I used
  the charger that was at hand; one that can supply a Switch 2 in its dock is the safe choice.
- A full-featured USB-C cable (one that carries video).
- macOS or Linux with `ssh`, `bash` and Python 3.

## Setup

1. On the console, turn on **System Settings > Controllers & Accessories > Pro Controller Wired
   Communication**. When it is off, the console pairs with the controller and then tells it to
   use Bluetooth, and no button does anything.
2. Connect the charger to the KVM's second port, then the KVM's main port to the **bottom** port
   of the console. The console's own screen goes dark and the KVM's web page shows the picture.
3. Add the KVM to `~/.ssh/config`, with a key that is in its `/root/.ssh/authorized_keys`:

   ```
   Host nanokvm
       HostName 192.0.2.10
       User root
   ```
4. Copy the programs to the KVM and try them:

   ```console
   $ ./switch2 install
   $ ./switch2 press L
   $ ./switch2 shot
   ```

The first button only registers the controller with the console.

While the controller is on, the KVM's own keyboard and mouse are off. `./switch2 off` or a
restart of the KVM brings them back.

## Pressing buttons

`./switch2 press` takes any number of steps:

| Step | Meaning |
|---|---|
| `A` `DOWN` `HOME` | Press one button |
| `L+R` | Together |
| `DOWN*3` | Three times |
| `HOME:1200` | Hold for 1200 ms |
| `wait:500` | Pause for 500 ms |
| `LS:100,0:300` | Left stick, x and y from -100 to 100, up is positive |
| `'R:300>R+A:150>R:6000'` | `>` goes on without letting go |

Buttons: `A B X Y L R ZL ZR PLUS MINUS HOME CAPTURE L3 R3 UP DOWN LEFT RIGHT SL SR`.

Shortcuts:

| Shortcut | What it does |
|---|---|
| `menu` | Quick settings, with Sleep Mode highlighted |
| `sleep` | Puts the console to sleep |
| `hbmenu` | Opens the homebrew menu on a console where [kaiHEN](https://github.com/ouncebrew/kaihen) is running |
| `civ7` | Starts Civilization VII, skips its videos and stops at "Load Game" (about 60 s) |
| `kaihen` | `civ7`, then opens "Load Game". The last press is untested |

The last three start from the HOME menu, with the game selected and no game open.

## For AI agents

`./switch2 mcp` is an MCP server on standard input and output.

```console
$ claude mcp add --scope user switch2 -- /path/to/switch2-nanokvm/switch2 mcp
$ codex mcp add switch2 -- /path/to/switch2-nanokvm/switch2 mcp
```

Tools: `screenshot`, `press`, `wake`, `controller`, `redock`, `check_freeze`, `usb_log`. If the KVM's built-in
MCP service is on (Settings > AI), its tools are in the same list. Its API key is read on the
KVM and stays there.

[docs/agent-prompt.md](docs/agent-prompt.md) has a prompt you can give to any agent.

Anyone who can reach this server controls your console, so treat access to the KVM like access
to the console itself.

## Sleep and wake

The NanoKVM's dock chip already imitates a Switch 2 dock. It gets one thing wrong: when you wake
the console with the controller, the picture does not come back. The console then goes back to
sleep after a while.

`./switch2 wake` deals with that. It sends a USB wake signal, presses HOME, waits until the
console is awake, and restarts the dock chip. To the console this looks like being docked again.

| Console asleep for | `wake` took |
|---|---|
| 15 s | 14 s and 13 s |
| 200 s (deep sleep) | 14 s |

The order matters. Restart the chip while the console sleeps, and its next wake has no picture
either, until it has slept and woken once more. `wake` recovers from that too, in about a minute.

### Experimental dock firmware

`firmware/dockfw.py` builds a patched firmware for the dock chip. **You do not need it.** It makes
the chip handle the console's "display off/on" command and announce the screen after every new
display setup, as the real dock does. It was meant to fix the wake problem at the source and did
not: waking with HOME alone still shows no picture. Its one measured effect is that restarting
the chip while the console sleeps brought the picture back in 4 of 6 tries, against 0 of 3 with
Sipeed's firmware. It is here for anyone who wants to take it further.

This repository contains no vendor firmware. The patch is built from the file on your KVM:

```console
$ ssh nanokvm cat /lib/firmware/Lontium/lt7911exc_fw.bin > lt7911exc_fw.bin
$ python3 firmware/dockfw.py build lt7911exc_fw.bin patched.bin
$ ./switch2 dock-firmware patched.bin
$ ./switch2 redock
```

Do this while the console is awake. `./switch2 dock-firmware stock`, then `./switch2 redock`,
undoes it.

The builder accepts only the one firmware version it was made for. Sipeed's own driver writes
the chip and compares its checksum afterwards. Two of nine writes during development failed that
check. The script repeats a failed write, and if it keeps failing it puts Sipeed's firmware back.
**Do not restart the chip or unplug the KVM until a write has succeeded.**

## Known problems

- **Do not run "Dock Update"** (System Settings > System) while the KVM is connected. I have
  not tried what it does to an imitation.
- A console in deep sleep can take half a minute to react.
- If a Go+ shows "No video signal" for every source, its storage may be failing. Mine had
  flipped bits in `/opt/lib`, and the capture program crashed every two seconds. Other owners
  report the same in [Sipeed's issue 11](https://github.com/sipeed/NanoKVM-Go/issues/11).
- The console remembers the emulated controller as a paired Pro Controller.
- A system update can break any of this.

## How it works

| File | Runs on | Purpose |
|---|---|---|
| `switch2` | Your computer | Command line, everything goes over SSH |
| `kvm/switch2.py` | KVM | The Pro Controller, screenshots, sleep and wake |
| `kvm/mcp_server.py` | KVM | MCP server |
| `kvm/dock_firmware.sh` | KVM | Writes the dock chip and checks the result |
| `firmware/dockfw.py` | Your computer | Builds the patched dock firmware |

Only the Python standard library is used. What the console sends over USB, and how the dock
commands work, is in [docs/usb.md](docs/usb.md).

Run the tests with:

```console
$ python3 -m unittest discover -s tests
```

They need no hardware. The firmware patch is executed in a small 8051 interpreter. Set
`LT7911EXC_FW` to Sipeed's file to check the built image as well.

## Credits

- [sap6/s2dock](https://github.com/sap6/s2dock): the Switch 2 dock's commands, measured
- [gabireze/baseus-bs-oh102-switch2-dock](https://github.com/gabireze/baseus-bs-oh102-switch2-dock):
  what goes wrong when a console is docked in its sleep
- [dekuNukem/Nintendo_Switch_Reverse_Engineering](https://github.com/dekuNukem/Nintendo_Switch_Reverse_Engineering)
  and [mzyy94/nscon](https://github.com/mzyy94/nscon): the Pro Controller protocol
- [omakoto/raspberry-switch-control](https://github.com/omakoto/raspberry-switch-control) and
  [chuu-p/nixos](https://github.com/chuu-p/nixos): a working wired controller on Linux
- [sipeed/NanoKVM-Go](https://github.com/sipeed/NanoKVM-Go): an open KVM

Not affiliated with Nintendo or Sipeed. Use it on your own console and at your own risk.
MIT license.
