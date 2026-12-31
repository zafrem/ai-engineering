# Blog project

```
blog.json                  site address, user name, categories per language, checks
AGENTS.md                  writing rules for AI agents
posts/<slug>/post.en.md    one file per language (post.ko.md, ...)
```

`<tool>` below is `workers/blog/blog.py` in the ai-engineering repository.

## 1. Set up

1. Edit `blog.json`: `site`, `username`, and the category ids for each language.
2. In WordPress: Users → Profile → Application Passwords, create one.
3. In your terminal: `export WP_APP_PASSWORD="xxxx xxxx ..."`. Never put it in a file in this folder.

## 2. Write

Copy `posts/hello-world` to `posts/<your-slug>` and edit. The default post format:

```
---
title: The title
keyword: the main phrase
excerpt: One or two sentences for search results.
tags:
---
Opening paragraph. The first sentence contains the keyword: the problem, and who has it.

![What the picture shows](https://your-blog.example.com/wp-content/uploads/hero.png)

[TOC]

## Background
Why this matters, from your own experience.

## What I did
Steps, code, a table. Use ### for sub-sections.

## What I learned
Results, including what did not work.

## Wrap-up
Three lines the reader can act on.

## References
- [Source name](https://example.org/source)
```

Optional front matter: `tags:` and `categories:` (WordPress ids, comma separated; categories replace the
ones in `blog.json`), `slug:`, `featured_media:` (media id).
In `blog.json`, `"toc": "rank-math"` writes the Rank Math table of contents block, with `toc_title` per language.

Supported Markdown: `##` `###` headings, paragraphs, `-` and `1.` lists, fenced code, `>` quotes, tables,
`---`, images by URL, links, `**bold**`, `*italic*`, `` `code` ``, `[TOC]`.

## 3. Check and upload

```
python3 <tool> check <slug>          # format and rules
python3 <tool> blocks <slug> en      # the WordPress blocks it would send
python3 <tool> draft <slug> en       # dry run: says what it would do
python3 <tool> draft <slug> en --yes # create or update the draft
```

- Only drafts are created or updated. A post that is already published (or scheduled) is left alone.
- Run it again after editing: the same draft is updated, not duplicated.
- Images are not uploaded. Upload them in WordPress and use their URL.
- Bilingual plugins (for example Polylang): the language follows the category. Link the two posts in WordPress.

## Using it with tasks

Add this folder as a project with the test command `python3 <tool> check --all`, then create a task such as
"Write a post about …". The check runs in AI Verify.
