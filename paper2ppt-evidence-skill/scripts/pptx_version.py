#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PPTX slide-list, provenance, and version helpers (stdlib only).

Only presentation slide IDs/relationships are removed when sanitizing a template
or deleting requested starting slides. Masters, layouts, themes, notes masters,
and unrelated package parts remain intact. Orphaned slide parts are deliberately
left in the package: they are unreachable from the presentation and removing
transitive parts would risk damaging shared template resources.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import posixpath
import shutil
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
}
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
RT_SLIDE = NS["r"] + "/slide"
RT_NOTES = NS["r"] + "/notesSlide"
CT_PRES = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
XML_DECL = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def qn(tag):
    prefix, local = tag.split(":", 1)
    return "{%s}%s" % (NS[prefix], local)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path, obj):
    target = Path(str(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return str(target)


def _read_parts(path):
    with zipfile.ZipFile(str(path), "r") as archive:
        return {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}


def _write_parts(path, parts):
    target = Path(str(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp-%d" % os.getpid())
    try:
        with zipfile.ZipFile(str(temporary), "w", zipfile.ZIP_DEFLATED) as archive:
            for name in sorted(parts):
                archive.writestr(name, parts[name])
        try:
            os.replace(str(temporary), str(target))
        except PermissionError:
            # Some Windows sandboxes deny rename-over-existing but permit an
            # exact-file overwrite. All source parts are already in memory.
            shutil.copyfile(str(temporary), str(target))
            temporary.unlink()
    finally:
        if temporary.exists():
            temporary.unlink()


def _parse(data):
    return ET.fromstring(data)


def _serialize(root):
    return XML_DECL + ET.tostring(root, encoding="utf-8", xml_declaration=False)


def _rels_part(part):
    return posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")


def _resolve_target(source_part, target):
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(source_part), target))


def slide_entries(parts):
    """Return visible slides in presentation order with resolved part names."""
    pres = _parse(parts["ppt/presentation.xml"])
    rels = _parse(parts["ppt/_rels/presentation.xml.rels"])
    rel_map = {}
    for rel in rels.iter("{%s}Relationship" % REL_NS):
        if rel.get("Type") == RT_SLIDE and (rel.get("TargetMode") or "").lower() != "external":
            rel_map[rel.get("Id")] = rel.get("Target") or ""
    entries = []
    slide_list = pres.find("p:sldIdLst", NS)
    if slide_list is None:
        return entries
    for index, node in enumerate(slide_list.findall("p:sldId", NS)):
        rid = node.get(qn("r:id"))
        target = rel_map.get(rid)
        entries.append({
            "index": index,
            "id": node.get("id"),
            "rid": rid,
            "target": target,
            "part": _resolve_target("ppt/presentation.xml", target) if target else None,
        })
    return entries


def visible_slide_count(path):
    try:
        return len(slide_entries(_read_parts(path)))
    except Exception:
        return None


def _normalized_content_types(data):
    root = _parse(data)
    for node in root.iter("{%s}Override" % CT_NS):
        if node.get("PartName") == "/ppt/presentation.xml":
            node.set("ContentType", CT_PRES)
    return _serialize(root)


def remove_visible_slides(source, destination, indices=None, remove_all=False):
    """Remove selected visible slide IDs and relationships; return an audit record."""
    parts = _read_parts(source)
    entries = slide_entries(parts)
    selected = set(range(len(entries))) if remove_all else set(int(i) for i in (indices or []))
    invalid = sorted(i for i in selected if i < 0 or i >= len(entries))
    if invalid:
        raise ValueError("slide indices out of range: %s (visible=%d)" % (invalid, len(entries)))
    pres = _parse(parts["ppt/presentation.xml"])
    slide_list = pres.find("p:sldIdLst", NS)
    removed_rids = set()
    removed = []
    if slide_list is not None:
        for index, node in reversed(list(enumerate(list(slide_list.findall("p:sldId", NS))))):
            if index not in selected:
                continue
            removed_rids.add(node.get(qn("r:id")))
            removed.append({"source_slide_index": index, "id": node.get("id"), "rid": node.get(qn("r:id"))})
            slide_list.remove(node)
    rels_name = "ppt/_rels/presentation.xml.rels"
    rels = _parse(parts[rels_name])
    for rel in list(rels):
        if rel.get("Id") in removed_rids and rel.get("Type") == RT_SLIDE:
            rels.remove(rel)
    parts["ppt/presentation.xml"] = _serialize(pres)
    parts[rels_name] = _serialize(rels)
    if "[Content_Types].xml" in parts:
        parts["[Content_Types].xml"] = _normalized_content_types(parts["[Content_Types].xml"])
    _write_parts(destination, parts)
    return {
        "source": str(source),
        "destination": str(destination),
        "source_slide_count": len(entries),
        "removed": sorted(removed, key=lambda item: item["source_slide_index"]),
        "remaining_slide_count": len(entries) - len(selected),
        "content_type_normalized": True,
    }


def prepare_template(source, destination):
    """Create a PPTX base with masters/layouts but no visible template pages."""
    return remove_visible_slides(source, destination, remove_all=True)


def delete_starting_slides(path, indices):
    if not indices:
        return {"removed": [], "remaining_slide_count": visible_slide_count(path)}
    return remove_visible_slides(path, path, indices=indices)


def _shape_texts(root):
    values = []
    if root is None:
        return values
    for tag in ("p:sp", "p:graphicFrame", "p:pic"):
        for shape in root.iter(qn(tag)):
            text = "".join(node.text or "" for node in shape.iter(qn("a:t"))).strip()
            if text:
                values.append(text)
    return values


def slide_states(path):
    """Extract visible text and speaker notes for honest, order-aware diffing."""
    parts = _read_parts(path)
    states = []
    for entry in slide_entries(parts):
        part = entry.get("part")
        root = _parse(parts[part]) if part in parts else None
        notes_texts = []
        notes_part = None
        rels_name = _rels_part(part) if part else None
        if rels_name in parts:
            rels = _parse(parts[rels_name])
            for rel in rels.iter("{%s}Relationship" % REL_NS):
                if rel.get("Type") == RT_NOTES:
                    notes_part = _resolve_target(part, rel.get("Target") or "")
                    if notes_part in parts:
                        notes_root = _parse(parts[notes_part])
                        notes_texts = _shape_texts(notes_root)
                    break
        texts = _shape_texts(root)
        states.append({
            "slide_index": entry["index"],
            "part": part,
            "shape_texts": texts,
            "text": "\n".join(texts),
            "notes_text": "\n".join(notes_texts),
            "notes_part": notes_part,
        })
    return states


def write_version_artifacts(source_path, final_path, output_dir, plan, report):
    """Persist real source/final versions and per-page text/notes diffs."""
    output = Path(str(output_dir))
    versions = output / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    final_copy = versions / "v01_delivery.pptx"
    shutil.copy2(str(final_path), str(final_copy))
    source_copy = None
    source_states = []
    if source_path and Path(str(source_path)).is_file():
        source_copy = versions / "v00_source.pptx"
        if os.path.abspath(str(source_path)) != os.path.abspath(str(source_copy)):
            shutil.copy2(str(source_path), str(source_copy))
        source_states = slide_states(source_copy)
    final_states = slide_states(final_copy)
    mode = str((plan or {}).get("mode") or "")
    slide_map = report.get("slide_map") or []
    mapping = {}
    for item in slide_map:
        if not isinstance(item, dict):
            continue
        final_index = item.get("final_slide_index")
        if isinstance(final_index, int):
            mapping[final_index] = item
    diffs = []
    mapped_sources = set()
    for index, after in enumerate(final_states):
        item = mapping.get(index)
        source_index = item.get("source_slide_index") if item else (index if mode != "adapt_starting_deck" else None)
        before = source_states[source_index] if isinstance(source_index, int) and 0 <= source_index < len(source_states) else None
        if isinstance(source_index, int):
            mapped_sources.add(source_index)
        operation = (item or {}).get("operation") or ("added" if before is None else "inherited")
        if before is None:
            status = "added"
        elif before.get("text") == after.get("text") and before.get("notes_text") == after.get("notes_text"):
            status = "unchanged"
        else:
            status = "edited"
        diffs.append({
            "final_slide_index": index,
            "final_slide_number": index + 1,
            "source_slide_index": source_index,
            "plan_slide_number": (item or {}).get("plan_slide_number"),
            "operation": operation,
            "status": status,
            "before_text": before.get("text") if before else None,
            "after_text": after.get("text"),
            "before_notes": before.get("notes_text") if before else None,
            "after_notes": after.get("notes_text"),
            "text_changed": bool(before and before.get("text") != after.get("text")),
            "notes_changed": bool(before and before.get("notes_text") != after.get("notes_text")),
        })
    deleted = []
    if mode == "adapt_starting_deck":
        requested = set((plan or {}).get("delete_slide_indices") or [])
        for source_index in sorted(requested):
            if 0 <= source_index < len(source_states):
                deleted.append({"source_slide_index": source_index, "before_text": source_states[source_index].get("text"), "status": "deleted"})
    diff_path = write_json(output / "slide_diff.json", {
        "schema_version": "1.0",
        "generated_at": now_iso(),
        "source": str(source_copy) if source_copy else None,
        "final": str(final_copy),
        "slides": diffs,
        "deleted_slides": deleted,
        "comparison_scope": "visible shape text and speaker notes; binary media geometry is audited separately",
    })
    version_path = write_json(output / "version_record.json", {
        "schema_version": "1.0",
        "generated_at": now_iso(),
        "versions": [
            {"version": "v00", "role": "source", "path": str(source_copy) if source_copy else None,
             "sha256": sha256_file(source_copy) if source_copy else None},
            {"version": "v01", "role": "delivery", "path": str(final_copy), "sha256": sha256_file(final_copy)},
        ],
        "rollback": {"available": bool(source_copy), "restore_from": str(source_copy) if source_copy else None,
                     "instruction": "Copy v00_source.pptx over the working delivery copy to roll back; do not modify the source snapshot."},
        "slide_map": slide_map,
        "change_records": report.get("change_records") or [],
    })
    report["version_record_path"] = version_path
    report["slide_diff_path"] = diff_path
    report["delivery_snapshot_path"] = str(final_copy)
    if source_copy:
        report["source_snapshot_path"] = str(source_copy)
    return {"version_record": version_path, "slide_diff": diff_path, "delivery_snapshot": str(final_copy),
            "source_snapshot": str(source_copy) if source_copy else None}
