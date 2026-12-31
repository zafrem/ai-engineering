#!/usr/bin/env python3
"""Check blog posts written in Markdown and upload them to WordPress as drafts. Standard library only.

  blog.py check <slug>|--all
  blog.py blocks <slug> <language>          # the WordPress blocks, without sending anything
  blog.py draft <slug> <language> [--yes]   # dry run without --yes; never publishes

The blog folder is chosen with server/blog_setup.py, or BLOG_ROOT. Its blog.json holds the settings.
The application password is read from the environment variable named there, never from a file.
"""
import base64
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\ufeff]")
BLOCK_START = re.compile(r"^(#{1,6} |```|>|\||- |\d+\. |!\[|\[TOC\]\s*$|---\s*$)")


def root():
    folder = os.environ.get("BLOG_ROOT")
    if not folder:
        home = os.environ.get("TASKS_HOME", os.path.expanduser("~/.ai-tasks"))
        try:
            with open(os.path.join(home, "blog.json"), encoding="utf-8") as f:
                folder = json.load(f).get("root")
        except FileNotFoundError:
            pass
    if not folder or not os.path.isdir(os.path.join(folder, "posts")):
        raise ValueError("no blog folder: run server/blog_setup.py use <folder>")
    return folder


def settings():
    with open(os.path.join(root(), "blog.json"), encoding="utf-8") as f:
        return json.load(f)


def languages_of(slug):
    if not SLUG.match(slug):
        raise ValueError(f"the slug {slug!r} must be lower-case letters, digits and hyphens")
    folder = os.path.join(root(), "posts", slug)
    if not os.path.isdir(folder):
        raise ValueError(f"no post folder {folder}")
    return sorted(m.group(1) for n in os.listdir(folder) if (m := re.match(r"^post\.([a-z]{2})\.md$", n)))


def read(slug, language):
    """(front matter, body) of one post file."""
    if language not in languages_of(slug):
        raise ValueError(f"posts/{slug}/post.{language}.md does not exist")
    with open(os.path.join(root(), "posts", slug, f"post.{language}.md"), encoding="utf-8") as f:
        text = f.read().replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise ValueError(f"post.{language}.md must start with a --- front matter block")
    meta = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()
    return meta, m.group(2).strip()


def inline(text):
    codes = []

    def keep(m):
        codes.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"

    text = html.escape(re.sub(r"`([^`]+)`", keep, text.replace("\x00", "")))

    def link(m):
        url = m.group(2)
        ok = url.startswith(("https://", "http://", "#", "/", "mailto:"))
        return f'<a href="{url}">{m.group(1)}</a>' if ok else m.group(1)

    text = re.sub(r"\[([^\]]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)", link, text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*\s][^*]*)\*(?!\*)", r"<em>\1</em>", text)
    return re.sub("\x00(\\d+)\x00", lambda m: codes[int(m.group(1))], text)


def anchor(title, used):
    base = re.sub(r"[^\w]+", "-", title.lower()).strip("-") or "section"
    name, n = base, 2
    while name in used:
        name, n = f"{base}-{n}", n + 1
    used.add(name)
    return name


def parse(body):
    """Markdown subset to a list of (kind, value)."""
    lines, out, i = body.split("\n"), [], 0

    def take(pattern):
        nonlocal i
        got = []
        while i < len(lines) and re.match(pattern, lines[i]):
            got.append(lines[i])
            i += 1
        return got

    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.startswith("```"):
            i += 1
            code = []
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            if i == len(lines):
                raise ValueError("a ``` code block is not closed")
            i += 1
            out.append(("code", "\n".join(code)))
        elif m := re.match(r"^(#{1,6}) +(.+?)\s*$", line):
            out.append(("heading", (len(m.group(1)), m.group(2))))
            i += 1
        elif re.match(r"^\[TOC\]\s*$", line):
            out.append(("toc", None))
            i += 1
        elif re.match(r"^---\s*$", line):
            out.append(("separator", None))
            i += 1
        elif m := re.match(r"^!\[([^\]]*)\]\((\S+)\)\s*$", line):
            out.append(("image", (m.group(1), m.group(2))))
            i += 1
        elif line.startswith(">"):
            out.append(("quote", " ".join(x.lstrip("> ") for x in take(r"^>"))))
        elif line.startswith("|"):
            rows = [[c.strip() for c in x.strip().strip("|").split("|")] for x in take(r"^\|")]
            out.append(("table", [r for r in rows if not all(re.match(r"^:?-+:?$", c) for c in r)]))
        elif line.startswith("- "):
            out.append(("list", (False, [x[2:] for x in take(r"^- ")])))
        elif re.match(r"^\d+\. ", line):
            out.append(("list", (True, [re.sub(r"^\d+\. ", "", x) for x in take(r"^\d+\. ")])))
        else:
            paragraph = [line]
            i += 1
            while i < len(lines) and lines[i].strip() and not BLOCK_START.match(lines[i]):
                paragraph.append(lines[i])
                i += 1
            out.append(("paragraph", " ".join(x.strip() for x in paragraph)))
    return out


def _block(name, inner, attrs=None):
    extra = ""
    if attrs:                                       # escaped as WordPress does, so text cannot end the comment
        extra = json.dumps(attrs, ensure_ascii=False, separators=(",", ":")).replace('\\"', "\\u0022")
        for raw, safe in (("--", "\\u002d\\u002d"), ("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026")):
            extra = extra.replace(raw, safe)
        extra = " " + extra
    return f"<!-- wp:{name}{extra} -->\n{inner}\n<!-- /wp:{name} -->"


def _list(ordered, items):
    tag = "ol" if ordered else "ul"
    inner = "".join(_block("list-item", f"<li>{x}</li>") for x in items)
    return _block("list", f'<{tag} class="wp-block-list">{inner}</{tag}>', {"ordered": True} if ordered else None)


def _rank_math_toc(anchors, title):
    """The table of contents block of the Rank Math plugin: ## headings with ### nested under them."""
    listed = [(level, name, text) for level, name, text in anchors if level in (2, 3)]
    headings = [{"key": str(uuid.uuid5(uuid.NAMESPACE_URL, name)), "content": text, "level": level,
                 "link": "#" + name, "disable": False, "isUpdated": False, "isGeneratedLink": True}
                for level, name, text in listed]
    tree = []
    for level, name, text in listed:
        item = (f'<a href="#{name}">{html.escape(text)}</a>', [])
        (tree[-1][1] if level == 3 and tree else tree).append(item)

    def ul(items):
        return "<ul>" + "".join(f'<li class="">{a}{ul(sub) if sub else ""}</li>' for a, sub in items) + "</ul>"

    attrs = {**({"title": title} if title else {}), "headings": headings, "listStyle": "ul"}
    inner = (f'<div class="wp-block-rank-math-toc-block" id="rank-math-toc"><h2>{html.escape(title or "Table of Contents")}'
             f"</h2><nav>{ul(tree)}</nav></div>")
    return _block("rank-math/toc-block", inner, attrs)


def blocks(body, toc="", toc_title=""):
    """WordPress block markup. toc="rank-math" writes that plugin's block for [TOC]."""
    parts, used, anchors = parse(body), set(), []
    for kind, value in parts:
        if kind == "heading":
            anchors.append((value[0], anchor(value[1], used), value[1]))
    out, headings = [], iter(anchors)
    for kind, value in parts:
        if kind == "heading":
            level, name, title = next(headings)
            out.append(_block("heading", f'<h{level} class="wp-block-heading" id="{name}">{inline(title)}</h{level}>',
                              {**({"level": level} if level != 2 else {}), "anchor": name}))
        elif kind == "paragraph":
            out.append(_block("paragraph", f"<p>{inline(value)}</p>"))
        elif kind == "code":
            out.append(_block("code", f'<pre class="wp-block-code"><code>{html.escape(value)}</code></pre>'))
        elif kind == "list":
            out.append(_list(value[0], [inline(x) for x in value[1]]))
        elif kind == "toc" and toc == "rank-math":
            out.append(_rank_math_toc(anchors, toc_title))
        elif kind == "toc":
            out.append(_list(False, [f'<a href="#{n}">{inline(t)}</a>' for level, n, t in anchors if level == 2]))
        elif kind == "quote":
            out.append(_block("quote", f'<blockquote class="wp-block-quote">{_block("paragraph", f"<p>{inline(value)}</p>")}</blockquote>'))
        elif kind == "table" and value:
            head = "".join(f"<th>{inline(c)}</th>" for c in value[0])
            rows = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in value[1:])
            out.append(_block("table", f'<figure class="wp-block-table"><table><thead><tr>{head}</tr></thead>'
                                       f"<tbody>{rows}</tbody></table></figure>"))
        elif kind == "image":
            alt, url = value
            out.append(_block("image", f'<figure class="wp-block-image"><img src="{html.escape(url)}" '
                                       f'alt="{html.escape(alt)}"/></figure>'))
        elif kind == "separator":
            out.append(_block("separator", '<hr class="wp-block-separator has-alpha-channel-opacity"/>'))
    return "\n\n".join(out) + "\n"


def markup(conf, language, body):
    return blocks(body, conf.get("toc", ""), conf.get("languages", {}).get(language, {}).get("toc_title", ""))


def check(slug):
    """Problems of every language file of a post."""
    conf, problems = settings(), []
    found = languages_of(slug)
    if not found:
        return [f"{slug}: no post.<language>.md file"]
    if conf.get("require_all_languages"):
        problems += [f"{slug}: post.{x}.md is missing" for x in conf.get("languages", {}) if x not in found]
    for language in found:
        where = f"{slug}/post.{language}.md"
        try:
            meta, body = read(slug, language)
            parts = parse(body)
        except ValueError as ex:
            problems.append(f"{where}: {ex}")
            continue
        rule = conf.get("languages", {}).get(language)
        if rule is None:
            problems.append(f"{where}: language {language} is not in blog.json")
            continue
        add = lambda text: problems.append(f"{where}: {text}")
        for key in ("title", "keyword", "excerpt"):
            if not meta.get(key):
                add(f"front matter needs {key}:")
        first = next((v for k, v in parts if k == "paragraph"), "")
        sentence = re.split(r"(?<=[.!?])\s", re.sub(r"[*`]", "", first))[0]
        if meta.get("keyword") and meta["keyword"].lower() not in sentence.lower():
            add("the first sentence does not contain the keyword")
        if not any(k == "heading" and v[0] == 2 for k, v in parts):
            add("needs at least one ## section")
        if any(k == "heading" and v[0] == 1 for k, v in parts):
            add("do not use # in the body; the title is the H1")
        if len(body) < rule.get("min_chars", 0):
            add(f"too short: {len(body)} of {rule['min_chars']} characters")
        links = len(re.findall(r"(?<!!)\[[^\]]+\]\(https?://", body))
        if links < conf.get("min_external_links", 0):
            add(f"needs {conf['min_external_links']} external link(s), has {links}")
        text = f"{meta.get('title', '')}\n{body}"
        for word in conf.get("avoid_words", []):
            if word.lower() in text.lower():
                add(f"avoid the word {word!r}")
        if ZERO_WIDTH.search(text):
            add("contains invisible zero-width characters")
        for kind, value in parts:
            if kind == "image" and (not value[0].strip() or not value[1].startswith("https://")):
                add(f"the image {value[1]} needs an https URL and a description")
        for key in ("tags", "categories", "featured_media"):
            try:
                _numbers(meta.get(key, ""))
            except ValueError:
                add(f"{key}: must be ids (numbers) separated by commas")
        if meta.get("slug") and not SLUG.match(meta["slug"]):
            add("slug: must be lower-case letters, digits and hyphens")
    return problems


def _numbers(text):
    return [int(x) for x in str(text).split(",") if x.strip()]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):              # the password must not follow a redirect elsewhere
        return None


def request(conf, method, path, params=None, body=None):
    site = conf["site"].rstrip("/")
    url = urllib.parse.urlsplit(site)
    if url.scheme != "https" and url.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("site must start with https://")
    name = conf.get("password_env", "WP_APP_PASSWORD")
    password = os.environ.get(name)
    if not password:
        raise ValueError(f"set the environment variable {name} to your WordPress application password")
    headers = {"Authorization": "Basic " + base64.b64encode(f"{conf['username']}:{password}".encode()).decode()}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    full = f"{site}/wp-json/wp/v2{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    try:
        with urllib.request.build_opener(_NoRedirect).open(
                urllib.request.Request(full, data=data, headers=headers, method=method), timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as ex:
        raise ValueError(f"WordPress answered {ex.code}: {ex.read().decode(errors='replace')[:300]}")
    except urllib.error.URLError as ex:
        raise ValueError(f"cannot reach the site: {ex.reason}")


def draft(slug, language, yes=False):
    """Creates or updates the draft with this slug. Returns what happened, as text."""
    problems = [p for p in check(slug)]
    if problems:
        raise ValueError("fix these first:\n" + "\n".join(problems))
    conf, (meta, body) = settings(), read(slug, language)
    # one WordPress slug per language, so the two posts do not take each other's
    wp_slug = meta.get("slug") or (slug if language == next(iter(conf["languages"])) else f"{slug}-{language}")
    found = request(conf, "GET", "/posts", {"slug": wp_slug, "status": "publish,future,draft,pending,private",
                                            "context": "edit"})
    if any(p["status"] != "draft" for p in found) or len(found) > 1:
        raise ValueError(f"'{wp_slug}' is already " + ", ".join(p["status"] for p in found) + "; edit it in WordPress")
    action = f"update draft {found[0]['id']}" if found else "create a draft"
    if not yes:
        return f"dry run: would {action} '{meta['title']}' ({wp_slug}) on {conf['site']}. Add --yes"
    post = {"title": meta["title"], "slug": wp_slug, "status": "draft", "excerpt": meta["excerpt"],
            "content": markup(conf, language, body)}
    if _numbers(meta.get("featured_media", "")):
        post["featured_media"] = _numbers(meta["featured_media"])[0]
    labels = {"categories": _numbers(meta.get("categories", "")) or conf["languages"][language].get("categories", []),
              "tags": _numbers(meta.get("tags", ""))}
    if found:
        saved = request(conf, "POST", f"/posts/{found[0]['id']}", body={**post, **labels})
    else:                                           # tags after the category has set the language
        saved = request(conf, "POST", "/posts", body={**post, "categories": labels["categories"]})
        if labels["tags"] or labels["categories"]:
            saved = request(conf, "POST", f"/posts/{saved['id']}", body=labels)
    message = f"saved draft {saved['id']}: {saved.get('link', '')}"
    for key, wanted in labels.items():
        if wanted and sorted(saved.get(key, [])) != sorted(wanted):
            message += f"\nwarning: WordPress set {key} {saved.get(key)}, you asked for {wanted}"
    return message


def main(argv):
    try:
        if len(argv) == 2 and argv[0] == "check":
            slugs = [argv[1]]
            if argv[1] == "--all":
                posts = os.path.join(root(), "posts")
                slugs = sorted(n for n in os.listdir(posts) if os.path.isdir(os.path.join(posts, n)))
            problems = [p for s in slugs for p in check(s)]
            print("\n".join(problems) or "ok")
            return 1 if problems else 0
        if len(argv) == 3 and argv[0] == "blocks":
            print(markup(settings(), argv[2], read(argv[1], argv[2])[1]), end="")
        elif argv[:1] == ["draft"] and len(argv) in (3, 4) and argv[3:] in ([], ["--yes"]):
            print(draft(argv[1], argv[2], bool(argv[3:])))
        else:
            print(__doc__)
            return 2
    except (ValueError, OSError, KeyError) as ex:
        print(ex)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
