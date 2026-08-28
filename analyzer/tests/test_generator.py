"""Focused tests for the generated Electron application shell."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from analyzer.generator import PythonAppGenerator


@pytest.fixture
def enterprise_workflow() -> dict:
    return {
        "id": "enterprise-shell",
        "name": 'Northstar <script>alert("name")</script>',
        "description": "Generated enterprise workflow",
        "style": "modern web",
        "start_screen_id": "sign-in",
        "screens": [
            {
                "id": "sign-in",
                "name": "Sign In",
                "elements": [
                    {
                        "id": "email-input",
                        "type": "email",
                        "label": 'Email <img src=x onerror="bad()">',
                        "placeholder": 'person@example.test" autofocus',
                    },
                    {
                        "id": "password-input",
                        "type": "password",
                        "label": "Password",
                    },
                    {
                        "id": "forgot-link",
                        "type": "link",
                        "label": "Forgot password?",
                    },
                    {
                        "id": "sign-in-button",
                        "type": "button",
                        "label": "Sign in",
                    },
                ],
            },
            {
                "id": "dashboard",
                "name": "Dashboard",
                "elements": [
                    {
                        "id": "dashboard-menu",
                        "type": "menu_item",
                        "label": "Dashboard",
                    },
                    {
                        "id": "orders-menu",
                        "type": "menu_item",
                        "label": "Orders",
                    },
                    {
                        "id": "overview-heading",
                        "type": "heading",
                        "text": "Operations overview",
                    },
                    {
                        "id": "details-tab",
                        "type": "tab",
                        "label": "Details",
                    },
                    {
                        "id": "help-link",
                        "type": "link",
                        "label": "Open help",
                    },
                    {
                        "id": "region-select",
                        "type": "select",
                        "label": "Region",
                        "options": ["East", 'West</option><script>bad()</script>'],
                    },
                ],
            },
            {
                "id": "orders",
                "name": "Orders",
                "elements": [
                    {
                        "id": "order-number",
                        "type": "text_input",
                        "label": "Order number",
                    },
                    {
                        "id": "save-button",
                        "type": "button",
                        "label": "Save",
                    },
                ],
            },
        ],
        "actions": [
            {
                "id": "sign-in-action",
                "type": "click",
                "screen_id": "sign-in",
                "element_id": "sign-in-button",
                "next_screen_id": "dashboard",
            },
            {
                "id": "dashboard-menu-action",
                "type": "click",
                "screen_id": "dashboard",
                "element_id": "dashboard-menu",
                "next_screen_id": "dashboard",
            },
            {
                "id": "orders-menu-action",
                "type": "click",
                "screen_id": "dashboard",
                "element_id": "orders-menu",
                "next_screen_id": "orders",
            },
        ],
    }


def _materialize(tmp_path: Path, workflow: dict, name: str = "generated-app") -> Path:
    output_dir = tmp_path / name
    PythonAppGenerator(copy.deepcopy(workflow), output_dir).generate()
    return output_dir


def _read_js_constant(source: str, name: str) -> object:
    prefix = f"const {name}Data = JSON.parse("
    start = source.index(prefix) + len(prefix)
    end = source.index(");\n", start)
    serialized = json.loads(source[start:end])
    return json.loads(serialized)


def _run_generated_main_harness(
    node: str,
    main_js: Path,
    scenario: str,
) -> dict:
    harness = r"""
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { EventEmitter } = require('events');

const mainPath = process.argv[1];
const scenario = process.argv[2];
const source = fs.readFileSync(mainPath, 'utf8');
const handlers = {};
const exitCodes = [];
let quitCalls = 0;
let child = null;
let spawnCall = null;

const app = {
  commandLine: { hasSwitch: () => false },
  exit: (code) => { exitCodes.push(code); },
  on: () => {},
  quit: () => { quitCalls += 1; },
  whenReady: () => ({ then: () => {} }),
};
const ipcMain = {
  handle: (name, handler) => { handlers[name] = handler; },
  on: () => {},
};
function spawn(command, args, options) {
  spawnCall = { command, args, options };
  if (scenario === 'spawn-throw') {
    throw new Error('synchronous spawn failure');
  }
  child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.kill = () => {};
  return child;
}
const generatedProcess = {
  argv: ['electron', mainPath, '--auto-run'],
  env: {
    PATH: '/usr/bin',
    SYNTH_PYTHON_EXECUTABLE: '/opt/synth/python',
    GEMINI_API_KEY: 'node-harness-secret',
  },
  pid: 4321,
  platform: 'linux',
  kill: () => {},
};
const generatedFs = {
  chmodSync: () => {},
  existsSync: () => false,
  readFileSync: () => '{}',
  unlinkSync: () => {},
  writeFileSync: () => {},
};
const context = {
  BrowserWindow: function BrowserWindow() {},
  Buffer,
  URL,
  __dirname: path.dirname(mainPath),
  app,
  clearTimeout,
  console: { error: () => {}, log: () => {} },
  process: generatedProcess,
  require: (name) => {
    if (name === 'electron') return { app, BrowserWindow: context.BrowserWindow, ipcMain };
    if (name === 'child_process') return { spawn };
    if (name === 'fs') return generatedFs;
    if (name === 'os') return { tmpdir: () => '/tmp' };
    return require(name);
  },
  setTimeout,
};

vm.runInNewContext(source, context, { filename: mainPath });

(async () => {
  const result = await handlers['start-orchestrator'](null, {
    geminiModel: 'gemini-3.5-flash-lite',
    provider: 'gemini',
    verify: true,
    verifySampleRate: 0.25,
  });
  if (scenario === 'spawn-error') {
    child.emit('error', new Error('asynchronous spawn failure'));
  } else if (scenario === 'close-9') {
    child.emit('close', 9);
  } else if (scenario === 'close-0') {
    child.emit('close', 0);
  }
  process.stdout.write(JSON.stringify({
    args: spawnCall ? spawnCall.args : [],
    command: spawnCall ? spawnCall.command : null,
    env: spawnCall ? spawnCall.options.env : {},
    exitCodes,
    quitCalls,
    result,
  }));
})().catch((error) => {
  process.stderr.write(error.stack || String(error));
  process.exitCode = 1;
});
"""
    result = subprocess.run(
        [node, "-e", harness, str(main_js), scenario],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _reserved_id_workflow() -> dict:
    return {
        "id": "reserved-identifiers",
        "name": "Reserved Identifier Workflow",
        "style": "dark",
        "start_screen_id": "__proto__",
        "screens": [
            {
                "id": "__proto__",
                "name": "Prototype Home",
                "elements": [
                    {
                        "id": "constructor",
                        "type": "menu_item",
                        "label": "Prototype",
                    },
                    {
                        "id": "__proto__",
                        "type": "link",
                        "label": "Constructor",
                    },
                ],
            },
            {
                "id": "constructor",
                "name": "Constructor",
                "elements": [
                    {
                        "id": "prototype",
                        "type": "button",
                        "label": "Continue",
                    }
                ],
            },
            {
                "id": "prototype",
                "name": "Prototype",
                "elements": [
                    {
                        "id": "toString",
                        "type": "label",
                        "label": "Complete",
                    }
                ],
            },
        ],
        "actions": [
            {
                "id": "reserved-action-1",
                "type": "click",
                "screen_id": "__proto__",
                "element_id": "constructor",
                "next_screen_id": "prototype",
            },
            {
                "id": "reserved-action-2",
                "type": "click",
                "screen_id": "__proto__",
                "element_id": "__proto__",
                "next_screen_id": "constructor",
            },
        ],
    }


def _tab_navigation_workflow() -> dict:
    return {
        "id": "tab-navigation",
        "name": "Tab Navigation",
        "style": "modern web",
        "start_screen_id": "dashboard",
        "screens": [
            {
                "id": "dashboard",
                "name": "Dashboard",
                "elements": [
                    {
                        "id": "local-tab",
                        "type": "tab",
                        "label": "Details",
                    },
                    {
                        "id": "action-tab",
                        "type": "tab",
                        "label": "Remote details",
                    },
                    {
                        "id": "declared-tab",
                        "type": "tab",
                        "label": "Configured",
                        "target_screen_id": "orders",
                    },
                    {
                        "id": "matched-tab",
                        "type": "tab",
                        "label": "Orders",
                    },
                    {
                        "id": "local-link",
                        "type": "link",
                        "label": "Help",
                    },
                    {
                        "id": "continue-button",
                        "type": "button",
                        "label": "Continue",
                    },
                ],
            },
            {
                "id": "orders",
                "name": "Orders",
                "elements": [],
            },
        ],
        "actions": [
            {
                "id": "action-tab-navigation",
                "type": "click",
                "screen_id": "dashboard",
                "element_id": "action-tab",
                "next_screen_id": "orders",
            }
        ],
    }


def test_materialized_app_has_persistent_shell_and_control_contract(
    tmp_path: Path,
    enterprise_workflow: dict,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow)
    index_html = (app_dir / "src/renderer/index.html").read_text(encoding="utf-8")
    main_js = (app_dir / "src/main/index.js").read_text(encoding="utf-8")
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")

    for shell_id in (
        "application-shell",
        "top-bar",
        "application-identity",
        "sidebar",
        "sidebar-nav",
        "breadcrumbs",
        "content-pane",
        "screen-container",
    ):
        assert f'id="{shell_id}"' in index_html

    assert "width: 1920, height: 1080, minWidth: 960, minHeight: 640" in main_js
    assert "autoHideMenuBar: true" in main_js
    assert "url.pathname === '/elements'" in main_js
    assert "url.pathname === '/screenshot'" in main_js
    assert "mainWindow.webContents.capturePage()" in main_js
    assert "controlServer.listen(9876, '127.0.0.1'" in main_js
    assert "document.querySelectorAll('[data-element-id]')" in renderer_js
    assert "const stickyChromeBottom = Math.max(" in renderer_js
    assert "if (contentPane?.contains(el)) clippingRect = contentVisibleRect;" in renderer_js
    assert "else if (sidebar?.contains(el)) clippingRect = sidebarVisibleRect;" in renderer_js
    assert "if (!visible) return;" in renderer_js
    assert "controlPanelTop: cpTop" in renderer_js
    assert "const contentPane = document.getElementById('content-pane')" in renderer_js
    assert "const contentBounds = contentVisibleRect ?" in renderer_js
    assert "PYTHONUTF8: '1'" in main_js
    assert "PYTHONIOENCODING: 'utf-8'" in main_js
    assert (
        "verifySampleRate: parseFloat(getArgValue('--verify-sample-rate') || '0.10')"
        in main_js
    )
    assert (
        "Number.isFinite(options.verifySampleRate) ? options.verifySampleRate : 0.10"
        in main_js
    )
    assert (
        main_js.count("args.push('--verify-sample-rate', String(verifySampleRate));")
        == 2
    )
    assert "SYNTH_VLM_SAMPLE_RATE: String(verifySampleRate)" in main_js
    assert (
        "process.env.SYNTH_PYTHON_EXECUTABLE || (isWin ? 'python' : 'python3')"
        in main_js
    )
    assert "app.exit(Number.isInteger(code) ? code : 1)" in main_js
    assert "exitAutoRun(exitCode);" in main_js
    assert 'data-shell-mode="enterprise"' in index_html
    assert "shell.dataset.shellMode = screen.minimalShell ? 'minimal' : 'enterprise'" in renderer_js


@pytest.mark.skipif(
    shutil.which("node") is None,
    reason="Node.js is required for generated process lifecycle checks",
)
@pytest.mark.parametrize(
    ("scenario", "expected_exit_code"),
    [
        ("spawn-throw", 1),
        ("spawn-error", 1),
        ("close-9", 9),
        ("close-0", 0),
    ],
)
def test_generated_auto_run_exits_with_orchestrator_result(
    tmp_path: Path,
    enterprise_workflow: dict,
    scenario: str,
    expected_exit_code: int,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow, f"lifecycle-{scenario}")
    main_js = app_dir / "src/main/index.js"
    node = shutil.which("node")
    assert node is not None

    payload = _run_generated_main_harness(node, main_js, scenario)

    assert payload["exitCodes"] == [expected_exit_code]
    assert payload["quitCalls"] == 0
    if scenario == "spawn-throw":
        assert payload["result"]["success"] is False
    else:
        assert payload["result"]["success"] is True


@pytest.mark.skipif(
    shutil.which("node") is None,
    reason="Node.js is required for generated spawn environment checks",
)
def test_generated_python_fallback_prefers_inherited_executable_and_keeps_keys_in_env(
    tmp_path: Path,
    enterprise_workflow: dict,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow, "python-fallback")
    main_js = app_dir / "src/main/index.js"
    node = shutil.which("node")
    assert node is not None

    payload = _run_generated_main_harness(node, main_js, "close-0")

    assert payload["command"] == "/opt/synth/python"
    assert all(
        "node-harness-secret" not in str(argument)
        for argument in payload["args"]
    )
    assert payload["env"]["GEMINI_API_KEY"] == "node-harness-secret"
    assert payload["env"]["SYNTH_PYTHON_EXECUTABLE"] == "/opt/synth/python"


@pytest.mark.skipif(
    shutil.which("node") is None,
    reason="Node.js is required for generated visibility runtime checks",
)
def test_element_bounds_clip_sticky_content_and_scrolled_sidebar(
    tmp_path: Path,
    enterprise_workflow: dict,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow, "visibility-runtime-app")
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")
    bounds_source = renderer_js[
        renderer_js.index("function intersectRect"):
        renderer_js.index("function getScreenText")
    ]
    runtime_source = (
        """
const currentScreenId = 'dashboard';
function rect(left, top, right, bottom) {
  return { left, top, right, bottom, width: right - left, height: bottom - top };
}
function workflowElement(id, region, bounds) {
  return {
    dataset: { elementId: id },
    region,
    getBoundingClientRect: () => bounds,
  };
}
const coveredContent = workflowElement(
  'covered-content',
  'content',
  rect(320, 78, 520, 110),
);
const visibleContent = workflowElement(
  'visible-content',
  'content',
  rect(320, 140, 520, 180),
);
const coveredSidebar = workflowElement(
  'covered-sidebar',
  'sidebar',
  rect(20, 44, 220, 84),
);
const visibleSidebar = workflowElement(
  'visible-sidebar',
  'sidebar',
  rect(20, 120, 220, 160),
);
const contentPane = {
  contains: (element) => element.region === 'content',
  getBoundingClientRect: () => rect(264, -300, 1920, 1400),
};
const sidebar = {
  contains: (element) => element.region === 'sidebar',
  getBoundingClientRect: () => rect(0, 72, 264, 1020),
};
const nodes = {
  'control-panel': { getBoundingClientRect: () => rect(0, 1020, 1920, 1080) },
  'content-pane': contentPane,
  sidebar,
  'top-bar': { getBoundingClientRect: () => rect(0, 0, 1920, 72) },
  breadcrumbs: { getBoundingClientRect: () => rect(264, 72, 1920, 116) },
};
const document = {
  getElementById: (id) => nodes[id] || null,
  querySelectorAll: () => [
    coveredContent,
    visibleContent,
    coveredSidebar,
    visibleSidebar,
  ],
};
const window = {
  innerHeight: 1080,
  innerWidth: 1920,
  outerHeight: 1108,
  screenX: 10,
  screenY: 20,
};
"""
        + bounds_source
        + "\nconsole.log(JSON.stringify(getAllElementBounds()));\n"
    )
    runtime_path = tmp_path / "visibility-runtime.js"
    runtime_path.write_text(runtime_source, encoding="utf-8")
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, str(runtime_path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert "covered-content" not in payload["elements"]
    assert "covered-sidebar" not in payload["elements"]
    assert payload["elements"]["visible-content"]["centerY"] == 160
    assert payload["elements"]["visible-content"]["visible"] is True
    assert payload["elements"]["visible-sidebar"]["centerY"] == 140
    assert payload["elements"]["visible-sidebar"]["visible"] is True
    assert payload["window"] == {
        "x": 10,
        "y": 20,
        "titleBarHeight": 28,
        "innerWidth": 1920,
        "innerHeight": 1080,
        "controlPanelTop": 1020,
        "contentBounds": {
            "x": 264,
            "y": 116,
            "width": 1656,
            "height": 904,
        },
    }


@pytest.mark.skipif(
    shutil.which("node") is None,
    reason="Node.js is required for generated screen-text runtime checks",
)
def test_screen_text_preserves_declared_navigation_semantics(
    tmp_path: Path,
    enterprise_workflow: dict,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow, "screen-text-runtime-app")
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")
    screen_text_source = renderer_js[
        renderer_js.index("function getScreenText"):
        renderer_js.index("ipcRenderer.on('get-elements'")
    ]
    runtime_source = (
        """
const currentScreenId = 'dashboard';
function element(id, tagName, elementType, text) {
  const dataset = { elementId: id };
  if (elementType) dataset.elementType = elementType;
  return {
    dataset,
    tagName,
    textContent: text,
    value: '',
    getBoundingClientRect: () => ({
      bottom: 140,
      left: 20,
      right: 220,
      top: 100,
    }),
    closest: () => null,
  };
}
const document = {
  querySelectorAll: () => [
    element('menu', 'BUTTON', 'menu_item', 'Dashboard'),
    element('tab', 'BUTTON', 'tab', 'Details'),
    element('navigation', 'A', 'navigation', 'Workspace'),
    element('plain-button', 'BUTTON', '', 'Continue'),
    element('plain-link', 'A', '', 'Help'),
  ],
};
const window = { innerHeight: 1080, innerWidth: 1920 };
"""
        + screen_text_source
        + "\nconsole.log(JSON.stringify(getScreenText()));\n"
    )
    runtime_path = tmp_path / "screen-text-runtime.js"
    runtime_path.write_text(runtime_source, encoding="utf-8")
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, str(runtime_path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    types = {element["id"]: element["type"] for element in payload["elements"]}
    assert types == {
        "menu": "menu_item",
        "tab": "tab",
        "navigation": "navigation",
        "plain-button": "button",
        "plain-link": "link",
    }


def test_navigation_elements_are_partitioned_without_dom_duplication(
    tmp_path: Path,
    enterprise_workflow: dict,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow)
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")
    screens = _read_js_constant(renderer_js, "screens")
    navigation = _read_js_constant(renderer_js, "navigation")

    dashboard = screens["dashboard"]
    navigation_ids = [element["id"] for element in dashboard["navigationElements"]]
    content_ids = [element["id"] for element in dashboard["contentElements"]]
    source_ids = [
        element["id"]
        for element in enterprise_workflow["screens"][1]["elements"]
    ]

    assert navigation_ids == ["dashboard-menu", "orders-menu"]
    assert not set(navigation_ids).intersection(content_ids)
    assert sorted(navigation_ids + content_ids) == sorted(source_ids)
    assert len(navigation_ids + content_ids) == len(set(navigation_ids + content_ids))
    assert navigation["dashboard"]["dashboard-menu"] == "dashboard"
    assert navigation["dashboard"]["orders-menu"] == "orders"

    assert "case 'menu_item':" in renderer_js
    assert "case 'link':" in renderer_js
    assert "case 'tab':" in renderer_js
    assert 'role="tab"' in renderer_js
    assert 'aria-current="page"' in renderer_js


def test_tabs_only_map_to_reliable_navigation_targets(tmp_path: Path) -> None:
    app_dir = _materialize(tmp_path, _tab_navigation_workflow(), "tab-navigation-app")
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")
    navigation = _read_js_constant(renderer_js, "navigation")["dashboard"]

    assert "local-tab" not in navigation
    assert "local-link" not in navigation
    assert navigation["action-tab"] == "orders"
    assert navigation["declared-tab"] == "orders"
    assert navigation["matched-tab"] == "orders"
    assert "continue-button" not in navigation

    ambiguous_workflow = _tab_navigation_workflow()
    ambiguous_workflow["screens"].append(
        {
            "id": "archived-orders",
            "name": "Orders",
            "elements": [],
        }
    )
    ambiguous_navigation = PythonAppGenerator(
        ambiguous_workflow,
        tmp_path / "unused-ambiguous-app",
    )._build_navigation()["dashboard"]
    assert "matched-tab" not in ambiguous_navigation


@pytest.mark.skipif(
    shutil.which("node") is None,
    reason="Node.js is required for generated tab runtime checks",
)
def test_local_tab_stays_put_while_explicit_tab_navigates(tmp_path: Path) -> None:
    app_dir = _materialize(
        tmp_path,
        _tab_navigation_workflow(),
        "tab-navigation-runtime-app",
    )
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")
    prelude = renderer_js[: renderer_js.index("function renderElement")]
    prelude = prelude.replace(
        "const { ipcRenderer } = require('electron');",
        "const ipcRenderer = {};",
    )
    bind_navigation = renderer_js[
        renderer_js.index("function bindNavigationControls"):
        renderer_js.index("function renderScreen")
    ]
    runtime_source = (
        prelude
        + r'''
function tabControl(elementId) {
  const attributes = { role: 'tab', 'aria-selected': 'false' };
  const classes = new Set();
  const listeners = {};
  return {
    attributes,
    classes,
    dataset: { elementId },
    listeners,
    tagName: 'BUTTON',
    addEventListener: (name, listener) => { listeners[name] = listener; },
    classList: {
      add: (name) => classes.add(name),
      toggle: (name, enabled) => {
        if (enabled) classes.add(name);
        else classes.delete(name);
      },
    },
    focus: () => {},
    getAttribute: (name) => attributes[name] || null,
    setAttribute: (name, value) => { attributes[name] = value; },
  };
}
const localTab = tabControl('local-tab');
const explicitTab = tabControl('action-tab');
const tabs = [localTab, explicitTab];
const document = {
  querySelectorAll: (selector) => (
    selector.includes('[data-navigation-control]')
    || selector === '#screen-container [role="tab"]'
      ? tabs
      : []
  ),
};
const navigated = [];
const window = { setTimeout: (callback) => callback() };
function renderScreen(screenId) { navigated.push(screenId); }
'''
        + bind_navigation
        + r'''
bindNavigationControls();
localTab.listeners.click({ preventDefault: () => {} });
if (navigated.length !== 0) {
  throw new Error('local-only tab navigated away from the current screen');
}
if (localTab.attributes['aria-selected'] !== 'true' || !localTab.classes.has('active')) {
  throw new Error('local-only tab did not update local selected state');
}
explicitTab.listeners.click({ preventDefault: () => {} });
if (navigated.length !== 1 || navigated[0] !== 'orders') {
  throw new Error('explicit target tab did not navigate to orders');
}
if (
  explicitTab.attributes['aria-selected'] !== 'true'
  || !explicitTab.classes.has('active')
  || localTab.attributes['aria-selected'] !== 'false'
) {
  throw new Error('explicit tab did not update selected state before navigation');
}
console.log('tab navigation runtime passed');
'''
    )
    runtime_path = tmp_path / "tab-navigation-runtime.js"
    runtime_path.write_text(runtime_source, encoding="utf-8")
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, str(runtime_path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "tab navigation runtime passed" in result.stdout


def test_reserved_ids_are_serialized_as_inert_json_data(tmp_path: Path) -> None:
    app_dir = _materialize(tmp_path, _reserved_id_workflow(), "reserved-id-app")
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")
    screens = _read_js_constant(renderer_js, "screens")
    navigation = _read_js_constant(renderer_js, "navigation")

    assert set(screens) == {"__proto__", "constructor", "prototype"}
    assert screens["__proto__"]["title"] == "Prototype Home"
    assert navigation["__proto__"]["constructor"] == "prototype"
    assert navigation["__proto__"]["__proto__"] == "constructor"
    assert "const screensData = JSON.parse(" in renderer_js
    assert "const navigationData = JSON.parse(" in renderer_js
    assert "const screens = ownDataRecord(screensData);" in renderer_js
    assert "const navigation = ownNestedDataRecord(navigationData);" in renderer_js
    assert "Object.hasOwn(record, key)" in renderer_js
    assert "const screens = {" not in renderer_js
    assert "const navigation = {" not in renderer_js


@pytest.mark.skipif(
    shutil.which("node") is None,
    reason="Node.js is required for JS runtime checks",
)
def test_reserved_ids_are_own_retrievable_null_prototype_mappings(
    tmp_path: Path,
) -> None:
    app_dir = _materialize(tmp_path, _reserved_id_workflow(), "reserved-id-runtime-app")
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")
    prelude = renderer_js[: renderer_js.index("function renderElement")]
    prelude = prelude.replace(
        "const { ipcRenderer } = require('electron');",
        "const ipcRenderer = {};",
    )
    runtime_check = (
        prelude
        + r'''
if (Object.getPrototypeOf(screens) !== null) {
  throw new Error('screens must have a null prototype');
}
if (Object.getPrototypeOf(navigation) !== null) {
  throw new Error('navigation must have a null prototype');
}
if (!Object.hasOwn(screens, '__proto__')) {
  throw new Error('reserved screen id is not an own property');
}
if (!Object.hasOwn(navigation, '__proto__')) {
  throw new Error('reserved navigation id is not an own property');
}
const reservedNavigation = ownValue(navigation, '__proto__');
if (Object.getPrototypeOf(reservedNavigation) !== null) {
  throw new Error('nested navigation must have a null prototype');
}
if (!Object.hasOwn(reservedNavigation, 'constructor')) {
  throw new Error('reserved element id is not an own property');
}
currentScreenId = '__proto__';
if (navigationTarget('constructor') !== 'prototype') {
  throw new Error('constructor navigation was not retrievable');
}
if (navigationTarget('__proto__') !== 'constructor') {
  throw new Error('__proto__ navigation was not retrievable');
}
if (ownValue(screens, '__proto__').title !== 'Prototype Home') {
  throw new Error('__proto__ screen was not retrievable');
}
if (Object.prototype.polluted !== undefined) {
  throw new Error('Object.prototype was mutated');
}
console.log('reserved-id runtime passed');
'''
    )
    runtime_path = tmp_path / "reserved-id-runtime.js"
    runtime_path.write_text(runtime_check, encoding="utf-8")
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, str(runtime_path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "reserved-id runtime passed" in result.stdout


def test_login_uses_minimal_shell_and_keeps_all_workflow_ids(
    tmp_path: Path,
    enterprise_workflow: dict,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow)
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")
    styles_css = (app_dir / "src/renderer/styles.css").read_text(encoding="utf-8")
    screens = _read_js_constant(renderer_js, "screens")

    sign_in = screens["sign-in"]
    expected_ids = {
        element["id"]
        for element in enterprise_workflow["screens"][0]["elements"]
    }
    rendered_ids = {element["id"] for element in sign_in["contentElements"]}

    assert sign_in["minimalShell"] is True
    assert sign_in["navigationElements"] == []
    assert rendered_ids == expected_ids
    assert screens["dashboard"]["minimalShell"] is False
    assert '.app-shell[data-shell-mode="minimal"] .sidebar' in styles_css
    assert '.app-shell[data-shell-mode="minimal"] .form' in styles_css


def test_llm_text_is_escaped_before_reaching_generated_html(
    tmp_path: Path,
    enterprise_workflow: dict,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow)
    index_html = (app_dir / "src/renderer/index.html").read_text(encoding="utf-8")
    renderer_js = (app_dir / "src/renderer/renderer.js").read_text(encoding="utf-8")

    assert '&lt;script&gt;alert(&quot;name&quot;)&lt;/script&gt;' in index_html
    assert '<script>alert("name")</script>' not in index_html
    assert '<img src=x onerror="bad()">' not in renderer_js
    assert "</option><script>bad()</script>" not in renderer_js
    assert "\\\\u003cimg src=x onerror=" in renderer_js
    assert "\\\\u003c/option\\\\u003e\\\\u003cscript\\\\u003ebad()" in renderer_js
    assert "function escapeHtml(value)" in renderer_js
    assert "function escapeAttribute(value)" in renderer_js
    assert "escapeHtml(elementLabel(el))" in renderer_js
    assert "escapeAttribute(optionText)" in renderer_js


@pytest.mark.parametrize(
    ("style", "marker"),
    [
        ("modern web", "Modern Web/SaaS Enterprise Shell"),
        ("dark", "Dark Enterprise Shell"),
        ("SAP enterprise", "SAP Enterprise Shell"),
        ("Windows 95", "Windows 95/98 Enterprise Shell"),
        ("DOS terminal", "DOS Terminal Enterprise Shell"),
    ],
)
def test_all_supported_styles_emit_shell_theme(
    tmp_path: Path,
    enterprise_workflow: dict,
    style: str,
    marker: str,
) -> None:
    workflow = copy.deepcopy(enterprise_workflow)
    workflow["style"] = style
    app_dir = _materialize(tmp_path, workflow, style.replace(" ", "-").lower())
    styles_css = (app_dir / "src/renderer/styles.css").read_text(encoding="utf-8")

    assert marker in styles_css
    assert ".top-bar" in styles_css
    assert ".shell-nav-item" in styles_css
    assert ".content-pane" in styles_css
    assert ":focus-visible" in styles_css
    assert "@media (max-width: 960px)" in styles_css


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required for JS syntax checks")
def test_generated_javascript_passes_node_check(
    tmp_path: Path,
    enterprise_workflow: dict,
) -> None:
    app_dir = _materialize(tmp_path, enterprise_workflow)
    node = shutil.which("node")
    assert node is not None

    for generated_js in (
        app_dir / "src/main/index.js",
        app_dir / "src/renderer/renderer.js",
    ):
        result = subprocess.run(
            [node, "--check", str(generated_js)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
