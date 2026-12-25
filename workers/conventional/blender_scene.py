"""Blender background script: procedural 3D environments, articulated actors and camera work.

This file is executed by Blender, not by the API Python interpreter.
"""
from __future__ import annotations

import colorsys
import hashlib
import json
import math
import os
import random
from pathlib import Path

import bpy
from mathutils import Vector


def parse_config():
    config_path = os.environ.get("STUDIOVOICE_BLENDER_CONFIG")
    if not config_path:
        # Fallback for manual Blender invocations.
        import sys
        arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
        if "--config" in arguments:
            index = arguments.index("--config")
            if index + 1 < len(arguments):
                config_path = arguments[index + 1]
    if not config_path:
        raise RuntimeError("Set STUDIOVOICE_BLENDER_CONFIG to the scene JSON path.")
    path = Path(config_path)
    if not path.is_file():
        raise RuntimeError("Blender scene configuration file does not exist.")
    return json.loads(path.read_text(encoding="utf-8"))


def clear_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for datablocks in (bpy.data.meshes, bpy.data.curves, bpy.data.materials,
                       bpy.data.cameras, bpy.data.lights, bpy.data.actions):
        for block in list(datablocks):
            if block.users == 0:
                datablocks.remove(block)


def material(name, color, roughness=0.72, metallic=0.0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1.0)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    if shader:
        shader.inputs["Base Color"].default_value = (*color, 1.0)
        shader.inputs["Roughness"].default_value = roughness
        shader.inputs["Metallic"].default_value = metallic
    return mat


def add_cube(name, location, scale, mat, bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if mat:
        obj.data.materials.append(mat)
    if bevel:
        mod = obj.modifiers.new("Soft cinematic edges", "BEVEL")
        mod.width = bevel
        mod.segments = 3
        obj.modifiers.new("Weighted corner normals", "WEIGHTED_NORMAL")
    return obj


def add_sphere(name, location, scale, mat, segments=24, rings=16):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=segments, ring_count=rings, radius=1, location=location
    )
    obj = bpy.context.object
    obj.name = name
    obj.scale = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if mat:
        obj.data.materials.append(mat)
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    return obj


def add_cylinder(name, location, radius, depth, mat, vertices=20):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=vertices, radius=radius, depth=depth, location=location
    )
    obj = bpy.context.object
    obj.name = name
    if mat:
        obj.data.materials.append(mat)
    bevel = obj.modifiers.new("Edge highlights", "BEVEL")
    bevel.width = min(0.06, radius * 0.12)
    bevel.segments = 2
    obj.modifiers.new("Weighted normals", "WEIGHTED_NORMAL")
    return obj


def add_between(name, start, end, radius, mat):
    a, b = Vector(start), Vector(end)
    direction = b - a
    obj = add_sphere(name, (a + b) / 2, (radius, radius, max(radius, direction.length / 2 + radius * 0.15)), mat)
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = direction.to_track_quat("Z", "Y")
    return obj


def seed_for(text):
    return int(hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:8], 16)


def palette(name, description):
    rng = random.Random(seed_for(name))
    hue = rng.random()
    clothing = colorsys.hsv_to_rgb(hue, 0.42 + rng.random() * 0.22, 0.24 + rng.random() * 0.22)
    hair_hue = (hue + 0.28 + rng.random() * 0.15) % 1.0
    hair = colorsys.hsv_to_rgb(hair_hue, 0.22 + rng.random() * 0.25, 0.06 + rng.random() * 0.12)
    skin_hint = (description or "").lower()
    skin_presets = [
        (0.66, 0.40, 0.27), (0.48, 0.27, 0.17), (0.76, 0.56, 0.40),
        (0.34, 0.20, 0.14), (0.57, 0.34, 0.23),
    ]
    if "fair" in skin_hint or "light skin" in skin_hint:
        skin = skin_presets[2]
    elif "dark skin" in skin_hint or "deep skin" in skin_hint:
        skin = skin_presets[3]
    else:
        skin = skin_presets[rng.randrange(len(skin_presets))]
    return clothing, hair, skin


def add_environment(heading, seed, shot_text="", duration_frames=120):
    rng = random.Random(seed)
    lower = heading.lower()
    sand = material("Warm sand", (0.55, 0.39, 0.22))
    road = material("Asphalt", (0.055, 0.067, 0.082), 0.93)
    concrete = material("Weathered concrete", (0.24, 0.26, 0.28))
    wall = material("Interior plaster", (0.22, 0.25, 0.29))
    floor = material("Interior floor", (0.12, 0.105, 0.09))
    foliage = material("Deep foliage", (0.075, 0.19, 0.105))
    trunk = material("Tree bark", (0.17, 0.09, 0.045))
    water = material("Ocean", (0.018, 0.15, 0.22), 0.25, 0.1)

    add_cube("Ground plane", (0, 0, -0.18), (80, 80, 0.3), floor if "int." in lower or "interior" in lower else concrete)
    if any(word in lower for word in ("beach", "coast", "sea", "ocean", "shore")):
        add_cube("Beach sand", (0, 5, -0.12), (80, 50, 0.2), sand)
        add_cube("Waterline", (0, 30, -0.10), (80, 34, 0.12), water)
        for index in range(3):
            x = rng.uniform(-18, 18)
            z = rng.uniform(1.8, 5.5)
            add_cylinder("Palm trunk", (x, rng.uniform(4, 9), z / 2), 0.16, z, trunk, 12)
            for angle in range(5):
                a = angle * math.tau / 5
                tip = (x + math.cos(a) * 2.1, rng.uniform(4, 9), z + math.sin(a) * 0.25)
                add_between("Palm frond", (x, 5, z), tip, 0.12, foliage)
    elif any(word in lower for word in ("forest", "jungle", "wood", "garden", "park")):
        add_cube("Forest floor", (0, 5, -0.08), (80, 80, 0.16), foliage)
        for index in range(12):
            x, y = rng.uniform(-22, 22), rng.uniform(1, 30)
            height = rng.uniform(3.5, 8.0)
            add_cylinder("Tree trunk", (x, y, height / 2), rng.uniform(0.12, 0.24), height, trunk, 10)
            add_sphere("Tree crown", (x, y, height * 0.82), (rng.uniform(1.0, 1.8), 1.1, rng.uniform(1.3, 2.0)), foliage, 16, 10)
    elif any(word in lower for word in ("street", "road", "city", "town", "market", "highway", "ext.")):
        add_cube("Road", (0, 5, -0.015), (13, 70, 0.07), road)
        for x in (-5.4, 5.4):
            add_cube("Sidewalk", (x, 5, 0.03), (2.0, 70, 0.18), concrete)
        marking = material("Road paint", (0.86, 0.82, 0.65))
        for y in range(-20, 34, 5):
            add_cube("Road centre marking", (0, y, 0.03), (0.12, 2.0, 0.025), marking)
        for side in (-1, 1):
            for index in range(5):
                x = side * rng.uniform(9, 16)
                y = rng.uniform(-12, 30)
                height = rng.uniform(5, 15)
                facade = material("Building facade", (rng.uniform(0.13, 0.32), rng.uniform(0.15, 0.34), rng.uniform(0.18, 0.37)))
                add_cube("City building", (x, y, height / 2), (rng.uniform(4, 8), rng.uniform(4, 9), height), facade, 0.08)
                for floor_index in range(min(3, max(1, int(height // 2.8)))):
                    for window_x in (-1.0, 1.0):
                        glass = material("Window glass", (0.055, 0.16, 0.21), 0.22, 0.18)
                        add_cube("Building window", (x + window_x, y - 2.0, floor_index * 2.8 + 1.8), (0.8, 0.05, 1.15), glass)
    else:
        # A controllable interior set with a back wall, practical window and furniture.
        back = add_cube("Back wall", (0, 7.0, 3.2), (20, 0.3, 6.4), wall)
        left = add_cube("Left wall", (-10, 0, 3.2), (0.3, 14, 6.4), wall)
        right = add_cube("Right wall", (10, 0, 3.2), (0.3, 14, 6.4), wall)
        window = material("Blue window glass", (0.035, 0.14, 0.22), 0.18, 0.25)
        add_cube("Window frame", (-3.8, 6.78, 3.4), (3.8, 0.12, 2.6), concrete)
        add_cube("Window pane", (-3.8, 6.68, 3.4), (3.45, 0.07, 2.25), window)
        furniture = material("Wood furniture", (0.18, 0.09, 0.035))
        if any(word in lower for word in ("office", "control room", "station", "lab")):
            add_cube("Console desk", (1.8, 1.0, 0.75), (4.4, 1.1, 0.18), furniture)
            for x in (0.3, 1.8, 3.3):
                add_cube("Monitor", (x, 1.45, 1.38), (1.0, 0.12, 0.85), material("Monitor screen", (0.02, 0.12, 0.16), 0.16))
        else:
            add_cube("Table top", (2.2, 1.7, 0.78), (3.8, 1.8, 0.16), furniture)
            for x in (0.7, 3.7):
                for y in (1.0, 2.4):
                    add_cube("Table leg", (x, y, 0.35), (0.12, 0.12, 0.8), furniture)
            add_cube("Sofa", (-3.0, 3.0, 0.55), (3.0, 1.2, 1.0), furniture, 0.18)
    return {
        "floor": floor, "wall": wall, "road": road, "foliage": foliage,
    }


def add_vehicle_prop(shot_text, duration_frames, rng, heading=""):
    text = (shot_text or "").lower()
    heading_text = (heading or "").lower()
    exterior = heading_text.startswith("ext") or any(word in heading_text for word in ("street", "road", "highway", "parking", "driveway", "city"))
    motion_cue = any(word in text for word in ("drives", "driving", "passes", "passing", "approaches", "pulls up", "left to right", "right to left", "moves across"))
    if not exterior or not motion_cue:
        return None
    vehicle_type = "bus" if "bus" in text else "car" if any(word in text for word in ("car", "taxi", "van", "vehicle")) else None
    if not vehicle_type:
        return None
    paint = material("Vehicle paint", (0.045, 0.14, 0.24) if vehicle_type == "bus" else (0.48, 0.06, 0.035), 0.28, 0.35)
    glass = material("Vehicle glass", (0.015, 0.075, 0.105), 0.12, 0.2)
    rubber = material("Tyres", (0.012, 0.014, 0.018), 0.95)
    chrome = material("Vehicle metal", (0.42, 0.45, 0.48), 0.22, 0.85)
    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0, 5, 0))
    vehicle = bpy.context.object
    vehicle.name = "Animated " + vehicle_type.title()
    length = 7.5 if vehicle_type == "bus" else 4.8
    height = 2.4 if vehicle_type == "bus" else 1.45
    body = add_cube(vehicle_type.title() + " body", (0, 0, height * 0.72), (length, 1.8, height * 0.7), paint, 0.18)
    body.parent = vehicle
    cabin = add_cube("Vehicle cabin", (0.25, -0.02, height * 1.22), (length * 0.48, 1.62, height * 0.5), paint, 0.16)
    cabin.parent = vehicle
    windshield = add_cube("Vehicle windshield", (-0.1, -0.84, height * 1.26), (length * 0.36, 0.06, height * 0.38), glass, 0.04)
    windshield.parent = vehicle
    for side in (-1, 1):
        for x in (-length * 0.32, 0, length * 0.30):
            if vehicle_type == "bus" or x == 0:
                window = add_cube("Vehicle side window", (x, side * 0.91, height * 1.23), (length * 0.17, 0.045, height * 0.34), glass, 0.04)
                window.parent = vehicle
        for x in (-length * 0.32, length * 0.32):
            bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.48 if vehicle_type == "bus" else 0.39, depth=0.18, location=(x, side * 0.92, 0.43))
            wheel = bpy.context.object
            wheel.name = "Vehicle wheel"
            wheel.rotation_euler[0] = math.pi / 2
            wheel.data.materials.append(rubber)
            wheel.parent = vehicle
    for x in (-length * 0.40, length * 0.40):
        lamp = add_sphere("Vehicle headlamp", (x, -0.93, height * 0.78), (0.12, 0.05, 0.09), chrome, 12, 8)
        lamp.parent = vehicle

    reverse = any(word in text for word in ("right to left", "moves left", "from right"))
    start_x, end_x = ((14, -14) if reverse else (-14, 14))
    vehicle.location.x = start_x
    vehicle.keyframe_insert(data_path="location", frame=1)
    vehicle.location.x = end_x
    vehicle.keyframe_insert(data_path="location", frame=duration_frames)
    for wheel in [obj for obj in vehicle.children if obj.name.startswith("Vehicle wheel")]:
        wheel.rotation_euler[1] = 0
        wheel.keyframe_insert(data_path="rotation_euler", frame=1)
        wheel.rotation_euler[1] = math.tau * 2
        wheel.keyframe_insert(data_path="rotation_euler", frame=duration_frames)
    return vehicle


def add_weather_effects(shot_text, duration_frames, seed):
    text = (shot_text or "").lower()
    rng = random.Random(seed + 23)
    if any(word in text for word in ("rain", "raining", "storm", "downpour")):
        rain_mat = material("Rain streaks", (0.32, 0.48, 0.62), 0.25)
        rain_shader = rain_mat.node_tree.nodes.get("Principled BSDF")
        if rain_shader:
            if "Emission Color" in rain_shader.inputs:
                rain_shader.inputs["Emission Color"].default_value = (0.12, 0.22, 0.35, 1)
                rain_shader.inputs["Emission Strength"].default_value = 0.45
            elif "Emission" in rain_shader.inputs:
                rain_shader.inputs["Emission"].default_value = (0.12, 0.22, 0.35, 1)
        rain_curve = bpy.data.curves.new("Rainfall splines", "CURVE")
        rain_curve.dimensions = "3D"
        rain_curve.bevel_depth = 0.006
        rain_curve.bevel_resolution = 1
        rain_curve.resolution_u = 1
        for _ in range(120):
            x, y, z = rng.uniform(-24, 24), rng.uniform(-10, 28), rng.uniform(1, 18)
            spline = rain_curve.splines.new("POLY")
            spline.points.add(1)
            spline.points[0].co = (x, y, z, 1)
            spline.points[1].co = (x - 0.08, y, z - 0.55, 1)
        rain = bpy.data.objects.new("Animated rainfall", rain_curve)
        bpy.context.collection.objects.link(rain)
        rain.data.materials.append(rain_mat)
        rain.location.z = 3
        rain.keyframe_insert(data_path="location", frame=1)
        rain.location.z = -3
        rain.keyframe_insert(data_path="location", frame=max(2, duration_frames))
        if rain.animation_data and rain.animation_data.action:
            for curve in getattr(rain.animation_data.action, "fcurves", []):
                curve.modifiers.new("CYCLES")

    if any(word in text for word in ("fire", "flames", "burning", "explosion")):
        fire = material("Fire glow", (1.0, 0.16, 0.018), 0.25)
        shader = fire.node_tree.nodes.get("Principled BSDF")
        if shader and "Emission Color" in shader.inputs:
            shader.inputs["Emission Color"].default_value = (1.0, 0.13, 0.008, 1)
            shader.inputs["Emission Strength"].default_value = 4.5
        flame = add_sphere("Animated fire glow", (0, 4, 0.9), (0.6, 0.5, 1.0), fire, 20, 12)
        for frame in range(1, duration_frames + 1, max(2, duration_frames // 8)):
            flicker = 0.75 + rng.random() * 0.65
            flame.scale = (0.6 * flicker, 0.5 * flicker, flicker)
            flame.keyframe_insert(data_path="scale", frame=frame)


BONES = {
    "root": ((0, 0, 0.0), (0, 0, 0.95), None),
    "pelvis": ((0, 0, 0.88), (0, 0, 1.10), "root"),
    "spine": ((0, 0, 1.03), (0, 0, 1.34), "pelvis"),
    "chest": ((0, 0, 1.30), (0, 0, 1.53), "spine"),
    "neck": ((0, 0, 1.50), (0, 0, 1.69), "chest"),
    "head": ((0, 0, 1.66), (0, 0, 1.98), "neck"),
    "upper_arm.L": ((-0.20, 0, 1.46), (-0.39, 0, 1.25), "chest"),
    "forearm.L": ((-0.39, 0, 1.25), (-0.49, 0, 1.02), "upper_arm.L"),
    "hand.L": ((-0.49, 0, 1.02), (-0.51, -0.02, 0.92), "forearm.L"),
    "upper_arm.R": ((0.20, 0, 1.46), (0.39, 0, 1.25), "chest"),
    "forearm.R": ((0.39, 0, 1.25), (0.49, 0, 1.02), "upper_arm.R"),
    "hand.R": ((0.49, 0, 1.02), (0.51, -0.02, 0.92), "forearm.R"),
    "thigh.L": ((-0.12, 0, 0.95), (-0.14, 0, 0.55), "pelvis"),
    "shin.L": ((-0.14, 0, 0.55), (-0.14, 0, 0.16), "thigh.L"),
    "foot.L": ((-0.14, 0, 0.16), (-0.14, -0.22, 0.08), "shin.L"),
    "thigh.R": ((0.12, 0, 0.95), (0.14, 0, 0.55), "pelvis"),
    "shin.R": ((0.14, 0, 0.55), (0.14, 0, 0.16), "thigh.R"),
    "foot.R": ((0.14, 0, 0.16), (0.14, -0.22, 0.08), "shin.R"),
}


def create_armature(name):
    arm_data = bpy.data.armatures.new(name + " Rig")
    arm = bpy.data.objects.new(name + " Rig", arm_data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    for bone_name, (head, tail, parent_name) in BONES.items():
        bone = arm_data.edit_bones.new(bone_name)
        bone.head = head
        bone.tail = tail
        if parent_name:
            bone.parent = arm_data.edit_bones[parent_name]
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.select_set(False)
    return arm


def rig_part(obj, arm, bone_name):
    group = obj.vertex_groups.new(name=bone_name)
    group.add(list(range(len(obj.data.vertices))), 1.0, "REPLACE")
    modifier = obj.modifiers.new("Character deformation rig", "ARMATURE")
    modifier.object = arm
    obj.parent = arm
    return obj


def create_procedural_character(name, description, position, animation, duration_frames, dialogue_text="", shot_text=""):
    clothing_rgb, hair_rgb, skin_rgb = palette(name, description)
    clothing = material(name + " wardrobe", clothing_rgb, 0.64)
    hair = material(name + " hair", hair_rgb, 0.9)
    skin = material(name + " skin", skin_rgb, 0.78)
    shoes = material(name + " shoes", (0.025, 0.03, 0.04), 0.65)
    eye_white = material("Eye white", (0.87, 0.88, 0.84), 0.28)
    iris = material("Iris", (0.10, 0.20, 0.24), 0.24)
    mouth_mat = material("Mouth", (0.055, 0.012, 0.014), 0.85)
    arm = create_armature(name)

    rig_part(add_sphere(name + " torso", (0, 0, 1.38), (0.29, 0.17, 0.34), clothing), arm, "chest")
    rig_part(add_sphere(name + " pelvis", (0, 0, 0.99), (0.23, 0.16, 0.19), clothing), arm, "pelvis")
    rig_part(add_sphere(name + " neck", (0, 0, 1.61), (0.09, 0.09, 0.13), skin), arm, "neck")
    rig_part(add_sphere(name + " head", (0, 0, 1.82), (0.17, 0.15, 0.23), skin), arm, "head")
    rig_part(add_sphere(name + " hair cap", (0, 0.005, 1.98), (0.18, 0.16, 0.10), hair), arm, "head")

    for side, x in (("L", -1), ("R", 1)):
        rig_part(add_sphere(name + " eye " + side, (x * 0.067, -0.137, 1.85), (0.031, 0.018, 0.027), eye_white, 16, 10), arm, "head")
        rig_part(add_sphere(name + " iris " + side, (x * 0.067, -0.154, 1.85), (0.013, 0.008, 0.016), iris, 12, 8), arm, "head")
        rig_part(add_sphere(name + " eyebrow " + side, (x * 0.067, -0.145, 1.895), (0.038, 0.012, 0.009), hair, 12, 8), arm, "head")
        rig_part(add_between(name + " upper arm " + side,
                              BONES["upper_arm." + side][0], BONES["upper_arm." + side][1], 0.085, clothing), arm, "upper_arm." + side)
        rig_part(add_between(name + " forearm " + side,
                              BONES["forearm." + side][0], BONES["forearm." + side][1], 0.063, clothing), arm, "forearm." + side)
        rig_part(add_sphere(name + " hand " + side, BONES["hand." + side][0], (0.055, 0.045, 0.075), skin), arm, "hand." + side)
        rig_part(add_between(name + " thigh " + side,
                              BONES["thigh." + side][0], BONES["thigh." + side][1], 0.105, clothing), arm, "thigh." + side)
        rig_part(add_between(name + " shin " + side,
                              BONES["shin." + side][0], BONES["shin." + side][1], 0.075, clothing), arm, "shin." + side)
        rig_part(add_sphere(name + " shoe " + side,
                            (x * 0.14, -0.10, 0.095), (0.09, 0.18, 0.065), shoes), arm, "foot." + side)
    rig_part(add_sphere(name + " nose", (0, -0.157, 1.81), (0.025, 0.045, 0.035), skin, 16, 10), arm, "head")
    mouth = add_sphere(name + " mouth", (0, -0.151, 1.755), (0.039, 0.014, 0.012), mouth_mat, 16, 8)
    rig_part(mouth, arm, "head")
    arm.location = position
    animate_procedural_rig(
        arm, mouth, animation, duration_frames,
        dialogue_text=dialogue_text if animation in {"talk", "laugh", "cry"} else "",
        shot_text=shot_text,
    )
    return arm


def _viseme_for_character(character):
    value = character.casefold()
    if value in "aāáàఅఆా":
        return (1.40, 1.60)
    if value in "eēiīఇఈఎఏెేిీ":
        return (1.20, 0.88)
    if value in "oōuūఉఊఒఓఔుూొోౌ":
        return (0.82, 1.25)
    if value in "bmp":
        return (0.86, 0.32)
    if character in ".,!?;:।॥":
        return (0.95, 0.30)
    return (1.0, 0.62)


def _animate_text_visemes(mouth, dialogue_text, duration_frames):
    """Approximate mouth-shape timing from graphemes; this is not phoneme alignment."""
    symbols = [character for character in (dialogue_text or "") if not character.isspace()]
    if not symbols:
        return
    weights = [2.0 if _viseme_for_character(character)[1] > 0.8 else 1.0 for character in symbols]
    total_weight = sum(weights)
    cumulative = 0.0
    segments = []
    for character, weight in zip(symbols, weights):
        start = int(cumulative / total_weight * (duration_frames - 1)) + 1
        cumulative += weight
        end = int(cumulative / total_weight * (duration_frames - 1)) + 1
        width, height = _viseme_for_character(character)
        segments.append((start, max(start, end), width, height))
    for frame in range(1, duration_frames + 1):
        segment = next((item for item in segments if item[0] <= frame <= item[1]), segments[-1])
        start, end, width, height = segment
        phase = (frame - start) / max(1, end - start)
        blend = 0.82 + 0.18 * math.sin(math.pi * phase)
        mouth.scale = (width * blend, 1.0, height * blend)
        mouth.keyframe_insert(data_path="scale", frame=frame)


def animate_procedural_rig(arm, mouth, animation, duration_frames, dialogue_text="", shot_text=""):
    action = bpy.data.actions.new(arm.name + " | " + animation)
    arm.animation_data_create()
    arm.animation_data.action = action
    for pb in arm.pose.bones:
        pb.rotation_mode = "XYZ"

    periodic = animation in {"walk", "run", "talk", "idle"}
    base_location = arm.location.copy()
    direction_text = (shot_text or "").casefold()
    if "left to right" in direction_text or "to the right" in direction_text:
        travel_x, travel_y = 2.0, 0.0
    elif "right to left" in direction_text or "to the left" in direction_text:
        travel_x, travel_y = -2.0, 0.0
    elif "toward camera" in direction_text or "towards camera" in direction_text:
        travel_x, travel_y = 0.0, -1.5
    elif "away from camera" in direction_text or "away from the camera" in direction_text:
        travel_x, travel_y = 0.0, 1.5
    else:
        travel_x, travel_y = 0.0, 0.8
    steps = sorted(set([1, max(2, duration_frames // 4), max(3, duration_frames // 2),
                        max(4, duration_frames * 3 // 4), duration_frames]))
    for frame in steps:
        phase = (frame - 1) / max(1, duration_frames - 1) * math.tau
        wave = math.sin(phase)
        pb = arm.pose.bones
        if animation in {"walk", "run"}:
            amplitude = 0.58 if animation == "walk" else 0.95
            pb["thigh.L"].rotation_euler.x = wave * amplitude
            pb["thigh.R"].rotation_euler.x = -wave * amplitude
            pb["shin.L"].rotation_euler.x = max(0.0, -wave) * 0.6
            pb["shin.R"].rotation_euler.x = max(0.0, wave) * 0.6
            pb["upper_arm.L"].rotation_euler.x = -wave * 0.42
            pb["upper_arm.R"].rotation_euler.x = wave * 0.42
            progress = (frame - 1) / max(1, duration_frames - 1)
            arm.location.x = base_location.x + travel_x * progress
            arm.location.y = base_location.y + travel_y * progress
            arm.location.z = base_location.z + 0.035 * abs(wave)
            arm.keyframe_insert(data_path="location", frame=frame)
        elif animation == "talk":
            pb["spine"].rotation_euler.x = 0.025 * wave
            pb["head"].rotation_euler.x = 0.045 * math.sin(phase * 2)
            pb["upper_arm.R"].rotation_euler.z = 0.18 + 0.16 * math.sin(phase * 2)
            pb["forearm.R"].rotation_euler.x = -0.18 - 0.1 * wave
            pb["upper_arm.L"].rotation_euler.z = -0.12 - 0.12 * math.sin(phase * 2 + 1)
        elif animation == "point":
            pb["upper_arm.R"].rotation_euler.z = 0.88
            pb["forearm.R"].rotation_euler.x = -0.12 + 0.04 * wave
            pb["head"].rotation_euler.z = -0.10
        elif animation == "laugh":
            pb["spine"].rotation_euler.x = -0.06 - 0.05 * abs(wave)
            pb["head"].rotation_euler.x = -0.12 * abs(wave)
            pb["upper_arm.L"].rotation_euler.x = 0.25 * abs(wave)
            pb["upper_arm.R"].rotation_euler.x = 0.25 * abs(wave)
            arm.location.z = 0.045 * abs(wave)
            arm.keyframe_insert(data_path="location", frame=frame)
        elif animation == "cry":
            pb["spine"].rotation_euler.x = 0.12 + 0.025 * wave
            pb["head"].rotation_euler.x = 0.22 + 0.035 * wave
            pb["upper_arm.L"].rotation_euler.z = 0.32
            pb["forearm.L"].rotation_euler.x = -0.45
        elif animation == "wave":
            pb["upper_arm.R"].rotation_euler.z = 0.90
            pb["forearm.R"].rotation_euler.x = -0.18 + 0.35 * wave
            pb["head"].rotation_euler.z = 0.035 * wave
        elif animation == "nod":
            pb["head"].rotation_euler.x = 0.16 * wave
        elif animation == "shrug":
            pb["upper_arm.L"].rotation_euler.z = -0.28
            pb["upper_arm.R"].rotation_euler.z = 0.28
            pb["spine"].rotation_euler.x = -0.025 * abs(wave)
        elif animation in {"crouch", "kneel"}:
            bend = -0.82 if animation == "crouch" else -1.10
            pb["thigh.L"].rotation_euler.x = bend
            pb["thigh.R"].rotation_euler.x = bend
            pb["shin.L"].rotation_euler.x = 1.15
            pb["shin.R"].rotation_euler.x = 1.15
            pb["spine"].rotation_euler.x = 0.08
        elif animation == "fear":
            pb["spine"].rotation_euler.x = 0.18
            pb["head"].rotation_euler.x = -0.08
            pb["upper_arm.L"].rotation_euler.z = -0.38
            pb["upper_arm.R"].rotation_euler.z = 0.38
        elif animation == "smile":
            pb["head"].rotation_euler.x = -0.025
        elif animation == "angry":
            pb["spine"].rotation_euler.x = -0.035
            pb["head"].rotation_euler.x = -0.045
            pb["upper_arm.L"].rotation_euler.z = -0.30
            pb["upper_arm.R"].rotation_euler.z = 0.32
            pb["forearm.L"].rotation_euler.x = -0.25
            pb["forearm.R"].rotation_euler.x = -0.25
        elif animation == "fight":
            pb["upper_arm.L"].rotation_euler.x = 0.5 * wave
            pb["upper_arm.R"].rotation_euler.x = -0.5 * wave
            pb["forearm.L"].rotation_euler.x = -0.35
            pb["forearm.R"].rotation_euler.x = -0.35
            pb["spine"].rotation_euler.x = 0.05 * wave
        elif animation == "turn":
            pb["spine"].rotation_euler.z = 0.22 * math.sin(phase / 2)
            pb["head"].rotation_euler.z = 0.28 * math.sin(phase / 2)
        elif animation == "sit":
            pb["thigh.L"].rotation_euler.x = -0.72
            pb["thigh.R"].rotation_euler.x = -0.72
            pb["shin.L"].rotation_euler.x = 0.85
            pb["shin.R"].rotation_euler.x = 0.85
            pb["spine"].rotation_euler.x = -0.05
        else:
            pb["spine"].rotation_euler.x = 0.018 * wave
            pb["head"].rotation_euler.z = 0.035 * wave
            pb["upper_arm.L"].rotation_euler.x = 0.025 * wave
            pb["upper_arm.R"].rotation_euler.x = -0.025 * wave
        for bone in pb:
            bone.keyframe_insert(data_path="rotation_euler", frame=frame)

    if animation in {"talk", "laugh", "cry"} and dialogue_text:
        _animate_text_visemes(mouth, dialogue_text, duration_frames)
    else:
        for frame in range(1, duration_frames + 1, max(4, duration_frames // 12)):
            pulse = 1.0 if animation == "laugh" else 0.62
            mouth.scale = (1.0, 1.0, pulse)
            mouth.keyframe_insert(data_path="scale", frame=frame)

    if periodic:
        # Blender 5 uses layered actions; cycle modifiers are optional.
        for curve in getattr(action, "fcurves", []):
            curve.modifiers.new("CYCLES")


def classify_action(shot):
    text = " ".join([
        shot.get("visual_direction", ""), shot.get("prompt", ""),
        shot.get("dialogue_text", ""), shot.get("delivery", ""), shot.get("cue", ""),
        (shot.get("director") or {}).get("action", ""), (shot.get("director") or {}).get("emotion", ""),
        (shot.get("director") or {}).get("blocking", "")
    ]).lower()
    if any(word in text for word in ("run", "running", "sprint", "chase")):
        return "run"
    if any(word in text for word in ("walk", "walking", "approach", "leave", "enters", "exits")):
        return "walk"
    if any(word in text for word in ("sit", "sits", "sitting", "chair")):
        return "sit"
    if any(word in text for word in ("point", "points", "indicates", "signals")):
        return "point"
    if any(word in text for word in ("turn", "turns", "looks back", "looks toward")):
        return "turn"
    if any(word in text for word in ("laugh", "laughing", "chuckles", "giggles")):
        return "laugh"
    if any(word in text for word in ("cry", "crying", "sobs", "weeping", "tears")):
        return "cry"
    if any(word in text for word in ("furious", "angry", "shouts", "shouting", "yells")):
        return "angry"
    if any(word in text for word in ("waves", "waving", "waves goodbye")):
        return "wave"
    if any(word in text for word in ("nods", "nodding")):
        return "nod"
    if any(word in text for word in ("shrugs", "shrugging")):
        return "shrug"
    if any(word in text for word in ("crouches", "crouching", "ducks down")):
        return "crouch"
    if any(word in text for word in ("kneels", "kneeling")):
        return "kneel"
    if any(word in text for word in ("smiles", "smiling", "grins")):
        return "smile"
    if any(word in text for word in ("afraid", "terrified", "fearful", "flinches")):
        return "fear"
    if any(word in text for word in ("fight", "punches", "kicks", "strikes")):
        return "fight"
    if shot.get("dialogue_text"):
        return "talk"
    return "idle"


def animate_imported_rig(armature, animation, duration_frames):
    """Apply a conservative humanoid animation when an uploaded rig has no clips."""
    bones = list(armature.pose.bones)
    if not bones:
        return False
    action = bpy.data.actions.new(armature.name + " | StudioVoice " + animation)
    armature.animation_data_create()
    armature.animation_data.action = action
    for bone in bones:
        bone.rotation_mode = "XYZ"
    frames = sorted(set([1, max(2, duration_frames // 4), max(3, duration_frames // 2),
                         max(4, duration_frames * 3 // 4), duration_frames]))
    periodic = animation in {"walk", "run", "talk", "idle"}
    for frame in frames:
        phase = (frame - 1) / max(1, duration_frames - 1) * math.tau
        wave = math.sin(phase)
        for bone in bones:
            key = bone.name.lower().replace(" ", "_")
            left = any(tag in key for tag in ("left", ".l", "_l", "-l"))
            right = any(tag in key for tag in ("right", ".r", "_r", "-r"))
            side = -1.0 if left else (1.0 if right else 0.0)
            rotation = bone.rotation_euler
            if animation in {"walk", "run"}:
                amplitude = 0.48 if animation == "walk" else 0.78
                if any(tag in key for tag in ("thigh", "upperleg", "upper_leg", "upleg")):
                    rotation.x = wave * amplitude * (1 if left else -1 if right else 0)
                elif any(tag in key for tag in ("shin", "calf", "lowerleg", "lower_leg")):
                    rotation.x = max(0.0, -wave if left else wave) * 0.48
                elif any(tag in key for tag in ("upperarm", "upper_arm", "arm")) and side:
                    rotation.x = -wave * 0.32 * side
            elif animation == "talk":
                if "head" in key:
                    rotation.z = 0.035 * math.sin(phase * 2)
                elif any(tag in key for tag in ("spine", "chest")):
                    rotation.x = 0.018 * wave
                elif any(tag in key for tag in ("upperarm", "upper_arm")) and right:
                    rotation.z = 0.12 + 0.12 * math.sin(phase * 2)
            elif animation == "point":
                if any(tag in key for tag in ("upperarm", "upper_arm")) and right:
                    rotation.z = 0.72
                elif any(tag in key for tag in ("forearm", "lowerarm")) and right:
                    rotation.x = -0.12
            elif animation == "wave":
                if any(tag in key for tag in ("upperarm", "upper_arm")) and right:
                    rotation.z = 0.90
                elif any(tag in key for tag in ("forearm", "lowerarm")) and right:
                    rotation.x = -0.18 + 0.35 * wave
            elif animation == "nod":
                if "head" in key:
                    rotation.x = 0.16 * wave
            elif animation == "shrug":
                if any(tag in key for tag in ("upperarm", "upper_arm")):
                    rotation.z = 0.28 * side
            elif animation in {"crouch", "kneel"}:
                if any(tag in key for tag in ("thigh", "upperleg", "upper_leg")):
                    rotation.x = -0.82 if animation == "crouch" else -1.10
                elif any(tag in key for tag in ("shin", "calf", "lowerleg", "lower_leg")):
                    rotation.x = 1.15
            elif animation == "turn":
                if "head" in key or "spine" in key:
                    rotation.z = 0.18 * math.sin(phase / 2)
            elif animation == "sit":
                if any(tag in key for tag in ("thigh", "upperleg", "upper_leg")):
                    rotation.x = -0.62
                elif any(tag in key for tag in ("shin", "calf", "lowerleg", "lower_leg")):
                    rotation.x = 0.72
            else:
                if "head" in key:
                    rotation.z = 0.025 * wave
                elif "spine" in key:
                    rotation.x = 0.012 * wave
            bone.keyframe_insert(data_path="rotation_euler", frame=frame)
    if periodic:
        # Blender 5 uses layered actions and no longer exposes the legacy
        # Action.fcurves collection in every context.
        for curve in getattr(action, "fcurves", []):
            curve.modifiers.new("CYCLES")
    return True


def animate_imported_root(root, animation, duration_frames, shot_text=""):
    if animation not in {"walk", "run"}:
        return
    direction = (shot_text or "").casefold()
    if "left to right" in direction or "to the right" in direction:
        dx, dy = 2.0, 0.0
    elif "right to left" in direction or "to the left" in direction:
        dx, dy = -2.0, 0.0
    elif "toward camera" in direction or "towards camera" in direction:
        dx, dy = 0.0, -1.5
    elif "away from camera" in direction:
        dx, dy = 0.0, 1.5
    else:
        dx, dy = 0.0, 0.8
    origin = root.location.copy()
    for frame in (1, max(2, duration_frames // 2), duration_frames):
        progress = (frame - 1) / max(1, duration_frames - 1)
        root.location.x = origin.x + dx * progress
        root.location.y = origin.y + dy * progress
        root.keyframe_insert(data_path="location", frame=frame)


def import_rigged_model(path, name, position, animation="idle", duration_frames=120, shot_text=""):
    path = Path(path)
    before_objects = set(bpy.data.objects)
    before_actions = set(bpy.data.actions)
    suffix = path.suffix.lower()
    try:
        # Import operators are bundled add-ons in standard Blender distributions.
        for addon_name in ("io_scene_gltf2", "io_scene_fbx"):
            try:
                bpy.ops.preferences.addon_enable(module=addon_name)
            except Exception:
                pass
        if suffix in {".glb", ".gltf"}:
            bpy.ops.import_scene.gltf(filepath=str(path))
        elif suffix == ".fbx":
            bpy.ops.import_scene.fbx(filepath=str(path), automatic_bone_orientation=True)
        else:
            raise RuntimeError("3D character files must be GLB, glTF or FBX.")
    except Exception as exc:
        raise RuntimeError(f"Could not import 3D character {name}: {exc}") from exc
    imported = list(set(bpy.data.objects) - before_objects)
    armatures = [obj for obj in imported if obj.type == "ARMATURE"]
    meshes = [obj for obj in imported if obj.type == "MESH"]
    if not armatures or not meshes:
        for obj in imported:
            bpy.data.objects.remove(obj, do_unlink=True)
        return None

    coords = []
    for obj in meshes:
        coords.extend([obj.matrix_world @ Vector(corner) for corner in obj.bound_box])
    if not coords:
        return None
    min_z = min(v.z for v in coords)
    max_z = max(v.z for v in coords)
    center_x = (min(v.x for v in coords) + max(v.x for v in coords)) / 2
    center_y = (min(v.y for v in coords) + max(v.y for v in coords)) / 2
    height = max(0.1, max_z - min_z)
    factor = 1.72 / height
    root = bpy.data.objects.new(name + " Imported Root", None)
    bpy.context.collection.objects.link(root)
    for obj in imported:
        if obj.parent not in imported:
            world = obj.matrix_world.copy()
            obj.parent = root
            obj.matrix_world = world
    root.scale = (factor, factor, factor)
    root.location = (
        position[0] - center_x * factor,
        position[1] - center_y * factor,
        position[2] - min_z * factor,
    )
    animate_imported_root(root, animation, duration_frames, shot_text)
    actions = list(set(bpy.data.actions) - before_actions)
    for arm in armatures:
        if arm.animation_data is None:
            arm.animation_data_create()
        if actions:
            preferred = next((a for a in actions if animation in a.name.lower()), None)
            if preferred is None:
                preferred = next((a for a in actions if "idle" in a.name.lower()), actions[0])
            arm.animation_data.action = preferred
        else:
            animate_imported_rig(arm, animation, duration_frames)
    return {"root": root, "armatures": armatures, "actions": actions}


def make_actor(config, index, position, animation, frames, shot):
    name = config.get("name") or "Character " + str(index + 1)
    description = config.get("description") or ""
    model_path = config.get("model_path") or ""
    if model_path:
        imported = import_rigged_model(
            model_path, name, position, animation, frames,
            shot_text=shot.get("visual_direction", "") + " " + shot.get("delivery", ""),
        )
        if imported:
            return imported
    rig = create_procedural_character(
        name, description, position, animation, frames,
        dialogue_text=shot.get("dialogue_text") or "",
        shot_text=shot.get("visual_direction", "") + " " + shot.get("delivery", ""),
    )
    return {"root": rig, "armatures": [rig], "actions": []}


def add_director_props(shot):
    """Build a small allow-listed set of readable practical props from AI direction."""
    director = shot.get("director") or {}
    props = [str(item).lower() for item in (director.get("props") or []) if isinstance(item, str)]
    visual_text = " ".join(props + [str(director.get("visual_direction") or "")]).lower()
    wood = material("Director prop wood", (0.19, 0.085, 0.035), 0.82)
    dark = material("Director prop dark finish", (0.025, 0.032, 0.042), 0.5)
    paper = material("Photograph paper", (0.62, 0.55, 0.43), 0.92)
    brass = material("Old brass", (0.42, 0.25, 0.07), 0.32, 0.72)

    if any(word in visual_text for word in ("door", "wooden door", "entry door")):
        add_cube("Director prop wooden door", (5.8, 6.72, 1.35), (1.85, 0.16, 2.65), wood, 0.06)
        for z in (0.55, 1.25, 2.0):
            add_cube("Door inset panel", (5.8, 6.62, z), (1.45, 0.035, 0.48), brass, 0.025)
        add_sphere("Door handle", (5.15, 6.53, 1.28), (0.08, 0.07, 0.08), brass, 16, 10)

    if any(word in visual_text for word in ("photograph", "photo frame", "framed photo", "portrait", "picture frame")):
        add_cube("Wall photograph frame", (3.8, 6.72, 2.45), (1.15, 0.10, 1.48), wood, 0.035)
        add_cube("Wall photograph image placeholder", (3.8, 6.655, 2.45), (0.94, 0.025, 1.25), paper)
        add_cube("Photograph inner shadow", (3.8, 6.635, 2.45), (0.82, 0.012, 1.12), dark)

    if any(word in visual_text for word in ("lantern", "hurricane lamp")):
        add_cylinder("Old brass lantern base", (2.6, 1.0, 0.65), 0.20, 0.16, brass, 16)
        add_cylinder("Lantern glass", (2.6, 1.0, 1.02), 0.14, 0.55, paper, 16)
        bpy.ops.object.light_add(type="POINT", location=(2.6, 0.8, 1.35))
        bpy.context.object.data.energy = 85
        bpy.context.object.data.color = (1.0, 0.48, 0.16)

    if any(word in visual_text for word in ("candle", "diya", "oil lamp")):
        add_cylinder("Practical candle", (-2.2, 0.8, 0.25), 0.08, 0.5, paper, 16)
        bpy.ops.object.light_add(type="POINT", location=(-2.2, 0.8, 0.62))
        bpy.context.object.data.energy = 35
        bpy.context.object.data.color = (1.0, 0.34, 0.08)

    if any(word in visual_text for word in ("book", "diary")):
        add_cube("Director prop book", (-1.6, 1.4, 0.92), (0.42, 0.30, 0.07), dark, 0.025)
    if any(word in visual_text for word in ("mobile phone", "smartphone", "phone")):
        add_cube("Director prop mobile phone", (1.3, 0.95, 0.96), (0.12, 0.06, 0.24), dark, 0.015)


def add_image_backdrop(image_path):
    """Place a user-owned still as a distant environment/backdrop plate."""
    if not image_path or not Path(image_path).is_file():
        return None
    image = bpy.data.images.load(str(image_path), check_existing=True)
    mat = bpy.data.materials.new("User supplied cinematic environment plate")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    shader = nodes.get("Principled BSDF")
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.interpolation = "Linear"
    links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    shader.inputs["Roughness"].default_value = 1.0
    if "Emission" in shader.inputs:
        links.new(texture.outputs["Color"], shader.inputs["Emission"])
        if "Emission Strength" in shader.inputs:
            shader.inputs["Emission Strength"].default_value = 0.35
    bpy.ops.mesh.primitive_plane_add(
        size=2,
        location=(0, 31, 10),
        rotation=(math.pi / 2, 0, 0),
    )
    plate = bpy.context.object
    plate.name = "User supplied background plate"
    plate.scale = (22, 13, 1)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    plate.data.materials.append(mat)
    return plate


def add_camera_and_lighting(shot, width, height, frame_count, aspect_ratio="16:9"):
    shot_type = shot.get("shot_type", "action_coverage")
    director = shot.get("director") or {}
    camera_plan = director.get("camera") or {}
    lighting_plan = director.get("lighting") or {}
    shot_size = camera_plan.get("shot_size") or director.get("shot_size") or (
        "wide" if shot_type == "establishing" else "close_up" if shot_type == "dialogue_closeup" else "medium"
    )

    if shot_size in {"close_up", "extreme_close", "medium_close", "insert"}:
        target = Vector((0, 0.0, 1.74 if shot_size != "insert" else 1.05))
        start = Vector((0.45, -4.7, 2.18 if shot_size != "insert" else 1.45))
        end = Vector((0.08, -3.8, 2.0 if shot_size != "insert" else 1.40))
        default_lens = 85 if shot_size == "extreme_close" else 72 if shot_size in {"close_up", "insert"} else 58
    elif shot_size in {"extreme_wide", "wide"}:
        target = Vector((0, 1.8, 1.15))
        start = Vector((0, -12.5, 5.2))
        end = Vector((0.4, -10.5, 4.6))
        default_lens = 24 if shot_size == "extreme_wide" else 32
    elif shot_size == "over_shoulder":
        target = Vector((0, 0.4, 1.68))
        start = Vector((1.45, -4.8, 2.05))
        end = Vector((1.25, -4.2, 1.98))
        default_lens = 50
    elif shot_size == "two_shot":
        target = Vector((0, 0.9, 1.35))
        start = Vector((0.2, -7.2, 3.0))
        end = Vector((0.1, -6.5, 2.7))
        default_lens = 40
    else:
        target = Vector((0, 0.7, 1.0))
        start = Vector((3.8, -7.5, 3.2))
        end = Vector((2.4, -6.3, 2.7))
        default_lens = 42

    angle = camera_plan.get("angle", "eye_level")
    if angle == "low_angle":
        start.z = max(0.7, start.z - 1.0)
        end.z = max(0.7, end.z - 0.8)
    elif angle == "high_angle":
        start.z += 2.0
        end.z += 1.5
    elif angle == "overhead":
        start = Vector((0.0, -2.0, 10.0))
        end = Vector((0.0, -1.8, 9.8))
    elif angle == "pov":
        start = Vector((0.0, -1.0, 1.65))
        end = Vector((0.0, -0.9, 1.65))
    elif angle == "dutch":
        pass

    movement = camera_plan.get("movement", "dolly_in")
    if movement == "static":
        end = start.copy()
    elif movement == "dolly_out":
        start, end = end.copy(), start.copy()
    elif movement == "pan_left":
        end.x = start.x - 1.6
    elif movement == "pan_right":
        end.x = start.x + 1.6
    elif movement == "tilt_up":
        end.z = start.z + 0.8
    elif movement == "tilt_down":
        end.z = max(0.6, start.z - 0.8)
    elif movement == "orbit":
        end.x = start.x + 1.2
    elif movement == "handheld":
        end.x = start.x + 0.16
        end.z = start.z + 0.10

    try:
        focal = max(18.0, min(135.0, float(camera_plan.get("lens_mm", default_lens))))
    except (TypeError, ValueError):
        focal = default_lens

    bpy.ops.object.empty_add(type="PLAIN_AXES", location=target)
    focus = bpy.context.object
    focus.name = "Camera focus target"
    bpy.ops.object.camera_add(location=start)
    camera = bpy.context.object
    camera.name = "Cinematic camera"
    camera.data.lens = focal
    if aspect_ratio == "1.43":
        camera.data.sensor_fit = "HORIZONTAL"
    elif aspect_ratio in {"1.90", "2.39"}:
        camera.data.sensor_fit = "VERTICAL"
    else:
        camera.data.sensor_fit = "AUTO"
    camera.data.dof.use_dof = shot_size in {"close_up", "extreme_close", "medium_close", "insert"}
    camera.data.dof.focus_object = focus
    camera.data.dof.aperture_fstop = 2.8 if camera.data.dof.use_dof else 5.6
    camera.rotation_euler = (focus.location - camera.location).to_track_quat("-Z", "Y").to_euler()
    if angle == "dutch":
        camera.rotation_euler[2] += math.radians(8)
    camera.keyframe_insert(data_path="location", frame=1)
    camera.location = end
    camera.rotation_euler = (focus.location - camera.location).to_track_quat("-Z", "Y").to_euler()
    if angle == "dutch":
        camera.rotation_euler[2] += math.radians(8)
    camera.keyframe_insert(data_path="location", frame=frame_count)
    camera.keyframe_insert(data_path="rotation_euler", frame=frame_count)
    bpy.context.scene.camera = camera

    mood = lighting_plan.get("mood", "natural")
    temperature = lighting_plan.get("color_temperature", "neutral")
    if mood in {"moonlight", "storm"} or temperature == "cool":
        key_color, fill_color, rim_color = (0.68, 0.78, 1.0), (0.42, 0.60, 1.0), (0.72, 0.82, 1.0)
    elif mood in {"warm_interior", "golden_hour", "candlelight"} or temperature == "warm":
        key_color, fill_color, rim_color = (1.0, 0.68, 0.42), (1.0, 0.82, 0.65), (1.0, 0.48, 0.22)
    elif mood == "noir" or mood == "low_key":
        key_color, fill_color, rim_color = (0.72, 0.78, 0.90), (0.30, 0.38, 0.52), (0.88, 0.90, 1.0)
    else:
        key_color, fill_color, rim_color = (1.0, 0.80, 0.65), (0.58, 0.72, 1.0), (1.0, 0.55, 0.32)

    power_scale = 0.62 if mood in {"noir", "low_key"} else 1.2 if mood == "high_key" else 1.0
    if mood == "candlelight":
        power_scale = 0.72

    def area(name, location, energy, size, color, target_point):
        bpy.ops.object.light_add(type="AREA", location=location)
        light = bpy.context.object
        light.name = name
        light.data.energy = energy * power_scale
        light.data.shape = "DISK"
        light.data.size = size
        light.data.color = color
        light.rotation_euler = (Vector(target_point) - light.location).to_track_quat("-Z", "Y").to_euler()

    area("Soft key light", (-4.0, -4.5, 7.5), 1500, 5.5, key_color, (0, 0, 1.1))
    area("Cool fill light", (4.2, -2.5, 4.5), 850, 4.0, fill_color, (0, 0, 1.2))
    area("Back rim light", (0.0, 5.0, 6.0), 1900, 3.5, rim_color, (0, 0, 1.3))
    return camera


def main():
    config = parse_config()
    clear_scene()
    scene_data = config.get("scene") or {}
    shot = config.get("shot") or {}
    heading = scene_data.get("heading") or "UNTITLED SCENE"
    duration = int(config.get("duration_seconds", 8))
    smoke_test = bool(config.get("smoke_test"))
    frames = 3 if smoke_test else duration * 24
    fps = 3 if smoke_test else 24
    orientation = config.get("orientation", "landscape")
    aspect_text = str(config.get("aspect_ratio") or ("9:16" if orientation == "portrait" else "16:9"))
    aspect_ratio = (float(aspect_text.split(":")[0]) / float(aspect_text.split(":")[1])) if ":" in aspect_text else float(aspect_text)
    if aspect_text == "16:9" and orientation == "portrait":
        aspect_ratio = 9 / 16
    if smoke_test:
        if aspect_ratio < 1:
            width, height = 180, int(round((180 / aspect_ratio) / 2) * 2)
        else:
            height, width = 180, int(round((180 * aspect_ratio) / 2) * 2)
    elif config.get("render_width") and config.get("render_height"):
        width = int(config["render_width"])
        height = int(config["render_height"])
        if width < 320 or height < 320 or width > 8192 or height > 8192 or width * height > 17_000_000:
            raise ValueError("Requested native render dimensions exceed the worker safety limits.")
        if width % 2 or height % 2:
            raise ValueError("Requested native render dimensions must be even.")
    else:
        if aspect_ratio < 1:
            width, height = 720, int(round((720 / aspect_ratio) / 2) * 2)
        else:
            height, width = 720, int(round((720 * aspect_ratio) / 2) * 2)
    seed = seed_for(scene_data.get("scene_id") or heading)
    random.seed(seed)

    shot_text = " ".join([shot.get("visual_direction", ""), shot.get("prompt", ""), shot.get("dialogue_text", ""), str((shot.get("director") or {}).get("environment_detail", ""))])
    add_environment(heading, seed, shot_text, frames)
    add_director_props(shot)
    add_vehicle_prop(shot_text, frames, random.Random(seed), heading)
    add_weather_effects(shot_text, frames, seed)
    add_image_backdrop(config.get("background_image"))
    animation = classify_action(shot)
    cast = config.get("characters") or []
    speaker = (shot.get("speaker") or "").strip().casefold()
    if not cast:
        cast = [{"name": shot.get("speaker") or "Lead Character", "description": "", "model_path": ""}]
    elif speaker and not any((item.get("name") or "").strip().casefold() == speaker for item in cast):
        cast.insert(0, {"name": shot.get("speaker"), "description": "", "model_path": ""})
    if speaker:
        cast.sort(key=lambda item: 0 if (item.get("name") or "").strip().casefold() == speaker else 1)
    cast = cast[:4]
    if shot.get("shot_type") == "dialogue_closeup":
        positions = [(0.0, 0.5, 0.0), (2.6, 1.2, 0.0), (-2.7, 1.4, 0.0), (4.0, 3.0, 0.0)]
    else:
        positions = [(-2.0, 0.4, 0.0), (1.8, 0.9, 0.0), (0.0, 2.2, 0.0), (3.5, 2.8, 0.0)]
    for index, character in enumerate(cast):
        actor_animation = animation if index == 0 else "idle"
        make_actor(character, index, positions[index], actor_animation, frames, shot)

    if shot.get("shot_type") == "dialogue_closeup":
        # Move the primary actor to the visual centre for a conventional dialogue setup.
        # The camera's close-up framing remains stable between shots for the same speaker.
        pass

    world = bpy.data.worlds.new("StudioVoice cinematic world")
    world.use_nodes = True
    mood = str(((shot.get("director") or {}).get("lighting") or {}).get("mood") or "natural")
    if mood in {"moonlight", "storm", "noir"}:
        world.node_tree.nodes["Background"].inputs[0].default_value = (0.012, 0.025, 0.065, 1)
        world.node_tree.nodes["Background"].inputs[1].default_value = 0.16
    elif mood in {"warm_interior", "golden_hour", "candlelight"}:
        world.node_tree.nodes["Background"].inputs[0].default_value = (0.09, 0.045, 0.018, 1)
        world.node_tree.nodes["Background"].inputs[1].default_value = 0.24
    else:
        world.node_tree.nodes["Background"].inputs[0].default_value = (0.028, 0.038, 0.055, 1)
        world.node_tree.nodes["Background"].inputs[1].default_value = 0.32
    bpy.context.scene.world = world
    add_camera_and_lighting(shot, width, height, frames, aspect_ratio=aspect_text)

    scene = bpy.context.scene
    # Conventional workers may be CPU-only GCE VMs. Cycles CPU avoids relying on
    # a display server or a CUDA/OpenGL device, unlike Eevee.
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = max(4, min(128, int(os.environ.get("STUDIOVOICE_3D_SAMPLES", "12"))))
    scene.cycles.use_denoising = bool(getattr(bpy.app.build_options, "openimagedenoise", False))
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    if hasattr(scene.cycles, "use_adaptive_sampling"):
        scene.cycles.use_adaptive_sampling = True
    if hasattr(scene.cycles, "adaptive_threshold"):
        scene.cycles.adaptive_threshold = 0.08
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = int(os.environ.get("STUDIOVOICE_3D_RESOLUTION_PERCENT", "100"))
    scene.render.fps = fps
    scene.frame_start = 1
    scene.frame_end = frames
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.film_transparent = False
    scene.render.filepath = str(Path(config["output_dir"]) / "frame_")
    scene.view_settings.view_transform = "AgX" if "AgX" in scene.view_settings.bl_rna.properties["view_transform"].enum_items.keys() else "Standard"
    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = int(os.environ.get("STUDIOVOICE_3D_SAMPLES", "16"))
    scene.render.image_settings.color_depth = "8"
    scene.render.use_file_extension = True

    for frame in range(1, frames + 1):
        scene.frame_set(frame)
        scene.render.filepath = str(Path(config["output_dir"]) / f"frame_{frame:05d}.png")
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
