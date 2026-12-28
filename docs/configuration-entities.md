---
layout: default
title: UI Configuration Entities
nav_order: 5
description: "Configuration guide part 2 for Smart Cover Automation for Home Assistant."
permalink: /ui-configuration-entities/
---

# UI Configuration Entities

In addition to the rather static configuration settings managed through the wizard, the integration's behavior can be controlled via switches and other UI configuration entities on the device page of the integration instance.

## Integration Settings

The entities in this section control how the integration works.

### Enabled

**Enables** or disables the automation. This should be viewed as a on/off switch, a quick way to stop the integration altogether, one step short of deactivating it by Home Assistant's means.

### Feature Controls

The following entities change individual automation features at runtime. They are the same settings as in the configuration wizard: changing an entity changes the wizard setting and vice versa.

#### Evening Closure

- `Off` [default]: Covers are neither closed in the evening nor kept closed overnight.
- `Close once`: Covers are closed in the evening. You can open them manually afterward.
- `Close and keep closed`: Covers are closed in the evening. If they are reopened during the night, they are closed again. Manual override duration is respected.

Configuration wizard: step 7, **Close covers in the evening**.

#### Morning Opening

A switch [default: on]. Switched off, covers closed by evening closure stay closed. Heat protection doesn't open them partially, either. Once you move such a cover manually, the automation controls it normally again.

Configuration wizard: step 7, **Open covers in the morning**.

#### Tilt Angle Control

Defines when the integration changes the slats' tilt angle:

- `Off`: Never.
- `Day only`: During the day only. At night, the slats are left as they are.
- `Night only`: At night (evening closure) only. During the day, the slats are left as they are.
- `Day and night` [default]: During the day and at night.

Lock mode is not affected.

Configuration wizard: step 5, **Tilt angle control**.

#### Notes

- Heat protection and daytime control can be switched off via their respective modes: set **Heat protection** or **Daytime control mode** to `Off`.
- The other settings of a feature, e.g., the evening closure time or the covers to close, are configured in the configuration wizard. The morning opening switch only has an effect if evening closure is on.
- **Enabled** takes precedence: if it is off, all features are inactive.

Use case: control features from your own automations, e.g., to close the covers in the evening during autumn and winter only. This example uses the [Season](https://www.home-assistant.io/integrations/season/) integration:

{% raw %}
```yaml
alias: Evening closure only in autumn and winter
triggers:
  - trigger: state
    entity_id: sensor.season
  - trigger: homeassistant
    event: start
actions:
  - action: select.select_option
    target:
      entity_id: select.smart_cover_automation_evening_closure
    data:
      option: "{{ 'close_and_keep_closed' if states('sensor.season') in ['autumn', 'winter'] else 'off' }}"
```
{% endraw %}

Replace the entity IDs with the ones of your installation (Settings → Entities).

### Simulation Mode

If **simulation mode** is enabled, the automation runs through all calculations without actually moving the covers.

### Verbose Logging

**Verbose logging** enables or disables detailed logging.

## Cover Settings

The entities in this section control the cover movements.

### Daytime Control Mode

Choose which covers normal daytime control may move. The following settings are available:

- **Active:** Moves every eligible cover.
- **Passive:** Moves only covers that are at an integration-owned position, i.e., they are where one of the following Smart Cover Automation modes moved it to:
    - Heat protection
    - Evening closure
    - Lock mode `Force close and lock`
- **Off:** Disables normal daytime movement.

Examples:

- If a cover is manually closed during the day, normal daytime control won't open it again in passive mode, e.g., when heat protection ends. That would only happen in active mode. If the cover is configured for evening closure, evening closure takes it over in the evening, and it's opened the next morning.
- Evening closure takes over the covers it is configured for, also if they are already at their evening closure position (e.g., moved there manually) or are closed manually during the night while **Evening closure** is `Close and keep closed`. With **Morning opening** on, such covers are opened in the morning in passive mode, too. Exceptions:
    - A cover isn't taken over while a manual override pause is active, unless **Ignore manual override duration** is enabled, or while lockout protection keeps it from closing.
    - A fully open cover isn't taken over, e.g., with an evening closure position of 100 %.
- With **Morning opening** off, covers taken over by evening closure stay closed in the morning, in active mode, too.

### Daytime Cover Position (External Control)

These entities are only created when you select `External` as daytime strategy in the configuration wizard.

#### Global Entities

If `External` is configured as the global daytime strategy, the integration creates the following entity:

- **Daytime cover position: external control:** External cover position used during daytime.

Use case: you want to calculate the daytime cover position yourself.

#### Per-Cover Entities

If `External` is configured as a per-cover daytime strategy override, the integration creates a dedicated entity for that cover:

- Per-cover `Daytime cover position: external control`

Per-cover external daytime cover positions take precedence over the global external daytime cover position.

### Lock Mode

Lock mode moves the covers to either opened or closed state, or keeps them in their current position. It then locks the covers, keeping them in that position until lock mode is disabled.

Lock mode can be manually set, but is primarily designed to be triggered as an action, e.g., when a wind or hail warning is received from a weather service. Note that such automations are not part of this integration and need to be set up by the user.

**Lock mode** has the following options:

- `Unlocked (automation active)` [default]
- `Hold current position`
- `Force open and lock`
- `Force close and lock`

### Manual Override

**Manual override duration** specifies how long a cover is skipped after it has been moved manually (0 = no skipping).

### Tilt Angle (External Control)

These entities are only created when you select `External` as tilt angle control mode in the configuration wizard.

#### Global Entities

If `External` is configured as the global tilt angle control mode for day and/or night, the integration creates the corresponding global entity:

- **Tilt angle: external control (day):** External tilt angle used during daytime.
- **Tilt angle: external control (night):** External tilt angle used at night, including evening closure.

Use case: you want to calculate the slat angle yourself, for example from your own sun-position logic or a custom shading automation.

#### Per-Cover Entities

If `External` is configured as a per-cover tilt angle control mode override, the integration creates a dedicated entity for that cover:

- Per-cover `Tilt angle: external control (day)`
- Per-cover `Tilt angle: external control (night)`

Per-cover external tilt values take precedence over the matching global external tilt values.

## Heat Protection Settings

The entities in this section control how heat protection operates, and at which temperatures and sun positions the integration enables heat protection.

### Heat Protection Mode

The integration's heat protection functionality can operate in the following modes:

- **Off:** Heat protection is disabled
- **Auto:** Heat protection automatically closes covers if the following conditions are met:
    - The weather is hot.
    - The sun is shining.
    - The sun's azimuth is within a cover's azimuth tolerance (see below),
    - The sun's elevation is within the configured elevation range (see below).
- **Forced (sunny windows):** Heat protection closes all covers where the sun's azimuth is within a cover's azimuth tolerance. Essentially, this is auto mode but without the hot weather and sun shining requirements.
- **Forced (all windows):** Heat protection closes all covers independent of sun azimuth, hot weather, and sun shining. Sun elevation is taken into account, so covers close in the morning and open again in the evening.

### Heat Protection Temperature Thresholds

The integration uses both the daily minimum and maximum temperatures to determine whether the weather is hot enough to require heat protection. Configure minimum and maximum temperature thresholds via the following entities:

- **Heat protection: min. daily high temperature**
- **Heat protection: min. daily low temperature**

The weather is considered to be hot if both temperatures reach their thresholds. If today's low is unavailable, only the high is checked. By default, only today's temperatures count. To include the coming days, see [forecast influence](#forecast-influence).

### Forecast Influence

**Heat protection: forecast influence** specifies how much the forecast for the next three days counts when determining whether the weather is hot (0-100%, default: 0%).

A building takes time to heat up. A single hot day followed by cooler days may not require heat protection, while it can make sense to close the covers on a mild day right before a heatwave.

- **0%:** Only today's temperatures count.
- **50%:** Today counts for two thirds, the next three days together for one third.
- **100%:** Today counts for one third, the next three days together for two thirds.

Nearer days count more than later ones. The result is an *effective* daily high and low temperature. These are compared with the temperature thresholds instead of today's values.

Examples with a high temperature threshold of 24° C (the low temperature threshold is reached in both cases):

| Today's high | Next three days | Effective high at 0% | Effective high at 50% |
|---|---|---|---|
| 26° C | 20, 18, 18° C | 26.0° C: hot | 23.7° C: not hot |
| 22° C | 28, 30, 30° C | 22.0° C: not hot | 24.3° C: hot |

**Finding the right value:** Start with 50% and watch the [maximum and minimum temperature sensors]({{ '/troubleshooting/#sensors--related-entities' | relative_url }}) for a few days. At 0%, each sensor shows only today's value. Above 0%, it shows the effective value followed by today's temperature and the next three days.

**Notes:**

- If your weather service provides fewer than three future days, the available days are used and the forecast counts less overall.
- The setting also applies to [pre-closing covers in the evening]({{ '/configuration-wizard/#blocked-time-range' | relative_url }}). In that case, the next morning's day takes the place of today.
- The setting has no effect on covers whose **Weather: hot?** state is controlled externally (see below), except when pre-closing. Pre-closing always uses the forecast.
- The setting only matters in the heat protection mode `Auto`.

### Sun Azimuth

**Sun azimuth tolerance:** The maximum left/right angle at which the automation considers the sun to be shining on a cover. This global sun-angle setting can be overridden per cover in step 2 of the configuration wizard.

### Sun Elevation

**Minimum sun elevation:** The minimum angle above the horizon at which the automation considers the sun to be shining on a cover. This global sun-angle setting can be overridden per cover in step 2 of the configuration wizard.

**Maximum sun elevation:** The maximum angle above the horizon at which the automation considers the sun to be shining on a cover. This global sun-angle setting can be overridden per cover in step 2 of the configuration wizard.

### Weather: Hot? (External Control)

#### Global Entity

This binary switch is disabled by default. If you enable it, the integration stops using the weather forecast to determine if it's hot. In its stead, it uses the state of this switch. To go back to the weather forecast, simply disable it again.

**Use case:** you want to create your own logic for determining when it's "hot enough" to close the covers, e.g., based on indoor temperature.

#### Per-Cover Entity

In addition to the global entity, the **Weather: hot?** state can be externally configured for each cover individually. To that end, the integration creates one (initially disabled) entity per cover.

The integration determines a cover's **Weather: hot?** state by checking the following in the given order:

1. Per-cover `Weather: Hot? (External Control)` entity (if enabled).
2. Global `Weather: Hot? (External Control)` entity (if enabled).
3. Global calculation based on weather forecast data.

### Weather: Sunny? (External Control)

This entity allows you to set the sunny state much more accurately through an external source than is possible by way of the weather forecast.

This binary switch is disabled by default. If you enable it, the integration stops using the weather forecast to determine if it's sunny. In its stead, it uses the state of this switch. To go back to the weather forecast, simply disable it again.

**Use case:** you have your own pyranometer or luxmeter and want to use its measurements to tell this integration when it's "sunny enough" to close the covers.

**Practical example:** [use your PV to determine if the sun is shining]({{ '/weather-sunny-external-pv/' | relative_url }}).

## Time Settings

The entities in this section control externally supplied time values.

### Evening Closure (External Control)

This entity is only created when `Evening closure: mode` is set to `External` in the configuration wizard.

The integration then uses the configured time as the time at which covers are to be closed in the evening.

Use case: you want to determine the evening closing time from your own automation, for example based on household schedules.

### Morning Opening (External Control)

This entity is only created when `Morning opening: mode` is set to `External` in the configuration wizard.

The integration then uses the configured time as the earliest time at which covers closed by evening closure may reopen again.

Use case: you want to determine the morning opening time from your own automation, for example based on household schedules, alarm times, or another Home Assistant integration.

## Next Steps

After configuration, see the [Troubleshooting Guide]({{ '/troubleshooting/' | relative_url }}) for common issues and solutions.