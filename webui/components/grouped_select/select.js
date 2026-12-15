// 支持自定义原生选择器时，优先使用浏览器内置的键盘导航。
function supportsEnhancedSelect() {
    return typeof CSS !== "undefined"
        && CSS.supports("appearance", "base-select")
        && CSS.supports("selector(::picker(select))")
        && "HTMLSelectedContentElement" in window;
}

function renderItem(option, item) {
    const name = document.createElement("span");
    name.className = "mpt-grouped-select__option-label";
    name.textContent = item.label;
    if (item.description) {
        const text = document.createElement("span");
        text.className = "mpt-grouped-select__option-text";
        const description = document.createElement("span");
        description.className = "mpt-grouped-select__option-description";
        description.textContent = item.description;
        description.title = item.description;
        name.title = item.label;
        text.append(name, document.createTextNode(" "), description);
        option.append(text);
    } else {
        option.append(name);
    }
    if (item.status) {
        const state = document.createElement("span");
        state.className = "mpt-grouped-select__option-status";
        state.textContent = item.status;
        // 保留无障碍名称中的空格。
        option.append(document.createTextNode(" "), state);
    }
}

function renderOptions(select, groups, enhanced) {
    const fragment = document.createDocumentFragment();
    const existingButton = select.querySelector(":scope > button");
    if (enhanced && !existingButton) {
        const button = document.createElement("button");
        button.type = "button";
        button.append(document.createElement("selectedcontent"));
        select.prepend(button);
    } else if (!enhanced && existingButton) {
        existingButton.remove();
    }
    for (const groupData of groups) {
        // An empty label denotes a flat list, not an unnamed optgroup.
        const group = groupData.label ? document.createElement("optgroup") : fragment;
        if (groupData.label) {
            group.label = groupData.label;
            if (enhanced) {
                const legend = document.createElement("legend");
                legend.textContent = groupData.label;
                group.append(legend);
            }
        }
        for (const item of groupData.options) {
            const option = document.createElement("option");
            option.value = item.value;
            if (enhanced) {
                renderItem(option, item);
            } else {
                option.textContent = [item.label, item.description, item.status]
                    .filter(Boolean).join(" · ");
            }
            group.append(option);
        }
        if (group !== fragment) fragment.append(group);
    }
    for (const item of select.querySelectorAll(":scope > optgroup, :scope > option")) {
        item.remove();
    }
    select.append(fragment);
}

// WebKit 等不支持 base-select 的环境用顶层弹窗，避免列表被滚动容器裁剪。
// 原生 select 仍负责存储值，所有交互都走同一个 change 回调。
function mountPicker(trigger, panel, select, data) {
    panel.id = data.controlId + "_picker";
    panel.setAttribute("aria-label", data.label);
    trigger.setAttribute("aria-controls", panel.id);
    trigger.setAttribute("popovertarget", panel.id);
    trigger.setAttribute("aria-expanded", "false");
    trigger.removeAttribute("aria-activedescendant");
    panel.replaceChildren();

    const rows = [];
    const items = data.groups.flatMap(group => group.options);
    for (const group of data.groups) {
        const section = document.createElement("div");
        if (group.label) {
            section.setAttribute("role", "group");
            section.setAttribute("aria-label", group.label);
            const heading = document.createElement("div");
            heading.className = "mpt-grouped-select__heading";
            heading.textContent = group.label;
            section.append(heading);
        }
        for (const item of group.options) {
            const row = document.createElement("div");
            row.setAttribute("role", "option");
            row.id = panel.id + "_" + rows.length;
            renderItem(row, item);
            section.append(row);
            rows.push(row);
        }
        panel.append(section);
    }

    let active = -1;
    function update() {
        trigger.title = select.title;
        trigger.replaceChildren();
        if (select.selectedIndex >= 0) renderItem(trigger, items[select.selectedIndex]);
        rows.forEach((row, index) => row.setAttribute("aria-selected", index === select.selectedIndex));
    }
    function highlight(index, keyboard = true) {
        rows[active]?.classList.remove("is-active");
        active = Math.max(0, Math.min(rows.length - 1, index));
        const row = rows[active];
        row.classList.toggle("is-active", keyboard);
        trigger.setAttribute("aria-activedescendant", row.id);
        if (row.offsetTop < panel.scrollTop || row.offsetTop + row.offsetHeight > panel.scrollTop + panel.clientHeight) {
            row.scrollIntoView({block: "nearest"});
        }
    }
    function choose(index) {
        panel.hidePopover();
        trigger.focus({preventScroll: true});
        if (select.disabled || index < 0 || index === select.selectedIndex) return;
        select.selectedIndex = index;
        select.dispatchEvent(new Event("change", {bubbles: true}));
    }
    function position() {
        const rect = trigger.getBoundingClientRect();
        const height = document.documentElement.clientHeight;
        if (rect.bottom <= 0 || rect.top >= height) return panel.hidePopover();
        const below = height - rect.bottom - 8;
        const above = rect.top - 8;
        const up = below < 240 && above > below;
        panel.style.width = rect.width + "px";
        panel.style.left = rect.left + "px";
        panel.style.maxHeight = "min(32rem, 65vh, " + (up ? above : below) + "px)";
        panel.style.top = up ? "auto" : rect.bottom + 4 + "px";
        panel.style.bottom = up ? height - rect.top + 4 + "px" : "auto";
    }

    const events = new AbortController();
    const {signal} = events;
    panel.addEventListener("toggle", () => {
        const open = panel.matches(":popover-open");
        trigger.setAttribute("aria-expanded", open);
        if (open) {
            trigger.focus({preventScroll: true});
            position();
            highlight(select.selectedIndex, false);
            window.addEventListener("resize", position, {signal});
            document.addEventListener("scroll", position, {capture: true, signal});
        } else {
            trigger.removeAttribute("aria-activedescendant");
            window.removeEventListener("resize", position);
            document.removeEventListener("scroll", position, true);
        }
    }, {signal});
    panel.addEventListener("click", event => {
        const row = event.target.closest('[role="option"]');
        if (row) choose(rows.indexOf(row));
    }, {signal});
    let search = "", lastKey = 0;
    trigger.addEventListener("keydown", event => {
        const open = panel.matches(":popover-open");
        const key = event.key;
        if (key === "Tab" || key === "Escape") {
            if (open) panel.hidePopover();
            return;
        }
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        if (key === "Enter" || key === " ") {
            if (!open) return;
            event.preventDefault();
            choose(active);
            return;
        }
        const current = open && active >= 0 ? active : select.selectedIndex;
        let next;
        if (key === "ArrowDown") next = current + 1;
        else if (key === "ArrowUp") next = current - 1;
        else if (key === "Home") next = 0;
        else if (key === "End") next = rows.length - 1;
        else if (key.length === 1) {
            const now = performance.now();
            search = (now - lastKey < 700 ? search : "") + key.toLocaleLowerCase();
            lastKey = now;
            next = items.findIndex(item => item.label.toLocaleLowerCase().startsWith(search));
        } else return;
        event.preventDefault();
        if (next < 0 || next >= rows.length) return;
        if (open) highlight(next);
        else choose(next);
    }, {signal});

    return {update, destroy() {
        events.abort();
        if (panel.matches(":popover-open")) panel.hidePopover();
    }};
}

export default function(component) {
    const { data, parentElement, setTriggerValue } = component;
    const root = parentElement.querySelector(".mpt-grouped-select");
    const label = root.querySelector("label");
    const settings = root.querySelector(".mpt-grouped-select__settings");
    const select = root.querySelector("select");
    const status = root.querySelector(".mpt-grouped-select__status");

    const trigger = root.querySelector(".mpt-grouped-select__trigger");
    const panel = root.querySelector(".mpt-grouped-select__picker");
    const enhanced = supportsEnhancedSelect();
    root.classList.toggle("is-enhanced", enhanced);
    const usePicker = !enhanced && typeof HTMLElement.prototype.showPopover === "function";
    root.classList.toggle("has-picker", usePicker);
    label.textContent = data.label;
    settings.textContent = data.settingsLabel;
    settings.hidden = !data.settingsLabel;
    trigger.hidden = panel.hidden = !usePicker;
    select.disabled = trigger.disabled = Boolean(data.disabled);
    const control = usePicker ? trigger : select;
    if (usePicker) {
        select.removeAttribute("id");
        select.tabIndex = -1;
        select.setAttribute("aria-hidden", "true");
        trigger.id = data.controlId;
    } else {
        trigger.removeAttribute("id");
        select.removeAttribute("tabindex");
        select.removeAttribute("aria-hidden");
        select.id = data.controlId;
    }
    label.htmlFor = data.controlId;
    control.setAttribute("aria-label", data.label);
    status.id = data.controlId + "_status";
    status.textContent = data.selectionNote || "";
    status.hidden = !data.selectionNote;
    if (data.selectionNote) {
        control.setAttribute("aria-describedby", status.id);
    } else {
        control.removeAttribute("aria-describedby");
    }

    // Avoid rebuilding a focused/open picker on unrelated Streamlit reruns.
    const signature = JSON.stringify([enhanced, data.groups]);
    if (select.dataset.optionsSignature !== signature) {
        renderOptions(select, data.groups, enhanced);
        select.dataset.optionsSignature = signature;
    }
    if (select.value !== data.value) {
        select.value = data.value;
    }

    const picker = usePicker ? mountPicker(trigger, panel, select, data) : null;
    const updateTitle = () => {
        const option = data.groups.flatMap(group => group.options)
            .find(item => item.value === select.value);
        root.classList.toggle("has-descriptions", Boolean(option?.description));
        select.title = option ? [option.label, option.description, option.status]
            .filter(Boolean).join(" · ") : "";
        picker?.update();
    };
    updateTitle();
    const handleChange = () => {
        if (select.disabled) {
            select.value = data.value;
            updateTitle();
            return;
        }
        updateTitle();
        setTriggerValue("selected", select.value);
    };
    const handleSettings = () => setTriggerValue("settings", true);
    select.addEventListener("change", handleChange);
    settings.addEventListener("click", handleSettings);

    return () => {
        picker?.destroy();
        select.removeEventListener("change", handleChange);
        settings.removeEventListener("click", handleSettings);
    };
}
