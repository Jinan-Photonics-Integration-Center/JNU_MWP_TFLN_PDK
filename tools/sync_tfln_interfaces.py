# -*- coding: utf-8 -*-
# 时间: 2026-12
"""从授权 LN 器件读取公开接口，在临时目录准备变更，再更新公开工作树。"""
import argparse
import copy
import json
import shutil
import tempfile
from pathlib import Path

import pya
from export_blackboxes import PACKAGE, draw_blackbox
from tfln_tools.authorized_gds import validate_ports


def bounds(box, dbu):
    if box.empty():
        raise ValueError("Missing required interface geometry")
    return [value * dbu for value in (box.left, box.bottom, box.right, box.top)]


def read_interface(source, record, dbu):
    layout = pya.Layout()
    layout.read(str(source))
    cell = layout.top_cell()
    if (layout.dbu != dbu or cell is None or cell.name != record["cell_name"]
            or not cell.bbox_per_layer(layout.layer(998, 0)).empty()):
        raise ValueError("Unexpected TFLN source or database unit: " + record["cell_name"])
    updated = copy.deepcopy(record)
    updated["physical_bbox_um"] = bounds(cell.bbox_per_layer(layout.layer(1, 0)), dbu)
    updated["devrec_bbox_um"] = bounds(cell.bbox_per_layer(layout.layer(68, 0)), dbu)
    # 只接受当前公开清单中的端口名。其他图层文字、层级、属性及制造图形均不进入输出。
    pins = {pin["name"]: pin for pin in updated["pins"]}
    labels, paths = {}, {}
    for shape in cell.shapes(layout.layer(1, 10)).each():
        if shape.is_text():
            label = shape.text
            if label.string not in pins or label.string in labels:
                raise ValueError("Unexpected or duplicate port name")
            labels[label.string] = label.trans.disp
        elif shape.is_path():
            path = shape.path
            a, b = list(path.each_point())
            delta = b - a
            if (delta.x == 0) == (delta.y == 0) or path.width <= 0:
                raise ValueError("Invalid port shape")
            key = ((a.x + b.x) // 2, (a.y + b.y) // 2)
            if key in paths:
                raise ValueError("Duplicate port center")
            angle = (0 if delta.x > 0 else 180) if delta.x else (90 if delta.y > 0 else 270)
            paths[key] = (path.width, abs(delta.x) + abs(delta.y), angle)
    if labels.keys() != pins.keys() or len(paths) != len(pins):
        raise ValueError("PinRec differs from the published port list")
    for name, point in labels.items():
        width, length, angle = paths.pop((point.x, point.y))
        pins[name].update(center_um=[point.x * dbu, point.y * dbu], width_um=width * dbu,
                          path_length_um=length * dbu, direction_deg=angle,
                          side={0: "right", 90: "top", 180: "left", 270: "bottom"}[angle])
    return updated


def same_interface(first, second, dbu):
    # 将 µm 数值量化回整数数据库单位，避免浮点舍入触发无效发布。
    def key(row):
        dims = [*row["physical_bbox_um"], *row["devrec_bbox_um"]]
        for pin in row["pins"]:
            dims.extend([*pin["center_um"], pin["width_um"], pin["path_length_um"]])
        return ([round(value / dbu) for value in dims],
                [(pin["name"], pin["direction_deg"]) for pin in row["pins"]])
    return key(first) == key(second)


def save(layout, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    options = pya.SaveLayoutOptions()
    options.gds2_max_cellname_length = 256
    layout.write(str(path), options)


def synchronize(directory, package=PACKAGE):
    directory = Path(directory).resolve(strict=True)
    manifest = package / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data["edition"] != "public-blackbox":
        raise ValueError("Target must be the public TFLN package")
    dbu = data["dbu_um"]
    changed = {}
    with tempfile.TemporaryDirectory(dir=package.parent) as temp:
        stage = Path(temp)
        for index, record in enumerate(data["devices"]):
            source = (directory / (record["cell_name"] + ".gds")).resolve(strict=True)
            if source.parent != directory:
                raise ValueError("Source is outside the selected directory")
            updated = read_interface(source, record, dbu)
            if same_interface(updated, record, dbu):
                continue
            layout = pya.Layout()
            layout.dbu = dbu
            cell, body, label = draw_blackbox(layout, updated)
            frame = cell.bbox_per_layer(layout.layer(68, 0))
            envelope = pya.Box(*[round(x / dbu) for x in updated["author_layout"]["envelope_bbox_um"]])
            if not frame.contains(envelope.p1) or not frame.contains(envelope.p2) or body.overlaps(envelope):
                raise ValueError("Review the public attribution position before publishing")
            updated.update(blackbox_body_bbox_um=bounds(body, dbu), blackbox_label_box_um=bounds(label, dbu))
            target = stage / record["gds_relative"]
            save(layout, target)
            check = pya.Layout()
            check.read(str(target))
            validate_ports(check, check.top_cell(), updated)
            changed[record["id"]] = (updated, check)
            data["devices"][index] = updated
        if not changed:
            return 0
        for overview in data["overviews"]:
            rows = [changed[item["id"]] for item in overview["placements"] if item["id"] in changed]
            if rows:
                layout = pya.Layout()
                layout.read(str(package / overview["gds_relative"]))
                for record, clean in rows:
                    cell = layout.cell(record["cell_name"])
                    cell.clear()
                    cell.copy_tree(clean.top_cell())
                layout.cleanup()
                save(layout, stage / overview["gds_relative"])
        (stage / manifest.name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for path in stage.rglob("*.gds"):
            shutil.copyfile(path, package / path.relative_to(stage))
        shutil.copyfile(stage / manifest.name, manifest)
    return len(changed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Authorized TFLN device GDS directory")
    print("Changed public interfaces:", synchronize(parser.parse_args().directory))
