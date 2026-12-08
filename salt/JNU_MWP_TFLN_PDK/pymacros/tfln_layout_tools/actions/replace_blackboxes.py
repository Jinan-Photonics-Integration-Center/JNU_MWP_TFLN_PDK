# -*- coding: utf-8 -*-
# 时间: 2026-12
"""在当前版图中按库身份或静态黑盒几何匹配固定器件。"""
import re

import pya

TITLE = "黑盒替换为白盒 / Replace Blackboxes with Whiteboxes"


def _libraries():
    from tfln_library import BLACKBOX_LIBRARY_NAME, TECHNOLOGY_NAME
    from tfln_tools.actions import manifest

    black = pya.Library.library_by_name(BLACKBOX_LIBRARY_NAME, TECHNOLOGY_NAME)
    targets = {r["cell_name"]: pya.Library.library_by_name("JNULib_TFLN_" + r["process"], TECHNOLOGY_NAME)
               for r in manifest()["devices"]}
    return black, targets


def _isolated(cell, dbu):
    """在目标网格上比较器件，忽略版图中与该器件无关的层。"""
    layout = pya.Layout()
    layout.dbu = dbu
    root = layout.create_cell("DEVICE")
    root.copy_tree(cell)
    for layer in layout.layer_indices():
        if root.bbox_per_layer(layer).empty():
            layout.delete_layer(layer)
    return layout


def _matches_static(cell, reference, dbu):
    a = _isolated(cell, dbu)
    b = _isolated(reference, dbu)
    diff = pya.LayoutDiff
    flags = diff.SmartCellMapping | diff.NoLayerNames | diff.BoxesAsPolygons | diff.NoTextDetails
    return diff().compare(a.top_cell(), b.top_cell(), flags)


def replace_in_view(view):
    if view is None or not view.active_cellview().is_valid() or not view.is_editable():
        raise ValueError("请先打开可编辑的版图。 / Open a layout in edit mode.")
    layout = view.active_cellview().layout()
    black, destinations = _libraries()
    if black is None:
        raise ValueError("黑盒库尚未加载，请重启 KLayout。 / Restart KLayout to load the library.")
    if not any(getattr(lib, "loaded_whiteboxes", ()) for lib in destinations.values() if lib):
        raise ValueError("请先安装授权白盒器件库，再重载 PDK。 / Install the authorized whitebox library and reload the PDK.")
    marker = layout.find_layer(998, 0)
    plan = []
    missing = set()
    for cell in layout.each_cell():
        name = cell.basic_name() if cell.is_proxy() else re.sub(r"\$\d+$", "", cell.name)
        if name not in destinations:
            continue
        instances = []
        target_library = destinations[name]
        process_blackbox = (cell.is_library_cell() and target_library
                            and cell.library().id() == target_library.id()
                            and marker is not None and not cell.bbox_per_layer(marker).empty())
        if cell.is_library_cell() and (cell.library().id() == black.id() or process_blackbox):
            instances = [parent.child_inst() for parent in cell.each_parent_inst()
                         if not layout.cell(parent.parent_cell_index()).is_proxy()]
            if not instances:
                continue
        elif not cell.is_proxy() and marker is not None and not cell.shapes(marker).is_empty():
            reference = black.layout().cell(name)
            if reference is None or not _matches_static(cell, reference, layout.dbu):
                continue
        else:
            continue
        white = destinations[name]
        source = white.layout().cell(name) if white else None
        if source is None or name not in white.loaded_whiteboxes:
            missing.add(name)
            continue
        if (not instances and cell.is_locked()) or any(i.parent_cell.is_locked() for i in instances):
            raise ValueError("器件或父单元已锁定 / Locked cell: " + name)
        plan.append((cell, instances, white, source))
    if missing:
        raise ValueError("缺少以下器件的授权白盒，已取消替换 / Missing whiteboxes:\n" + "\n".join(sorted(missing)))
    if not plan:
        return 0
    view.transaction(TITLE)
    changed = False
    try:
        for cell, instances, library, source in plan:
            target = layout.add_lib_cell(library, source.cell_index())
            changed = True
            if instances:
                for inst in instances:
                    inst.cell_index = target
            else:
                # 静态 GDS 保留原单元名及全部父级引用，包括直接打开的顶层器件。
                cell.prune_subcells(-1)
                cell.clear()
                cell.insert(pya.CellInstArray(target, pya.Trans()))
        for cell, instances, _, _ in plan:
            if instances and cell.is_top():
                layout.prune_cell(cell.cell_index(), -1)
    except Exception:
        view.commit()
        if changed:
            pya.Application.instance().main_window().cm_undo()
        raise
    view.commit()
    return len(plan)


def replace_blackboxes():
    try:
        count = replace_in_view(pya.Application.instance().main_window().current_view())
    except (RuntimeError, ValueError) as error:
        pya.MessageBox.warning(TITLE, str(error), pya.MessageBox.Ok)
        return
    message = ("已替换 %d 个黑盒单元定义。 / Replaced %d blackbox cell definitions." % (count, count)
               if count else "当前版图未找到匹配的黑盒器件。 / No matching blackboxes in this layout.")
    pya.MessageBox.info(TITLE, message, pya.MessageBox.Ok)
