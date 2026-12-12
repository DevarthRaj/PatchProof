import re
import unicodedata
from collections import Counter

from app.rule_fixes import special_fix
from app.triage import STRUCTURAL_REVIEW, TargetTag, classify

SCRIPTS = {
    "DEVANAGARI": "hi", "MALAYALAM": "ml", "TAMIL": "ta", "BENGALI": "bn",
    "ORIYA": "or", "ODIA": "or", "LATIN": "en",
}
GENERIC = {"input", "button", "link", "select", "field", "text", "icon", "submit", "control"}


def guess_language(visible_text):
    counts = Counter()
    for char in visible_text:
        if char.isalpha():
            script = unicodedata.name(char, "").split(" ", 1)[0]
            counts[SCRIPTS.get(script)] += 1
    return counts.most_common(1)[0][0] if counts else None


def label_hint(value, *, identifier=False):
    if not value:
        return None
    if identifier:
        value = re.sub(r"(?<=[a-z])(?=[A-Z])|[_-]+", " ", value)
    value = " ".join(value.split()).strip(" :")
    if (len(value) < 2 or len(value) > 100 or value.lower() in GENERIC
            or not any(char.isalpha() for char in value)
            or (identifier and (any(char.isdigit() for char in value) or " " not in value
                                and len(value) <= 2))):
        return None
    return value[0].upper() + value[1:]


def propose(violation, *, visible_text="", nearby="", llm=None, mode="rules", rule_context=None):
    item = classify(violation)
    rule, selector, bucket = item["rule_id"], item["selector"], item["bucket"]
    proposal = {"operations": [], "source": "rule", "needs_review": bucket == 2,
                "unconfirmed": False, "reason": item["reason"]}
    if bucket == 3:
        return proposal

    if mode == "naive":
        if bucket != 1 or rule.startswith("html-"):
            return {**proposal, "source": "naive", "reason": "Constructed naming baseline only."}
        attr, value = "aria-labelledby", "patchproof-constructed-missing-label"
        proposal["source"] = "naive"
    elif rule in STRUCTURAL_REVIEW | {"color-contrast", "meta-viewport", "marquee"}:
        target = TargetTag(item["html"])
        operations, reason = special_fix(rule, selector, target.tag, target.attributes, rule_context or {})
        if rule in {"region", "landmark-one-main"} and (rule_context or {}).get("main"):
            proposal["needs_review"] = False
        return {**proposal, "operations": operations, "reason": reason}
    elif rule.startswith("html-"):
        attr, value = "lang", guess_language(visible_text)
        proposal["unconfirmed"] = True
        proposal["reason"] = "Confirm the language guess based on the dominant script in visible text."
    elif bucket == 2:
        attr = "alt"
        value = label_hint(TargetTag(item["html"]).attributes.get("title")) or "Describe this image’s purpose"
    else:
        target = TargetTag(item["html"])
        attrs = target.attributes
        attr = "aria-label"
        hints = [
            label_hint(attrs.get("placeholder")),
            label_hint(attrs.get("title")),
            (rule_context or {}).get("link_name") if rule == "link-name" else None,
            label_hint(attrs.get("name"), identifier=True),
            label_hint(attrs.get("id"), identifier=True),
            label_hint(nearby),
        ]
        value = next((hint for hint in hints if hint), None)
        if value is None and llm is not None:
            value = label_hint(llm.suggest(target.tag, nearby))
            if value:
                proposal["source"] = "llm"
        if not value:
            proposal["reason"] = "The element has no clear name hints. A person must supply a name."

    if value:
        proposal["operations"] = [{"selector": selector, "op": "set_attr", "attr": attr, "value": value}]
    return proposal
