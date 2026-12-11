# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import StringProperty

from . import core, presets
from .props import copy_settings, settings_hash, wire_for_context, wire_object_for, wires_on


def _target_settings(context):
    """Settings the panel is editing: the active wire's, or the scene defaults."""
    wire = wire_for_context(context.active_object)
    return wire.wire_mesh if wire is not None else context.scene.wire_mesh


def _mark_built(settings, res):
    settings.built_hash = settings_hash(settings)
    settings.built_info = f"{res.faces:,} faces, {res.detail_info}"


def _report_result(op, res):
    msg = (f"Wire mesh: {res.faces:,} faces in {res.seconds:.1f} s "
           f"({res.detail_info}; {res.units_label})")
    if res.non_quads:
        msg += f", {res.non_quads} non-quad faces"
    if res.notes:
        op.report({"WARNING"}, msg + ". " + ". ".join(res.notes))
    elif res.non_quads:
        op.report({"WARNING"}, msg)
    else:
        op.report({"INFO"}, msg)


def _replace_mesh(ob, new_me):
    old = ob.data
    for mat in old.materials:
        new_me.materials.append(mat)
    ob.data = new_me
    if old.users == 0:
        bpy.data.meshes.remove(old)


def _follow_source(ob, src):
    """Parent a freshly built wire or edge object (built in world space) to
    its source, so it moves with it."""
    ob.parent = src
    ob.matrix_parent_inverse = src.matrix_world.inverted()
    ob.matrix_basis.identity()


def _remove_object(ob):
    me = ob.data
    bpy.data.objects.remove(ob)
    if me is not None and me.users == 0:
        bpy.data.meshes.remove(me)


class WIREMESH_OT_generate(bpy.types.Operator):
    """Build a wire mesh on the active object using the settings in the Wire Mesh panel"""

    bl_idname = "wire_mesh.generate"
    bl_label = "Add Wire Mesh"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return ob is not None and ob.type == "MESH" and wire_object_for(ob) is None

    def execute(self, context):
        src = context.active_object
        if src.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        settings = context.scene.wire_mesh
        if settings.region_mode == "SELECTED" and core.save_region(src) == 0:
            self.report({"ERROR"}, "No faces are selected. Select the faces to cover in Edit Mode")
            return {"CANCELLED"}
        try:
            res = core.generate(src, settings)
        except core.WireError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        coll = bpy.data.collections.new(f"{src.name} Wire Mesh")
        context.scene.collection.children.link(coll)
        wire = bpy.data.objects.new(res.wire_mesh.name, res.wire_mesh)
        coll.objects.link(wire)
        _follow_source(wire, src)
        if src.active_material is not None:
            wire.data.materials.append(src.active_material)
        copy_settings(settings, wire.wire_mesh)
        wire.wire_mesh.is_wire = True
        wire.wire_mesh.source = src
        core.apply_bevel(wire)
        _mark_built(wire.wire_mesh, res)
        if res.edge_mesh is not None:
            edge = bpy.data.objects.new(res.edge_mesh.name, res.edge_mesh)
            coll.objects.link(edge)
            _follow_source(edge, src)
            if src.active_material is not None:
                edge.data.materials.append(src.active_material)
            wire.wire_mesh.edge_object = edge

        if settings.hide_source:
            src.hide_set(True)
            src.hide_render = True
        for ob in context.view_layer.objects:
            ob.select_set(False)
        wire.select_set(True)
        context.view_layer.objects.active = wire
        from . import preview
        preview.clear(src)
        _report_result(self, res)
        return {"FINISHED"}


class WIREMESH_OT_rebuild(bpy.types.Operator):
    """Rebuild the active wire mesh with its current settings"""

    bl_idname = "wire_mesh.rebuild"
    bl_label = "Rebuild"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return wire_object_for(context.active_object) is not None

    def execute(self, context):
        wire = wire_object_for(context.active_object)
        s = wire.wire_mesh
        src = s.source
        if src is None or src.name not in bpy.data.objects:
            self.report({"ERROR"}, "The source object of this wire mesh is gone")
            return {"CANCELLED"}
        try:
            res = core.generate(src, s)
        except core.WireError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        _replace_mesh(wire, res.wire_mesh)
        _follow_source(wire, src)
        core.apply_bevel(wire)
        _mark_built(s, res)
        edge = s.edge_object
        if res.edge_mesh is None:
            if edge is not None:
                s.edge_object = None
                _remove_object(edge)
        elif edge is not None:
            _replace_mesh(edge, res.edge_mesh)
        else:
            edge = bpy.data.objects.new(res.edge_mesh.name, res.edge_mesh)
            for coll in wire.users_collection:
                coll.objects.link(edge)
            for mat in wire.data.materials:
                edge.data.materials.append(mat)
            s.edge_object = edge
        if s.edge_object is not None:
            _follow_source(s.edge_object, src)

        if s.hide_source:
            src.hide_set(True)
            src.hide_render = True
        else:
            src.hide_set(False)
            src.hide_render = False
        _report_result(self, res)
        return {"FINISHED"}


class WIREMESH_OT_copy_to_defaults(bpy.types.Operator):
    """Use this wire mesh's settings as the defaults for new wire meshes"""

    bl_idname = "wire_mesh.copy_to_defaults"
    bl_label = "Use as Defaults"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return wire_object_for(context.active_object) is not None

    def execute(self, context):
        copy_settings(wire_object_for(context.active_object).wire_mesh, context.scene.wire_mesh)
        self.report({"INFO"}, "Settings copied to the defaults for new wire meshes")
        return {"FINISHED"}


class WIREMESH_OT_apply_preset(bpy.types.Operator):
    """Apply a preset to the settings shown in the panel"""

    bl_idname = "wire_mesh.apply_preset"
    bl_label = "Apply Preset"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty()

    def execute(self, context):
        values = presets.BUILTIN.get(self.name) or presets.user_presets().get(self.name)
        if values is None:
            self.report({"ERROR"}, f"Preset '{self.name}' not found")
            return {"CANCELLED"}
        presets.apply(_target_settings(context), values, self.name)
        if wire_for_context(context.active_object) is not None:
            self.report({"INFO"}, f"Applied '{self.name}'. Click Rebuild to update the mesh.")
        return {"FINISHED"}


class WIREMESH_OT_save_preset(bpy.types.Operator):
    """Save the current pattern and edge settings as a preset"""

    bl_idname = "wire_mesh.save_preset"
    bl_label = "Save Preset"

    name: StringProperty(name="Name", default="My preset")
    category: StringProperty(
        name="Category", default="",
        description="Group to show the preset in. Type a new name (for example Baskets) "
                    "to start a new group")

    def invoke(self, context, event):
        from . import previews
        self.category = previews.current_category(context)
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        from . import previews
        if not self.name.strip():
            self.report({"ERROR"}, "Give the preset a name")
            return {"CANCELLED"}
        if self.name.strip() in presets.BUILTIN:
            self.report({"ERROR"}, "That name is used by a built-in preset")
            return {"CANCELLED"}
        presets.save(self.name.strip(), _target_settings(context), self.category)
        previews._chosen_category = self.category.strip() or None
        self.report({"INFO"}, f"Saved preset '{self.name.strip()}'")
        return {"FINISHED"}


class WIREMESH_OT_delete_preset(bpy.types.Operator):
    """Delete one of your saved presets"""

    bl_idname = "wire_mesh.delete_preset"
    bl_label = "Delete Preset"

    name: StringProperty()

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        if presets.delete(self.name):
            self.report({"INFO"}, f"Deleted preset '{self.name}'")
            return {"FINISHED"}
        self.report({"ERROR"}, f"Preset '{self.name}' not found")
        return {"CANCELLED"}


class WIREMESH_OT_set_scene_mm(bpy.types.Operator):
    """Set the scene to millimetres (Unit Scale 0.001), so 1 unit = 1 mm everywhere in Blender"""

    bl_idname = "wire_mesh.set_scene_mm"
    bl_label = "Set Scene to Millimetres"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        us = context.scene.unit_settings
        us.system = "METRIC"
        us.scale_length = 0.001
        us.length_unit = "MILLIMETERS"
        self.report({"INFO"}, "Scene units set to millimetres (1 unit = 1 mm)")
        return {"FINISHED"}


class WIREMESH_OT_select_wire(bpy.types.Operator):
    """Select the wire mesh already built on this object"""

    bl_idname = "wire_mesh.select_wire"
    bl_label = "Select Wire Mesh"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty()

    def execute(self, context):
        wire = bpy.data.objects.get(self.name)
        if wire is None or wire.name not in context.view_layer.objects:
            self.report({"ERROR"}, f"'{self.name}' is not in this view layer")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        wire.hide_set(False)
        for o in context.view_layer.objects:
            o.select_set(False)
        wire.select_set(True)
        context.view_layer.objects.active = wire
        return {"FINISHED"}


class WIREMESH_OT_paint_detail(bpy.types.Operator):
    """Paint where the wire mesh needs more segments. Opens Weight Paint on the source object"""

    bl_idname = "wire_mesh.paint_detail"
    bl_label = "Paint Detail"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        wire = wire_object_for(ob)
        src = wire.wire_mesh.source if wire is not None else ob
        return src is not None and src.type == "MESH"

    def execute(self, context):
        ob = context.active_object
        wire = wire_object_for(ob)
        s = wire.wire_mesh if wire is not None else context.scene.wire_mesh
        src = wire.wire_mesh.source if wire is not None else ob
        if src.name not in context.view_layer.objects:
            self.report({"ERROR"}, f"'{src.name}' is not in the current view layer")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        name = s.detail_group.strip() or "Wire Detail"
        s.detail_group = name
        s.detail_mode = "WEIGHT"
        vg = src.vertex_groups.get(name) or src.vertex_groups.new(name=name)
        src.vertex_groups.active_index = vg.index

        src.hide_set(False)
        if wire is not None:
            for other in (wire, wire.wire_mesh.edge_object):
                if other is not None and other.name in context.view_layer.objects:
                    other.hide_set(True)
        for o in context.view_layer.objects:
            o.select_set(False)
        src.select_set(True)
        context.view_layer.objects.active = src
        bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
        if wire is not None:
            self.report({"INFO"}, "Paint where you want more segments, then click Rebuild Wire Mesh")
        else:
            self.report({"INFO"}, "Paint where you want more segments, then click Add Wire Mesh")
        return {"FINISHED"}


class WIREMESH_OT_finish_paint(bpy.types.Operator):
    """Leave Weight Paint and rebuild the wire mesh with the painted detail"""

    bl_idname = "wire_mesh.finish_paint"
    bl_label = "Rebuild Wire Mesh"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return ob is not None and ob.mode == "WEIGHT_PAINT" and bool(wires_on(ob))

    def execute(self, context):
        src = context.active_object
        wire = wire_for_context(src)
        bpy.ops.object.mode_set(mode="OBJECT")
        for other in (wire, wire.wire_mesh.edge_object):
            if other is not None and other.name in context.view_layer.objects:
                other.hide_set(False)
        for o in context.view_layer.objects:
            o.select_set(False)
        wire.select_set(True)
        context.view_layer.objects.active = wire
        return bpy.ops.wire_mesh.rebuild()


class WIREMESH_OT_preview(bpy.types.Operator):
    """Draw the pattern's ribs or wires on the object as lines, without building
    the mesh. Quicker than Add Wire Mesh, and it makes that quicker too.
    Click again to hide the lines"""

    bl_idname = "wire_mesh.preview"
    bl_label = "Preview Pattern"

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return (ob is not None and ob.type == "MESH" and ob.mode == "OBJECT"
                and wire_object_for(ob) is None)

    def execute(self, context):
        from . import preview
        ob = context.active_object
        s = context.scene.wire_mesh
        if preview.is_current(ob, s):
            preview.clear(ob)
            return {"FINISHED"}
        if s.region_mode == "SELECTED" and core.save_region(ob) == 0:
            self.report({"ERROR"}, "No faces are selected. Select the faces to cover in Edit Mode")
            return {"CANCELLED"}
        try:
            lines, notes = preview.make(ob, s)
        except core.WireError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        msg = f"Preview: {lines:,} line segments"
        if notes:
            self.report({"WARNING"}, msg + ". " + ". ".join(notes))
        else:
            self.report({"INFO"}, msg)
        return {"FINISHED"}


class WIREMESH_OT_save_region(bpy.types.Operator):
    """Cover the faces selected on the source now, and rebuild"""

    bl_idname = "wire_mesh.save_region"
    bl_label = "Use Current Selection"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        wire = wire_object_for(context.active_object)
        return wire is not None and wire.wire_mesh.source is not None

    def execute(self, context):
        wire = wire_object_for(context.active_object)
        src = wire.wire_mesh.source
        in_edit = context.active_object is src and src.mode == "EDIT"
        if in_edit:
            bpy.ops.object.mode_set(mode="OBJECT")
        count = core.save_region(src)
        if in_edit:
            bpy.ops.object.mode_set(mode="EDIT")
        if count == 0:
            self.report({"ERROR"}, "No faces are selected on the source")
            return {"CANCELLED"}
        if in_edit:
            self.report({"INFO"}, f"Saved {count:,} faces. Click Rebuild Wire Mesh to update")
            return {"FINISHED"}
        return bpy.ops.wire_mesh.rebuild()


classes = (
    WIREMESH_OT_generate,
    WIREMESH_OT_rebuild,
    WIREMESH_OT_copy_to_defaults,
    WIREMESH_OT_apply_preset,
    WIREMESH_OT_save_preset,
    WIREMESH_OT_delete_preset,
    WIREMESH_OT_set_scene_mm,
    WIREMESH_OT_paint_detail,
    WIREMESH_OT_finish_paint,
    WIREMESH_OT_select_wire,
    WIREMESH_OT_save_region,
    WIREMESH_OT_preview,
)
