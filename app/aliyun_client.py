"""Aliyun CDT and ECS API adapter with compact, non-bloated logging."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

LOG = logging.getLogger("cdt_panel.aliyun")


class AliyunApiError(RuntimeError):
    """Raised when an Aliyun OpenAPI call fails."""


@dataclass
class InstanceState:
    status: Optional[str] = None
    stopped_mode: Optional[str] = None
    public_ip: Optional[str] = None
    spot_strategy: Optional[str] = None
    error: Optional[str] = None

    @property
    def running(self) -> bool:
        return self.status == "Running"

    @property
    def stopped_saving(self) -> bool:
        return self.status == "Stopped" and self.stopped_mode == "StopCharging"

    @property
    def stopped_non_saving(self) -> bool:
        return self.status == "Stopped" and self.stopped_mode != "StopCharging"


def _first_ip(*candidates: Any) -> Optional[str]:
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
        if isinstance(candidate, list) and candidate:
            value = candidate[0]
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


class AliyunAccountClient:
    """Wraps Aliyun ACS calls for one account without dumping raw JSON payloads at INFO."""

    def __init__(
        self,
        *,
        label: str,
        access_key_id: str,
        access_key_secret: str,
        region_id: str,
        instance_id: str,
    ) -> None:
        self.label = label
        self.access_key_id = access_key_id
        self.access_key_secret = access_key_secret
        self.region_id = region_id
        self.instance_id = instance_id
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                from aliyunsdkcore.client import AcsClient
            except ImportError as exc:
                raise AliyunApiError(
                    "缺少阿里云 SDK，请安装 aliyun-python-sdk-core 和 aliyun-python-sdk-ecs"
                ) from exc
            self._client = AcsClient(
                self.access_key_id,
                self.access_key_secret,
                self.region_id,
                timeout=20,
            )
        return self._client

    def _call_json(self, request: Any, operation: str) -> Dict[str, Any]:
        client = self._get_client()
        try:
            raw = client.do_action_with_exception(request)
            response = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            LOG.error("[%s] %s failed: %s", self.label, operation, exc)
            raise AliyunApiError(f"{operation}: {exc}") from exc

        # Only log minimal request id at DEBUG level — fixes the old multi-GB log bloat bug!
        LOG.debug(
            "[%s] %s ok (RequestId=%s)",
            self.label,
            operation,
            response.get("RequestId", "-"),
        )
        return response

    def get_cdt_traffic_gb(self) -> float:
        from aliyunsdkcore.request import CommonRequest

        request = CommonRequest()
        request.set_domain("cdt.aliyuncs.com")
        request.set_version("2021-08-13")
        request.set_action_name("ListCdtInternetTraffic")
        request.set_method("POST")
        request.set_accept_format("json")

        response = self._call_json(request, "ListCdtInternetTraffic")
        details = response.get("TrafficDetails", [])
        if not isinstance(details, list):
            raise AliyunApiError(f"{self.label} 返回的 TrafficDetails 格式异常")
        total_bytes = sum(float(item.get("Traffic", 0) or 0) for item in details)
        return total_bytes / (1024 ** 3)

    def describe_instance(self) -> InstanceState:
        from aliyunsdkecs.request.v20140526 import DescribeInstancesRequest

        request = DescribeInstancesRequest.DescribeInstancesRequest()
        request.set_InstanceIds(json.dumps([self.instance_id]))
        request.set_accept_format("json")
        try:
            response = self._call_json(request, "DescribeInstances")
        except AliyunApiError as exc:
            return InstanceState(error=str(exc))

        instances = response.get("Instances", {}).get("Instance", [])
        if not instances:
            return InstanceState(error=f"未找到实例 {self.instance_id}")
        inst = instances[0]
        eip = inst.get("EipAddress", {}) or {}
        pub = inst.get("PublicIpAddress", {}) or {}
        public_ip = _first_ip(eip.get("IpAddress"), pub.get("IpAddress"))
        return InstanceState(
            status=inst.get("Status"),
            stopped_mode=inst.get("StoppedMode"),
            public_ip=public_ip,
            spot_strategy=inst.get("SpotStrategy"),
        )

    def start_instance(self, current: InstanceState) -> bool:
        if current.running or current.status == "Starting":
            return True
        if current.status != "Stopped":
            LOG.warning("[%s] 当前状态 %s，暂不发送启动请求", self.label, current.status)
            return False

        from aliyunsdkecs.request.v20140526 import StartInstancesRequest

        request = StartInstancesRequest.StartInstancesRequest()
        request.set_InstanceIds([self.instance_id])
        request.set_accept_format("json")
        try:
            self._call_json(request, "StartInstances")
            LOG.info("[%s] 已下发启动请求 (%s)", self.label, self.instance_id)
            return True
        except AliyunApiError:
            return False

    def stop_instance_saving(self, current: InstanceState) -> bool:
        if current.stopped_saving or current.status == "Stopping":
            return True
        if current.status == "Stopped":
            LOG.error(
                "[%s] 实例已停止但 StoppedMode=%s（非 StopCharging），请检查控制台节省停机配置",
                self.label,
                current.stopped_mode,
            )
            return False
        if current.status != "Running":
            LOG.warning("[%s] 当前状态 %s，暂不发送节省停机请求", self.label, current.status)
            return False

        from aliyunsdkecs.request.v20140526 import StopInstancesRequest

        request = StopInstancesRequest.StopInstancesRequest()
        request.set_InstanceIds([self.instance_id])
        request.set_ForceStop(False)
        request.set_StoppedMode("StopCharging")
        request.set_accept_format("json")
        try:
            self._call_json(request, "StopInstances(StopCharging)")
            LOG.info("[%s] 已下发节省停机请求 (%s)", self.label, self.instance_id)
            return True
        except AliyunApiError:
            return False
