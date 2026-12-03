# -*- coding: utf-8 -*-
# 时间: 2026-12
"""公开测试夹具验证接口同步、增量重建及新增版图工具。"""
import json
import shutil
import tempfile
from pathlib import Path

import pya
from sync_tfln_interfaces import PACKAGE, synchronize
from jnu_tfln_layout import build
from tfln_layout_tools.actions.cell_blocks import apply_cell_blocks, plan_cell_blocks
from tfln_tools import authorized_gds


def verify(directory):
    package = directory / "public"
    package.mkdir()
    records = json.loads((PACKAGE / "manifest.json").read_text(encoding="utf-8"))
    record = records["devices"][0]
    records["devices"] = [record]
    overview = records["overviews"][0]
    overview["placements"] = [overview["placements"][0]]
    (package / "manifest.json").write_text(json.dumps(records), encoding="utf-8")
    source = directory / "devices"
    source.mkdir()
    file = source / (record["cell_name"] + ".gds")
    target = package / record["gds_relative"]
    target.parent.mkdir(parents=True)
    shutil.copyfile(PACKAGE / record["gds_relative"], target)
    ov = package / overview["gds_relative"]
    ov.parent.mkdir()
    shutil.copyfile(PACKAGE / overview["gds_relative"], ov)
    fixture = pya.Layout()
    fixture.read(str(target))
    cell = fixture.top_cell()
    cell.shapes(fixture.layer(998, 0)).clear()
    box = pya.Box(*[round(v / fixture.dbu) for v in record["physical_bbox_um"]])
    cell.shapes(fixture.layer(1, 0)).insert(box)
    cell.shapes(fixture.layer(75, 6)).insert(pya.Text("fixture_only", pya.Trans()))
    fixture.write(str(file))
    assert synchronize(source, package) == 0
    box.top += 10
    cell.shapes(fixture.layer(1, 0)).insert(box)
    fixture.write(str(file))
    assert synchronize(source, package) == 1
    assert synchronize(source, package) == 0
    for output in (target, ov):
        checked = pya.Layout()
        checked.read(str(output))
        component = checked.cell(record["cell_name"])
        assert checked.find_layer(75, 6) is None
        assert not component.bbox_per_layer(checked.layer(998, 0)).empty()
        stubs = pya.Region(component.begin_shapes_rec(checked.layer(1, 0)))
        assert stubs.area() < box.area()
    original_root = authorized_gds.private_root
    try:
        authorized_gds.private_root = lambda: directory / "jnu_private/test"
        config = directory / "jnu_tfln_whitebox_source.json"
        config.write_text(json.dumps({"gds_directory": str(source)}), encoding="utf-8")
        assert authorized_gds.configured_sources([record]) == {record["cell_name"]: file}
        config.write_text("{}", encoding="utf-8")
        assert authorized_gds.configured_sources([record]) == {}
    finally:
        authorized_gds.private_root = original_root

    design = pya.Layout()
    top = design.create_cell("TOP")
    child = design.create_cell("LN")
    child.shapes(design.layer(5, 0)).insert(pya.Box(0, 0, 10, 20))
    child.shapes(design.layer(68, 0)).insert(pya.Box(-100, -100, 100, 100))
    top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(1, False, 50, 10)))
    for _ in range(2):
        plan = plan_cell_blocks(design, [top])
        assert plan["blocks"][0]["bbox"] == pya.Box(30, 10, 50, 20)
        apply_cell_blocks(design, plan)
    assert top.shapes(design.layer(202, 0)).size() == 1
    example = PACKAGE.parents[1] / "examples/tfln_layout_api.json"
    result = build(json.loads(example.read_text(encoding="utf-8")), directory / "demo.gds")
    assert len(result["instances"]["source"]) == len(result["instances"]["taper"]) == 2


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as staging:
        verify(Path(staging))
    print("TFLN_SYNC_PASS: interface-only regeneration, fallback, cell blocks and routed GDS")
