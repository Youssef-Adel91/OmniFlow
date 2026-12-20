"""The only texts a customer ever gets for a voice note / image the bot could not use. Fixed wording, no model involved."""
RETRY = "عذرًا، ما قدرت أسمع الرسالة الصوتية بوضوح 🙏 ممكن تعيد إرسالها أو تكتب طلبك نصًا؟"
TYPE_PLEASE = "وصلتنا رسالتك الصوتية 🙏 لكن أقدر أخدمك أسرع إذا كتبت طلبك نصًا."
HANDOFF = "تعذّر علينا سماع الرسالة الصوتية، وحوّلنا محادثتك لأحد موظفينا وسيردّ عليك قريبًا 🙏"
IMAGE_ACK = "وصلتنا الصورة 🙏 تفضّل، وش تحتاج بالضبط بخصوصها؟"

BY_KEY = {"retry": RETRY, "type_please": TYPE_PLEASE, "handoff": HANDOFF, "image_ack": IMAGE_ACK}
ROUTE_PREFIX = "media:"


def text_for_route_reason(route_reason: str | None) -> str | None:
    if route_reason and route_reason.startswith(ROUTE_PREFIX):
        return BY_KEY.get(route_reason[len(ROUTE_PREFIX):])
    return None
