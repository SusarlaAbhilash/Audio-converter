"""Headless Blender scene builder for Conventional Cinema's procedural 3D mode.

This script is executed by Blender's embedded Python runtime. It creates original,
stylized, fully 3D procedural actors with a reusable armature, keyframed body
performance and text-timed mouth shapes, plus a procedural location, cinematic
camera, lighting and an H.264 shot render. It does not claim phoneme-accurate
lip-sync or photorealistic AAA character quality.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def args_after_separator():
    raw = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    return parser.parse_args(raw)


def material(name, color, roughness=0.58, metallic=0.0, subsurface=0.0):
    mat = bpy.data.materials.new(name=name)
    mat.diffuse_color = (*color, 1.0)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = subsurface
    return mat


def assign_rig(obj, rig, bone_name):
    if not rig or not bone_name:
        return
    group = obj.vertex_groups.new(name=bone_name)
    if obj.data.vertices:
        group.add([vertex.index for vertex in obj.data.vertices], 1.0, "REPLACE")
    modifier = obj.modifiers.new("Character Armature", "ARMATURE")
    modifier.object = rig
    modifier.use_vertex_groups = True


def ellipsoid(name, location, scale, mat, rig=None, bone=None, rotation=None):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=24, ring_count=16, radius=1.0, location=location
    )
    obj = bpy.context.object
    obj.name = name
    obj.scale = scale
    if rotation is not None:
        obj.rotation_euler = rotation
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if mat:
        obj.data.materials.append(mat)
    assign_rig(obj, rig, bone)
    return obj


def capsule(name, start, end, radius, mat, rig, bone):
    a, b = Vector(start), Vector(end)
    direction = b - a
    center = (a + b) * 0.5
    rotation = direction.to_track_quat("Z", "Y").to_euler()
    return ellipsoid(
        name, center, (radius, radius, direction.length * 0.62 + radius),
        mat, rig, bone, rotation,
    )


def cube(name, location, scale, mat, bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if mat:
        obj.data.materials.append(mat)
    if bevel:
        modifier = obj.modifiers.new("Soft cinematic edges", "BEVEL")
        modifier.width = bevel
        modifier.segments = 3
    return obj


def cylinder(name, location, radius, depth, mat, vertices=24):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=vertices, radius=radius, depth=depth, location=location
    )
    obj = bpy.context.object
    obj.name = name
    if mat:
        obj.data.materials.append(mat)
    return obj


def create_rig(name, x_offset):
    bpy.ops.object.armature_add(enter_editmode=True, location=(x_offset, 0, 0))
    rig = bpy.context.object
    rig.name = name + "_Rig"
    rig.data.name = name + "_Skeleton"
    edit = rig.data.edit_bones
    root = edit[0]
    root.name = "root"
    root.head = (0, 0, 0.0)
    root.tail = (0, 0, 0.45)

    specs = [
        ("hips", (0, 0, 0.95), (0, 0, 1.45), "root"),
        ("spine", (0, 0, 1.35), (0, 0, 2.05), "hips"),
        ("chest", (0, 0, 1.95), (0, 0, 2.48), "spine"),
        ("neck", (0, 0, 2.43), (0, 0, 2.78), "chest"),
        ("head", (0, 0, 2.72), (0, 0, 3.42), "neck"),
    ]
    for side, sign in (("L", -1), ("R", 1)):
        specs.extend([
            ("upper_arm." + side, (sign * 0.34, 0, 2.34), (sign * 0.66, 0, 1.88), "chest"),
            ("forearm." + side, (sign * 0.66, 0, 1.88), (sign * 0.70, -0.02, 1.43), "upper_arm." + side),
            ("hand." + side, (sign * 0.70, -0.02, 1.43), (sign * 0.70, -0.04, 1.22), "forearm." + side),
            ("thigh." + side, (sign * 0.18, 0, 1.16), (sign * 0.20, 0, 0.63), "hips"),
            ("shin." + side, (sign * 0.20, 0, 0.63), (sign * 0.20, -0.02, 0.16), "thigh." + side),
            ("foot." + side, (sign * 0.20, -0.02, 0.16), (sign * 0.20, -0.28, 0.10), "shin." + side),
        ])
    for bone_name, head, tail, parent_name in specs:
        bone = edit.new(bone_name)
        bone.head, bone.tail = head, tail
        bone.parent = edit.get(parent_name)
        bone.use_connect = False
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.show_in_front = True
    for bone in rig.pose.bones:
        bone.rotation_mode = "XYZ"
    return rig


def character_palette(profile, name):
    seed_text = str(profile.get("character_id") or profile.get("id") or name).encode("utf-8")
    seed = int(hashlib.sha256(seed_text).hexdigest()[:8], 16)
    rng = random.Random(seed)
    skin_options = [(0.52, 0.29, 0.19), (0.68, 0.43, 0.30), (0.35, 0.19, 0.12), (0.78, 0.57, 0.42)]
    hair_options = [(0.035, 0.025, 0.02), (0.12, 0.055, 0.025), (0.24, 0.16, 0.08), (0.32, 0.22, 0.12)]
    wardrobe = [(0.10, 0.18, 0.29), (0.36, 0.12, 0.10), (0.12, 0.28, 0.22), (0.36, 0.30, 0.18), (0.22, 0.18, 0.32)]
    skin, hair, clothes = rng.choice(skin_options), rng.choice(hair_options), rng.choice(wardrobe)
    description = str(profile.get("description") or "").lower()
    color_map = {
        "red": (0.48, 0.055, 0.04), "blue": (0.055, 0.14, 0.42),
        "green": (0.055, 0.28, 0.12), "black": (0.025, 0.025, 0.03),
        "white": (0.78, 0.76, 0.70), "yellow": (0.62, 0.40, 0.035),
        "purple": (0.27, 0.075, 0.34), "brown": (0.20, 0.085, 0.035),
    }
    for color_name, rgb in color_map.items():
        if color_name + " hair" in description:
            hair = rgb
        if any(token in description for token in (color_name + " shirt", color_name + " jacket", color_name + " dress", "wearing " + color_name)):
            clothes = rgb
    skin_words = {
        "fair skin": (0.78, 0.57, 0.43), "light skin": (0.72, 0.49, 0.34),
        "medium brown skin": (0.52, 0.29, 0.19), "dark skin": (0.32, 0.17, 0.11),
    }
    for phrase, rgb in skin_words.items():
        if phrase in description:
            skin = rgb
    return seed, skin, hair, clothes


def build_character(name, profile, x_offset, seed_salt=0):
    profile = profile or {}
    seed, skin_color, hair_color, outfit_color = character_palette(profile, name)
    rng = random.Random(seed + seed_salt)
    skin = material(name + "_Skin", skin_color, 0.48, subsurface=0.06)
    hair = material(name + "_Hair", hair_color, 0.78)
    outfit = material(name + "_Wardrobe", outfit_color, 0.62)
    trousers = material(name + "_Trousers", tuple(max(0.025, c * 0.52) for c in outfit_color), 0.78)
    shoe_mat = material(name + "_Shoes", (0.035, 0.04, 0.05), 0.5)
    eye_white = material(name + "_EyeWhite", (0.88, 0.83, 0.72), 0.28)
    iris = material(name + "_Iris", (0.07, 0.12, 0.15), 0.25)
    mouth_mat = material(name + "_Mouth", (0.12, 0.025, 0.035), 0.62)
    rig = create_rig(name, x_offset)

    def pos(x, y, z):
        return (x + x_offset, y, z)

    ellipsoid(name + "_Pelvis", pos(0, 0, 1.25), (0.31, 0.22, 0.30), trousers, rig, "hips")
    ellipsoid(name + "_Torso", pos(0, 0, 1.95), (0.43, 0.25, 0.63), outfit, rig, "chest")
    ellipsoid(name + "_ShirtFront", pos(0, -0.205, 2.02), (0.20, 0.055, 0.47), skin, rig, "chest")
    ellipsoid(name + "_Neck", pos(0, 0, 2.58), (0.13, 0.13, 0.20), skin, rig, "neck")
    ellipsoid(name + "_Head", pos(0, -0.005, 3.02), (0.29, 0.26, 0.39), skin, rig, "head")
    ellipsoid(name + "_HairCap", pos(0, 0.005, 3.28), (0.305, 0.275, 0.19), hair, rig, "head")
    ellipsoid(name + "_HairFringe", pos(0, -0.235, 3.20), (0.23, 0.075, 0.10), hair, rig, "head")
    description = str(profile.get("description") or "").lower()
    if "long hair" in description:
        for side_sign in (-1, 1):
            ellipsoid(name + "_LongHair", pos(side_sign * 0.23, 0.075, 2.82), (0.12, 0.16, 0.48), hair, rig, "head")
    if "beard" in description:
        ellipsoid(name + "_Beard", pos(0, -0.225, 2.78), (0.205, 0.075, 0.16), hair, rig, "head")
    if "glasses" in description or "spectacles" in description:
        for side_sign in (-1, 1):
            bpy.ops.mesh.primitive_torus_add(
                major_radius=0.061, minor_radius=0.009,
                location=pos(side_sign * 0.105, -0.273, 3.075),
                rotation=(math.radians(90), 0, 0),
            )
            frame = bpy.context.object
            frame.name = name + "_GlassesFrame"
            frame.data.materials.append(hair)
            assign_rig(frame, rig, "head")
        capsule(name + "_GlassesBridge", pos(-0.045, -0.273, 3.075), pos(0.045, -0.273, 3.075), 0.008, hair, rig, "head")
    for sign in (-1, 1):
        ellipsoid(name + "_Ear", pos(sign * 0.29, -0.005, 3.01), (0.055, 0.075, 0.095), skin, rig, "head")
        ellipsoid(name + "_EyeWhite", pos(sign * 0.105, -0.244, 3.075), (0.054, 0.027, 0.043), eye_white, rig, "head")
        ellipsoid(name + "_Iris", pos(sign * 0.105, -0.268, 3.075), (0.022, 0.012, 0.026), iris, rig, "head")
        ellipsoid(name + "_Brow", pos(sign * 0.105, -0.25, 3.145), (0.07, 0.025, 0.018), hair, rig, "head")
    ellipsoid(name + "_Nose", pos(0, -0.285, 2.96), (0.055, 0.075, 0.09), skin, rig, "head")
    mouth = ellipsoid(name + "_Mouth", pos(0, -0.262, 2.835), (0.095, 0.018, 0.022), mouth_mat, rig, "head")
    # Text-timed mouth shape key: intentionally approximate, not phoneme-accurate lip-sync.
    if mouth.data.shape_keys is None:
        mouth.shape_key_add(name="Basis")
    open_key = mouth.shape_key_add(name="TalkOpen")
    for vertex in open_key.data:
        vertex.co.z = mouth.data.vertices[vertex.index].co.z * 2.5
        vertex.co.x = mouth.data.vertices[vertex.index].co.x * 1.10
    smile_key = mouth.shape_key_add(name="Smile")
    frown_key = mouth.shape_key_add(name="Frown")
    for vertex in smile_key.data:
        vertex.co.z += abs(vertex.co.x) * 0.32
    for vertex in frown_key.data:
        vertex.co.z -= abs(vertex.co.x) * 0.32

    capsule(name + "_UpperArm_L", pos(-0.34, 0, 2.34), pos(-0.66, 0, 1.88), 0.135, outfit, rig, "upper_arm.L")
    capsule(name + "_Forearm_L", pos(-0.66, 0, 1.88), pos(-0.70, -0.02, 1.43), 0.105, skin, rig, "forearm.L")
    capsule(name + "_UpperArm_R", pos(0.34, 0, 2.34), pos(0.66, 0, 1.88), 0.135, outfit, rig, "upper_arm.R")
    capsule(name + "_Forearm_R", pos(0.66, 0, 1.88), pos(0.70, -0.02, 1.43), 0.105, skin, rig, "forearm.R")
    for side, sign in (("L", -1), ("R", 1)):
        ellipsoid(name + "_Hand", pos(sign * 0.70, -0.035, 1.34), (0.115, 0.085, 0.13), skin, rig, "hand." + side)
        capsule(name + "_Thigh", pos(sign * 0.18, 0, 1.16), pos(sign * 0.20, 0, 0.63), 0.17, trousers, rig, "thigh." + side)
        capsule(name + "_Shin", pos(sign * 0.20, 0, 0.63), pos(sign * 0.20, -0.02, 0.16), 0.115, trousers, rig, "shin." + side)
        ellipsoid(name + "_Shoe", pos(sign * 0.20, -0.15, 0.105), (0.14, 0.25, 0.105), shoe_mat, rig, "foot." + side)

    # Small costume accents help distinguish the generated actors in wide shots.
    accent = material(name + "_WardrobeAccent", (0.72, 0.52, 0.25), 0.38, metallic=0.18)
    ellipsoid(name + "_CollarPin", pos(0.0, -0.255, 2.43), (0.035, 0.018, 0.035), accent, rig, "chest")
    return {"rig": rig, "mouth": mouth, "name": name, "seed": seed}


def animate_character(actor, shot, duration, fps=24, phase=0.0):
    rig, mouth = actor["rig"], actor["mouth"]
    total = max(2, int(duration * fps))
    text = str(shot.get("dialogue_text") or "")
    direction = str(shot.get("visual_direction") or shot.get("prompt") or "").lower()
    combined = (direction + " " + text).lower()
    is_run = any(word in combined for word in ("run", "running", "sprint", "chase"))
    is_walk = is_run or any(word in combined for word in ("walk", "walking", "approach", "leave", "enter", "crosses", "moves"))
    is_sit = any(word in combined for word in ("sit", "sits", "sitting", "seated"))
    is_wave = any(word in combined for word in ("wave", "waves", "waving", "goodbye"))
    is_point = any(word in combined for word in ("point", "points", "pointing", "indicate"))
    is_fight = any(word in combined for word in ("fight", "punch", "hit", "strike", "attack"))
    is_fall = any(word in combined for word in ("fall", "falls", "falling", "collapse", "collapses"))
    is_talk = bool(text)
    happy = any(word in combined for word in ("happy", "smile", "laugh", "joy", "relief", "excited"))
    sad = any(word in combined for word in ("sad", "cry", "fear", "worried", "angry", "furious", "shout"))
    for bone in rig.pose.bones:
        bone.rotation_euler = (0.0, 0.0, 0.0)
    for frame in (1, max(2, total // 2), total):
        bpy.context.scene.frame_set(frame)
        t = frame / max(1, total)
        bob = 0.025 * math.sin(t * math.tau * 2 + phase)
        rig.pose.bones["hips"].location.z = bob - (0.28 if is_sit else 0.0)
        rig.pose.bones["hips"].location.x = (t - 0.5) * 0.55 if is_walk else 0.0
        rig.pose.bones["hips"].keyframe_insert(data_path="location", frame=frame)
        rig.pose.bones["spine"].rotation_euler.x = 0.48 if is_fall else (0.025 * math.sin(t * math.tau + phase))
        rig.pose.bones["spine"].keyframe_insert(data_path="rotation_euler", frame=frame)
        rig.pose.bones["head"].rotation_euler.x = 0.035 * math.sin(t * math.tau * 1.4 + phase)
        rig.pose.bones["head"].rotation_euler.z = 0.055 * math.sin(t * math.tau + phase)
        rig.pose.bones["head"].keyframe_insert(data_path="rotation_euler", frame=frame)
        if is_walk:
            swing = math.sin(t * math.tau * (2.2 if is_run else 1.4) + phase) * (0.68 if is_run else 0.42)
            rig.pose.bones["thigh.L"].rotation_euler.x = swing
            rig.pose.bones["thigh.R"].rotation_euler.x = -swing
            rig.pose.bones["upper_arm.L"].rotation_euler.x = -swing * 0.75
            rig.pose.bones["upper_arm.R"].rotation_euler.x = swing * 0.75
        elif is_talk:
            gesture = 0.12 + 0.14 * math.sin(t * math.tau * 1.8 + phase)
            rig.pose.bones["upper_arm.R"].rotation_euler.x = -gesture
            rig.pose.bones["forearm.R"].rotation_euler.x = -0.16 * abs(math.sin(t * math.tau * 1.8))
        if is_sit:
            rig.pose.bones["thigh.L"].rotation_euler.x = -0.48
            rig.pose.bones["thigh.R"].rotation_euler.x = -0.48
        if is_wave:
            rig.pose.bones["upper_arm.R"].rotation_euler.z = -0.65
            rig.pose.bones["forearm.R"].rotation_euler.x = -0.85 * abs(math.sin(t * math.tau * 2.5))
        if is_point:
            rig.pose.bones["upper_arm.R"].rotation_euler.z = -0.28
            rig.pose.bones["forearm.R"].rotation_euler.x = -0.22
        if is_fight:
            rig.pose.bones["upper_arm.R"].rotation_euler.x = -0.65 * abs(math.sin(t * math.tau * 2.0))
            rig.pose.bones["forearm.R"].rotation_euler.x = -0.95
        for bone_name in ("thigh.L", "thigh.R", "upper_arm.L", "upper_arm.R", "forearm.R"):
            rig.pose.bones[bone_name].keyframe_insert(data_path="rotation_euler", frame=frame)

    if mouth.data.shape_keys:
        keys = mouth.data.shape_keys.key_blocks
        if happy:
            keys["Smile"].value = 0.7
        if sad:
            keys["Frown"].value = 0.65
        keys["Smile"].keyframe_insert(data_path="value", frame=1)
        keys["Frown"].keyframe_insert(data_path="value", frame=1)
        keys["Smile"].keyframe_insert(data_path="value", frame=total)
        keys["Frown"].keyframe_insert(data_path="value", frame=total)

    if is_talk and mouth.data.shape_keys:
        key = mouth.data.shape_keys.key_blocks.get("TalkOpen")
        # Approximate syllabic cadence from text length. Real lip-sync requires aligned phonemes/audio.
        syllables = max(2, min(80, len([c for c in text if c.lower() in "aeiouyఅఆఇఈఉఊఎఏఐఒఓౌ"]) ))
        pulse = max(3, int(total / max(2, syllables * 1.5)))
        for f in range(1, total + 1, pulse):
            key.value = 1.0 if (f // pulse) % 2 == 0 else 0.15
            key.keyframe_insert(data_path="value", frame=f)
        key.value = 0.0
        key.keyframe_insert(data_path="value", frame=total)
    # Smooth all keyed curves for deliberate theatrical movement.
    action = rig.animation_data.action if rig.animation_data else None
    if action:
        for curve in action.fcurves:
            for point in curve.keyframe_points:
                point.interpolation = "BEZIER"


def add_environment(scene, background_image=None):
    heading = str(scene.get("heading") or "").lower()
    narration = str(scene.get("scene_text") or "").lower()
    context = heading + " " + narration
    night = any(word in context for word in ("night", "midnight", "dusk", "dark", "evening"))
    rain = any(word in context for word in ("rain", "storm", "wet", "thunder"))
    interior = heading.startswith("int") or any(word in context for word in ("room", "office", "control", "hospital", "house", "corridor", "station", "hall"))
    floor_mat = material("Environment_Floor", (0.055, 0.075, 0.09) if night else (0.20, 0.24, 0.23), 0.82)
    wall_mat = material("Environment_Walls", (0.055, 0.085, 0.12) if night else (0.34, 0.37, 0.35), 0.9)
    trim_mat = material("Environment_Trim", (0.16, 0.22, 0.27), 0.5, metallic=0.1)
    glass = material("Environment_Glass", (0.035, 0.12, 0.19), 0.18, metallic=0.25)
    bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 0, -0.02))
    floor = bpy.context.object
    floor.name = "Environment_Ground"
    floor.data.materials.append(floor_mat)

    if background_image:
        image = bpy.data.images.load(str(background_image), check_existing=True)
        aspect = max(0.5, min(2.5, image.size[0] / max(1, image.size[1])))
        backdrop_mat = bpy.data.materials.new("Uploaded_Scene_Backdrop")
        backdrop_mat.use_nodes = True
        nodes = backdrop_mat.node_tree.nodes
        nodes.clear()
        output = nodes.new("ShaderNodeOutputMaterial")
        emission = nodes.new("ShaderNodeEmission")
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
        emission.inputs["Strength"].default_value = 0.9
        backdrop_mat.node_tree.links.new(texture.outputs["Color"], emission.inputs["Color"])
        backdrop_mat.node_tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
        bpy.ops.mesh.primitive_plane_add(size=2, location=(0, 5.6, 4.2), rotation=(math.radians(90), 0, 0))
        backdrop = bpy.context.object
        backdrop.name = "Uploaded_3D_Scene_Backdrop"
        backdrop.scale = (8.0, 8.0 / aspect, 1.0)
        backdrop.data.materials.append(backdrop_mat)
    if interior and not background_image:
        cube("BackWall", (0, 4.2, 3.2), (18, 0.35, 6.4), wall_mat, 0.08)
        for x in (-5.2, 5.2):
            cube("WindowFrame", (x, 3.98, 3.3), (2.4, 0.10, 2.8), trim_mat, 0.04)
            cube("WindowGlass", (x, 3.90, 3.3), (2.18, 0.04, 2.56), glass, 0.02)
        for x in (-6.5, 6.5):
            cube("WallColumn", (x, 3.7, 2.0), (0.35, 0.45, 4.0), trim_mat, 0.05)
        if any(word in context for word in ("control", "office", "desk", "receiver")):
            desk = material("DeskWood", (0.19, 0.095, 0.045), 0.7)
            cube("ControlDesk", (0, 0.8, 0.88), (4.2, 1.25, 0.18), desk, 0.07)
            for x in (-1.85, 1.85):
                cube("DeskLeg", (x, 0.9, 0.43), (0.13, 0.18, 0.85), desk, 0.03)
            for x in (-1.0, 0.0, 1.0):
                monitor_mat = material("MonitorScreen", (0.035, 0.25, 0.31), 0.25, metallic=0.1)
                cube("Monitor", (x, 0.28, 1.35), (0.75, 0.08, 0.48), monitor_mat, 0.025)
    elif not interior and not background_image:
        if any(word in context for word in ("beach", "coast", "shore", "sea", "ocean", "lighthouse")):
            water_mat = material("Ocean", (0.015, 0.11, 0.16), 0.3, metallic=0.12)
            cube("OceanPlane", (0, 9, -0.07), (80, 28, 0.08), water_mat)
        if any(word in context for word in ("forest", "wood", "jungle", "tree")):
            bark = material("TreeBark", (0.16, 0.085, 0.045), 0.95)
            leaves = material("TreeLeaves", (0.055, 0.19, 0.12), 0.9)
            rng = random.Random(712)
            for x in (-8, -6, 6, 8):
                for y in (2, 5, 8):
                    h = rng.uniform(2.8, 5.2)
                    cylinder("TreeTrunk", (x, y, h * .38), .18, h * .76, bark)
                    ellipsoid("TreeCanopy", (x, y, h * .92), (1.25, 1.1, 1.7), leaves)
        else:
            buildings = material("DistantBuildings", (0.07, 0.09, 0.12) if night else (0.28, 0.31, 0.31), 0.9)
            for i, x in enumerate((-12, -8, 8, 12)):
                height = 3.5 + (i % 3) * 1.6
                cube("DistantBuilding", (x, 7.5, height / 2), (3.8, 2.0, height), buildings, 0.06)

    if "lighthouse" in context:
        tower_mat = material("Lighthouse_Stone", (0.62, 0.59, 0.48), 0.86)
        roof_mat = material("Lighthouse_Roof", (0.12, 0.17, 0.20), 0.55, metallic=0.15)
        cylinder("Lighthouse_Tower", (7.0, 6.0, 3.0), 0.72, 6.0, tower_mat, vertices=32)
        cylinder("Lighthouse_Lantern", (7.0, 6.0, 6.15), 0.86, 0.72, glass, vertices=32)
        cylinder("Lighthouse_Roof", (7.0, 6.0, 6.62), 0.92, 0.22, roof_mat, vertices=32)
        beacon_mat = bpy.data.materials.new("Lighthouse_Beacon")
        beacon_mat.use_nodes = True
        beacon_nodes = beacon_mat.node_tree.nodes
        beacon_nodes.clear()
        beacon_output = beacon_nodes.new("ShaderNodeOutputMaterial")
        beacon_emission = beacon_nodes.new("ShaderNodeEmission")
        beacon_emission.inputs["Color"].default_value = (1.0, 0.68, 0.28, 1.0)
        beacon_emission.inputs["Strength"].default_value = 3.0
        beacon_mat.node_tree.links.new(beacon_emission.outputs["Emission"], beacon_output.inputs["Surface"])
        cylinder("Lighthouse_Lamp", (7.0, 5.55, 6.15), 0.18, 0.38, beacon_mat, vertices=24)

    if "bus" in context or "coach" in context:
        bus_body = material("Bus_Paint", (0.62, 0.18, 0.055), 0.42, metallic=0.12)
        bus_glass = material("Bus_Windows", (0.025, 0.12, 0.18), 0.2, metallic=0.22)
        rubber = material("Bus_Tires", (0.025, 0.028, 0.032), 0.86)
        bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0, 0, 0))
        bus_root = bpy.context.object
        bus_root.name = "Animated_Bus_Root"
        bus_parts = [
            cube("Bus_Body", (0.0, 1.2, 1.55), (5.5, 1.75, 2.25), bus_body, 0.22),
            cube("Bus_Windows", (0.0, 0.285, 2.02), (4.75, 0.045, 0.82), bus_glass, 0.045),
        ]
        wheels = []
        for wheel_x in (-1.75, 1.75):
            bpy.ops.mesh.primitive_torus_add(
                major_radius=0.33, minor_radius=0.10,
                location=(wheel_x, 0.22, 0.38), rotation=(math.radians(90), 0, 0),
            )
            wheel = bpy.context.object
            wheel.name = "Bus_Wheel"
            wheel.data.materials.append(rubber)
            wheels.append(wheel)
        for part in bus_parts + wheels:
            part.parent = bus_root
            part.matrix_parent_inverse = bus_root.matrix_world.inverted()
        total = max(2, bpy.context.scene.frame_end)
        reverse = "right to left" in context or "moves left" in context
        bus_root.location.x = 4.5 if reverse else -4.5
        bus_root.keyframe_insert(data_path="location", frame=1)
        bus_root.location.x = -4.5 if reverse else 4.5
        bus_root.keyframe_insert(data_path="location", frame=total)
        for wheel in wheels:
            wheel.rotation_mode = "XYZ"
            wheel.rotation_euler.y = 0.0
            wheel.keyframe_insert(data_path="rotation_euler", frame=1)
            wheel.rotation_euler.y = math.tau * 2.0
            wheel.keyframe_insert(data_path="rotation_euler", frame=total)

    if rain:
        rain_mat = material("RainAtmosphere", (0.24, 0.34, 0.44), 0.22, metallic=0.12)
        # Lightweight animated rain streaks; this is a stylised particle treatment,
        # not a physically simulated fluid or volumetric weather system.
        rng = random.Random(417)
        total = max(2, bpy.context.scene.frame_end)
        for _ in range(120):
            x, y, z = rng.uniform(-10, 10), rng.uniform(-2, 8), rng.uniform(1, 8)
            streak = cylinder("RainStreak", (x, y, z), 0.006, 0.16, rain_mat, vertices=6)
            streak.rotation_euler.x = 0.18
            streak.keyframe_insert(data_path="location", frame=1)
            streak.location.z -= 1.8
            streak.keyframe_insert(data_path="location", frame=total)
    return {"night": night, "interior": interior, "rain": rain}


def look_at(obj, point):
    direction = Vector(point) - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def setup_camera(shot, orientation, duration, fps, actor_count):
    direction = str(shot.get("visual_direction") or shot.get("prompt") or "").lower()
    close = shot.get("shot_type") == "dialogue_closeup" or "close-up" in direction or "closeup" in direction
    establishing = shot.get("shot_type") == "establishing" or "wide shot" in direction or "establishing" in direction
    if orientation == "portrait":
        resolution = (720, 1280)
    else:
        resolution = (1280, 720)
    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0, 0, 2.0 if not close else 2.85))
    target = bpy.context.object
    target.name = "CameraFocus"
    camera_x = 1.1 if "over shoulder" in direction or "over-the-shoulder" in direction else 0.0
    camera_y = -11 if establishing else (-6.2 if close else -8.5)
    camera_z = 1.45 if "low angle" in direction else (5.6 if "high angle" in direction else (3.2 if close else 3.0))
    if "extreme close" in direction:
        camera_y, lens = -5.0, 95
    elif establishing:
        lens = 38
    else:
        lens = 78 if close else 58
    bpy.ops.object.camera_add(location=(camera_x, camera_y, camera_z))
    camera = bpy.context.object
    camera.name = "CinematicCamera"
    camera.data.lens = lens
    camera.data.sensor_width = 36
    camera.data.dof.use_dof = True
    camera.data.dof.focus_object = target
    camera.data.dof.aperture_fstop = 4.0 if close else 5.6
    look_at(camera, target.location)
    scene = bpy.context.scene
    scene.camera = camera
    total = max(2, int(duration * fps))
    start = camera.location.copy()
    end = start.copy()
    end.y += 0.8 if close else 0.45
    end.x += 0.10
    if "dolly out" in direction or "pull back" in direction:
        end.y -= 1.2
    if "tracking left" in direction or "track left" in direction:
        end.x -= 1.2
    if "tracking right" in direction or "track right" in direction:
        end.x += 1.2
    if "crane up" in direction:
        end.z += 1.5
    if "crane down" in direction:
        end.z -= 1.0
    camera.location = start
    camera.keyframe_insert(data_path="location", frame=1)
    camera.location = end
    camera.keyframe_insert(data_path="location", frame=total)
    target.keyframe_insert(data_path="location", frame=1)
    target.location.x = -0.5 if "pan left" in direction else (0.5 if "pan right" in direction else 0.05)
    target.keyframe_insert(data_path="location", frame=total)
    for anim_obj in (camera, target):
        if anim_obj.animation_data and anim_obj.animation_data.action:
            for curve in anim_obj.animation_data.action.fcurves:
                for point in curve.keyframe_points:
                    point.interpolation = "BEZIER"
    return resolution


def setup_lighting(night):
    def area(name, location, energy, color, size, target=(0, 0, 1.8)):
        bpy.ops.object.light_add(type="AREA", location=location)
        light = bpy.context.object
        light.name = name
        light.data.energy = energy
        light.data.color = color
        light.data.shape = "DISK"
        light.data.size = size
        look_at(light, target)
        return light

    area("Warm_Key", (-4.5, -4.0, 7.0), 950 if not night else 600, (1.0, 0.76, 0.56), 5.0)
    area("Cool_Fill", (4.0, -2.0, 4.2), 650, (0.48, 0.68, 1.0), 4.0)
    area("Rim_Light", (1.0, 3.0, 5.5), 1100, (1.0, 0.48, 0.23), 3.0)
    scene = bpy.context.scene
    world = bpy.data.worlds.new("StudioVoice_World") if not bpy.data.worlds else bpy.data.worlds[0]
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.018, 0.025, 0.045, 1) if night else (0.25, 0.31, 0.37, 1)
    bg.inputs["Strength"].default_value = 0.35 if night else 0.65


def render(config):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    duration = int(config["duration_seconds"])
    fps = 24
    total_frames = duration * fps
    scene.render.fps = fps
    scene.frame_start = 1
    scene.frame_end = total_frames
    scene.render.resolution_percentage = 100
    scene.render.image_settings.color_mode = "RGB"
    scene.render.film_transparent = False

    available_engines = {item.identifier for item in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
    if "BLENDER_EEVEE_NEXT" in available_engines:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
    elif "BLENDER_EEVEE" in available_engines:
        scene.render.engine = "BLENDER_EEVEE"
    else:
        raise RuntimeError("This Blender build does not include the EEVEE renderer.")
    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = int(config.get("samples", 24))

    shot = config["shot"]
    metadata = add_environment(config["scene"], config.get("background_image"))
    actor_names = config.get("actor_names") or []
    profiles = config.get("character_profiles") or {}
    if not actor_names and shot.get("speaker"):
        actor_names = [shot["speaker"]]
    if not actor_names:
        actor_names = ["Screenplay Character"]
    if shot.get("shot_type") == "dialogue_closeup" and shot.get("speaker"):
        actor_names = [shot["speaker"]]
    actor_names = actor_names[:4]
    actors = []
    for index, actor_name in enumerate(actor_names):
        x = (index - (len(actor_names) - 1) / 2) * 1.6
        profile = profiles.get(str(actor_name).strip().upper(), {"name": actor_name})
        actor = build_character(str(actor_name), profile, x)
        animate_character(actor, shot, duration, fps, phase=index * 0.7)
        actors.append(actor)

    resolution = setup_camera(shot, config["orientation"], duration, fps, len(actors))
    setup_lighting(metadata["night"])
    scene.render.resolution_x, scene.render.resolution_y = resolution
    scene.view_settings.view_transform = "AgX" if "AgX" in scene.view_settings.bl_rna.properties["view_transform"].enum_items.keys() else scene.view_settings.view_transform
    if "look" in scene.view_settings.bl_rna.properties.keys():
        try:
            scene.view_settings.look = "AgX - Medium High Contrast"
        except Exception:
            pass
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "HIGH"
    scene.render.ffmpeg.ffmpeg_preset = "GOOD"
    scene.render.ffmpeg.audio_codec = "NONE"
    scene.render.filepath = str(Path(config["destination"]).with_suffix(""))
    scene.render.use_file_extension = True
    scene.render.resolution_percentage = int(config.get("resolution_percentage", 100))
    scene.render.threads_mode = "FIXED"
    scene.render.threads = max(1, min(16, int(config.get("threads", 4))))
    scene.frame_set(1)
    bpy.ops.render.render(animation=True)
    output = Path(config["destination"])
    if not output.is_file() or output.stat().st_size < 1024:
        # Blender can append a container extension if the configured suffix was omitted.
        alternatives = [Path(str(output) + ".mp4"), output.with_suffix(".mkv")]
        found = next((candidate for candidate in alternatives if candidate.is_file()), None)
        if found:
            found.replace(output)
    if not output.is_file() or output.stat().st_size < 1024:
        raise RuntimeError("Blender did not produce a valid MP4 shot.")
    return output


def main():
    args = args_after_separator()
    with open(args.config, "r", encoding="utf-8") as handle:
        config = json.load(handle)
    result = render(config)
    print(json.dumps({"status": "completed", "output": str(result), "bytes": result.stat().st_size}))


if __name__ == "__main__":
    main()
