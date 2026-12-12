import pandas as pd

from scripts.checks.xie_current_sign import measure


def frame(currents, voltages, seconds=None):
    seconds = seconds or list(range(len(currents)))
    result = pd.DataFrame({"totalCurrent": currents, **{f"batCoreVoltage{i}": voltages for i in range(1, 17)}})
    result.index = pd.to_datetime(seconds, unit="s", utc=True)
    return result


def test_sign_uses_rest_to_load_transitions_and_counts_all_raw_currents():
    f = frame([0, 5, 0, -5, 0, 5, -200], [3200, 3210, 3200, 3190, 3200, 3205, 3100])
    result = measure("x", f)
    assert result["classification"] == "charge positive"
    assert (result["positive_agree"], result["negative_agree"]) == (3, 0)
    assert (result["negative_values"], result["current_values"]) == (2, 7)


def test_insufficient_or_mixed_evidence_is_indeterminate():
    assert measure("x", frame([0, 5], [3200, 3210]))["classification"] == "indeterminate"
    result = measure("x", frame([0, 5, 0, 5, 0, 5, 0, 5], [3200, 3210, 3200, 3190, 3200, 3210, 3200, 3190]))
    assert result["classification"] == "indeterminate"


def test_discharge_positive_and_no_same_time_transition():
    result = measure("x", frame([0, 5, 0, -5, 0, 5], [3200, 3190, 3200, 3210, 3200, 3190]))
    assert result["classification"] == "discharge positive"
    result = measure("x", frame([0, 5, 0, 5], [3200, 3210, 3200, 3210], [0, 0, 1, 122]))
    assert result["positive_agree"] == 0


def test_timedelta_filter_is_not_confused_by_millisecond_index():
    f = frame([0, 5], [3200, 3210])
    # d5a14eb preserves the legacy ns-only audit; explicitly construct its ms counterexample.
    f.index = pd.to_datetime([0, 121000], unit="ms", utc=True).as_unit("ms")
    result = measure("x", f)
    assert result["audit_positive"] == 1
    assert result["positive_agree"] == 0
