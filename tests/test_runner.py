"""Accounting rules of the runner: hard cap, core set, ratio check, parsing of the time line."""
import run_queue as rq


def test_cap_refuses_when_budget_would_exceed():
    assert rq.can_start(total_h=30.0, reserved_h=2.0, budget_s=3600, cap_h=38.0)
    assert not rq.can_start(total_h=37.5, reserved_h=0.0, budget_s=3600, cap_h=38.0)
    # jobs that are running but not yet in the ledger must count (5 jobs x 1 h reserved)
    assert not rq.can_start(total_h=34.0, reserved_h=5.0, budget_s=60, cap_h=38.0)


def test_only_project_cores():
    assert rq.CORES == [8, 9, 10, 11, 12]
    harn = {"fuzz_nsf": {"max_len": 65536, "dict": "dict/nsf.dict", "seeds": ["seeds/nsf"]}}
    cmd, art, corpus = rq.build_cmd({"name": "j", "harness": "fuzz_nsf", "budget_s": 10, "rep": 2}, 9, harn)
    assert cmd[:3] == ["taskset", "-c", "9"]
    assert "-fork=1" in cmd and "-seed=2" in cmd and "-rss_limit_mb=2048" in cmd and "-max_len=65536" in cmd
    assert art.endswith("private/crashes/j/")          # crash artifacts only under private/


def test_ratio_check():
    assert rq.ratio_ok(user_s=55.0, sys_s=3.0, wall_s=60.0)[0]
    assert not rq.ratio_ok(user_s=20.0, sys_s=1.0, wall_s=60.0)[0]      # core shared with another process
    assert not rq.ratio_ok(user_s=70.0, sys_s=10.0, wall_s=60.0)[0]     # more CPU than wall on one core: wrong accounting


def test_parse_time_and_execs():
    text = "#3202: cov: 1234 ft: 3042 corp: 239 exec/s: 208 time: 20s job: 4\nINFO: exiting\nTIME 22.06 19.14 0.66\n"
    assert rq.parse_time_line(text) == (22.06, 19.14, 0.66)
    assert rq.parse_execs(text) == 3202
    assert rq.parse_time_line("no time here") is None
