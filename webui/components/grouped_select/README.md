# Grouped select

Reusable Streamlit Components v2 single-select. The Python adapter owns stable
session keys and events; the HTML, CSS and JS assets own rendering. The caller
supplies ordered groups of unique string IDs, labels, optional status text,
and optional notes/settings callback. No provider-specific logic belongs here.

Modern browsers supporting `appearance: base-select`, `::picker(select)` and
`selectedcontent` get a styled, scrollable native picker. WebViews with the Popover API but without
customizable selects use a matching combobox and listbox with arrow keys,
Enter, Escape and type-ahead. Older engines retain the plain native select.
All modes use the same `select.value` and change event. Theme tokens are inherited from Streamlit and MPT.

Verify after changes: keyboard selection (arrows, Enter, Escape), settings
callback, light/dark theme, narrow widths, localized labels, status changes
without selection changes, and classic select fallback.

## Status and layout contract

`option_statuses` contains positive, informational status text (for example,
"Configured"). It is styled as a success indicator; do not pass error or
disabled-state labels. Introduce explicit status variants only when a real
consumer requires them. `selection_notes` is independent of the option status.
By default the closed control keeps the label and status on one line.
Pass an optional `option_descriptions` mapping (stable ID to secondary text)
to enable a two-line trigger in either styled mode when the selected option
has secondary text. Options without a description use the normal single-line
height. The picker only shows secondary text for options that have it. Long descriptions truncate
in the closed trigger (full text is available in its title); the expanded
picker can wrap long translations. The classic fallback uses a single-line
label/description/status string. All modes share the same chevron.

## Regression tests

The browser checks are opt-in and do not add any runtime dependencies.
Install Playwright 1.57.0 in a test environment, install its Chromium browser
(`python -m playwright install chromium`), then run:

```sh
MPT_BROWSER_TESTS=1 python -m pytest -q test/browser/test_grouped_select_browser.py
```

Use `MPT_CHROMIUM_EXECUTABLE` to test an existing compatible Chromium executable.
The suite loads the actual component assets in a Shadow DOM host, and also
launches a minimal Streamlit application when Streamlit is installed.
CI installs the project-pinned Streamlit and pytest, runs these tests, and
checks that wheel and sdist include the HTML, CSS and JS assets.
Safari, Firefox and desktop WebView behavior still require platform checks.

For a flat list (for example subtitle fonts), pass a single group with an
empty label. Its options render directly without an empty group heading.
Use `disabled=True` to disable selection; disabled change events are ignored
in both the browser and the Python callback. Subtitle fonts use their localized
name as the label and their relative file path as the description. Keyboard type-ahead is available; this component does not implement substring
search. Classic browsers show the label and file path on a single line.
