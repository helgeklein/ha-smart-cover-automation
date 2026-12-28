---
layout: default
title: Troubleshooting & Sensors
nav_order: 6
description: "Monitoring, Troubleshooting, Sensors for Smart Cover Automation for Home Assistant."
permalink: /troubleshooting/
---

# Troubleshooting Guide

This guide helps resolve issues with the Smart Cover Automation integration.

## Monitoring the Integration from the UI

### Activity Logbook

All cover movements are logged in Home Assistant's [activity logbook](https://www.home-assistant.io/integrations/logbook/). Fully translated, of course.

Filter the logbook for entries from this integration's instances by selecting `Smart Cover Automation` as device (or whatever name you chose for your instances).

### Sensors & Related Entities

The integration comes with the following sensors that help you understand the integration's inner workings:

- **Evening closure: enabled?** When enabled, covers will be closed at a fixed time or a certain time after sunset.
- **Evening closure: mode** Shows how the evening closure time is calculated (absolute, relative to sunset, externally controlled).
- **Evening closure: time** Depending on evening closure mode, an absolute time or the delay before/after sunset at which to close covers in the evening.
- **Heat protection: maximum temperature** and **minimum temperature:** Show `Effective / Today / Tomorrow / +2 days / +3 days`, for example `31.6 / 30.0 / 34.0 / 32.0 / 28.0 °C`. The first value is the effective temperature used for the threshold comparison, rounded for display. The other values are the individual daily highs or lows. A dash (`—`) marks a missing value. At [0% forecast influence]({{ '/ui-configuration-entities/#forecast-influence' | relative_url }}), the state shows only the effective temperature, for example `30.0 °C`. The forecast values are still available as attributes.
- **Lock status**: Whether lock mode is enabled or disabled.
- **Morning opening: mode** Shows how the morning opening time is calculated (absolute, relative to sunrise, externally controlled).
- **Morning opening: time** Depending on morning opening mode, an absolute time or the delay before/after sunrise at which to open covers in the morning.
- **Status:** whether the integration currently reports a problem.
- **Sun azimuth:** Current sun azimuth (angle from north).
- **Sun elevation:** Current sun elevation (angle above the horizon).
- **Time range: disabled:** Start and end of a configured time interval during which the automation is disabled. `Off` if this is not configured.
- **Weather: hot?** Do the effective maximum and minimum temperatures reach the configured thresholds? If external control is enabled, this shows the state of the external control switch instead.
- **Weather: sunny?** Is the day expected to be at least partly sunny? Derived from the configured weather forecast sensor.

On narrow screens, open the sensor's details to see the full summary. You can inspect the individual numeric attributes in **Developer tools** → **States**. Use the unrounded `effective_temperature` attribute for custom threshold comparisons. To follow the integration's hot-weather decision, use **Weather: hot?** instead. If you used the old **Temperature: today's maximum** or **today's minimum** sensor, use the `today_temperature` attribute of the corresponding new sensor instead.

## Debugging

### Enable Verbose Logging

Make sure to enable verbose (debug) logging when analyzing a problem. This can be done via the UI ([docs]({{ '/ui-configuration-entities/' | relative_url }})).

Note that verbose logging is enabled per integration instance. This facilitates troubleshooting in a multi-instance setup as you'll only see verbose messages from the instance(s) you're interested in.

### Log File Location

You can find the **Home Assistant Core** log at **Settings** → **Systems** → **Logs**.

### Log Message Format

- **Timestamp:** e.g., `2026-01-31 17:20:22.174`
- **Severity:** e.g., `DEBUG`
- **HA thread name:** e.g., `(MainThread)`
- **Integration instance:** e.g., `[custom_components.smart_cover_automation.ABC12]`
- **Cover entity:** e.g., `[cover.kitchen]` (logged only when the message pertains to a cover)
- **Log message:** the actual log message, e.g., `Current weather condition: partlycloudy`

As you can see above, the integration instance field contains the last five characters of the instance's entry ID that logged the message (`ABC12` in the example). This makes it easy to distinguish between messages from multiple instances.

## Getting Help

### Before Seeking Help

1. **Enable verbose logging** and reproduce the issue.
1. **Check the logs** to understand what's going on.
1. **Document your configuration** and the exact problem.

### Where to Get Help

1. **Documentation:** Review all sections of this documentation.
1. **GitHub Issues:** [Report a bug](https://github.com/helgeklein/ha-smart-cover-automation/issues).
1. **Home Assistant Community:** [Join a forum discussion](https://community.home-assistant.io/).
