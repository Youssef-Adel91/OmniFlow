"""
gateway/routers/tenants.py — Tenant Management Router

Authentication is 100% handled by Clerk; this module never mints local JWTs.
"""
from __future__ import annotations

import structlog
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select

from src.ai_engine.company_context import invalidate_company_context
from src.shared.core.config import get_settings
from src.shared.security.crypto import encrypt_secret
from src.shared.services import meta_whatsapp_check
from src.shared.db.session import AsyncSessionFactory, get_system_session, get_tenant_session
from src.shared.db.models import CompanyProfile, Tenant, TenantUser
from src.shared.core.enums import OnboardingStatus
from src.shared.schemas.schemas import TenantOnboardingUpdate
from src.shared.services.billing import quotas, trial_identity
from src.gateway.dependencies import get_current_user
from fastapi import Depends

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/tenants", tags=["Tenants"])


def _generic_persona(business_name: str, category: str | None) -> str:
    """
    A vertical-neutral starting persona for a newly onboarded business.

    Without this, a non-real-estate tenant's AI silently inherits
    llm_orchestrator.py's hardcoded default persona ("أنت المستشار أحمد
    الصائغ ... مستشار عقاري سعودي" — a Saudi real-estate consultant), which
    is simply wrong for any other kind of business. Generated once at
    onboarding time and stored on Tenant.ai_system_prompt; an admin can
    still fully rewrite it later via PATCH /api/v1/settings/ai-personality.
    """
    category_line = f"، متخصص في {category}" if category else ""
    return (
        f"أنت المساعد الذكي الرسمي لمتجر {business_name}{category_line}. "
        "تحدث بأسلوب ودود واحترافي، واعتمد فقط على معلومات الشركة الموضحة أدناه "
        "للإجابة عن استفسارات العملاء حول المنتجات والخدمات. "
        "إذا سُئلت عن شيء غير مذكور في معلومات الشركة، أخبر العميل أنك ستتحقق "
        "وتحوّله لأحد موظفي خدمة العملاء."
    )


async def _check_whatsapp_pair(token: str, phone_number_id: str | None) -> meta_whatsapp_check.PhoneInfo | None:
    """Test the token against Meta BEFORE anything is saved (`GET /{phone_number_id}`). 422 with a plain Arabic reason when Meta refuses it.
    Returns what Meta says about the number, or None for an "EAAD…" demo token in development (sandbox credentials: Meta is not asked)."""
    if not phone_number_id:
        raise HTTPException(status_code=422, detail={"code": "PHONE_ID_REQUIRED", "message": "أدخل معرّف رقم واتساب مع رمز الربط ليتم اختباره قبل الحفظ."})
    token = token.strip()
    if token.startswith("EAAD") and get_settings().is_development:
        logger.info("onboarding_mock_token_bypass", note="EAAD demo token in development — Meta API validation skipped")
        return None
    try:
        return await meta_whatsapp_check.inspect_phone_number(phone_number_id, token)
    except meta_whatsapp_check.WhatsappCheckError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.reason, "message": exc.message}) from exc


# ══════════════════════════════════════════════════════════════════════════════
# Response Schema
# ══════════════════════════════════════════════════════════════════════════════

class OnboardingUpdateResponse(BaseModel):
    """
    Returned by PATCH /tenants/onboarding after a successful status update.

    Authentication is managed entirely by Clerk — no local JWT is issued here.
    The frontend should rely on the Clerk session for identity and re-fetch
    the tenant's onboarding_status from this payload to update its local state.
    """
    tenant_id: str
    user_id: str
    onboarding_status: str


# ══════════════════════════════════════════════════════════════════════════════
# PATCH /api/v1/tenants/onboarding
# ══════════════════════════════════════════════════════════════════════════════

@router.patch(
    "/onboarding",
    response_model=OnboardingUpdateResponse,
    status_code=status.HTTP_200_OK,
    summary="Update tenant onboarding status",
)
async def update_tenant_onboarding(
    payload: TenantOnboardingUpdate,
    current_user: TenantUser = Depends(get_current_user),
) -> OnboardingUpdateResponse:
    """
    Handle Dual-Option Onboarding.

    - white_glove  → MEETING_SCHEDULED  (mocks expert scheduling)
    - self_service → COMPLETED          (saves Meta credentials; EAAD* tokens
                                         are treated as demo/mock and skip
                                         Meta API validation)

    Authentication is 100% Clerk-managed.  No local JWT is minted here.
    The response carries the updated `onboarding_status` so the frontend can
    update its UI state without a round-trip to GET /settings.
    """
    tenant_uuid   = current_user.tenant_id
    tenant_id_str = str(tenant_uuid)
    user_id_str   = str(current_user.user_id)

    # ── Determine target onboarding status ─────────────────────────────────
    if payload.option == "self_service":
        new_status = OnboardingStatus.COMPLETED
    elif payload.option == "white_glove":
        new_status = OnboardingStatus.MEETING_SCHEDULED
    else:
        new_status = OnboardingStatus.PENDING_SELECTION

    async with AsyncSessionFactory() as session:
        result = await session.execute(
            select(Tenant).where(Tenant.tenant_id == tenant_uuid)
        )
        tenant = result.scalar_one_or_none()
        if not tenant:
            raise HTTPException(status_code=404, detail="Tenant not found")

        # A WhatsApp token is tested with Meta before ANY write (including the trial-identity claim below), so a typo leaves nothing half-saved.
        checked_number = None
        if payload.option == "self_service" and payload.meta_access_token:
            checked_number = await _check_whatsapp_pair(payload.meta_access_token, payload.whatsapp_phone_number_id or tenant.whatsapp_phone_number_id)

        tenant.onboarding_status = new_status

        if payload.commercial_registration or payload.contact_phone:
            try:        # system session: the uniqueness check must see EVERY tenant's identifiers, which a tenant-scoped (RLS) session cannot
                async with get_system_session() as ident_session:
                    await trial_identity.claim(ident_session, tenant_uuid, cr=payload.commercial_registration, phone=payload.contact_phone)
            except trial_identity.TrialAlreadyUsed as exc:
                raise HTTPException(status_code=409, detail={"code": "TRIAL_ALREADY_USED", "kind": exc.kind, "message": str(exc)}) from exc

        if payload.option == "self_service":
            if payload.meta_access_token:
                # stored encrypted (Fernet), like every token written by the connect flows; `_check_whatsapp_pair` above already tested it with Meta
                tenant.meta_access_token = encrypt_secret(payload.meta_access_token.strip())
                if checked_number is not None and checked_number.display_phone_number and not tenant.whatsapp_display_phone_number:
                    tenant.whatsapp_display_phone_number = checked_number.display_phone_number
                from src.shared.services import channel_health

                await channel_health.clear(tenant_uuid, "whatsapp")
            if payload.whatsapp_phone_number_id:
                if not tenant.whatsapp_phone_number_id:
                    await quotas.guard_channel(session, tenant_uuid, "whatsapp")
                tenant.whatsapp_phone_number_id = payload.whatsapp_phone_number_id
            if payload.whatsapp_waba_id:
                tenant.whatsapp_waba_id = payload.whatsapp_waba_id
            if payload.instagram_page_id:
                if not tenant.instagram_page_id:
                    await quotas.guard_channel(session, tenant_uuid, "meta_page")
                tenant.instagram_page_id = payload.instagram_page_id
            if payload.instagram_page_access_token:
                tenant.instagram_page_access_token = payload.instagram_page_access_token

        # ── Business profile step ────────────────────────────────────────────
        # Previously nothing in onboarding collected this at all — a brand-new
        # tenant's business_name stayed "Workspace for {clerk name}" and the AI
        # had zero real company knowledge until someone separately found the
        # dashboard's Knowledge/Settings screens. This is what actually feeds
        # company_context.py's system-prompt block (see that module's
        # docstring) — not a second, disconnected place data goes to die.
        wrote_business_profile = any((
            payload.business_name, payload.business_category,
            payload.about_text, payload.products, payload.detailed_instructions,
            payload.ai_instructions,
        ))
        if wrote_business_profile:
            if payload.business_name:
                tenant.business_name = payload.business_name

            # Never overwrite a persona an admin already customized by hand —
            # onboarding only sets a starting point, once.
            if tenant.ai_system_prompt is None:
                tenant.ai_system_prompt = _generic_persona(
                    tenant.business_name, payload.business_category,
                )

            # Distinct from the base persona above and stored in its own
            # column (Tenant.custom_ai_instructions, composed together with
            # ai_system_prompt in company_context.get_tenant_persona()) --
            # this is the "how should the AI behave with a customer" lever
            # (tone, objection handling, closing a sale, sector-specific
            # guidance). A real column, unlike the base persona's text, so a
            # plain overwrite on every submission is trivially correct: no
            # marker/text-surgery needed to update it in place.
            if payload.ai_instructions:
                tenant.custom_ai_instructions = payload.ai_instructions.strip()

        # Capture the value INSIDE the session before commit closes the transaction
        _onboarding_val = str(
            tenant.onboarding_status.value
            if hasattr(tenant.onboarding_status, "value")
            else tenant.onboarding_status
        )

        await session.commit()

    if wrote_business_profile:
        # CompanyProfile is a real RLS table (unlike `tenants`, which is the
        # RLS partition key itself and intentionally not protected) — needs
        # its own tenant-scoped session, not the bare AsyncSessionFactory
        # session above, or the write would run with no RLS context set at all.
        async with get_tenant_session(tenant_uuid) as profile_session:
            profile = await profile_session.scalar(
                select(CompanyProfile).where(CompanyProfile.tenant_id == tenant_uuid)
            )
            if profile is None:
                profile = CompanyProfile(tenant_id=tenant_uuid)
                profile_session.add(profile)

            if payload.about_text:
                profile.business_description = payload.about_text
            services = [s for s in (payload.business_category, *(payload.products or [])) if s]
            if services:
                profile.services_offered = services
            if payload.detailed_instructions:
                profile.policies_text = payload.detailed_instructions

        invalidate_company_context(tenant_uuid)

    logger.info(
        "onboarding_updated",
        tenant_id=tenant_id_str,
        option=payload.option,
        new_status=_onboarding_val,
        wrote_business_profile=wrote_business_profile,
    )

    return OnboardingUpdateResponse(
        tenant_id=tenant_id_str,
        user_id=user_id_str,
        onboarding_status=_onboarding_val,
    )
