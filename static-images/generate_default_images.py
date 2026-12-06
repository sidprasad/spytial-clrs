#!/usr/bin/env python3
"""Render annotated and annotation-free images from the CLRS notebooks.

Both outputs are produced from the same notebook source and ``diagram(...)``
call.  For the default set, annotation decorators are replaced with identity
decorators before the notebook cells execute, so the object graph is unchanged
while the generated Spytial specification is empty.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK_DIR = REPO_ROOT / "src"
STATIC_IMAGES_DIR = REPO_ROOT / "static-images"

# Match the panels saved as *-clrs.png, independent of interactive notebook
# view switches. Apply these to both image sets before decorators execute.
REFERENCE_VIEWS = {
    "huffman.ipynb": {"HUFFMAN_VIEW": "b"},
    "heaps.ipynb": {"HEAP_VIEW": "a", "FIB_VIEW": "a"},
    "trees.ipynb": {"RBT_VIEW": "c"},
    "graphs.ipynb": {"SCC_VIEW": "b"},
    "disjoint-sets.ipynb": {"VIEW": "FOREST_ONLY"},
    "linked-lists.ipynb": {"VIEW": "LINEAR"},
}


@dataclass(frozen=True)
class Target:
    name: str
    notebook: str
    diagram_call: int
    output: str

    def output_for(self, image_set: str) -> str:
        if image_set == "default":
            return self.output
        if image_set == "annotated":
            return self.output.replace("-spytial-default.png", "-spytial.png")
        raise ValueError(f"unknown image set: {image_set}")


TARGETS = (
    Target("binarytree", "trees.ipynb", 0, "binarytree/binarytree-spytial-default.png"),
    Target("disjoint-set", "disjoint-sets.ipynb", 0, "disjoint-set/disjoint-set-spytial-default.png"),
    Target("unweighted-graph", "graphs.ipynb", 0, "unweighted-graph/unweighted-graph-spytial-default.png"),
    Target("topo-sort", "graphs.ipynb", 6, "topo-sort/topo-sort-spytial-default.png"),
    Target("weighted-graph", "graphs.ipynb", 7, "weighted-graph/weighted-graph-spytial-default.png"),
    Target("mst", "graphs.ipynb", 3, "mst/mst-spytial-default.png"),
    Target("scc", "graphs.ipynb", 2, "scc/scc-spytial-default.png"),
    Target("directhash", "hash-tables.ipynb", 0, "directhash/directhash-spytial-default.png"),
    Target("chainedhash", "hash-tables.ipynb", 1, "chainedhash/chainedhash-spytial-default.png"),
    Target("maxheap", "heaps.ipynb", 0, "maxheap/max-heap-spytial-default.png"),
    Target("fibonacci-heap", "heaps.ipynb", 1, "fibonacci-heap/fibonacci-heap-spytial-default.png"),
    Target("huffman", "huffman.ipynb", 0, "huffman/huffman-spytial-default.png"),
    Target("doublylinkedlist", "linked-lists.ipynb", 1, "doublylinkedlist/doublylinkedlist-spytial-default.png"),
    Target(
        "circulardoublylinkedlist",
        "linked-lists.ipynb",
        5,  # Figure 10.4(b), after the singly linked and three doubly linked views.
        "circulardoublylinkedlist/circulardoublylinkedlist-spytial-default.png",
    ),
    Target("memo", "memoization.ipynb", 0, "memo/memo-spytial-default.png"),
    Target("stack", "stacksqueues.ipynb", 0, "stack/stack-spytial-default.png"),
    # Figure 10.2(b): after enqueueing 17, 3, and 5 (call 3 is panel a).
    Target("queue", "stacksqueues.ipynb", 4, "queue/queue-spytial-default.png"),
    Target("bst", "trees.ipynb", 2, "bst/bst-spytial-default.png"),
    Target("rbt", "trees.ipynb", 3, "rbt/rbt-spytial-default.png"),
    Target("ost", "trees.ipynb", 4, "ost/ost-spytial-default.png"),
    Target("btree", "trees.ipynb", 6, "btree/btree-spytial-default.png"),
    Target("veb", "trees.ipynb", 7, "veb/veb-spytial-default.png"),
    Target("intervaltree", "trees.ipynb", 5, "intervaltree/interval-tree-spytial-default.png"),
)


ANNOTATION_FACTORIES = (
    "align",
    "apply_if",
    "atomStyle",
    "attribute",
    "edgeStyle",
    "group",
    "hideAtom",
    "hideField",
    "inferredEdge",
    "orientation",
    "size",
    "tag",
)


class NotebookComplete(Exception):
    """Stop a notebook once its last requested diagram has been captured."""


def identity_annotation(*_args: Any, **_kwargs: Any):
    return lambda obj: obj


def disable_annotations(namespace: dict[str, Any]) -> None:
    for name in ANNOTATION_FACTORIES:
        namespace[name] = identity_annotation
    namespace["dont_inherit_directives"] = lambda obj: obj


def execute_notebook(
    notebook_name: str,
    targets: dict[int, Target],
    html_dir: Path,
    image_set: str,
) -> list[tuple[Target, Path]]:
    from spytial import diagram as spytial_diagram
    from spytial.visualizer import _detect_optimal_size

    namespace: dict[str, Any] = {}
    exec("from spytial import *\nfrom spytial.annotations import *", namespace)
    if image_set == "default":
        disable_annotations(namespace)

    captures: list[tuple[Target, Path]] = []
    call_index = 0
    final_call = max(targets)

    def capture_diagram(obj: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal call_index
        index = call_index
        call_index += 1
        target = targets.get(index)
        if target is not None:
            requested_method = kwargs.pop("method", None) or "inline"
            width = kwargs.pop("width", None)
            height = kwargs.pop("height", None)
            title = kwargs.pop("title", None) or f"{target.name} Spytial {image_set}"
            detected_width, detected_height = _detect_optimal_size(obj, requested_method)
            html_path = html_dir / f"{target.name}-{image_set}.html"

            previous_cwd = Path.cwd()
            try:
                os.chdir(html_dir)
                generated = Path(
                    spytial_diagram(
                        obj,
                        *args,
                        method="file",
                        auto_open=False,
                        width=width or detected_width,
                        height=height or detected_height,
                        title=title,
                        **kwargs,
                    )
                )
                text = generated.read_text(encoding="utf-8")
                if image_set == "default":
                    empty_spec = "constraints: []\ndirectives: []\n"
                    # Spytial emits either a template literal or a JSON string.
                    literals = (f"`{empty_spec}`", json.dumps(empty_spec))
                    if not any(f"const cndSpec = {literal};" in text for literal in literals):
                        raise RuntimeError(f"{target.name}: generated specification was not empty")
                generated.replace(html_path)
            finally:
                os.chdir(previous_cwd)

            captures.append((target, html_path))
            print(
                f"captured {target.name} {image_set} from {notebook_name} diagram call {index}",
                flush=True,
            )

        if index >= final_call:
            raise NotebookComplete

    namespace["diagram"] = capture_diagram
    notebook = json.loads((NOTEBOOK_DIR / notebook_name).read_text(encoding="utf-8"))

    try:
        for cell_index, cell in enumerate(notebook["cells"]):
            if cell.get("cell_type") != "code" or cell_index == 0:
                continue
            source = "".join(cell.get("source", []))
            tree = ast.parse(source)
            views = REFERENCE_VIEWS.get(notebook_name, {})
            for statement in tree.body:
                if isinstance(statement, ast.Assign):
                    names = [target.id for target in statement.targets if isinstance(target, ast.Name)]
                    for name in names:
                        if name in views:
                            statement.value = ast.copy_location(ast.Constant(views[name]), statement.value)
            exec(compile(ast.fix_missing_locations(tree), f"{notebook_name}:cell-{cell_index}", "exec"), namespace)
    except NotebookComplete:
        pass

    missing = sorted(set(targets) - {target.diagram_call for target, _ in captures})
    if missing:
        raise RuntimeError(f"{notebook_name}: did not reach diagram calls {missing}")
    return captures


def localize_assets(html_path: Path, assets_dir: Path | None) -> None:
    if assets_dir is None:
        return
    from spytial.core_assets import (
        SPYTIAL_CORE_BROWSER_BUNDLE_URL,
        SPYTIAL_CORE_COMPONENTS_BUNDLE_URL,
        SPYTIAL_CORE_COMPONENTS_CSS_URL,
    )

    text = html_path.read_text(encoding="utf-8")
    for url in (SPYTIAL_CORE_BROWSER_BUNDLE_URL, SPYTIAL_CORE_COMPONENTS_BUNDLE_URL, SPYTIAL_CORE_COMPONENTS_CSS_URL):
        asset = assets_dir.resolve() / url.rsplit("/", 1)[-1]
        text = text.replace(url, asset.as_uri())
    html_path.write_text(text, encoding="utf-8")


def chrome_major(binary: Path) -> str:
    output = subprocess.check_output([str(binary), "--version"], text=True)
    return output.strip().split()[-1].split(".", 1)[0]


def find_chromedriver(chrome_binary: Path) -> Path | None:
    major = chrome_major(chrome_binary)
    cached = Path.home() / ".cache" / "selenium" / "chromedriver" / "mac-arm64" / major
    matches = sorted(cached.glob("*/chromedriver"), reverse=True)
    return matches[0] if matches else None


def create_driver(download_dir: Path, chrome_binary: Path):
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service

    options = Options()
    options.binary_location = str(chrome_binary)
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--allow-file-access-from-files")
    options.add_argument("--window-size=1920,1200")
    options.add_experimental_option(
        "prefs",
        {
            "download.default_directory": str(download_dir),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True,
        },
    )
    driver_path = find_chromedriver(chrome_binary)
    service = Service(str(driver_path)) if driver_path else Service()
    driver = webdriver.Chrome(service=service, options=options)
    driver.set_page_load_timeout(180)
    driver.set_script_timeout(180)
    driver.execute_cdp_cmd(
        "Page.setDownloadBehavior",
        {"behavior": "allow", "downloadPath": str(download_dir)},
    )
    return driver


def export_png(
    driver: Any, html_path: Path, output_path: Path, download_dir: Path, *, fit_content: bool = False
) -> None:
    for path in download_dir.iterdir():
        if path.is_file():
            path.unlink()

    driver.get(html_path.as_uri())
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        state = driver.execute_script(
            "return {"
            "error: document.getElementById('error-message')?.textContent || '',"
            "done: (() => {"
            "const graph = document.getElementById('graph-container');"
            "const root = graph?.shadowRoot;"
            "const loading = root?.querySelector('#loading');"
            "const svg = root?.querySelector('#svg');"
            "return Boolean(graph?.currentLayout && svg?.childElementCount && !loading?.classList.contains('visible'));"
            "})()"
            "};"
        )
        if state["error"].strip():
            raise RuntimeError(f"{output_path.name}: browser render error: {state['error'].strip()}")
        if state["done"]:
            break
        time.sleep(0.25)
    else:
        raise TimeoutError(f"{output_path.name}: render did not complete")

    time.sleep(0.5)

    result = driver.execute_async_script("""
        const [fitContent, done] = arguments;
        const graph = document.getElementById('graph-container');
        async function capture() {
          if (fitContent) {
            // Frame and snapshot together so a pending zoom cannot move the diagram between them.
            const svg = graph.shadowRoot.querySelector('#svg');
            const diagram = svg.querySelector('g.zoomable');
            const {x, y, width, height} = diagram.getBBox();
            if (!(width > 0 && height > 0)) throw new Error('Empty diagram bounds');
            const margin = Math.max(12, 0.04 * Math.min(width, height));
            // Spytial exports at 3x, giving large diagrams up to 7200 pixels on the longer side.
            const scale = Math.min(1, 2400 / (Math.max(width, height) + 2 * margin));
            const w = Math.ceil((width + 2 * margin) * scale);
            const h = Math.ceil((height + 2 * margin) * scale);
            svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
            diagram.setAttribute('transform', `scale(${scale}) translate(${margin - x}, ${margin - y})`);
          }
          await graph.takeScreenshot();
        }
        capture().then(() => done('ok')).catch(error => done('error: ' + error));
    """, fit_content)
    if result != "ok":
        raise RuntimeError(f"{output_path.name}: screenshot failed: {result}")

    deadline = time.monotonic() + 60
    downloaded: Path | None = None
    while time.monotonic() < deadline:
        partials = list(download_dir.glob("*.crdownload"))
        pngs = list(download_dir.glob("*.png"))
        if pngs and not partials:
            downloaded = max(pngs, key=lambda path: path.stat().st_mtime_ns)
            break
        time.sleep(0.2)
    if downloaded is None:
        raise TimeoutError(f"{output_path.name}: PNG download did not finish")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(downloaded), output_path)
    print(f"wrote {output_path.relative_to(REPO_ROOT)}", flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--only",
        nargs="*",
        choices=sorted(target.name for target in TARGETS),
        help="Generate only the named structures (default: all).",
    )
    parser.add_argument(
        "--sets",
        nargs="+",
        choices=("annotated", "default"),
        default=("annotated", "default"),
        help="Image sets to generate (default: annotated and default).",
    )
    parser.add_argument(
        "--assets-dir",
        type=Path,
        help="Directory containing the three browser assets for the installed Spytial Core version.",
    )
    parser.add_argument(
        "--chrome",
        type=Path,
        default=Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    selected_names = set(args.only or [target.name for target in TARGETS])
    selected = [target for target in TARGETS if target.name in selected_names]
    by_notebook: dict[str, dict[int, Target]] = {}
    for target in selected:
        by_notebook.setdefault(target.notebook, {})[target.diagram_call] = target

    image_sets = tuple(dict.fromkeys(args.sets))

    with tempfile.TemporaryDirectory(prefix="spytial-export-") as temporary:
        temp_dir = Path(temporary)
        html_dir = temp_dir / "html"
        download_dir = temp_dir / "downloads"
        html_dir.mkdir()
        download_dir.mkdir()

        captures: list[tuple[str, Target, Path]] = []
        for image_set in image_sets:
            for notebook_name, targets in by_notebook.items():
                captures.extend(
                    (image_set, target, html_path)
                    for target, html_path in execute_notebook(
                        notebook_name, targets, html_dir, image_set
                    )
                )
        for _, _, html_path in captures:
            localize_assets(html_path, args.assets_dir)

        driver = create_driver(download_dir, args.chrome)
        try:
            for image_set, target, html_path in captures:
                export_png(
                    driver,
                    html_path,
                    STATIC_IMAGES_DIR / target.output_for(image_set),
                    download_dir,
                    fit_content=image_set == "annotated",
                )
        finally:
            driver.quit()

    counts = ", ".join(f"{len(selected)} {image_set}" for image_set in image_sets)
    print(f"generated {counts} images", flush=True)


if __name__ == "__main__":
    main()
