"""Stdlib markdown renderer for digest content, with hoverable citations.

converts the persisted digest markdown (headings, lists, inline formatting,
links, code, blockquotes, hr) into HTML, and turns in-range `[n]` citation
markers into focusable `<sup class="citation">` elements that carry the
source's url, domain, title, author and bias in data attributes for the
frontend's hover tooltip and click-through modal.

All text passes through html.escape first, so article-derived content cannot
inject markup (XSS-safe by construction).
"""

import html as _html
import re

# Matches only [n]/[ n ] spans so out-of-range numbers can be stripped;
# non-numeric bracketed text (e.g. [beta]) is left untouched.
_CITATION_MARKER_RE = re.compile(r"\[\s*(\d+)\s*\]")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE_RE = re.compile(r"^```(\w*)\s*$")
_HR_RE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")
_UL_RE = re.compile(r"^[-*+]\s+(.*)$")
_OL_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_INLINE_RE = re.compile(
    r"(`[^`]+`"                     # code
    r"|!\[[^\]]*\]\([^)\s]+\)"      # image (rendered as link text)
    r"|\[[^\]]+\]\([^)\s]+\)"       # link
    r"|\*\*\S(?:.*?\S)?\*\*"        # bold
    r"|\*\S(?:.*?\S)?\*"            # bold (single-star)
    r"|__\S(?:.*?__)?__"            # bold (underscore)
    r"|\*[^*\s][^*]*\*"             # italic
    r"|_[^_\s][^_]*_)"              # italic (underscore)
)


def _escape(text: str) -> str:
    return _html.escape(text, quote=True)


def _render_inline(text: str) -> str:
    """Escape first, then apply inline markdown to the escaped text.

    Citation markers are converted to hoverable <sup> elements carrying the
    source's title/domain and bias; out-of-range markers are stripped.
    """
    out = []
    pos = 0
    for m in _CITATION_MARKER_RE.finditer(text):
        n = int(m.group(1))
        # Text before the marker is always emitted (escaped); the marker
        # itself becomes a <sup> only when in range, else it is dropped.
        out.append(_escape(text[pos:m.start()]))
        if 1 <= n <= len(SOURCES_PLACEHOLDER[0]):
            out.append(_citation_sup(n))
        pos = m.end()
    out.append(_escape(text[pos:]))
    joined = "".join(out)

    def _inline_sub(match):
        token = match.group(0)
        return _render_inline_token(token)

    return _INLINE_RE.sub(_inline_sub, joined)


# Threaded through module state to keep the public signature small; set by
# render_summary_html before conversion.
SOURCES_PLACEHOLDER = [[]]


def _citation_sup(n: int) -> str:
    sources = SOURCES_PLACEHOLDER[0]
    src = sources[n - 1] if 1 <= n <= len(sources) else {}
    domain = src.get("domain") or ""
    title = src.get("title") or domain
    bias = (src.get("bias") or {}).get("bias") or "unknown"
    factuality = (src.get("bias") or {}).get("media_bias_factuality_rating") or "unknown"
    author = src.get("author") or ""
    url = src.get("url") or ""
    # The frontend draws its own pointer-positioned tooltip and click modal
    # from the data attributes; no native title attribute so the two don't
    # stack.
    return (
        f'<sup class="citation" tabindex="0" data-cite="{n}" '
        f'data-domain="{_escape(domain)}" data-title="{_escape(title)}" '
        f'data-url="{_escape(url)}" data-author="{_escape(author)}" '
        f'data-bias="{_escape(bias)}" data-factuality="{_escape(factuality)}">'
        f'[{n}]</sup>'
    )


def _render_inline_token(token: str) -> str:
    if token.startswith("`"):
        return f"<code>{token[1:-1]}</code>"
    if token.startswith("!["):
        m = re.match(r"!\[([^\]]*)\]\(([^)\s]+)\)", token)
        label = m.group(1) or m.group(2)
        return f'<a href="{m.group(2)}" rel="noreferrer">{label}</a>'
    if token.startswith("["):
        m = re.match(r"\[([^\]]+)\]\(([^)\s]+)\)", token)
        return f'<a href="{m.group(2)}" rel="noreferrer">{m.group(1)}</a>'
    if token.startswith("**") or token.startswith("__"):
        return f"<strong>{token[2:-2]}</strong>"
    if token.startswith("*") or token.startswith("_"):
        return f"<em>{token[1:-1]}</em>"
    return token


def _list_items(lines, pattern):
    items = []
    for line in lines:
        m = pattern.match(line)
        items.append(m.group(1) if m else line.strip())
    return items


def _blocks(lines):
    out = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        fence = _FENCE_RE.match(line)
        if fence:
            lang = fence.group(1)
            i += 1
            code = []
            while i < n and not _FENCE_RE.match(lines[i]):
                code.append(_escape(lines[i]))
                i += 1
            i += 1  # closing fence
            cls = f' class="language-{_escape(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>{chr(10).join(code)}</code></pre>")
            continue

        heading = _HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            out.append(f"<h{level}>{_render_inline(heading.group(2))}</h{level}>")
            i += 1
            continue

        if _HR_RE.match(line):
            out.append("<hr>")
            i += 1
            continue

        if _UL_RE.match(line):
            items = []
            while i < n and _UL_RE.match(lines[i]):
                items.append(f"<li>{_render_inline(_list_items([lines[i]], _UL_RE)[0])}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue

        if _OL_RE.match(line):
            items = []
            while i < n and _OL_RE.match(lines[i]):
                items.append(f"<li>{_render_inline(_list_items([lines[i]], _OL_RE)[0])}</li>")
                i += 1
            out.append("<ol>" + "".join(items) + "</ol>")
            continue

        if line.lstrip().startswith(">"):
            quote = []
            while i < n and lines[i].lstrip().startswith(">"):
                quote.append(_render_inline(lines[i].lstrip()[1:].lstrip()))
                i += 1
            out.append(f"<blockquote><p>{'<br>'.join(quote)}</p></blockquote>")
            continue

        para = [line.strip()]
        i += 1
        while (
            i < n
            and lines[i].strip()
            and not _HEADING_RE.match(lines[i])
            and not _FENCE_RE.match(lines[i])
            and not _HR_RE.match(lines[i])
            and not _UL_RE.match(lines[i])
            and not _OL_RE.match(lines[i])
            and not lines[i].lstrip().startswith(">")
        ):
            para.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_render_inline(' '.join(para))}</p>")
    return out


def render_summary_html(content: str, sources_list: list) -> str:
    """Convert digest markdown to HTML with hoverable [n] citations.

    sources_list is the persisted summary sources; its 1-based order matches
    the citation numbers. Out-of-range markers are stripped. The stored
    markdown content is never modified.
    """
    SOURCES_PLACEHOLDER[0] = sources_list or []
    try:
        return "\n".join(_blocks((content or "").splitlines()))
    finally:
        SOURCES_PLACEHOLDER[0] = []