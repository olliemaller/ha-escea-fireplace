<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/olliemaller/ha-escea-fireplace/main/images/banner-dark.png">
    <img src="https://raw.githubusercontent.com/olliemaller/ha-escea-fireplace/main/images/banner.png" alt="Escea Fireplace for Home Assistant" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://www.home-assistant.io/integrations/marketplace/"><img src="https://img.shields.io/badge/Marketplace-Custom-FFFFFF?style=for-the-badge&logo=homeassistant&logoColor=white&labelColor=000000" alt="Home Assistant Marketplace"></a>
  <a href="https://github.com/olliemaller/ha-escea-fireplace/releases"><img src="https://img.shields.io/github/v/release/olliemaller/ha-escea-fireplace?style=for-the-badge&color=FFFFFF&labelColor=000000" alt="Release"></a>
  <a href="https://github.com/olliemaller/ha-escea-fireplace/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/olliemaller/ha-escea-fireplace/validate.yml?branch=main&style=for-the-badge&label=checks&labelColor=000000" alt="Checks"></a>
  <img src="https://img.shields.io/badge/Home%20Assistant-2025.8%2B-FFFFFF?style=for-the-badge&logo=homeassistant&logoColor=white&labelColor=000000" alt="Home Assistant 2025.8+">
  <a href="https://github.com/olliemaller/ha-escea-fireplace/blob/main/LICENSE"><img src="https://img.shields.io/github/license/olliemaller/ha-escea-fireplace?style=for-the-badge&label=licence&color=FFFFFF&labelColor=000000" alt="Licence"></a>
  <a href="https://maller.com.au/projects/escea-fireplace/"><img src="https://img.shields.io/badge/Read-the%20write--up-FFFFFF?style=for-the-badge&labelColor=000000" alt="Read the write-up"></a>
  <a href="https://maller.com.au/"><img src="https://img.shields.io/badge/Site-maller.com.au-FFFFFF?style=for-the-badge&labelColor=000000" alt="maller.com.au"></a>
</p>

<p align="center">
  <b>Your Escea fireplace in Home Assistant and Apple Home.</b><br>
  Ethernet <b>and the newer Wi-Fi fires</b>. On and off, temperature, Boost and Flame effect, the fire's own timers and its diagnostics. All local, no cloud.
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=olliemaller&repository=ha-escea-fireplace&category=integration"><img src="https://my.home-assistant.io/badges/hacs_repository.svg" alt="Open in the Marketplace"></a>
  &nbsp;
  <a href="https://my.home-assistant.io/redirect/config_flow_start/?domain=escea_fireplace"><img src="https://my.home-assistant.io/badges/config_flow_start.svg" alt="Add integration"></a>
</p>

---

> [!IMPORTANT]
> **Unofficial.** Not affiliated with or endorsed by Escea. "Escea" is a trademark of its owner, used here only to describe compatibility.

> [!WARNING]
> **It controls a gas appliance.** Home Assistant can light the fire when nobody's in the room. Follow Escea's safety instructions, keep the area in front of the fire clear, and think before you automate lighting it.

## Which fires?

| | Generation 2 (Ethernet) | Generation 3 (Wi-Fi, from 2024) |
|---|---|---|
| How to tell | Network cable to the fire | Wi-Fi in the Escea Smartheat app; newer remote style |
| Talks over | Escea's UDP protocol (port 3300) | Escea's NCAPI, its Network Communication API for Wi-Fi fires (HTTP on port 80) |
| Setup | Found automatically | Turn on **Escea NCAPI Settings** in the Smartheat app, reserve its IP address, then enter the address |
| On/off, temperature, Boost, Flame effect | ✓ (4-30 °C) | ✓ (10-38 °C, 0.5 °C steps) |
| What the fire is doing (starting, igniting, heating, pilot only, shutting down, error) | | ✓ |
| Remote seen, stored errors | | ✓ |
| Fault event (lighting failed, fault) | | ✓ |
| Maximum run time | ✓ | ✓ |
| Fire's built-in timers, clock and diagnostics | ✓ | |

Both protocols come from Escea: the LAN protocol specification (v0.3, still current for Generation 2) and the Network Communication API (NCAPI, document 640051, 2024) for Generation 3.

## What you get

| | |
|---|---|
| **Thermostat** | Heat or off, target temperature (4-30 °C on Ethernet fires, 10-38 °C in 0.5 °C steps on Wi-Fi fires), and **Normal**, **Boost** or **Flame effect**. Works in Apple Home through HomeKit Bridge. |
| **Power switch and mode select** | For dashboards, buttons and voice assistants. |
| **The fire's own timers** | Both daily timers: turn them on or off and change their times, straight from Home Assistant. |
| **Diagnostics** | Gas drive, flue and room fan drive, pilot valve, thermal cut-out, controller temperature and more, from the fire's own diagnostics page. |
| **What it's doing** | Wi-Fi fires report starting, igniting, heating, pilot only, shutting down and errors, shown as the thermostat's action and a State sensor. Ethernet fires show "Lighting or shutting down" for the minute after a power change, when they ignore commands; anything you change in that minute is applied as soon as it's ready. |
| **Finds itself** | Searches every network Home Assistant is on, offers new fires as they join the network, and follows the fire if its IP address changes. |
| **Repairs** | Tells you if the fire is still burning after being turned off, if an Off couldn't be checked and the fire is on, if the fire's clock has drifted (so its timers run late), or if another Escea integration is fighting over the network port. |
| **Maximum run time** | Optional: turns the fire off after it has been on for 1 to 12 hours, in case it's left on. |
| **Lighting lock** | Optional: stops Home Assistant, and anything that goes through it, from lighting the fire. Turning off always works. |
| **Fault alerts** | Wi-Fi fires: a Fault event when the fire has to retry lighting, goes into error, or stores a new error, so you can send yourself a notification. |
| **Safe by design** | Never re-sends old settings, so a missed update can't re-light a fire someone turned off with the remote or the Escea app. One gap, on Ethernet fires: if the reply to On, Boost or Flame effect is lost, 0.5.0 sends that command again, up to twice, a few seconds apart, which could re-light a fire turned off in those seconds. The next release closes it. Won't light the fire just because you picked a mode. Turning off is never refused, goes first, and nothing sent after it can relight the fire. See [Safety](#safety-off-always-wins). |

## Which integration is right for you?

| | This one | [Built-in Escea](https://www.home-assistant.io/integrations/escea/) | [Escea (local)](https://github.com/derekclapham/ha-escea) |
|---|---|---|---|
| Wi-Fi (Generation 3) fires | ✓ | | |
| On, off, temperature | ✓ | ✓ | ✓ |
| Boost and Flame effect | Preset and select | Fan mode | Preset |
| Fire's timers | ✓ | | ✓ |
| Diagnostics page | ✓ | | ✓ |
| Finds new fires automatically | ✓ (DHCP) | ✓ (broadcast) | |
| Follows IP address changes | ✓ | ✓ | |
| Clock drift warning | ✓ | | |
| Doesn't re-send old settings after a missed status update | ✓ (but see the lost-reply gap in 0.5.0 above) | [No](https://github.com/lazdavila/pescea/issues/8) | ✓ |

**Use only one.** Escea fires always reply to UDP port 3300, so only one program per computer hears each fire, even when the port is shared. Remove the built-in Escea integration (and the old snikch custom component) before adding this one. This integration warns you in Repairs if it finds another.

## Quick start

1. **Install** from the Marketplace (Home Assistant 2026.11 and later) or HACS with the button above, then restart Home Assistant. Other ways are under [Installation](#installation). You need Home Assistant **2025.8 or later**, the minimum set in `hacs.json`.
2. **Remove** any other Escea integration and restart again.
3. **Add the integration.** Leave the address blank to search, or type the fire's IP address. Ethernet fires may also pop up under **Discovered**.

That's it for Ethernet fires. On most of them the web page login is the serial number and PIN, which the fire reports itself, so the timers and diagnostics just work. If yours is different, you'll be asked.

**Wi-Fi fires** need two things first, both from Escea's instructions:

1. In the **Escea Smartheat app**, connect to the fire by Bluetooth (you need its PIN), go to **Fire Settings** and turn on **Escea NCAPI Settings**. If it isn't there, use **Check for Updates** on the same page (firmware 1.5.9 or later).
2. In your router, **reserve the fire's IP address** (shown with its MAC on the app's Wi-Fi settings page). The fire always uses DHCP and can't be found by searching.

### Requirements

- **Home Assistant 2025.8 or later.** Version 0.5.0 installs **aioescea 0.3.0**; Home Assistant installs it for you.
- **Ethernet fires:** Home Assistant on the same network, or able to reach the fire on UDP 3300 (and TCP 80 for timers and diagnostics). Search only works on the same network; across VLANs, type the IP address. Your **router must answer pings** from the LAN: the fire pings its gateway every 50 seconds and restarts its network connection if there's no reply.
- **Wi-Fi fires:** 2.4 GHz Wi-Fi, firmware 1.5.9 or later, NCAPI turned on, a DHCP reservation, and Home Assistant able to reach the fire on TCP 80.

## Installation

### Marketplace (Home Assistant 2026.11 and later)

1. Select the **Open in the Marketplace** button above. Or go to **Settings** > **Marketplace**, select **Add from link**, enter `olliemaller/ha-escea-fireplace` and select **Add**.
2. Open **Escea Fireplace** and select **Install**.

### HACS custom repository (Home Assistant 2025.8 to 2026.10)

1. In **HACS**, open the **⋮** menu > **Custom repositories**, add `https://github.com/olliemaller/ha-escea-fireplace` and choose type **Integration**.
2. Download **Escea Fireplace**.
3. Restart Home Assistant.

### Manual

1. Download `escea_fireplace.zip` from the [latest release](https://github.com/olliemaller/ha-escea-fireplace/releases/latest).
2. Unzip it into `config/custom_components/escea_fireplace/`.
3. Restart Home Assistant.

Then add the integration as in [Quick start](#quick-start).

## Tested with

From what the changelog and protocol notes record:

- **Home Assistant 2025.8** (the minimum) and the **latest release**, by the automated tests on every change.
- **Ethernet (Generation 2) fires:** built to Escea's LAN protocol specification v0.3, using frames captured from real fires. The 66 second lighting window and the flame effect quirk come from earlier projects' work on real fires, and the web page login fix in 0.2.2 came from testing on a real fire.
- **Wi-Fi (Generation 3) fires:** built to Escea's NCAPI document (640051, 2024), firmware 1.5.9 or later, and tested against a simulated fire.

No list of tested models yet. If it works (or doesn't) on yours, please say so in an [issue](https://github.com/olliemaller/ha-escea-fireplace/issues/new/choose) with the model and whether it's Ethernet or Wi-Fi.

## Entities

| Entity | Type | Notes |
|---|---|---|
| Fireplace | Climate | Heat/off, target, presets Normal / Boost / Flame effect |
| Power | Switch | |
| Mode | Select | Normal / Boost / Flame effect |
| Room temperature | Sensor | Measured by the fire |
| State | Sensor | Wi-Fi fires: off, starting, igniting, heating, pilot only, shutting down, error… |
| Remote | Binary sensor (diagnostic) | Wi-Fi fires: the fire can hear its remote (it needs to, to start) |
| Stored errors | Binary sensor | Wi-Fi fires: errors to check on the remote or app |
| Fault | Event | Wi-Fi fires: `ignition_failed` when the fire starts retrying a failed lighting, `fault` when it goes into error or stores a new error |
| Lighting or shutting down | Binary sensor | Ethernet fires: on for about a minute after a power change |
| Timer 1, Timer 2 | Switch (config) | Ethernet fires, needs the web page |
| Timer 1 on/off, Timer 2 on/off | Time (config) | Ethernet fires, needs the web page |
| Read web page now | Button (diagnostic) | Ethernet fires: reads the timers, clock and diagnostics straight away |
| Clock offset | Sensor (diagnostic) | Ethernet fires: minutes the fire's clock is ahead (+) or behind (−) |
| Gas drive, flue fan drive, room fan drive | Sensor (diagnostic) | Ethernet fires, % |
| Controller temperature | Sensor (diagnostic) | Ethernet fires |
| Pilot valve, thermal cut-out | Binary sensor (diagnostic) | Ethernet fires |
| Ready in, duct temperature, solenoid and gas valve current, ignition, B2/SV, B3, auxiliary, automation and flue fan override | Diagnostic, off by default | Ethernet fires. Turn on in the entity settings. B2/SV and B3 are the names the fire's diagnostics page gives to power outputs on its controller (B2 and B3 on DL models, SV on DX models) |

Mode and the thermostat's presets are on gas fires only. In flame effect mode the thermostat shows **idle** rather than heating, since flame effect is mostly for looks.

## How it works

### Wi-Fi fires

- The fire's state is read over NCAPI every 30 seconds, and changes are sent as one request each. Requests are spaced out, since the fire refuses requests that come too fast.
- If the fire can't hear its remote, the room temperature shows as unknown rather than an old reading.

### Ethernet fires

- **Live control and status** use the fire's UDP protocol on port 3300, polled every 30 seconds. Changes from the remote or app show up within 30 seconds.
- **Timers, clock and diagnostics** come from the fire's web page on port 80, read every 10 minutes (change it in **Configure**, or turn it off). The web server can only handle the odd request and stops answering if pushed, so it's read gently and backed off if it struggles. If it hasn't been read for 45 minutes, those entities show unavailable rather than an old value.
- **After it's turned on or off, the fire ignores commands for about 66 seconds** while it lights or purges (clears the firebox with its fan after turning off). Temperature and mode changes in that time are held and sent when it's ready, as long as the fire is still on. Nothing is ever held for a fire that's been turned off, and turning on is never held.
- **Choosing Boost or Flame effect while the fire is off would light it** (that's how Escea fires work), so it's refused. Turn it on first; you can pick the mode straight away.

### Safety: Off always wins

The fire is gas, so turning it off is treated differently from everything else.

- **Off jumps the queue.** An Off is sent ahead of any change still waiting to go, and is never held or refused.
- **Nothing sent after an Off can relight the fire.** If you turn it on and straight off again, or pick Boost or Flame effect while Off is being sent, the later command is dropped rather than lighting a fire you just turned off. Wi-Fi fires get the same check for Boost and Flame effect.
- **Nothing that can light the fire is resent blindly.** If an Ethernet fire's reply is lost, its state is read first. If it reads off, someone may have turned it off since, so it's left off and you get an error. Wi-Fi fires are sent the command once, and you get an error if they don't answer.
- **Every Off is checked**, even one that failed to send: about 68 seconds later on Ethernet fires, even if they read off sooner, because a fire that's just been lit ignores Off and can still read as off; and about 30 seconds later on Wi-Fi fires. If the fire got the Off but doesn't report off, Off is sent once more; if it's still burning after that, a Repairs issue says the fire won't turn off. If either Off can't be sent, it's tried again about every 30 seconds (the first time within seconds of you turning it off) until it gets through, for about 10 minutes, and a Repairs issue tells you meanwhile. The check survives a restart, but if the fire can't be checked for 10 minutes, Off isn't sent again, since someone may have lit it; if it's on, a Repairs issue tells you. If an Ethernet fire is lit with the remote, the Escea app or its own timer within about a minute after an Off from Home Assistant, this check turns it off again. Modes held during the lighting window are dropped.
- **Timer saves can't undo an Off.** The fire's timer form also carries its power switch, so timers can't be saved while the fire still reads on after an Off (up to about a minute). A save that hasn't gone yet is stopped if you turn the fire off; after one that has, the fire is read and turned off again if the form relit it.
- **Unavailable means unavailable.** A good read of the web page doesn't mark the entities available while the fire itself isn't answering. The serial number is checked before anything that can light the fire is sent, and a fire that doesn't give one isn't lit. If DHCP has given the fire's address to a different fire, the entities go unavailable and commands are refused until the right fire is found.

## Automations

Warm the lounge before you get home, but only if someone's home:

```yaml
triggers:
  - trigger: zone
    entity_id: person.alex
    zone: zone.home
    event: enter
conditions:
  - condition: numeric_state
    entity_id: sensor.escea_123456_room_temperature
    below: 18
actions:
  - action: climate.set_temperature
    target:
      entity_id: climate.escea_123456
    data:
      hvac_mode: heat
      temperature: 22
```

Tell me when the fire can't light or has a fault (Wi-Fi fires):

```yaml
triggers:
  - trigger: state
    entity_id: event.escea_123456_fault
    not_from: unavailable
actions:
  - action: notify.notify
    data:
      message: >-
        Fireplace: {{ 'lighting failed' if trigger.to_state.attributes.event_type
        == 'ignition_failed' else 'fault' }} (state {{
        trigger.to_state.attributes.state }})
```

Tell me when the maximum run time turned the fire off:

```yaml
triggers:
  - trigger: event
    event_type: escea_fireplace_auto_off
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.event.data.name }} was on for {{ trigger.event.data.hours }} hours, so it was turned off."
```

Turn it off when everyone leaves:

```yaml
triggers:
  - trigger: state
    entity_id: zone.home
    to: "0"
actions:
  - action: climate.turn_off
    target:
      entity_id: climate.escea_123456
```

## Options

Under **Settings → Devices & services → Escea Fireplace → Configure**:

| Option | Default | What it does |
|---|---|---|
| Lock lighting | Off | All fires. Refuses to turn the fire on, choose Boost or Flame effect, turn a timer on, or change when a timer lights the fire. This covers scenes, automations, voice assistants and HomeKit. Turning off always works. It doesn't affect the remote, the Escea app or timers that are already on. |
| Maximum run time | 0 (off) | All fires. Turns the fire off once it has been on for this many hours (1 to 12). It only ever turns the fire off. |
| Read the fire's web page (Ethernet fires) | On | Timers, clock and diagnostics. Turn it off if the web page gives you trouble; control carries on over UDP. |
| Minutes between reads (Ethernet fires) | 10 | 5 to 60. The web server is fragile, so keep this at 10 unless you have a reason. |

When adding an Ethernet fire you may be asked for the **web page login** (username and password). It's usually the serial number and PIN, tried for you. Leave the password blank to skip it. To add or change it later, open the fireplace's **⋮ → Reconfigure** and enter the password (leave it blank to keep the current one).

The fire's web page is slow, often 10 to 20 seconds a page. If it doesn't answer while you're adding the fire, the login is saved anyway and checked on the first read; if it's wrong, Home Assistant asks you to fix it.

### How the maximum run time counts

- The count starts when Home Assistant sees the fire on, and stops when it sees it off. Turning the fire off and on again starts a fresh count. On Wi-Fi fires, an error or unknown state doesn't stop it.
- The start time is saved, so the count carries on over a reload or restart. Home Assistant can't tell whether someone turned the fire off and on while it was down, so the fire can be turned off early after a restart, and straight away if it's past the limit. A saved start over 24 hours old is ignored, unless the fire had already reached the limit and wasn't seen off since.
- When it acts, it logs a warning and fires an `escea_fireplace_auto_off` event with the fire's `name`, `entry_id` and `hours`. If the fire doesn't answer, it tries again every 30 seconds; if it's still on afterwards, every 2 minutes. After three tries a Repairs issue says the fire won't turn off.

## Run hours and gas use

The integration doesn't count these itself, because Home Assistant's helpers already do it from the power switch.

**Run hours:** **Settings → Devices & services → Helpers → Create helper → History stats**. Name it `Fireplace run hours today`, pick `switch.escea_123456_power`, state `on`, type **Time**, and a period such as today (start `{{ today_at() }}`, end `{{ now() }}`). For a running total by month, feed it into a **Utility meter** helper.

**Gas use:** Escea doesn't publish a burner rate for each model that the fire reports, so you enter your own. Find your model's gas input (MJ/h) in its manual, create a **Number** helper `input_number.fireplace_mj_per_hour`, then a **Template sensor** helper:

```jinja
{{ (states('sensor.fireplace_run_hours_today') | float(0)
    * states('input_number.fireplace_mj_per_hour') | float(0)) | round(1) }}
```

with unit `MJ`, device class **Energy** and state class **Total increasing**. It's an estimate at full flame: the fire turns its gas down once the room is warm, so real use is lower.

## Known limitations

- **Ethernet fires:** fires always reply to UDP port 3300. On Linux and macOS the port is shared (aioescea 0.3.0), so a second Home Assistant or another Escea tool on the same machine can start alongside this one, but the operating system gives each fire's replies to only one of them; the other keeps going unavailable for that fire. To run two that control the same fire, give each its own IP address or use two machines. On Windows, or if the other program won't share, a Repairs issue says the port is taken.
- **Ethernet fires** ignore commands for about 66 seconds after turning on or off. Temperature and mode are held until then; turning on again isn't.
- **Wi-Fi fires** have no timers or diagnostics through Escea's API, and can't be found by searching: they need a DHCP reservation.
- Fan boost and flame effect are on gas fires only.
- The fire's clock can't be set from Home Assistant. If it drifts, a Repairs issue says so; set it on the remote.

## Troubleshooting

| Problem | Try |
|---|---|
| Search finds nothing | Type the IP address. Ethernet fires' MAC addresses start `AC:DE:48`. Wi-Fi fires are never found by searching. |
| Wi-Fi fire won't add | Check Escea NCAPI Settings is on in the Smartheat app, and open `http://<fire's IP>/` in a browser: it should show a short block of JSON. |
| Wi-Fi fire won't light | Check the **Remote** sensor: the fire needs to hear its remote to start. |
| Keeps going unavailable | Make sure no other Escea integration is installed. Make sure your router answers pings from the LAN. |
| Timers and diagnostics unavailable | Open `http://<fire's IP>` in a browser. If it doesn't load, turn the fire off at the wall for a minute. |
| Fire never gets an IP address | A known controller fault: power cycle it. If it recurs, set your DHCP server to broadcast its offers to the fire's MAC address. |

### Debug logging

The quickest way: go to **Settings** > **Devices & services** > **Escea Fireplace**, open the **⋮** menu and select **Enable debug logging**. Make the problem happen, then select **Disable debug logging**; Home Assistant downloads the log.

To keep it on across restarts, add this to `configuration.yaml` and restart:

```yaml
logger:
  logs:
    custom_components.escea_fireplace: debug
    aioescea: debug
```

### Diagnostics

Go to **Settings** > **Devices & services** > **Escea Fireplace**, open the **⋮** menu on the fire and select **Download diagnostics**. The web page login, PIN and serial number are removed. Attach it, with a debug log, to any [bug report](https://github.com/olliemaller/ha-escea-fireplace/issues/new/choose).

## Help and contributing

- Something not working? Check [Troubleshooting](#troubleshooting), then [open an issue](https://github.com/olliemaller/ha-escea-fireplace/issues/new/choose).
- Found a security problem? Report it privately; see the [security policy](https://github.com/olliemaller/ha-escea-fireplace/blob/main/SECURITY.md).
- Want to help? Read [CONTRIBUTING](https://github.com/olliemaller/ha-escea-fireplace/blob/main/CONTRIBUTING.md).

## Removing the integration

1. Go to **Settings → Devices & services → Escea Fireplace**, open the **⋮** menu on the fire and choose **Delete**.
2. If you installed it through HACS, remove it there too, then restart Home Assistant.

The fire itself is untouched: its timers, clock and settings stay as they were.

## Credits

Built on [aioescea](https://github.com/olliemaller/aioescea). Thanks to [snikch/climate.escea](https://github.com/snikch/climate.escea) (Mal Curtis), [lazdavila/pescea](https://github.com/lazdavila/pescea) (Laz Davila) and [derekclapham/ha-escea](https://github.com/derekclapham/ha-escea) (Derek Clapham), whose work this builds on.

## Licence

[MIT](LICENSE)
