# Video project

```
media.json                 channel id, name, languages, website language, character sheets
characters/                optional reference images, named in media.json
scenario/shorts/           <EP>-<title>.md, the first line is the episode title
videos/shorts/<EP>/        one folder per episode; EP looks like E01-1
  keyframes.md             one image prompt per cut
  veo-prompts.md           one motion prompt per cut
  episode.json             timeline, voice lines, on-screen text
  frames/ clips/ *.mp4     made by the pipeline (not committed)
scripts/build_short.py     turns clips into one video per language; replace it with your own
```

Copy `videos/shorts/E01-1` to start an episode. Cut numbers must match in all three files.
Check it with `server/media_setup.py check E01-1`.

## keyframes.md

A first code block beginning with `STYLE` defines `NAME=text` tokens. Each cut is a `## Cut N.` heading
(`## 컷 N.` also works) followed by `**Keyframe**` and a code block. `{NAME}` is replaced by the token's
text. To keep a character looking the same, put an image in `characters/` and add it to media.json,
for example `"characters": {"HOST": "host-sheet.png"}`. Cuts that use `{HOST}` then upload it.

## veo-prompts.md

`### Cut 01 | Start Frame: cut01.png | Output: cut01.mp4`, then the prompt on the following lines.

## episode.json

`timeline[]` has `cut` and `dur` (seconds). `languages.<code>.voice_lines[]` has `cut`, `text`, and optionally
`rate`. `languages.<code>.overlays` maps a cut number to on-screen text. `voices.<code>` is a macOS `say` voice.
