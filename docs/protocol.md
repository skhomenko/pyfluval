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

- Does the light keep the correct time after a power cut? PRO mode follows a schedule, so a wrong clock could make the light run at the wrong time, even in PRO mode. The official app may set the clock when it connects, and recovery may need to do the same.
- Is there a way to read the clock? None of the reviewed notes describes one.
- Does the PRO schedule stay in the light after a power cut?
- Does the Bluetooth address stay the same after a power cut?
- Does the Plant 4.0 use the same control messages as the Plant Pro 4.0? The status request, the status format and the mode values match the reports. The control messages are not tested.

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
