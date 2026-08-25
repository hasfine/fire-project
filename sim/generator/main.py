"""数据发生器主引擎：读取设备清单与剧本配置，向 ThingsBoard 灌入遥测/心跳/告警。

运行模式：
1. backfill —— 启动时一次性回填 90 天历史（告警按 history_occurrences，遥测按小时粒度）；
2. live —— 进入实时循环，按剧本持续产生数据。
"""
from __future__ import annotations

import json
import math
import os
import random
import time
from datetime import datetime, timedelta
from pathlib import Path

import paho.mqtt.client as mqtt
import requests
import yaml

SIM_DIR = Path(__file__).resolve().parent
INVENTORY_FILE = SIM_DIR.parent / "seed" / "inventory.yaml"
SCENARIOS_FILE = SIM_DIR / "scenarios.yaml"
TOKENS_FILE = Path(os.environ.get("SIM_RUNTIME", str(SIM_DIR.parent / ".runtime"))) / "tokens.json"

TB_HOST = os.environ.get("TB_HOST", "localhost")
TB_MQTT_PORT = int(os.environ.get("TB_MQTT_PORT", "1883"))
TB_URL = os.environ.get("TB_URL", "http://localhost:8080")
TB_USERNAME = os.environ.get("TB_USERNAME", "tenant@thingsboard.org")
TB_PASSWORD = os.environ.get("TB_PASSWORD", "tenant")

BACKFILL_DAYS = 90
BACKFILL_TELEMETRY_STEP_S = 3600


def load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


class TbRestClient:
    """ThingsBoard REST 客户端：本发生器只用它创建/清除告警（告警由规则引擎或 REST 产生，MQTT 通道不产生告警）。"""

    def __init__(self, base_url: str, username: str, password: str):
        self.base_url = base_url.rstrip("/")
        resp = requests.post(
            f"{self.base_url}/api/auth/login",
            json={"username": username, "password": password},
            timeout=10,
        )
        resp.raise_for_status()
        self.token = resp.json()["token"]

    def _headers(self) -> dict:
        return {"X-Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    def create_alarm(self, device_id: str, alarm_type: str, start_ts_ms: int, verdict: str) -> str:
        """创建一条告警，verdict 写入 additionalInfo 供视图映射为"误报/已处理"等状态。"""
        payload = {
            "originator": {"entityType": "DEVICE", "id": device_id},
            "type": alarm_type,
            "severity": "MAJOR",
            "startTs": start_ts_ms,
            "additionalInfo": {"verdict": verdict, "source": "simulator"},
        }
        resp = requests.post(f"{self.base_url}/api/alarm", json=payload, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json()["id"]["id"]

    def clear_alarm(self, alarm_id: str) -> None:
        requests.post(f"{self.base_url}/api/alarm/{alarm_id}/clear", headers=self._headers(), timeout=10).raise_for_status()

    def ack_alarm(self, alarm_id: str) -> None:
        requests.post(f"{self.base_url}/api/alarm/{alarm_id}/ack", headers=self._headers(), timeout=10).raise_for_status()


class MqttDevice:
    """单设备 MQTT 通道：TB 的设备遥测主题是 v1/devices/me/telemetry，认证用设备令牌做用户名。"""

    def __init__(self, name: str, token: str):
        self.name = name
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{name}")
        self.client.username_pw_set(token)
        self.client.connect(TB_HOST, TB_MQTT_PORT, keepalive=60)
        self.client.loop_start()

    def publish_telemetry(self, values: dict, ts_ms: int | None = None) -> None:
        payload = {"ts": ts_ms, "values": values} if ts_ms else values
        self.client.publish("v1/devices/me/telemetry", json.dumps(payload), qos=1)


class ScenarioEngine:
    """剧本引擎：把 scenarios.yaml 的声明式配置变成时序行为。"""

    def __init__(self):
        self.inventory = load_yaml(INVENTORY_FILE)
        self.scenarios = load_yaml(SCENARIOS_FILE)
        self.rng = random.Random(20260811)
        tokens = json.loads(TOKENS_FILE.read_text(encoding="utf-8"))
        self.rest = TbRestClient(TB_URL, TB_USERNAME, TB_PASSWORD)
        self.devices: dict[str, MqttDevice] = {}
        self.device_uuid: dict[str, str] = {}
        for dev in self.inventory["devices"]:
            name = dev["name"]
            self.devices[name] = MqttDevice(name, tokens[name]["token"])
            self.device_uuid[name] = tokens[name]["device_id"]
        self.offline = set(self.scenarios.get("offline_devices", []))
        self._last_report: dict[tuple[str, str], float] = {}
        self._last_heartbeat: dict[str, float] = {}
        self._fired: set[tuple[str, str]] = set()

    def _metric_value(self, spec: dict, t: float) -> float:
        """正弦基线 + 均匀抖动：value = base + amplitude·sin(2πt/period) + U(-jitter, jitter)"""
        wave = spec["base"] + spec["amplitude"] * math.sin(2 * math.pi * t / spec["period_s"])
        return round(wave + self.rng.uniform(-spec["jitter"], spec["jitter"]), 2)

    def _dirty_drop(self) -> bool:
        """按 dirty.drop_rate 故意丢点（数据要脏原则）。"""
        return self.rng.random() < self.scenarios["dirty"]["drop_rate"]

    def report_metrics(self, now: float, ts_ms: int | None = None) -> None:
        """对所有在线设备按各自剖面上报到期的遥测；ts_ms 非空时为回填模式。"""
        for dev in self.inventory["devices"]:
            name, profile_name = dev["name"], dev["profile"]
            if name in self.offline:
                continue
            profile = self.scenarios["metric_profiles"][profile_name]
            interval = profile["interval_s"]
            if not interval:
                continue
            key = (name, profile_name)
            if ts_ms is None and now - self._last_report.get(key, 0) < interval:
                continue
            if ts_ms is None and self._dirty_drop():
                self._last_report[key] = now
                continue
            values = {k: self._metric_value(spec, now) for k, spec in profile["keys"].items()}
            if values:
                self.devices[name].publish_telemetry(values, ts_ms=ts_ms)
            self._last_report[key] = now

    def report_heartbeats(self, now: float) -> None:
        """心跳是设备在线判定的唯一依据（视图取 heartbeat 最新时间）。"""
        interval = self.scenarios["heartbeat_interval_s"]
        for dev in self.inventory["devices"]:
            name = dev["name"]
            if name in self.offline:
                continue
            if now - self._last_heartbeat.get(name, 0) >= interval:
                self.devices[name].publish_telemetry({"heartbeat": int(now)})
                self._last_heartbeat[name] = now

    def _schedule_due(self, schedule: dict, moment: datetime) -> bool:
        """判断剧本到点没有；每分钟最多触发一次（用 _fired 去重）。"""
        hh, mm = map(int, schedule["at"].split(":"))
        if moment.hour != hh or moment.minute != mm:
            return False
        if schedule["kind"] == "daily":
            slot = moment.strftime("%Y-%m-%d %H:%M")
        else:
            slot = f"{moment.strftime('%Y-%W')}-{schedule['weekday']} {moment.strftime('%H:%M')}"
            if moment.isoweekday() != schedule["weekday"]:
                return False
        key = (json.dumps(schedule, sort_keys=True), slot)
        if key in self._fired:
            return False
        self._fired.add(key)
        return True

    def fire_due_alarms(self, moment: datetime) -> None:
        """触发到点的告警剧本，并按 clear_after_min 安排清除。"""
        for alarm in self.scenarios.get("alarms", []):
            if self._schedule_due(alarm["schedule"], moment):
                ts_ms = int(moment.timestamp() * 1000)
                alarm_id = self.rest.create_alarm(
                    self.device_uuid[alarm["device"]], alarm["alarm_type"], ts_ms, alarm["verdict"]
                )
                clear_at = moment + timedelta(minutes=alarm["clear_after_min"])
                pending.append((clear_at, alarm_id))

    def backfill(self, days: int = BACKFILL_DAYS) -> None:
        """回填历史：告警按 history_occurrences 等距分布，遥测按小时粒度（控制 ts_kv 体量在十万行级）。"""
        now = datetime.now()
        for alarm in self.scenarios.get("alarms", []):
            occurrences = alarm.get("history_occurrences", 0)
            if not occurrences:
                continue
            hh, mm = map(int, alarm["schedule"]["at"].split(":"))
            for i in range(1, occurrences + 1):
                day = now - timedelta(days=int(i * 30 / occurrences))
                moment = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
                self.rest.create_alarm(
                    self.device_uuid[alarm["device"]],
                    alarm["alarm_type"],
                    int(moment.timestamp() * 1000),
                    alarm["verdict"],
                )
        step = BACKFILL_TELEMETRY_STEP_S
        start = time.time() - days * 86400
        t = start
        while t < time.time():
            self.report_metrics(t, ts_ms=int(t * 1000))
            t += step
        print(f"[sim] backfill done: {days}d alarms + hourly telemetry", flush=True)

    def run_live(self) -> None:
        """实时循环：1s 一个 tick，按到期情况上报遥测/心跳/告警。"""
        print("[sim] entering live loop", flush=True)
        while True:
            now = time.time()
            self.report_heartbeats(now)
            self.report_metrics(now)
            self.fire_due_alarms(datetime.now())
            while pending and pending[0][0] <= datetime.now():
                _, alarm_id = pending.pop(0)
                self.rest.ack_alarm(alarm_id)
                self.rest.clear_alarm(alarm_id)
            time.sleep(1)


pending: list[tuple[datetime, str]] = []


def main() -> None:
    engine = ScenarioEngine()
    if int(os.environ.get("SIM_BACKFILL", "1")):
        engine.backfill()
    engine.run_live()


if __name__ == "__main__":
    main()
