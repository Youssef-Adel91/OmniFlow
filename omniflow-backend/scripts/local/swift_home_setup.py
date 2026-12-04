"""Create (or update) the "سويفت هوم للاستشارات العقارية" tenant for local testing of Facebook comment replies.

    python -m scripts.local.swift_home_setup            # from omniflow-backend, venv active

Idempotent: finds the tenant by business name, creates it only when missing, then (re)writes its social-comment preferences and its short
services knowledge (company profile: no prices anywhere). It does NOT connect any Facebook Page and stores no token: nothing here can post
anywhere. Connect the real Page later from Settings → Channels. The licence number below is a placeholder, replace it with the real one.
Prints no secret.
"""
from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import select, text

from src.shared.db.models import CompanyProfile, Tenant, TenantPreferences
from src.shared.db.session import get_system_session
from src.shared.services import tenant_prefs

BUSINESS_NAME = "سويفت هوم للاستشارات العقارية"
PLACEHOLDER_FAL = "PENDING-SWIFT-HOME"          # required + unique column; the real licence number goes here before launch

SOCIAL_COMMENTS = {
    "enabled": True,
    "mode": "public_and_private",              # short fixed public line + the assistant's private message
    "public_template": "أهلاً {name} 🌟 شكراً لتعليقك! راسلنا على الخاص وسنسعد بخدمتك بالتفاصيل.",
    "allow_price_in_private": False,           # temporary: no price is ever sent from a comment, publicly or privately
    "max_per_hour": 20,                        # conservative (platform default 60); the per-minute cap is the platform setting
    "auto_hide_abusive": True,
    "only_business_hours": False,
}

# Draft texts: no figures, no price. Review before launch.
PROFILE = {
    "business_description": "سويفت هوم للاستشارات العقارية تقدّم استشارات وخدمات عقارية للملاك والمشترين والمستثمرين، وتتابع معهم الإجراءات من أول طلب حتى إتمامه.",
    "services_offered": ["الفحص الميداني", "الإسكان التنموي", "المطالبة بالإعفاء العقاري", "وكيل الضمان", "عروض الأسعار"],
    "pricing_policy": "لا نذكر أسعارًا في التعليقات. نقدّم عرض سعر مكتوبًا بعد أن نفهم طلبك عبر التواصل الخاص.",
    "unique_selling_points": "متابعة الطلب من البداية إلى النهاية، ووضوح في الخطوات المطلوبة قبل أي التزام.",
    "faq": [
        {"question": "ما هو الفحص الميداني؟", "answer": "زيارة للعقار على الطبيعة للتأكد من حالته ومطابقته للبيانات قبل اتخاذ القرار. نرتّب لك الموعد بعد التواصل على الخاص."},
        {"question": "ما هو الإسكان التنموي؟", "answer": "برنامج لدعم الأسر في السكن. نشرح لك الشروط والخطوات ونساعدك في تجهيز طلبك بعد التواصل على الخاص."},
        {"question": "كيف تتم المطالبة بالإعفاء العقاري؟", "answer": "نراجع حالتك ونحدد إن كانت تنطبق عليها شروط الإعفاء ثم نساعدك في تقديم المطالبة. التفاصيل على الخاص."},
        {"question": "ما هو وكيل الضمان؟", "answer": "جهة محايدة تحفظ حقوق الطرفين أثناء إتمام الصفقة حتى استيفاء الشروط. نوضح لك آلية العمل على الخاص."},
        {"question": "كم سعر الخدمة؟", "answer": "تختلف حسب نوع الخدمة وطلبك. نقدّم لك عرض سعر بعد التواصل على الخاص، ولا نذكر الأسعار في التعليقات."},
    ],
}


async def main() -> None:
    async with get_system_session() as s:
        tenant_id = await s.scalar(select(Tenant.tenant_id).where(Tenant.business_name == BUSINESS_NAME))
        created = tenant_id is None
        if created:
            tenant_id = uuid.uuid4()
            await s.execute(text(
                "INSERT INTO tenants (tenant_id,business_name,fal_license_number,subscription_tier,status,max_ai_conversations,onboarding_status,created_at,updated_at) "
                "VALUES (:t,:n,:f,'economic','trial',100,'completed',now(),now())"), {"t": tenant_id, "n": BUSINESS_NAME, "f": PLACEHOLDER_FAL})
        sc = tenant_prefs.validate_section("social_comments", SOCIAL_COMMENTS)
        prefs = await s.get(TenantPreferences, tenant_id)
        if prefs is None:
            s.add(TenantPreferences(tenant_id=tenant_id, social_comments=sc))
        else:
            prefs.social_comments = sc
        profile = await s.get(CompanyProfile, tenant_id)
        if profile is None:
            s.add(CompanyProfile(tenant_id=tenant_id, **PROFILE))
        else:
            for k, v in PROFILE.items():
                setattr(profile, k, v)
        await s.commit()
    tenant_prefs.invalidate(tenant_id)
    print(f"tenant: {BUSINESS_NAME} | {'created' if created else 'already existed (updated)'} | id: {tenant_id}")
    print(f"social_comments: mode={sc['mode']} price_in_private={sc['allow_price_in_private']} max_per_hour={sc['max_per_hour']}")
    print(f"knowledge: {len(PROFILE['services_offered'])} services, {len(PROFILE['faq'])} FAQ entries, no prices")


if __name__ == "__main__":
    asyncio.run(main())
