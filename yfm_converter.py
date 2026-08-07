import re

# -----------------------------------------------------------------------------
# Constants
# -----------------------------------------------------------------------------

_NOTE_TYPES = {
    "info": "NOTE",
    "tip": "TIP",
    "important": "IMPORTANT",
    "warning": "WARNING",
    "alert": "CAUTION",
    "danger": "CAUTION",
}

# -----------------------------------------------------------------------------
# Main entry point
# -----------------------------------------------------------------------------

def convert_yfm_to_gfm(text: str) -> str:
    """Convert YFM (Yandex Flavored Markdown) into GFM (GitHub Flavored Markdown).

    Implements the syntax described under ``docs/ru/syntax``: multiline tables,
    notes, cuts, list tabs / accordion / dropdown / radio, images, videos, files,
    code fences, variables, popups and assorted inline formatting and attributes.
    """
    if not text:
        return text

    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # Block-level constructs first. Their inner content is left as raw text
    # inside the produced wrappers, so the later whole-document passes still
    # convert nested YFM constructs where meaningful.
    text = _convert_multiline_tables(text)
    text = _convert_notes(text)
    text = _convert_cuts(text)
    text = _convert_list_tabs(text)

    # Remaining structural tags we cannot meaningfully render in GFM
    # (conditionals, loops, includes).
    text = _strip_structural_tags(text)

    # Code fences: drop non-language keywords from the info string.
    text = _strip_code_fence_options(text)

    # Media: images / videos / files.
    text = _convert_media(text)

    # Inline formatting (code spans and fences are shielded first so the generic
    # inline transforms do not mangle them).
    text = _convert_inline(text)

    return text.strip() + "\n"


# -----------------------------------------------------------------------------
# Multiline tables (#| ... |#)
# -----------------------------------------------------------------------------

def _convert_multiline_tables(text: str) -> str:
    out = []
    i = 0
    n = len(text)
    while True:
        open_idx = text.find("#|", i)
        if open_idx == -1:
            out.append(text[i:])
            break
        # Scan forward counting "#|" opens and "|#" closes so nested tables work.
        depth = 1
        j = open_idx + 2
        while depth and j < n:
            nxt_open = text.find("#|", j)
            nxt_close = text.find("|#", j)
            if nxt_close == -1:
                break
            if nxt_open != -1 and nxt_open < nxt_close:
                depth += 1
                j = nxt_open + 2
            else:
                depth -= 1
                j = nxt_close + 2
        out.append(text[i:open_idx])
        block = text[open_idx:j]
        if depth == 0:
            out.append(_render_multiline_table(block))
        else:
            out.append(block)
            break
        i = j
    return "".join(out)


def _render_multiline_table(block: str) -> str:
    inner = block[2:-2]  # strip "#|" and "|#"

    # Table-level attributes -> header-rows handling (kept for completeness but
    # GFM marks only the first row as header anyway).
    _ = re.search(r"^\s*\|:\s*\{([^}]*)\}", inner, re.MULTILINE)

    # Drop table-level attribute lines: |:{ ... }.
    inner = re.sub(r"(?m)^\s*\|:\s*\{[^}]*\}\s*$", "", inner)

    # Split into rows on the row delimiter "||". A row's cells are separated by
    # a single "|" token.
    segments = [s for s in inner.split("||") if s.strip()]
    rows = []
    for seg in segments:
        cell_values = []
        for c in seg.strip("\n").split("|"):
            cleaned = _clean_cell(c)
            if cleaned is not None:
                cell_values.append(cleaned)
        if cell_values:
            rows.append(cell_values)

    if not rows:
        return block

    max_cols = max(len(r) for r in rows)
    for row in rows:
        while len(row) < max_cols:
            row.append("&nbsp;")

    header = "| " + " | ".join(rows[0]) + " |"
    sep = "| " + " | ".join(["---"] * max_cols) + " |"
    body = ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join([header, sep] + body)


def _clean_cell(cell: str):
    """Normalise a single table cell. Returns ``None`` for row/col span markers
    (so the caller can drop them), otherwise a GFM-safe single-line cell."""
    cell = re.sub(r":\{[^}]*\}", "", cell)          # ::{...} alignment attributes
    cell = re.sub(r"\{[^}]*\}", "", cell)             # {style=...} {class=...}
    cell = cell.strip()
    if cell in ("^", ">"):
        return None
    if cell == r"\^":
        cell = "^"
    if cell == r"\>":
        cell = "&gt;"
    cell = re.sub(r"\s*\n\s*", " ", cell).strip()    # collapse internal newlines
    cell = cell.replace("|", "&#124;")
    return cell or "&nbsp;"


# -----------------------------------------------------------------------------
# Notes ({% note type %} ... {% endnote %}) -> GitHub alerts.
# -----------------------------------------------------------------------------

def _convert_notes(text: str) -> str:
    pattern = re.compile(
        r"{%\s*note\s+([a-zA-Z]+)"          # type
        r"(?:\s+\"([^\"]*)\")?"              # optional custom title
        r"\s*%}(.*?){%\s*endnote\s*%}",
        re.DOTALL,
    )

    def repl(m):
        typ = m.group(1).lower()
        title = (m.group(2) or "").strip()
        content = m.group(3).strip("\n")
        gh_type = _NOTE_TYPES.get(typ, "NOTE")

        block = ["> [!{}]".format(gh_type)]
        if title:
            block.append("> " + title)
        for ln in content.split("\n"):
            block.append("> " + ln if ln.strip() else ">")
        return "\n".join(block)

    return pattern.sub(repl, text)


# ---------------------------------------------------------------------------
# Cuts ({% cut "title" %} ... {% endcut %}) -> <details>.
# ---------------------------------------------------------------------------

_CUT_OPEN_RE = re.compile(r"{%\s*cut\b([^%]*)%}(?:\s*\{[^}]*\})?\s*$")
_CUT_CLOSE_RE = re.compile(r"{%\s*endcut\s*%}")


def _convert_cuts(text: str) -> str:
    lines = text.split("\n")
    out = []
    i = 0
    while i < len(lines):
        m = _CUT_OPEN_RE.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue

        title = _cut_title(m.group(1))
        i += 1
        content = []
        depth = 1
        while i < len(lines):
            if _CUT_OPEN_RE.search(lines[i]):
                depth += 1
            if _CUT_CLOSE_RE.search(lines[i]):
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            content.append(lines[i])
            i += 1

        inner = _convert_cuts("\n".join(content)).strip()
        inner = _indent(inner, "  ")
        out.append("<details>\n<summary>%s</summary>\n%s\n</details>" % (title, inner))
    return "\n".join(out)


def _cut_title(payload: str) -> str:
    m = re.search(r"\"([^\"]*)\"", payload)
    return m.group(1) if m else (payload or "Подробнее").strip()


# ---------------------------------------------------------------------------
# list of lists ({% list tabs %}) / accordion / dropdown / radio.
# ---------------------------------------------------------------------------

_LIST_OPEN_RE = re.compile(r"{%\s*list\s+tabs\b[^%]*%}")
_LIST_CLOSE_RE = re.compile(r"{%\s*endlist\s*%}")


def _convert_list_tabs(text: str) -> str:
    lines = text.split("\n")
    out = []
    i = 0
    while i < len(lines):
        if not _LIST_OPEN_RE.search(lines[i]):
            out.append(lines[i])
            i += 1
            continue

        i += 1
        content = []
        depth = 1
        while i < len(lines):
            if _LIST_OPEN_RE.search(lines[i]):
                depth += 1
            if _LIST_CLOSE_RE.search(lines[i]):
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            content.append(lines[i])
            i += 1

        blocks = []
        for name, body in _split_tabs(content):
            blocks.append("**" + name.strip() + "**")
            body_str = _convert_list_tabs("\n".join(body))
            body_str = _convert_notes(body_str).strip("\n")
            if body_str.strip():
                blocks.append(_indent(body_str, "  "))
        out.append("\n\n".join(blocks))
    return "\n".join(out)


def _split_tabs(content):
    """Split tab content into (name, body-lines) pairs.

    Items look like ``- Name`` followed by a 2-space-indented body, with blank
    lines between items.
    """
    items = []
    name = None
    body = []
    for ln in content:
        if re.match(r"^\s*[-*+]\s", ln) and not ln.startswith("  "):
            if name is not None:
                items.append((name, body))
            name = ln.lstrip()[2:].strip()
            body = []
        elif name is not None:
            if ln.startswith("  "):
                body.append(ln[2:])
            elif not ln.strip():
                body.append("")
            else:
                body.append(ln)
    if name is not None:
        items.append((name, body))
    return items


# ---------------------------------------------------------------------------
# Structural tags (includes / conditionals / loops) - drop them.
# ---------------------------------------------------------------------------

_STRUCT_RE = re.compile(
    r"{%\s*(?:if|else|elsif|endif|for|endfor)\b[^%]*%}"
    r"|{%\s*(?:include|toc)\b[^%]*%}",
    re.DOTALL,
)


def _strip_structural_tags(text: str) -> str:
    return _STRUCT_RE.sub("", text)


# ---------------------------------------------------------------------------
# Code fences: keep only the language token in the info string.
# ---------------------------------------------------------------------------

_FENCE_LINE_RE = re.compile(r"^(?P<fence>`{3,})[ \t]*(?P<info>[^\n]*)$", re.MULTILINE)


def _strip_code_fence_options(text: str) -> str:
    def repl(m):
        info = re.sub(r"showLineNumbers\b", " ", m.group("info"))
        info = re.sub(r"wrap\b", " ", info)
        info = re.sub(r"prompt\s*=\s*\"[^\"]*\"", " ", info)
        info = re.sub(r"\s+", " ", info).strip()
        tokens = info.split()
        lang = tokens[0] if tokens else ""
        return m.group("fence") + ((" " + lang) if lang else "")
    return _FENCE_LINE_RE.sub(repl, text)


# ---------------------------------------------------------------------------
# Media: images / videos / files.
# ---------------------------------------------------------------------------

def _convert_media(text: str) -> str:
    # Drop trailing attribute blocks on images: {width=... height=...}{inline=...}
    text = re.sub(r"(!\[[^\]]*\]\([^)]*\))\s*\{[^}]*\}", r"\1", text)
    # Remove legacy size suffixes written inside the image URL, e.g.
    # "…mindmap4.jpg =x700" or "…image.png =700x500" (see media.md).
    text = re.sub(_IMG_SIZE_RE, _strip_img_size, text)
    # Video embeds: @[host](url) or @[](url) -> markdown link.
    text = re.sub(r"@\[([^\]]*)\]\(([^)\s]+)\)", _video_repl, text)
    # File embeds: {% file src="..." name="..." %} -> [name](src).
    text = re.sub(
        r"{%\s*file\s+src=\"([^\"]+)\"(?:\s+name=\"([^\"]*)\")?\s*%}",
        _file_repl,
        text,
    )
    return text


_IMG_SIZE_RE = re.compile(r"(!\[[^\]]*\]\()([^)]*?)(\s+=\s*(?:[0-9]+(?:x[0-9]+)?|x[0-9]+))\s*(\")?(\))")


def _strip_img_size(m):
    return m.group(1) + m.group(2) + (m.group(4) or "") + m.group(5)


def _video_repl(m):
    host = m.group(1) or "video"
    return "[%s](%s)" % (host, m.group(2))


def _file_repl(m):
    src = m.group(1)
    name = m.group(2) or src
    return "[%s](%s)" % (name, src)


# ---------------------------------------------------------------------------
# Inline formatting, with code shielding.
# ---------------------------------------------------------------------------

def _convert_inline(text: str) -> str:
    placeholders = {}

    def _protect(m):
        block = m.group(0)
        key = "\x00C%d\x00" % len(placeholders)
        placeholders[key] = block
        return key

    # Shield fully-fenced code blocks (opening and closing fence + contents).
    text = _protect_fenced(text, placeholders)
    # Shield inline code spans.
    text = re.sub(r"`[^`\n]+`", _protect, text)

    text = _apply_inline(text)

    for key, block in placeholders.items():
        text = text.replace(key, block)
    return text


def _protect_fenced(text, placeholders):
    lines = text.split("\n")
    out = []
    stack = None
    for line in lines:
        m = _FENCE_LINE_RE.match(line)
        if stack is not None:
            # Inside a fenced block.
            stack.append(line)
            if m:
                key = "\x00C%d\x00" % len(placeholders)
                placeholders[key] = "\n".join(stack)
                out.append(key)
                stack = None
        elif m:
            stack = [line]
        else:
            out.append(line)
    if stack is not None:
        out.extend(stack)
    return "\n".join(out)


def _apply_inline(t: str) -> str:
    # Heading anchors: "## Heading {#anchor}" -> "## Heading".
    t = re.sub(r"(?m)^(#{1,6}\s+[^\n]*?)\s+\{#[^}]*\}\s*$", r"\1", t)
    # Superscript: text^...^
    t = re.sub(r"\^([^^\n]+?)\^", r"<sup>\1</sup>", t)
    # YFM monospace: ##text## -> `text`.
    t = re.sub(r"##([^#\n]+?)##", r"`\1`", t)
    # Colored text {red}(Text) -> Text (no color support in GFM).
    t = re.sub(r"\{[a-zA-Z0-9_-]+\}\(([^()\n]+)\)", r"\1", t)
    # Underline ++text++ -> <u>text</u>, helpfull for emphasis.
    t = re.sub(r"\+\+([^+\n]+?)\+\+", r"<u>\1</u>", t)
    # Subscript H~2~O -> <sub>2</sub>.
    t = re.sub(r"~([^~\n]+)~", r"<sub>\1</sub>", t)
    # Link attributes {target=_blank} etc. -> drop them.
    t = re.sub(r"(\[[^\]]*\]\([^)]*\))\s*\{[^}]*\}", r"\1", t)
    # {#T} auto-title link: [{#T}](path.md#anchor) -> [anchor](path.md#anchor)
    # (approximated; GFM cannot resolve the target heading title).
    t = re.sub(
        r"\[\{\s*#\s*T\s*\}\]\(([^)#]+?)(?:#([^)]*))?\)",
        _autotitle_repl,
        t,
    )
    # Any remaining {#T} with no usable target is dropped.
    t = re.sub(r"\{\s*#\s*T\s*\}", "", t)
    # "not_var" prefix (means: don't substitute this variable) -> remove.
    t = re.sub(r"not_var", "", t)
    # Term popups: [term](*key) -> [term].
    t = re.sub(r"\[([^\]]*)\]\(\*[^)]*\)", r"\1", t)
    return t


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------

def _autotitle_repl(m):
    """Build a markdown link for a ``{#T}`` link using the target's anchor or
    file stem as the display text."""
    path = m.group(1)
    anchor = m.group(2)
    label = anchor or path.split("/")[-1]
    label = re.sub(r"\.md$", "", label)
    url = path + ("#" + anchor if anchor else "")
    return "[{}]({})".format(label, url)


def _indent(block: str, prefix: str) -> str:
    return "\n".join(prefix + ln if ln.strip() else ln for ln in block.split("\n"))