"""Structured, SIEM-exportable audit-event subsystem (log-only).

Emits one JSON line per security-relevant action (auth, admin-config /
access-control change, credential access) on the ``nortpole.audit`` logger tree.
Field names and the action taxonomy are shaped toward OCSF so the stream maps
onto OCSF event classes (Authentication / Account Change / User Access
Management / Group Management / API Activity) and drops into any SIEM. The
customer schema and export guide is
``documentation/admins/auditing/audit_logs.mdx``; update it when the schema or
the ``AuditAction`` taxonomy changes. ``AuditAction`` values are append-only.

Invariants (from the ``credential_audit`` seed): never raise into the caller
(emission sits on hot paths), never log a secret, always tenant-tag, and dedup
hot event classes via Redis (degrade to always-emit if Redis is down).
"""

import json
import logging
import sys
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

AUDIT_SCHEMA_VERSION = "1.0"

# Root of the audit logger tree; children propagate up to the dedicated stdout
# handler configured in ``_configure_audit_logging``.
AUDIT_LOGGER_ROOT = "nortpole.audit"
AUDIT_HANDLER_NAME = "nortpole_audit_stdout"

# Diagnostics logger for the subsystem's own failures. Deliberately NOT under
# ``nortpole.audit`` so internal warnings never land in the parsed audit stream.
_internal_logger = logging.getLogger(__name__)

_DEFAULT_DEDUP_TTL_SECONDS = 600


class OCSFEventClass(str, Enum):
    """OCSF event class carried on every event (lets consumers route by class)."""

    AUTHENTICATION = "authentication"  # OCSF class_uid 3002
    ACCOUNT_CHANGE = "account_change"  # OCSF class_uid 3001
    USER_ACCESS_MANAGEMENT = "user_access_management"  # OCSF class_uid 3005
    GROUP_MANAGEMENT = "group_management"  # OCSF class_uid 3006
    API_ACTIVITY = "api_activity"  # OCSF class_uid 6003


class AuditOutcome(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"  # authn/authz refusal, distinct from an operational error


class AuditAction(str, Enum):
    """Audited-action taxonomy. Values are an append-only schema contract
    (consumers filter on them)."""

    # Authentication
    LOGIN = "auth.login"
    LOGIN_FAILURE = "auth.login_failure"
    LOGOUT = "auth.logout"
    REGISTER = "auth.register"
    PASSWORD_FORGOT = "auth.password_forgot"
    PASSWORD_RESET = "auth.password_reset"
    EMAIL_VERIFY = "auth.email_verify"
    IMPERSONATE = "auth.impersonate"  # cloud superuser assuming another user's session

    # Account change
    USER_CREATE = "user.create"
    USER_DELETE = "user.delete"
    USER_DEACTIVATE = "user.deactivate"
    USER_REACTIVATE = "user.reactivate"

    # User access management
    USER_ROLE_CHANGE = "user.role_change"
    USER_CRAFT_ACCESS_CHANGE = "user.craft_access_change"

    # Group management
    USER_GROUP_CHANGE = "user.group_change"
    USER_GROUP_CREATE = "user_group.create"
    USER_GROUP_RENAME = "user_group.rename"
    USER_GROUP_DELETE = "user_group.delete"
    USER_GROUP_PERMISSION_CHANGE = "user_group.permission_change"
    USER_GROUP_MANAGER_CHANGE = "user_group.manager_change"

    # API activity (admin config + resource CRUD)
    CRAFT_DEFAULT_CHANGE = "settings.craft_default_change"
    DEFAULT_LANGUAGE_CHANGE = "settings.default_language_change"
    LLM_GATEWAY_ENABLED_CHANGE = "settings.llm_gateway_enabled_change"
    SECURITY_SETTINGS_CHANGE = "settings.security_settings_change"
    # NortPole route policy (append-only taxonomy)
    ROUTE_POLICY_CHANGE = "route_policy.change"
    ROUTE_BLOCKED = "route.blocked"
    APPROVAL_DECISION = "approval.decision"
    TASK_START = "task.start"
    TASK_PLAN_ACCEPT = "task.plan_accept"
    TASK_CANCEL = "task.cancel"
    TASK_RUN = "task.run"
    AGENT_RUN = "agent.run"
    AGENT_VERIFICATION_CHANGE = "agent.verification_change"
    AGENT_COPY = "agent.copy"
    TOOL_CALL = "tool.call"
    TASK_APPROVE = "task.approve"
    TASK_EXPORT = "task.export"
    ACTION_PROPOSE = "action.propose"
    ACTION_APPROVE = "action.approve"
    ACTION_SECOND_REVIEW = "action.second_review"
    ACTION_EXECUTE = "action.execute"
    ACTION_TARGET_CHANGE = "action.target_change"
    PACK_SIGNER_CHANGE = "pack.signer_change"
    PACK_OWNER_CHANGE = "pack.owner_change"
    PACK_INSTALL = "pack.install"
    PACK_ACTIVATE = "pack.activate"
    PACK_EVALUATE = "pack.evaluate"
    RETENTION_PRUNE = "retention.prune"
    RETENTION_CHANGE = "retention.change"
    ADMIN_CHANGE_PROPOSE = "admin.change_propose"
    ADMIN_CHANGE_DECIDE = "admin.change_decide"
    SOURCE_REQUEST = "source.request"
    INTEGRATION_INSTALL = "integration.install"
    INTEGRATION_REMOVE = "integration.remove"
    INTEGRATION_CONNECT = "integration.connect"
    INTEGRATION_DISCONNECT = "integration.disconnect"
    INTEGRATION_POLICY_CHANGE = "integration.policy_change"
    INTEGRATION_WRITE_PROPOSED = "integration.write_proposed"
    INTEGRATION_WRITE_DECIDED = "integration.write_decided"
    SOURCE_REQUEST_DECIDE = "source.request_decide"
    SCHEDULE_CHANGE = "schedule.change"
    SCHEDULE_STATE = "schedule.state"
    SCHEDULE_FIRE = "schedule.fire"
    SCHEDULE_CONTROLS = "schedule.controls"
    AUDIT_EXPORT = "audit.export"
    EXTENSION_CHANGE = "extension.change"
    EXTENSION_BLOCKED = "extension.blocked"
    CONTEXTUAL_RAG_MODEL_UPDATE = "search_settings.contextual_rag_model_update"
    CC_PAIR_ACCESS_MODE_CHANGE = "search_settings.cc_pair_access_mode_change"
    LLM_PROVIDER_CREATE = "llm_provider.create"
    LLM_PROVIDER_UPDATE = "llm_provider.update"
    LLM_PROVIDER_DELETE = "llm_provider.delete"
    CONNECTOR_CREATE = "connector.create"
    CONNECTOR_UPDATE = "connector.update"
    CONNECTOR_DELETE = "connector.delete"
    CC_PAIR_CREATE = "cc_pair.create"
    CC_PAIR_UPDATE = "cc_pair.update"
    CC_PAIR_DELETE = "cc_pair.delete"
    API_KEY_CREATE = "api_key.create"
    API_KEY_REGENERATE = "api_key.regenerate"
    API_KEY_UPDATE = "api_key.update"
    API_KEY_DELETE = "api_key.delete"
    CREDENTIAL_CREATE = "credential.create"
    CREDENTIAL_UPDATE = "credential.update"
    CREDENTIAL_DELETE = "credential.delete"
    CREDENTIAL_ACCESS = "credential.access"
    # Fires only when a scoped write gate refuses an actor who already holds
    # partial authority, not on every 403.
    PERMISSION_DENIED = "permission.denied"


_OCSF_CLASS_BY_ACTION: dict[AuditAction, OCSFEventClass] = {
    AuditAction.LOGIN: OCSFEventClass.AUTHENTICATION,
    AuditAction.LOGIN_FAILURE: OCSFEventClass.AUTHENTICATION,
    AuditAction.LOGOUT: OCSFEventClass.AUTHENTICATION,
    AuditAction.REGISTER: OCSFEventClass.AUTHENTICATION,
    AuditAction.PASSWORD_FORGOT: OCSFEventClass.AUTHENTICATION,
    AuditAction.PASSWORD_RESET: OCSFEventClass.AUTHENTICATION,
    AuditAction.EMAIL_VERIFY: OCSFEventClass.AUTHENTICATION,
    AuditAction.IMPERSONATE: OCSFEventClass.AUTHENTICATION,
    AuditAction.USER_CREATE: OCSFEventClass.ACCOUNT_CHANGE,
    AuditAction.USER_DELETE: OCSFEventClass.ACCOUNT_CHANGE,
    AuditAction.USER_DEACTIVATE: OCSFEventClass.ACCOUNT_CHANGE,
    AuditAction.USER_REACTIVATE: OCSFEventClass.ACCOUNT_CHANGE,
    AuditAction.USER_ROLE_CHANGE: OCSFEventClass.USER_ACCESS_MANAGEMENT,
    AuditAction.USER_CRAFT_ACCESS_CHANGE: OCSFEventClass.USER_ACCESS_MANAGEMENT,
    AuditAction.USER_GROUP_CHANGE: OCSFEventClass.GROUP_MANAGEMENT,
    AuditAction.USER_GROUP_CREATE: OCSFEventClass.GROUP_MANAGEMENT,
    AuditAction.USER_GROUP_RENAME: OCSFEventClass.GROUP_MANAGEMENT,
    AuditAction.USER_GROUP_DELETE: OCSFEventClass.GROUP_MANAGEMENT,
    AuditAction.USER_GROUP_PERMISSION_CHANGE: OCSFEventClass.GROUP_MANAGEMENT,
    AuditAction.USER_GROUP_MANAGER_CHANGE: OCSFEventClass.GROUP_MANAGEMENT,
    AuditAction.CRAFT_DEFAULT_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.DEFAULT_LANGUAGE_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.LLM_GATEWAY_ENABLED_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.SECURITY_SETTINGS_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.ROUTE_POLICY_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.ROUTE_BLOCKED: OCSFEventClass.API_ACTIVITY,
    AuditAction.APPROVAL_DECISION: OCSFEventClass.API_ACTIVITY,
    AuditAction.TASK_START: OCSFEventClass.API_ACTIVITY,
    AuditAction.TASK_PLAN_ACCEPT: OCSFEventClass.API_ACTIVITY,
    AuditAction.TASK_CANCEL: OCSFEventClass.API_ACTIVITY,
    AuditAction.TASK_RUN: OCSFEventClass.API_ACTIVITY,
    AuditAction.AGENT_RUN: OCSFEventClass.API_ACTIVITY,
    AuditAction.AGENT_VERIFICATION_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.AGENT_COPY: OCSFEventClass.API_ACTIVITY,
    AuditAction.TOOL_CALL: OCSFEventClass.API_ACTIVITY,
    AuditAction.TASK_APPROVE: OCSFEventClass.API_ACTIVITY,
    AuditAction.TASK_EXPORT: OCSFEventClass.API_ACTIVITY,
    AuditAction.ACTION_PROPOSE: OCSFEventClass.API_ACTIVITY,
    AuditAction.ACTION_APPROVE: OCSFEventClass.API_ACTIVITY,
    AuditAction.ACTION_SECOND_REVIEW: OCSFEventClass.API_ACTIVITY,
    AuditAction.ACTION_EXECUTE: OCSFEventClass.API_ACTIVITY,
    AuditAction.ACTION_TARGET_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.PACK_SIGNER_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.PACK_OWNER_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.PACK_INSTALL: OCSFEventClass.API_ACTIVITY,
    AuditAction.PACK_ACTIVATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.PACK_EVALUATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.RETENTION_PRUNE: OCSFEventClass.API_ACTIVITY,
    AuditAction.RETENTION_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.ADMIN_CHANGE_PROPOSE: OCSFEventClass.API_ACTIVITY,
    AuditAction.ADMIN_CHANGE_DECIDE: OCSFEventClass.API_ACTIVITY,
    AuditAction.SOURCE_REQUEST: OCSFEventClass.API_ACTIVITY,
    AuditAction.INTEGRATION_INSTALL: OCSFEventClass.API_ACTIVITY,
    AuditAction.INTEGRATION_REMOVE: OCSFEventClass.API_ACTIVITY,
    AuditAction.INTEGRATION_CONNECT: OCSFEventClass.API_ACTIVITY,
    AuditAction.INTEGRATION_DISCONNECT: OCSFEventClass.API_ACTIVITY,
    AuditAction.INTEGRATION_POLICY_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.INTEGRATION_WRITE_PROPOSED: OCSFEventClass.API_ACTIVITY,
    AuditAction.INTEGRATION_WRITE_DECIDED: OCSFEventClass.API_ACTIVITY,
    AuditAction.SOURCE_REQUEST_DECIDE: OCSFEventClass.API_ACTIVITY,
    AuditAction.SCHEDULE_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.SCHEDULE_STATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.SCHEDULE_FIRE: OCSFEventClass.API_ACTIVITY,
    AuditAction.SCHEDULE_CONTROLS: OCSFEventClass.API_ACTIVITY,
    AuditAction.AUDIT_EXPORT: OCSFEventClass.API_ACTIVITY,
    AuditAction.EXTENSION_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.EXTENSION_BLOCKED: OCSFEventClass.API_ACTIVITY,
    AuditAction.CONTEXTUAL_RAG_MODEL_UPDATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CC_PAIR_ACCESS_MODE_CHANGE: OCSFEventClass.API_ACTIVITY,
    AuditAction.LLM_PROVIDER_CREATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.LLM_PROVIDER_UPDATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.LLM_PROVIDER_DELETE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CONNECTOR_CREATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CONNECTOR_UPDATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CONNECTOR_DELETE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CC_PAIR_CREATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CC_PAIR_UPDATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CC_PAIR_DELETE: OCSFEventClass.API_ACTIVITY,
    AuditAction.API_KEY_CREATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.API_KEY_REGENERATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.API_KEY_UPDATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.API_KEY_DELETE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CREDENTIAL_CREATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CREDENTIAL_UPDATE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CREDENTIAL_DELETE: OCSFEventClass.API_ACTIVITY,
    AuditAction.CREDENTIAL_ACCESS: OCSFEventClass.API_ACTIVITY,
    # OCSF has no authorization-denial class, so a refused request maps onto the
    # request surface instead.
    AuditAction.PERMISSION_DENIED: OCSFEventClass.API_ACTIVITY,
}

# Guard: every action must map to a class, so a new action can't ship untagged.
_unmapped = set(AuditAction) - set(_OCSF_CLASS_BY_ACTION)
if _unmapped:
    raise RuntimeError(
        f"AuditAction members missing an OCSF class mapping: "
        f"{sorted(a.value for a in _unmapped)}"
    )


@dataclass(frozen=True)
class AuditActor:
    """Who performed the action; all fields optional. Never a secret —
    ``api_key_id`` is the key's id, never its value."""

    user_id: str | None = None
    email: str | None = None
    api_key_id: str | None = None
    auth_type: str | None = None  # e.g. "password", "oauth", "saml", "api_key"

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "email": self.email,
            "api_key_id": self.api_key_id,
            "auth_type": self.auth_type,
        }


def actor_from_user(
    user: Any | None, *, auth_type: str | None = None
) -> AuditActor | None:
    """Build an ``AuditActor`` from a fastapi-users ``User`` (best-effort).

    Returns ``None`` when there's no user. Typed ``Any`` so this module stays
    free of an import dependency on the ORM/User model. Never raises."""
    if user is None:
        return None
    try:
        return AuditActor(
            user_id=str(user.id),
            email=getattr(user, "email", None),  # ods: ignore[getattr]
            auth_type=auth_type,
        )
    except Exception:
        # Don't raise into the caller, but surface the failure for diagnosis
        # (distinguishes an internal error from a genuinely absent user).
        _internal_logger.warning("actor_from_user failed to build actor", exc_info=True)
        return None


# Best-effort context gathering: each degrades to ``None`` rather than raising,
# so emission works off the request path (e.g. a connector thread) too.


def _safe_get_tenant_id() -> str | None:
    try:
        from shared_configs.contextvars import get_current_tenant_id

        return get_current_tenant_id()
    except Exception:
        return None


def _safe_get_request_id() -> str | None:
    try:
        from shared_configs.contextvars import NORTPOLE_REQUEST_ID_CONTEXTVAR

        return NORTPOLE_REQUEST_ID_CONTEXTVAR.get()
    except Exception:
        return None


def _safe_get_endpoint() -> str | None:
    try:
        from shared_configs.contextvars import CURRENT_ENDPOINT_CONTEXTVAR

        return CURRENT_ENDPOINT_CONTEXTVAR.get()
    except Exception:
        return None


def _safe_get_client_ip() -> str | None:
    try:
        from nortpole.utils.client_ip import current_client_ip

        return current_client_ip()
    except Exception:
        return None


def should_emit(dedup_key: str, ttl_seconds: int, tenant_id: str | None) -> bool:
    """Redis ``SETNX``-with-``EX`` dedup. ``True`` if the window wasn't already
    claimed; degrades to always-emit (``True``) if Redis is unavailable."""
    try:
        from nortpole.redis.redis_pool import get_redis_client

        client = get_redis_client(tenant_id=tenant_id)
        # nx=True returns truthy only when the key didn't exist (window is free).
        result = client.set(f"audit:{dedup_key}", "1", ex=ttl_seconds, nx=True)
        return bool(result)
    except Exception:
        return True


def emit_audit_event(
    action: AuditAction,
    outcome: AuditOutcome,
    *,
    actor: AuditActor | None = None,
    resource_type: str | None = None,
    resource_id: str | int | None = None,
    dedup_key: str | None = None,
    dedup_ttl_seconds: int = _DEFAULT_DEDUP_TTL_SECONDS,
    extra: dict[str, Any] | None = None,
) -> None:
    """Emit one structured audit line. Never raises.

    Tenant / request / endpoint / client-IP context is gathered automatically.
    Pass ``dedup_key`` for high-volume actions to suppress duplicates within
    ``dedup_ttl_seconds`` (omit it for low-volume config/access changes). Never
    put secrets in ``extra``.
    """
    try:
        tenant_id = _safe_get_tenant_id()

        if dedup_key is not None and not should_emit(
            dedup_key, dedup_ttl_seconds, tenant_id
        ):
            return

        ocsf_class = _OCSF_CLASS_BY_ACTION.get(action)

        payload: dict[str, Any] = {
            "audit_schema_version": AUDIT_SCHEMA_VERSION,
            "ts": time.time(),
            "action": action.value,
            "ocsf_class": ocsf_class.value if ocsf_class else None,
            "outcome": outcome.value,
            "tenant_id": tenant_id,
            "actor": actor.to_dict() if actor else None,
            "resource_type": resource_type,
            "resource_id": str(resource_id) if resource_id is not None else None,
            "request_id": _safe_get_request_id(),
            "endpoint": _safe_get_endpoint(),
            "source_ip": _safe_get_client_ip(),
            "extra": extra or None,
        }

        # JSON as the message body so it parses identically under plain/json
        # LOG_FORMAT; default=str keeps a stray value from raising.
        _logger_for(ocsf_class).info(json.dumps(payload, default=str))
    except Exception:
        # Audit must never break the caller.
        return


def _configure_audit_logging() -> None:
    """Own an INFO stdout handler on ``nortpole.audit`` so events reach stdout
    regardless of host-process logging. Relying on root propagation dropped
    every event under uvicorn (root unconfigured -> WARNING ``lastResort``).
    ``propagate=False`` keeps output identical across processes and avoids
    double-logging where root is configured (celery). Idempotent.
    """
    audit_root = logging.getLogger(AUDIT_LOGGER_ROOT)
    if any(h.name == AUDIT_HANDLER_NAME for h in audit_root.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.name = AUDIT_HANDLER_NAME
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("%(message)s"))
    audit_root.addHandler(handler)
    audit_root.setLevel(logging.INFO)
    audit_root.propagate = False


# IMPORT-TIME SIDE EFFECT (deliberate): configure the audit handler on import
# so the subsystem is self-contained in every process that imports it. A
# startup-hook entrypoint would reintroduce the bug this fixes -- a process
# emitting events without having called it drops them silently. Idempotent and
# inert until an event is actually emitted.
_configure_audit_logging()


def _logger_for(ocsf_class: OCSFEventClass | None) -> logging.Logger:
    name = (
        AUDIT_LOGGER_ROOT
        if ocsf_class is None
        else f"{AUDIT_LOGGER_ROOT}.{ocsf_class.value}"
    )
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    return logger
