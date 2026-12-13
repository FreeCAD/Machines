#!/usr/bin/env python3
# SPDX-License-Identifier: CC-BY-SA-4.0
"""Write index.json for this library of FreeCAD CAM machines: each machine definition (.fcm)
under Resources/Machines, what it is, and the sha256 a download is checked against, with the
sha256 of each earlier version and the commit it was in. A machine's other files are listed
with it the same way: its 3D model, the FreeCAD file its "model" names (a path from the .fcm's
folder, inside this library). A machine with a model gets the thumbnail FreeCAD saved in it,
written to thumbnails/ at the same path the model has under Resources/Machines, so the machines
sharing a model share one picture. Plain Python, no FreeCAD needed. The Machine index workflow runs
it on every push that changes a machine; to run it by hand:

    python3 scripts/make_index.py

It exits 1 if a .fcm under Resources/Machines is not a machine definition or names a model
that is not here.

FreeCAD lists the machines of every library registered with it and downloads only the one
picked, into the user's Machines folder."""

import hashlib
import json
import os
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MACHINES = os.path.join("Resources", "Machines")
INDEX = "index.json"
THUMBNAILS = "thumbnails"
FORMAT = 1
AXIS_ORDER = "XYZUVWABC"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def history(path, current):
    """The sha256 of each earlier version of path and the commit it was in, oldest first,
    following the file through renames."""
    found = []
    seen = {current}
    try:
        log = git("log", "--follow", "--format=%H", "--name-only", "-z", "--", path).decode()
    except subprocess.CalledProcessError:
        return found
    # -z: each commit is its hash and the file's name there, each ended by a NUL
    tokens = [t.strip("\n") for t in log.split("\0") if t.strip("\n")]
    for commit, name in reversed(list(zip(tokens[::2], tokens[1::2]))):
        try:
            digest = sha256(git("show", "%s:%s" % (commit, name)))
        except subprocess.CalledProcessError:
            continue
        if digest not in seen:
            seen.add(digest)
            found.append({"sha256": digest, "commit": commit})
    return found


def axisOrder(name):
    """Sort key putting linear axes first, then rotary, then any other."""
    return (AXIS_ORDER.index(name) if name in AXIS_ORDER else len(AXIS_ORDER), name)


def listed(path):
    """The file at path (relative to ROOT) as the index lists it: file, size, sha256, history."""
    with open(os.path.join(ROOT, path), "rb") as f:
        data = f.read()
    item = {"file": path.replace(os.sep, "/"), "size": len(data), "sha256": sha256(data)}
    item["history"] = history(item["file"], item["sha256"])
    return item, data


def modelPath(path, model):
    """The model a machine file at path names, relative to ROOT; None if it is not in this
    library."""
    if not isinstance(model, str) or os.path.isabs(model):
        return None
    found = os.path.normpath(os.path.join(os.path.dirname(path), model))
    inside = not found.startswith(os.pardir + os.sep) and found != os.pardir
    return found if inside and os.path.isfile(os.path.join(ROOT, found)) else None


def thumbnail(model):
    """The thumbnail a FreeCAD file at model (relative to ROOT) keeps, as PNG bytes, or None."""
    try:
        with zipfile.ZipFile(os.path.join(ROOT, model)) as archive:
            return archive.read("thumbnails/Thumbnail.png")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None


def entry(path, pictures):
    """The index entry of the machine file at path (relative to ROOT), or the reason it is
    left out. Its model's thumbnail goes into pictures, by where it is written."""
    listing, data = listed(path)
    try:
        fcm = json.loads(data.decode("utf-8"))
        machine = fcm["machine"]
        if not isinstance(machine, dict):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        return None, "not a machine definition"
    files = []
    picture = None
    model = machine.get("model") or ""
    if model:
        found = modelPath(path, model)
        if found is None:
            return None, "its model %s is not in this library" % model
        files.append({"role": "model", **listed(found)[0]})
        data = thumbnail(found)
        if data:
            stem = os.path.splitext(os.path.relpath(found, MACHINES))[0]
            picture = "/".join((THUMBNAILS, *stem.split(os.sep))) + ".png"
            pictures[picture] = data
    group = os.path.relpath(os.path.dirname(path), MACHINES).replace(os.sep, "/")
    group = "" if group == "." else group
    axes = machine.get("axes", {})
    # XYZA, not the AXYZ of a file saved with sorted keys
    names = sorted(axes, key=axisOrder) if isinstance(axes, dict) else []
    item = {
        "id": "/".join(filter(None, (group, os.path.splitext(os.path.basename(path))[0]))),
        "kind": "machine",
        **listing,
        "label": machine.get("name") or os.path.splitext(os.path.basename(path))[0],
        "maker": machine.get("manufacturer", ""),
        "description": machine.get("description", ""),
        "group": group,
        "units": machine.get("units", ""),
        "axes": "".join(names),
        "postprocessor": (fcm.get("postprocessor") or {}).get("file_name", ""),
        # the machine's other files, each with a role: "model" for its 3D model
        "files": files,
    }
    if picture:
        item["thumbnail"] = picture
    return item, None


def build():
    """The index of every machine under MACHINES, its thumbnails by where they are written, and
    the .fcm files left out, with why."""
    items, pictures, rejected = [], {}, []
    for folder, dirs, files in os.walk(os.path.join(ROOT, MACHINES)):
        dirs.sort()
        for name in sorted(files):
            if name.endswith(".fcm"):
                path = os.path.relpath(os.path.join(folder, name), ROOT)
                item, why = entry(path, pictures)
                if item is None:
                    rejected.append((path, why))
                else:
                    items.append(item)
    text = json.dumps({"format": FORMAT, "items": items}, indent=1, sort_keys=False) + "\n"
    return text, len(items), pictures, rejected


def writeThumbnails(pictures):
    """Write the thumbnails, and remove those in THUMBNAILS no machine has any more."""
    for path, data in pictures.items():
        os.makedirs(os.path.dirname(os.path.join(ROOT, path)), exist_ok=True)
        with open(os.path.join(ROOT, path), "wb") as f:
            f.write(data)
    for folder, dirs, files in os.walk(os.path.join(ROOT, THUMBNAILS), topdown=False):
        for name in files:
            path = os.path.relpath(os.path.join(folder, name), ROOT).replace(os.sep, "/")
            if path not in pictures:
                os.remove(os.path.join(folder, name))
        if not os.listdir(folder):
            os.rmdir(folder)


def main():
    text, count, pictures, rejected = build()
    for path, why in rejected:
        print("left out, %s: %s" % (why, path), file=sys.stderr)
    with open(os.path.join(ROOT, INDEX), "w", encoding="utf-8") as f:
        f.write(text)
    writeThumbnails(pictures)
    print("%s: %d machines" % (INDEX, count))
    return 1 if rejected else 0


if __name__ == "__main__":
    sys.exit(main())
