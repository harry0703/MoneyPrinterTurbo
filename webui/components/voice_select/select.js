// Presentation only. Search/facets never emit a Streamlit event.
export default function render({data, parentElement, setTriggerValue}) {
    const root = parentElement.querySelector(".mpt-voice-select");
    const get = selector => root.querySelector(selector);
    const trigger = get(".voice-trigger"), panel = get(".voice-panel");
    const search = get(".voice-search"), list = get(".voice-options");
    const group = get(".voice-group-filter"), gender = get(".voice-gender-filter");
    const empty = get(".voice-empty"), count = get(".voice-count"), reset = get(".voice-reset");
    const custom = get(".voice-custom-input"), submit = get(".voice-custom-submit");
    const native = get(".voice-native"), text = data.text;
    const abort = new AbortController();
    const listen = (node, event, handler, options = {}) =>
        node.addEventListener(event, handler, {...options, signal: abort.signal});
    const topLayer = typeof panel.showPopover === "function" && typeof panel.hidePopover === "function";
    let opened = false, visible = [], rows = [], active = -1, selected = data.value;
    const id = data.controlId;
    const emit = (action, value = "") => setTriggerValue("choice", {action, value, revision: data.revision});
    const normalize = value => String(value).normalize("NFKC").toLowerCase();
    const searchable = data.options.map(item => ({
        item, search: normalize([item.value, item.label, item.summary, item.groupLabel, item.genderLabel].join(" ")),
    }));
    get(".voice-label").textContent = data.label;
    get(".voice-label").id = id + "_label";
    get(".voice-help-text").textContent = data.help;
    get(".voice-help-text").id = id + "_help";
    trigger.setAttribute("aria-labelledby", id + "_label " + id + "_name");
    get(".voice-name").id = id + "_name";
    panel.id = id + "_panel";
    panel.setAttribute("aria-labelledby", id + "_label");
    trigger.setAttribute("aria-controls", panel.id);
    list.setAttribute("aria-label", data.label);
    search.placeholder = text.search;
    search.setAttribute("aria-label", text.search);
    custom.placeholder = text.custom;
    custom.setAttribute("aria-label", text.custom);
    submit.textContent = text.useCustom;
    reset.textContent = text.reset;
    native.textContent = text.native;
    empty.textContent = text.empty;
    get(".voice-custom").hidden = !data.allowCustom;
    submit.disabled = true;

    function facet(element, field, labelField, title) {
        const values = new Map();
        for (const item of data.options) if (item[field]) values.set(item[field], item[labelField]);
        element.replaceChildren(new Option(title, ""));
        element.setAttribute("aria-label", title);
        for (const [value, label] of values) element.add(new Option(label, value));
        element.hidden = values.size <= 1;
    }
    facet(group, "group", "groupLabel", text.allGroups);
    facet(gender, "gender", "genderLabel", text.allGenders);
    get(".voice-facets").hidden = group.hidden && gender.hidden;

    function updateTrigger() {
        const item = data.options.find(item => item.value === selected);
        const label = item?.label || selected, detail = item?.summary || "";
        get(".voice-name").textContent = label;
        get(".voice-detail").textContent = detail;
        get(".voice-detail").id = id + "_detail";
        get(".voice-detail").hidden = !detail;
        trigger.setAttribute("aria-describedby",
            [detail ? id + "_detail" : "", id + "_help"].filter(Boolean).join(" "));
        trigger.classList.toggle("has-detail", Boolean(detail));
        trigger.title = [label, detail, selected].filter(Boolean).join(" · ");
    }

    function position() {
        if (!opened || !topLayer) return;
        const rect = trigger.getBoundingClientRect();
        const width = document.documentElement.clientWidth, height = document.documentElement.clientHeight;
        if (rect.bottom <= 0 || rect.top >= height) { close(false); return; }
        const below = height - rect.bottom - 8, above = rect.top - 8;
        const useAbove = below < 240 && above > below;
        const space = Math.max(0, useAbove ? above : below);
        const panelWidth = Math.min(rect.width, Math.max(0, width - 16));
        panel.style.width = panelWidth + "px";
        panel.style.left = Math.max(8, Math.min(rect.left, width - panelWidth - 8)) + "px";
        panel.style.maxHeight = Math.min(416, space) + "px";
        panel.style.top = useAbove ? "auto" : rect.bottom + 4 + "px";
        panel.style.bottom = useAbove ? height - rect.top + 4 + "px" : "auto";
    }

    function setActive(index, scroll = false) {
        if (active >= 0) rows[active]?.classList.remove("is-active");
        active = index;
        list.removeAttribute("aria-activedescendant");
        if (index < 0 || !rows[index]) return;
        rows[index].classList.add("is-active");
        list.setAttribute("aria-activedescendant", rows[index].id);
        if (scroll) {
            // Scroll only the list, never the surrounding Streamlit page.
            const rowRect = rows[index].getBoundingClientRect();
            const listRect = list.getBoundingClientRect();
            if (rowRect.top < listRect.top) list.scrollTop += rowRect.top - listRect.top;
            else if (rowRect.bottom > listRect.bottom) list.scrollTop += rowRect.bottom - listRect.bottom;
        }
    }

    function updateList() {
        const tokens = normalize(search.value).trim().split(/\s+/).filter(Boolean);
        const matches = searchable.filter(({item, search: haystack}) =>
            (!group.value || item.group === group.value) && (!gender.value || item.gender === gender.value)
            && tokens.every(token => haystack.includes(token))).map(({item}) => item);
        const sections = new Map();
        for (const item of matches) {
            const key = item.group || "";
            if (!sections.has(key)) sections.set(key, []);
            sections.get(key).push(item);
        }
        visible = [...sections.values()].flat();
        const fragment = document.createDocumentFragment();
        rows = [];
        active = -1;
        for (const [key, items] of sections) {
            const section = document.createElement("div");
            section.setAttribute("role", key ? "group" : "presentation");
            if (key) {
                const heading = document.createElement("div");
                heading.className = "voice-group-title";
                heading.textContent = items[0].groupLabel;
                heading.id = id + "_group_" + rows.length;
                section.setAttribute("aria-labelledby", heading.id);
                section.append(heading);
            }
            for (const item of items) {
                const row = document.createElement("div");
                row.className = "voice-option";
                row.id = id + "_option_" + rows.length;
                row.dataset.index = String(rows.length);
                row.setAttribute("role", "option");
                row.setAttribute("aria-selected", String(item.value === selected));
                row.title = item.value;
                const check = document.createElement("span");
                check.className = "voice-option-check";
                check.setAttribute("aria-hidden", "true");
                check.textContent = item.value === selected ? "✓" : "";
                const body = document.createElement("span");
                body.className = "voice-option-text";
                const name = document.createElement("span");
                name.className = "voice-option-name";
                name.textContent = item.label;
                body.append(name);
                if (item.detail) {
                    const detail = document.createElement("span");
                    detail.className = "voice-option-detail";
                    detail.textContent = item.detail;
                    body.append(detail);
                }
                row.append(check, body);
                if (item.genderLabel) {
                    const meta = document.createElement("span");
                    meta.className = "voice-option-meta";
                    meta.textContent = item.genderLabel;
                    row.append(meta);
                }
                section.append(row);
                rows.push(row);
            }
            fragment.append(section);
        }
        list.replaceChildren(fragment);
        empty.hidden = visible.length !== 0;
        list.hidden = visible.length === 0;
        count.textContent = text.count.replace("{count}", String(visible.length));
        reset.hidden = !search.value && !group.value && !gender.value;
        const initial = visible.findIndex(item => item.value === selected);
        setActive(initial >= 0 ? initial : (visible.length ? 0 : -1));
        list.scrollTop = 0;
    }

    function open() {
        if (opened) return;
        search.value = group.value = gender.value = custom.value = "";
        submit.disabled = true;
        updateList();
        opened = true;
        panel.hidden = false;
        trigger.setAttribute("aria-expanded", "true");
        if (topLayer) { panel.showPopover(); position(); }
        else { panel.removeAttribute("popover"); panel.classList.add("is-inline"); }
        if (opened) {
            search.focus({preventScroll: true});
            setActive(active, true);
        }
    }
    function close(restoreFocus) {
        if (!opened) return;
        opened = false;
        if (topLayer && panel.matches(":popover-open")) panel.hidePopover();
        panel.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
        if (restoreFocus) trigger.focus({preventScroll: true});
    }
    function choose(index) {
        const item = visible[index];
        if (!item) return;
        close(true);
        if (item.value !== selected) {
            selected = item.value;
            updateTrigger();
            emit("select", item.value);
        }
    }
    function chooseCustom() {
        if (!data.allowCustom || !custom.value.trim()) return;
        const value = custom.value;
        close(true);
        emit("custom", value);
    }

    updateTrigger();
    listen(list, "click", event => {
        const row = event.target.closest("[data-index]");
        if (row && list.contains(row)) choose(Number(row.dataset.index));
    });
    // The invoker relationship also prevents the browser's light-dismiss
    // algorithm from closing/reopening the popup on the same trigger click.
    if (topLayer) trigger.setAttribute("popovertarget", panel.id);
    listen(trigger, "click", event => {
        event.preventDefault();
        if (opened) close(true);
        else open();
    });
    listen(trigger, "keydown", event => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); open(); }
    });
    listen(panel, "keydown", event => {
        if (event.key === "Escape" && !event.isComposing) {
            event.preventDefault(); event.stopPropagation(); close(true);
        }
    });
    function navigate(event) {
        if (event.isComposing) return;
        if (event.key === "ArrowDown" || event.key === "ArrowUp" ||
            (event.currentTarget === list && ["Home", "End"].includes(event.key))) {
            if (!visible.length) return;
            event.preventDefault();
            const index = event.currentTarget === search ? Math.max(0, active)
                : event.key === "Home" ? 0 : event.key === "End" ? visible.length - 1
                : Math.max(0, Math.min(visible.length - 1, active + (event.key === "ArrowDown" ? 1 : -1)));
            list.focus({preventScroll: true}); setActive(index, true);
        } else if (event.key === "Enter" || (event.currentTarget === list && event.key === " ")) {
            event.preventDefault(); choose(active);
        }
    }
    listen(search, "keydown", navigate);
    listen(list, "keydown", navigate);
    listen(search, "input", updateList);
    listen(group, "change", updateList);
    listen(gender, "change", updateList);
    listen(reset, "click", () => {
        search.value = group.value = gender.value = "";
        updateList(); search.focus();
    });
    listen(custom, "input", () => { submit.disabled = !custom.value.trim(); });
    listen(custom, "keydown", event => {
        if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); chooseCustom(); }
    });
    listen(submit, "click", chooseCustom);
    listen(native, "click", () => { close(true); emit("native"); });
    listen(panel, "toggle", () => {
        if (opened && topLayer && !panel.matches(":popover-open")) close(false);
    });
    listen(document, "pointerdown", event => {
        if (opened && !event.composedPath().includes(root)) close(false);
    }, {capture: true});
    listen(root, "focusout", event => {
        if (opened && event.relatedTarget && !root.contains(event.relatedTarget)) close(false);
    });
    listen(window, "resize", position);
    listen(document, "scroll", event => {
        if (!event.composedPath().includes(panel)) position();
    }, {capture: true, passive: true});
    return () => { abort.abort(); close(false); };
}
