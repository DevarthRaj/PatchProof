import re

# Restrict CSS operations to colors that can be compared in sRGB.
RGB = re.compile(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)")


def text_color(foreground, background):
    match_fg = RGB.fullmatch(foreground or "")
    match_bg = RGB.fullmatch(background or "")
    if not match_fg or not match_bg:
        return None
    fg, bg = (tuple(map(int, match.groups())) for match in (match_fg, match_bg))

    def luminance(rgb):
        channels = [value / 255 for value in rgb]
        linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4 for value in channels]
        return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))

    bg_luminance = luminance(bg)

    def contrast(color):
        low, high = sorted((luminance(color), bg_luminance))
        return (high + .05) / (low + .05)

    if contrast(fg) >= 4.5:
        return None
    for step in range(1, 257):
        for end in (0, 255):
            candidate = tuple(round(channel + (end - channel) * step / 256) for channel in fg)
            if contrast(candidate) >= 4.52:
                return "#{:02x}{:02x}{:02x}".format(*candidate)
    return None


def viewport_content(value):
    segments = re.split(r"[,;]", value or "")
    kept = []
    for segment in segments:
        key, _, raw = segment.strip().partition("=")
        key = key.strip().lower()
        if key == "user-scalable" and raw.strip().lower() in {"no", "0", "0.0"}:
            continue
        if key == "maximum-scale":
            try:
                if float(raw) < 2:
                    continue
            except ValueError:
                pass
        if segment.strip():
            kept.append(segment.strip())
    output = ", ".join(kept)
    return output if len(kept) < len([s for s in segments if s.strip()]) else None


def special_fix(rule, selector, tag, attributes, context):
    def attr(name, value, target=selector):
        return {"selector": target, "op": "set_attr", "attr": name, "value": value}

    if rule == "marquee" and tag == "marquee":
        return ([{"selector": selector, "op": "static_banner", "attr": "tag", "value": "div"}],
                "Keep the banner text and links in their original order.")
    if rule == "color-contrast":
        value = text_color(context.get("foreground"), context.get("background"))
        return ([{"selector": selector, "op": "placeholder_color" if context.get("placeholder") else "set_style", "attr": "color", "value": value}] if value else [],
                "Review the adjusted text color against the site's design and other interactive states." if value
                else "The measured color pair already meets the contrast threshold. Check the reported visual state."
                if RGB.fullmatch(context.get("foreground") or "") and RGB.fullmatch(context.get("background") or "")
                else "A solid text and background color could not be established for this element.")
    if rule == "meta-viewport":
        content = viewport_content(attributes.get("content")) if tag == "meta" else None
        return ([attr("content", content)] if content is not None else [], "Keep the existing viewport settings that allow zoom.")
    if rule == "tabindex":
        return ([attr("tabindex", "0")] if context.get("native_focus") else [],
                "Check that the natural keyboard order follows the intended task.")
    if rule == "landmark-one-main" or rule == "region" and context.get("main"):
        main = context.get("main")
        return ([attr("role", "main", main)] if main else [],
                "Identify the intended main content area before assigning a main landmark." if not main
                else "Confirm that this explicitly named container represents the main content.")
    if rule == "page-has-heading-one":
        heading = context.get("heading")
        return ([attr("role", "heading", heading), attr("aria-level", "1", heading)] if heading else [],
                "Confirm that this explicitly marked title is the page's main heading." if heading
                else "The page has no single explicitly marked heading to use as its title.")
    region = context.get("region_title")
    return ([attr("role", "region"), attr("aria-labelledby", region)] if region else [],
            "A named section needs a clear purpose before it should be exposed as a landmark.")
