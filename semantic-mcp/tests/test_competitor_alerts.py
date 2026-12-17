from datetime import datetime

from revmoment_ontology.competitor_alerts import (
    ALERT_DEFAULT_RATIO, alert_rule, build_alert_summary, evaluate_alerts,
)

ROW = dict(target_date="2026-12-19", compet_id=188, compet_hotel_name="竞对A",
           latest_price=587, previous_price=688,
           latest_capture=datetime(2026, 12, 16, 8, 0), previous_capture=datetime(2026, 12, 15, 8, 0),
           upper_threshold=None, lower_threshold=None)


def test_default_threshold_one_percent_and_four_decimal_ratio():
    alert, = evaluate_alerts([ROW], 35)
    assert alert["comparison_type"] == "lower"
    assert alert["percentage"] == 0.1468
    assert alert["thresholds"]["upper"] == ALERT_DEFAULT_RATIO
    assert alert["thresholds"]["lower"] == ALERT_DEFAULT_RATIO
    assert alert["capture_time"] == "2026-12-16 08:00:00"


def test_configured_thresholds_are_strict_and_single_side_fallback():
    within = dict(ROW, latest_price=688, previous_price=688 * 1.01,
                  upper_threshold=0.01, lower_threshold=0.05)
    assert evaluate_alerts([within], 35) == []
    high = dict(ROW, latest_price=850, previous_price=825, upper_threshold=0.02)
    alert, = evaluate_alerts([high], 35)
    assert alert["comparison_type"] == "high"
    assert alert["percentage"] == 0.0303
    assert alert["thresholds"]["upper"] == 0.02
    assert alert["thresholds"]["lower"] == ALERT_DEFAULT_RATIO
    assert alert["thresholds"]["configured_lower"] is None


def test_missing_previous_or_nonpositive_previous_is_skipped():
    assert evaluate_alerts([dict(ROW, previous_price=None)], 35) == []
    assert evaluate_alerts([dict(ROW, previous_price=0)], 35) == []


def test_summary_counts_and_rule():
    rows = [ROW, dict(ROW, compet_id=189, compet_hotel_name="竞对B",
                      latest_price=850, previous_price=825)]
    alerts = evaluate_alerts(rows, 35)
    summary = build_alert_summary(alerts, 35)
    assert (summary["alert_count"], summary["high_count"], summary["lower_count"]) == (2, 1, 1)
    assert summary["rule"]["source_tables"] == [
        "public.platform_price", "public.hotel_compet_relationship", "public.compet_hotel_basic"]
    assert "严格大于" in alert_rule()["comparison"]
