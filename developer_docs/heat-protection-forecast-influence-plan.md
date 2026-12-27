# Implementation Plan: Forecast-Aware Heat Protection

## 1. Goal & Motivation

Currently, Smart Cover Automation determines whether the weather is hot (`temp_hot`) by comparing only **today's** daily forecast high and low temperatures against `daily_max_temperature_threshold` and `daily_min_temperature_threshold`.

**Problem:** A single hot day followed by several cooler days still activates heat protection even though the building's thermal mass will not sustainably overheat.

**Solution:** Optionally blend the daily forecast highs and lows for the **next 3 days** (`+1`, `+2`, `+3`) into the heat-protection temperature evaluation via a runtime-configurable **Forecast influence** slider (`0%`–`100%`, default `0%`), exposed in the integration's Configuration entities UI alongside the existing temperature thresholds, together with diagnostic sensors and structured logs so users can observe and tune the behavior directly.

## 2. Design Principles & Relationship to `ha-pi-thermostat-cca-control`

This design adapts the forecast-tuning architecture from `helgeklein/ha-pi-thermostat-cca-control`:

- **Single daily-forecast query over a 3-day horizon:** Reuses Home Assistant's `weather.get_forecasts(type="daily")` service call to extract daily highs and lows across today + the next 3 days (zero extra service calls per cycle).
- **High-level percentage slider mapped to internal weights:** Exposes a `NumberEntity` slider (`EntityCategory.CONFIG`, `NumberMode.SLIDER`, `%`, `runtime_configurable=True`), matching CCA's `cca_forecast_response_strength` / `cca_thermal_storage_persistence` controls. Moving the slider triggers a coordinator refresh rather than a full integration reload.
- **Intermediate diagnostic sensors:** Exposes computed forecast and effective values as `EntityCategory.DIAGNOSTIC` sensors backed by `CoordinatorData`, matching CCA's `cca_heat_score` / `cca_charge_target` visibility pattern.
- **Effective temperatures in °C instead of CCA's `[0, 100]` clipped score:** CCA drives a continuous `0–100%` cooling valve, whereas Smart Cover Automation evaluates a binary `temp_hot` decision against two user-configured °C thresholds with `AND` semantics. Blending temperatures directly in °C:
  - guarantees exact backward compatibility at `0%` with no discontinuity at `1%`,
  - preserves the `AND` contract between `daily_max_temperature_threshold` and `daily_min_temperature_threshold`,
  - lets genuinely cold upcoming days (`12 °C`) dampen a hot day more strongly than barely-below-threshold days (`23.5 °C`), which a `0`-clipped score cannot distinguish, and
  - produces diagnostic values in °C that users can compare directly against their configured thresholds.

## 3. Mathematical Model

### 3.1 Constants (`const.py`)

All parameters are centrally defined (no magic numbers):

| Constant | Value | Meaning |
|---|---|---|
| `HEAT_PROTECTION_FORECAST_HORIZON_DAYS` | `3` | Number of future days (`+1`, `+2`, `+3`) considered after the reference day |
| `HEAT_PROTECTION_FORECAST_INFLUENCE_MIN` | `0` | Minimum slider value (`%`) |
| `HEAT_PROTECTION_FORECAST_INFLUENCE_MAX` | `100` | Maximum slider value (`%`) |
| `HEAT_PROTECTION_FORECAST_INFLUENCE_STEP` | `5` | Slider step (`%`) |
| `DEFAULT_HEAT_PROTECTION_FORECAST_INFLUENCE` | `0` | Default slider value (`%`, preserves existing behavior) |
| `HEAT_PROTECTION_FORECAST_DAY_WEIGHTS` | `(3.0, 2.0, 1.0)` | Relative recency weights for Day `+1`, Day `+2`, Day `+3` (`50%`, `33.3%`, `16.7%` of forecast share) |
| `HEAT_PROTECTION_FORECAST_MAX_SHARE` | `2.0 / 3.0` | Maximum total forecast share at `100%` slider (`66.7%`), yielding `3 : 3 : 2 : 1` across Days `0..+3` |

### 3.2 Day Weights & Effective Temperatures

Let $p = \text{heat\_protection\_forecast\_influence} / 100.0 \in [0.0, 1.0]$, $F_{\max} = \frac{2}{3}$, and $(r_1, r_2, r_3) = (3.0, 2.0, 1.0)$ with $R = \sum_{k=1}^{3} r_k = 6.0$.

Base (unnormalized) weights for offsets $d \in \{0, 1, 2, 3\}$:

$$w_0(p) = 1 - F_{\max} \cdot p = 1 - \frac{2}{3} p$$
$$w_d(p) = F_{\max} \cdot p \cdot \frac{r_d}{R} \quad \text{for } d \in \{1, 2, 3\} \quad \left(\frac{3}{9} p,\ \frac{2}{9} p,\ \frac{1}{9} p\right)$$

For any subset of available days $D_{\text{avail}} \subseteq \{0, 1, 2, 3\}$ with $0 \in D_{\text{avail}}$, normalize over available days:

$$\tilde{w}_d = \frac{w_d(p)}{\sum_{k \in D_{\text{avail}}} w_k(p)}, \qquad T_{\text{eff}} = \sum_{d \in D_{\text{avail}}} \tilde{w}_d \cdot T_d$$

For diagnostics, define the standalone recency-weighted future forecast average over available future days $D_F = D_{\text{avail}} \setminus \{0\}$ (computed whenever $D_F \neq \emptyset$, even when $p = 0$):

$$T_{\text{forecast}} = \frac{\sum_{d \in D_F} r_d \cdot T_d}{\sum_{d \in D_F} r_d}, \qquad F_{\text{applied}} = \sum_{d \in D_F} \tilde{w}_d$$

This satisfies the exact identity for **all** subsets of available future days (including partial 1- or 2-day forecasts):

$$T_{\text{eff}} = (1 - F_{\text{applied}}) \cdot T_0 + F_{\text{applied}} \cdot T_{\text{forecast}}$$

### 3.3 Weight Table (All 3 Future Days Available)

| Slider (`p`) | Today (`w_0`) | Day `+1` | Day `+2` | Day `+3` | Total forecast (`F_applied`) |
|---:|---:|---:|---:|---:|---:|
| `0%` | `100.0%` | `0.0%` | `0.0%` | `0.0%` | `0.0%` |
| `25%` | `83.3%` | `8.3%` | `5.6%` | `2.8%` | `16.7%` |
| `50%` | `66.7%` | `16.7%` | `11.1%` | `5.6%` | `33.3%` |
| `75%` | `50.0%` | `25.0%` | `16.7%` | `8.3%` | `50.0%` |
| `100%` | `33.3%` | `33.3%` | `22.2%` | `11.1%` | `66.7%` |

### 3.4 Threshold Decision Rule

Compute `effective_max` from Day `0..+3` highs and `effective_min` from Day `0..+3` lows (requiring Day `0` low to be non-`None`), then apply the existing dual-threshold check unchanged:

```python
meets_daily_max_threshold = effective_max >= daily_max_temperature_threshold
meets_daily_min_threshold = (
    effective_min >= daily_min_temperature_threshold if effective_min is not None else None
)
temp_hot = meets_daily_max_threshold and (meets_daily_min_threshold is not False)
```

### 3.5 Guaranteed Properties

- **Exact compatibility at `0%`:** $F_{\text{applied}} = 0$, $T_{\text{eff}} = T_0$.
- **Linear slider response:** Each `+5%` slider step shifts $T_{\text{eff}}$ linearly across `0%..100%`.
- **Today never outweighed by tomorrow:** $w_0 \ge w_1 > w_2 > w_3 \ge 0$ for every $p \in [0, 1]$.
- **Recency decay preserves 2-day hot spells** while suppressing isolated 1-day hot spikes followed by cool weather.
- **Symmetric thermal-inertia behavior:** Suppresses isolated hot spikes followed by cool days and can activate protection early on a warm-ish day (`~22 °C`) directly preceding a multi-day heatwave (`32–34 °C`).

## 4. Scope & Non-Goals

### In scope
- Pure multi-day temperature evaluation module shared by normal daytime runs and blocked-time-range pre-close.
- Runtime-configurable `NumberEntity` slider (`EntityCategory.CONFIG`, `NumberMode.SLIDER`) on the integration's device page.
- Single-call multi-day daily forecast extraction in `HomeAssistantInterface` with Fahrenheit-to-Celsius conversion and graceful partial-horizon fallback.
- Same-day offline caching of future forecast days in `WeatherSnapshot` (cleared on local date rollover), while keeping `CurrentDayTemperatureExtrema` monotonic latching strictly on Day `0`.
- Dedicated `EntityCategory.DIAGNOSTIC` sensors backed by `CoordinatorData`, plus structured `INFO`/`DEBUG` logging.
- Translations for all 10 supported locales in `custom_components/smart_cover_automation/translations/`.
- Full unit, component, and integration test coverage.

### Out of scope
- **Configuration wizard (`config_flow.py`):** No changes. Consistent with `daily_max_temperature_threshold`, `daily_min_temperature_threshold`, and `heat_protection_mode`, forecast influence is configured via the device page's Configuration entities only.
- **Config-entry schema migration:** Not needed. Missing `heat_protection_forecast_influence` in existing options resolves to `0`.
- **Human-facing documentation (`/docs/*.md`, `README.md`, `developer_docs/release_notes.md`):** To be updated separately when requested.

## 5. Edge Cases & Robustness Rules

1. **Single `weather.get_forecasts` call per update cycle:** Both normal updates and blocked-time pre-close extract Day `0` and Days `+1..+3` from a single `weather.get_forecasts(type="daily")` response.
2. **Day-0 monotonic latching vs. live future forecasts:**
   - Day `0` continues to pass through `_set_current_day_temperature_extrema()` (`max` of highs, `min` of lows) and persists in `AutomationStateStore`.
   - Days `+1..+3` are **never** monotonically latched; they always reflect the latest forecast so an approaching cold front or warming trend takes effect immediately.
3. **Temporary offline resilience & midnight rollover:**
   - Store `future_forecasts: tuple[DailyTemperatureForecast, ...]` in `WeatherSnapshot`.
   - When `weather.get_forecasts` temporarily fails on the same local day, reuse cached `future_forecasts` filtered strictly to dates in `{current_day + 1, current_day + 2, current_day + 3}`.
   - On local date rollover (`_clear_expired_current_day_temperature_extrema`), clear `future_forecasts = ()` alongside `temp_max` / `temp_min`.
4. **Missing or incomplete future forecast days:**
   - Providers returning fewer than 3 future days, duplicate dates (first valid entry per date wins), or non-numeric temperatures on a future day omit only the missing offset(s) and renormalize $\tilde{w}_d$ over available days.
   - If 0 future days are available, $\tilde{w}_0 = 1.0$, `temp_forecast_max = None`, `temp_forecast_min = None`, `heat_protection_forecast_weight = 0.0`, and `temp_eff = temp_today`.
   - Day `0` missing `temp_max` continues to raise `InvalidSensorReadingError` (same as today).
5. **Missing `templow` (`temp_min`) handling:**
   - If a future day has `temp_max` but `temp_min is None`, include that day in `effective_max` and omit it from `effective_min` (renormalizing `min` weights over days that have a low).
   - If **Day `0`** has `temp_min is None`, set `effective_min = None` (do **not** compute `effective_min` from future days alone, which would cause a low slider setting like `5%` to jump to `100%` future weight on the minimum-temperature check). `temp_forecast_min` may still be computed for diagnostics from available future lows.
6. **Blocked-time-range pre-close parity:**
   - `_build_blocked_time_range_pre_close_sensor_data()` evaluates `target_date` (next morning) with future days `target_date + 1 .. target_date + 3` using the **same** pure `evaluate_heat_protection_temperature()` helper, so evening pre-close and next-morning daytime automation agree on isolated hot days.
7. **External overrides and heat-protection modes:**
   - Precedence remains unchanged: per-cover `weather_hot_external_control` > global `weather_hot_external_control` > forecast-derived `temp_hot`.
   - `HeatProtectionMode.OFF`, `FORCED_SUNNY_WINDOWS`, and `FORCED_ALL_WINDOWS` remain unchanged.
   - Diagnostic temperature sensors (`temp_effective_*`, `temp_forecast_*`, `heat_protection_forecast_weight`) still publish the forecast calculation even when an external hot override is active.
8. **ResolvedConfig contract invariant (`tests/unit/test_config.py`):**
   - `test_keys_and_defaults_registry_complete_mirrors_contract` asserts that `{_field_name(k) for k in ConfKeys} == {f.name for f in fields(ResolvedConfig)}`.
   - Therefore, add **only** `heat_protection_forecast_influence: int` as a dataclass field on `ResolvedConfig`. Expose derived base weights via a `@property` on `ResolvedConfig` (or a pure function in the forecast helper module), **not** as an extra dataclass field.
9. **Backward compatibility for `HomeAssistantInterface` mocks:**
   - Keep `get_daily_temperature_extrema()` and `get_forecast_snapshot_for_date()` intact for direct callers and unit tests.
   - Add `get_daily_temperature_forecasts()` and `get_forecast_snapshot_with_horizon()` as the multi-day entry points used by `AutomationEngine`, and update the test fixtures/mocks in the affected test files listed in Phase 6.

## 6. Phased Implementation Plan

### Phase 1: Constants & Pure Forecast Evaluation Module

1. **`custom_components/smart_cover_automation/const.py`**
   - Add forecast constants:
     - `HEAT_PROTECTION_FORECAST_HORIZON_DAYS: Final[int] = 3`
     - `HEAT_PROTECTION_FORECAST_INFLUENCE_MIN: Final[int] = 0`
     - `HEAT_PROTECTION_FORECAST_INFLUENCE_MAX: Final[int] = 100`
     - `HEAT_PROTECTION_FORECAST_INFLUENCE_STEP: Final[int] = 5`
     - `DEFAULT_HEAT_PROTECTION_FORECAST_INFLUENCE: Final[int] = 0`
     - `HEAT_PROTECTION_FORECAST_DAY_WEIGHTS: Final[tuple[float, float, float]] = (3.0, 2.0, 1.0)`
     - `HEAT_PROTECTION_FORECAST_MAX_SHARE: Final[float] = 2.0 / 3.0`
   - Add entity keys:
     - `NUMBER_KEY_HEAT_PROTECTION_FORECAST_INFLUENCE: Final[str] = "heat_protection_forecast_influence"`
     - `SENSOR_KEY_TEMP_EFFECTIVE_MAX: Final[str] = "temp_effective_max"`
     - `SENSOR_KEY_TEMP_EFFECTIVE_MIN: Final[str] = "temp_effective_min"`
     - `SENSOR_KEY_TEMP_FORECAST_MAX: Final[str] = "temp_forecast_max"`
     - `SENSOR_KEY_TEMP_FORECAST_MIN: Final[str] = "temp_forecast_min"`
     - `SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT: Final[str] = "heat_protection_forecast_weight"`

2. **New module `custom_components/smart_cover_automation/heat_protection_forecast.py`**
   - `@dataclass(frozen=True, slots=True) class DailyTemperatureForecast`:
     - `forecast_date: date`
     - `temp_max: float`
     - `temp_min: float | None`
   - `@dataclass(frozen=True, slots=True) class HeatProtectionTemperatureAssessment`:
     - `today_max: float`
     - `today_min: float | None`
     - `forecast_max: float | None`
     - `forecast_min: float | None`
     - `effective_max: float`
     - `effective_min: float | None`
     - `applied_forecast_weight_max: float` (`0.0..1.0`)
     - `applied_forecast_weight_min: float` (`0.0..1.0`)
     - `forecast_days_used_max: int` (`0..3`)
     - `forecast_days_used_min: int` (`0..3`)
     - `meets_daily_max_threshold: bool`
     - `meets_daily_min_threshold: bool | None`
     - `temp_hot: bool`
   - Pure functions:
     - `compute_forecast_day_weights(forecast_influence: float) -> tuple[float, float, float, float]`
     - `evaluate_heat_protection_temperature(base_date, today_max, today_min, future_forecasts, forecast_influence, daily_max_threshold, daily_min_threshold) -> HeatProtectionTemperatureAssessment`
   - Ensure future entries are matched strictly by `offset = (entry.forecast_date - base_date).days` in `1..HEAT_PROTECTION_FORECAST_HORIZON_DAYS` (ignoring past, Day-0, out-of-horizon, or duplicate dates).

### Phase 2: Configuration Registry (`config.py`)

- **`custom_components/smart_cover_automation/config.py`**
  - Add `ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE = "heat_protection_forecast_influence"`.
  - Add `_Converters.to_forecast_influence(v: Any) -> int`: converts numeric value to `int` (or `round(float(v))` for float inputs from HA number entities) and raises `ValueError` if outside `[HEAT_PROTECTION_FORECAST_INFLUENCE_MIN, HEAT_PROTECTION_FORECAST_INFLUENCE_MAX]` so `resolve()` falls back safely to the default `0`.
  - Register in `CONF_SPECS`:
    ```python
    ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE: _ConfSpec(
        default=DEFAULT_HEAT_PROTECTION_FORECAST_INFLUENCE,
        converter=_Converters.to_forecast_influence,
        runtime_configurable=True,
    ),
    ```
  - Add `heat_protection_forecast_influence: int` to `ResolvedConfig` (maintaining 1:1 parity with `ConfKeys`), plus optional `@property def heat_protection_forecast_day_weights(self) -> tuple[float, float, float, float]`.
  - Verify `get_runtime_configurable_keys()` and `is_runtime_configurable_key()` automatically include `"heat_protection_forecast_influence"` via `spec.runtime_configurable=True`.

### Phase 3: Weather Forecast Retrieval (`ha_interface.py`)

- **`custom_components/smart_cover_automation/ha_interface.py`**
  - Add shared helper `_extract_daily_forecasts_from_list(state, entity_id, forecast_list, base_date, horizon_days) -> list[DailyTemperatureForecast]`:
    - Builds a `dict[date, dict[str, Any]]` keeping the first dict entry per parsed date (preserving `_find_day_forecast_for_date` precedence).
    - Requires `base_date` to be present with a valid numeric `temp_max`; otherwise raises `InvalidSensorReadingError`.
    - For offsets `1..horizon_days`, extracts `(temp_max, temp_min)` when present and numeric; skips missing/malformed future days with a `DEBUG` log.
    - Converts all temperatures via `_convert_forecast_temperature_to_celsius(state, ...)`.
    - Logs a single warning when `base_date` is missing `temp_min` (matching existing behavior).
  - Add `async def get_daily_temperature_forecasts(self, entity_id: str, start_date: date | None = None, horizon_days: int = const.HEAT_PROTECTION_FORECAST_HORIZON_DAYS, *, log_context: str | None = None) -> list[DailyTemperatureForecast]`.
  - Add `async def get_forecast_snapshot_with_horizon(self, entity_id: str, target_date: date, horizon_days: int = const.HEAT_PROTECTION_FORECAST_HORIZON_DAYS, *, log_context: str | None = None) -> tuple[float | None, float | None, str | None, tuple[DailyTemperatureForecast, ...]]` so blocked-time pre-close gets `target_date` extrema, condition, and `target_date + 1..3` forecasts in one service call.
  - Keep existing `get_daily_temperature_extrema()` and `get_forecast_snapshot_for_date()` intact for backward compatibility.

### Phase 4: Engine, State Flow, & Logging (`data.py`, `cover_automation.py`, `automation_engine.py`)

1. **`custom_components/smart_cover_automation/data.py`**
   - Add optional diagnostic fields to `CoordinatorData`:
     - `temp_effective_max: float | None = None`
     - `temp_effective_min: float | None = None`
     - `temp_forecast_max: float | None = None`
     - `temp_forecast_min: float | None = None`
     - `heat_protection_forecast_weight: float | None = None` (stored as percentage `0.0..100.0`, rounded to 1 decimal or raw float formatted via `suggested_display_precision=1`)

2. **`custom_components/smart_cover_automation/cover_automation.py`**
   - Add matching optional fields (defaulting to `None`) to `SensorData`:
     - `temp_effective_max: float | None = None`
     - `temp_effective_min: float | None = None`
     - `temp_forecast_max: float | None = None`
     - `temp_forecast_min: float | None = None`
     - `heat_protection_forecast_weight: float | None = None`

3. **`custom_components/smart_cover_automation/automation_engine.py`**
   - Extend `WeatherSnapshot` with `future_forecasts: tuple[DailyTemperatureForecast, ...] = ()`.
   - In `_clear_expired_current_day_temperature_extrema(current_day)`: clear `self._weather_snapshot.future_forecasts = ()` when the local date rolls over.
   - In `_gather_sensor_data()`:
     - Call `await self._ha_interface.get_daily_temperature_forecasts(self.resolved.weather_entity_id, start_date=current_day)`.
     - Pass Day `0`'s `(temp_max, temp_min)` through `_set_current_day_temperature_extrema(current_day, ...)` and store future entries (`offset >= 1`) in `self._weather_snapshot.future_forecasts`.
     - On temporary forecast error, fall back to cached Day-0 extrema and cached `self._weather_snapshot.future_forecasts` filtered to `(current_day + 1 .. current_day + 3)`.
     - Call `evaluate_heat_protection_temperature(...)` using Day-0 latched extrema, valid future forecasts, `self.resolved.heat_protection_forecast_influence`, and configured thresholds.
     - Apply `weather_hot_external_control` override after computing the assessment so diagnostic temperature fields remain populated.
     - Populate `SensorData` and `CoordinatorData` fields, and include them in `sensor_states` (`INFO`), `global_settings` (`INFO`), and `DEBUG` temperature logs.
   - In `_build_blocked_time_range_pre_close_sensor_data()`:
     - Call `await self._ha_interface.get_forecast_snapshot_with_horizon(self.resolved.weather_entity_id, target_date, log_context=...)`.
     - When `temp_max is not None`, call `evaluate_heat_protection_temperature(...)` anchored at `target_date` and log effective/forecast temperatures at `DEBUG`.

### Phase 5: Entities & Translations (`number.py`, `sensor.py`, `translations/`)

1. **`custom_components/smart_cover_automation/number.py`**
   - Add `HeatProtectionForecastInfluenceNumber(IntegrationNumber)`:
     - `key = NUMBER_KEY_HEAT_PROTECTION_FORECAST_INFLUENCE`
     - `translation_key = NUMBER_KEY_HEAT_PROTECTION_FORECAST_INFLUENCE`
     - `entity_category = EntityCategory.CONFIG`
     - `icon = "mdi:calendar-range"`
     - `native_min_value = HEAT_PROTECTION_FORECAST_INFLUENCE_MIN` (`0`)
     - `native_max_value = HEAT_PROTECTION_FORECAST_INFLUENCE_MAX` (`100`)
     - `native_step = HEAT_PROTECTION_FORECAST_INFLUENCE_STEP` (`5`)
     - `mode = NumberMode.SLIDER`
     - `native_unit_of_measurement = "%"`
     - Override `async_set_native_value(self, value: float)` to persist `int(round(value))` cleanly.
   - Register in `async_setup_entry()` right after `DailyMinTemperatureThresholdNumber`.

2. **`custom_components/smart_cover_automation/sensor.py`**
   - Add 5 `EntityCategory.DIAGNOSTIC` sensor classes (no `state_class`, `suggested_display_precision=1`):
     - `TempEffectiveMaxSensor` (`temp_effective_max`, `SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-up`)
     - `TempEffectiveMinSensor` (`temp_effective_min`, `SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-down`)
     - `TempForecastMaxSensor` (`temp_forecast_max`, `SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-up`)
     - `TempForecastMinSensor` (`temp_forecast_min`, `SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-down`)
     - `HeatProtectionForecastWeightSensor` (`heat_protection_forecast_weight`, unit `"%"`, icon `mdi:scale-balance`)
   - Register all 5 in `async_setup_entry()`.

3. **`custom_components/smart_cover_automation/translations/*.json`** (all 10 locales: `en`, `de`, `es`, `fr`, `it`, `nl`, `pl`, `pt`, `sv`, `zh-CN`)
   - English labels in `en.json`:
     - `entity.number.heat_protection_forecast_influence.name`: `"Heat protection: forecast influence"`
     - `entity.sensor.temp_effective_max.name`: `"Temperature: effective maximum"`
     - `entity.sensor.temp_effective_min.name`: `"Temperature: effective minimum"`
     - `entity.sensor.temp_forecast_max.name`: `"Temperature: forecast maximum (3 days)"`
     - `entity.sensor.temp_forecast_min.name`: `"Temperature: forecast minimum (3 days)"`
     - `entity.sensor.heat_protection_forecast_weight.name`: `"Heat protection: applied forecast weight"`
   - Add localized equivalents in the other 9 translation files so `tests/localization/test_translations.py` reports zero missing-key warnings.

### Phase 6: Tests & Verification

1. **New unit tests: `tests/unit/test_heat_protection_forecast.py`**
   - Weight normalization and monotonicity across `0%, 25%, 50%, 75%, 100%` (`w_0 >= w_1 > w_2 > w_3 >= 0`).
   - Exact algebraic identity `T_eff == (1 - F_applied) * T_today + F_applied * T_forecast` for full and partial horizons.
   - Weather scenarios: isolated hot day suppressed, extreme spike, 2-day hot spell preserved, sustained warm spell, hot days + cold nights, mild pre-heatwave day, cold pre-heatwave day.
   - Edge cases: `0` future days, `1`/`2` future days, out-of-order/duplicate/out-of-horizon dates, missing `templow` on future day vs. missing `templow` on Day `0`.

2. **Config unit tests: `tests/unit/test_config.py`**
   - Default `0`, valid range `0..100`, float coercion, out-of-range (`-5`, `105`) and invalid string fallback to `0`, `runtime_configurable` membership, and `ResolvedConfig` mirror contract passing.

3. **HA interface tests: `tests/ha_interface/test_ha_interface.py`**
   - `get_daily_temperature_forecasts`: single service call, 4-day extraction, Fahrenheit→Celsius conversion across all days, partial horizon (`1` or `2` future days), malformed future day skipped, missing Day-0 `temp_max` raises `InvalidSensorReadingError`, duplicate date handling.
   - `get_forecast_snapshot_with_horizon`: single service call returning `target_date` extrema, condition, and `target_date + 1..3`.

4. **Engine & pre-close tests: `tests/automation_engine/test_automation_engine.py`**
   - Update shared mock fixture for `get_daily_temperature_forecasts` / `get_forecast_snapshot_with_horizon`.
   - Test Day-0 monotonic latching combined with live future forecast updates.
   - Test temporary offline reuse of cached future forecasts and clearing on midnight rollover.
   - Test external `weather_hot_external_control` precedence while diagnostic forecast sensors remain populated.
   - Test blocked-time pre-close skipping an isolated hot tomorrow when `forecast_influence` suppresses it, and activating when a multi-day hot spell is forecast.

5. **Component & integration tests:**
   - `tests/components/number/test_number_setup.py`: update expected base entity count (`6` → `7`) and assert `HeatProtectionForecastInfluenceNumber`.
   - `tests/components/number/test_number_entities_parameterized.py`: add `heat_protection_forecast_influence` config entry (`NumberMode.SLIDER`, `0..100`, step `5`, `%`, default `0.0`).
   - `tests/components/sensor/test_sensor_setup.py`: update expected sensor count (`9` → `14`) and assert all 5 new diagnostic sensor types.
   - `tests/components/sensor/test_sensors_parameterized.py`: add the 5 new data-based diagnostic sensors.
   - `tests/integration/test_smart_reload.py`, `tests/integration/test_entity_data_flow.py`, `tests/integration/test_runtime_real_ha.py`, `tests/integration/test_multi_instance.py`, `tests/components/switch/test_weather_sunny_override.py`: update weather mocks if needed, verify slider updates trigger refresh without reload, and verify live state propagation to the new diagnostic sensors.
   - `tests/localization/test_translations.py`: confirm all 10 locale files pass without warnings.

6. **Final validation:**
   - Run targeted tests via `python3 -m pytest ...`, full suite via `scripts/test`, and lint/type checks via `scripts/lint`.

## 7. Open Confirmation Point (Optional Before Coding)

- **Symmetric vs. dampen-only:** The plan uses the symmetric blend (suppresses single hot days *and* pre-protects on a warm-ish day right before a severe heatwave). If strictly one-sided dampening is preferred (`effective = min(today, blended)`), it is a two-line adjustment inside `evaluate_heat_protection_temperature()` in Phase 1.
