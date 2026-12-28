# v9.0

## Heat Protection: Forecast Influence

Heat protection can now take the forecast for the next three days into account, not just today's temperatures. A single hot day followed by cooler days then no longer needs to trigger heat protection, while a mild day right before a heatwave can trigger it early.

- **Heat protection: forecast influence** (number, 0-100%): how much the next three days count. Nearer days count more than later ones. Even at 100%, today still counts for one third. The default of 0% matches the previous behavior, so existing installations behave as before. The setting is only available as an entity, not in the configuration wizard.
- **Heat protection: maximum temperature** and **minimum temperature** show the effective temperature used for heat protection, followed by today's value and the next three days. At 0% influence, they show only today's value.
- The old **Temperature: today's maximum** and **today's minimum** sensors are removed. If an automation used either sensor as a number, use the `today_temperature` attribute on the corresponding new sensor instead.

The setting also applies when covers are closed in advance at the start of the blocked time range.

## Bugfixes

- Covers that were already at their evening closure position (e.g., moved there manually during the day, or closed manually during the night with **Close and keep closed**) were not reopened in the morning in passive daytime control mode. Evening closure now takes over these covers, unless a manual override pause or lockout protection blocks it. Note: with **Morning opening** off, these covers now stay closed in the morning, in active daytime control mode, too.
- A cover that kept reporting `opening` or `closing` (e.g., because its final state report got lost) was skipped as moving indefinitely. With **Close once**, evening closure then missed it. A cover reporting a moving state for more than 5 minutes is now assumed to be stuck in that state and is processed again. A warning is logged.

## Notable Changes

- Configuration wizard, step 7: settings that don't apply are hidden. The settings of the blocked time range are only shown while it is enabled; its start and end times only in the fixed time mode. All other evening closure and morning opening settings are only shown while evening closure is on. The evening closure and morning opening times are hidden in the external modes. Hidden settings keep their values.

# v8.0

## Requirements

- The integration now requires **Home Assistant 2026.11.2**.

## Earliest & Latest Time for Evening Closure and Morning Opening

In the modes relative to sunset and sunrise, evening closure and morning opening can now be limited to an earliest and/or latest time of day, e.g., "open at sunrise, but not before 7:00 am and no later than 7:30 am". The limits are configured in the wizard and disabled by default. They are only shown when a mode relative to sunset or sunrise is selected. If they conflict, the latest time takes precedence. A latest evening time of midnight (00:00) means the end of the evening.

## Control Evening Closure, Morning Opening, and Tilt Angle via Entities

The operation of evening closure, morning opening and tilt angle can now be changed at runtime by entities, e.g., from your own automations. The entities and the configuration wizard share the same settings: changing one changes the other.

- **Evening closure** (select): `Off`, `Close once`, `Close and keep closed`. In the wizard, this replaces the two settings **Close covers in the evening** and **Keep covers closed**. Existing settings are migrated.
- **Morning opening** (switch): on/off. Switched off, covers closed by evening closure stay closed. New in the wizard, too. The mode and time are only shown while it is on.
- **Tilt angle control** (select): `Off`, `Day only`, `Night only`, `Day and night`. New in the wizard, too. The other tilt settings are only shown if they apply.

The defaults match the previous behavior, so existing installations behave as before.

## Bugfixes

- Heat protection partially opened covers closed by evening closure before the morning opening time. These covers now stay closed until the morning opening time; heat protection can still close them further.
- Evening closure could be skipped if the closing time was shortly before midnight.
- On the day of the DST rollback, times in the repeated hour (e.g., a morning opening time of 02:30) could shift by one hour.

## Contributors

Many thanks to @meiser79, who contributed most of the code in this release.

# v7.1

## Bugfixes

- Morning opening:
    - Times before sunrise didn't work. The automation would open at sunrise instead.
    - Times before sunrise are now capped at midnight.


## Notable Changes

- VS Code Pylance errors regarding `homeassistant` imports: Python dependencies are now installed into the global interpreter.

# v7.0

## Daytime Strategy

The new daytime strategy and its related settings provide control over cover positions during daytime when heat protection is not active. Previously, the integration always opened the covers on such "normal" days. This is now but one of several strategies:

- Let light in (default)
- Privacy
- External control

### Daytime Control Mode

The existing setting **Automatic Reopening** has been renamed to **Daytime Control Mode**. The available options and the `passive` default are unchanged.

### Daytime Movement Directions

Previously, Smart Cover Automation would never move to a more closed position during "normal" daytime operations. This can now be configured via the new daytime movement directions setting with the options:

- Open only
- Close only
- Open and close (default)

Existing installations retain the previous implicit setting "open only" on upgrade, so there's no change in behavior. New installations default to "open and close".

## Notable Changes

### Options Flow

The new **Daytime Strategy** and **Daytime Movement Directions** settings are configurable in a new step 3 of the options flow. The existing steps 3-6 have been moved to positions 4-7.

# v6.3

## Bugfixes

- Recorded tilt position cleared on full opening: When a cover is fully opened, the integration now clears its recorded tilt position. This prevents tilt changes caused by opening the cover from being misinterpreted as manual overrides.
- `set_lock` failed in standard Home Assistant automations when an entity target was selected in the UI because the service schema rejected the injected `entity_id`. The revised validation now accepts that target while still allowing untargeted broadcast calls.
- Unlocking after a forced lock close would not reopen covers in passive mode when reopening conditions applied, because lock-driven closures were not recorded as automation-owned.

# v6.2

## Cover Movement to Tilt Delay

This new optional settings complements the existing **Tilt open to cover open delay**. It's useful in cases where tilt commands cancel cover movements (e.g., with Somfy blinds).

# v6.1

## Morning Opening

- Previously, morning opening only worked on the next day after evening closure. Now it also opens on the same day (useful for testing).
- If a cover's minimum position is set to 0 (closed), morning opening might close a cover from its evening closure position. Now, morning opening only moves a cover if its minimum position is more open than the current position.

## Notable Changes

- Migration from `get_astral_location` to `get_astral_observer` (mandated by Home Assistant, required as of 2027.7)
- Logging: include global and per-cover min/max positions

# v6.0

## What's New

### Heat Protection Mode

- This is a new setting that allows you to quickly control the heat protection functionality from the UI. Available settings:
    - Off
    - Auto
    - Forced (sunny windows)
    - Forced (all windows)

### Additional Evening Closure & Morning Opening Modes

- Evening closure now has the additional mode "before sunset".
- Morning opening now has the additional mode "before sunrise".

## Notable Changes

- New tilt drift tolerance setting.
- Manual tilt changes now trigger manual override mode, too.
- In passive reopening mode, a cover might stay closed after position drift.
- Allow partial reopening to heat protection position from evening closure fully closed position.

## Notes

### Refactor to Properly Track Automation-Managed State

- After an upgrade from an earlier version while covers are closed, it may be necessary to manually move covers to the open position once.

# v5.0

This release brings many quality-of-life features and flexibility improvements.

## What's New

### Per-Cover Sun Azimuth Tolerance & Min/Max Elevation

- These new settings allow you to configure the exact angles at which sunlight hits a cover from the left, right, top, or bottom.
- These settings are available per cover, making it possible to replicate your building's geometry precisely while taking nearby trees or neighboring buildings that cast shade into account.
- Result: The integration's heat protection can close covers accurately when they are exposed to the sun and open them otherwise.

### Night Silence (Pre-Closure)

- In the evening before a hot, sunny day, pre-close covers that the sun will shine on the next morning.
- This avoids cover movements early in the morning while you're still sleeping.

### Quality-of-Life

- **Active/passive reopening modes:** Configure whether the integration should always reopen covers that were closed manually after the override duration has elapsed, or only reopen covers that were previously closed by the integration.
- **Heat protection:** Never open a cover that is already more closed than its target position.

### Flexibility

- **Blocked time range:** New external control mode to configure the start and end times from your automation.

### Miscellaneous

- **Stagger delay between covers:** Delay the start of each cover movement relative to the next within the same automation cycle.
- **Weather forecast:** Store the day's minimum and maximum temperatures instead of using the next day's forecast after the afternoon cutoff time.
- **Cover opening:** When fully opening a cover, use `open_cover` instead of `set_cover_position` to fix position issues with some types of blinds.
- **Options flow:** Show friendly names instead of entity IDs in the configuration wizard.

# v4.0

## What's New

### Tilt Angle Improvements

- The **horizontal and vertical tilt positions** can now be configured. This helps with covers that don't follow HA's conventions where 100 means horizontal and 0 means vertical.

- A **tilt open to cover open delay** allows you to configure a wait time between changing the tilt angle and moving the cover up or down.

### Offline Use

- The integration caches the weather forecast response for situations when internet connectivity is unavailable. When offline, the integration continues to work as well as is possible under the circumstances.

### External Mode for Evening Closure Time

- This mirrors the existing functionality for the morning opening time. It allows you to control the evening closure time from your own **automation**. This new mode is in addition to the existing modes absolute time and relative to sunset.

**Full Changelog**: https://github.com/helgeklein/ha-smart-cover-automation/compare/v3.0...v4.0

# v3.0

## What's New

### Morning opening time

- Specifies at which time in the morning covers closed via the integration's evening closure functionality should be reopened again.
- Several modes available:
  - Absolute time
  - Relative to sunrise
  - Externally controlled

### Heat protection: minimum + maximum temperatures

- Previously, the heat protection mode would only rely on the maximum daily temperature.
- This has been complemented by the minimum daily temperature.
- This prevents heat protection from closing covers when the nights are cool enough to drain off excessive heat.

### Evening closure improvements

- You can now set the cover positions for the night independently of the daily min/max positions.
- A new setting allows the integration to re-close covers that are manually opened during the night (after manual override duration has elapsed).

### Automatic reopening during the day

- A new configuration options lets you choose how covers are reopened when closing conditions no longer apply:
  - Active: Always reopens covers.
  - Passive: Only reopens covers that were previously closed by automation. In this mode, covers that were closed manually are not reopened.
  - Off: Disables automatic reopening.
- With the default setting (passive), home occupants retain control. When someone closes a cover, e.g. for privacy reasons, it stays closed until manually re-opened.

## Requirements

- The integration now requires **Home Assistant 2026.4.1**.


**Full Changelog**: https://github.com/helgeklein/ha-smart-cover-automation/compare/v2.0.0...v3.0

# v2.0.0

## What's New

This release adds additional external control options to further increase the integration's flexibility.

### Weather hot? (external control)

- If you enable this binary switch, the integration stops using the weather forecast to determine if it’s hot. In its stead, it uses the state of this switch.
- Available as global and per-cover entities to allow for individual control per room.

### Tilt angle (external control)

- Allows you to set the tilt angle of covers with adjustable slats from your own automation.
- The integration creates additional (fully-managed) entities that receive the tilt angle.
- Available as global and per-cover entities.

**Full Changelog**: https://github.com/helgeklein/ha-smart-cover-automation/compare/v1.3.1...v2.0.0

# v1.3.1

## What's Changed

* **Evening closure:**
  * Optionally ignore manual override
  * Apply tilt after evening closure
* **Cover position drift resilience:** don't interpret position inaccuracies as manual overrides

**Full Changelog**: https://github.com/helgeklein/ha-smart-cover-automation/compare/v1.3.0...v1.3.1

# v1.3.0

## What's New

### Tilt angle control

- Control the tilt angle of covers with horizontal slats
- Multiple modes for great flexibility
- Auto mode: block direct sunlight but allow seeing through as much as possible
- Different modes for day and night
- The mode can be specified globally and overridden per cover

### External control for sunny weather

- Additional binary switch (disabled by default).
- If you enable it, the integration stops using the weather forecast to determine if it’s sunny.
- In its stead, it uses the state of this switch.
- To go back to the weather forecast, simply disable it again.

### Evening closure: absolute time

- Previously, the evening closure time was specified relative to the sunset.
- Now, you can alternatively specify a fixed time at which to close covers for the night.

**Full Changelog**: https://github.com/helgeklein/ha-smart-cover-automation/compare/v1.2.0...v1.3.0

# v1.2.0

## What's New

### Grouping

- Maintain configurations for windows with different heat or sun protection requirements by setting up **multiple instances** of the extension.

### Misc. Improvements

- **Evening closure:** improved reliability
- Weather entity: **Fahrenheit** support
- Removed temperature thresholds to facilitate testing in colder seasons
- Fixed options flow error when the user doesn't expand sections in step 3

**Full Changelog:** https://github.com/helgeklein/ha-smart-cover-automation/compare/v1.1.0...v1.2.0

# v1.1.0

## What's Changed

- **Lock mode** for wind or hail protection, and other scenarios (#20)
    - Move the covers to opened or closed state and keep them there.
    - Alternatively, lock the covers in their current position.
    - Can be triggered as an action, e.g., when a warning is received from a weather service.
- Moved several **settings from the config flow to UI entities** (#23)
  - By moving dynamic settings to UI entities, we not only improve UX but also make it possible to change them from automations.
- Code refactoring for improved state management
- Test refactoring

# v1.0.0

First production release!

## What's Changed From Beta 3

* Evening closure functionality
* Fine-tuning of thresholds and translations
* Bugfixes

# v0.9.0-beta.3

Various improvements and bugfixes from beta 2, most notably:

- **Lockout protection**
- Two **new sensors**:
  - Nighttime open block
  - Automation disabled time
- Extensive refactoring of the coordinator code
- Tests:
  - Options flow scenarios
  - HA integration test, with actual loading of the integration by Home Assistant
# v0.8.0-beta.2

Various improvements and bugfixes from beta 1, most notably:

- Cover movements are logged to Home Assistant's **activity logbook**
- Weather forecasts for hot day calculation now uses the next day's forcast after a cutoff time (in the afternoon)
- Added **time-based exceptions**:
  - Disable automatic cover opening during nighttime
  - The automation can be disabled in any given time range

# v0.7.0-beta.1

First release, primarily for testing. Use with caution.