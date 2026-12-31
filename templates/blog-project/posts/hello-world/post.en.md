---
title: Hello world: how this blog is written
keyword: writing workflow
excerpt: A short example of the default post format.
tags:
---
This post shows the **writing workflow** used here: one Markdown file per language, checked before it is uploaded as a draft. Replace every section with your own text, and keep the order unless you have a reason to change it.

[TOC]

## Background

Posts written in a web editor are hard to review and compare. A plain text file in a repository keeps the history, lets an assistant help with the draft, and makes it easy to see what changed.

## What I did

1. Wrote the post as Markdown.
2. Ran the check.
3. Uploaded it as a draft and read it in WordPress.

```
python3 blog.py check hello-world
```

## What I learned

| Step | Result |
| --- | --- |
| Check | Missing keyword and links are found early |
| Draft | Nothing is public until you publish |

## Wrap-up

Start from this file, change it to sound like you, and publish only after reading it yourself.

## References

- [Markdown](https://en.wikipedia.org/wiki/Markdown)
