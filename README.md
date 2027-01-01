# switch2-nanokvm

See and control a Nintendo Switch 2 from your computer, or let an AI agent do it, through a
[Sipeed NanoKVM Go or Go+](https://github.com/sipeed/NanoKVM-Go) and one USB-C cable.

The KVM takes the place of the dock and of the controller. It receives the console's picture
(1080p at 60 fps) and is a wired Pro Controller at the same time. The console needs no
modification.

![The console's button test lights up A, B, X, Y and twelve more, one after the other](docs/images/button-test.gif)

*The console's own "Test Controller Buttons" screen while this project presses all 16 buttons.
Recorded through the KVM.*

```console
$ ./switch2 press HOME wait:1000 'RIGHT*2' A
done
$ ./switch2 shot
switch2.jpg
```

An agent gets the same two abilities, look and press, through [MCP](#for-ai-agents).

## How it works

```mermaid
flowchart TD
    you["You<br/>./switch2 press A"] -- "SSH" --> main
    agent["AI agent"] -- "MCP over SSH" --> main
    subgraph kvm["NanoKVM Go or Go+"]
        main["switch2 programs"]
        pad["USB port<br/>acts as a Pro Controller"]
        video["Video capture"]
        dock["Dock chip<br/>acts as a Switch 2 dock"]
        main -- "buttons, 125 times a second" --> pad
        video -- "screenshots" --> main
        dock -- "1080p60" --> video
    end
    pad -- "USB" --> ns2["Nintendo Switch 2"]
    ns2 -- "picture" --> dock
    charger["USB-C charger"] -- "power" --> dock
```

Everything between the KVM and the console runs over one USB-C cable. Three things happen on it:

1. The KVM's dock chip answers the console's questions like a Switch 2 dock, so the console
   switches to TV mode and sends its picture. Sipeed's firmware already does this.
2. `switch2.py` turns the KVM's USB port into a Pro Controller. It answers what the console asks
   a controller (device info, stick calibration, colours) and then reports the buttons.
3. Each screenshot is a fresh frame from the KVM's video capture, taken on request.

## What works

Tested on one Switch 2 with system version 23.0.0 and one NanoKVM Go+ (image v1.0.10,
app 0.2.7), on 1 January 2027.

| | Result |
|---|---|
| Picture | 1920x1080, 60.0 fps in the browser, no dropped frames in 8 s |
| Buttons | All 16 in the console's own "Test Controller Buttons", plus HOME |
| Sticks | Left and right, checked by moving through menus |
| Screenshots | 1080p JPEG, also while someone watches in the browser |
| Screen as text | Homebrew consoles exact, other screens by text recognition, see [below](#models-that-cannot-see) |
| Sleep and wake | Works remotely, also from deep sleep, see [below](#sleep-and-wake) |
| MCP server | Screenshot, buttons, wake, USB log, and the KVM's own tools |

![The HOME menu before and after one press of the left stick](docs/images/home-menu.jpg)

*Before and after `press LS:100,0:120`, one nudge of the left stick. The icon at the bottom left is
the emulated controller, as player 1.*

![System settings showing system version 23.0.0](docs/images/system-version.jpg)

*The system version of the console, reached with the same buttons.*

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

A game console has no API, no accessibility tree and no command line. An agent that can look at
the screen and press buttons does not need one.

```mermaid
flowchart TD
    task(["Task in plain words"]) --> look
    look["screenshot<br/>about 0.1 s"] --> think{"What is on the screen?"}
    think -- "the next step is clear" --> press["press<br/>for example DOWN*2, A"]
    press -- "returns the new screen" --> think
    think -- "no picture" --> wake["wake<br/>about 14 s"]
    wake --> look
    think -- "nothing changes" --> check["check_freeze"]
    check -- "busy" --> look
    check -- "frozen" --> human["A person holds<br/>the POWER button"]
    think -- "buying, deleting, changing settings" --> ask["Ask the user"]
    ask --> press
    think -- "goal reached" --> done(["Report what is on the screen"])
```

`press` returns the screen after the buttons, so every action comes with its result. The agent
compares it with what it expected and corrects itself.

This project was tested that way. Claude Code drove the console through these tools while the
owner gave directions:

- It opened the console's own button test, pressed every button and checked each symbol.
- It mapped the way through Civilization VII from screenshots. The owner's tip was to skip the
  videos with A. On a timer that failed, so the agent tried B, saw that B skips a video and does
  nothing on the main menu, and built the `civ7` shortcut on it.
- It noticed that the picture stayed black after sleep, compared good and bad runs in the logs,
  and found the order of steps that `wake` now uses.

It also got things wrong along the way, such as restarting the dock chip while the console slept,
which made waking worse. Watch an agent the first time, as you would watch a person with your
console.

### Connecting an agent

`./switch2 mcp` is an MCP server on standard input and output. Any MCP client that can start a
command can use it. Claude Code is the one I have used it with.

```console
$ claude mcp add --scope user switch2 -- /path/to/switch2-nanokvm/switch2 mcp
$ codex mcp add switch2 -- /path/to/switch2-nanokvm/switch2 mcp
```

| Tool | Purpose |
|---|---|
| `screenshot` | The screen, or a part of it |
| `press` | Buttons, sticks, combinations and shortcuts, then the new screen |
| `wake` | Wakes the console and brings the picture back |
| `check_freeze` | Tells frozen from busy or asleep |
| `controller` | Switches between controller and the KVM's keyboard and mouse |
| `redock` | As if the console was taken out of the dock and put back |
| `usb_log` | What the console and the controller said to each other |

### Models that cannot see

Some models take no pictures, and some clients drop them without telling you. For those, start
the server with `--text`. Every picture then arrives as text. This needs macOS on your computer,
because it uses the text recognition built into it.

```console
$ codex mcp add switch2 -- /path/to/switch2-nanokvm/switch2 mcp --text
$ ./switch2 text
[screen: recognized]
Close the software you're using?
Any unsaved data will be lost.
Cancel | >>Close<<
```

- Homebrew that prints to the standard libnx console is compared with the font that drew it, so
  hex values come out exact. On 20 such screens every character matched.
- Everything else goes through macOS text recognition. It reads menus well and misreads small
  or decorative text now and then, so do not rely on it for long numbers.
- `>>...<<` marks the selected item in system menus, dialogs and hbmenu. Inside games it
  is usually missing, and so are icons and pictures.

A screen takes 0.5 to 1.2 seconds. The first one after a macOS update can take half a minute.

With `--text` there is one more tool, `watch`. It presses what you give it, looks about once a
second, and returns only the new lines. It ends when the text you wait for appears, when the
homebrew closes, or after 45 seconds (300 at most). On the command line the output has this form
(made-up program):

```console
$ ./switch2 watch --until "done" --seconds 60 A
[watch: "done" appeared after 21 s]
1/3 opening files
2/3 measuring
[this line 14 times or more]
==== done, press + to exit
```

It keeps lines that scroll away between two looks, folds repeats, and says so when a whole
screen went by too fast to follow. Identical lines cannot be counted exactly, hence "or more".

### Access and safety

A failed press says which kind of failure it was. "Nothing was pressed" is safe to repeat. After
"unknown result" some of the buttons may have reached the console, so the agent gets the screen
to check first. On the command line the second kind is exit code 3. Steps that no controller can
do, such as `UP+DOWN`, are refused before anything is sent.

If the KVM's built-in MCP service is on (Settings > AI), its tools are in the same list. Its API
key is read on the KVM and stays there.

[docs/agent-prompt.md](docs/agent-prompt.md) has a prompt to start from. It tells the agent how to
work in small steps and when to ask you first. Those are instructions, not a lock: the server
carries out whatever it is told. Two agents cannot press buttons at the same moment, but they can
take turns and confuse each other.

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

## Files

| File | Runs on | Purpose |
|---|---|---|
| `switch2` | Your computer | Command line, everything goes over SSH |
| `kvm/switch2.py` | KVM | The Pro Controller, screenshots, sleep and wake |
| `kvm/mcp_server.py` | KVM | MCP server |
| `kvm/dock_firmware.sh` | KVM | Writes the dock chip and checks the result |
| `mac/` | Your Mac | Turns the screen into text |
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
- [ItsNerisma/kaihen-remote-devtools](https://github.com/ItsNerisma/kaihen-remote-devtools): the
  ideas of watching for changes and of telling a failed press from an unknown one
- [switchbrew/libnx](https://github.com/switchbrew/libnx): the console font, under its
  [ISC license](mac/console_font.LICENSE)

Not affiliated with Nintendo or Sipeed. Use it on your own console and at your own risk.
MIT license.
