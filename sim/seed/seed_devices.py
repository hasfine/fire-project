"""设备建档 seed：按 inventory.yaml 在 ThingsBoard 批量创建设备，并把令牌写入 tokens.json 供发生器使用。

幂等：按设备名先查后建，重跑不会产生重复设备。
用法：conda run -n Agent python sim/seed/seed_devices.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import requests
import yaml

SIM_DIR = Path(__file__).resolve().parents[1]
INVENTORY_FILE = SIM_DIR / "seed" / "inventory.yaml"
RUNTIME_DIR = Path(os.environ.get("SIM_RUNTIME", str(SIM_DIR / ".runtime")))
TOKENS_FILE = RUNTIME_DIR / "tokens.json"

TB_URL = os.environ.get("TB_URL", "http://localhost:8080").rstrip("/")
TB_USERNAME = os.environ.get("TB_USERNAME", "tenant@thingsboard.org")
TB_PASSWORD = os.environ.get("TB_PASSWORD", "tenant")


class TbAdmin:
    """TB 租户级 REST 封装：只覆盖 seed 需要的设备与凭据接口。"""

    def __init__(self) -> None:
        resp = requests.post(
            f"{TB_URL}/api/auth/login",
            json={"username": TB_USERNAME, "password": TB_PASSWORD},
            timeout=10,
        )
        resp.raise_for_status()
        self.headers = {"X-Authorization": f"Bearer {resp.json()['token']}"}

    def find_device_by_name(self, name: str) -> dict | None:
        resp = requests.get(
            f"{TB_URL}/api/tenant/devices",
            params={"deviceName": name},
            headers=self.headers,
            timeout=10,
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json() or None

    def create_device(self, dev: dict, unit: dict) -> dict:
        """创建设备并把中文业务属性写进 additionalInfo（视图 JOIN 时直接从 additional_info 取）。"""
        payload = {
            "name": dev["name"],
            "label": dev["label"],
            "type": "default",
            "additionalInfo": {
                "unit_id": unit["unit_id"],
                "unit_name": unit["unit_name"],
                "building": dev["building"],
                "floor": dev["floor"],
                "location": dev["location"],
                "profile": dev["profile"],
            },
        }
        resp = requests.post(f"{TB_URL}/api/device", json=payload, headers=self.headers, timeout=10)
        resp.raise_for_status()
        return resp.json()

    def get_credentials_token(self, device_id: str) -> str:
        resp = requests.get(
            f"{TB_URL}/api/device/{device_id}/credentials", headers=self.headers, timeout=10
        )
        resp.raise_for_status()
        return resp.json()["credentialsId"]


def main() -> None:
    inventory = yaml.safe_load(INVENTORY_FILE.read_text(encoding="utf-8"))
    unit = inventory["unit"]
    tb = TbAdmin()

    tokens: dict[str, dict] = {}
    if TOKENS_FILE.exists():
        tokens = json.loads(TOKENS_FILE.read_text(encoding="utf-8"))

    created = reused = 0
    for dev in inventory["devices"]:
        existing = tb.find_device_by_name(dev["name"])
        if existing:
            device_id = existing["id"]["id"]
            reused += 1
        else:
            device_id = tb.create_device(dev, unit)["id"]["id"]
            created += 1
        tokens[dev["name"]] = {
            "device_id": device_id,
            "token": tb.get_credentials_token(device_id),
        }

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    TOKENS_FILE.write_text(json.dumps(tokens, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[seed] devices: created={created} reused={reused} tokens -> {TOKENS_FILE}")


if __name__ == "__main__":
    main()
