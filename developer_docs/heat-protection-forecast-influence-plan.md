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
| `HEAT_PROTECTION_TEMPERATURE_TOLERANCE` | `1e-9` | Absolute `°C` tolerance for inclusive `>=` threshold comparisons to absorb IEEE-754 rounding noise |

### 3.2 Day Weights & Effective Temperatures

Let $p = \text{heat\_protection\_forecast\_influence} / 100.0 \in [0.0, 1.0]$, $F_{\max} = \frac{2}{3}$, and $(r_1, r_2, r_3) = (3.0, 2.0, 1.0)$ with $R = \sum_{k=1}^{3} r_k = 6.0$.

For a temperature series (highs or lows) with Day-0 value $T_0$ and available future day offsets $D_F \subseteq \{1, 2, 3\}$:

- If $D_F = \emptyset$: $T_{\text{forecast}} = \text{None}$, $F_{\text{applied}} = 0$, and $T_{\text{eff}} = T_0$.
- If $D_F \neq \emptyset$:
  1. Compute the recency-weighted future forecast average (computed even when $p = 0$ so users can preview the 3-day forecast before raising the slider):
     $$r_{\text{avail}} = \sum_{d \in D_F} r_d, \qquad T_{\text{forecast}} = \frac{\sum_{d \in D_F} r_d \cdot T_d}{r_{\text{avail}}}$$
  2. Compute the applied forecast share from today's weight $w_0(p) = 1 - F_{\max} \cdot p$ and the available future weight $W_F(p) = F_{\max} \cdot p \cdot \frac{r_{\text{avail}}}{R}$:
     $$F_{\text{applied}} = \begin{cases} 0 & \text{if } p = 0 \\ \dfrac{W_F(p)}{w_0(p) + W_F(p)} & \text{if } p > 0 \end{cases}$$
  3. Compute the effective temperature directly from those same two diagnostic values:
     $$T_{\text{eff}} = \begin{cases} T_0 & \text{if } F_{\text{applied}} = 0 \\ T_0 + F_{\text{applied}} \cdot (T_{\text{forecast}} - T_0) & \text{if } F_{\text{applied}} > 0 \end{cases}$$

This is algebraically identical to the normalized 4-day weighted average $\sum_{d \in \{0\} \cup D_F} \tilde{w}_d T_d$ for every available-day subset and slider value, while avoiding any separate normalized-weight array or derived config property.

### 3.3 Weight Table (All 3 Future Days Available)

| Slider (`p`) | Today (`w_0`) | Day `+1` | Day `+2` | Day `+3` | Total forecast (`F_applied`) |
|---:|---:|---:|---:|---:|---:|
| `0%` | `100.0%` | `0.0%` | `0.0%` | `0.0%` | `0.0%` |
| `25%` | `83.3%` | `8.3%` | `5.6%` | `2.8%` | `16.7%` |
| `50%` | `66.7%` | `16.7%` | `11.1%` | `5.6%` | `33.3%` |
| `75%` | `50.0%` | `25.0%` | `16.7%` | `8.3%` | `50.0%` |
| `100%` | `33.3%` | `33.3%` | `22.2%` | `11.1%` | `66.7%` |

### 3.4 Threshold Decision Rule

Compute `(forecast_max, applied_forecast_weight_max, effective_max)` from Day `0..+3` highs and `(forecast_min, applied_forecast_weight_min, effective_min)` from Day `0..+3` lows (requiring Day `0` low to be non-`None` for `effective_min` and `applied_forecast_weight_min`) using the same series-blending helper, since `templow` coverage can differ from `temperature` coverage. Compare each effective temperature against its configured threshold using one uniform inclusive helper with `HEAT_PROTECTION_TEMPERATURE_TOLERANCE` (`1e-9 °C`) at all slider settings so 1-ULP IEEE-754 rounding noise on exact boundaries cannot flip an inclusive `>=` decision:

```python
def _meets_temperature_threshold(effective: float, threshold: float) -> bool:
    return effective >= threshold or math.isclose(
        effective,
        threshold,
        rel_tol=0.0,
        abs_tol=HEAT_PROTECTION_TEMPERATURE_TOLERANCE,
    )

meets_daily_max_threshold = _meets_temperature_threshold(effective_max, daily_max_temperature_threshold)
meets_daily_min_threshold = (
    _meets_temperature_threshold(effective_min, daily_min_temperature_threshold)
    if effective_min is not None
    else None
)
temp_hot = meets_daily_max_threshold and (meets_daily_min_threshold is not False)
```

### 3.5 Guaranteed Properties

- **Exact compatibility at `0%`:** At $p = 0$, $F_{\text{applied}} = 0$ and $T_{\text{eff}} = T_0$ (future days are not blended).
- **Rounding-safe boundary decisions:** Applying `HEAT_PROTECTION_TEMPERATURE_TOLERANCE` (`1e-9 °C`) uniformly at all settings ensures exact constant-temperature and rational boundary cases (e.g. `[24.0, 24.0]` at `5%`, `[24.1, 24.1, 24.1, 24.1]` at `80%`, `[25.0, 22.0]` at `75%`, `[18.4, 40.8]` at `60%`) evaluate `>= threshold` reliably without affecting genuinely below-threshold values (e.g. `23.99 °C`).
- **Slider response:**
  - **Linear in $p$ when all 3 future days are available** ($w_0(p) + W_F(p) = 1$, so $F_{\text{applied}} = \frac{2}{3} p$ and each `+5%` step produces an equal `°C` shift across `0%..100%`).
  - **Strictly monotonic (nonlinear under renormalization) when 1 or 2 future days are available** — for example, with only Day `+1` available, $F_{\text{applied}}(p) = \frac{p}{3 - p}$, yielding `20.0%` at a `50%` slider and `50.0%` at `100%`.
  - **Constant ($T_{\text{eff}} = T_0$)** when 0 future days are available.
- **Weight ordering:** At $p = 0$, today carries `100%` weight and all future days carry `0%`. For every $p \in (0, 1]$, implied day weights satisfy $w_0 \ge w_1 > w_2 > w_3 > 0$ (and normalized weights preserve non-increasing recency order across available offsets). Today is never outweighed by tomorrow.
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
   - `AutomationEngine.run()` fetches a single parsed `DailyForecastBundle` (retaining **all** dated entries returned by the provider, not truncated to `today + 3`) inside `_gather_sensor_data()` and passes `forecast_bundle: DailyForecastBundle | None` explicitly into `_run_blocked_time_range_pre_close(cover_states, result, forecast_bundle)` → `_build_blocked_time_range_pre_close_sensor_data(forecast_bundle)`.
   - On a blocked-time transition, both today's window (`current_day .. current_day + 3`) and pre-close's window (`target_date .. target_date + 3`) are extracted from that single response. Pre-close never issues a `weather.get_forecasts` call of its own; if `forecast_bundle is None`, it treats the forecast as unavailable without retrying (while still computing `sun_samples` so `FORCED_*` modes keep working).
2. **Decoupled, quiet parsing vs. consumer validation (preserve cache on wholly malformed responses, accept valid partials):**
   - `get_daily_forecast_bundle()` raises `WeatherEntityNotFoundError` (entity missing) or `InvalidSensorReadingError` (service call failed, response invalid, forecast list empty, **or** parsing yields zero dated records — e.g. `[{}]` / invalid datetimes — so a wholly malformed response is treated as a failed fetch rather than overwriting the same-day cache).
   - Valid partial forecasts (at least one dated record, even if a specific date or its `temp_max`/`temp_min`/`condition` is absent) never raise during parsing and are parsed quietly (`warn_if_missing=False`, `DEBUG` at most) so optional omissions on future/unused days do not flood logs.
   - **Daytime (`_gather_sensor_data`):** Always extracts live future days (`current_day + 1 .. current_day + 3`) via `forecast_bundle.get_future_temperatures(current_day)` and refreshes `_weather_snapshot.future_forecasts` (with `future_forecasts_date = current_day`), even if `current_day` is missing or lacks `temp_max` in the payload. Exception: if the payload has no usable `temp_max` for any day in `current_day .. current_day + 3` (e.g. only past days), the same-day cached `future_forecasts` are kept. If `current_day` lacks a valid `temp_max`, today's latched `CurrentDayTemperatureExtrema` (or cached snapshot) is still blended with the freshly parsed future days, while emitting the existing unavailable warning. Warn once when `current_day` has `temp_max` but lacks `temp_min` (`"Continuing with daily max only."`). Cached `_weather_snapshot.future_forecasts` are only reused in that case and when the fetch fails (`forecast_bundle is None`).
   - **Pre-close (`_build_blocked_time_range_pre_close_sensor_data`):** When `forecast_bundle is None`, emits both temperature- and sunshine-unavailable messages without retrying. When `forecast_bundle` is present, reads `temp_max`, `temp_min`, and `condition` independently from `target_date`'s record and emits warnings only for missing fields on `target_date`. When `target_date` exists with a valid `condition` (e.g. `"sunny"`) and `temp_max is None`, `weather_sunny` is preserved and only the temperature-unavailable message is emitted (preserving existing behavior).
3. **Validate once at boundaries, then trust the result:**
   - **Restore boundary:** Keep `AutomationStateStore.async_load_current_day_temperature_extrema()`'s existing structural check (matching `test_automation_state_store.py`) with a `not isinstance(..., bool)` guard so booleans are never coerced to `1.0`/`0.0` before restore sees them. Validate finite non-`bool` floats **once** in `AutomationEngine.restore_current_day_temperature_extrema()` before `float(...)` coercion — discarding the record when `temp_max` is invalid and treating an invalid `temp_min` as `None` (preserving a valid `temp_max`). Once restored, `_set_current_day_temperature_extrema()` can trust that stored extrema are finite without duplicating validation.
   - **Live parser boundary:** Validate live temperatures once in `_extract_temperature()` (`is_finite_number()`), and select eligible future offsets `1..3` once in `DailyForecastBundle.get_future_temperatures()`. Downstream consumers (`evaluate_heat_protection_temperature()` and same-day cache reuse) trust those validated results without re-validating or re-filtering.
   - Day `0` continues to pass through `_set_current_day_temperature_extrema()` (`max` of highs, `min` of lows) and persists in `AutomationStateStore`; Days `+1..+3` are **never** monotonically latched so weather changes take effect immediately.
4. **Independently date-stamped future cache & midnight rollover:**
   - Store both `future_forecasts: tuple[DailyTemperatureForecast, ...] = ()` and `future_forecasts_date: date | None = None` in `WeatherSnapshot`.
   - Update `future_forecasts_date = current_day` whenever live future forecasts are stored from `forecast_bundle.get_future_temperatures(current_day)`.
   - On rollover, clear `future_forecasts` and `future_forecasts_date` whenever `future_forecasts_date is not None and future_forecasts_date != current_day` — **independently of** `self._current_day_temperature_extrema` (never behind an early `if self._current_day_temperature_extrema is None: return` guard).
   - When `weather.get_forecasts` fails (`forecast_bundle is None`), reuse `self._weather_snapshot.future_forecasts` directly whenever `self._weather_snapshot.future_forecasts_date == current_day` (no redundant date re-filtering needed because the cached tuple was already selected for `current_day`).
5. **Duplicate dates and partial horizons:**
   - `DailyForecastBundle` stores all parsed entries per date in response order (`entries_by_date: dict[date, tuple[DailyForecastRecord, ...]]`):
     - **Base day (`get_base_day(base_date)`):** Returns the **first** entry matching `base_date` (even if its `temp_max` is `None`/malformed), preserving exact compatibility with `_find_day_forecast_for_date` and `0%` mode.
     - **Future days (`get_future_temperatures(base_date, horizon_days)`):** For each offset `1..horizon_days`, returns the **first** entry matching `base_date + offset` that has a valid `temp_max` (already validated as finite non-`bool` by `_extract_temperature()`), with its `temp_min` (or `None`).
   - Providers returning fewer than 3 future days omit only the missing offset(s) and renormalize via $F_{\text{applied}}$. If 0 future days are available, `temp_forecast_max = None`, `temp_forecast_min = None`, `heat_protection_forecast_weight_max = 0.0`, `heat_protection_forecast_weight_min = 0.0` (if `today_min is not None` else `None`), and `temp_eff = temp_today`.
6. **Missing `templow` (`temp_min`) handling:**
   - If a future day has `temp_max` but `temp_min is None`, include that day in `effective_max` and omit it from `effective_min` (renormalizing `min` via $F_{\text{applied}}$ over days that have a low). `applied_forecast_weight_max` and `applied_forecast_weight_min` are tracked and exposed separately because their values can differ (e.g. `66.7%` vs. `50.0%` at `100%` slider when only tomorrow includes `templow`).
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
   - Add **only** `heat_protection_forecast_influence: int` to `ResolvedConfig` (no extra dataclass fields or derived weight properties are needed).
10. **No dead compatibility wrappers in `HomeAssistantInterface`:**
    - Once `AutomationEngine` switches to `get_daily_forecast_bundle()`, `get_daily_temperature_extrema()` and `get_forecast_snapshot_for_date()` have zero production callers in the repository. Remove both superseded methods and migrate their relevant unit tests to `get_daily_forecast_bundle()` (leaving unrelated pre-existing helpers such as `get_max_temperature()` / `get_min_temperature()` untouched).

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
     - `HEAT_PROTECTION_TEMPERATURE_TOLERANCE: Final[float] = 1e-9`
   - Add entity keys:
     - `NUMBER_KEY_HEAT_PROTECTION_FORECAST_INFLUENCE: Final[str] = "heat_protection_forecast_influence"`
     - `SENSOR_KEY_TEMP_EFFECTIVE_MAX: Final[str] = "temp_effective_max"`
     - `SENSOR_KEY_TEMP_EFFECTIVE_MIN: Final[str] = "temp_effective_min"`
     - `SENSOR_KEY_TEMP_FORECAST_MAX: Final[str] = "temp_forecast_max"`
     - `SENSOR_KEY_TEMP_FORECAST_MIN: Final[str] = "temp_forecast_min"`
     - `SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MAX: Final[str] = "heat_protection_forecast_weight_max"`
     - `SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MIN: Final[str] = "heat_protection_forecast_weight_min"`

2. **New module `custom_components/smart_cover_automation/heat_protection_forecast.py`**
   - Shared helper `is_finite_number(value: Any) -> bool` returning `isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)` (used at the parser, restore, and config-converter boundaries).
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
     - `get_future_temperatures(base_date: date, horizon_days: int = HEAT_PROTECTION_FORECAST_HORIZON_DAYS) -> tuple[DailyTemperatureForecast, ...]`: selects eligible offsets `1..horizon_days` **once**, returning for each offset the **first** record whose `temp_max` is not `None` (with its `temp_min` or `None`).
   - `@dataclass(frozen=True, slots=True) class HeatProtectionTemperatureAssessment`:
     - `today_max: float`
     - `today_min: float | None`
     - `forecast_max: float | None`
     - `forecast_min: float | None`
     - `effective_max: float`
     - `effective_min: float | None`
     - `applied_forecast_weight_max: float` (`0.0..1.0`)
     - `applied_forecast_weight_min: float | None` (`0.0..1.0` when `effective_min is not None`, `None` when `effective_min is None`)
     - `meets_daily_max_threshold: bool`
     - `meets_daily_min_threshold: bool | None`
     - `temp_hot: bool`
   - Pure functions:
     - `_blend_temperature_series(today_temp: float, future_by_offset: Mapping[int, float], forecast_influence: float) -> tuple[float | None, float, float]` returning `(forecast_avg, applied_share, effective)` via `effective = today + applied_share * (forecast_avg - today)` (short-circuiting `effective = today` when `applied_share == 0.0`).
     - `_meets_temperature_threshold(effective: float, threshold: float) -> bool` using `HEAT_PROTECTION_TEMPERATURE_TOLERANCE`.
     - `evaluate_heat_protection_temperature(base_date, today_max, today_min, future_forecasts, forecast_influence, daily_max_threshold, daily_min_threshold) -> HeatProtectionTemperatureAssessment`: indexes `future_forecasts` by `offset = (entry.forecast_date - base_date).days` in `1..HEAT_PROTECTION_FORECAST_HORIZON_DAYS` (first entry per offset), runs `_blend_temperature_series()` for highs and (when `today_min is not None`) for lows (still computing `forecast_min` for diagnostics when future lows exist), and applies `_meets_temperature_threshold()`.

### Phase 2: Configuration Registry (`config.py`)

- **`custom_components/smart_cover_automation/config.py`**
  - Add `ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE = "heat_protection_forecast_influence"`.
  - Add `_Converters.to_forecast_influence(v: Any) -> int`: validates via `is_finite_number(v)` (rejecting `bool` and `NaN`/`±inf`), raises `ValueError` if outside `[HEAT_PROTECTION_FORECAST_INFLUENCE_MIN, HEAT_PROTECTION_FORECAST_INFLUENCE_MAX]` so `resolve()` falls back safely to the default `0`, and then rounds the value to an `int`.
  - Register in `CONF_SPECS`:
    ```python
    ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE: _ConfSpec(
        default=DEFAULT_HEAT_PROTECTION_FORECAST_INFLUENCE,
        converter=_Converters.to_forecast_influence,
        runtime_configurable=True,
    ),
    ```
  - Add `heat_protection_forecast_influence: int` to `ResolvedConfig` (maintaining 1:1 parity with `ConfKeys`; no derived weight property needed).
  - Verify `get_runtime_configurable_keys()` and `is_runtime_configurable_key()` automatically include `"heat_protection_forecast_influence"` via `spec.runtime_configurable=True`.

### Phase 3: Weather Forecast Retrieval (`ha_interface.py`)

- **`custom_components/smart_cover_automation/ha_interface.py`**
  - Tighten `_extract_temperature()` to reject booleans and non-finite numbers via `is_finite_number(temp_value)` (the single validation boundary for live forecast temperatures).
  - Add `warn_if_missing: bool = True` to `_extract_temperature()`, `_extract_max_temperature()`, `_extract_min_temperature()`, and `_extract_forecast_condition()` (default `True` preserves warning behavior for untouched legacy helpers such as `get_max_temperature()`; `False` logs missing fields at `DEBUG` only).
  - Add `async def get_daily_forecast_bundle(self, entity_id: str, *, log_context: str | None = None) -> DailyForecastBundle`:
    - Looks up `state = self.hass.states.get(entity_id)`; raises `WeatherEntityNotFoundError` if `None`.
    - Calls `forecast_list = await self._get_forecast_list(entity_id, log_context=log_context)` **once**; raises `InvalidSensorReadingError` if `None`.
    - Iterates over **all** dict entries in `forecast_list` (no truncation to `today + 3`), parsing `forecast_date` (the Home Assistant local date of the timestamp; date-only, naive, and midnight-UTC values keep their literal date), `temp_max`, `temp_min`, and `condition` with `warn_if_missing=False` (converting finite temperatures to Celsius via `_convert_forecast_temperature_to_celsius(state, ...)`), and groups them in response order into `entries_by_date: dict[date, tuple[DailyForecastRecord, ...]]`.
    - If `not entries_by_date` (no entry produced a parseable date — wholly malformed payload), logs a warning and raises `InvalidSensorReadingError(entity_id, "Forecast unavailable")` so callers preserve same-day cached data.
    - Never raises due to a missing specific date or missing `temp_max` when at least one valid dated record exists; base-day validation and warnings belong to each consumer.
  - Remove the two superseded methods `get_daily_temperature_extrema()` and `get_forecast_snapshot_for_date()` (zero production callers once `AutomationEngine` switches to `get_daily_forecast_bundle()`), leaving unrelated pre-existing helpers untouched.

### Phase 4: Persistence, Engine, State Flow, & Logging (`automation_state_store.py`, `data.py`, `cover_automation.py`, `automation_engine.py`)

1. **`custom_components/smart_cover_automation/automation_state_store.py`**
   - In `async_load_current_day_temperature_extrema()`: keep the existing structural validation (preserving all existing `test_automation_state_store.py` contracts) and add `not isinstance(..., bool)` on `raw_temp_max` / `raw_temp_min` so boolean values are not silently coerced to `1.0`/`0.0` before `restore_current_day_temperature_extrema()` validates them.

2. **`custom_components/smart_cover_automation/data.py`**
   - Add optional diagnostic fields to `CoordinatorData`:
     - `temp_effective_max: float | None = None`
     - `temp_effective_min: float | None = None`
     - `temp_forecast_max: float | None = None`
     - `temp_forecast_min: float | None = None`
     - `heat_protection_forecast_weight_max: float | None = None` (percentage `0.0..100.0`, formatted via `suggested_display_precision=1`)
     - `heat_protection_forecast_weight_min: float | None = None` (percentage `0.0..100.0`, or `None` when `temp_effective_min is None`)

3. **`custom_components/smart_cover_automation/cover_automation.py`**
   - Add a single optional field to `SensorData` instead of mirroring six fields:
     - `temperature_assessment: HeatProtectionTemperatureAssessment | None = None`

4. **`custom_components/smart_cover_automation/automation_engine.py`**
   - Extend `WeatherSnapshot` with:
     - `future_forecasts: tuple[DailyTemperatureForecast, ...] = ()`
     - `future_forecasts_date: date | None = None`
   - In `restore_current_day_temperature_extrema(payload)`: validate `raw_temp_max` and `raw_temp_min` **once** via `is_finite_number()` before `float(...)` coercion (discard record if `temp_max` is invalid; normalize invalid `temp_min` to `None` while preserving a valid `temp_max`). `_set_current_day_temperature_extrema()` then trusts that stored extrema are finite.
   - In `_clear_expired_current_day_temperature_extrema(current_day)` (or a companion rollover check called alongside it):
     - Clear `self._weather_snapshot.future_forecasts = ()` and `self._weather_snapshot.future_forecasts_date = None` whenever `self._weather_snapshot.future_forecasts_date is not None and self._weather_snapshot.future_forecasts_date != current_day` — **before/independently of** any `if self._current_day_temperature_extrema is None: return` early exit.
   - In `_gather_sensor_data()`:
     - Call `forecast_bundle = await self._ha_interface.get_daily_forecast_bundle(self.resolved.weather_entity_id)` **once** (catching `InvalidSensorReadingError`, `WeatherEntityNotFoundError`, and unexpected exceptions, setting `forecast_bundle = None` on failure).
     - When `forecast_bundle is not None`:
       - Extract live future days once via `future_forecasts = forecast_bundle.get_future_temperatures(current_day)` and, if `future_forecasts` is non-empty or `current_day` has a valid `temp_max`, store both `self._weather_snapshot.future_forecasts = future_forecasts` and `self._weather_snapshot.future_forecasts_date = current_day`.
       - Look up `today_record = forecast_bundle.get_base_day(current_day)`.
         - If `today_record is not None and today_record.temp_max is not None`:
           - If `today_record.temp_min is None`: log one `WARNING` (`"Could not extract forecast minimum temperature ... Continuing with daily max only."`).
           - Update `_set_current_day_temperature_extrema(current_day, today_record.temp_max, today_record.temp_min)` and `_weather_snapshot.temp_max/min`.
         - Otherwise: log `WARNING` for missing today's high, append the existing forecast-unavailable message, and continue with any latched/cached Day-0 extrema **plus** the freshly extracted `future_forecasts`.
     - When `forecast_bundle is None`:
       - Reuse cached Day-0 extrema (if any), reuse `self._weather_snapshot.future_forecasts` directly whenever `self._weather_snapshot.future_forecasts_date == current_day` (no redundant date re-filtering), and append the existing forecast-unavailable warning.
     - When Day-0 `temp_max` is available, compute `temperature_assessment = evaluate_heat_protection_temperature(...)` using Day-0 latched extrema, active `future_forecasts`, `self.resolved.heat_protection_forecast_influence`, and configured thresholds.
     - Apply `weather_hot_external_control` override to `temp_hot` after computing `temperature_assessment` so diagnostic fields remain populated.
     - Attach `temperature_assessment` to `SensorData`, and in `run()` unpack its fields onto `CoordinatorData` (`temp_effective_max`, `temp_effective_min`, `temp_forecast_max`, `temp_forecast_min`, `heat_protection_forecast_weight_max = assessment.applied_forecast_weight_max * 100.0`, `heat_protection_forecast_weight_min = assessment.applied_forecast_weight_min * 100.0 if assessment.applied_forecast_weight_min is not None else None`), logging them in `sensor_states` (`INFO`), `global_settings` (`INFO`), and `DEBUG` temperature logs.
     - Return `(sensor_data, message, forecast_bundle)`.
   - In `run()` → `_run_blocked_time_range_pre_close(cover_states, result, forecast_bundle)` → `_build_blocked_time_range_pre_close_sensor_data(forecast_bundle)`:
     - Require callers to pass `forecast_bundle: DailyForecastBundle | None` explicitly; pre-close **never** calls `weather.get_forecasts` / `get_daily_forecast_bundle()`.
     - Compute `sun_samples = self._ha_interface.get_sun_samples_from_sunrise_until(target_datetime)` first (so `FORCED_SUNNY_WINDOWS` / `FORCED_ALL_WINDOWS` continue to operate even when the forecast is unavailable).
     - Explicit `None` branch (`if forecast_bundle is None:`): append both `"Forecast temperature unavailable for the next blocked-time exit"` and `"Forecast sunshine state unavailable for the next blocked-time exit"`, leave `temp_max = temp_min = temp_hot = weather_condition = weather_sunny = None`, log `DEBUG` state, and return `(SensorData(..., pre_closing=True), message)` without retrying.
     - Present-bundle branch (`if forecast_bundle is not None:`): look up `target_record = forecast_bundle.get_base_day(target_date)`:
       - If `target_record is None`: emit both temperature- and sunshine-unavailable messages.
       - If `target_record` exists: read `temp_max`, `temp_min`, and `weather_condition` independently, emit consumer-level `WARNING` logs for any missing `target_date` field, preserve `weather_sunny` when `temp_max is None`, and append only the missing field's unavailable message.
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
     - Reuse the inherited `IntegrationNumber.async_set_native_value()` (no custom override); `config.py` normalizes stored numeric values to `int` on resolution (matching `SunAzimuthToleranceNumber`).
   - Register in `async_setup_entry()` right after `DailyMinTemperatureThresholdNumber`.

2. **`custom_components/smart_cover_automation/sensor.py`**
   - Define one frozen descriptor dataclass + one shared sensor class instead of 6 boilerplate subclasses:
     - `@dataclass(frozen=True, kw_only=True) class HeatProtectionForecastSensorDescription(SensorEntityDescription)` with `value_fn: Callable[[CoordinatorData], float | None]`.
     - `HEAT_PROTECTION_FORECAST_SENSOR_DESCRIPTIONS: tuple[HeatProtectionForecastSensorDescription, ...]` defining all 6 `EntityCategory.DIAGNOSTIC` sensors (no `state_class`, `suggested_display_precision=1`):
       - `temp_effective_max` (`SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-up`, `value_fn=lambda d: d.temp_effective_max`)
       - `temp_effective_min` (`SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-down`, `value_fn=lambda d: d.temp_effective_min`)
       - `temp_forecast_max` (`SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-up`, `value_fn=lambda d: d.temp_forecast_max`)
       - `temp_forecast_min` (`SensorDeviceClass.TEMPERATURE`, `UnitOfTemperature.CELSIUS`, icon `mdi:thermometer-chevron-down`, `value_fn=lambda d: d.temp_forecast_min`)
       - `heat_protection_forecast_weight_max` (unit `"%"`, icon `mdi:scale-balance`, `value_fn=lambda d: d.heat_protection_forecast_weight_max`)
       - `heat_protection_forecast_weight_min` (unit `"%"`, icon `mdi:scale-balance`, `value_fn=lambda d: d.heat_protection_forecast_weight_min`)
     - `class HeatProtectionForecastSensor(IntegrationSensor)` reading `self.entity_description.value_fn(self.coordinator.data)` when `self.coordinator.data` is present.
   - Register `[HeatProtectionForecastSensor(coordinator, desc) for desc in HEAT_PROTECTION_FORECAST_SENSOR_DESCRIPTIONS]` in `async_setup_entry()` (entity IDs, unique IDs, units, and translations remain identical).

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
   - Applied forecast share & monotonicity:
     - Full 3-day horizon: `0%` → `0.0`, `25%` → `1/6`, `50%` → `1/3`, `75%` → `1/2`, `100%` → `2/3` (linear response).
     - Partial-horizon renormalization: with only Day `+1` available, assert `applied_forecast_weight_max == pytest.approx(0.20)` at `50%` and `pytest.approx(0.50)` at `100%` (monotonic nonlinear behavior).
   - Representative threshold boundary & rounding decisions (asserting `temp_hot` and `meets_daily_*_threshold` directly, not just `pytest.approx` on temperatures):
     - `[24.0, 24.0]` at `5%` with only tomorrow available → `meets_daily_max_threshold is True`, `temp_hot is True`.
     - `[24.1, 24.1, 24.1, 24.1]` at `80%` against `24.1 °C` threshold → `meets_daily_max_threshold is True`, `temp_hot is True`.
     - Non-constant exact boundaries (`[25.0, 22.0]` at `75%`, `[26.0, 26.0, 18.0]` at `100%`, `[18.4, 40.8]` at `60%`) → `meets_daily_max_threshold is True`, `temp_hot is True`.
     - Just-below-threshold negative control (`23.99 °C` vs. `24.0 °C`) → `meets_daily_max_threshold is False`, `temp_hot is False`.
   - Algebraic identity & missing-day behavior:
     - Highs: whenever `forecast_max is not None`, assert `effective_max == pytest.approx((1 - applied_forecast_weight_max) * today_max + applied_forecast_weight_max * forecast_max)`. When `0` future highs exist, assert `forecast_max is None`, `applied_forecast_weight_max == 0.0`, and `effective_max == today_max`.
     - Lows: guard the identity on **`today_min is not None and forecast_min is not None`** (asserting `effective_min == pytest.approx((1 - applied_forecast_weight_min) * today_min + applied_forecast_weight_min * forecast_min)`). When `today_min is None` and future lows exist, assert `forecast_min is not None`, `effective_min is None`, `applied_forecast_weight_min is None`, `meets_daily_min_threshold is None`, and `temp_hot == meets_daily_max_threshold`.
   - Weather scenarios: isolated hot day suppressed, extreme spike, strong 2-day hot spell (`28, 28, 19, 18 °C` stays hot), narrow 2-day hot spell followed by cold days (`26, 26, 18, 18 °C` → `23.33 °C`, `temp_hot is False` at `100%`), sustained warm spell, hot days + cold nights, mild pre-heatwave day, cold pre-heatwave day.
   - Asymmetric `max`/`min` coverage: all 3 future highs (`66.7%`) with only Day `+1` low (`50.0%`).
   - `DailyForecastBundle` selection: duplicate-date precedence (base day uses first entry; future days use first entry with valid `temp_max`), out-of-order, and out-of-horizon dates.

2. **Config & state-store unit tests: `tests/unit/test_config.py`, `tests/unit/test_automation_state_store.py`**
   - `test_config.py`: default `0`, valid range `0..100`, float coercion (`round(float(v))`), rejection/fallback to `0` for out-of-range (`-5`, `105`), `bool`, `NaN`/`inf`, and invalid strings, `runtime_configurable` membership, and `ResolvedConfig` mirror contract passing.
   - `test_automation_state_store.py`: confirm existing tests pass and add boolean rejection (`temp_max: True` / `temp_min: False` → `None`) so booleans are not coerced to `1.0`/`0.0`.

3. **HA interface tests: `tests/ha_interface/test_ha_interface.py`**
   - Migrate relevant tests from the removed `get_daily_temperature_extrema` and `get_forecast_snapshot_for_date` to `get_daily_forecast_bundle`.
   - Verify `get_daily_forecast_bundle`: single service call, full-list parsing (retaining dates beyond `today + 3` for pre-close), Fahrenheit→Celsius conversion across all days, **raises `InvalidSensorReadingError` when `entries_by_date` is empty** (wholly malformed payload such as `[{}]` or unparseable datetimes), accepts valid partial forecasts (missing base date or missing `temp_max`), **no warnings logged** when future/extra days omit optional `templow` or `condition`, duplicate-date preservation for `get_base_day` vs. `get_future_temperatures`, and rejection of `NaN`/`±inf`/`bool` temperatures in `_extract_temperature`.

4. **Engine & pre-close tests: `tests/automation_engine/test_automation_engine.py`**
   - Update shared mock fixture for `get_daily_forecast_bundle`, and update the 6 direct `_build_blocked_time_range_pre_close_sensor_data` tests to pass a `DailyForecastBundle` or `None` explicitly.
   - **Pre-close tested at the right level:**
     - *Full `AutomationEngine.run()` blocked-time-transition tests:* Assert `weather.get_forecasts` / `get_daily_forecast_bundle` is awaited **exactly once** across the entire update cycle (both on success and on failure) and assert expected cover behavior (`AUTO` does not close covers on failed fetch; `FORCED_*` still pre-closes eligible covers using `sun_samples`) — without log-capture plumbing.
     - *Direct `_build_blocked_time_range_pre_close_sensor_data(None)` builder test:* Assert `SensorData` weather fields are `None` (`sun_samples` populated) and assert the exact temperature/sunshine unavailability `message` strings.
   - **Wholly malformed live response preserves cache:** Live response raising `InvalidSensorReadingError` (e.g. zero dated records) preserves same-day cached `future_forecasts` and Day-0 extrema, while a valid partial forecast still updates normally.
   - **Corrupted restored extrema recovery:** `restore_current_day_temperature_extrema()` discards `NaN`/`+inf`/`bool` `temp_max` and normalizes `NaN`/`-inf`/`bool` `temp_min` to `None`, then a valid same-day forecast recovers cleanly and evaluates `temp_hot` without raising.
   - **Missing base-day high preserves other valid data:**
     - Daytime: live bundle omitting `today` while providing updated future days refreshes `_weather_snapshot.future_forecasts` (stamped with `current_day`) and blends them with latched `CurrentDayTemperatureExtrema`.
     - Pre-close: `target_date` record with `condition="sunny"` and `temp_max=None` preserves `weather_sunny is True` and emits only the temperature-unavailable message.
   - **Date-stamped future cache rollover without Day-0 latch:** Day `1` live response omits Day-0 high (`_current_day_temperature_extrema` stays `None`) while populating `{Day 2, Day 3, Day 4}` → advance date to Day `2` → Day `2` fetch fails → assert yesterday's cached `{Day 3, Day 4}` are cleared and NOT reused.
   - Day-0 monotonic latching combined with live future forecast updates, same-day offline reuse of cached future forecasts, and clearing on midnight rollover.
   - External `weather_hot_external_control` precedence while diagnostic temperature and weight sensors remain populated.
   - Pre-close formula parity with daytime evaluation under identical temperature inputs, plus partial-horizon pre-close divergence test (`[26, 26, 18]` → `24.0 °C` hot when `target_date + 3` is unavailable vs. `[26, 26, 18, 18]` → `23.33 °C` not hot when available).

5. **Component & integration tests:**
   - `tests/components/number/test_number_setup.py`: update expected base entity count (`6` → `7`) and assert `HeatProtectionForecastInfluenceNumber`.
   - `tests/components/number/test_number_entities_parameterized.py`: add `heat_protection_forecast_influence` config entry (`NumberMode.SLIDER`, `0..100`, step `5`, `%`, default `0.0`), and update the sample-value helper (`step == 1` → `step >= 1`) so integer-stepped settings (`step == 5`) aren't tested with `28.5`.
   - `tests/components/sensor/test_sensor_setup.py`: update expected sensor count (`9` → `15`) and assert `HeatProtectionForecastSensor` instances covering all 6 descriptor keys.
   - `tests/components/sensor/test_sensors_parameterized.py`: parameterize over all 6 `HEAT_PROTECTION_FORECAST_SENSOR_DESCRIPTIONS` (`temp_effective_max`, `temp_effective_min`, `temp_forecast_max`, `temp_forecast_min`, `heat_protection_forecast_weight_max`, `heat_protection_forecast_weight_min`).
   - `tests/integration/test_smart_reload.py`, `tests/integration/test_entity_data_flow.py`, `tests/integration/test_runtime_real_ha.py`, `tests/integration/test_multi_instance.py`, `tests/components/switch/test_weather_sunny_override.py`: update weather mocks to `get_daily_forecast_bundle`, verify slider updates trigger refresh without reload, and verify live state propagation to all 6 new diagnostic sensors.
   - `tests/localization/test_translations.py`: confirm all 10 locale files pass without warnings.

6. **Final validation:**
   - Run targeted tests via `python3 -m pytest ...`, full suite via `scripts/test`, and lint/type checks via `scripts/lint`.

## 7. Open Confirmation Point (Optional Before Coding)

- **Symmetric vs. dampen-only:** The plan uses the symmetric blend (suppresses single hot days *and* pre-protects on a warm-ish day right before a severe heatwave). If strictly one-sided dampening is preferred (`effective = min(today, blended)`), it is a two-line adjustment inside `evaluate_heat_protection_temperature()` in Phase 1.
