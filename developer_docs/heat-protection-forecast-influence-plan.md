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

Whenever at least one future day is available ($D_F \neq \emptyset$), this satisfies the algebraic identity (subject to floating-point rounding):

$$T_{\text{eff}} = (1 - F_{\text{applied}}) \cdot T_0 + F_{\text{applied}} \cdot T_{\text{forecast}}$$

When no future days are available ($D_F = \emptyset$), $T_{\text{forecast}}$ is `None`, $F_{\text{applied}} = 0$, and $T_{\text{eff}} = T_0$.

### 3.3 Weight Table (All 3 Future Days Available)

| Slider (`p`) | Today (`w_0`) | Day `+1` | Day `+2` | Day `+3` | Total forecast (`F_applied`) |
|---:|---:|---:|---:|---:|---:|
| `0%` | `100.0%` | `0.0%` | `0.0%` | `0.0%` | `0.0%` |
| `25%` | `83.3%` | `8.3%` | `5.6%` | `2.8%` | `16.7%` |
| `50%` | `66.7%` | `16.7%` | `11.1%` | `5.6%` | `33.3%` |
| `75%` | `50.0%` | `25.0%` | `16.7%` | `8.3%` | `50.0%` |
| `100%` | `33.3%` | `33.3%` | `22.2%` | `11.1%` | `66.7%` |

### 3.4 Threshold Decision Rule

Compute `effective_max` from Day `0..+3` highs and `effective_min` from Day `0..+3` lows (requiring Day `0` low to be non-`None`), tracking `applied_forecast_weight_max` and `applied_forecast_weight_min` independently since `templow` coverage can differ from `temperature` coverage. Then apply the existing dual-threshold check unchanged:

```python
meets_daily_max_threshold = effective_max >= daily_max_temperature_threshold
meets_daily_min_threshold = (
    effective_min >= daily_min_temperature_threshold if effective_min is not None else None
)
temp_hot = meets_daily_max_threshold and (meets_daily_min_threshold is not False)
```

### 3.5 Guaranteed Properties

- **Exact compatibility at `0%`:** At $p = 0$, $(w_0, w_1, w_2, w_3) = (1, 0, 0, 0)$, $F_{\text{applied}} = 0$, and $T_{\text{eff}} = T_0$.
- **Slider response:**
  - **Linear in $p$ when all 3 future days are available** ($\sum_{k=0}^{3} w_k(p) = 1$, so each `+5%` step produces an equal `°C` shift across `0%..100%`).
  - **Strictly monotonic (nonlinear under renormalization) when 1 or 2 future days are available** — for example, with only Day `+1` available, $F_{\text{applied}}(p) = \frac{p}{3 - p}$, yielding `20.0%` at a `50%` slider and `50.0%` at `100%`.
  - **Constant ($T_{\text{eff}} = T_0$)** when 0 future days are available.
- **Weight ordering:** At $p = 0$, $w_0 = 1$ and $w_1 = w_2 = w_3 = 0$. For every $p \in (0, 1]$, $w_0 \ge w_1 > w_2 > w_3 > 0$ (and normalized weights $\tilde{w}_d$ preserve non-increasing recency order across available offsets). Today is never outweighed by tomorrow.
- **Multi-day warm-spell resilience (not unconditional):** Recency decay allocates `2/3` of total weight to Days `0` and `+1` at `100%` (versus `1/2` under equal 4-day weighting), making 2-day warm spells significantly more resilient to cooler Days `+2`/`+3`. However, a narrow 2-day hot margin followed by much colder days can still drop below threshold at high slider settings (e.g., highs of `26, 26, 18, 18 °C` blend to `23.33 °C` at `100%`, below the default `24.0 °C` threshold).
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

1. **At most one `weather.get_forecasts` call per update cycle (including blocked-time pre-close):**
   - `AutomationEngine.run()` fetches a single parsed `DailyForecastBundle` (retaining **all** dated entries returned by the provider, not truncated to `today + 3`) inside `_gather_sensor_data()` and passes `(forecast_bundle, forecast_fetch_attempted=True)` into `_run_blocked_time_range_pre_close()` → `_build_blocked_time_range_pre_close_sensor_data()`.
   - On a blocked-time transition, both today's window (`current_day .. current_day + 3`) and pre-close's window (`target_date .. target_date + 3`) are extracted from that single response. If the initial fetch failed during the same `run()`, pre-close does not issue a second call.
2. **Decoupled parsing vs. base-day validation (do not discard valid data on missing base-day high):**
   - `get_daily_forecast_bundle()` only raises `WeatherEntityNotFoundError` (entity missing) or `InvalidSensorReadingError` (service call failed / response malformed / forecast list empty). Missing dates or missing `temp_max` on any specific day never cause parsing to raise.
   - **Daytime (`_gather_sensor_data`):** Always extracts live future days (`current_day + 1 .. current_day + 3`) from `forecast_bundle` and refreshes `_weather_snapshot.future_forecasts`, even if `current_day` is missing or lacks `temp_max` in the payload. If `current_day` lacks a valid `temp_max`, today's latched `CurrentDayTemperatureExtrema` (or cached snapshot) is still blended with the freshly parsed future days, while logging the existing unavailable warning. Cached `_weather_snapshot.future_forecasts` are only reused when the service call itself fails (`forecast_bundle is None`).
   - **Pre-close (`_build_blocked_time_range_pre_close_sensor_data`):** Reads `temp_max`, `temp_min`, and `condition` independently from `target_date`'s record. When `target_date` exists with a valid `condition` (e.g. `"sunny"`) and `temp_max is None`, `weather_sunny` is preserved and only the temperature-unavailable message is emitted (preserving existing behavior).
3. **Day-0 monotonic latching vs. live future forecasts:**
   - Day `0` continues to pass through `_set_current_day_temperature_extrema()` (`max` of highs, `min` of lows) and persists in `AutomationStateStore`.
   - Days `+1..+3` are **never** monotonically latched; they always reflect the latest forecast so an approaching cold front or warming trend takes effect immediately.
4. **Temporary offline resilience & midnight rollover:**
   - Store `future_forecasts: tuple[DailyTemperatureForecast, ...]` in `WeatherSnapshot`.
   - When `weather.get_forecasts` temporarily fails on the same local day (`forecast_bundle is None`), reuse cached `future_forecasts` filtered strictly to dates in `{current_day + 1, current_day + 2, current_day + 3}`.
   - On local date rollover (`_clear_expired_current_day_temperature_extrema`), clear `future_forecasts = ()` alongside `temp_max` / `temp_min`.
5. **Duplicate dates, partial horizons, and non-finite/`bool` temperature safety:**
   - `DailyForecastBundle` stores all parsed entries per date in response order (`entries_by_date: dict[date, tuple[DailyForecastRecord, ...]]`):
     - **Base day (`get_base_day(base_date)`):** Returns the **first** entry matching `base_date` (even if its `temp_max` is `None`/malformed), preserving exact compatibility with `_find_day_forecast_for_date` and `0%` mode.
     - **Future days (`get_future_temperatures(base_date, horizon_days)`):** For each offset `1..horizon_days`, returns the **first** entry matching `base_date + offset` that has a valid finite `temp_max` (taking its finite `temp_min` if present, else `None`).
   - **Non-finite & boolean rejection (defense in depth):**
     - `_extract_temperature()` rejects `bool`, `NaN`, and `±inf` via `isinstance(temp_value, (int, float)) and not isinstance(temp_value, bool) and math.isfinite(temp_value)`.
     - `evaluate_heat_protection_temperature()` independently validates/filters non-finite and `bool` inputs and skips zero-weight terms (`w_d == 0` / `forecast_influence <= 0`) so `0.0 * NaN` can never contaminate `T_eff`.
   - Providers returning fewer than 3 future days omit only the missing offset(s) and renormalize $\tilde{w}_d$ over available days. If 0 future days are available, $\tilde{w}_0 = 1.0$, `temp_forecast_max = None`, `temp_forecast_min = None`, `heat_protection_forecast_weight_max = 0.0`, `heat_protection_forecast_weight_min = 0.0` (if `today_min is not None` else `None`), and `temp_eff = temp_today`.
6. **Missing `templow` (`temp_min`) handling:**
   - If a future day has `temp_max` but `temp_min is None`, include that day in `effective_max` and omit it from `effective_min` (renormalizing `min` weights over days that have a low). `applied_forecast_weight_max` and `applied_forecast_weight_min` are tracked and exposed separately because their values can differ (e.g. `66.7%` vs. `50.0%` at `100%` slider when only tomorrow includes `templow`).
   - If **Day `0`** has `temp_min is None`, set `effective_min = None` and `applied_forecast_weight_min = None` (do **not** compute `effective_min` from future days alone, which would cause a low slider setting like `5%` to jump to `100%` future weight on the minimum-temperature check). `temp_forecast_min` may still be computed for diagnostics from available future lows.
7. **Shared evaluation formula for blocked-time pre-close:**
   - `_build_blocked_time_range_pre_close_sensor_data()` evaluates `target_date` (next morning) with future days `target_date + 1 .. target_date + 3` using the **same** pure `evaluate_heat_protection_temperature()` helper. Given **identical** base-day and future-day temperature inputs (with external hot overrides inactive), pre-close and daytime automation produce the identical `temp_hot` decision.
   - Evening pre-close and next-morning daytime decisions can still legitimately differ when:
     1. the trailing day (`target_date + 3` = `today + 4`) is not yet present in the provider's horizon at pre-close time (e.g., `[26, 26, 18]` blends to `24.0 °C` at pre-close, while adding Day `+3 = 18 °C` by morning drops `[26, 26, 18, 18]` to `23.33 °C`),
     2. the weather provider updates its forecast overnight,
     3. daytime monotonic latching in `CurrentDayTemperatureExtrema` retains an earlier higher max / lower min, or
     4. `weather_hot_external_control` switches override daytime `temp_hot` (pre-close sets `ignore_weather_external_controls=True`).
8. **External overrides and heat-protection modes:**
   - Precedence remains unchanged: per-cover `weather_hot_external_control` > global `weather_hot_external_control` > forecast-derived `temp_hot`.
   - `HeatProtectionMode.OFF`, `FORCED_SUNNY_WINDOWS`, and `FORCED_ALL_WINDOWS` remain unchanged.
   - Diagnostic temperature and weight sensors still publish the forecast calculation even when an external hot override is active.
9. **ResolvedConfig contract invariant (`tests/unit/test_config.py`):**
   - `test_keys_and_defaults_registry_complete_mirrors_contract` asserts that `{_field_name(k) for k in ConfKeys} == {f.name for f in fields(ResolvedConfig)}`.
   - Therefore, add **only** `heat_protection_forecast_influence: int` as a dataclass field on `ResolvedConfig`. Expose derived base weights via a `@property` on `ResolvedConfig` (or a pure function in `heat_protection_forecast.py`), **not** as an extra dataclass field.
10. **Backward compatibility for `HomeAssistantInterface`:**
    - Keep `get_daily_temperature_extrema()` and `get_forecast_snapshot_for_date()` intact for direct callers and existing unit tests.
    - Add `get_daily_forecast_bundle()` as the single-call entry point used by `AutomationEngine`, and update the engine/integration test mocks listed in Phase 6.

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
     - `SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MAX: Final[str] = "heat_protection_forecast_weight_max"`
     - `SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MIN: Final[str] = "heat_protection_forecast_weight_min"`

2. **New module `custom_components/smart_cover_automation/heat_protection_forecast.py`**
   - `@dataclass(frozen=True, slots=True) class DailyTemperatureForecast`:
     - `forecast_date: date`
     - `temp_max: float`
     - `temp_min: float | None`
   - `@dataclass(frozen=True, slots=True) class DailyForecastRecord`:
     - `forecast_date: date`
     - `temp_max: float | None`
     - `temp_min: float | None`
     - `condition: str | None`
   - `@dataclass(frozen=True, slots=True) class DailyForecastBundle`:
     - `entries_by_date: Mapping[date, tuple[DailyForecastRecord, ...]]`
     - `get_base_day(base_date: date) -> DailyForecastRecord | None`: returns the **first** record for `base_date` (preserving `_find_day_forecast_for_date` precedence).
     - `get_future_temperatures(base_date: date, horizon_days: int = HEAT_PROTECTION_FORECAST_HORIZON_DAYS) -> tuple[DailyTemperatureForecast, ...]`: for each `offset` in `1..horizon_days`, returns the **first** record for `base_date + timedelta(days=offset)` whose `temp_max` is a valid finite non-`bool` float (with its finite non-`bool` `temp_min` or `None`).
   - `@dataclass(frozen=True, slots=True) class HeatProtectionTemperatureAssessment`:
     - `today_max: float`
     - `today_min: float | None`
     - `forecast_max: float | None`
     - `forecast_min: float | None`
     - `effective_max: float`
     - `effective_min: float | None`
     - `applied_forecast_weight_max: float` (`0.0..1.0`)
     - `applied_forecast_weight_min: float | None` (`0.0..1.0` when `effective_min is not None`, `None` when `effective_min is None`)
     - `forecast_days_used_max: int` (`0..3`)
     - `forecast_days_used_min: int` (`0..3`)
     - `meets_daily_max_threshold: bool`
     - `meets_daily_min_threshold: bool | None`
     - `temp_hot: bool`
   - Pure functions:
     - `compute_forecast_day_weights(forecast_influence: float) -> tuple[float, float, float, float]`
     - `evaluate_heat_protection_temperature(base_date, today_max, today_min, future_forecasts, forecast_influence, daily_max_threshold, daily_min_threshold) -> HeatProtectionTemperatureAssessment`
   - Validation & numerical safety inside `evaluate_heat_protection_temperature(...)`:
     - Match future entries strictly by `offset = (entry.forecast_date - base_date).days` in `1..HEAT_PROTECTION_FORECAST_HORIZON_DAYS`, ignoring past, Day-0, out-of-horizon, or duplicate offsets (taking the first valid finite entry per offset).
     - Validate `today_max` is a finite non-`bool` number (raise `ValueError` otherwise); normalize non-finite or `bool` `today_min` / future `temp_min` to `None`; skip future entries with non-finite or `bool` `temp_max`.
     - Skip zero-weight terms (`w_d == 0.0` / `forecast_influence <= 0`) when accumulating `effective_max` / `effective_min` so `0.0 * NaN` can never occur.

### Phase 2: Configuration Registry (`config.py`)

- **`custom_components/smart_cover_automation/config.py`**
  - Add `ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE = "heat_protection_forecast_influence"`.
  - Add `_Converters.to_forecast_influence(v: Any) -> int`: rejects `bool` and non-finite floats, converts numeric values to `int` (using `round(float(v))` for float inputs from HA number entities), and raises `ValueError` if outside `[HEAT_PROTECTION_FORECAST_INFLUENCE_MIN, HEAT_PROTECTION_FORECAST_INFLUENCE_MAX]` so `resolve()` falls back safely to the default `0`.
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
  - Tighten `_extract_temperature()` to reject booleans and non-finite numbers:
    ```python
    if isinstance(temp_value, (int, float)) and not isinstance(temp_value, bool) and math.isfinite(temp_value):
        return float(temp_value)
    ```
  - Add `async def get_daily_forecast_bundle(self, entity_id: str, *, log_context: str | None = None) -> DailyForecastBundle`:
    - Looks up `state = self.hass.states.get(entity_id)`; raises `WeatherEntityNotFoundError` if `None`.
    - Calls `forecast_list = await self._get_forecast_list(entity_id, log_context=log_context)` **once**; raises `InvalidSensorReadingError` if `None`.
    - Iterates over **all** dict entries in `forecast_list` (no truncation to `today + 3`), parsing `forecast_date`, `temp_max`, `temp_min`, and `condition` (converting finite temperatures to Celsius via `_convert_forecast_temperature_to_celsius(state, ...)`), and groups them in response order into `entries_by_date: dict[date, tuple[DailyForecastRecord, ...]]`.
    - Never raises due to a missing date or missing `temp_max` on any specific day; base-day validation belongs to each consumer.
  - Keep existing `get_daily_temperature_extrema()` and `get_forecast_snapshot_for_date()` intact for backward compatibility with direct callers and existing unit tests.

### Phase 4: Engine, State Flow, & Logging (`data.py`, `cover_automation.py`, `automation_engine.py`)

1. **`custom_components/smart_cover_automation/data.py`**
   - Add optional diagnostic fields to `CoordinatorData`:
     - `temp_effective_max: float | None = None`
     - `temp_effective_min: float | None = None`
     - `temp_forecast_max: float | None = None`
     - `temp_forecast_min: float | None = None`
     - `heat_protection_forecast_weight_max: float | None = None` (percentage `0.0..100.0`, formatted via `suggested_display_precision=1`)
     - `heat_protection_forecast_weight_min: float | None = None` (percentage `0.0..100.0`, or `None` when `temp_effective_min is None`)

2. **`custom_components/smart_cover_automation/cover_automation.py`**
   - Add matching optional fields (defaulting to `None`) to `SensorData`:
     - `temp_effective_max: float | None = None`
     - `temp_effective_min: float | None = None`
     - `temp_forecast_max: float | None = None`
     - `temp_forecast_min: float | None = None`
     - `heat_protection_forecast_weight_max: float | None = None`
     - `heat_protection_forecast_weight_min: float | None = None`

3. **`custom_components/smart_cover_automation/automation_engine.py`**
   - Extend `WeatherSnapshot` with `future_forecasts: tuple[DailyTemperatureForecast, ...] = ()`.
   - In `_clear_expired_current_day_temperature_extrema(current_day)`: clear `self._weather_snapshot.future_forecasts = ()` when the local date rolls over.
   - In `_gather_sensor_data()`:
     - Call `forecast_bundle = await self._ha_interface.get_daily_forecast_bundle(self.resolved.weather_entity_id)` **once** (catching `InvalidSensorReadingError`, `WeatherEntityNotFoundError`, and unexpected exceptions, setting `forecast_bundle = None` on failure).
     - When `forecast_bundle is not None`:
       - Extract live future days via `future_forecasts = forecast_bundle.get_future_temperatures(current_day)` and store them in `self._weather_snapshot.future_forecasts`.
       - Look up `today_record = forecast_bundle.get_base_day(current_day)`. If `today_record is not None and today_record.temp_max is not None`, update `_set_current_day_temperature_extrema(current_day, today_record.temp_max, today_record.temp_min)` and `_weather_snapshot.temp_max/min`. Otherwise, log/append the existing forecast-unavailable warning while continuing with any latched/cached Day-0 extrema **plus** the freshly extracted `future_forecasts`.
     - When `forecast_bundle is None`:
       - Reuse cached Day-0 extrema (if any) and cached `self._weather_snapshot.future_forecasts` filtered strictly to `current_day + 1 .. current_day + 3`, appending the existing forecast-unavailable warning.
     - When Day-0 `temp_max` is available, call `evaluate_heat_protection_temperature(...)` using Day-0 latched extrema, active `future_forecasts`, `self.resolved.heat_protection_forecast_influence`, and configured thresholds.
     - Apply `weather_hot_external_control` override after computing the assessment so diagnostic temperature and weight fields remain populated.
     - Populate `SensorData` and `CoordinatorData` fields, and include them (including both `heat_protection_forecast_weight_max` and `heat_protection_forecast_weight_min`) in `sensor_states` (`INFO`), `global_settings` (`INFO`), and `DEBUG` temperature logs.
     - Return `(sensor_data, message, forecast_bundle)` (or pass `forecast_bundle` via a cycle-scoped variable in `run()`).
   - In `run()` → `_run_blocked_time_range_pre_close()` → `_build_blocked_time_range_pre_close_sensor_data(forecast_bundle=..., *, forecast_fetch_attempted=False)`:
     - Thread `(forecast_bundle, forecast_fetch_attempted=True)` from `run()` into pre-close so blocked-time entry makes **zero** additional `weather.get_forecasts` calls.
     - If `forecast_bundle is None and not forecast_fetch_attempted` (e.g. direct unit-test call), call `get_daily_forecast_bundle(...)` once.
     - Look up `target_record = forecast_bundle.get_base_day(target_date)`:
       - If `target_record is None`: emit both temperature- and sunshine-unavailable messages.
       - If `target_record` exists: read `temp_max`, `temp_min`, and `weather_condition` independently (preserving `weather_sunny` when `temp_max is None` and emitting only the missing field's message).
       - When `temp_max is not None`: call `evaluate_heat_protection_temperature(...)` anchored at `target_date` with `forecast_bundle.get_future_temperatures(target_date)` and log effective/forecast temperatures and both applied weights at `DEBUG`.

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
   - Add 6 `EntityCategory.DIAGNOSTIC` sensor classes (no `state_class`, `suggested_display_precision=1`):
     - `TempEffectiveMaxSensor` (`temp_effective_max`, `SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-up`)
     - `TempEffectiveMinSensor` (`temp_effective_min`, `SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-down`)
     - `TempForecastMaxSensor` (`temp_forecast_max`, `SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-up`)
     - `TempForecastMinSensor` (`temp_forecast_min`, `SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-down`)
     - `HeatProtectionForecastWeightMaxSensor` (`heat_protection_forecast_weight_max`, unit `"%"`, icon `mdi:scale-balance`)
     - `HeatProtectionForecastWeightMinSensor` (`heat_protection_forecast_weight_min`, unit `"%"`, icon `mdi:scale-balance`)
   - Register all 6 in `async_setup_entry()`.

3. **`custom_components/smart_cover_automation/translations/*.json`** (all 10 locales: `en`, `de`, `es`, `fr`, `it`, `nl`, `pl`, `pt`, `sv`, `zh-CN`)
   - English labels in `en.json`:
     - `entity.number.heat_protection_forecast_influence.name`: `"Heat protection: forecast influence"`
     - `entity.sensor.temp_effective_max.name`: `"Temperature: effective maximum"`
     - `entity.sensor.temp_effective_min.name`: `"Temperature: effective minimum"`
     - `entity.sensor.temp_forecast_max.name`: `"Temperature: forecast maximum (3 days)"`
     - `entity.sensor.temp_forecast_min.name`: `"Temperature: forecast minimum (3 days)"`
     - `entity.sensor.heat_protection_forecast_weight_max.name`: `"Heat protection: applied forecast weight (max)"`
     - `entity.sensor.heat_protection_forecast_weight_min.name`: `"Heat protection: applied forecast weight (min)"`
   - Add localized equivalents in the other 9 translation files so `tests/localization/test_translations.py` reports zero missing-key warnings.

### Phase 6: Tests & Verification

1. **New unit tests: `tests/unit/test_heat_protection_forecast.py`**
   - Weight normalization and ordering:
     - At `p == 0`: exact weights `(1.0, 0.0, 0.0, 0.0)`.
     - For `p in (25, 50, 75, 100)`: `w_0 >= w_1 > w_2 > w_3 > 0`, sum `== pytest.approx(1.0)`, and linear response when all 3 future days are present.
     - Partial-horizon renormalization: with only Day `+1` available, assert `F_applied == pytest.approx(0.20)` at `50%` and `pytest.approx(0.50)` at `100%` (verifying monotonic nonlinear behavior).
   - Algebraic identity:
     - Whenever `forecast_max is not None` (and likewise for `min`), assert `effective == pytest.approx((1 - F_applied) * today + F_applied * forecast)`.
     - When `0` future days are available, assert `forecast_max is None`, `applied_forecast_weight_max == 0.0`, and `effective_max == today_max`.
   - Weather scenarios: isolated hot day suppressed, extreme spike, strong 2-day hot spell (`28, 28, 19, 18 °C` stays hot), narrow 2-day hot spell followed by cold days (`26, 26, 18, 18 °C` → `23.33 °C`, `temp_hot is False` at `100%`), sustained warm spell, hot days + cold nights, mild pre-heatwave day, cold pre-heatwave day.
   - Asymmetric `max`/`min` coverage: all 3 future highs (`66.7%`) with only Day `+1` low (`50.0%`), and Day-0 `temp_min is None` yielding `effective_min is None` and `applied_forecast_weight_min is None`.
   - Numerical & parsing edge cases: `NaN`, `+inf`, `-inf`, and `bool` values in base-day and future-day temperatures (at both `0%` and `> 0%`), plus `DailyForecastBundle` duplicate-date precedence (base day uses first entry; future days use first entry with valid finite `temp_max`), out-of-order, and out-of-horizon dates.

2. **Config unit tests: `tests/unit/test_config.py`**
   - Default `0`, valid range `0..100`, float coercion, rejection/fallback to `0` for out-of-range (`-5`, `105`), `bool`, `NaN`/`inf`, and invalid strings, `runtime_configurable` membership, and `ResolvedConfig` mirror contract passing.

3. **HA interface tests: `tests/ha_interface/test_ha_interface.py`**
   - `get_daily_forecast_bundle`: single service call, full-list parsing (retaining dates beyond `today + 3` for pre-close), Fahrenheit→Celsius conversion across all days, no exception when base date is missing or lacks `temp_max`, duplicate-date preservation for `get_base_day` vs. `get_future_temperatures`, rejection of `NaN`/`±inf`/`bool` temperatures in `_extract_temperature`.
   - Existing `get_daily_temperature_extrema` and `get_forecast_snapshot_for_date` tests continue passing unchanged.

4. **Engine & pre-close tests: `tests/automation_engine/test_automation_engine.py`**
   - Update shared mock fixture for `get_daily_forecast_bundle`.
   - **Single-call verification on blocked-time transition:** Full `AutomationEngine.run()` crossing into a blocked time range with pre-close enabled asserts `weather.get_forecasts` / `get_daily_forecast_bundle` is awaited **exactly once** across the entire update cycle (both when the fetch succeeds and when it fails).
   - **Missing base-day high preserves other valid data:**
     - Daytime: live bundle omitting `today` while providing updated future days refreshes `_weather_snapshot.future_forecasts` and blends them with latched `CurrentDayTemperatureExtrema`.
     - Pre-close: `target_date` record with `condition="sunny"` and `temp_max=None` preserves `weather_sunny is True` and emits only the temperature-unavailable message.
   - Day-0 monotonic latching combined with live future forecast updates, temporary offline reuse of cached future forecasts, and clearing on midnight rollover.
   - External `weather_hot_external_control` precedence while diagnostic temperature and weight sensors remain populated.
   - Pre-close formula parity with daytime evaluation under identical temperature inputs, plus partial-horizon pre-close divergence test (`[26, 26, 18]` → `24.0 °C` hot when `target_date + 3` is unavailable vs. `[26, 26, 18, 18]` → `23.33 °C` not hot when available).

5. **Component & integration tests:**
   - `tests/components/number/test_number_setup.py`: update expected base entity count (`6` → `7`) and assert `HeatProtectionForecastInfluenceNumber`.
   - `tests/components/number/test_number_entities_parameterized.py`: add `heat_protection_forecast_influence` config entry (`NumberMode.SLIDER`, `0..100`, step `5`, `%`, default `0.0`).
   - `tests/components/sensor/test_sensor_setup.py`: update expected sensor count (`9` → `15`) and assert all 6 new diagnostic sensor types.
   - `tests/components/sensor/test_sensors_parameterized.py`: add all 6 data-based diagnostic sensors (`temp_effective_max`, `temp_effective_min`, `temp_forecast_max`, `temp_forecast_min`, `heat_protection_forecast_weight_max`, `heat_protection_forecast_weight_min`).
   - `tests/integration/test_smart_reload.py`, `tests/integration/test_entity_data_flow.py`, `tests/integration/test_runtime_real_ha.py`, `tests/integration/test_multi_instance.py`, `tests/components/switch/test_weather_sunny_override.py`: update weather mocks if needed, verify slider updates trigger refresh without reload, and verify live state propagation to all 6 new diagnostic sensors.
   - `tests/localization/test_translations.py`: confirm all 10 locale files pass without warnings.

6. **Final validation:**
   - Run targeted tests via `python3 -m pytest ...`, full suite via `scripts/test`, and lint/type checks via `scripts/lint`.

## 7. Open Confirmation Point (Optional Before Coding)

- **Symmetric vs. dampen-only:** The plan uses the symmetric blend (suppresses single hot days *and* pre-protects on a warm-ish day right before a severe heatwave). If strictly one-sided dampening is preferred (`effective = min(today, blended)`), it is a two-line adjustment inside `evaluate_heat_protection_temperature()` in Phase 1.
