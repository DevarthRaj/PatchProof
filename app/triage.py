from html.parser import HTMLParser

AUTO_FIXABLE = {
    "html-has-lang", "html-lang-valid", "label", "select-name",
    "button-name", "link-name", "input-button-name",
}
REVIEW = {"image-alt", "input-image-alt"}
CAPTCHA_ATTRS = {"id", "class", "src", "alt"}


class TargetTag(HTMLParser):
    def __init__(self, snippet):
        super().__init__(convert_charrefs=True)
        self.tag = None
        self.attributes = {}
        self.captcha = False
        self.feed(snippet)

    def handle_starttag(self, tag, attrs):
        if self.tag is None:
            self.tag = tag
            self.attributes = dict(attrs)
        self.captcha |= any(
            name in CAPTCHA_ATTRS and "captcha" in (value or "").casefold()
            for name, value in attrs
        )


def classify(violation):
    rule = violation["rule_id"]
    if violation.get("captcha") or TargetTag(violation["html"]).captcha:
        return {**violation, "bucket": 3, "reason": (
            "CAPTCHA-like content needs a human decision about an accessible alternative."
        ), "not_attempted": False}
    if rule not in AUTO_FIXABLE | REVIEW:
        return {**violation, "bucket": 3, "reason": (
            f"{rule} is not attempted in this version."
        ), "not_attempted": True}
    if not violation["selector"] or not violation.get("canonical"):
        return {**violation, "bucket": 3, "reason": (
            "This target lacks a unique supported selector and needs manual inspection."
        ), "not_attempted": False}
    if rule in REVIEW:
        return {**violation, "bucket": 2, "reason": (
            "A person must review whether the proposed text serves the image's purpose."
        ), "not_attempted": False}
    return {**violation, "bucket": 1, "reason": None, "not_attempted": False}
