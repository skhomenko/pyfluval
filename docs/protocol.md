# Protocol notes

**Nothing in this document is verified by this project yet.** The information below comes from other open-source projects. Each item must be tested on a real light before pyfluval uses it for control.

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
- Does the Plant 4.0 use the same messages as the Plant Pro 4.0?

## Verified findings

None yet. Add each result here with the date, light model, firmware version, and test steps. Do not include device addresses.
