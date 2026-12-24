#!/usr/bin/env python3
"""Daily catalog check (run by .github/workflows/update-catalog.yml; stdlib only).

  python3 -I tools/update.py plan PLAN.json            # look only: what changed upstream (writes PLAN.json, changes nothing)
  python3 -I tools/update.py bump ID PLAN.json BODY.md # apply ONE version bump from the plan to this checkout
  python3 -I tools/update.py ratings PLAN.json BODY.md # apply the rating changes from the plan to this checkout

For every extension in index.json that upstream.json knows:
  - `amo`: the rating from the Firefox Add-ons API (ratings.average rounded to 2 places, ratings.count; checked to be a
    finite number 0–5 and a count ≥ 0, as Scripts/extensions-index.py checks it);
  - `github` + `asset`: the official repository's newest non-prerelease release with an asset matching the shell-style
    pattern. When that package's manifest version is newer than the listed one, `bump` rebuilds the ZIP the way the
    ExpanseOS repository's Scripts/extensions-index.py builds it (same files, fixed times, deflated), removes the old ZIP and
    changes the entry's version, zipURL and sha256. The permissions the browser grants are NOT changed: a package that asks
    for any permission or site the entry does not grant is flagged for review.

Each bump becomes its own pull request (the workflow); ratings share one. BODY.md is that pull request's text. Everything
that comes from upstream (release names, uploader, error text) is escaped before it goes into Markdown. Nothing is pushed here.
"""
import fnmatch, hashlib, io, json, math, os, re, sys, tempfile, urllib.parse, urllib.request, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_NAMES = {".DS_Store", "Thumbs.db"}
SKIP_SUFFIXES = (".map",)
VERSION = re.compile(r"^\d{1,9}(\.\d{1,9}){0,3}$")
MAX_DOWNLOAD = 150 * 1024 * 1024       # the release asset
MAX_UNPACKED = 400 * 1024 * 1024       # its files, unpacked
MAX_FILES = 20000
MAX_ZIP = 95 * 1024 * 1024             # the rebuilt ZIP (GitHub refuses files over 100 MB)


def md(text):
    """Untrusted text, safe in Markdown: no mentions, links, code spans, table breaks or HTML."""
    s = str(text).replace("\\", "\\\\")
    for ch in "[]`|":
        s = s.replace(ch, "\\" + ch)
    return s.replace("@", "&#64;").replace("<", "&lt;").replace(">", "&gt;").replace("\r", " ").replace("\n", " ")


def fetch(url, accept="application/json"):
    headers = {"Accept": accept, "User-Agent": "expanseos-extensions-catalog"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        data = r.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ValueError(f"larger than {MAX_DOWNLOAD // 1024 // 1024} MB")
    return data


def version_tuple(v):
    return tuple(int(x) for x in v.split("."))


def build_zip(folder, target):
    """The same packaging as Scripts/extensions-index.py `build_zip` (keep the two in step)."""
    root = os.path.realpath(folder)
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for f in sorted(filenames):
            if f in SKIP_NAMES or f.endswith(SKIP_SUFFIXES):
                continue
            full = os.path.join(dirpath, f)
            if os.path.islink(full):
                raise ValueError(f"{f} is a symbolic link (not allowed in a package)")
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel.startswith("../") or rel.startswith("/"):
                raise ValueError(f"{f} is outside the package")
            files.append((rel, full))
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel, full in files:
            info = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(full, "rb") as fh:
                z.writestr(info, fh.read())
    if os.path.getsize(target) > MAX_ZIP:
        os.remove(target)
        raise ValueError(f"the rebuilt ZIP is over {MAX_ZIP // 1024 // 1024} MB")
    return len(files)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def unpack(data, into):
    """Unzips an untrusted package: size and file-count caps, no absolute paths, no `..`, no links. Returns the folder
    holding manifest.json."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        members = z.infolist()
        if len(members) > MAX_FILES:
            raise ValueError(f"more than {MAX_FILES} files")
        if sum(m.file_size for m in members) > MAX_UNPACKED:
            raise ValueError(f"over {MAX_UNPACKED // 1024 // 1024} MB unpacked")
        for m in members:
            name = m.filename
            if name.startswith("/") or "\\" in name or any(p == ".." for p in name.split("/")):
                raise ValueError(f"unsafe path in the package: {name!r}")
            if (m.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"symbolic link in the package: {name!r}")
        z.extractall(into)
    found = sorted((p for p, _, fs in os.walk(into) if "manifest.json" in fs), key=lambda p: p.count(os.sep))
    if not found:
        raise ValueError("no manifest.json in the package")
    return found[0]


def newest_release(repo, pattern):
    releases = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases?per_page=20"))
    for r in releases:
        if r.get("prerelease") or r.get("draft"):
            continue
        for a in r.get("assets", []):
            if fnmatch.fnmatchcase(a["name"], pattern):
                return {"tag": r["tag_name"], "asset": a["name"], "url": a["browser_download_url"],
                        "uploader": (a.get("uploader") or {}).get("login", "?"), "updatedAt": a.get("updated_at", "?")}
    return None


def is_host(p):
    return isinstance(p, str) and (p == "<all_urls>" or "://" in p)


def asked_for_more(manifest, entry):
    """Everything the package asks for that the entry does not grant: API permissions (and any non-string entry, as JSON),
    host_permissions, optional_host_permissions and host patterns listed among MV2 permissions."""
    listed = list(manifest.get("permissions", [])) + list(manifest.get("optional_permissions", []))
    hosts = [p for p in listed if is_host(p)] + list(manifest.get("host_permissions", [])) + list(manifest.get("optional_host_permissions", []))
    apis = [p for p in listed if not is_host(p)]
    granted, granted_hosts = set(entry.get("permissions", [])), set(entry.get("hostPermissions", []))
    out = sorted({p for p in apis if isinstance(p, str) and p not in granted})
    out += sorted({json.dumps(p) for p in apis + hosts if not isinstance(p, str)})
    out += sorted({p for p in hosts if isinstance(p, str) and p not in granted_hosts})
    return out


def rating_from(r):
    avg, count = r.get("average"), r.get("count")
    if not (isinstance(avg, (int, float)) and not isinstance(avg, bool) and math.isfinite(avg) and 0 <= avg <= 5):
        raise ValueError(f"rating average {avg!r} is not a number 0–5")
    if not (isinstance(count, int) and not isinstance(count, bool) and count >= 0):
        raise ValueError(f"rating count {count!r} is not a whole number ≥ 0")
    return {"average": round(float(avg), 2), "count": count, "source": "firefox-addons"}


def load():
    index = json.load(open(os.path.join(ROOT, "index.json"), encoding="utf-8"))
    upstream = json.load(open(os.path.join(ROOT, "upstream.json"), encoding="utf-8")).get("extensions", {})
    return index, upstream


def save(index):
    with open(os.path.join(ROOT, "index.json"), "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def plan(out_path):
    index, upstream = load()
    ratings, bumps, problems = {}, [], []
    for entry in index["extensions"]:
        ext_id, up = entry["id"], upstream.get(entry["id"], {})
        if up.get("amo"):
            try:
                new = rating_from(json.loads(fetch(f"https://addons.mozilla.org/api/v5/addons/addon/{urllib.parse.quote(up['amo'])}/"))["ratings"])
                if entry.get("rating") != new:
                    ratings[ext_id] = new
            except Exception as e:  # one store hiccup never stops the rest
                problems.append(f"{entry['name']}: rating not refreshed ({e})")
        if up.get("github") and up.get("asset"):
            try:
                found = newest_release(up["github"], up["asset"])
                if not found:
                    problems.append(f"{entry['name']}: no release in {up['github']} has an asset matching {up['asset']}")
                    continue
                with tempfile.TemporaryDirectory() as tmp:
                    folder = unpack(fetch(found["url"], accept="application/octet-stream"), tmp)
                    manifest = json.load(open(os.path.join(folder, "manifest.json"), encoding="utf-8-sig"))
                version = str(manifest.get("version", ""))
                if not VERSION.match(version):
                    problems.append(f"{entry['name']}: {found['asset']} ({found['tag']}) has version {version!r}, not dotted numbers")
                elif version_tuple(version) > version_tuple(entry["version"]):
                    bumps.append(dict(found, id=ext_id, name=entry["name"], repo=up["github"], fromVersion=entry["version"], version=version,
                                      more=asked_for_more(manifest, entry)))
            except Exception as e:
                problems.append(f"{entry['name']}: update not checked ({e})")
    json.dump({"ratings": ratings, "bumps": bumps, "problems": problems}, open(out_path, "w", encoding="utf-8"), indent=2)
    print(f"plan: {len(bumps)} version bump(s), {len(ratings)} rating change(s), {len(problems)} problem(s)")
    for b in bumps:
        print(f"bump {b['id']} {b['version']}")


def footer(p):
    lines = ["", "Daily catalog check (tools/update.py). Nothing here is published until this pull request is merged."]
    if p["problems"]:
        lines += ["", "Not checked:"] + [f"- {md(x)}" for x in p["problems"]]
    return lines


def apply_bump(ext_id, plan_path, body_path):
    p = json.load(open(plan_path, encoding="utf-8"))
    b = next(x for x in p["bumps"] if x["id"] == ext_id)
    index, _ = load()
    entry = next(e for e in index["extensions"] if e["id"] == ext_id)
    with tempfile.TemporaryDirectory() as tmp:
        folder = unpack(fetch(b["url"], accept="application/octet-stream"), tmp)
        version = str(json.load(open(os.path.join(folder, "manifest.json"), encoding="utf-8-sig")).get("version", ""))
        if version != b["version"]:
            raise SystemExit(f"{ext_id}: the asset changed since the plan ({b['version']} → {version!r})")
        zip_name = f"{ext_id}-{version}.zip"
        build_zip(folder, os.path.join(ROOT, zip_name))
    if entry["zipURL"] != zip_name and os.path.exists(os.path.join(ROOT, entry["zipURL"])):
        os.remove(os.path.join(ROOT, entry["zipURL"]))
    entry.update(version=version, zipURL=zip_name, sha256=sha256(os.path.join(ROOT, zip_name)))
    save(index)
    tag_url = f"https://github.com/{b['repo']}/releases/tag/{urllib.parse.quote(b['tag'], safe='')}"
    lines = [f"**{md(b['name'])} {md(b['fromVersion'])} → {md(version)}: needs a test in ExpanseOS before merging.**", "",
             f"- Release: [{md(b['tag'])}]({tag_url})", f"- Asset: `{b['asset'].replace('`', '')}`",
             f"- Uploaded by: {md(b['uploader'])}, updated {md(b['updatedAt'])}",
             f"- SHA-256 of the rebuilt ZIP: `{entry['sha256']}`"]
    if b["more"]:
        lines += ["", "**It asks for more than the browser grants it (not granted; review before merging):** " + ", ".join(md(x) for x in b["more"])]
    open(body_path, "w", encoding="utf-8").write("\n".join(lines + footer(p)) + "\n")


def apply_ratings(plan_path, body_path):
    p = json.load(open(plan_path, encoding="utf-8"))
    index, _ = load()
    rows = []
    for e in index["extensions"]:
        new = p["ratings"].get(e["id"])
        if new:
            old = e.get("rating") or {}
            rows.append(f"| {md(e['name'])} | {old.get('average', '–')} ({old.get('count', 0)}) | {new['average']} ({new['count']}) |")
            e["rating"] = new
    save(index)
    lines = ["Ratings from Firefox Add-ons.", "", "| Extension | Was | Now |", "|---|---|---|"] + rows
    open(body_path, "w", encoding="utf-8").write("\n".join(lines + footer(p)) + "\n")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["plan"] and len(a) == 2:
        plan(a[1])
    elif a[:1] == ["bump"] and len(a) == 4:
        apply_bump(a[1], a[2], a[3])
    elif a[:1] == ["ratings"] and len(a) == 3:
        apply_ratings(a[1], a[2])
    else:
        sys.exit(__doc__)
