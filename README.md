# Panasonic Cascade / Smart Edge for Home Assistant

Experimental custom integration for the local FIN/Haystack API used by the Panasonic Cascade Control web interface (`panCascadeControlExt`).

The integration provides username/password authentication, project and installation selection, sensors, optional controls, dashboards, and alarm notifications. Version **0.11.0** adds opt-in temporary PV buffer charging with persisted restoration, measurement guards, optional automatic start and dashboard history. Fixed-offset mode remains 0–10 °C; its stop limit is not an absolute buffer target. Version **0.15.0** adds explicitly enabled adaptive automatic PV targets from 45 to 65 °C, using buffer offsets up to the reference-installation-tested 31 degrees. This exceeds advertised metadata and has no manufacturer approval; see the adaptive policy below. Automatic session recovery, the curve-loading fix and configurable 200 W cycling estimates remain available. Version **0.11.1** adds an explicitly selected manual hardware test without a buffer sensor, limited to five minutes and at most 2 °C additional offset; temperature cutoff is absent in this test. Version **0.12.0** adds optional heat-pump priority using PV power currently absorbed by battery charging, with a configurable battery reserve (default 1,000 W). This reactive offset policy cannot guarantee an exact battery charge rate. From **0.18.3**, ESPHome buffer sensors must use `force_update: true` and regular reports; temperature freshness uses Home Assistant state timestamps. Version **0.13.0** adds continuous automatic charging with renewal before expiry, a minimum request hold and a persisted automatic restart cooldown. These timers concern the heating request, not guaranteed compressor runtime. Automatic offset application and genuine temperature feedback have been observed on the reference installation; compressor operation and the new continuous-charge policy still require field verification.

Version **0.14.0** adds labelled, read-only PV/grid/battery attribution for all heat pumps, with current power, persistent kWh totals, local-calendar day/week/month/year counters and charts. This is an estimate from the household power mix, not direct provenance metering; battery origin is kept separate. See [electricity-source accounting](docs/electricity-sources.md).

Repository: [rommelfs/home-assistant-panasonic-cascade](https://github.com/rommelfs/home-assistant-panasonic-cascade). See the [changelog](CHANGELOG.md) and [release notes](docs/releases/) for version-specific changes.

## Metering cascades and electricity accounting

Version **0.18.0** adds an explicit measurement-boundary setting for electricity-source accounting. Select **Configure electricity-source measurements → Metering topology**: shared household including WP, or an EMMA house/PV branch with the WP upstream in a metering cascade. WP counter consumption is independent of source availability; the dashboard exposes partial attribution and unmatched differences. Corrected source series use new entity IDs and exclude legacy totals. See [electricity-source accounting](docs/electricity-sources.md) and [release notes](docs/releases/v0.18.0.md).

## Tested equipment and software

The reference installation uses **two Panasonic WH-WXG09ME8 outdoor units (9 kW each)** with **P-SMART EDGE v5.1**. The controller identifies the main unit's indoor/controller model as **WH-CME8** and the second unit as **Standalone**. Automated tests use **Home Assistant Core 2026.10.0 and Python 3.14**.

See [tested installation and software versions](docs/tested-installations.md) for the evidence, unknown firmware versions, and the distinction between observed operation, automated tests, and outstanding hardware/phone verification. Compatibility with other models or controller versions has not been verified.

## Installation

### HACS

1. In HACS, open **Custom repositories**.
2. Add `https://github.com/rommelfs/home-assistant-panasonic-cascade` with category **Integration**.
3. Download the integration. Enable prereleases in HACS if the desired version is not listed.
4. Restart Home Assistant.

Inclusion in the default HACS catalog and hardware compatibility have not been confirmed.

### Manual installation

1. Copy `custom_components/panasonic_cascade` from this package to `/config/custom_components/panasonic_cascade` on the Home Assistant system.
2. Restart Home Assistant.

### Connect the controller

1. Open **Settings → Devices & services → Add integration → Panasonic Cascade / Smart Edge**.
2. Enter the controller's **HTTPS address, username, and password**. A full URL to the plant overview is also accepted. The password may be empty for accounts configured without a password.
3. For a self-signed certificate, you can turn off **Verify HTTPS certificate**. Transport remains encrypted, but the server's identity is then not verified. No installation-specific certificate fingerprint is embedded in the integration.
4. Select a project from the discovered project list, then select the installation within that project.
5. Add another integration entry to connect another project. Projects have separate entries and entities; the same installation cannot be configured twice.

Home Assistant must be able to reach the controller directly. The example address `172.17.0.1` does not identify the same controller on every computer; replace it with the appropriate LAN address when necessary.

Home Assistant UI labels depend on the selected language. The steps in this guide describe the controls in English; existing generated entity and dashboard names may use another language.

## Authentication and existing installations

Authentication follows the mechanism offered by FIN: SCRAM, legacy HMAC, or server-requested plaintext credentials over HTTPS. Session cookies and `SkyArc-Attest-Key` are retrieved automatically and held only in memory. Username/password are saved in the Home Assistant configuration entry and reused after Home Assistant or controller restarts. Session expiry triggers one bounded automatic login and request retry per operation. A 403 is checked against the session endpoint to distinguish a reboot-invalidated session from a real permission failure. Temporary network/login/attestation failures and repeated expiry remain retryable by normal polling, including when the controller takes time to start. Actual credential rejection still prompts reauthentication; an operation-level permission denial does not trigger repeated logins. Ambiguous transport failures are never replayed within the operation, particularly for control writes. Password derivation does not block Home Assistant's event loop.

Existing cookie-based entries from 0.1.0 remain supported, but a cookie alone cannot recover after the controller discards its sessions. For automatic recovery, enter the controller username/password once using the integration entry menu → Reconfigure. No password needs to be sent in a chat. Credentials are retained in Home Assistant configuration storage, so protect HA access and backups accordingly. Select **Reconfigure** from the existing integration entry's menu to switch to username/password authentication. **Reauthenticate** is also available after session expiry. The project, installation, and entity IDs are retained. If you replace an entry instead, remove the existing entry for the same installation before setting it up again.

The username and password are stored in Home Assistant's configuration. Automatically issued session cookies and attestation keys are not persisted in that configuration. Protect credentials and Home Assistant backups; do not publish them in GitHub or paste them into chat.

## Updating

For intermittent **Custom element not found: panasonic-cascade-heating-curve**, update to **0.10.0**, restart Home Assistant, and fully reload the browser/app once. Earlier versions published the same URL both as an early frontend module and a Lovelace resource. The early import could execute before Home Assistant installed its scoped custom-element registry; the later resource import could then reuse the evaluated module without registering it again. Storage dashboards now use only the awaited resource path. The bundled module also waits for HA's root element in the current registry before declaring/registering its class, protecting YAML fallback and cached index documents. See the upstream [registry race report](https://github.com/home-assistant/frontend/issues/53890). No HA configuration edit is required for storage dashboards. Existing entity IDs and dashboard configurations are retained.


Download the desired version in HACS and restart Home Assistant. Entity and device unique IDs are retained. Existing entity IDs and user-assigned names are preserved. Reloading the integration discovers new points when the plant structure changes.

After updating, restart Home Assistant. Add new dashboard content with `populate_dashboard` and `update: true`, as described below. This preserves existing views, cards, display settings and custom entity names; it adds missing content. Do not use `overwrite: true` for routine updates.

## Alarm notifications on iPhone and other phones

Available since 0.5.0.

1. Connect the **Home Assistant Companion App** on the phone to the same Home Assistant instance and allow notifications. This creates a phone notification target in Home Assistant.
2. Open **Settings → Devices & services → Panasonic Cascade / Smart Edge → Configure**.
3. Select your phone in the alarm push destination option and save. Selecting the disabled/empty destination turns off notifications and the additional fast alarm checks. Notifications are disabled by default for existing entries.
4. Optionally enable **iPhone/iPad: time-sensitive alarm notifications**. This sets `interruption-level: time-sensitive`; allow time-sensitive notifications for Home Assistant in iOS settings. With this option disabled, iOS receives a normal notification. The integration does not request a critical alert with forced sound.
5. On the integration's device page, press the diagnostic **alarm push test button** and confirm receipt on the phone. The message explicitly identifies itself as a test and does not create a controller alarm. The button is available only when a notification destination is selected.

For iPhone cloud notifications, the Companion App uses push infrastructure including Apple APNs. Home Assistant may prefer local push when it is available.

When enabled, a separate read-only request checks active alarms **approximately every five seconds**. A new alarm is handed to the selected notification target when detected; controller response and push delivery time are additional. Connection failures cause retries with a delay. The normal measurement polling interval is unchanged. Alarms shorter than the interval between checks can be missed.

Each detected active alarm episode is notified once. A local marker prevents ordinary restarts from sending the same still-active alarm again. A new alarm timestamp, or a recurrence after an observed normal state, produces another notification. Enabling notifications also reports already-active alarms that have not been sent. Selecting a different phone reports still-active alarms to that phone once.

Historical and returned-to-normal alarms are not pushed. When domestic hot water is disabled, alarms identified as exclusively related to domestic hot water are excluded. An active alarm with an unknown equipment association is retained rather than silently filtered out.

If the Home Assistant notification action raises an error, the alarm remains pending for retry. A successful action confirms handoff to the notification integration, not display on the phone. Some downstream failures are logged only by the Mobile App integration. Actual delivery depends on connectivity and notification permissions; verify it using the test button on your real phone.

References: [Companion App notifications](https://companion.home-assistant.io/docs/notifications/notifications-basic/), [Mobile App push integration](https://contributors.home-assistant.io/companion/mobile-app-api/notifications/).

## Sensors, energy, and equipment diagnostics

The integration discovers installation, equipment, and point references from the controller. Installation IDs and heat pump counts are not hardcoded.

- **Sensors:** numeric and text values from `curVal`, with units from point metadata, plus equipment mode and cascade counters.
- **Binary sensors:** Boolean points and equipment connection, operation, alarm, and availability states.
- **Power:** generated thermal power and consumed electrical power. The FIN overview endpoints are named `totalGeneratedEnergy` and `totalConsumedEnergy`, but the captures return **kW**. The actual unit is retained; these values are not converted into kWh meters.
- **Per-unit detail values:** electrical and thermal power from the detail view, minimum/maximum working hours, the error code displayed by the controller, operating requests, fault states, capacities, and setpoints. Existing COP, pressure, and temperature points remain available.
- **Energy counters:** the newer captures include real kWh counters for heating, domestic hot water, and cooling/heat recovery. Only energy points explicitly marked `hisTotalized` receive the `total_increasing` state class. W/kW readings remain power. Eligible counters can be used in Home Assistant energy reporting. Daily statistics accumulate after Home Assistant starts recording them; earlier controller energy history is not imported. Raw power readings and the controller's calculated detail-view power can differ; the integration does not combine them into a new total.
- **Read-only diagnostics:** configured zones, maximum setpoints, sensor/control types, tank connections, rated capacity, and model codes. Equipment and plant records also expose available model names, PID/cascade settings, staging delays, and setpoint offsets. Values without a confirmed code-to-label mapping remain identified as codes. These additions do not create new commissioning controls.

Measurements are normally updated every **30 seconds**, configurable from **15–300 seconds**. Optional current detail values share one `evalAll` request per polling cycle. Equipment parameters and alarm history are refreshed within that request only every **five minutes**. Unsupported or unauthorized optional requests do not stop normal point polling. No server-side watch sessions are created.

A point with a status other than `ok` is unavailable. `NA`, `NaN`, and infinite numbers are not exposed as measurements. A temperature value of **−32768** is treated as unavailable. Other readings are retained unchanged: for example, the captured buffer temperature of **−78 °C** comes from the controller and requires investigation at the installation.

## Alarms and history

Available since 0.4.0:

- Current alarm count.
- Number of alarm records in the past year.
- Most recent alarm.
- Up to **20 displayed records** in attributes and the dashboard, including time, equipment, text, and status.

Historical alarms that have returned to normal are not reported as currently active. A numeric raw error code alone is not interpreted as an active alarm. Alarm acknowledgement and deletion actions are not provided. With domestic hot water disabled, exclusively domestic-hot-water alarms are filtered when their target can be identified from installation metadata.

A failed alarm request is reported as unavailable rather than as zero alarms. Weather forecasts, raw historical curves, and full controller histories are not backfilled into Home Assistant's Recorder.

## Hide domestic hot water

Available since 0.3.1; applies independently to each installation.

Open **Settings → Devices & services → Panasonic Cascade / Smart Edge → Configure**, turn off **Use domestic hot water**, and save. The integration reloads automatically. This option defaults to enabled so existing installations retain their data.

The option hides exclusively domestic-hot-water tank values and controls, sterilization/legionella functions, domestic-hot-water COP, availability/operation status, and newly discovered unit-level domestic-hot-water power, energy, and setpoint readings. Heating COP, the heating buffer and its temperature difference, shared heat pump values, SG Ready, and zone controls remain available. This changes Home Assistant visibility only; it does not send a switching command or change the controller configuration.

Existing domestic-hot-water entities are disabled and hidden internally to preserve their IDs and user-assigned names. They remain discoverable as disabled entries in Home Assistant's full entity registry. New domestic-hot-water entities are not created while the option is disabled.

Visibility options change the entity registry only. Existing dashboards are never pruned or restored automatically. Entities disabled by the user remain disabled. To change generated dashboard content, explicitly run `populate_dashboard` with `update: true`, or edit the cards yourself. Historical visibility backups are retained without writing them back into dashboards.

## Optional buffer offset control

Enable the buffer controls option in **Configure** to expose **Puffer · Zonenversatz (dauerhaft)**. Controls remain disabled by default. From 0.18.3, the only writable FIN model is the cascade buffer's `tBufferTank` (`_equip:buffer_point:tBufferTank`). A heat-pump temperature reading with the same leaf name is never writable.

The reference P-SMART EDGE v5.1 installation has documented buffer-offset application and controller target feedback, including a brief adaptive probe up to a 31-degree offset and a calculated 65 °C buffer target. This confirms that specific Set Default path on that installation; it does not establish manufacturer approval, sustained high-temperature operation, or compatibility with other models/firmware. See [hardware evidence and limits](docs/tested-installations.md#what-has-and-has-not-been-verified).

The persistent manual control remains within **0–10 degrees**, narrowed by live metadata, and sends `pointSetDef` with its °C unit. It checks fresh effective/default values and refuses active overrides or an unresolved PV charge lease. Schedules/manual overrides may take precedence. Temporary PV charging uses the same buffer point with its existing feedback, expiry and restoration guards.

**Removed in 0.18.3:** SG Ready, domestic-hot-water enable/setpoint, quiet mode, buffer operating mode, Zone 1/2 switching, heating/cooling setpoints and heating-curve writes. These commands had automated protocol tests but no documented hardware confirmation. Their old control entities are disabled and hidden on upgrade; IDs and recorded history are retained. Sensor readings remain available. Change those settings in the controller's own interface.

### Compact dashboard (0.16.0)

The first tab is **At-a-glance**: current WP running estimates, aggregate electrical consumption, PV buffer permission and alarms. Detailed controls/heating curves, temperatures, PV history and diagnostics have their own tabs. Energy retains current power/COP and a compact day/week/month/year/source balance; five labelled buttons open hourly through yearly consumption charts. The runtime tab retains absolute daily starts and the on/off band. Dashboard migration requires an explicit `populate_dashboard` action with `update: true`, with a backup first; personal cards move intact to **Eigene Karten** only during that requested update. See [release and migration details](docs/releases/v0.16.0.md).

### Temporary PV buffer charging

Available since **0.11.0**, disabled by default. Configure verified PV, signed grid/battery power and actual buffer temperature sources under **Configure → Configure temporary PV buffer charging**. Use **PV-Pufferladung starten/beenden** or the `start_buffer_charge` / `stop_buffer_charge` actions. Optional automatic start waits for stable surplus. The integration persists the original offset before writing, limits the duration and restores the original default on stop, loss of guards, expiry or restart. Failed restoration remains pending; independent operator changes are preserved.

The controller advertises **0–10 °C** buffer offset relative to zones. Fixed/manual mode respects that range. Opt-in **adaptive automatic PV charging** can exceed it, with a maximum tested offset of **31 degrees** and verified absolute buffer targets up to **65 °C**. See [adaptive policy and limitations](docs/pv-buffer-charge.md#adaptive-automatic-pv-targets-0150). A **75 °C temperature stop limit does not command a 75 °C buffer target**. The persistent manual number is named **Puffer · Zonenversatz (dauerhaft)**; use the timed actions for PV charging. This feature requires the cascade heating mode and does not change the heating curve, zone enable or SG Ready.

The WP overview prominently displays an active charge or restoration problem and a 24-hour on/off permission band. A separate PV charge view shows seven-day history and associated temperature/power plots. Existing energy/runtime/custom cards are preserved and backed up before recognized upgrades.

Read [setup, operation and restoration requirements](docs/pv-buffer-charge.md) before enabling unattended charging. Invalid actual buffer feedback, such as −78 °C, blocks it. Software cannot restore an offset while HA/controller communication is unavailable.

### Zone 1 heating curve and site quiet mode

With **Enable controls** selected, the four exact Zone 1 compensation-curve profiles advertised by the controller are editable again. A write requires four fresh endpoints from the same curve and zone, valid whole-degree Celsius values, controller bounds, and effective feedback matching the defaults at priority 17. Active overrides, missing endpoints and reversed axes block the write. The editor chooses an order that keeps every intermediate curve valid. Each command is sent once and its feedback is checked; an uncertain result is reported without replaying it.

The site-level **Quiet mode · Manuell / Zeitplan** select provides Off, Level 1–3 and Zeitplan. Manual choices use the controller's persistent normal manual slot (priority 8); Zeitplan releases that slot with `pointAuto`. The displayed choice follows the manual slot, while `effective_level` separately reports possibly delayed device feedback. Per-unit feedback points and unrelated legacy controls remain read-only.

Version 0.18.5 restores integration-owned disabled/hidden flags for these supported controls while retaining their existing unique IDs and entity IDs. Explicit user disabling/hiding is preserved. These fixes are part of the released integration source and covered by the upgrade regression suite; no post-update file patch is required. Existing dashboard configurations are unchanged on startup. Generated curve cards prefer a complete set of enabled number controls and otherwise use sensors; explicitly run `panasonic_cascade.populate_dashboard` with `update: true` to update generated cards.

The **WP · Stromverbrauch · Stunde** sensor uses reset-aware electricity-counter changes from completed Recorder five-minute intervals since the start of the current local hour. It retains its original unique ID/history; missing source statistics remain unavailable. Hour boundaries are checked in UTC to distinguish the repeated autumn hour.

The JavaScript resource is registered automatically. The curve is flat beyond the two outdoor endpoints and interpolates linearly between them. It hides when readings are unavailable. It shows controller configuration, not measured water temperature; schedules and overrides may affect effective operation.

For your own dashboard, use your actual sensor IDs:

```yaml
type: custom:panasonic-cascade-heating-curve
title: Zone 1 – Heating curve
entities:
  water_max: sensor.your_water_max
  water_min: sensor.your_water_min
  outdoor_max: sensor.your_outdoor_max
  outdoor_min: sensor.your_outdoor_min
```

## Dashboard

Since **v0.18.4**, the dashboard generator separates electrical and thermal power, keeps outdoor temperature on its own chart, and groups flow/return temperatures by heat pump. Water-temperature charts use Home Assistant's 5-minute statistics with a mean line and a translucent **measured minimum–maximum band**. This band shows observed variation, not a confidence interval. Missing statistic intervals remain gaps; energy counters and starts are never interpolated.

Each heat pump also exposes **Vorlauf − Rücklauf**, the signed outlet-minus-inlet temperature difference in **K**. It uses a complete, unambiguous pair from the same controller snapshot; missing/faulty inputs produce an unknown value. It is not the buffer's ΔT setpoint. Negative values remain visible, including during cooling/defrost. Difference sensors deliberately do not use the absolute-temperature device class, preventing incorrect Celsius/Fahrenheit offset conversion. Their recorded history starts when the new sensors are installed.

If an ApexCharts resource is already registered, generated power charts use thin lines and normalize W/kW to kW; daily starts use absolute `daily_starts` attributes as columns, with partial-day warnings. Otherwise native charts and the explicit starts table remain available. No extra frontend card is installed automatically. Existing personalized overview sections, custom charts, labels and ranges survive explicit `update: true` migrations; integration restarts still do not rewrite dashboards.

1. Open **Settings → Dashboards → Add dashboard** and create an **empty dashboard**. For example, use title **Panasonic Cascade**, URL path **panasonic-cascade**, and show it in the sidebar.
2. Open **Developer tools → Actions** and select `panasonic_cascade.populate_dashboard`.
3. Enter `panasonic-cascade` as the dashboard URL path, without slashes. This is the URL path, not the title. Optionally select a single integration entry when multiple installations are configured.
4. Run the action and open the dashboard from the sidebar.

Equivalent YAML:

```yaml
action: panasonic_cascade.populate_dashboard
data:
  url_path: panasonic-cascade
```

The generated dashboard provides an overview of controls, setpoints, power, temperatures, operating states, and histories; a device-grouped view of all values; and energy/alarm views when the corresponding entities are available. Histories and statistics fill as Home Assistant records data. Earlier controller history is not imported.

The helper uses actual registered entity IDs, including renamed IDs and numeric suffixes. It requires administrator access and an existing storage-mode dashboard. Populating an already configured dashboard requires either `update: true` (recommended) or explicit replacement.

To add missing cards and entities after enabling controls, discovering new equipment, or updating the integration, use:

```yaml
action: panasonic_cascade.populate_dashboard
data:
  url_path: panasonic-cascade
  update: true
```

Available since 0.6.1. Safe updates retain existing views, cards, graph time ranges, layout settings and custom entity labels. Version 0.7.0 shortens recognizable autogenerated row labels and removes known redundant curve-control rows, legacy Site Info energy placeholders, and repeated plant min/max runtime rows from the relevant integration overview cards. These values remain under All values. Other custom cards and manually assigned entity names are retained; a configuration backup is saved before the update. Missing views/cards and entity rows are added; repeating the update does not duplicate the generated content. Sections layouts are supported. Existing single-card panel views are kept intact, with additions in a separate `-cascade` view. Strategy dashboards require a separate storage dashboard. The domestic-hot-water visibility option applies to generated content.

Generated live entity lists use native state filters: `unknown` and `unavailable` rows disappear and recover automatically when readings return. This affects presentation, not recording or alarm processing. History graphs keep historical data, including periods when the current sensor is unavailable. Default labels are shortened across live lists and graphs; user-assigned names are retained.

The power overview prefers the controller's per-unit power summaries and plant totals instead of repeating every heating/cooling register. The **Energy** view includes **Momentanverbrauch** with current power in kW/W separately from cumulative kWh/Wh counters. The runtime **Leistung während des Betriebs** graph and overview power graph include the installation's outdoor temperature; HA groups the different units appropriately.

New **COP aktuell** sensors calculate instantaneous thermal power divided by electrical power from the same controller snapshot for each heat pump and the plant. W and kW are normalized before division. Optional per-unit summary failure permits a complete heating-power pair as a fallback; individual sources from different pairs are never mixed. Missing, invalid or zero electrical input gives no COP; measured zero thermal output with positive electrical input gives zero. This is instantaneous COP, not a seasonal or accumulated-energy efficiency value.

Dashboard configurations are written only when an administrator explicitly runs `populate_dashboard` or `restore_dashboard`. Setup, restarts, reloads and visibility-option changes do not modify any dashboard, including generated dashboards or personal dashboards containing the curve card. Run `populate_dashboard` with `update: true` when you want the new generated content; a backup precedes any change to an existing configuration.

The **Energy** view omits the legacy unavailable “Site Info” energy placeholders while keeping them under **All values**. Valid zero readings remain zero; missing readings are never replaced with zero. Compact labels such as **WP 1 · Heizen · Stromzähler** distinguish electrical consumption from generated thermal energy. It includes electrical and thermal power history, cumulative energy history, and separate **electricity consumption** bar charts for **hourly, daily, weekly, monthly and yearly** intervals. Electricity charts use changes in cumulative electrical-energy counters with long-term statistics; thermal generation and kW power readings are excluded. Existing energy statistics are reused. The available history determines how far each chart is populated; the integration does not reconstruct missing history or sum potentially overlapping series. If no suitable electrical counter exists, the dashboard explains this instead of drawing a misleading chart. These are native [statistics graph cards](https://www.home-assistant.io/dashboards/statistics-graph/).

The **Runtime & cycling** view distinguishes **operating enable** from actual compressor operation. The controller's equipment-level `isRunning` flag remained on while measured power showed idle periods in live verification. It is therefore labelled **Betriebsfreigabe** (operating enable), and is not used as a compressor cycling signal. Older dashboards used a **Betriebsfreigabe – 24 Stunden** band; 0.10.0 migrates recognized generated bands to the explicitly power-based timeline below.

**Power-based cycling estimate (0.10.0):** the reference controller exposes no confirmed compressor-running point. The equipment operating-enable flag is not a physical compressor status and is not used to count starts. Instead, the per-unit total electrical-power sensor is **on at or above 200 W** and **off below 200 W**. Adjust **Cycling: electrical power threshold per heat pump (W)** in the integration's Configure dialog (50–5000 W). This changes detection only, never the heat pump's operating settings. Auxiliary loads or defrost can cross this threshold too; this is an estimate, not a hardware compressor-start counter. There is no debounce or hysteresis; each observed below→at/above crossing is counted. Short phases between controller polls are missed.

The **Einschaltungen pro Tag** table shows absolute counts for today and the previous six local calendar days, reconstructed from the recorded **numeric per-unit total power** with each sample's W/kW units. The existing daily-counter IDs are retained. Repeated above-threshold samples and HA restarts do not add starts; an initial high sample or high sample after a data gap is not counted. Gaps mark a day partial; a star indicates an incomplete minimum count and a dash means no usable data. Today is refreshed from Recorder; closed days are cached until the next day/reload. Changing the threshold recalculates retained days from recorded power. Missing power/Recorder data remains unavailable. The per-unit source must be enabled and included in Recorder; the historical equipment-enable flag is never substituted.

Live rows use short measurement labels; equipment context appears in card headings or concise pump prefixes, for example **WP 1 Heizen · Strom**, **WP 2 · Vorlauf** or simply **Vorlauf** within a WP 2 card. The All values view is read-only and consolidates repeated equipment groups. The overview and Settings views show available sensors and the verified buffer controls. Unverified zone, mode and SG Ready controls are no longer created. Only the exact supported curve and site quiet-mode profiles are enabled alongside the buffer offset.

Default display precision is one decimal for temperatures and kWh, two for kW and COP, and whole numbers for W and runtime hours. Raw sensor states and Recorder measurements retain their original precision.

Actual per-unit compressor-hour counters are preferred over repeated plant minimum/maximum diagnostics in the runtime overview. Full diagnostics remain under **All values**. The native **Taktungsband (Leistung) – 24 Stunden** card displays estimated electrical on/off phases for each heat pump from new power-derived binary sensors. Its band starts collecting after this version is installed; the daily counts can immediately use earlier retained numeric power history. A recognized older controller-enable band is migrated without losing its selected history range. Power history and outdoor temperature remain available for comparison.

Before any modification of an existing dashboard, version 0.6.1 or later saves a configuration backup in Home Assistant storage. Up to five previous configurations per dashboard are retained; a failed backup prevents the dashboard write. An identical update does not create another backup. To restore the latest saved configuration:

```yaml
action: panasonic_cascade.restore_dashboard
data:
  url_path: panasonic-cascade
```

The current configuration is backed up before restoring. These are local dashboard-configuration backups, not Recorder/database backups. **They cannot recover cards overwritten by version 0.6.0 or earlier:** those versions did not create these backups. Recover the exact original layout from a Home Assistant backup from before the replacement if available. Safe update can rebuild the integration's generated energy/runtime content, but cannot reconstruct unknown custom cards.

`overwrite: true` remains available for an intentional full replacement, with a backup first. It cannot be combined with `update: true`. Avoid it for routine updates.

## Repository and development

If using a different repository name:

```sh
python3 prepare_hacs.py OWNER/REPOSITORY --maintainer USERNAME
```

This updates only the local manifest. The active [validation workflow](.github/workflows/validate.yml) runs the test suite, Home Assistant Hassfest, and HACS validation without ignored checks. It runs on pushes, pull requests, a weekly schedule, and manual dispatch. Catalog inclusion is subject to review by the HACS maintainers.

The project and original integration artwork are distributed under the [MIT license](LICENSE). Local brand images are included under `custom_components/panasonic_cascade/brand/`; Home Assistant supports these local images from version 2026.3 onward. This is an independent community integration, not an official Panasonic or Home Assistant product. See [CONTRIBUTING.md](CONTRIBUTING.md) for validation commands and the submission process.

English release notes are maintained under [docs/releases](docs/releases/). [CHANGELOG.md](CHANGELOG.md) links to each version. German UI localization remains available; this documentation change does not translate generated entity/dashboard names or change integration behavior.

## Validation and limitations

Version **0.18.3** is validated with the full Python regression suite, including:

- Protocol parsing and authentication against a real local aiohttp test server.
- The real Home Assistant **2026.10.0** configuration-flow classes with a simulated FIN backend.
- Rejection of unverified controls, buffer-offset fresh reads, overrides, concurrent writes, complete curve validation/readback, quiet-mode manual-slot handling, upgrade registry recovery, hourly/DST statistics, number discovery, complete binary platform setup with regular Boolean/alarm points and two heat pumps, early frontend/resource registration, actual HTTP delivery before frontend readiness, daily start counting/restart/DST/gap behavior, actual Home Assistant rendering of the seven-day table, explicit table/dashboard updates, compact labels, and deliberate overview cleanup.
- Dashboard save/load using native Lovelace storage, non-destructive/idempotent updates, preservation of custom graphs and layouts, backup/restore, failed-backup protection, five electricity-consumption periods, and runtime/energy views while current states are absent.
- Domestic-hot-water filtering across entity platforms and reversible visibility.
- Optional batch queries containing individual failures, detail caching, alarm history without user/audit records, energy statistics, missing-temperature handling, and dashboard generation.
- Notifications using a locally registered Home Assistant test receiver: alarm episodes, acknowledgement without repetition, persistent restart markers, destination changes, domestic-hot-water filtering, failures, concurrent checks, unload cleanup, the test button, and setup.

The bundled curve also has five Node.js tests for interpolation, preview/write separation, invalid values, error handling, and pending/read-only states, plus Chromium and WebKit interaction and responsive-layout checks in the [frontend workflow](.github/workflows/frontend.yml).

The notification tests did not send messages to a real phone. Only the documented buffer-offset write/feedback path has hardware evidence. Other write controls have been removed; full authentication/session-renewal behavior and phone delivery still need installation-specific confirmation.

Import and syntax checks were completed for all integration modules. Replay of the original two HAR files covered **192 grids / 308 rows** and **54 unique points**. The nine additional captures covered **3,675 grids / 7,362 rows** and **103 unique point records**. All **18 supplementary queries** were matched to captured responses. The large `defs()` query was excluded because it does not contain operating data.

`point-inventory.json` contains only generic model identifiers, labels, units, and classification metadata, not installation identifiers or captured measurements. Tests and inventory files contain no captured session cookies, tokens, or installation-specific reference IDs.

To run the checks locally:

```sh
# Use Python 3.14 for the full test suite.
python3 -m pip install -r requirements-dev.txt
python3 -m unittest discover -s tests -v
python3 -m compileall -q custom_components
node --test tests/frontend/math.test.mjs
python3 replay_har.py /PATH/overview.har /PATH/settings.har
```

Authentication tests use invented accounts and cover login, cookies/attestation, multiple projects, expired sessions, and invalid credentials. SCRAM is also checked against the public SHA-256 test vector from RFC 7677. These are not successful hardware tests. Without `aiohttp`, local transport tests are skipped; without Home Assistant, setup tests are skipped. Home Assistant supplies `aiohttp` at runtime.

The login capture contains the login screen and its JavaScript client, but not the submitted challenge exchange. Authentication was reconstructed from that client and validated against test servers; actual installation compatibility must be confirmed. There is no automatic history backfill, locally calculated COP from power readings, climate entity, or browser control.

Implementation references: supplied HAR captures, [Haystack Zinc](https://project-haystack.org/doc/docHaystack/Zinc), [Haystack authentication](https://project-haystack.org/doc/docHaystack/Auth), [SCRAM-SHA-256 / RFC 7677](https://www.rfc-editor.org/rfc/rfc7677), [Home Assistant config flows](https://developers.home-assistant.io/docs/core/integration/config_flow/), [DataUpdateCoordinator](https://developers.home-assistant.io/docs/integration_fetching_data/), and [HACS integration requirements](https://www.hacs.dev/docs/publish/integration/).

### Seasonal display and heating-curve readings

In **Settings → Devices & services → Panasonic Cascade → Configure**, choose **Display mode**: **Heating (winter)**, **Cooling (summer)** or **Heating and cooling**. This filters mode-specific dashboard values and controls; it does not switch the heat pump's operating mode or stop recording measurements. Shared measurements and the separate domestic-hot-water preference are retained. Existing installations show both until you choose a mode.

The heating curve groups maximum/minimum water temperatures together and maximum/minimum outdoor temperatures together. A green point shows the current outdoor temperature and the corresponding curve water target. Dashed x/y guides and a persistent numeric readout make it easier to read. Move or tap the chart to inspect another point; that reading remains visible until you select a different point. Settings edits update the preview immediately; **Apply** sends them to the controller. The curve target excludes offsets and overrides and is not a measured water temperature.

Generated cards select the outdoor sensor from the same installation automatically. For a manually configured card, add `outdoor_temperature_entity: sensor.your_outdoor_temperature` alongside the existing `entities` mapping. A sensor in °C or °F is required; unavailable readings do not become zero.
