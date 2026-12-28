# Protocol notes

**Only the items in [Verified findings](#verified-findings) are verified by this project.** All other information comes from other open-source projects. Each item must be tested on a real light before pyfluval uses it for control.

## Sources

| Project | License | Relevance |
| --- | --- | --- |
| [cryystyy/fluval-plant-pro-4-homeassistant](https://github.com/cryystyy/fluval-plant-pro-4-homeassistant) | MIT | Protocol notes for the Plant Pro 4.0. The author reports tests on a real light. |
| [SH1FT-W/fluval](https://github.com/SH1FT-W/fluval) | Apache-2.0 | Home Assistant integration. Lists the Plant 4.0, but not as tested on hardware. |
| [mrzottel/fluvalble](https://github.com/mrzottel/fluvalble) | Apache-2.0 | Home Assistant integration for Fluval BLE lights. Includes an encryption module. |

## Plant 3.0 and Plant 4.0

The sources report two different protocols:

- **Plant 3.0:** an older, encrypted protocol.
- **Plant 4.0:** a newer protocol without encryption. It uses CBOR, a compact binary data format.

pyfluval targets the Plant 4.0 first.

## Reported Plant 4.0 protocol

### GATT

| UUID | Use |
| --- | --- |
| `FFF0` | Service |
| `FFF1` | Notifications from the light |
| `FFF2` | Commands to the light |

No pairing or authentication is reported.

### Messages

| Message | Bytes | Changes the light |
| --- | --- | --- |
| Request full status | `D0 FF` | No |
| Set MANUAL mode | `D1 A1 01 00` | Yes |
| Set AUTO mode | `D1 A1 01 01` | Yes |
| Set PRO mode | `D1 A1 01 02` | Yes |
| Set clock | `CD`, then year, month, day, weekday, hour, minute, second | Yes |

A status message starts with `D2`, followed by a CBOR map. One message can be split across several notifications.

| Key | Meaning |
| --- | --- |
| 0 | Firmware version in one source, parameter count in another |
| 1 | Mode: 0 MANUAL, 1 AUTO, 2 PRO |
| 2 | Power |
| 3 to 7 | Channel levels |
| 13 | PRO schedule |

## Discovery plan

Each step needs the result of the previous one. Steps 1 and 2 send no application data to the light.

1. **Scan.** Record the device name, service UUIDs and manufacturer data.
2. **Connect and list GATT.** Record services, characteristics, descriptors and properties. Compare them with the table above.
3. **Read the status.** Subscribe to `FFF1`, then write `D0 FF` to `FFF2`. This is a write at the Bluetooth level, but it is reported to only request data.
4. **Confirm the mode key.** Change the mode in the official app, disconnect the app, and read the status again. Repeat for all three modes.
5. **Set PRO mode.** Only after step 4 succeeds, set MANUAL in the app, then send the PRO command. Confirm the result in the status and in the app. Check that the schedule did not change.
6. **Test a power cut.** Read the status before and after a real power cut. Compare all keys.

If the results do not match the reports, capture the Bluetooth traffic of the official Android app with the Android "Bluetooth HCI snoop log" developer option.

## Open questions

- What time does the clock have after a power cut? It was wrong after three cuts of about 1 minute and one of about 5 minutes. A reset to midnight fits these results, but it is not proven. Shorter and longer cuts are not tested.
- Is there a way to read the clock? None of the reviewed notes describes one, and the status does not appear to contain it. Without it, a program cannot detect a wrong clock.
- Can a power cut change the mode? The mode stayed PRO in four tests. Pressing the power button changed it to MANUAL.
- What does key 2 mean? It is reported as power, but it was false while the light was on in PRO mode.
- How accurate is the clock after the clock command? Only the light output was checked, once around midday and three times in the evening. The weekday value was tested only on a Saturday.
- Does the Bluetooth address stay the same after a power cut? The name and the macOS UUID stayed the same. The real address is visible on Linux, but it was not compared before and after a power cut yet.

## Verified findings

Add each result here with the date, light model, firmware version, and test steps. Do not include device addresses.

### 2026-12-26: scan and GATT services

- **Light:** Plant 4.0. The firmware version is unknown, because these steps do not read it.
- **Computer:** macOS 26.7, `bleak` 3.1.0.
- **Test steps:** close the Fluval app, run `pyfluval scan`, then run `pyfluval info` twice by name and once by UUID. Nothing was written, and no notifications were enabled.

**Scan**

- The advertised name has the format `Plant4.0_XXXXXX`, with six hexadecimal digits.
- The light does not advertise the `FFF0` service, so a scan cannot filter on it.
- It advertises five other 16-bit service UUIDs, and manufacturer data with company ID `0xFFFF`. Both contain the six digits from the name, and probably the full Bluetooth address. Treat them as private data.
- The light did not appear in every 10-second scan (signal about -74 dBm). With a 60-second limit, all three `info` runs found it. They took 3, 10 and 21 seconds.

**GATT**

All three `info` runs returned the same result. The connection worked without pairing.

| UUID | Type | Properties | Descriptors |
| --- | --- | --- | --- |
| `FFF0` | Service | | |
| `FFF1` | Characteristic | notify | `2902` |
| `FFF2` | Characteristic | write, write-without-response | None |
| `FFF3` | Characteristic | notify, write, write-without-response | `2902` |

- `FFF0`, `FFF1` and `FFF2` match the reported table. The status messages are verified in the next section.
- `FFF3` is not in the reported table, and its use is unknown. Do not write to it.
- No characteristic supports reading, so the status needs notifications.
- macOS can hide some standard services, such as Generic Access. The list on Linux may be longer.

### 2026-12-26: status and mode values

- **Light:** Plant 4.0. The firmware version is unknown. No status key is confirmed as the firmware version.
- **Computer:** macOS 26.7, `bleak` 3.1.0.
- **Test steps:**
  1. Close the Fluval app.
  2. Connect, subscribe to `FFF1`, write `D0 FF` to `FFF2` once with response, record the notifications for 5 seconds, and disconnect.
  3. Set MANUAL in the app, change nothing else, close the app, and repeat step 2. Do the same for AUTO and PRO.
  4. Compare all keys between the reads.

**Mode**

| Mode set in the app | Value of key 1 |
| --- | --- |
| MANUAL | 0 |
| AUTO | 1 |
| PRO | 2 |

Only key 1 changed between the reads. All other bytes were identical. This also shows that the status request did not change any value in the status.

**Status message**

- The light replies to `D0 FF` with `D2` and one CBOR map, less than 0.1 seconds after the write.
- The message was 144 bytes long and arrived in one notification on macOS. A split message was not observed. pyfluval joins the parts if the light splits a message, but this is tested only with synthetic data.
- The light sent nothing else during the 5 seconds.
- The map has 16 keys, 0 to 15, in this format:

| Key | CBOR type | Notes |
| --- | --- | --- |
| 0 | Unsigned integer | Meaning not verified |
| 1 | Unsigned integer | Mode, verified |
| 2 | Boolean | Reported as power, not verified |
| 3 to 7 | Unsigned integer | Reported as channel levels, not verified |
| 8, 9 | 3 bytes | Not in the reported table |
| 10 | 2 bytes | Not in the reported table |
| 11, 12 | 5 bytes | Not in the reported table |
| 13 | 85 bytes | Reported as the PRO schedule, not verified |
| 14 | Unsigned integer | Not in the reported table |
| 15 | 6 bytes | Not in the reported table |

- No key is confirmed as a clock. All values except the mode were the same in reads several minutes apart, so the status does not appear to contain a running clock.
- The values can contain the user's schedule. Do not publish a raw status.
- In two of ten attempts, a 60-second scan did not find the light. The next attempt found it each time.

**Command:** `pyfluval status` showed the correct mode on the light for MANUAL, AUTO and PRO. The hardware test also passed.

### 2026-12-26: PRO command

- **Light:** Plant 4.0. The firmware version is unknown.
- **Computer:** macOS 26.7, `bleak` 3.1.0.
- **Test steps:**
  1. Set MANUAL in the app and close the app.
  2. Read the status, write `D1 A1 01 02` to `FFF2` once with response, and read the status again.
  3. Compare all keys, and check the mode and the schedule in the app.

**Results**

- The mode changed from MANUAL to PRO. No other key changed, and the app showed PRO with the same schedule.
- About 1 ms after the write was confirmed, the light sent `D2 A1 01 02`: a status that contains only the mode. This is not the reply to a status request, so pyfluval does not use it as confirmation.
- `pyfluval mode pro` also changed the light from MANUAL to PRO later on the same day, and only key 1 changed. When the light was already in PRO mode, the command reported this and sent only the status request.
- The MANUAL and AUTO commands are not tested.

**PRO schedule**

Key 13 is the PRO schedule. Its values matched the schedule in the app. The first byte is the number of time points. Each time point has 7 bytes: hour, minute, and five levels in percent, in the order pink, blue, cold white, white, warm white.

### 2026-12-26: power cut and clock

- **Light and computer:** the same as in the previous section.
- **Test steps:**
  1. With the light in PRO mode, read the status and close the app.
  2. Unplug the light for about 5 minutes and plug it in again. Keep the app closed until the end of the test.
  3. Find the light by name and by UUID, read the status, and compare all keys. Compare the light output with the schedule.
  4. Press the power button once and read the status.
  5. Run `pyfluval mode pro`, read the status, and check the light output.
  6. Write the current local time to `FFF2` once with response, read the status, and check the light output.

| Moment | Mode | Key 2 | Power button | Light output |
| --- | --- | --- | --- | --- |
| Before the power cut | PRO | true | Not recorded | Not recorded |
| After the power cut | PRO | true | Green | Off, but the schedule required a bright light |
| After one press of the power button | MANUAL | false | Red | Off |
| After `pyfluval mode pro` | PRO | false | Green | Off |
| After the clock command | PRO | false | Green before the command | Bright |

**Results**

- **Mode:** it stayed PRO after the power cut. The press of the power button changed it to MANUAL.
- **Schedule:** it stayed in the light. No key changed after the power cut.
- **Identification:** the light had the same name and the same macOS UUID.
- **Clock:** the light did not keep the correct time. Setting PRO mode did not repair the output. The clock command did.
- **Clock command:** `CD`, then year minus 2000, month, day, ISO weekday (Monday is 1), hour, minute and second, each as one byte. For example, 2026-10-07 19:42:00 is `CD 1A 0A 07 03 13 2A 00`. The light confirmed the write, sent no notification in the next 3 seconds, and changed no key in the status.
- **Recovery:** in this test, PRO mode alone was not enough. Recovery must also set the clock. `pyfluval clock sync` sends this command.

### 2026-12-26: `pyfluval clock sync` after a short power cut

- **Light:** Plant 4.0. The firmware version is unknown.
- **Computer:** macOS 26.7, `bleak` 3.1.0.
- **Test steps:**
  1. With the light in PRO mode and the app closed, read the status. Choose a time when the schedule requires light. In this test it required a dim light.
  2. Unplug the light for about 1 minute and plug it in again. Keep the app closed until the end of the test.
  3. Read the status, and compare the light output with the schedule.
  4. Run `pyfluval clock sync` once, read the status, and check the light output.
  5. Repeat steps 1 to 4 two times on the same evening. The app was open between the tests and closed during them.

The table shows the first test. In the other two tests, the light was also off after the power cut and on after the command.

In the first two tests, `clock sync` subscribed to `FFF1` before the write. In the third test, it used the final version, which only writes to `FFF2`.

| Moment | Mode | Power button | Light output |
| --- | --- | --- | --- |
| Before the power cut | PRO | Not recorded | Dim, as the schedule required |
| After the power cut | PRO | Green | Off |
| After `pyfluval clock sync` | PRO | Not recorded | The same as before the power cut |

**Results**

- A power cut of about 1 minute is enough to make the clock wrong. This happened in all three tests.
- `pyfluval clock sync` repaired the output in all three tests. The PRO command was not needed.
- The light applies the clock command without a subscription to notifications.
- No status key changed after the power cut or after the clock command. The mode and the schedule stayed the same.
- The light output was checked by eye. The exact time of the clock is not verified.

### 2026-12-27: `pyfluval monitor --once`

- **Light:** Plant 4.0. The firmware version is unknown.
- **Computer:** macOS, selected by the macOS UUID.
- **Test steps:**
  1. Close the Fluval app. With the light in PRO mode, read the status, run `pyfluval monitor --once`, and read the status again.
  2. Set MANUAL in the app, close the app, and repeat step 1.
  3. Compare all keys between the reads.

| Mode before | Commands sent | Mode after | Changed keys |
| --- | --- | --- | --- |
| PRO | Clock | PRO | None |
| MANUAL | PRO, then clock | PRO | Only key 1 |

**Results**

- Both cycles succeeded in one connection. In MANUAL mode, the light confirmed PRO about 0.1 seconds after the command, and the whole exchange took less than 0.3 seconds after the first status.
- After the MANUAL test, the light output matched the schedule. This was checked by eye.
- The first attempt of step 1 did not find the light in the 30-second scan. The command reported this, sent nothing, and returned exit code 1. The next attempt found the light after about 18 seconds.

### 2026-12-27: `pyfluval monitor` on Linux

- **Light:** Plant 4.0. The firmware version is unknown.
- **Computer:** Ubuntu Server 26.04, selected by the Bluetooth address. The signal was about -78 dBm. The system clock was synchronized, and the logs used UTC.
- **Test steps:**
  1. Close the Fluval app. Run `pyfluval scan`, then `pyfluval monitor --once` until it succeeds.
  2. Run `pyfluval monitor` for about 12 minutes with an interval of 60 seconds and a retry delay of 10 to 30 seconds. Then press Ctrl+C.

**Results**

- `monitor --once` succeeded on the third attempt. The first two attempts found the light, but the connection timed out. They sent nothing and returned exit code 1.
- The continuous monitor completed 9 of 11 cycles. The two failures came one after the other: the device was no longer known to the system, and then the connection timed out. The next attempt succeeded, about 2 minutes after the last success.
- In the successful cycles, reading the mode took 10 to 22 seconds from the start of the cycle. This includes the scan.
- All nine successful cycles reported PRO mode, so they sent only the clock. The light acknowledged each clock command. Each sent time was the correct local time for `America/Toronto`. The two failed cycles did not read the mode and sent nothing.
- Ctrl+C during a wait stopped the monitor with exit code 0.
- Not tested yet on Linux: restoring PRO mode, and a stop during an exchange.
- Not tested yet on any system: recovery of the monitor after a power cut.
