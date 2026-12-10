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


def test_parse_stat_handles_odd_command_names():
    # comm may hold spaces and ')': the fields must be taken after the LAST ')'
    line = "123 (fuzz (x) y) S 1 77 77 0 -1 4194560 100 0 0 0 250 50 30 20 20 0 1 0 1000 1 2 3 4"
    assert rq.parse_stat(line) == (77, 300, 50)


def test_group_cpu_counts_a_busy_process_and_its_waited_children(tmp_path):
    """A real process group: a parent that burns CPU and waits for a child that burns CPU. group_cpu_s must see both."""
    import os, signal, subprocess, sys, time
    script = tmp_path / "burn.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "def burn(s):\n"
        "    t = time.process_time()\n"
        "    while time.process_time() - t < s: pass\n"
        "if len(sys.argv) > 1:\n"
        "    burn(0.6); sys.exit(0)\n"
        "subprocess.run([sys.executable, __file__, 'child'])\n"
        "burn(0.6)\n"
        "time.sleep(60)\n")
    p = subprocess.Popen([sys.executable, str(script)], start_new_session=True)
    try:
        # The child is finished and waited for and the parent is idle once the group has used 1.2 CPU-s. Poll for that instead of sleeping a fixed
        # time: on the shared host (load 30 to 60) two busy loops can need far more than 3 s of wall time to get 1.2 s of CPU.
        deadline = time.time() + 60
        while rq.group_cpu_s(p.pid) < 1.1 and time.time() < deadline:
            time.sleep(0.5)
        time.sleep(0.5)
        cpu = rq.group_cpu_s(p.pid)
        assert 1.0 <= cpu <= 2.6, cpu                     # about 0.6 + 0.6 plus interpreter start-up
    finally:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()


def test_cpu_budget_is_what_a_job_reserves():
    assert rq.job_cpu_budget_h({"budget_s": 9999, "cpu_s": 3600}) == 1.0
    assert rq.job_cpu_budget_h({"budget_s": 1800}) == 0.5


def test_core_subset_from_environment_never_leaves_the_project_cores(monkeypatch):
    """OSSF_CORES lets a second queue use a core the first no longer needs; a core outside 8-12 is dropped, not used."""
    import importlib
    monkeypatch.setenv("OSSF_CORES", "12,3,7")
    try:
        assert importlib.reload(rq).CORES == [12]
    finally:
        monkeypatch.delenv("OSSF_CORES")
        importlib.reload(rq)
    assert rq.CORES == [8, 9, 10, 11, 12]
