"""HTTP client wrapper connecting the ClaimTwin AI Streamlit UI to FastAPI."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import os
from typing import Any, Optional

import httpx

DEFAULT_API_BASE_URL = os.getenv("CLAIMTWIN_API_BASE_URL", "http://127.0.0.1:8000")
DEFAULT_API_PREFIX = os.getenv("CLAIMTWIN_API_PREFIX", "/api/v1")


@dataclass
class ApiClientError(Exception):
    """Structured error surfaced to the Streamlit UI."""

    status_code: Optional[int]
    message: str
    dependency: Optional[str] = None
    raw_detail: Any = None

    def __str__(self) -> str:
        return self.message


def format_inr(value: Any) -> str:
    """Format Decimal or numeric strings as Indian Rupees without float drift."""
    if value is None or value == "":
        return "—"
    try:
        dec = Decimal(str(value))
        return f"₹{dec:,.2f}"
    except (InvalidOperation, ValueError):
        return str(value)


class ClaimTwinApiClient:
    """Thin synchronous httpx client targeting ClaimTwin FastAPI endpoints."""

    def __init__(
        self,
        base_url: str = DEFAULT_API_BASE_URL,
        api_prefix: str = DEFAULT_API_PREFIX,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        clean_prefix = api_prefix.strip()
        if clean_prefix and not clean_prefix.startswith("/"):
            clean_prefix = f"/{clean_prefix}"
        self.api_prefix = clean_prefix.rstrip("/")
        self.timeout = timeout

    def _url(self, path: str, *, use_prefix: bool = True) -> str:
        clean_path = path if path.startswith("/") else f"/{path}"
        if use_prefix and self.api_prefix:
            return f"{self.base_url}{self.api_prefix}{clean_path}"
        return f"{self.base_url}{clean_path}"

    def _request(
        self,
        method: str,
        path: str,
        *,
        use_prefix: bool = True,
        json_body: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        files: Optional[dict[str, Any]] = None,
    ) -> Any:
        url = self._url(path, use_prefix=use_prefix)
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.request(
                    method=method,
                    url=url,
                    json=json_body,
                    params=params,
                    files=files,
                )
        except httpx.RequestError as exc:
            raise ApiClientError(
                status_code=None,
                message=f"Unable to connect to ClaimTwin API at {self.base_url}: {exc}",
            ) from exc

        if response.is_success:
            return response.json()

        dependency: Optional[str] = None
        detail_msg = f"API request failed ({response.status_code})."
        raw_detail: Any = None
        try:
            payload = response.json()
            raw_detail = payload.get("detail", payload)
            if isinstance(raw_detail, dict):
                detail_msg = str(raw_detail.get("detail") or detail_msg)
                dep = raw_detail.get("dependency")
                dependency = str(dep) if dep else None
            elif isinstance(raw_detail, list):
                parts = [
                    f"{'.'.join(str(loc) for loc in item.get('loc', []))}: {item.get('msg')}"
                    for item in raw_detail
                    if isinstance(item, dict)
                ]
                detail_msg = "; ".join(parts) or str(raw_detail)
            elif raw_detail is not None:
                detail_msg = str(raw_detail)
        except Exception:
            detail_msg = response.text or detail_msg

        raise ApiClientError(
            status_code=response.status_code,
            message=detail_msg,
            dependency=dependency,
            raw_detail=raw_detail,
        )

    def get_health(self) -> dict[str, Any]:
        return self._request("GET", "/health", use_prefix=False)

    def get_dashboard_summary(
        self,
        *,
        status_filter: Optional[str] = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if status_filter:
            params["status"] = status_filter
        return self._request("GET", "/claims", params=params)

    def submit_claim(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/claims", json_body=payload)

    def get_claim_detail(self, claim_id: str) -> dict[str, Any]:
        return self._request("GET", f"/claims/{claim_id}")

    def upload_claim_document(
        self,
        claim_id: str,
        *,
        filename: str,
        content_type: str,
        raw_bytes: bytes,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/claims/{claim_id}/documents",
            files={"file": (filename, raw_bytes, content_type)},
        )

    def extract_claim(
        self,
        claim_id: str,
        *,
        filename: Optional[str] = None,
        content_type: Optional[str] = None,
        raw_bytes: Optional[bytes] = None,
    ) -> dict[str, Any]:
        files = None
        if filename and raw_bytes is not None:
            files = {"file": (filename, raw_bytes, content_type or "application/octet-stream")}
        return self._request("POST", f"/claims/{claim_id}/extract", files=files)

    def evaluate_claim(
        self,
        claim_id: str,
        *,
        policy_version: Optional[str] = None,
    ) -> dict[str, Any]:
        body = {"policy_version": policy_version} if policy_version else None
        return self._request("POST", f"/claims/{claim_id}/evaluate", json_body=body)

    def simulate_claim(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/claims/simulate", json_body=payload)

    def get_employee_expense_state(
        self,
        employee_code: str,
        *,
        policy_version: str = "v1",
        as_of_date: Optional[str] = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"policy_version": policy_version}
        if as_of_date:
            params["as_of_date"] = as_of_date
        return self._request("GET", f"/employees/{employee_code}/expense-state", params=params)

    def get_review_queue(
        self,
        *,
        statuses: Optional[list[str]] = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if statuses:
            params["status"] = statuses
        return self._request("GET", "/review-queue", params=params)

    def submit_human_review(
        self,
        claim_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        return self._request("POST", f"/claims/{claim_id}/review", json_body=payload)
