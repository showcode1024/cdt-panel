"""Aliyun CDT and ECS API adapter with compact, non-bloated logging."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional

LOG = logging.getLogger("cdt_panel.aliyun")

NON_MAINLAND_CN_REGIONS = {"cn-hongkong", "cn-macau", "cn-taiwan"}
MAINLAND_POOL_ALIASES = {"chinese-mainland", "cn-mainland", "mainland"}
OVERSEAS_POOL_ALIASES = {"non-chinese-mainland", "overseas", "international"}

BSS_ENDPOINTS = (
    "business.aliyuncs.com",
    "business.ap-southeast-1.aliyuncs.com",
)


def cdt_traffic_pool(region_id: str) -> str:
    """Classify an Aliyun region ID into 'mainland' (中国内地) or 'overseas' (非中国内地)."""
    rid = (region_id or "").strip().lower()
    if rid in MAINLAND_POOL_ALIASES:
        return "mainland"
    if rid in OVERSEAS_POOL_ALIASES:
        return "overseas"
    if rid.startswith("cn-") and rid not in NON_MAINLAND_CN_REGIONS:
        return "mainland"
    return "overseas"


def cdt_traffic_pool_label(pool_or_region: str) -> str:
    pool = (
        pool_or_region
        if pool_or_region in {"mainland", "overseas"}
        else cdt_traffic_pool(pool_or_region)
    )
    return "中国内地" if pool == "mainland" else "非中国内地"


def _parse_money(value: Any) -> Optional[float]:
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _is_permission_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        kw in msg
        for kw in (
            "nopermission",
            "forbidden",
            "unauthorized",
            "notauthorized",
            "ram.permission",
            "accessdenied",
        )
    )


class AliyunApiError(RuntimeError):
    """Raised when an Aliyun OpenAPI call fails."""


@dataclass
class MonthlyBill:
    billing_cycle: str
    pretax_amount: float = 0.0
    payment_amount: float = 0.0
    outstanding_amount: float = 0.0
    currency: str = "CNY"
    available_balance: Optional[float] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return not self.error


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
        self.last_error: Optional[str] = None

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

    def _call_json(
        self,
        request: Any,
        operation: str,
        *,
        quiet_error: bool = False,
    ) -> Dict[str, Any]:
        client = self._get_client()
        try:
            raw = client.do_action_with_exception(request)
            response = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            err_msg = f"{operation}: {exc}"
            self.last_error = err_msg
            if quiet_error:
                LOG.debug("[%s] %s failed: %s", self.label, operation, exc)
            else:
                LOG.error("[%s] %s failed: %s", self.label, operation, exc)
            raise AliyunApiError(err_msg) from exc

        self.last_error = None

        # Only log minimal request id at DEBUG level — fixes the old multi-GB log bloat bug!
        LOG.debug(
            "[%s] %s ok (RequestId=%s)",
            self.label,
            operation,
            response.get("RequestId", "-"),
        )
        return response

    @property
    def traffic_pool(self) -> str:
        return cdt_traffic_pool(self.region_id)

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

        target_pool = self.traffic_pool
        matched_bytes = 0.0
        for item in details:
            if not isinstance(item, dict):
                continue
            item_region = (item.get("BusinessRegionId") or "").strip()
            if item_region and cdt_traffic_pool(item_region) != target_pool:
                continue
            matched_bytes += float(item.get("Traffic", 0) or 0)
        return matched_bytes / (1024 ** 3)

    def _call_bss(
        self,
        action: str,
        *,
        params: Optional[Dict[str, str]] = None,
        endpoints: tuple[str, ...] = BSS_ENDPOINTS,
    ) -> tuple[Dict[str, Any], str]:
        from aliyunsdkcore.request import CommonRequest

        last_exc: Optional[Exception] = None
        for idx, domain in enumerate(endpoints):
            request = CommonRequest()
            request.set_domain(domain)
            request.set_version("2017-12-14")
            request.set_action_name(action)
            request.set_method("POST")
            request.set_accept_format("json")
            for k, v in (params or {}).items():
                request.add_query_param(k, v)
            try:
                resp = self._call_json(request, f"{action}({domain})", quiet_error=True)
                if resp.get("Success") is False:
                    code = str(resp.get("Code") or "")
                    msg = str(resp.get("Message") or code or "API 返回失败")
                    err = AliyunApiError(f"{action}({domain}): {code} {msg}".strip())
                    if _is_permission_error(err):
                        raise err
                    last_exc = err
                    if idx + 1 < len(endpoints):
                        continue
                    raise err
                return resp, domain
            except AliyunApiError as exc:
                if _is_permission_error(exc):
                    raise
                last_exc = exc
                if idx + 1 < len(endpoints):
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def get_monthly_bill(self, billing_cycle: Optional[str] = None) -> MonthlyBill:
        """Query current month bill overview (and best-effort account balance) via Aliyun BSS OpenAPI."""
        cycle = (billing_cycle or datetime.now().astimezone().strftime("%Y-%m")).strip()
        try:
            overview_resp, active_domain = self._call_bss(
                "QueryBillOverview",
                params={"BillingCycle": cycle},
            )
        except AliyunApiError as exc:
            if _is_permission_error(exc):
                LOG.warning("[%s] 查询当月账单缺少 RAM 权限 (AliyunBSSReadOnlyAccess)", self.label)
                return MonthlyBill(billing_cycle=cycle, error="未授权账单权限")
            LOG.warning("[%s] 查询当月账单失败: %s", self.label, exc)
            return MonthlyBill(billing_cycle=cycle, error="查询失败")
        except Exception as exc:
            LOG.warning("[%s] 查询当月账单异常: %s", self.label, exc)
            return MonthlyBill(billing_cycle=cycle, error="查询失败")

        data = overview_resp.get("Data") or {}
        items_obj = data.get("Items")
        items = items_obj.get("Item", []) if isinstance(items_obj, dict) else []
        if not isinstance(items, list):
            items = []

        pretax = 0.0
        payment = 0.0
        outstanding = 0.0
        currency = "CNY"
        currency_found = False
        for item in items:
            if not isinstance(item, dict):
                continue
            pretax += _parse_money(item.get("PretaxAmount")) or 0.0
            payment += _parse_money(item.get("PaymentAmount")) or 0.0
            outstanding += _parse_money(item.get("OutstandingAmount")) or 0.0
            if not currency_found and item.get("Currency"):
                currency = str(item["Currency"]).strip()
                currency_found = True

        available_balance: Optional[float] = None
        try:
            bal_resp, _ = self._call_bss("QueryAccountBalance", endpoints=(active_domain,))
            bal_data = bal_resp.get("Data") or {}
            available_balance = _parse_money(bal_data.get("AvailableAmount"))
            if not currency_found and bal_data.get("Currency"):
                currency = str(bal_data["Currency"]).strip()
        except Exception:
            # Balance query is optional; user may only have granted QueryBillOverview.
            pass

        return MonthlyBill(
            billing_cycle=str(data.get("BillingCycle") or cycle),
            pretax_amount=round(pretax, 2),
            payment_amount=round(payment, 2),
            outstanding_amount=round(outstanding, 2),
            currency=currency or "CNY",
            available_balance=round(available_balance, 2) if available_balance is not None else None,
        )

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
        self.last_error = None
        if current.running or current.status == "Starting":
            return True
        if current.status != "Stopped":
            msg = f"当前状态 {current.status}，暂不发送启动请求"
            self.last_error = msg
            LOG.warning("[%s] %s", self.label, msg)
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
        self.last_error = None
        if current.stopped_saving or current.status == "Stopping":
            return True
        if current.status == "Stopped":
            msg = f"实例已停止但 StoppedMode={current.stopped_mode}（非 StopCharging），请检查控制台节省停机配置"
            self.last_error = msg
            LOG.error(
                "[%s] 实例已停止但 StoppedMode=%s（非 StopCharging），请检查控制台节省停机配置",
                self.label,
                current.stopped_mode,
            )
            return False
        if current.status != "Running":
            msg = f"当前状态 {current.status}，暂不发送节省停机请求"
            self.last_error = msg
            LOG.warning("[%s] %s", self.label, msg)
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
