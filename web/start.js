import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const START_NODE = "BasaltStart";
const MODEL_PICKER = "选择模型文件…";
const TOGGLE_PREFIX = "enable_";
const initialized = new WeakSet();

async function chooseModelFile(node, modelPath) {
    const dialog = document.createElement("dialog");
    dialog.className = "basalt-model-picker";
    dialog.setAttribute("aria-label", "选择 Basalt 模型文件");
    dialog.innerHTML = `
        <style>
            .basalt-model-picker {
                box-sizing: border-box;
                width: min(42rem, calc(100vw - 2rem));
                padding: 1rem;
                background: var(--comfy-menu-bg, Canvas);
                color: var(--input-text, CanvasText);
                border: 1px solid var(--border-color, GrayText);
                border-radius: 0.5rem;
            }
            .basalt-model-picker::backdrop { background: rgb(0 0 0 / 50%); }
            .basalt-model-picker h2 { margin: 0 0 0.75rem; font-size: 1rem; }
            .basalt-model-picker select {
                width: 100%;
                color: inherit;
                background: var(--comfy-input-bg, Field);
            }
            .basalt-model-picker p { overflow-wrap: anywhere; }
            .basalt-model-picker footer {
                display: flex;
                justify-content: flex-end;
                gap: 0.5rem;
                margin-top: 0.75rem;
            }
        </style>
        <form method="dialog">
            <h2>选择 Basalt 模型文件</h2>
            <p role="status">正在读取模型文件…</p>
            <select aria-label="模型文件" size="8" hidden></select>
            <footer>
                <button value="cancel">取消</button>
                <button value="choose" disabled>选择</button>
            </footer>
        </form>
    `;
    const list = dialog.querySelector("select");
    const status = dialog.querySelector("[role=status]");
    const choose = dialog.querySelector('[value="choose"]');
    const controller = new AbortController();

    dialog.addEventListener("keydown", (event) => event.stopPropagation());
    list.addEventListener("change", () => {
        choose.disabled = !list.value;
    });
    list.addEventListener("dblclick", () => {
        if (list.value) dialog.close("choose");
    });
    dialog.addEventListener("close", () => {
        controller.abort();
        dialog.remove();
        if (dialog.returnValue === "choose" && list.value) {
            node.graph?.beforeChange?.();
            modelPath.value = list.value;
            modelPath.callback?.(list.value);
            node.graph?.afterChange?.();
            node.setDirtyCanvas(true, true);
        }
    }, { once: true });

    document.body.append(dialog);
    dialog.showModal();
    try {
        const response = await api.fetchApi("/basalt-llm/model-files", {
            cache: "no-store",
            signal: controller.signal,
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const { directory, files } = await response.json();
        if (!dialog.open) return;
        if (files.length === 0) {
            status.textContent = `在 ${directory} 中未找到 .basalt 文件。`;
            return;
        }
        for (const { name, path } of files) {
            list.add(new Option(name, path));
        }
        list.value = modelPath.value;
        choose.disabled = !list.value;
        status.hidden = true;
        list.hidden = false;
        list.focus();
    } catch (error) {
        if (dialog.open) {
            status.textContent = "无法读取模型列表，请关闭后重试。";
            console.error("Basalt model picker", error);
        }
    }
}

function updateFields(node) {
    const widgets = new Map((node.widgets ?? []).map((widget) => [widget.name, widget]));
    const configMode = widgets.get("source")?.value === "config";
    const pathLinked = node.inputs?.some(({ name, link }) => name === "model_path" && link != null);

    function show(name, visible) {
        const widget = widgets.get(name);
        if (widget) widget.hidden = !visible;
    }

    show("model_path", !configMode && !pathLinked);
    show(MODEL_PICKER, !configMode && !pathLinked);
    show("config_path", configMode);
    show("model_alias", configMode);

    for (const [name, widget] of widgets) {
        if (name.startsWith(TOGGLE_PREFIX)) {
            show(name.slice(TOGGLE_PREFIX.length), widget.value === true);
        }
    }

    const size = node.computeSize();
    node.setSize([Math.max(node.size[0], size[0]), size[1]]);
    node.setDirtyCanvas(true, true);
}

function setup(node) {
    if (node.comfyClass !== START_NODE || initialized.has(node)) return;
    initialized.add(node);

    const modelPath = node.widgets?.find((widget) => widget.name === "model_path");
    if (modelPath) {
        // Append the button so legacy workflows keep their positional widget values.
        const button = node.addWidget("button", MODEL_PICKER, null, () => {
            void chooseModelFile(node, modelPath);
        }, { serialize: false });
        button.serialize = false;

        const onConnectionsChange = node.onConnectionsChange;
        node.onConnectionsChange = function (type, slot, connected, link, input) {
            const result = onConnectionsChange?.apply(this, arguments);
            if (input?.name === "model_path") updateFields(this);
            return result;
        };
    }

    for (const widget of node.widgets ?? []) {
        if (widget.name === "source" || widget.name.startsWith(TOGGLE_PREFIX)) {
            const previous = widget.callback;
            widget.callback = function (...args) {
                const result = previous?.apply(this, args);
                updateFields(node);
                return result;
            };
        }
    }
    updateFields(node);
}

app.registerExtension({
    name: "comfyui_basalt_llm_node.start_options",
    nodeCreated(node) {
        setup(node);
    },
    loadedGraphNode(node) {
        if (node.comfyClass !== START_NODE) return;
        setup(node);
        updateFields(node);
    },
});
