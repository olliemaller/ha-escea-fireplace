# Changelog

## Unreleased

Safety release. Needs the next aioescea release.

**Added**

- Lighting lock (all fires): an option, off by default, that stops Home Assistant from lighting the fire. Turning on, Boost, Flame effect, turning a timer on and changing when a timer lights the fire are refused, from scenes, automations, voice assistants and HomeKit too. Turning off always works.

**Gas safety**

- A command that can light the fire is no longer resent when the fire's reply is lost, because someone may have turned the fire off with the remote meanwhile. On Ethernet fires the state is read instead; if it reads off, it's left off and you get an error. On Wi-Fi fires On, Boost and Flame effect are sent once and you get an error; the state isn't read until the next poll.
- An Off that fails is tried again as soon as the fire answers. If that fails too and the fire is on, the Repairs issue is raised straight away and Off is tried about every 30 seconds until it gets through, for about 10 minutes, unless the fire reads off or you turn it on. Before, you only got the error.
- Off no longer waits for another command to the thermostat or a timer switch to finish.
- Wi-Fi fires: Off goes ahead of anything queued, is retried if the fire doesn't answer, and is checked afterwards like on Ethernet fires, with the same Repairs issue.
- Wi-Fi fires: the serial number is checked on every read, so if DHCP gives the address to another fire, the entities go unavailable and commands are refused. A reply without a serial number doesn't make the entities unavailable.
- Before anything that can light an Ethernet fire is sent, or a timer saved, its serial number is checked, not only every 10 minutes.
- Timers can't be saved while the fire still reads on after an Off (up to about a minute), because the timer form also carries the power switch. An Off is also checked for right as the form is sent.
- Maximum run time: an error or unknown state on a Wi-Fi fire no longer stops the count. The start time is saved, so a reload or restart carries on counting instead of starting again. A fire past its limit when Home Assistant starts is turned off then, even if someone relit it while Home Assistant was down. A saved start over 24 hours old is ignored, unless the limit had already been reached.
- Maximum run time: a Wi-Fi fire lit again straight from an error state after the limit gets a new run, instead of being turned off about 2 minutes later.
- The check after an Off, and the lighting window, survive a reload or restart. If the fire can't be checked for 10 minutes, Off isn't sent again, because someone may have lit the fire since.
- Ethernet fires: every Off is now checked about 68 seconds later, even if the fire last read as off or reads off sooner. A fire just lit with the remote could still read as off, and ignores Off while it lights, so an Off then could leave it burning. A fire lit with the remote, the Escea app or its own timer within about a minute after an Off from Home Assistant is therefore turned off again; turning it on from Home Assistant isn't affected.
- An Off that failed and got through on the next try still gets its second Off later if the fire ignored it.
- The second Off, sent when the fire ignored the first, is also tried until it gets through.
- Removing a fire clears its Repairs issues.
- If an Off couldn't be checked for 10 minutes and the fire is on, a Repairs issue now says so. Before, only the log did.
- Maximum run time: a fire that never went off after reaching its limit is turned off again after a reload or restart, even if it was lit over 24 hours ago, instead of getting a new run.
- Wi-Fi fires: a fire that doesn't give its serial number isn't lit (On, Boost and Flame effect give an error), because it could be another fire. Turning off still works.
- Turning off a fire that hasn't been read as off in the last 35 seconds counts as a real shutdown, because someone may have lit it since: Ethernet fires then can't be turned on for about 66 seconds.
- Wi-Fi fires: an impossible temperature from the fire shows as unknown. Before, it made the whole reading fail, so after a restart of Home Assistant neither turning off nor the maximum run time worked until the fire sent a good one.
- Wi-Fi fires: in an error or unknown state the thermostat and the power switch show unknown instead of off, because the fire may still be burning. Automations that wait for `off` no longer take an error for it. Turning off works as before, and toggling the power switch or the thermostat in that state turns the fire off instead of lighting it. Before a toggle lights the fire it reads the fire's state again, and a fire that is still shutting down gets Off once more, so a second tap doesn't light it.

**Fixes**

- Turning off reading the web page clears the Repairs issue about the fire's clock, which could no longer notice the clock being put right.
- Removing the last Ethernet fire clears the Repairs issues about UDP port 3300 and another Escea integration.

## 0.5.0

Released 14 December 2026. Needs aioescea 0.3.0.

- UDP port 3300 can be shared with other programs on the same machine (Linux and macOS), so a second Home Assistant or another Escea tool no longer stops this one from starting. Fires always reply to port 3300, so each fire still answers only one of them; the README explains the limit.

## 0.4.0

Released 13 December 2026. Safety release. Needs aioescea 0.2.0.

**Gas safety**

- Off always wins (aioescea 0.2.0). Pressing On and then Off quickly, or choosing Boost or Flame effect while Off was being sent, could leave the fire burning. Off is now sent ahead of anything else, and nothing that could light the fire is sent after it. Wi-Fi fires get the same check for Boost and Flame effect.
- An Off is checked once the fire is ready (about 68 s later). If the fire is still burning, Off is sent once more; if that doesn't work either, a Repairs issue says the fire won't turn off. Modes held while the fire lit are dropped.
- Turning the fire off while a timer was saving could be undone, because the timer form also carries the power switch. A save that hasn't been sent yet is now stopped, and after one that has, the fire is read and turned off again if the form relit it.
- Maximum run time: if the fire is still on after an auto-off, Off is tried again every 2 minutes instead of after another full run, and after three tries a Repairs issue is raised.

**Fixes**

- A web page read no longer marks the entities available while the fire itself isn't answering.
- Every few minutes the integration checks that the fire at the saved address is still the same one (its serial number). If DHCP has given the address to another fire, the entities go unavailable and commands are refused until the right fire is found.
- A malformed reply from the fire counts as a failed poll (and toward rediscovery) instead of logging a traceback, and gives a translated error for commands.
- UDP port 3300 is released while a failed setup waits to retry.
- The address you type must be an IP address or hostname.
- DHCP discovery no longer probes a fire that's already set up (it only updates the address), and tries UDP before the Wi-Fi fires' HTTP API, so the Ethernet fires' fragile web page isn't hit.
- Workflows: every action is pinned to a commit, checkouts don't keep the token, the release workflow's write access is limited to the jobs that need it, and Dependabot watches the actions.

## 0.3.2

Released 7 December 2026.

- Diagnostics now redact the fire's address along with the login, PIN and serial.
- A setup flow that adds no fire no longer keeps UDP port 3300 open: discovery and identify close the shared socket when no loaded fireplace uses it.
- Workflows: hassfest and the HACS action are pinned to commits.

## 0.3.1

Released 30 November 2026.

- New logo and Home Assistant brand images, and a matching README header. No behaviour changes.

## 0.3.0

Released 25 November 2026. Needs aioescea 0.1.4.

**Added**

- Maximum run time (all fires): an option, off by default, that turns the fire off once it has been on for 1 to 12 hours. It only ever turns the fire off. The count starts when Home Assistant sees the fire on and starts again whenever it's turned off and on. Nothing is saved over a restart, so a fire that's on when Home Assistant starts is counted from then: it can run longer than the limit after a restart, but it's never turned off early. When it acts it logs a warning and fires an `escea_fireplace_auto_off` event. Wi-Fi fires now have a Configure page for this.
- Fault event (Wi-Fi fires): `ignition_failed` when the fire starts retrying a failed lighting, and `fault` when it goes into error or stores a new error. Shows in the logbook and can trigger a notification.

**Docs**

- How to count run hours and estimate gas use with Home Assistant's History stats and Template helpers, and automation examples for the new event and the maximum run time.

## 0.2.3

Released 24 November 2026. Needs aioescea 0.1.4.

**Fixed**

- Saving a timer could turn the fire back on. The timer form on the fire's web page also carries its power switch, and the power was read once, before a web login that can take a minute. If the fire was turned off in that time, the save turned it back on. The power is now read again right before the form is sent (and again before a resend after an expired login), and if the fire was turned on or off since the save started, nothing is sent and you get an error asking you to try again.
- Saving one timer could undo a change made to the other in the Escea app, because the other timer came from a reading up to 45 minutes old. Both timers are now read fresh as part of the save.
- On Wi-Fi fires, choosing Boost or Flame effect checks whether the fire is on by asking it, not from the last 30 second poll, since either would light a fire that had been turned off since.
- Saving a timer while the fire can't be reached gives the usual "didn't answer" message instead of a raw error.
- After the fire moves to a new IP address, the device page's link to its web page follows it.

**Docs**

- The temperature range is right for Wi-Fi fires (10-38 °C). New sections for installing through HACS or by hand, debug logging, diagnostics, troubleshooting, what it's been tested with, and getting help. New security policy, contributing guide and bug report form.

**Other**

- The tests run on macOS too, and the checks fail if the pinned aioescea isn't on PyPI instead of quietly testing its unreleased main branch.

## 0.2.2

**Fixed**

- The web page login still timed out on a real fire after 0.2.1, so timers, the clock and diagnostics stayed unavailable. The fire's web server only reads the first network packet of a request, and the login form arrived in a second one. aioescea 0.1.3 sends the whole request in one packet.

## 0.2.1

**Fixed**

- A correct web page login (serial number and PIN) was reported as "didn't answer" on fires whose web page is slow, so timers and diagnostics couldn't be set up. The web page now gets 30 s per page and 60 s to log in (aioescea 0.1.2), and a login that can't be checked during setup is saved anyway. If it's wrong, the first web page read asks you to fix it.

**New**

- **Reconfigure** can now add or change the web page login, so a fire added with the web page skipped can get timers and diagnostics later without removing it.

## 0.2.0

- New **Read web page now** button (Ethernet fires): reads the timers, clock
  and diagnostics straight away instead of waiting up to 10 minutes. It also
  clears any backoff after the page struggled.
- In flame effect mode the thermostat shows **idle** rather than heating,
  since flame effect gives very little heat.

## 0.1.2

- Fixed: when asked for the web page login while adding a fire, leaving the
  password blank to skip it failed with an error, because the username box
  is filled in for you. A blank password now skips it, as the form says.
- Every module is fully tested (CI fails below 95%) and type checked with
  `mypy --strict`, and `quality_scale.yaml` records where the integration
  stands against Home Assistant's quality scale.
- On Home Assistant 2026.10 and later, the config flow uses `probatio`, the
  schema library Home Assistant moved to.
- Docs: options, known limitations, and removing the integration.

## 0.1.1

Fixes, and needs aioescea 0.1.1.

- Wi-Fi (Generation 3) fires are now found by DHCP, and a known one that
  moves to a new address is updated automatically. Before, DHCP only knew
  how to talk to Ethernet fires.
- Turning off a fire that's already off (say, a nightly "make sure it's off"
  automation) no longer blocks turning it on for 66 seconds.
- The fire's web page is read in the background after setup. A slow page
  could hold up the status poll, and the refresh after a command, for 10
  seconds or more.
- Saving a timer after the web login has expired logs in again instead of
  failing.
- Half degrees held while the fire lights now round up (22.5 °C sets 23 °C).
- Diagnostics no longer include the serial number from a Wi-Fi fire's
  status.
- The web page options are hidden for Wi-Fi fires, which have no web page.
- The Wi-Fi fire check when adding by address gives up after 5 seconds
  instead of 10.
- Manifest categories (`climate.thermostats_heating`), and brand images
  trimmed to Home Assistant's rules.

## 0.1.0

First release. A rebuild of [snikch/climate.escea](https://github.com/snikch/climate.escea) on the new [aioescea](https://github.com/olliemaller/aioescea) library.

- **Generation 3 Wi-Fi fires** through Escea's NCAPI: on/off, temperature (10-38 °C), Boost and Flame effect, plus what the fire is doing (starting, igniting, heating, pilot only, shutting down, error), whether it can hear its remote, and stored errors.
- Set up from the UI: search every network, type an address, or accept a fire found when it joins the network (DHCP, MAC `AC:DE:48`).
- Thermostat with Normal, Boost and Flame effect presets, plus a power switch, mode select and room temperature sensor.
- The fire's two built-in timers, as switches and times you can change.
- The fire's diagnostics page as sensors: gas drive, fan drives, pilot valve, thermal cut-out, controller temperature and more.
- Logs in to the fire's web page with its serial number and PIN automatically.
- Holds temperature and mode changes made while the fire is lighting and sends them when it's ready. Drops them if the fire is turned off.
- Never re-sends an old command, so it can't re-light a fire turned off with the remote or app.
- Refuses Boost or Flame effect while the fire is off, since that would light it.
- Follows the fire to a new IP address.
- Repairs issues for a drifting fire clock, a busy UDP port 3300, or another Escea integration installed.
- Diagnostics download with the login, PIN and serial number removed.
- Reconfigure (change address), reauthenticate (web login) and options (web page on/off and how often).
