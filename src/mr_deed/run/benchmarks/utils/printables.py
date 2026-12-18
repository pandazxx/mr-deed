"""Popular mechanical models from printables.com for the copier benchmark (issue #25).

The listing comes from Printables' public GraphQL API (no account needed): `morePrints` ordered by likes
in the chosen categories (default: Mechanical Parts). Each STL is fetched from Printables' file host, where
it sits next to the preview image the API points at, and its size is checked against the API's `fileSize`. The manifest
records model, author, URL and licence for attribution; only Creative Commons licences are kept by
default. MakerWorld has no anonymous API (its search answers empty and model pages answer 403), so it
is not a source here.
"""

import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import requests
import trimesh

API = "https://api.printables.com/graphql/"
FILES = "https://files.printables.com/"
HEADERS = {
    "Content-Type": "application/json",
    "Origin": "https://www.printables.com",
    "Referer": "https://www.printables.com/",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) mr-deed-cad-copier-benchmark",
    "graphql-client-version": "v2",
}
MECHANICAL_PARTS = "51"
CATEGORIES = {"mechanical-parts": MECHANICAL_PARTS, "tools": "49", "engineering": "93"}
"""Printables category ids for `--printables-category` (Hobby & Makers > Mechanical Parts and Tools,
Learning > Engineering); any other id from Printables' `categories` query works too."""
FIELDS = (
    "id name slug likesCount downloadCount license { name } user { publicUsername } "
    "stls { id name fileSize filePreviewPath }"
)


@dataclass
class FetchConfig:
    categories: tuple[str, ...] = (MECHANICAL_PARTS,)
    count: int = 10
    """Closed STL files to keep per category (a model listed in two categories is kept once)."""
    max_file_bytes: int = 4_000_000
    licenses: tuple[str, ...] = ("Creative Commons",)
    """Accepted licence name prefixes."""
    page_size: int = 25


def graphql(query: str) -> dict:
    response = requests.post(API, headers=HEADERS, json={"query": query}, timeout=60)
    response.raise_for_status()
    time.sleep(1)  # the API throttles bursts
    return response.json()["data"]


def popular(category: str, limit: int, cursor: str = "") -> dict:
    """One page of the category's most-liked models: `items` and the `cursor` of the next page."""
    after = f", cursor: {json.dumps(cursor)}" if cursor else ""
    query = f'{{ morePrints(limit: {limit}, categoryId: "{category}", ordering: "-likes_count"{after}) {{ cursor items {{ {FIELDS} }} }} }}'
    return graphql(query)["morePrints"]


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def stl_url(stl: dict) -> str:
    """The STL sits beside its preview image `<slug>_preview.png` in the file's `/stls/` folder, as
    `<slug>.stl`; newer uploads keep their preview elsewhere and give '' (no public path is known)."""
    folder, _, preview = stl["filePreviewPath"].rpartition("/")
    if "/stls/" not in folder or not preview.endswith("_preview.png"):
        return ""
    return f"{FILES}{folder}/{preview.removesuffix('_preview.png')}.stl"


def candidate_files(item: dict, max_bytes: int) -> list[dict]:
    return [
        stl
        for stl in item["stls"]
        if stl["name"].lower().endswith(".stl") and 0 < stl["fileSize"] <= max_bytes and stl_url(stl)
    ]


def download(url: str, path: Path, size: int) -> str:
    """Fetch the file and check its size against the API's; returns the problem, '' when the file is fine."""
    response = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=120)
    if not response.ok:
        return f"HTTP {response.status_code} for {url}"
    if len(response.content) != size:
        return f"{url}: got {len(response.content)} bytes, the API says {size}"
    path.write_bytes(response.content)
    return ""


def mesh_info(path: Path) -> dict:
    """Facts about a downloaded mesh, as it is: open meshes are reported, never repaired."""
    mesh = trimesh.load(path, force="mesh")
    return {
        "closed": bool(mesh.is_watertight),
        "bodies": len(mesh.split(only_watertight=False, repair=False, engine="scipy")),
        "faces": len(mesh.faces),
        "volume_mm3": round(float(mesh.volume), 1) if mesh.is_watertight else None,
        "extents_mm": np.round(mesh.extents, 1).tolist(),
    }


def fetch(out_dir: Path, config: FetchConfig = FetchConfig()) -> list[dict]:
    """Download `config.count` closed STLs of each category's most-liked models into `out_dir` (one file per
    model) and write manifest.json (kept) and skipped.json (why the others were left out)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    kept, skipped = [], []
    for category in config.categories:
        fetch_category(category, out_dir, config, kept, skipped)
    (out_dir / "manifest.json").write_text(json.dumps(kept, indent=2))
    (out_dir / "skipped.json").write_text(json.dumps(skipped, indent=2))
    return kept


def fetch_category(category: str, out_dir: Path, config: FetchConfig, kept: list[dict], skipped: list[dict]) -> None:
    """Append up to `config.count` new models of one category to `kept`, and the rejected ones to `skipped`."""
    seen, target, cursor = {record["id"] for record in kept}, len(kept) + config.count, ""
    while len(kept) < target:
        page = popular(category, config.page_size, cursor)
        for item in page["items"]:
            if len(kept) >= target:
                break
            if item["id"] in seen:
                continue
            record = {
                "id": item["id"],
                "name": item["name"],
                "author": item["user"]["publicUsername"],
                "url": f"https://www.printables.com/model/{item['id']}-{item['slug']}",
                "license": item["license"]["name"],
                "likes": item["likesCount"],
                "category": category,
            }
            if not item["license"]["name"].startswith(config.licenses):
                skipped.append(record | {"reason": "licence not accepted"})
                continue
            files = candidate_files(item, config.max_file_bytes)
            if not files:
                skipped.append(record | {"reason": "no fetchable STL under the size limit"})
                continue
            path = out_dir / f"{item['id']}_{slugify(files[0]['name'][:-4])}.stl"
            if problem := download(stl_url(files[0]), path, files[0]["fileSize"]):
                skipped.append(record | {"reason": problem, "source_file": files[0]["name"]})
                continue
            info = mesh_info(path)
            if not info["closed"]:
                path.unlink()
                skipped.append(record | {"reason": "mesh not closed", "source_file": files[0]["name"]})
                continue
            seen.add(item["id"])
            kept.append(
                record
                | {"file": path.name, "source_file": files[0]["name"], "stl_url": stl_url(files[0])}
                | {"bytes": files[0]["fileSize"], "sha256": sha256(path)}
                | info
            )
        cursor = page["cursor"]
        if not page["items"] or not cursor:
            break


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch_listed(records: list[dict], out_dir: Path) -> list[Path]:
    """The STLs of manifest records (`fetch` writes a manifest; config/extra/cad_copier_real_parts.json is the
    copier's fixed real-part set), downloaded into `out_dir` unless already there, each checked against its
    sha256 so every run scores the same files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for record in records:
        path = out_dir / record["file"]
        if not path.exists() and (problem := download(record["stl_url"], path, record["bytes"])):
            raise RuntimeError(problem)
        if sha256(path) != record["sha256"]:
            raise ValueError(f"{path} does not match the manifest's sha256; delete it to download it again")
        paths.append(path)
    return paths
