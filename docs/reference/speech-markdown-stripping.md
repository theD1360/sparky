# Markdown stripping for speech

This page documents how the web UI turns a markdown reply into plain text before it is read aloud, so the voice does not say "star star" or read out URLs.

The code is in `web_ui/src/utils/textUtils.js`. `prepareTextForSpeech(text, options)` strips markdown and can truncate. Options: `stripMarkdown` (default `true`) and `maxLength` (default `0`, no limit).

## What is removed or replaced

| Markdown | Spoken text |
|----------|-------------|
| Fenced code (` ``` ` or `~~~`) | the words "code block" |
| Inline code `` `x` `` | `x` |
| Link `[text](url)` and reference link `[text][ref]` | `text` |
| Image `![alt](url)` | nothing |
| Bold, italic and bold-italic (`**`, `__`, `*`, `_`, `***`, `___`) | the text inside |
| Strikethrough `~~x~~` | `x` |
| Headings `# Title` | `Title` |
| Horizontal rules | nothing |
| Block quotes `> text` | `text` |
| List markers (`-`, `*`, `+`, `1.`) and task boxes (`- [x]`) | the item text |
| HTML tags | nothing |

Afterwards runs of blank lines and spaces are collapsed and line breaks become spaces.

## Truncation

`truncateForSpeech(text, maxLength = 1000)` shortens long text. It cuts at the last sentence end if that is in the last 20 percent of the allowed length, otherwise at the last space and adds `...`. The default speech path does not truncate (`maxLength` is `0`).

## Example

Input:

```text
## Result

Use **pip** to install `requests`. See [the docs](https://example.com).
```

Spoken:

```text
Result Use pip to install requests. See the docs.
```
