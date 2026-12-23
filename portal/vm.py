from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

import httpx


class VMController(Protocol):
    def get_status(self) -> str: ...

    def start(self) -> str: ...


class GCEVMController:
    def __init__(self, project: str, zone: str, instance: str) -> None:
        self._project = project.strip()
        self._zone = zone.strip()
        self._instance = instance.strip()
        self._client = None

    @property
    def configured(self) -> bool:
        return bool(self._project and self._zone and self._instance)

    def _get_client(self):
        if self._client is None:
            from google.cloud import compute_v1

            self._client = compute_v1.InstancesClient()
        return self._client

    def get_status(self) -> str:
        if not self.configured:
            return "UNCONFIGURED"
        client = self._get_client()
        inst = client.get(project=self._project, zone=self._zone, instance=self._instance)
        return str(inst.status or "UNKNOWN")

    def start(self) -> str:
        if not self.configured:
            raise RuntimeError("VM settings (VM_PROJECT, VM_ZONE, VM_INSTANCE) are not configured.")
        client = self._get_client()
        inst = client.get(project=self._project, zone=self._zone, instance=self._instance)
        status = str(inst.status or "UNKNOWN")
        if status not in {"RUNNING", "PROVISIONING", "STAGING"}:
            client.start(project=self._project, zone=self._zone, instance=self._instance)
            return "STAGING"
        return status


def _probe_one(url: str, timeout_sec: float) -> bool:
    try:
        resp = httpx.get(
            url,
            timeout=timeout_sec,
            follow_redirects=False,
            headers={"User-Agent": "wake-hub-health-probe/1.0"},
        )
        return 200 <= resp.status_code < 300
    except httpx.HTTPError:
        return False


def probe_health_urls(urls: dict[str, str], timeout_sec: float = 2.0) -> dict[str, bool]:
    if not urls:
        return {}
    max_workers = min(8, len(urls))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {key: pool.submit(_probe_one, url, timeout_sec) for key, url in urls.items()}
        return {key: fut.result() for key, fut in futures.items()}
