// Keep the browser's native keyboard navigation and selection semantics.
function supportsEnhancedSelect() {
    return typeof CSS !== "undefined"
        && CSS.supports("appearance", "base-select")
        && CSS.supports("selector(::picker(select))")
        && "HTMLSelectedContentElement" in window;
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
                    // Keep a space in the native accessible option name.
                    option.append(document.createTextNode(" "), state);
                }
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

export default function(component) {
    const { data, parentElement, setTriggerValue } = component;
    const root = parentElement.querySelector(".mpt-grouped-select");
    const label = root.querySelector("label");
    const settings = root.querySelector(".mpt-grouped-select__settings");
    const select = root.querySelector("select");
    const status = root.querySelector(".mpt-grouped-select__status");

    const enhanced = supportsEnhancedSelect();
    root.classList.toggle("is-enhanced", enhanced);
    label.textContent = data.label;
    settings.textContent = data.settingsLabel;
    settings.hidden = !data.settingsLabel;
    select.id = data.controlId;
    label.htmlFor = data.controlId;
    select.setAttribute("aria-label", data.label);
    select.disabled = Boolean(data.disabled);
    status.id = data.controlId + "_status";
    status.textContent = data.selectionNote || "";
    status.hidden = !data.selectionNote;
    if (data.selectionNote) {
        select.setAttribute("aria-describedby", status.id);
    } else {
        select.removeAttribute("aria-describedby");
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

    const updateTitle = () => {
        const option = data.groups.flatMap(group => group.options)
            .find(item => item.value === select.value);
        root.classList.toggle("has-descriptions", Boolean(option?.description));
        select.title = option ? [option.label, option.description, option.status]
            .filter(Boolean).join(" · ") : "";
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
        select.removeEventListener("change", handleChange);
        settings.removeEventListener("click", handleSettings);
    };
}
