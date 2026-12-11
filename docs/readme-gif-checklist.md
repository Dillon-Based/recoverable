# Recording the README GIF and the final read (story 7.7)

Operator steps, after the live estate is up and `make demo` has run.

## Record (under 90 seconds)

Show, in order: the example PR and its Resilience Check comment; an Experiment running; the updated Runbook; the report.

1. Rehearse once, then record the screen (for example QuickTime), 60 to 80 seconds.
2. Convert: `ffmpeg -i loop.mov -vf "fps=10,scale=960:-1" docs/loop.gif`
3. Check: `ffprobe -v error -show_entries format=duration -of csv=p=0 docs/loop.gif` prints under 90.

## Edit the README

- Directly under the title, add `![Recoverable closing the loop](docs/loop.gif)`.
- In the opening links list, add `- [Example PR](https://github.com/Dillon-Based/recoverable/pull/N): a change and its Resilience Check comment.`

## Verify

```sh
uv run python scripts/check_readme_links.py   # relative and external links, statement, GIF length
uv run pytest tests/test_readme.py
```

## Three-minute read

Ask one or two friendly readers to spend three minutes on the README, the report and the example PR. Then ask them to explain the closed loop back to you. Record each reader's explanation and one specific question they had; fix the README where the question shows a gap.
