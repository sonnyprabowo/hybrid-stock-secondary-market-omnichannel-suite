"""Pure-stdlib 4-role default-deny RBAC, Firebase App Check, MFA reset, and bounded pagination policy engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MAX_PAGE_SIZE = 100
SUPPORTED_APP_CHECK_PROVIDERS = frozenset({"play_integrity", "app_attest"})
HARDWARE_MFA_TYPES = frozenset({"FIDO2", "WEBAUTHN", "HARDWARE_TOKEN"})

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "trader": frozenset(
        {
            "orders:create",
            "orders:read",
            "fills:read",
            "workspaces:read",
            "workspaces:write",
        }
    ),
    "read-only-auditor": frozenset(
        {
            "orders:read",
            "fills:read",
            "audit:read",
            "worm:read",
        }
    ),
    "risk-platform-operator": frozenset(
        {
            "risk_breaker:read",
            "risk_breaker:reset",
            "observability:read",
            "observability:admin",
            "audit:read",
        }
    ),
    "cicd-workload-identity": frozenset(
        {
            "infra:plan",
            "infra:deploy",
            "observability:read",
        }
    ),
}

ACCOUNT_SCOPED_ACTIONS = frozenset(
    {
        "orders:create",
        "orders:read",
        "fills:read",
        "workspaces:read",
        "workspaces:write",
    }
)


@dataclass(frozen=True)
class AppCheckAttestation:
    """Verified Firebase App Check assertion metadata (never stores raw secret tokens)."""

    provider: str
    token_digest: str
    is_valid: bool


@dataclass(frozen=True)
class PolicyDecision:
    """Deterministic authorization & audit outcome."""

    allowed: bool
    status_code: int
    error_code: str
    reason: str
    audit_actor: str


class RbacAppCheckEngine:
    """Zero-trust policy evaluator enforcing default-deny RBAC, App Check, MFA reset, and pagination caps."""

    def __init__(self, max_page_size: int = MAX_PAGE_SIZE) -> None:
        if max_page_size < 1 or max_page_size > MAX_PAGE_SIZE:
            raise ValueError(f"max_page_size must be in [1, {MAX_PAGE_SIZE}]")
        self.max_page_size = max_page_size

    def verify_app_check(self, app_check: AppCheckAttestation | None) -> PolicyDecision | None:
        """Return a 401 ERR_ATTEST_FAIL decision when Mobile attestation is missing or invalid."""
        if app_check is None:
            return PolicyDecision(
                allowed=False,
                status_code=401,
                error_code="ERR_ATTEST_FAIL",
                reason="Missing Firebase App Check attestation for mobile channel",
                audit_actor="unattested-mobile",
            )
        if (
            app_check.provider not in SUPPORTED_APP_CHECK_PROVIDERS
            or not app_check.token_digest
            or not app_check.is_valid
        ):
            return PolicyDecision(
                allowed=False,
                status_code=401,
                error_code="ERR_ATTEST_FAIL",
                reason="Invalid or tampered Firebase App Check attestation",
                audit_actor="unattested-mobile",
            )
        return None

    def paginate(
        self,
        records: list[dict[str, Any]],
        cursor: str | None = None,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """Return bounded cursor page; raises ValueError when page_size violates [1, max_page_size]."""
        if page_size < 1 or page_size > self.max_page_size:
            raise ValueError(f"ERR_PAGINATION_LIMIT: page_size must be between 1 and {self.max_page_size}")

        start_idx = 0
        if cursor is not None:
            if not cursor.isdigit():
                raise ValueError("ERR_PAGINATION_CURSOR: cursor must be a non-negative integer string")
            start_idx = int(cursor)

        end_idx = min(start_idx + page_size, len(records))
        next_cursor = str(end_idx) if end_idx < len(records) else None
        return {
            "items": records[start_idx:end_idx],
            "next_cursor": next_cursor,
            "page_size": page_size,
        }

    def authorize(
        self,
        *,
        role: str | None,
        actor_id: str,
        actor_account_id: str,
        target_account_id: str,
        action: str,
        channel: str = "WEB",
        app_check: AppCheckAttestation | None = None,
        mfa_verified: bool = False,
        mfa_type: str = "NONE",
        mfa_assertion_digest: str = "",
        page_size: int | None = None,
    ) -> PolicyDecision:
        """Evaluate request under default-deny RBAC, Firebase App Check, hardware MFA, and cursor bounds."""
        if not role or not actor_id:
            return PolicyDecision(
                allowed=False,
                status_code=401,
                error_code="ERR_AUTH_DENIED",
                reason="Unauthenticated actor denied by default",
                audit_actor="anonymous",
            )

        if channel.upper() == "MOBILE":
            attest_failure = self.verify_app_check(app_check)
            if attest_failure is not None:
                return attest_failure

        allowed_actions = ROLE_PERMISSIONS.get(role)
        if allowed_actions is None or action not in allowed_actions:
            return PolicyDecision(
                allowed=False,
                status_code=403,
                error_code="ERR_RBAC_FORBIDDEN",
                reason=f"Role '{role}' is denied action '{action}' by default-deny RBAC",
                audit_actor=actor_id,
            )

        if role == "trader" and action in ACCOUNT_SCOPED_ACTIONS:
            if not actor_account_id or actor_account_id != target_account_id:
                return PolicyDecision(
                    allowed=False,
                    status_code=403,
                    error_code="ERR_RBAC_FORBIDDEN",
                    reason="Trader cannot access cross-account resources",
                    audit_actor=actor_id,
                )

        if action == "risk_breaker:reset":
            if (
                not mfa_verified
                or mfa_type.upper() not in HARDWARE_MFA_TYPES
                or not mfa_assertion_digest
            ):
                return PolicyDecision(
                    allowed=False,
                    status_code=403,
                    error_code="ERR_MFA_REQUIRED",
                    reason="Hardware-backed MFA is mandatory for Risk/Platform Operator breaker reset",
                    audit_actor=actor_id,
                )

        if page_size is not None and (page_size < 1 or page_size > self.max_page_size):
            return PolicyDecision(
                allowed=False,
                status_code=400,
                error_code="ERR_PAGINATION_LIMIT",
                reason=f"Requested page_size {page_size} exceeds cap {self.max_page_size}",
                audit_actor=actor_id,
            )

        return PolicyDecision(
            allowed=True,
            status_code=200,
            error_code="OK",
            reason=f"Authorized role='{role}' action='{action}'",
            audit_actor=actor_id,
        )
