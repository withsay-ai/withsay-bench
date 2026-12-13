import time

from wsbench.ops import load


def test_arrivals_are_seeded():
    one = load.arrivals(50, 2, "s")
    assert one == load.arrivals(50, 2, "s") != load.arrivals(50, 2, "t")
    assert one == sorted(one) and one[-1] < 2 and 60 < len(one) < 140


def test_a_slow_arm_shows_queue_delay_not_a_lower_arrival_rate():
    schedule = load.arrivals(100, 0.2, "s")

    def serve(seconds):
        def run(i):
            time.sleep(seconds)
            return seconds, False

        return run

    fast, slow = (load.drive(schedule, serve(s), workers=1) for s in (0.0, 0.03))
    assert [r["scheduled"] for r in fast] == [r["scheduled"] for r in slow] == schedule
    assert slow[-1]["queue"] > 0.2 > fast[-1]["queue"]


def test_percentiles_and_an_empty_warm_window():
    assert [load.percentile(list(range(1, 101)), p) for p in (50, 95, 99)] == [50, 95, 99]
    found = load.summarise([{"queue": 0.001, "service": 0.002, "error": i == 0, "done": 1.0} for i in range(4)])
    assert found["cold.service.p50"][0] == 2.0 and found["error_rate"] == (0.25, "ratio", "1/4")
    assert found["warm.service.p95"] == (None, "ms", "not measured (n=0)")
