# Voice Select

Components v2 picker for voice catalogs. Python owns stable IDs, translations,
metadata and selection; HTML/CSS/JS own the popup, keyboard navigation, search
and facets. Only explicit choice/custom/fallback events cross the Streamlit
bridge. A revision bound to the current value and catalog rejects stale events.

The native Popover API supplies top-layer placement. Older browsers use an
inline panel. Escape closes and restores focus; Arrow keys navigate the list,
Enter selects, Tab reaches filters and optional custom ID input. User text is
assigned as text rather than HTML. The standard Streamlit selector is available
from the panel footer, or start with `MPT_NATIVE_VOICE_SELECT=1` for troubleshooting.
Missing or unreadable component assets fall back to the standard picker with
a warning, without changing the selected voice.

Only MiniMax accepts custom IDs. Search/filter never changes the selected ID.
Run browser regressions with `MPT_BROWSER_TESTS=1 python -m pytest -q test/browser`.

The visible field label uses Streamlit's native Markdown `help` tooltip, not a
browser title attribute or a custom icon. Hidden label/help references keep the
picker accessible inside its own shadow root. Native fallback renders its own
label and help; no duplicate label is emitted if component assets are missing.
