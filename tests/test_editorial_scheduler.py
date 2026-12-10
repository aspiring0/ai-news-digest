"""T10：editorial 调度 job 注册 + 手动触发端点。"""
from __future__ import annotations

from unittest import mock


def test_scheduler_registers_editorial_job():
    """真的 app.scheduler.start() 会同时注册 fetch_news 和 editorial_tick。"""
    from app import scheduler as sched
    # 用一个全新实例，不碰模块级 scheduler（可能已被 conftest stub 掉或已 start）
    from apscheduler.schedulers.background import BackgroundScheduler
    fresh = BackgroundScheduler(timezone="Asia/Shanghai")
    orig = sched.scheduler
    sched.scheduler = fresh
    try:
        sched.start()
        jobs = {j.id: j for j in fresh.get_jobs()}
        assert "fetch_news" in jobs
        assert "editorial_tick" in jobs
        j = jobs["editorial_tick"]
        trigger = str(j.trigger)
        assert "10" in trigger  # 每 10 分钟
        assert j.func.__name__ == "tick"
    finally:
        sched.scheduler = orig
        if fresh.running:
            fresh.shutdown(wait=False)


def test_manual_tick_endpoint(client, monkeypatch):
    from app.editorial import runner
    m = mock.Mock(return_value={"processed": 3, "skipped_window": 0, "errors": 0, "calls": 15})
    monkeypatch.setattr(runner, "tick", m)
    r = client.post("/api/editorial/tick")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["processed"] == 3 and body["calls"] == 15
    m.assert_called_once()
