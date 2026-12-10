"""Runaway Cart — Blender port (build.py).

Rebuilds the FULL cart scene from scratch so any chunk/frame can render on any
machine (tahseen pattern): MPFB cast + 3 detailed sets + HDRI + shot cameras.

Run: blender_xvfb.sh -b -P build.py -- --out <blend> [--no-hdri] [--hdri-id mall_parking_lot]
Render stills: blender_xvfb.sh -b <blend> -P render_stills.py -- --shot S03 --out <png>
Actions: render_chunk.py-style drivers call build(profile, fps) then render frames.

Coordinate mapping (Three.js -> Blender):
  three (x, y, z)  ->  blender (x, -z, y)     [Z-up]
  three rotation.y (yaw) -> blender rotation.z (same value)
  lot slope: gy3(z) = 0.07*z  ->  blender ground height at y is -0.07*y
  objects standing on the lot tilt rotation.x = -0.07 (same value as three.js)

Sets are separated like tahseen: LOT at origin, COURT at y=+5000, XRAY at y=-5000,
so the courtroom box never sits in the middle of the lot and cameras only ever
see their own set.

Assets: MPFB CC0 humans (installed) + Poly Haven CC0 HDRI (downloaded at build
time into assets/polyhaven/, with a procedural-sky fallback if the download
fails) + PIL-generated sign textures committed in assets/tex/. No paid assets.
"""
import bpy
import json
import math
import os
import sys
import time
import urllib.request

from mathutils import Vector

t0 = time.time()
HERE = os.path.dirname(os.path.abspath(__file__))
TEX = os.path.join(HERE, "assets", "tex")
PH_CACHE = os.path.join(HERE, "assets", "polyhaven")
for _p in (os.path.join(HERE, "..", "..", "scripts"),
           os.path.join(HERE, "scripts")):
    if os.path.exists(os.path.join(_p, "doc_pose.py")):
        sys.path.insert(0, os.path.abspath(_p))
        break
import doc_pose as D  # noqa: E402

SLOPE = 0.07
COURT_OFF = Vector((0, 5000, 0))
XRAY_OFF = Vector((0, -5000, 0))
FPS = 30


def log(*a):
    print("[PORT]", *a, flush=True)


# ------------------------------------------------------------------ mapping
def P3(x, y, z):
    """Three.js (x,y,z) -> Blender Vector."""
    return Vector((x, -z, y))


def gy3(z):
    """Three.js ground height at depth z."""
    return SLOPE * z


def gy_b(y):
    """Blender ground height at depth y (y == -z_three)."""
    return -SLOPE * y


def look_at(obj, target, up=Vector((0, 0, 1))):
    """Point obj's -Z at target (Blender camera convention)."""
    d = (Vector(target) - obj.location).normalized()
    obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


# ------------------------------------------------------------------ materials
def mat_principled(name, color, rough=0.8, metal=0.0, emissive=None, emissive_strength=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emissive is not None:
        b.inputs["Emission Color"].default_value = (*emissive, 1)
        b.inputs["Emission Strength"].default_value = emissive_strength
    return m


def mat_noise(name, color, scale=6.0, detail=2.0, rough=0.9, color2=None):
    """Procedural speckle: base color varied by a Noise texture."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = rough
    tc = nt.nodes.new("ShaderNodeTexCoord")
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = scale
    n.inputs["Detail"].default_value = detail
    nt.links.new(tc.outputs["Generated"], n.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    c2 = color2 or tuple(min(1.0, c * 0.82) for c in color)
    ramp.color_ramp.elements[0].color = (*c2, 1)
    ramp.color_ramp.elements[1].color = (*color, 1)
    nt.links.new(n.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])
    return m


def mat_brick(name, color=(0.55, 0.32, 0.24), scale=4.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = 0.85
    tc = nt.nodes.new("ShaderNodeTexCoord")
    br = nt.nodes.new("ShaderNodeTexBrick")
    br.inputs["Scale"].default_value = scale
    br.inputs["Mortar Size"].default_value = 0.02
    br.inputs["Mortar Smooth"].default_value = 0.0
    br.inputs["Color1"].default_value = (*color, 1)
    br.inputs["Color2"].default_value = (0.48, 0.28, 0.21, 1)
    br.inputs["Mortar"].default_value = (0.78, 0.74, 0.70, 1)
    nt.links.new(tc.outputs["Generated"], br.inputs["Vector"])
    nt.links.new(br.outputs["Color"], b.inputs["Base Color"])
    return m


def mat_wood_floor(name, color=(0.62, 0.47, 0.30)):
    """Plank floor: stretched brick texture reads as boards."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = 0.65
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (6.0, 1.2, 1.0)
    nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
    br = nt.nodes.new("ShaderNodeTexBrick")
    br.offset = 0.5
    br.inputs["Scale"].default_value = 3.0
    br.inputs["Mortar Size"].default_value = 0.0
    br.inputs["Mortar Smooth"].default_value = 0.0
    br.inputs["Color1"].default_value = (*color, 1)
    br.inputs["Color2"].default_value = (0.55, 0.40, 0.25, 1)
    br.inputs["Mortar"].default_value = (0.35, 0.25, 0.16, 1)
    nt.links.new(mp.outputs["Vector"], br.inputs["Vector"])
    nt.links.new(br.outputs["Color"], b.inputs["Base Color"])
    return m


def mat_image(name, path, rough=0.6, emissive_strength=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = rough
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(path)
    nt.links.new(tex.outputs["Color"], b.inputs["Base Color"])
    if emissive_strength > 0:
        nt.links.new(tex.outputs["Color"], b.inputs["Emission Color"])
        b.inputs["Emission Strength"].default_value = emissive_strength
    return m


# ------------------------------------------------------------------ mesh helpers
def box(name, loc, dims, mat, rot=(0, 0, 0), bevel=None, coll=None):
    bpy.ops.mesh.primitive_cube_add(location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.dimensions = dims
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        mod = o.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 2
    if mat:
        o.data.materials.append(mat)
    if coll is not None:
        coll.objects.link(o)
        bpy.context.scene.collection.objects.unlink(o)
    return o


def cyl(name, loc, radius, depth, mat, rot=(0, 0, 0), verts=16, bevel=None):
    bpy.ops.mesh.primitive_cylinder_add(location=loc, rotation=rot, vertices=verts,
                                        radius=radius, depth=depth)
    o = bpy.context.active_object
    o.name = name
    if bevel:
        mod = o.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 2
    if mat:
        o.data.materials.append(mat)
    return o


def plane(name, loc, dims, mat, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_plane_add(location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.dimensions = (dims[0], dims[1], 0) if len(dims) == 2 else dims
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if mat:
        o.data.materials.append(mat)
    return o


def sphere(name, loc, radius, mat, scale=(1, 1, 1), segments=16):
    bpy.ops.mesh.primitive_uv_sphere_add(location=loc, radius=radius, segments=segments)
    o = bpy.context.active_object
    o.name = name
    o.scale = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if mat:
        o.data.materials.append(mat)
    return o


def _box_face_uv(o, dims, axis="y"):
    """Give a box full 0-1 UVs on the faces perpendicular to `axis`.
    Blender's default cube UV is a packed atlas (each face samples a thin slice
    of the texture), so without this an image texture renders as a stripe."""
    uv_layer = o.data.uv_layers.active
    if uv_layer is None:
        return
    uv_data = uv_layer.data
    ai = {"x": 0, "y": 1, "z": 2}[axis]
    hi = 0 if ai != 0 else 1  # horizontal in-plane axis (X for Y-faces)
    for p in o.data.polygons:
        if abs(p.normal[ai]) < 0.9:
            continue
        flip = p.normal[ai] > 0  # +axis faces read mirrored from outside
        for li in p.loop_indices:
            v = o.data.vertices[o.data.loops[li].vertex_index].co
            u = (v[hi] / dims[hi]) + 0.5
            if flip:
                u = 1.0 - u
            uv_data[li].uv = (u, (v[2] / dims[2]) + 0.5)


def sign_box(name, loc, dims, tex_path, edge_mat, rot=(0, 0, 0), emissive=0.12):
    """Box sign: image material on BOTH +/-Y faces (orientation-proof), edge mat elsewhere.
    NOTE: a fresh cube's polygons all use slot 0, so the face material must be assigned
    by polygon normal or the sign renders blank edge-colour; and its UV is a packed
    atlas, so the face UVs must be reset to full 0-1 or the texture shows as a stripe."""
    face = mat_image(name + "_face", tex_path, rough=0.5, emissive_strength=emissive)
    o = box(name, loc, dims, None, rot=rot)
    for _ in range(6):
        o.data.materials.append(edge_mat)
    o.data.materials[2] = face
    o.data.materials[3] = face
    rot_m = o.rotation_euler.to_matrix()
    for p in o.data.polygons:
        wn = rot_m @ p.normal
        if abs(wn.y) > 0.9:
            p.material_index = 2
    _box_face_uv(o, dims, axis="y")
    return o


def area_light(name, loc, target, size, energy, color=(1, 1, 1)):
    l = bpy.data.lights.new(name, "AREA")
    l.shape = "DISK"
    l.size = size
    l.energy = energy
    l.color = color
    o = bpy.data.objects.new(name, l)
    bpy.context.scene.collection.objects.link(o)
    o.location = loc
    look_at(o, target)
    return o


def point_light(name, loc, energy, color=(1, 1, 1), radius=0.5):
    l = bpy.data.lights.new(name, "POINT")
    l.energy = energy
    l.color = color
    l.shadow_soft_size = radius
    o = bpy.data.objects.new(name, l)
    bpy.context.scene.collection.objects.link(o)
    o.location = loc
    return o


# ------------------------------------------------------------------ HDRI
def setup_hdri(scene, hdri_id="mall_parking_lot", res="1k", strength=0.5, use_hdri=True):
    """Poly Haven CC0 HDRI, downloaded once into assets/polyhaven/ (tahseen polyhaven.py
    pattern). Falls back to a procedural sky so the build never hard-fails offline.
    CREDIT: polyhaven mall_parking_lot https://polyhaven.com/a/mall_parking_lot CC0"""
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    scene.world = world
    nt = world.node_tree
    bg = nt.nodes["Background"]
    bg.inputs["Strength"].default_value = strength
    if not use_hdri:
        log("HDRI disabled, procedural sky")
        return world
    url = None
    try:
        files = json.loads(urllib.request.urlopen(
            urllib.request.Request(f"https://api.polyhaven.com/files/{hdri_id}",
                                   headers={"User-Agent": "zack-blender-port/1.0"}),
            timeout=60).read())
        url = files["hdri"][res]["hdr"]["url"]
    except Exception as e:
        log("HDRI catalogue lookup failed:", e)
    path = None
    if url:
        try:
            os.makedirs(PH_CACHE, exist_ok=True)
            path = os.path.join(PH_CACHE, os.path.basename(url))
            if not os.path.exists(path):
                tmp = path + ".part"
                req = urllib.request.Request(url, headers={"User-Agent": "zack-blender-port/1.0"})
                with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
                    f.write(r.read())
                os.replace(tmp, path)
            log("HDRI cached:", path, os.path.getsize(path), "bytes")
        except Exception as e:
            log("HDRI download failed:", e)
            path = None
    if path and os.path.exists(path):
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(path)
        nt.links.new(env.outputs["Color"], bg.inputs["Color"])
        log("CREDIT polyhaven", hdri_id, f"https://polyhaven.com/a/{hdri_id} CC0")
    else:
        sky = nt.nodes.new("ShaderNodeTexSky")
        sky.sky_type = "HOSEK_WILKIE"
        sky.sun_elevation = math.radians(45)
        nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
        log("HDRI unavailable, procedural sky fallback")
    return world


def setup_sun(scene, energy=3.0):
    sun = bpy.data.lights.new("Sun", "SUN")
    sun.energy = energy
    sun.color = (1.0, 0.92, 0.80)
    sun.angle = 2.0
    o = bpy.data.objects.new("Sun", sun)
    scene.collection.objects.link(o)
    o.rotation_euler = (math.radians(50), 0, math.radians(30))
    return o


# ------------------------------------------------------------------ props: car + cart
def make_car(name, color):
    """Detailed parked car (port of makeCar, detail=True): body, sloping hood/trunk,
    glass cabin + chrome trim, bumpers, grille + slats, lights, plates, door lines,
    handles, mirrors, wheels with wells + hubcaps. Local axes: +Y = forward (hood)."""
    g = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(g)
    paint = mat_principled(name + "_paint", color, rough=0.32, metal=0.55)
    paint_d = mat_principled(name + "_paintD", tuple(c * 0.82 for c in color), rough=0.35, metal=0.55)
    glass = mat_principled(name + "_glass", (0.16, 0.25, 0.33), rough=0.14, metal=0.3,
                           emissive=(0.09, 0.16, 0.23), emissive_strength=0.5)
    chrome = mat_principled(name + "_chrome", (0.85, 0.87, 0.89), rough=0.18, metal=0.95)
    tyre = mat_principled(name + "_tyre", (0.09, 0.09, 0.09), rough=0.92)
    hub = mat_principled(name + "_hub", (0.78, 0.80, 0.82), rough=0.25, metal=0.9)
    dark = mat_principled(name + "_dark", (0.05, 0.05, 0.06), rough=0.85)
    hl = mat_principled(name + "_hl", (0.91, 0.89, 0.85), rough=0.2,
                        emissive=(1.0, 0.91, 0.66), emissive_strength=0.05)
    tl = mat_principled(name + "_tl", (0.63, 0.06, 0.09), rough=0.3,
                        emissive=(0.78, 0.08, 0.11), emissive_strength=0.45)
    plate_m = mat_principled(name + "_plate", (0.95, 0.95, 0.95), rough=0.4)

    def b(mat, loc, rot=(0, 0, 0), dims=(1, 1, 1)):
        bpy.ops.mesh.primitive_cube_add(location=loc, rotation=rot)
        o = bpy.context.active_object
        o.dimensions = dims
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        o.data.materials.append(mat)
        o.parent = g
        return o

    b(paint, (0, 0, 0.52), dims=(1.8, 4.1, 0.5))            # lower body
    b(paint_d, (0, 0, 0.30), dims=(1.74, 4.06, 0.10))       # skirt shadow line
    b(paint, (0, 1.62, 0.82), rot=(-0.07, 0, 0), dims=(1.7, 0.95, 0.14))   # hood
    b(paint, (0, -1.72, 0.80), rot=(0.06, 0, 0), dims=(1.7, 0.70, 0.12))   # trunk
    b(glass, (0, -0.2, 1.02), dims=(1.56, 2.0, 0.46))       # glass cabin
    b(paint, (0, -0.2, 1.27), dims=(1.6, 1.95, 0.06))       # roof
    # chrome window trim + B-pillar + beltline
    b(chrome, (0, 0.82, 1.24), dims=(1.6, 0.03, 0.03))
    b(chrome, (0, 0.82, 0.80), dims=(1.6, 0.03, 0.03))
    b(chrome, (0, -1.22, 1.24), dims=(1.6, 0.03, 0.03))
    b(chrome, (0, -1.22, 0.80), dims=(1.6, 0.03, 0.03))
    b(chrome, (0.79, -0.2, 1.02), dims=(0.03, 2.06, 0.03))
    b(chrome, (-0.79, -0.2, 1.02), dims=(0.03, 2.06, 0.03))
    b(chrome, (0, -0.2, 1.02), dims=(0.03, 0.03, 0.46))
    # bumpers, grille + slats, headlights, taillights, plates
    b(chrome, (0, 2.06, 0.30), dims=(1.84, 0.20, 0.13))
    b(chrome, (0, -2.06, 0.30), dims=(1.84, 0.20, 0.13))
    b(dark, (0, 2.07, 0.55), dims=(0.85, 0.05, 0.15))       # grille
    for i in range(3):
        b(chrome, (0, 2.09, 0.51 + i * 0.04), dims=(0.80, 0.02, 0.02))
    b(hl, (0.58, 2.06, 0.62), dims=(0.36, 0.06, 0.13))
    b(hl, (-0.58, 2.06, 0.62), dims=(0.36, 0.06, 0.13))
    b(tl, (0.60, -2.06, 0.62), dims=(0.32, 0.06, 0.11))
    b(tl, (-0.60, -2.06, 0.62), dims=(0.32, 0.06, 0.11))
    b(plate_m, (0, 2.08, 0.42), dims=(0.42, 0.02, 0.13))
    b(plate_m, (0, -2.08, 0.42), dims=(0.42, 0.02, 0.13))
    # door lines, handles, mirrors
    for sx in (-1, 1):
        b(dark, (sx * 0.905, 0.35, 0.55), dims=(0.012, 0.02, 0.42))
        b(dark, (sx * 0.905, -0.75, 0.55), dims=(0.012, 0.02, 0.42))
        b(chrome, (sx * 0.91, 0.35, 0.72), dims=(0.02, 0.22, 0.04))
        b(chrome, (sx * 0.91, -0.75, 0.72), dims=(0.02, 0.22, 0.04))
        b(dark, (sx * 0.95, 0.62, 0.98), dims=(0.10, 0.05, 0.05))
        b(paint, (sx * 0.98, 0.62, 1.04), dims=(0.16, 0.07, 0.11))
    # wheels: dark well + tyre + hubcap
    for sx in (-1, 1):
        for sz in (-1, 1):
            bpy.ops.mesh.primitive_cylinder_add(location=(sx * 0.82, sz * 1.35, 0.33),
                                                rotation=(0, math.pi / 2, 0), vertices=20,
                                                radius=0.37, depth=0.10)
            w = bpy.context.active_object
            w.data.materials.append(dark)
            w.parent = g
            bpy.ops.mesh.primitive_cylinder_add(location=(sx * 0.86, sz * 1.35, 0.33),
                                                rotation=(0, math.pi / 2, 0), vertices=24,
                                                radius=0.33, depth=0.24)
            w = bpy.context.active_object
            w.data.materials.append(tyre)
            w.parent = g
            bpy.ops.mesh.primitive_cylinder_add(location=(sx * 0.86, sz * 1.35, 0.33),
                                                rotation=(0, math.pi / 2, 0), vertices=20,
                                                radius=0.19, depth=0.26)
            w = bpy.context.active_object
            w.data.materials.append(hub)
            w.parent = g
    return g


def make_cart(name, detail=True):
    """Wire-mesh shopping cart (port of makeCart, detail=True): basket rails,
    vertical wires, red grip, 4 wheels, groceries inside. Local axes: +Y = push
    direction (handle at +Y), origin at ground under the basket centre."""
    g = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(g)
    metal = mat_principled(name + "_metal", (0.78, 0.80, 0.82), rough=0.35, metal=0.85)
    dark = mat_principled(name + "_dark", (0.16, 0.18, 0.20), rough=0.6, metal=0.4)
    red = mat_principled(name + "_red", (0.78, 0.08, 0.11), rough=0.4)

    def b(mat, loc, dims=(1, 1, 1), rot=(0, 0, 0)):
        bpy.ops.mesh.primitive_cube_add(location=loc, rotation=rot)
        o = bpy.context.active_object
        o.dimensions = dims
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        o.data.materials.append(mat)
        o.parent = g
        return o

    # top + mid rails (basket rim): x width 0.62, y depth 0.95
    for w, d, y in ((0.62, 0.95, 0.98), (0.50, 0.80, 0.62)):
        b(metal, (0, d / 2, y), dims=(w, 0.025, 0.025))
        b(metal, (0, -d / 2, y), dims=(w, 0.025, 0.025))
        b(metal, (w / 2, 0, y), dims=(0.025, d, 0.025))
        b(metal, (-w / 2, 0, y), dims=(0.025, d, 0.025))
    # corner posts (slanted)
    for sx in (-1, 1):
        for sz in (-1, 1):
            b(metal, (sx * 0.28, sz * 0.44, 0.80), dims=(0.022, 0.022, 0.38),
              rot=(sz * 0.18, -sx * 0.14, 0))
    # mid horizontal wires
    for y in (0.72, 0.85):
        for sz in (-1, 1):
            b(metal, (0, sz * 0.46, y), dims=(0.58, 0.018, 0.018))
        for sx in (-1, 1):
            b(metal, (sx * 0.30, 0, y), dims=(0.018, 0.90, 0.018))
    # wire-grid basket floor
    for i in range(5):
        b(metal, (0, -0.36 + i * 0.18, 0.62), dims=(0.50, 0.02, 0.015))
    for i in range(3):
        b(metal, (-0.16 + i * 0.16, 0, 0.62), dims=(0.02, 0.80, 0.015))
    # hero vertical wires
    if detail:
        for sx in (-1, 1):
            for z in (-0.22, 0, 0.22):
                b(metal, (sx * 0.30, z, 0.80), dims=(0.012, 0.012, 0.36))
    # red grip + handle arms
    bpy.ops.mesh.primitive_cylinder_add(location=(0, 0.52, 1.00), rotation=(0, math.pi / 2, 0),
                                        vertices=12, radius=0.028, depth=0.60)
    grip = bpy.context.active_object
    grip.data.materials.append(red)
    grip.parent = g
    b(metal, (0.29, 0.50, 0.99), dims=(0.02, 0.10, 0.02))
    b(metal, (-0.29, 0.50, 0.99), dims=(0.02, 0.10, 0.02))
    # legs + wheels
    for sx in (-1, 1):
        for sz in (-1, 1):
            b(metal, (sx * 0.24, sz * 0.36, 0.35), dims=(0.025, 0.025, 0.55))
            bpy.ops.mesh.primitive_cylinder_add(location=(sx * 0.24, sz * 0.36, 0.09),
                                                rotation=(0, math.pi / 2, 0), vertices=18,
                                                radius=0.09, depth=0.05)
            w = bpy.context.active_object
            w.data.materials.append(dark)
            w.parent = g
    # groceries inside the basket
    groc_cols = [(0.95, 0.91, 0.85), (0.91, 0.53, 0.18), (0.48, 0.68, 0.35)]
    for (c, x, y, z) in zip(groc_cols, (-0.12, 0.08, 0.14), (0, -0.15, 0.18), (0.73, 0.75, 0.72)):
        b(mat_principled(name + "_groc", c, rough=0.7), (x, y, z), dims=(0.16, 0.14, 0.20))
    return g


# ------------------------------------------------------------------ LOT set
def build_lot(scene):
    """Parking lot + FRESH MART facade + interior behind the glass doors.
    All Three.js coordinates mapped: (x, y, z) -> (x, -z, y); lot tilt rot.x=-0.07."""
    log("building LOT...")
    # --- materials ---
    asphalt = mat_noise("Asphalt", (0.23, 0.23, 0.24), scale=14.0, detail=3.0, rough=0.95)
    sidewalk_m = mat_noise("Sidewalk", (0.72, 0.72, 0.71), scale=8.0, rough=0.9)
    kerb_m = mat_principled("Kerb", (0.54, 0.53, 0.50), rough=0.9)
    grass_m = mat_noise("Grass", (0.25, 0.42, 0.16), scale=10.0, rough=0.95,
                        color2=(0.20, 0.34, 0.13))
    panel_m = mat_noise("FacadePanel", (0.82, 0.82, 0.80), scale=5.0, rough=0.85)
    brick_m = mat_brick("FacadeBrick", (0.55, 0.32, 0.24), scale=4.0)
    frame_m = mat_principled("DarkFrame", (0.18, 0.20, 0.22), rough=0.4, metal=0.6)
    glass_m = mat_principled("StoreGlass", (0.16, 0.26, 0.36), rough=0.10, metal=0.25,
                             emissive=(0.10, 0.16, 0.22), emissive_strength=0.25)
    door_glass_m = mat_principled("DoorGlass", (0.45, 0.62, 0.75), rough=0.06, metal=0.15)
    door_glass_m.blend_method = "BLEND"
    door_glass_m.surface_render_method = "DITHERED" if hasattr(door_glass_m, "surface_render_method") else None
    try:
        door_glass_m.node_tree.nodes["Principled BSDF"].inputs["Alpha"].default_value = 0.35
    except Exception:
        pass
    chrome_m = mat_principled("Chrome", (0.85, 0.87, 0.89), rough=0.18, metal=0.95)
    rail_m = mat_principled("Rail", (0.60, 0.63, 0.66), rough=0.4, metal=0.7)
    trunk_m = mat_principled("Trunk", (0.35, 0.27, 0.19), rough=0.9)
    leaf_m = mat_principled("Leaf", (0.25, 0.44, 0.19), rough=0.85)
    leaf2_m = mat_principled("Leaf2", (0.30, 0.50, 0.22), rough=0.85)
    hedge_m = mat_principled("Hedge", (0.21, 0.41, 0.16), rough=0.9)
    bin_m = mat_principled("Bin", (0.18, 0.29, 0.20), rough=0.6, metal=0.3)
    bol_m = mat_principled("Bollard", (0.23, 0.25, 0.28), rough=0.5, metal=0.5)
    bol_y = mat_principled("BollardTop", (0.91, 0.71, 0.18), rough=0.5)
    white_m = mat_principled("WhitePaint", (0.95, 0.95, 0.95), rough=0.9)
    sign_edge = mat_principled("SignEdge", (0.04, 0.29, 0.21), rough=0.6)
    awning_m = mat_image("Awning", os.path.join(TEX, "awning.png"), rough=0.8)
    tower_m = mat_image("Tower", os.path.join(TEX, "tower.png"), rough=0.9)
    lamp_head_m = mat_principled("LampHead", (0.91, 0.91, 0.91), rough=0.4,
                                 emissive=(1.0, 0.95, 0.78), emissive_strength=1.0)
    T = -SLOPE  # lot tilt

    # --- far ground + background towers (horizon never void) ---
    box("FarGround", (0, 100, -7.05), (500, 200, 0.3),
        mat_principled("FarGround", (0.20, 0.20, 0.23), rough=1.0), rot=(T, 0, 0))
    for (x, z, w, d, h) in ((-24, 24, 16, 14, 12), (-12, 28, 12, 12, 9),
                            (14, 26, 18, 14, 14), (26, 24, 12, 12, 10), (34, 28, 16, 14, 11)):
        tw = box(f"Tower_{x}_{z}", (x, -z, 0.07 * z - 0.05 + h / 2), (w, d, h), tower_m, rot=(T, 0, 0))
        _box_face_uv(tw, (w, d, h), axis="x")
        _box_face_uv(tw, (w, d, h), axis="y")
    # --- lot slab, sidewalk, kerbs, parking lines ---
    box("LotSlab", (0, 0, -0.15), (46, 64, 0.3), asphalt, rot=(T, 0, 0))
    box("Sidewalk", (0, 17, gy3(-17) + 0.06), (46, 3.2, 0.12), sidewalk_m, rot=(T, 0, 0))
    box("Kerb", (0, 15.3, gy3(-15.3) + 0.07), (46, 0.25, 0.14), kerb_m, rot=(T, 0, 0))
    for i in range(7):
        z = 14 - i * 4.4
        box(f"ParkLine_{i}", (8.6, -z, gy3(z) + 0.012), (0.12, 4.6, 0.012), white_m, rot=(T, 0, 0))
    # --- store facade ---
    y0 = gy3(-20)  # -1.4
    for sx in (-1, 1):
        box(f"FacadeWall_{sx}", (sx * 11.6, 20, y0 + 4.5), (16.8, 2, 9), panel_m, rot=(T, 0, 0))
        box(f"FacadeBrick_{sx}", (sx * 11.6, 20, y0 + 0.7), (16.8, 2.1, 1.4), brick_m, rot=(T, 0, 0))
    box("FacadeLintel", (0, 20, y0 + 6.7), (6.4, 2, 4.6), panel_m, rot=(T, 0, 0))
    # storefront windows x4: frame + glass + mullions
    for wx in (-15, -9, 9, 15):
        box(f"WinFrame_{wx}", (wx, 18.98, y0 + 2.95), (4.5, 0.16, 3.1), frame_m, rot=(T, 0, 0))
        plane(f"WinGlass_{wx}", (wx, 18.88, y0 + 2.95), (4.2, 2.8), glass_m, rot=(math.pi / 2, 0, 0))
        box(f"WinMullV_{wx}", (wx, 18.86, y0 + 2.95), (0.07, 0.05, 2.8), frame_m, rot=(T, 0, 0))
        box(f"WinMullH_{wx}", (wx, 18.86, y0 + 2.95), (4.2, 0.05, 0.07), frame_m, rot=(T, 0, 0))
    # recessed entrance: side walls, floor, glass doors + panels, handles, header
    for sx in (-1, 1):
        box(f"EntrSide_{sx}", (sx * 3.2, 19.5, y0 + 2.2), (0.3, 1.0, 4.4), panel_m, rot=(T, 0, 0))
    box("EntrFloor", (0, 19.5, y0 + 0.07), (6.4, 1.0, 0.1), sidewalk_m, rot=(T, 0, 0))
    for sx in (-1, 1):
        plane(f"DoorGlass_{sx}", (sx * 1.1, 19.9, y0 + 2.17), (2.1, 4.1), door_glass_m, rot=(math.pi / 2, 0, 0))
        box(f"DoorFrame_{sx}", (sx * 2.2, 19.88, y0 + 2.17), (0.06, 0.06, 4.1), frame_m, rot=(T, 0, 0))
        plane(f"DoorSide_{sx}", (sx * 2.7, 19.9, y0 + 2.17), (1.0, 4.1), door_glass_m, rot=(math.pi / 2, 0, 0))
        cyl(f"DoorHandle_{sx}", (sx * 0.18, 19.86, y0 + 2.1), 0.025, 1.1, chrome_m)
        box(f"Push_{sx}", (sx * 0.62, 19.85, y0 + 1.55), (0.4, 0.02, 0.2),
            mat_image(f"Push_{sx}", os.path.join(TEX, "push.png"), rough=0.6), rot=(T, 0, 0))
    box("DoorSeam", (0, 19.88, y0 + 2.17), (0.08, 0.08, 4.1), frame_m, rot=(T, 0, 0))
    box("EntrHeader", (0, 19.1, y0 + 4.7), (6.4, 0.3, 0.6), panel_m, rot=(T, 0, 0))
    # awning: striped slope + valance + arms
    plane("Awning", (0, 18.35, y0 + 5.05), (7.6, 1.7), awning_m, rot=(math.pi / 2 - 0.38, 0, 0))
    box("AwningValance", (0, 17.62, y0 + 4.62), (7.6, 0.06, 0.32),
        mat_principled("AwningGreen", (0.06, 0.42, 0.31), rough=0.8), rot=(T, 0, 0))
    for sx in (-1, 1):
        cyl(f"AwningArm_{sx}", (sx * 3.4, 18.4, y0 + 4.6), 0.035, 1.5, frame_m, rot=(1.1, 0, 0))
    # pillars flanking the entrance
    for sx in (-1, 1):
        box(f"Pillar_{sx}", (sx * 3.6, 18.9, y0 + 2.2), (0.5, 0.5, 4.4), panel_m, rot=(T, 0, 0))
        box(f"PillarBase_{sx}", (sx * 3.6, 18.9, y0 + 0.12), (0.72, 0.72, 0.25), brick_m, rot=(T, 0, 0))
        box(f"PillarCap_{sx}", (sx * 3.6, 18.9, y0 + 4.4), (0.72, 0.72, 0.22), panel_m, rot=(T, 0, 0))
    # FRESH MART sign + brackets
    sign_box("FreshMart", (1.5, 18.85, y0 + 7.2), (5, 0.3, 1.7),
             os.path.join(TEX, "fresh_mart.png"), sign_edge, rot=(T, 0, 0), emissive=0.12)
    for sx in (-1, 1):
        box(f"FreshBracket_{sx}", (1.5 + sx * 1.9, 19.05, y0 + 7.2), (0.15, 0.4, 0.15),
            sign_edge, rot=(T, 0, 0))
    # wall lights above the entrance
    for sx in (-1, 1):
        box(f"WallLight_{sx}", (sx * 2.2, 18.9, y0 + 5.45), (0.3, 0.15, 0.15), frame_m, rot=(T, 0, 0))
        plane(f"WallLightGlow_{sx}", (sx * 2.2, 18.82, y0 + 5.45), (0.24, 0.1),
              mat_principled(f"WLGlow_{sx}", (1.0, 0.89, 0.65), rough=0.4,
                             emissive=(1.0, 0.78, 0.43), emissive_strength=1.0),
              rot=(math.pi / 2, 0, 0))
    # pilasters + PARKING sign + hours board
    for px in (-18.6, -12, -6.4, 6.4, 12, 18.6):
        box(f"Pilaster_{px}", (px, 18.93, y0 + 4.3), (0.35, 0.14, 8.6), panel_m, rot=(T, 0, 0))
        box(f"PilasterCap_{px}", (px, 18.93, y0 + 8.6), (0.5, 0.18, 0.3), panel_m, rot=(T, 0, 0))
        box(f"PilasterBase_{px}", (px, 18.93, y0 + 0.15), (0.5, 0.18, 0.3), brick_m, rot=(T, 0, 0))
    sign_box("ParkingSign", (-10, 18.9, y0 + 5.9), (3.0, 0.12, 1.0),
             os.path.join(TEX, "parking.png"), sign_edge, rot=(T, 0, 0), emissive=0.08)
    sign_box("HoursBoard", (3.7, 18.9, y0 + 2.4), (0.8, 0.06, 0.45),
             os.path.join(TEX, "hours.png"),
             mat_principled("HoursEdge", (0.78, 0.78, 0.78), rough=0.7), rot=(T, 0, 0), emissive=0.0)
    # doormat + planters
    box("Doormat", (0, 18.4, y0 + 0.14), (1.9, 1.1, 0.04),
        mat_principled("Doormat", (0.18, 0.18, 0.18), rough=0.95), rot=(T, 0, 0))
    for sx in (-1, 1):
        box(f"Planter_{sx}", (sx * 4.7, 18.2, gy3(-18.2) + 0.275), (1.0, 1.0, 0.55),
            mat_principled(f"Planter_{sx}", (0.48, 0.45, 0.42), rough=0.8), rot=(T, 0, 0))
        for i in range(5):
            sphere(f"PlanterShrub_{sx}_{i}",
                   (sx * 4.7 + math.sin(i * 2.3) * 0.32, 18.2 - math.cos(i * 2.3) * 0.32,
                    gy3(-18.2) + 0.68 + (i % 3) * 0.1),
                   0.28 + (i % 3) * 0.05, leaf2_m if i % 2 else leaf_m, scale=(1, 1, 0.72))
    # --- parked cars ---
    car_cols = [(0.78, 0.23, 0.18), (0.18, 0.42, 0.78), (0.78, 0.78, 0.78), (0.91, 0.71, 0.18)]
    for i, c in enumerate(car_cols):
        z = 12 - i * 5.2
        car = make_car(f"CarR{i}", c)
        car.location = (9.5, -z, gy3(z))
        car.rotation_euler = (T, 0, math.pi)  # hood -> -Y world (three.js +z)
    hero = make_car("HeroCar", (0.78, 0.78, 0.78))
    hero.location = (-6.5, -1.0, gy3(1.0))
    hero.rotation_euler = (T, 0, math.pi)
    for i, c in enumerate([(0.35, 0.48, 0.60), (0.48, 0.29, 0.35), (0.23, 0.35, 0.23)]):
        z = 19 + i * 4.6
        car = make_car(f"CarR2_{i}", c)
        car.location = (9.5, -z, gy3(z))
        car.rotation_euler = (T, 0, math.pi)
    # --- cart return corral ---
    for sx in (-1, 1):
        x = 4.4 + sx * 0.9
        box(f"CorralKick_{sx}", (x, 8, gy3(-8) + 0.125), (0.06, 5, 0.25), rail_m, rot=(T, 0, 0))
        cyl(f"CorralRail_{sx}", (x, 8, gy3(-8) + 0.92), 0.035, 5, rail_m, rot=(math.pi / 2 - SLOPE, 0, 0))
        for i in range(8):
            z = -10.3 + i * 0.66
            cyl(f"CorralBar_{sx}_{i}", (x, -z, gy3(z) + 0.58), 0.02, 0.68, rail_m)
        for z in (-10.5, -5.5):
            cyl(f"CorralPost_{sx}_{z}", (x, -z, gy3(z) + 0.475), 0.05, 0.95, rail_m)
    box("CorralBackKick", (4.4, 10.5, gy3(-10.5) + 0.125), (1.9, 0.06, 0.25), rail_m, rot=(T, 0, 0))
    cyl("CorralBackRail", (4.4, 10.5, gy3(-10.5) + 0.92), 0.035, 1.9, rail_m, rot=(0, math.pi / 2, 0))
    for x in (3.7, 4.4, 5.1):
        cyl(f"CorralBackBar_{x}", (x, 10.5, gy3(-10.5) + 0.58), 0.02, 0.68, rail_m)
    box("CorralSignPost", (4.4, 10.78, gy3(-10.78) + 1.6), (0.1, 0.1, 3.2), rail_m, rot=(T, 0, 0))
    sign_box("CartReturnSign", (4.4, 10.6, gy3(-8) + 2.9), (1.8, 0.06, 0.9),
             os.path.join(TEX, "cart_return.png"), sign_edge, rot=(T, 0, 0), emissive=0.1)
    for i in range(3):
        c = make_cart(f"CorralCart{i}", detail=False)
        c.location = (4.4, 8.6 + i * 0.5, gy3(-8.6 - i * 0.5))
        c.rotation_euler = (T, 0, 0)  # handle -> +Y (toward store), nested
    # --- lamp posts, trees, hedge, kerb, bins, bollards ---
    pole_m = mat_principled("Pole", (0.23, 0.25, 0.28), rough=0.5, metal=0.6)
    for (x, z) in ((-7, 4), (7, -4), (-7, -12)):
        cyl(f"LampPole_{x}_{z}", (x, -z, gy3(z) + 3), 0.08, 6, pole_m, verts=12)
        cyl(f"LampFoot_{x}_{z}", (x, -z, gy3(z) + 0.06), 0.2, 0.12, kerb_m, verts=12)
        box(f"LampHead_{x}_{z}", (x, -z, gy3(z) + 6), (0.55, 0.3, 0.12), lamp_head_m, rot=(T, 0, 0))
    point_light("LampLightHero", (-7, -4, gy3(4) + 5.6), 60, color=(1.0, 0.93, 0.75))
    # warm fill over the foreground lot — S01's foreground asphalt read as a flat
    # dark expanse; this lifts it without touching exposure elsewhere
    area_light("LotFill", (0, -12, 7), (0, -5, 0), 10, 400, (1.0, 0.90, 0.75))
    for (x, z) in ((-14.5, 9.5), (-17, -2), (-21, -6)):
        cyl(f"TreeTrunk_{x}_{z}", (x, -z, gy3(z) + 1.4), 0.13, 2.8, trunk_m, verts=10)
        for (ox, oy, oz, r, m) in ((0, 0, 3.6, 0.95, leaf_m), (0.7, 0.3, 3.2, 0.65, leaf2_m),
                                   (-0.65, -0.3, 3.25, 0.62, leaf_m), (0.3, -0.2, 4.1, 0.55, leaf2_m),
                                   (-0.4, 0.35, 4.0, 0.5, leaf_m), (-0.1, 0.55, 3.0, 0.5, leaf2_m)):
            sphere(f"TreeCanopy_{x}_{z}_{ox}", (x + ox, -z - oy, gy3(z) + oz), r, m, scale=(1, 1, 0.6))
        for (ox, oy, oz, r, m) in ((0, 0, 3.6, 0.95, leaf_m),):
            pass
        # branches
        for (az, tilt, ln) in ((0.5, 0.7, 1.3), (2.6, 0.8, 1.2), (4.4, 0.6, 1.1)):
            bx = x + math.sin(az) * math.sin(tilt) * ln / 2
            bz = z + math.cos(az) * math.sin(tilt) * ln / 2
            cyl(f"TreeBranch_{x}_{z}_{az}", (bx, -bz, gy3(z) + 2.6 + math.cos(tilt) * ln / 2),
                0.035, ln, trunk_m, rot=(math.cos(az) * tilt, 0, -math.sin(az) * tilt), verts=8)
    for i in range(6):
        z = 10 - i * 5
        box(f"Hedge_{i}", (13.5, -z, gy3(z) + 0.42), (0.9, 4.2, 0.85), hedge_m, rot=(T, 0, 0))
    box("KerbR", (12.2, 0, gy3(0) + 0.08), (0.2, 64, 0.16), kerb_m, rot=(T, 0, 0))
    for sx in (-1, 1):
        cyl(f"Bin_{sx}", (sx * 5.2, 16.5, gy3(-16.5) + 0.45), 0.38, 0.9, bin_m)
        cyl(f"BinLid_{sx}", (sx * 5.2, 16.5, gy3(-16.5) + 0.94), 0.40, 0.08,
            mat_principled(f"BinLid_{sx}", (0.12, 0.20, 0.14), rough=0.6))
    for x in (-6, -2, 2, 6):
        cyl(f"Bollard_{x}", (x, 15.2, gy3(-15.2) + 0.375), 0.09, 0.75, bol_m, verts=12)
        cyl(f"BollardTop_{x}", (x, 15.2, gy3(-15.2) + 0.7), 0.095, 0.1, bol_y, verts=12)
    # --- ground layers: grass strips + kerbs, leaves, oil stains, story props ---
    box("GrassL", (-24.2, 0, gy3(0) - 0.06), (2.5, 64, 0.12), grass_m, rot=(T, 0, 0))
    box("GrassF", (0, -36, gy3(36) - 0.06), (46, 8, 0.12), grass_m, rot=(T, 0, 0))
    box("KerbL", (-22.9, 0, gy3(0) + 0.02), (0.22, 64, 0.16), kerb_m, rot=(T, 0, 0))
    box("KerbF", (0, -32, gy3(32) + 0.02), (46, 0.22, 0.16), kerb_m, rot=(T, 0, 0))
    leaf_cols = [(0.72, 0.46, 0.18), (0.54, 0.35, 0.13), (0.43, 0.48, 0.18), (0.66, 0.33, 0.16)]
    for i in range(42):
        side = 1 if i % 2 else -1
        x = 2.5 + ((i * 37) % 95) / 10 if side > 0 else -14.5 + ((i * 53) % 55) / 10
        z = -14 + ((i * 71) % 28)
        box(f"Leaf_{i}", (x, -z, gy3(z) + 0.02), (0.09, 0.13, 0.012),
            mat_principled(f"LeafCol_{i}", leaf_cols[i % 4], rough=0.9),
            rot=(T, ((i * 91) % 180) * math.pi / 180, 0))
    for z in (12, 6.8, 1.6, -3.6):
        cyl(f"OilStain_{z}", (9.5, -z, gy3(z) + 0.02), 0.85, 0.01,
            mat_principled(f"Oil_{z}", (0.08, 0.08, 0.09), rough=0.6), verts=20)
    plane("Receipt", (-4.6, -2, gy3(2) + 0.02), (0.14, 0.2), white_m, rot=(0, 0, 0.7))
    plane("Ticket", (-6.15, -1.81, gy3(1) + 1.05), (0.11, 0.15),
          mat_principled("Ticket", (0.96, 0.90, 0.66), rough=0.85), rot=(math.pi / 2 - 0.1, 0.12, 0.05))
    # --- distant mini-set: houses, hedge row, path ---
    for (x, z, w, h, d, wall, roof) in ((-13, 44, 7, 3.4, 5.5, (0.78, 0.71, 0.60), (0.54, 0.29, 0.23)),
                                        (1, 48, 8, 3.8, 6, (0.72, 0.77, 0.78), (0.35, 0.35, 0.35)),
                                        (15, 44, 6.5, 3.2, 5, (0.85, 0.78, 0.66), (0.48, 0.23, 0.16))):
        wall_m = mat_principled(f"HouseWall_{x}", wall, rough=0.9)
        roof_m = mat_principled(f"HouseRoof_{x}", roof, rough=0.85)
        win_m = mat_principled(f"HouseWin_{x}", (0.17, 0.29, 0.40), rough=0.15, metal=0.2,
                               emissive=(1.0, 0.85, 0.63), emissive_strength=0.15)
        box(f"House_{x}", (x, -z, gy3(z) + h / 2), (w, d, h), wall_m, rot=(T, 0, 0))
        for s in (-1, 1):
            box(f"HouseRoof_{x}_{s}", (x, -z - s * (d / 4 - 0.05), gy3(z) + h + 0.55),
                (w + 0.4, d / 2 + 0.5, 0.12), roof_m, rot=(s * 0.62, 0, 0))
            plane(f"HouseWin_{x}_{s}", (x + s * w / 4, -z - d / 2 - 0.01, gy3(z) + 1.5), (0.9, 1.1), win_m,
                  rot=(math.pi / 2, 0, 0))
        plane(f"HouseDoor_{x}", (x, -z - d / 2 - 0.01, gy3(z) + 0.95), (0.9, 1.9),
              mat_principled(f"HouseDoor_{x}", (0.29, 0.20, 0.13), rough=0.8), rot=(math.pi / 2, 0, 0))
        box(f"HouseChim_{x}", (x + w / 4, -z + d / 4, gy3(z) + h + 1.1), (0.5, 0.5, 1.0), wall_m)
    for hx in (-12, -8.6, -5.2, -1.8, 5, 8.4, 11.8):
        box(f"FarHedge_{hx}", (hx, -33, gy3(33) + 0.45), (3.0, 0.9, 0.9), hedge_m, rot=(T, 0, 0))
    box("FarPath", (1, -37, gy3(37) + 0.03), (2.2, 10, 0.06), sidewalk_m, rot=(T, 0, 0))
    # --- real store interior behind the glass doors ---
    int_floor = box("IntFloor", (0, 22.1, y0 + 0.05), (6.4, 4.2, 0.1), sidewalk_m)
    box("IntBack", (0, 24.15, y0 + 2.2), (6.4, 0.15, 4.4),
        mat_principled("IntWall", (0.91, 0.86, 0.78), rough=0.9))
    for sx in (-1, 1):
        box(f"IntSide_{sx}", (sx * 3.2, 22.1, y0 + 2.2), (0.12, 4.2, 4.4),
            mat_principled("IntWall2", (0.91, 0.86, 0.78), rough=0.9))
    box("IntCeil", (0, 22.1, y0 + 4.4), (6.4, 4.2, 0.1),
        mat_principled("IntCeil", (0.95, 0.93, 0.90), rough=0.9))
    shelf_m = mat_principled("ShelfWood", (0.54, 0.38, 0.22), rough=0.6)
    goods_cols = [(0.78, 0.23, 0.18), (0.91, 0.71, 0.18), (0.31, 0.49, 0.42),
                  (0.18, 0.42, 0.78), (0.91, 0.53, 0.18), (0.48, 0.68, 0.35),
                  (0.95, 0.91, 0.85), (0.54, 0.35, 0.66)]
    gi = 0
    for (sx, sz) in ((-2.1, -21.4), (2.1, -22.4)):
        for sy in (0.55, 1.35, 2.15):
            box(f"Shelf_{sx}_{sy}", (sx, -sz, y0 + sy), (1.5, 0.45, 0.06), shelf_m)
        for sy in (0.7, 1.5, 2.3):
            for px in (-0.55, 0, 0.55):
                box(f"Goods_{gi}", (sx + px, -sz, y0 + sy), (0.28, 0.3, 0.24),
                    mat_principled(f"Goods_{gi}", goods_cols[gi % 8], rough=0.7))
                gi += 1
        for px in (-0.72, 0.72):
            box(f"ShelfPost_{sx}_{px}", (sx + px, -sz, y0 + 1.2), (0.06, 0.45, 2.4), shelf_m)
    box("Counter", (0.4, 23.4, y0 + 0.475), (1.7, 0.7, 0.95),
        mat_principled("Counter", (0.35, 0.42, 0.48), rough=0.6))
    box("Till", (0.1, 23.4, y0 + 1.07), (0.3, 0.25, 0.25),
        mat_principled("Till", (0.16, 0.18, 0.20), rough=0.5))
    plane("TillScreen", (0.1, 23.26, y0 + 1.1), (0.22, 0.16),
          mat_principled("TillScreen", (0.62, 0.85, 1.0), rough=0.3,
                         emissive=(0.5, 0.72, 0.91), emissive_strength=0.8),
          rot=(math.pi / 2 - 0.3, 0, 0))
    plane("CheckoutSign", (1.0, 24.05, y0 + 3.3), (1.2, 0.6),
          mat_image("CheckoutFace", os.path.join(TEX, "checkout.png"), rough=0.6, emissive_strength=0.6),
          rot=(math.pi / 2, 0, 0))
    for lz in (-21.2, -23.2):
        plane(f"IntLight_{lz}", (0, -lz, y0 + 4.34), (1.1, 0.35),
              mat_principled(f"IntLight_{lz}", (1.0, 0.89, 0.65), rough=0.4,
                             emissive=(1.0, 0.78, 0.43), emissive_strength=1.4),
              rot=(math.pi, 0, 0))
    point_light("IntLight", (0, 22.2, y0 + 3.0), 40, color=(1.0, 0.85, 0.63))
    log("LOT done in %.1fs" % (time.time() - t0))


# ------------------------------------------------------------------ COURTROOM set
def build_court(scene):
    """Courtroom (port of COURT), offset by COURT_OFF so it never intersects the lot."""
    log("building COURT...")
    O = COURT_OFF
    wall_m = mat_principled("CourtWall", (0.42, 0.60, 0.76), rough=0.9)
    wains_m = mat_principled("WainscotDark", (0.35, 0.23, 0.13), rough=0.6)
    wains_t = mat_wood_floor("Wainscot", (0.59, 0.42, 0.26))
    wood_m = mat_principled("BenchWood", (0.42, 0.29, 0.18), rough=0.6)
    wood_l = mat_principled("BenchWoodL", (0.54, 0.38, 0.22), rough=0.5)
    floor_m = mat_wood_floor("CourtFloor", (0.62, 0.47, 0.30))
    rug_m = mat_noise("CourtRug", (0.45, 0.16, 0.18), scale=6.0, rough=0.95)
    mould_m = mat_principled("Mould", (0.35, 0.52, 0.67), rough=0.85)
    gold_m = mat_principled("Gold", (0.78, 0.64, 0.29), rough=0.3, metal=0.85)
    gold_d = mat_principled("GoldDark", (0.54, 0.43, 0.18), rough=0.35, metal=0.85)
    col_m = mat_noise("Plaster", (0.92, 0.92, 0.90), scale=4.0, rough=0.7)
    screen_m = mat_principled("ScreenFrame", (0.07, 0.07, 0.09), rough=0.4)
    paper_m = mat_principled("Paper", (0.97, 0.97, 0.95), rough=0.9)
    glass2_m = mat_principled("WaterGlass", (0.81, 0.91, 0.95), rough=0.1, metal=0.1)
    glass2_m.blend_method = "BLEND"
    try:
        glass2_m.node_tree.nodes["Principled BSDF"].inputs["Alpha"].default_value = 0.55
    except Exception:
        pass

    def C(x, y, z):
        return O + Vector((x, y, z))

    # floor + rug
    box("CourtFloor", C(0, 0, -0.1), (14, 12, 0.2), floor_m)
    box("CourtRug", C(0, -0.9, 0.011), (5.5, 3.2, 0.02), rug_m)
    # walls (back +y, front -y, left -x, right +x)
    box("CourtBack", C(0, 4, 2.5), (14, 0.2, 5), wall_m)
    box("CourtLeft", C(-7, 0, 2.5), (0.2, 12, 5), wall_m)
    box("CourtRight", C(7, 0, 2.5), (0.2, 12, 5), wall_m)
    box("CourtFront", C(0, -6, 2.5), (14, 0.2, 5), wall_m)
    # wainscot + chair rail + baseboard
    for (w, x, y, ry) in ((13.8, 0, 3.88, 0), (11.8, -6.88, 0, math.pi / 2),
                          (11.8, 6.88, 0, math.pi / 2), (13.8, 0, -5.88, 0)):
        dims = (w, 0.08, 1.15) if ry == 0 else (0.08, w, 1.15)
        box(f"CourtWains_{x}_{y}", C(x, y, 0.575), dims, wains_t)
        rdims = (w, 0.12, 0.07) if ry == 0 else (0.12, w, 0.07)
        box(f"CourtRail_{x}_{y}", C(x, y, 1.18), rdims, wains_m)
    box("CourtBaseB", C(0, 3.88, 0.06), (13.8, 0.1, 0.12), wains_m)
    box("CourtBaseF", C(0, -5.88, 0.06), (13.8, 0.1, 0.12), wains_m)
    # panel moulding upper walls + gold seal
    for sx in (-1, 1):
        for wy in (3.88, -5.88):
            box(f"CourtMould_{sx}_{wy}", C(sx * 4.2, wy, 3.0), (2.6, 0.06, 1.8), mould_m)
            box(f"CourtMouldIn_{sx}_{wy}", C(sx * 4.2, wy - 0.01 if wy > 0 else wy + 0.01, 3.0),
                (2.3, 0.07, 1.5), wall_m)
    cyl("CourtSeal", C(1.5, 3.88, 4.35), 0.42, 0.06, gold_m, rot=(math.pi / 2, 0, 0), verts=32)
    bpy.ops.mesh.primitive_torus_add(location=C(1.5, 3.84, 4.35), rotation=(math.pi / 2, 0, 0),
                                     major_radius=0.32, minor_radius=0.03)
    ring = bpy.context.active_object
    ring.name = "CourtSealRing"
    ring.data.materials.append(gold_d)
    # wall sconces (emissive panels; light comes from the pool light below)
    for sx in (-1, 1):
        box(f"Sconce_{sx}", C(sx * 3.2, 3.86, 2.7), (0.22, 0.12, 0.4),
            mat_principled(f"Sconce_{sx}", (0.18, 0.16, 0.15), rough=0.5, metal=0.4))
        plane(f"SconceGlow_{sx}", C(sx * 3.2, 3.79, 2.7), (0.16, 0.3),
              mat_principled(f"SconceGlow_{sx}", (1.0, 0.89, 0.65), rough=0.4,
                             emissive=(1.0, 0.78, 0.43), emissive_strength=1.2),
              rot=(math.pi / 2, 0, 0))
    # judge bench + top + grooves + brass plate + gavel block
    box("Bench", C(0, 3.2, 0.62), (4.2, 1.0, 1.25), wood_m)
    box("BenchTop", C(0, 3.2, 1.28), (4.4, 1.15, 0.08), wood_l)
    for gx in (-1.2, 0, 1.2):
        box(f"BenchGroove_{gx}", C(gx, 2.68, 0.62), (0.05, 0.03, 1.0), wood_l)
    box("BenchPlate", C(0, 2.68, 1.05), (0.5, 0.02, 0.09), gold_m)
    cyl("GavelBlock", C(-0.25, 3.05, 1.34), 0.09, 0.04, wood_m)  # on the judge's RIGHT, where the gavel lands (was 0.55, left + out of reach)
    # tables + tops + modesty panels
    for sx in (-1, 1):
        box(f"Table_{sx}", C(sx * 1.15, -0.6, 0.39), (1.7, 0.9, 0.78), wood_m)
        box(f"TableTop_{sx}", C(sx * 1.15, -0.6, 0.8), (1.85, 1.0, 0.05), wood_l)
        box(f"TableMod_{sx}", C(sx * 1.15, -1.06, 0.45), (1.6, 0.03, 0.6),
            mat_principled(f"TableMod_{sx}", (0.35, 0.23, 0.13), rough=0.6))
    # replay screen above the bench (raised so the judge's head clears it)
    # 2.0m wide so the full CCTV frame fits the 9:16 camera at this distance
    box("ReplayFrame", C(0, 3.86, 2.75), (2.2, 0.1, 1.3), screen_m)
    plane("ReplayScreen", C(0, 3.80, 2.75), (2.0, 1.12),
          mat_image("ReplayFace", os.path.join(TEX, "replay.png"), rough=0.4), rot=(math.pi / 2, 0, 0))
    # fluted columns flanking the bench
    for sx in (-1, 1):
        cx = sx * 2.7
        box(f"ColBase_{sx}", C(cx, 3.86, 0.15), (0.55, 0.14, 0.3), wains_m)
        box(f"ColShaft_{sx}", C(cx, 3.86, 2.25), (0.42, 0.1, 3.9), col_m)
        for gx in (-0.12, 0, 0.12):
            box(f"ColGroove_{sx}_{gx}", C(cx + gx, 3.80, 2.25), (0.03, 0.02, 3.9), wains_m)
        box(f"ColCap_{sx}", C(cx, 3.86, 4.35), (0.55, 0.14, 0.28), wains_m)
    # US flag on the back wall
    cyl("FlagPole", C(-2.45, 3.72, 1.65), 0.03, 3.3,
        mat_principled("FlagPole", (0.29, 0.20, 0.13), rough=0.6), verts=10)
    sphere("FlagFinial", C(-2.45, 3.72, 3.32), 0.05, gold_m)
    plane("Flag", C(-1.85, 3.70, 2.9), (1.15, 0.72),
          mat_image("FlagFace", os.path.join(TEX, "us_flag.png"), rough=0.85),
          rot=(math.pi / 2, 0, -0.12))
    # front wall: replay screen + notice board + clock + framed certificate
    box("FrontScreen", C(1.2, -5.86, 2.35), (2.2, 0.08, 1.3), screen_m)
    plane("FrontScreenImg", C(1.2, -5.81, 2.35), (2.05, 1.15),
          mat_image("FrontReplayFace", os.path.join(TEX, "replay.png"), rough=0.4),
          rot=(math.pi / 2, 0, math.pi))
    cork_m = mat_principled("Cork", (0.69, 0.54, 0.35), rough=0.95)
    bx, by, bz = 2.7, -5.86, 2.5
    box("NoticeBoard", C(bx, by, bz), (1.4, 0.05, 1.0), cork_m)
    for (fw, fh, fx, fy) in ((1.48, 0.06, 0, 0.5), (1.48, 0.06, 0, -0.5),
                             (0.06, 1.0, -0.7, 0), (0.06, 1.0, 0.7, 0)):
        box(f"BoardFrame_{fx}_{fy}", C(bx + fx, by, bz + fy), (fw, 0.06, fh), wains_m)
    for (px, py, rz) in ((-0.35, 0.2, 0.08), (0.35, 0.25, -0.1), (-0.28, -0.25, -0.06), (0.35, -0.2, 0.14)):
        box(f"BoardPaper_{px}_{py}", C(bx + px, by - 0.035, bz + py), (0.3, 0.01, 0.38), paper_m)
        sphere(f"BoardPin_{px}_{py}", C(bx + px, by - 0.045, bz + py + 0.16), 0.018,
               mat_principled(f"Pin_{px}", (0.78, 0.08, 0.11), rough=0.4), segments=8)
    cyl("Clock", C(-0.6, 3.9, 4.2), 0.32, 0.06,
        mat_principled("ClockCase", (0.18, 0.16, 0.15), rough=0.5), rot=(math.pi / 2, 0, 0), verts=32)
    plane("ClockFace", C(-0.6, 3.86, 4.2), (0.58, 0.58),
          mat_image("ClockFace", os.path.join(TEX, "clock.png"), rough=0.5), rot=(math.pi / 2, 0, math.pi))
    box("Certificate", C(-1.6, -5.86, 2.6), (0.6, 0.04, 0.75), gold_d)
    plane("CertificateFace", C(-1.6, -5.83, 2.6), (0.52, 0.67),
          mat_image("CertFace", os.path.join(TEX, "certificate.png"), rough=0.7),
          rot=(math.pi / 2, 0, math.pi))
    # laptop on the right table: READABLE document (screen-in-screen)
    lap = bpy.data.objects.new("Laptop", None)
    scene.collection.objects.link(lap)
    lap.location = C(1.15, -0.55, 0.825)
    lap.rotation_euler = (0, 0, 2.35)
    lap_base = box("LaptopBase", (0, 0, 0.0125), (0.36, 0.26, 0.025),
                   mat_principled("LaptopDark", (0.16, 0.18, 0.20), rough=0.5, metal=0.3))
    lap_base.parent = lap
    lap_scr = box("LaptopScreen", (0, -0.125, 0.12), (0.36, 0.015, 0.24),
                  mat_principled("LaptopScr", (0.10, 0.10, 0.10), rough=0.4), rot=(-0.28, 0, 0))
    lap_scr.parent = lap
    lap_face = plane("LaptopFace", (0, -0.116, 0.12), (0.33, 0.21),
                     mat_image("LaptopDoc", os.path.join(TEX, "safety_report.png"), rough=0.4),
                     rot=(math.pi / 2 - 0.28, 0, 0))
    lap_face.parent = lap
    # papers + water glasses on the tables + a pen
    for (x, y, ry) in ((0.55, -0.85, 0.3), (0.62, -0.62, -0.2)):
        box(f"PaperR_{x}", C(x, y, 0.83), (0.21, 0.29, 0.008), paper_m)
    cyl("GlassR", C(1.75, -0.85, 0.87), 0.035, 0.09, glass2_m, verts=14)
    for (x, y, ry) in ((-1.5, -0.8, -0.25), (-1.35, -0.55, 0.5)):
        box(f"PaperL_{x}", C(x, y, 0.83), (0.21, 0.29, 0.008), paper_m)
    cyl("GlassL", C(-0.6, -0.85, 0.87), 0.035, 0.09, glass2_m, verts=14)
    cyl("Pen", C(-1.3, -0.75, 0.835), 0.008, 0.13,
        mat_principled("Pen", (0.10, 0.10, 0.10), rough=0.4), rot=(math.pi / 2, 0, 0.6), verts=8)
    # bench top: JUDGE nameplate + paper stack + water glass
    sign_box("JudgePlate", C(0, 2.85, 1.39), (0.34, 0.03, 0.14),
             os.path.join(TEX, "judge_plate.png"), gold_d, rot=(-0.12, 0, 0), emissive=0.0)
    for i in range(3):
        box(f"BenchPaper_{i}", C(0.28, 2.95, 1.325 + i * 0.007), (0.24, 0.32, 0.006), paper_m)
    cyl("GlassBench", C(0.3, 3.35, 1.365), 0.035, 0.09, glass2_m, verts=14)
    # warm interior light: key area + overhead pool
    area_light("CourtKey", C(2, 3, 4), C(0, 0, 1), 3.0, 500, (1.0, 0.91, 0.78))
    point_light("CourtPool", C(0, 2.2, 4.0), 120, color=(1.0, 0.88, 0.69))
    log("COURT done in %.1fs" % (time.time() - t0))


# ------------------------------------------------------------------ XRAY set
def build_xray(scene):
    """Dark navy cutaway stage with shin bones + red fracture (S04b). Minimal: the
    shot is a graphic cutaway, not a set."""
    log("building XRAY...")
    O = XRAY_OFF
    navy = mat_principled("XrayBg", (0.05, 0.10, 0.20), rough=0.9)
    plane("XrayBg", O + Vector((0, 5, 0)), (8, 6), navy, rot=(math.pi / 2, 0, 0))
    bone_m = mat_principled("Bone", (0.90, 0.97, 1.0), rough=0.4,
                            emissive=(0.50, 0.87, 0.95), emissive_strength=0.28)
    red_m = mat_principled("Fracture", (1.0, 0.18, 0.18), rough=0.4,
                           emissive=(1.0, 0.18, 0.18), emissive_strength=0.9)
    shin = bpy.data.objects.new("Shin", None)
    scene.collection.objects.link(shin)
    shin.location = O + Vector((0, 0, 0.12))
    shin.scale = (1.1, 1.1, 1.1)
    for (nm, x, y, z, r, dep) in (("Tibia", -0.03, 0, 0, 0.035, 0.5),
                                  ("Fibula", 0.05, 0, -0.02, 0.013, 0.44)):
        bpy.ops.mesh.primitive_cylinder_add(location=(x, y, z), vertices=16, radius=r, depth=dep)
        c = bpy.context.active_object
        c.name = nm
        c.data.materials.append(bone_m)
        c.parent = shin
        for cz in (-dep / 2, dep / 2):
            sphere(nm + "Cap", (x, y, z + cz), r, bone_m, segments=12)
            bpy.context.active_object.parent = shin
    sphere("Knee", (0, 0, 0.25), 0.05, bone_m)  # knee at the TOP of the tibia (was z=0, mid-shaft)
    bpy.context.active_object.parent = shin
    foot = box("Foot", (-0.03, -0.1, -0.34), (0.05, 0.3, 0.13), bone_m, rot=(0.25, 0, 0))
    foot.parent = shin
    for i in range(3):
        segm = box(f"Fracture_{i}", (-0.03 + (0.02 if i % 2 else -0.02), -0.038, 0.06 - i * 0.045),
                   (0.008, 0.008, 0.07), red_m, rot=(0, 0, (1 if i % 2 else -1) * 0.7))
        segm.parent = shin
    log("XRAY done in %.1fs" % (time.time() - t0))


# ------------------------------------------------------------------ MPFB cast
CAST = {
    # name: (gender, age, muscle, weight, height, race dict, skin, hair, eyebrow,
    #        clothes, shoes, smile)
    "shopper": (1.0, 0.30, 0.45, 0.50, 0.52, {"caucasian": 0.9, "asian": 0.05, "african": 0.05},
                "young_caucasian_male", "short02", "eyebrow002",
                "male_casualsuit02", "shoes02", 0.10),
    "stranger": (1.0, 0.72, 0.40, 0.60, 0.50, {"caucasian": 0.95, "asian": 0.03, "african": 0.02},
                 "old_caucasian_male", "short03", "eyebrow003",
                 "male_casualsuit05", "shoes05", 0.05),
    "employee": (1.0, 0.45, 0.60, 0.55, 0.55, {"caucasian": 0.05, "asian": 0.05, "african": 0.90},
                 "middleage_african_male", "short01", "eyebrow001",
                 "male_worksuit01", "shoes03", 0.10),
    "judge": (1.0, 0.85, 0.40, 0.65, 0.55, {"caucasian": 0.9, "asian": 0.05, "african": 0.05},
              "old_caucasian_male", "short04", "eyebrow004",
              "male_elegantsuit01", "shoes01", 0.02),
    "bg1": (0.0, 0.35, 0.35, 0.50, 0.48, {"caucasian": 0.85, "asian": 0.10, "african": 0.05},
            "young_caucasian_female", "bob01", "eyebrow005",
            "female_casualsuit01", "shoes04", 0.12),
    "bg2": (1.0, 0.50, 0.50, 0.55, 0.53, {"caucasian": 0.05, "asian": 0.90, "african": 0.05},
            "middleage_asian_male", "short02", "eyebrow002",
            "male_casualsuit03", "shoes06", 0.10),
}


def make_human(name, scene):
    """One MPFB human (proven fake-alibi pattern: deserialize_from_dict + doc_pose).
    Returns (body, armature). Neutral standing pose, arms relaxed."""
    import addon_utils
    addon_utils.enable("bl_ext.user_default.mpfb", default_set=True)
    from bl_ext.user_default.mpfb.services.humanservice import HumanService
    from bl_ext.user_default.mpfb.services.faceservice import FaceService
    (gender, age, muscle, weight, height, race, skin, hair, eyebrow,
     clothes, shoes, smile) = CAST[name]
    info = HumanService._create_default_human_info_dict()
    info["phenotype"].update({"gender": gender, "age": age, "muscle": muscle,
                              "weight": weight, "height": height, "proportions": 0.6,
                              "race": race})
    info["targets"] = [{"target": "head-oval", "value": 0.25},
                       {"target": "r-eye-scale-incr", "value": 0.15},
                       {"target": "l-eye-scale-incr", "value": 0.15},
                       {"target": "nose-scale-horiz-incr", "value": 0.15}]
    info["rig"] = "default"
    info["eyes"] = "high-poly/high-poly.mhclo"
    info["eyebrows"] = f"{eyebrow}/{eyebrow}.mhclo"
    info["eyelashes"] = "eyelashes01/eyelashes01.mhclo"
    info["teeth"] = "teeth_base/teeth_base.mhclo"
    info["tongue"] = "tongue01/tongue01.mhclo"
    info["hair"] = f"{hair}/{hair}.mhclo"
    info["clothes"] = [f"{clothes}/{clothes}.mhclo", f"{shoes}/{shoes}.mhclo"]
    info["skin_mhmat"] = f"{skin}/{skin}.mhmat"
    info["skin_material_type"] = "ENHANCED_SSS"
    st = HumanService.get_default_deserialization_settings()
    st["scale"] = 0.1
    before = set(bpy.data.objects)
    body = HumanService.deserialize_from_dict(info, st)
    new = [o for o in bpy.data.objects if o not in before]
    arm = next(o for o in new if o.type == "ARMATURE")
    arm.name = f"{name}_rig"
    body.name = f"{name}_body"
    # neutral expression, slight smile
    allk = {"mouthSmileLeft": 0.01, "mouthSmileRight": 0.01,
            "eyeBlinkLeft": 0.01, "eyeBlinkRight": 0.01}
    FaceService.set_expression(body, allk)
    for k in body.data.shape_keys.key_blocks:
        if k.name.startswith("!ex-"):
            k.value = min(1.0, {"mouthSmileLeft": smile, "mouthSmileRight": smile}.get(k.name[4:], 0.0) * 1.6)
    # relaxed hands + neutral arms
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    D.relaxed_hands(arm)
    D.pose_arms(arm, up_fwd=8, fore_fwd=5, elbow=10)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    log("human", name, "verts", len(body.data.vertices),
        "height %.2f" % body.dimensions.z, "in %.1fs" % (time.time() - t0))
    return body, arm


def attach_boxes(arm):
    """Stranger's grocery boxes, parented to his armature at belly height in front
    (-Y local). Arms are posed forward to meet them in every shot that shows them."""
    kraft = mat_principled("Kraft", (0.62, 0.44, 0.24), rough=0.85)
    kraft2 = mat_principled("KraftLight", (0.72, 0.55, 0.32), rough=0.85)
    tape = mat_principled("Tape", (0.42, 0.30, 0.16), rough=0.6)
    lo = box("BoxLower", (0, -0.40, 1.00), (0.36, 0.26, 0.24), kraft, bevel=0.008)
    up = box("BoxUpper", (0, -0.40, 1.22), (0.32, 0.24, 0.20), kraft2, bevel=0.008)
    t1 = box("TapeLower", (0, -0.40, 1.12), (0.36, 0.07, 0.006), tape)
    t2 = box("TapeUpper", (0, -0.40, 1.32), (0.32, 0.06, 0.006), tape)
    for o in (lo, up, t1, t2):
        o.parent = arm
    return [lo, up, t1, t2]


def attach_bag(arm):
    """Shopper's paper grocery bag, parented to his armature (hidden after S01)."""
    bag = box("ShopperBag", (0.28, -0.12, 0.55), (0.22, 0.14, 0.26),
              mat_principled("PaperBag", (0.95, 0.91, 0.85), rough=0.8), bevel=0.01)
    bag.parent = arm
    return bag


def attach_gavel(arm):
    """Judge's gavel, bone-parented to the right forearm so it follows the hand."""
    g = bpy.data.objects.new("Gavel", None)
    bpy.context.scene.collection.objects.link(g)
    wood = mat_principled("GavelWood", (0.42, 0.29, 0.18), rough=0.5)
    wood2 = mat_principled("GavelWood2", (0.54, 0.38, 0.22), rough=0.5)
    bpy.ops.mesh.primitive_cylinder_add(location=(0, 0, 0), rotation=(0, math.pi / 2, 0),
                                        vertices=14, radius=0.045, depth=0.12)
    head = bpy.context.active_object
    head.data.materials.append(wood)
    head.parent = g
    bpy.ops.mesh.primitive_cylinder_add(location=(0, 0.02, -0.14), vertices=10,
                                        radius=0.014, depth=0.24)
    handle = bpy.context.active_object
    handle.data.materials.append(wood2)
    handle.parent = g
    g.parent = arm
    g.parent_type = "BONE"
    g.parent_bone = "lowerarm01.R"
    g.location = (0, 0.30, -0.05)
    return g


# ------------------------------------------------------------------ poses
def place(arm, x, y, z, yaw=0.0, tilt_x=0.0):
    """Place an armature: location + rotation (tilt about X, yaw about Z).
    Blender Euler XYZ composes as Rz @ Ry @ Rx, so the tilt stays world-aligned."""
    arm.location = (x, y, z)
    arm.rotation_euler = (tilt_x, 0, yaw)


def grip_hands(arm, style="bar"):
    """Curl fingers around a prop (§9C: fingers must visibly hold it).
    'bar': cart handle — strong wrap, wrist flexed forward.
    'box': grocery-box edges — fingers curl around the front vertical edge,
    palms angled inward toward the box."""
    P = arm.pose.bones
    if style == "bar":
        curl = {"1": (45, 70, 55), "2": (48, 72, 55), "3": (48, 72, 55),
                "4": (45, 70, 55), "5": (40, 65, 50)}
        wrist_x, wrist_z = -25, 0
    else:  # box
        curl = {"1": (32, 52, 42), "2": (35, 55, 42), "3": (35, 55, 42),
                "4": (32, 52, 42), "5": (28, 48, 38)}
        wrist_x, wrist_z = -10, 18
    for side, s in (("L", 1), ("R", -1)):
        for f, angs in curl.items():
            for j, a in zip((1, 2, 3), angs):
                pb = P.get(f"finger{f}-{j}.{side}")
                if pb:
                    pb.rotation_mode = "XYZ"
                    pb.rotation_euler = (math.radians(a), 0, 0)
        w = P.get(f"wrist.{side}")
        if w:
            w.rotation_mode = "XYZ"
            w.rotation_euler = (math.radians(wrist_x), 0, math.radians(s * wrist_z))


def pose_arms_named(arm, pose, yaw_deg=0.0):
    """Named arm poses (doc_pose pose_arms args).
    yaw_deg MUST be the body's facing yaw: arm_dirs computes the arm direction in
    world space for a body facing -Y (yaw 0) and rotates it by yaw_deg. Without it
    every character's arms point toward world -Y no matter which way they face
    (the S07 push failed for exactly this reason — employee yaw -2.16 rad)."""
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    if pose == "neutral":
        D.pose_arms(arm, yaw_deg=yaw_deg, up_fwd=8, fore_fwd=5, elbow=10)
    elif pose == "boxes":          # arms forward, forearms angled down to the box sides
        # measured S03 geometry (stranger at x=-2.2, facing -Y): box edges x=±0.18,
        # front face y=5.94, lower box z 0.46-0.70. Old params (30/55, out 0.30) left
        # the wrists 0.09 m outside the edges at the box seam, arms hanging vertical
        # — boxes read as floating. New: hands in to x≈±0.20, forearms 25° below
        # horizontal so the wrists land mid-lower-box (z≈0.63), fingers curling
        # around the front vertical edges.
        D.pose_arms(arm, yaw_deg=yaw_deg, up_fwd=40, fore_fwd=10, elbow=15,
                    out=0.16, fore_out=0.08)
        grip_hands(arm, "box")
    elif pose == "walk":
        D.pose_arms(arm, yaw_deg=yaw_deg, up_fwd=5, fore_fwd=0, elbow=8)
    elif pose == "bent":           # bent over the trunk
        D.pose_arms(arm, yaw_deg=yaw_deg, up_fwd=45, fore_fwd=20, elbow=10)
    elif pose == "push":           # pushing a cart train
        # arms point down-forward to the red handle (z 0.92, 0.53 below the
        # shoulder): old up_fwd=60 left the hands 0.34-0.46 m above the bar
        D.pose_arms(arm, yaw_deg=yaw_deg, up_fwd=25, fore_fwd=12, elbow=10)
        grip_hands(arm, "bar")    # fingers wrap the red handle, not just reach at it
    elif pose == "table":          # hands on the table
        D.pose_arms(arm, yaw_deg=yaw_deg, up_fwd=30, fore_fwd=35, elbow=35)
    elif pose == "gavel":          # right arm raised to strike, LEFT arm rests on the bench
        D.pose_arms(arm, yaw_deg=yaw_deg, up_fwd=20, fore_fwd=10, elbow=12)
        P = arm.pose.bones
        # RIGHT arm RAISED: up_fwd is measured from straight-down, so 60 only
        # reaches forward-down — a raised gavel needs >90 (arm above horizontal)
        up, fa = D.arm_dirs(yaw_deg, 0, 12, 120, 30, -1)
        D.aim(arm, P["upperarm01.R"], up)
        D.aim(arm, P["upperarm02.R"], up)
        D.aim(arm, P["lowerarm01.R"], fa)
        up, fa = D.arm_dirs(yaw_deg, 0, 12, 15, 63, 1)
        D.aim(arm, P["upperarm01.L"], up)
        D.aim(arm, P["upperarm02.L"], up)
        D.aim(arm, P["lowerarm01.L"], fa)
    elif pose == "hands_head":     # verdict: both hands on head
        D.pose_arms(arm, yaw_deg=yaw_deg, up_fwd=140, fore_fwd=60, elbow=100)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()


def bend(arm, spine_deg=0.0, head_x=0.0, head_z=0.0):
    """Spine + head bend via world-space bone rotation (doc_pose rot_world)."""
    P = arm.pose.bones
    if spine_deg:
        D.rot_world(arm, P["spine03"], Vector((1, 0, 0)), spine_deg)
    if head_x:
        D.rot_world(arm, P["head"], Vector((1, 0, 0)), head_x)
    if head_z:
        D.rot_world(arm, P["head"], Vector((0, 0, 1)), head_z)
    bpy.context.view_layer.update()


# ------------------------------------------------------------------ cameras + shots
def lens_for_fov(fov_deg):
    """Blender lens (mm) for a vertical FOV with sensor_fit='VERTICAL' (24mm height)."""
    return 24.0 / (2.0 * math.tan(math.radians(fov_deg) / 2.0))


def make_camera(name, loc3, tgt3, fov=30, off=Vector((0, 0, 0))):
    """Camera from Three.js (x,y,z) coords; fov is the Three.js vertical FOV.
    off shifts the camera (COURT_OFF for courtroom shots)."""
    cam_d = bpy.data.cameras.new(name)
    cam_d.lens = lens_for_fov(fov)
    cam_d.sensor_fit = "VERTICAL"
    cam_d.clip_end = 500
    cam = bpy.data.objects.new(name, cam_d)
    bpy.context.scene.collection.objects.link(cam)
    cam.location = P3(*loc3) + off
    look_at(cam, P3(*tgt3) + off)
    return cam


# Shot table: name -> (time, camera loc3, target3, fov, pose spec)
# Pose spec: {char: (x, y, z, yaw, tilt_x, pose, spine, head_x, head_z)} in BLENDER coords
# (x, y, z) with y = -z_three; yaw = three rotation.y (characters) — see mapping notes.
# Props: cart (x, y, z, yaw_z), train [(x,y,z)...], boxes bool, fly bool, bag bool.
SHOTS = {
    # S01 hook t=4.5: shopper walks away from his trunk; cart still at the top; stranger far bg
    "S01": {"t": 4.5, "cam": ((1.6, 1.95, 13.5), (-2.7, 1.1, 7.2), 30),
            "cast": {"shopper": (-2.92, -6.42, gy3(6.42), -2.82, -SLOPE, "walk", 4, 0, 0),
                     "stranger": (-2.0, 17.0, gy3(-17), 0.0, -SLOPE, "boxes", 6, 0, 0),
                     "employee": (2.5, 17.5, gy3(-17.5), math.pi, -SLOPE, "neutral", 4, 0, 0),
                     "bg1": (-5.5, 16.5, gy3(-16.5), 0.0, -SLOPE, "walk", 0, 0, 0),
                     "bg2": (4.0, -12.4, gy3(12.4), math.pi, -SLOPE, "walk", 0, 0, 0)},
            "cart": (-2.2, -7.5, gy3(7.5), math.pi), "boxes": True, "fly": False, "bag": False},
    # S02 ROLL t=6.9: the cart rolls down the slope, faster and faster, toward the stranger
    "S02": {"t": 6.9, "cam": ((0.8, 1.5, 2.0), (-2.2, 0.8, 3.0), 35),
            "cast": {"stranger": (-2.2, 6.4, gy3(-6.4), 0.0, -SLOPE, "boxes", 6, 0, 0),
                     "shopper": (-2.92, -6.42, gy3(6.42), -2.82, -SLOPE, "walk", 4, 0, 0),
                     "bg1": (-5.5, 16.5, gy3(-16.5), 0.0, -SLOPE, "walk", 0, 0, 0),
                     "bg2": (4.0, -12.4, gy3(12.4), math.pi, -SLOPE, "walk", 0, 0, 0)},
            "cart": (-2.2, -7.5, gy3(7.5), math.pi), "boxes": True, "fly": False, "bag": False},
    # S03 POV t=10.5: cart rushing at the stranger carrying groceries (face clear, grip reading)
    "S03": {"t": 10.5, "cam": ((-2.2, gy3(-1.27) + 1.35, -0.77), (-2.2, gy3(-6.4) + 1.3, -6.4), 38),
            "cast": {"stranger": (-2.2, 6.4, gy3(-6.4), 0.0, -SLOPE, "boxes", 6, 12, -14),
                     "employee": (2.5, 17.5, gy3(-17.5), math.pi, -SLOPE, "neutral", 4, 0, 0),
                     "bg1": (-5.5, 16.5, gy3(-16.5), 0.0, -SLOPE, "walk", 0, 0, 0),
                     "bg2": (4.0, -12.4, gy3(12.4), math.pi, -SLOPE, "walk", 0, 0, 0)},
            "cart": (-2.2, 1.27, gy3(-1.27), math.pi), "boxes": True, "fly": False, "bag": False},
    # S04a IMPACT t=12.5: the cart slams into the stranger — he goes down, boxes spill
    "S04a": {"t": 12.5, "cam": ((-3.5, 1.6, 1.0), (-2.2, 1.2, -6.0), 38),
             "cast": {"stranger": (-2.2, 6.4, gy3(-6.4), 0.0, -SLOPE, "boxes", 6, 12, -14),
                      "shopper": (-2.0, 16.0, gy3(-16), math.pi, -SLOPE, "neutral", 4, 0, 0),
                      "bg1": (-5.5, 16.5, gy3(-16.5), 0.0, -SLOPE, "walk", 0, 0, 0)},
             "cart": (-2.2, 5.9, gy3(-5.9), math.pi), "boxes": True, "fly": True, "bag": False},
    # S04b XRAY t=15.5: navy cutaway — tibia/fibula with the red fracture glowing
    "S04b": {"t": 15.5, "cam": ((0, -5003.2, -0.05), (0, -5000, -0.05), 30),
             "cast": {}, "boxes": False, "fly": False, "bag": False,
             "cam_raw": True, "xray": True},
    # S05 DEBATE t=17.5: courtroom — shopper vs employee at the tables, judge listening
    "S05": {"t": 17.5, "cam": ((0, 2.0, -3.5), (0, 1.2, -0.6), 38),
            "cast": {"judge": (0, 3.85, 0, 0.0, 0, "neutral", 4, 4, 0),
                     "shopper": (-1.15, -1.2, 0.02, math.pi, 0, "table", 14, 8, 0),
                     "employee": (1.15, -1.2, 0.02, math.pi, 0, "table", 8, 0, 0)},
            "boxes": False, "fly": False, "bag": False, "court": True},
    # S06 RETURN t=21.5: macro on the CART RETURN sign; stranger down, shopper gone
    "S06": {"t": 21.5, "cam": ((6.32, gy3(-8) + 2.36, -3.5), (4.4, gy3(-8) + 2.2, -9.5), 38),
            "cast": {"stranger": (-2.95, 6.9, gy3(-6.4) - 0.10, 0.0, -SLOPE - 1.38, "neutral", 0, 0, 0),
                     # down pose: lies nearly flat (tilt -1.45) with origin ~at ground.
                     # Old (tilt -1.17, z -0.8) buried the whole body under the asphalt
                     # — only the head poked out (f420b QC). x=-2.95 keeps him beside
                     # the cart's path, visible in S04a's camera.
                     "shopper": (-2.0, 16.0, gy3(-16), math.pi, -SLOPE, "neutral", 4, 0, 0),
                     "employee": (2.5, 17.5, gy3(-17.5), math.pi, -SLOPE, "neutral", 4, 0, 0),
                     "bg1": (-5.5, 16.5, gy3(-16.5), 0.0, -SLOPE, "walk", 0, 0, 0)},
            "cart": (-2.2, 5.9, gy3(-5.9), math.pi), "boxes": False, "fly": False, "bag": False},
    # S07 STAFF t=24.0: employee pushes a train of three carts across the lot
    "S07": {"t": 24.0, "cam": ((0.06, 2.0, -3.46), (1.78, gy3(0.146) + 1.0, 0.146), 30),
            "cast": {"employee": (1.78, 0.146, gy3(0.146), -2.16, -SLOPE, "push", 18, 4, 0),
                     # employee 0.12 m closer to the train: at (1.88, 0.08) the red
                     # handle (z 0.92) was 0.61 m from his shoulder vs 0.54 m arm
                     # reach, so the hands hovered 0.34-0.46 m above the bar (S07 QC)
                     "stranger": (-2.95, 6.9, gy3(-6.4) - 0.10, 0.0, -SLOPE - 1.38, "neutral", 0, 0, 0),
                     "shopper": (-2.0, 16.0, gy3(-16), math.pi, -SLOPE, "neutral", 4, 0, 0),
                     "bg1": (-5.5, 16.5, gy3(-16.5), 0.0, -SLOPE, "walk", 0, 0, 0)},
            "cart": (-2.2, 5.9, gy3(-5.9), math.pi),
            "train": [(1.13, 0.58, -0.04), (0.38, 1.08, -0.08), (-0.37, 1.58, -0.11)],
            "boxes": False, "fly": False, "bag": False},
    # S08 CASE t=27.5: courtroom medium on the employee; laptop + papers on the tables
    "S08": {"t": 27.5, "cam": ((3.12, 1.83, -1.62), (1.15, 1.3, 1.2), 38),
            "cast": {"judge": (0, 3.85, 0, 0.0, 0, "neutral", 4, 4, 0),
                     "shopper": (-1.15, -1.2, 0.02, math.pi, 0, "table", 14, 8, 0),
                     "employee": (1.15, -1.2, 0.02, math.pi, 0, "table", 8, 0, 0)},
            "boxes": False, "fly": False, "bag": False, "court": True},
    # S09 REPLAY t=34.0: courtroom, camera pushes into the PAUSED replay screen
    "S09": {"t": 34.0, "cam": ((1.08, 2.21, 3.15), (0, 2.75, -3.85), 30),
            "cast": {"judge": (0, 3.85, 0, 0.0, 0, "neutral", 4, 2, 0),
                     "shopper": (-1.15, -1.2, 0.02, math.pi, 0, "neutral", 14, 14, 0),
                     "employee": (1.15, -1.2, 0.02, math.pi, 0, "neutral", 8, 0, 0)},
            "boxes": False, "fly": False, "bag": False, "court": True},
    # S10 JUDGE t=43.0: judge close-up, gavel raised about to strike
    "S10": {"t": 43.0, "cam": ((0.33, 2.01, -0.94), (0, 1.55, -3.85), 30),
            "cast": {"judge": (0, 3.85, 0, 0.0, 0, "gavel", 2, 3, 0),
                     "shopper": (-1.15, -1.2, 0.02, math.pi, 0, "neutral", 14, 10, 0),
                     "employee": (1.15, -1.2, 0.02, math.pi, 0, "neutral", 8, 0, 0)},
            "boxes": False, "fly": False, "bag": False, "court": True},
    # S11 VERDICT t=48.5: the law blames the man who left it — shopper's hands on his head
    # camera: in front of the shopper's table, shopper foreground + judge behind
    # him at the bench. Old cam ((1.8,1.6,-2.8) -> (-1.15,1.3,-1.2)) looked at an
    # empty wall corner with the judge behind the camera (f1480 QC: no people).
    "S11": {"t": 48.5, "cam": ((-1.15, 1.6, 4.0), (-0.5, 1.2, -1.5), 35),
            "cast": {"judge": (0, 3.85, 0, 0.0, 0, "neutral", 4, 2, 0),
                     "shopper": (-1.15, -1.2, 0.02, math.pi, 0, "hands_head", 14, 10, 0),
                     "employee": (1.15, -1.2, 0.02, math.pi, 0, "neutral", 8, 0, 0)},
            "boxes": False, "fly": False, "bag": False, "court": True},
}


def apply_shot(name):
    """Pose the cast + props for one shot (runs on the live scene, after build).
    Characters not listed are hidden; the hero cart + train are repositioned."""
    spec = SHOTS[name]
    scene = bpy.context.scene
    off = COURT_OFF if spec.get("court") else Vector((0, 0, 0))
    arms = {o.name.replace("_rig", ""): o for o in bpy.data.objects if o.type == "ARMATURE"}
    bodies = {o.name.replace("_body", ""): o for o in bpy.data.objects
              if o.type == "MESH" and o.name.endswith("_body")}
    # hide everyone first, then place the listed cast (armature AND body)
    for cname in arms:
        for o in (arms[cname], bodies.get(cname)):
            if o is not None:
                o.hide_render = True
                o.hide_viewport = True
    for cname, (x, y, z, yaw, tilt, pose, spine, hx, hz) in spec["cast"].items():
        arm = arms[cname]
        arm.hide_render = False
        arm.hide_viewport = False
        body = bodies.get(cname)
        if body is not None:
            body.hide_render = False
            body.hide_viewport = False
        place(arm, x + off.x, y + off.y, z + off.z, yaw, tilt)
        pose_arms_named(arm, pose, math.degrees(yaw))
        bend(arm, spine, hx, hz)
    # gavel follows the judge
    gavel = bpy.data.objects.get("Gavel")
    if gavel is not None:
        vis = "judge" in spec["cast"]
        gavel.hide_render = not vis
        gavel.hide_viewport = not vis
    # props
    cart = bpy.data.objects.get("HeroCart")
    if cart and "cart" in spec:
        cx, cy, cz, cyaw = spec["cart"]
        cart.location = (cx, cy, cz)
        cart.rotation_euler = (-SLOPE, 0, cyaw)
        cart.hide_render = False
        cart.hide_viewport = False
    for i in range(3):
        tr = bpy.data.objects.get(f"TrainCart{i}")
        if tr is None:
            continue
        if "train" in spec:
            tx, ty, tz = spec["train"][i]
            tr.location = (tx, ty, tz)
            tr.rotation_euler = (-SLOPE, 0, -2.16)  # blender yaw = pi + three yaw (0.98)
            tr.hide_render = False
            tr.hide_viewport = False
        else:
            tr.hide_render = True
            tr.hide_viewport = True
    for o in bpy.data.objects:
        if o.name.startswith("Box") or o.name.startswith("Tape"):
            o.hide_render = not spec.get("boxes", False)
            o.hide_viewport = not spec.get("boxes", False)
    for o in (bpy.data.objects.get("Fly1"), bpy.data.objects.get("Fly2")):
        if o is not None:
            o.hide_render = not spec.get("fly", False)
            o.hide_viewport = not spec.get("fly", False)
    bag = bpy.data.objects.get("ShopperBag")
    if bag is not None:
        bag.hide_render = not spec.get("bag", False)
        bag.hide_viewport = not spec.get("bag", False)
    cam = bpy.data.objects.get(f"Cam_{name}")
    if cam is not None:
        scene.camera = cam
    log("shot", name, "t=%.1f" % spec["t"], "applied")


# ------------------------------------------------------------------ timeline + animation
# Frame ranges follow the VO word timings (cart/data/words.json, 30 fps, 52 s = 1560 f).
# Each shot's visuals match its spoken lines (§9B). animate_all() inserts the
# keyframes AFTER build(); stills (render_stills.py) never call it, so the static
# poses in SHOTS stay the source of truth for stills.
SHOT_RANGES = {
    "S01": (0, 185), "S02": (186, 267), "S03": (268, 356), "S04a": (357, 434),
    "S04b": (435, 500), "S05": (501, 602), "S06": (603, 680), "S07": (681, 771),
    "S08": (772, 884), "S09": (885, 1164), "S10": (1165, 1427), "S11": (1428, 1560),
}
SHOT_ORDER = ["S01", "S02", "S03", "S04a", "S04b", "S05", "S06", "S07",
              "S08", "S09", "S10", "S11"]
ANIM_BONES = list(D.ARM_KEY_BONES) + ["spine03", "head", "lowerarm02.L", "lowerarm02.R",
                                       "upperleg01.L", "upperleg01.R",
                                       "lowerleg01.L", "lowerleg01.R"]


def _arms():
    return {o.name.replace("_rig", ""): o for o in bpy.data.objects if o.type == "ARMATURE"}


def _kf_obj(o, frame):
    o.keyframe_insert("location", frame=frame)
    o.keyframe_insert("rotation_euler", frame=frame)


def _kf_arm(arm, frame):
    """Keyframe an armature's transform + every pose bone we ever move."""
    _kf_obj(arm, frame)
    for n in ANIM_BONES:
        pb = arm.pose.bones.get(n)
        if pb is not None:
            pb.keyframe_insert("rotation_quaternion" if pb.rotation_mode == "QUATERNION"
                               else "rotation_euler", frame=frame)
    for side in ("L", "R"):
        for f in "12345":
            for j in (1, 2, 3):
                pb = arm.pose.bones.get(f"finger{f}-{j}.{side}")
                if pb is not None:
                    pb.keyframe_insert("rotation_euler", frame=frame)
        w = arm.pose.bones.get(f"wrist.{side}")
        if w is not None:
            w.keyframe_insert("rotation_euler", frame=frame)


def _kf_cam(cam, frame, loc, tgt, rot_off=(0, 0, 0)):
    cam.location = Vector(loc)
    look_at(cam, Vector(tgt))
    cam.rotation_euler.x += rot_off[0]
    cam.rotation_euler.y += rot_off[1]
    cam.rotation_euler.z += rot_off[2]
    cam.keyframe_insert("location", frame=frame)
    cam.keyframe_insert("rotation_euler", frame=frame)


def _cam_base(name):
    """Shot camera (loc, target) in Blender coords, from the SHOTS spec."""
    spec = SHOTS[name]
    (loc, tgt, fov) = spec["cam"]
    if spec.get("cam_raw"):
        return Vector(loc), Vector(tgt)
    off = COURT_OFF if spec.get("court") else Vector((0, 0, 0))
    return P3(*loc) + off, P3(*tgt) + off


def _shot_of(frame):
    for n in SHOT_ORDER:
        f0, f1 = SHOT_RANGES[n]
        if f0 <= frame <= f1:
            return n
    return SHOT_ORDER[-1]


def _kf_visibility(frame):
    """Keyframe hide_render for every cast/prop object at its current state."""
    prop_names = ("Gavel", "HeroCart", "TrainCart0", "TrainCart1", "TrainCart2",
                  "Fly1", "Fly2", "ShopperBag")
    for o in bpy.data.objects:
        if o.type in ("LIGHT", "CAMERA"):
            continue
        if (o.name.endswith("_rig") or o.name.endswith("_body") or o.name in prop_names
                or o.name.startswith(("Box", "Tape"))):
            o.keyframe_insert("hide_render", frame=frame)


def _kf_boxes(frame):
    """Keyframe the grocery boxes at their current world pose. The boxes track
    the stranger's arms through explicit world-space keyframes, not parenting —
    parenting breaks at the S04a spill (see _spill_boxes). Call after the
    stranger is posed for the frame."""
    arm = bpy.data.objects["stranger_rig"]
    bpy.context.view_layer.update()
    for bname, local in (("BoxLower", (0, -0.40, 1.00)), ("BoxUpper", (0, -0.40, 1.22))):
        b = bpy.data.objects[bname]
        b.location = arm.matrix_world @ Vector(local)
        b.rotation_euler = arm.rotation_euler
        b.keyframe_insert("location", frame=frame)
        b.keyframe_insert("rotation_euler", frame=frame)


def _spill_boxes(f_impact):
    """Keyframe the (already unparented) boxes tumbling from the stack to the
    ground. Tapes follow their boxes (re-parented in animate_all)."""
    for bname, land, rz in (("BoxLower", (-2.6, 7.3, -0.39), 1.2),
                            ("BoxUpper", (-1.7, 7.6, -0.43), -0.9)):
        b = bpy.data.objects[bname]
        mid = (b.location + Vector(land)) / 2 + Vector((0, 0, 0.45))
        b.location = mid
        b.rotation_euler = (0, 0, rz * 0.5)
        b.keyframe_insert("location", frame=f_impact + 15)
        b.keyframe_insert("rotation_euler", frame=f_impact + 15)
        b.location = Vector(land)
        b.rotation_euler = (0.05, 0.05, rz)
        b.keyframe_insert("location", frame=f_impact + 28)
        b.keyframe_insert("rotation_euler", frame=f_impact + 28)


def _walk(arm, f0, f1, y0, y1, step=15, swing=0.26):
    """Walk a character along +Y (ground height follows the lot slope) with bob
    and an alternating thigh swing. Reads the leg bones' rest rotation first."""
    P = arm.pose.bones
    base = {n: P[n].rotation_euler.x for n in
            ("upperleg01.L", "upperleg01.R", "lowerleg01.L", "lowerleg01.R")}
    n = max(1, (f1 - f0) // step)
    for i in range(n + 1):
        f = min(f1, f0 + i * step)
        t = (f - f0) / max(1, f1 - f0)
        y = y0 + (y1 - y0) * t
        arm.location = (arm.location.x, y, -SLOPE * y + (0.03 if i % 2 else 0.0))
        s = swing if i % 2 else -swing
        P["upperleg01.L"].rotation_euler.x = base["upperleg01.L"] + s
        P["upperleg01.R"].rotation_euler.x = base["upperleg01.R"] - s
        P["lowerleg01.L"].rotation_euler.x = base["lowerleg01.L"] + max(0.0, -s) * 0.8
        P["lowerleg01.R"].rotation_euler.x = base["lowerleg01.R"] + max(0.0, s) * 0.8
        _kf_arm(arm, f)
    arm.location = (arm.location.x, y1, -SLOPE * y1)
    for bn in base:
        P[bn].rotation_euler.x = base[bn]
    _kf_arm(arm, f1)


def animate_shot(scene, name):
    """Insert keyframes for one shot's motion. Runs apply_shot(name) first to
    get the base poses, then adds motion keyframes inside the shot's range.
    bend() is incremental, so spine/head are reset to rest first — otherwise
    the bends accumulate across shots in one process."""
    f0, f1 = SHOT_RANGES[name]
    spec = SHOTS[name]
    off = COURT_OFF if spec.get("court") else Vector((0, 0, 0))
    for arm in _arms().values():
        for bn in ("spine03", "head"):
            pb = arm.pose.bones.get(bn)
            if pb is not None:
                if pb.rotation_mode == "QUATERNION":
                    pb.rotation_quaternion = (1, 0, 0, 0)
                else:
                    pb.rotation_euler = (0, 0, 0)
    apply_shot(name)
    arms = _arms()
    cart = bpy.data.objects.get("HeroCart")
    train = [bpy.data.objects.get(f"TrainCart{i}") for i in range(3)]
    cam = bpy.data.objects.get("Cam_" + name)
    _kf_visibility(f0)
    for arm in arms.values():
        _kf_arm(arm, f0)
        _kf_arm(arm, f1)
    if cart is not None:
        _kf_obj(cart, f0)
        _kf_obj(cart, f1)
    for tr in train:
        if tr is not None:
            _kf_obj(tr, f0)
            _kf_obj(tr, f1)
    if spec.get("boxes"):
        _kf_boxes(f0)
        if name != "S04a":
            _kf_boxes(f1)

    if name == "S01":
        # shopper walks away from the trunk toward the store; camera push-in
        _walk(arms["shopper"], f0, f1, -6.42, -4.4)
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, loc0 + (tgt0 - loc0) * 0.06, tgt0)

    elif name == "S02":
        # cart accelerates down the slope (quadratic ease-in) with a wobble
        y0, y1 = -7.5, 1.27
        for i in range(11):
            f = f0 + i * (f1 - f0) // 10
            t = (f - f0) / (f1 - f0)
            y = y0 + (y1 - y0) * t * t
            cart.location = (-2.2, y, -SLOPE * y)
            cart.rotation_euler = (-SLOPE, 0, math.pi + 0.03 * math.sin(i * 1.7))
            _kf_obj(cart, f)
        # camera TRACKS the rolling cart: target = the cart's real y(t) (ease-in),
        # camera dollies forward with it from the side. Old keys aimed at the
        # cart's END point, so the cart sat behind the camera for most of the
        # shot and f225 showed empty asphalt (S02 QC).
        for i in range(11):
            f = f0 + i * (f1 - f0) // 10
            t = (f - f0) / (f1 - f0)
            y = y0 + (y1 - y0) * t * t
            _kf_cam(cam, f, (1.5, y - 3.5, 1.7), (-2.2, y, 0.8))
        # shopper keeps walking; stranger notices the cart at the end
        _walk(arms["shopper"], f0, f1, -4.4, -3.2, step=20)
        st = arms["stranger"]
        bend(st, 0, 0, -20)
        _kf_arm(st, f1 - 8)
        _kf_arm(st, f1)

    elif name == "S03":
        # cart closes the last metres, still accelerating
        for f, y in ((f0, 1.27), ((f0 + f1) // 2, 3.6), (f1, 5.5)):
            cart.location = (-2.2, y, -SLOPE * y)
            cart.rotation_euler = (-SLOPE, 0, math.pi)
            _kf_obj(cart, f)
        # stranger flinches: head turns further, small step back, boxes jiggle
        st = arms["stranger"]
        bend(st, 0, 0, -11)
        st.location = (-2.2, 6.75, -SLOPE * 6.75)
        _kf_arm(st, f1 - 10)
        _kf_arm(st, f1)
        _kf_boxes(f1 - 10)
        _kf_boxes(f1)
        for nm in ("BoxLower", "BoxUpper"):
            b = bpy.data.objects[nm]
            b.rotation_euler = (0, 0, 0.05)
            b.keyframe_insert("rotation_euler", frame=f0 + 30)
            b.rotation_euler = (0, 0, -0.05)
            b.keyframe_insert("rotation_euler", frame=f0 + 55)
            b.rotation_euler = (0, 0, 0)
            b.keyframe_insert("rotation_euler", frame=f1)
        # camera: slow push-in toward the stranger
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, loc0 + (tgt0 - loc0) * 0.12, tgt0)

    elif name == "S04a":
        st = arms["stranger"]
        # cart: 5.5 -> 5.9 impact, slight rebound
        for f, y in ((f0, 5.5), (f0 + 8, 5.9), (f0 + 18, 5.75), (f1, 5.75)):
            cart.location = (-2.2, y, -SLOPE * y)
            cart.rotation_euler = (-SLOPE, 0, math.pi)
            _kf_obj(cart, f)
        # stranger: jolt at impact, then knocked flat (the S06 down pose)
        _kf_arm(st, f0)
        place(st, -2.2, 6.5, gy3(-6.5), 0.0, -SLOPE - 0.2)
        _kf_arm(st, f0 + 8)
        place(st, -2.95, 6.9, gy3(-6.4) - 0.10, 0.0, -SLOPE - 1.38)  # flat on the ground, beside the cart path
        bend(st, 25, 0, 0)
        _kf_arm(st, f0 + 25)
        _kf_arm(st, f1)
        # boxes: hold to impact, then spill
        _kf_boxes(f0)
        _kf_boxes(f0 + 8)
        _spill_boxes(f0 + 8)
        # flying groceries: hidden until impact, then arc out and drop
        for nm in ("Fly1", "Fly2"):
            o = bpy.data.objects[nm]
            o.hide_render = True
            o.hide_viewport = True
            o.keyframe_insert("hide_render", frame=f0)
            o.hide_render = False
            o.hide_viewport = False
            o.keyframe_insert("hide_render", frame=f0 + 8)
            o.location = (-2.2, 6.4, 1.35)
            o.keyframe_insert("location", frame=f0 + 8)
        fly1 = bpy.data.objects["Fly1"]
        fly1.location = (-3.9, 7.9, -0.05)
        fly1.keyframe_insert("location", frame=f0 + 28)
        fly1.location = (-3.9, 7.9, -0.47)
        fly1.keyframe_insert("location", frame=f1)
        fly2 = bpy.data.objects["Fly2"]
        fly2.location = (-0.5, 7.0, 0.01)
        fly2.keyframe_insert("location", frame=f0 + 28)
        fly2.location = (-0.5, 7.0, -0.41)
        fly2.keyframe_insert("location", frame=f1)
        # camera: push-in + 3-frame shake at impact
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f0 + 8, loc0 + (tgt0 - loc0) * 0.10, tgt0, (0.012, -0.01, 0))
        _kf_cam(cam, f0 + 11, loc0 + (tgt0 - loc0) * 0.10, tgt0, (-0.012, 0.01, 0))
        _kf_cam(cam, f0 + 14, loc0 + (tgt0 - loc0) * 0.10, tgt0)
        _kf_cam(cam, f1, loc0 + (tgt0 - loc0) * 0.10, tgt0)

    elif name == "S04b":
        # X-ray: slow push-in on the shin, fracture glow pulses
        shin = bpy.data.objects.get("Shin")
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, (0, -5002.4, -0.05), (0, -5000, -0.05))
        frac = bpy.data.materials.get("Fracture")
        if frac is not None:
            inp = frac.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
            for f, v in ((f0, 0.9), ((f0 + f1) // 2, 2.5), (f1, 0.9)):
                inp.default_value = v
                inp.keyframe_insert("default_value", frame=f)
        if shin is not None:
            for f, rz in ((f0, 0.0), ((f0 + f1) // 2, 0.08), (f1, 0.0)):
                shin.rotation_euler = (0, 0, rz)
                shin.keyframe_insert("rotation_euler", frame=f)

    elif name == "S05":
        # debate: heads turn between the tables, judge nods along
        sh, em, ju = arms["shopper"], arms["employee"], arms["judge"]
        bend(sh, 0, 0, 15)
        _kf_arm(sh, f0 + 20)
        bend(sh, 0, 0, -15)
        _kf_arm(sh, f0 + 60)
        bend(em, 0, 0, -15)
        _kf_arm(em, f0 + 60)
        bend(em, 0, 0, 15)
        _kf_arm(em, f1 - 5)
        bend(ju, 5, 0, 0)
        _kf_arm(ju, f0 + 40)
        bend(ju, -5, 0, 0)
        _kf_arm(ju, f0 + 48)
        bend(ju, 5, 0, 0)
        _kf_arm(ju, f0 + 80)
        bend(ju, -5, 0, 0)
        _kf_arm(ju, f0 + 88)
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, (loc0[0] + 0.6, loc0[1], loc0[2]), tgt0)

    elif name == "S06":
        # sign macro: slow push-in on the CART RETURN sign
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, loc0 + (tgt0 - loc0) * 0.08, tgt0)

    elif name == "S07":
        # employee pushes the train 2.2 m forward; train moves with him so the
        # hands stay on the handle (no bob here — the grip must not detach)
        em = arms["employee"]
        dx, dy = -0.83 * 2.2, 0.55 * 2.2
        x0, y0 = 1.78, 0.146
        for i in range(6):
            f = f0 + i * (f1 - f0) // 5
            t = (f - f0) / (f1 - f0)
            em.location = (x0 + dx * t, y0 + dy * t, -SLOPE * (y0 + dy * t))
            _kf_arm(em, f)
            for k, tr in enumerate(train):
                tx0, ty0, tz0 = SHOTS["S07"]["train"][k]
                tr.location = (tx0 + dx * t, ty0 + dy * t, -SLOPE * (ty0 + dy * t))
                _kf_obj(tr, f)
        em.location = (x0 + dx, y0 + dy, -SLOPE * (y0 + dy))
        _kf_arm(em, f1)
        for k, tr in enumerate(train):
            tx0, ty0, tz0 = SHOTS["S07"]["train"][k]
            tr.location = (tx0 + dx, ty0 + dy, -SLOPE * (ty0 + dy))
            _kf_obj(tr, f1)
        # camera tracks alongside
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, (loc0[0] + dx * 0.7, loc0[1] + dy * 0.7, loc0[2]),
                (tgt0[0] + dx, tgt0[1] + dy, tgt0[2]))

    elif name == "S08":
        # courtroom wide: judge looks between the tables, employee shifts
        ju, em = arms["judge"], arms["employee"]
        bend(ju, 0, 0, 10)
        _kf_arm(ju, f0 + 30)
        bend(ju, 0, 0, -10)
        _kf_arm(ju, f0 + 60)
        em.location = Vector((1.15, -1.1, 0.02)) + off
        _kf_arm(em, f0 + 50)
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, (loc0[0] + 0.4, loc0[1], loc0[2]), tgt0)

    elif name == "S09":
        # replay: camera pushes into the screen while the judge watches
        ju, sh = arms["judge"], arms["shopper"]
        bend(ju, 3, 0, 0)
        _kf_arm(ju, f0 + 60)
        bend(sh, 8, 0, 0)
        _kf_arm(sh, f0 + 120)
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, loc0 + (tgt0 - loc0) * 0.35, tgt0)

    elif name == "S10":
        # gavel strike: raised until f1395, down FAST at f1405, small rebound
        ju = arms["judge"]
        strike = 1405
        _kf_arm(ju, 1395)  # still raised
        P = ju.pose.bones
        # strike DOWN: arm forward to just above the bench top, gavel landing on
        # the block. Old (15,10) hung the arm straight down BELOW the bench top,
        # so the strike was hidden behind the bench (f1405c QC).
        up, fa = D.arm_dirs(0.0, 0, 12, 80, 5, -1)
        D.aim(ju, P["upperarm01.R"], up)
        D.aim(ju, P["upperarm02.R"], up)
        D.aim(ju, P["lowerarm01.R"], fa)
        _kf_arm(ju, strike)
        # rebound: arm bounces back up toward the raised pose (was (35,20),
        # which is LOWER than the new strike pose and read as dropping further)
        up, fa = D.arm_dirs(0.0, 0, 12, 100, 15, -1)
        D.aim(ju, P["upperarm01.R"], up)
        D.aim(ju, P["upperarm02.R"], up)
        D.aim(ju, P["lowerarm01.R"], fa)
        _kf_arm(ju, strike + 10)
        bend(ju, 6, 0, 0)
        _kf_arm(ju, strike + 12)
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, loc0 + (tgt0 - loc0) * 0.08, tgt0)

    elif name == "S11":
        # verdict: shopper's arms rise to his head over ~27 frames
        sh, ju = arms["shopper"], arms["judge"]
        pose_arms_named(sh, "neutral", 180.0)
        _kf_arm(sh, f0)
        pose_arms_named(sh, "hands_head", 180.0)
        _kf_arm(sh, f0 + 27)
        _kf_arm(sh, f1)
        bend(ju, 0, 0, -10)
        _kf_arm(ju, f0 + 50)
        loc0, tgt0 = _cam_base(name)
        _kf_cam(cam, f0, loc0, tgt0)
        _kf_cam(cam, f1, loc0 + (tgt0 - loc0) * 0.10, tgt0)


def animate_all(scene):
    """Keyframe the full 52 s timeline (1560 frames) so any chunk render gets
    animated frames. Call after build(); stills (render_stills.py) do not call it.
    Boxes are unparented here (world-space keyframes from now on) and the tapes
    are re-parented to their boxes so they follow the spill."""
    log("animating full timeline...")
    bpy.context.view_layer.update()
    for bname, tname in (("BoxLower", "TapeLower"), ("BoxUpper", "TapeUpper")):
        b = bpy.data.objects[bname]
        t = bpy.data.objects[tname]
        mw = b.matrix_world.copy()
        b.parent = None
        b.matrix_world = mw
        mw = t.matrix_world.copy()
        t.parent = b
        t.matrix_parent_inverse = b.matrix_world.inverted()
        t.matrix_world = mw
    for m in list(scene.timeline_markers):
        scene.timeline_markers.remove(m)
    for name in SHOT_ORDER:
        f0, _ = SHOT_RANGES[name]
        m = scene.timeline_markers.new("SHOT_" + name, frame=max(1, f0))
        m.camera = bpy.data.objects.get("Cam_" + name)
    for name in SHOT_ORDER:
        animate_shot(scene, name)
    scene.frame_set(0)
    log("ANIMATION DONE — %d shots, frames 0-1560" % len(SHOT_ORDER))


# ------------------------------------------------------------------ build()
def build(profile=None, fps=FPS, use_hdri=True, hdri_id="mall_parking_lot", animate=False):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 1080
    scene.render.resolution_y = 1920
    scene.render.fps = fps
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    setup_hdri(scene, hdri_id=hdri_id, use_hdri=use_hdri)
    setup_sun(scene, energy=3.0)
    build_lot(scene)
    build_court(scene)
    build_xray(scene)
    # hero cart + train (placed per shot)
    hero = make_cart("HeroCart", detail=True)
    hero.name = "HeroCart"
    for i in range(3):
        tr = make_cart(f"TrainCart{i}", detail=False)
        tr.name = f"TrainCart{i}"
        tr.hide_render = True
        tr.hide_viewport = True
    # flying groceries (S04a only)
    for nm, (x, y, z) in (("Fly1", (-3.9, 7.9, gy3(-7.9) + 0.5)),
                          ("Fly2", (-0.5, 7.0, gy3(-7.0) + 0.5))):
        o = box(nm, (x, y, z), (0.2, 0.14, 0.16),
                mat_principled(nm, (0.91, 0.53, 0.18), rough=0.7), bevel=0.01)
        o.hide_render = True
        o.hide_viewport = True
    # cast
    bodies = {}
    for cname in CAST:
        body, arm = make_human(cname, scene)
        bodies[cname] = (body, arm)
        arm.hide_render = True
        arm.hide_viewport = True
        body.hide_render = True
        body.hide_viewport = True
    attach_boxes(bodies["stranger"][1])
    attach_bag(bodies["shopper"][1])
    attach_gavel(bodies["judge"][1])
    # shot cameras (court shots offset to the courtroom set; S04b uses raw Blender coords)
    for sname, spec in SHOTS.items():
        (loc, tgt, fov) = spec["cam"]
        if spec.get("cam_raw"):
            cam_d = bpy.data.cameras.new(f"Cam_{sname}")
            cam_d.lens = lens_for_fov(fov)
            cam_d.sensor_fit = "VERTICAL"
            cam_d.clip_end = 500
            cam = bpy.data.objects.new(f"Cam_{sname}", cam_d)
            bpy.context.scene.collection.objects.link(cam)
            cam.location = Vector(loc)
            look_at(cam, Vector(tgt))
        else:
            off = COURT_OFF if spec.get("court") else Vector((0, 0, 0))
            cam = make_camera(f"Cam_{sname}", loc, tgt, fov, off)
        log("camera", sname, "lens %.1fmm" % cam.data.lens,
            "loc", tuple(round(v, 2) for v in cam.location))
    scene.camera = bpy.data.objects["Cam_S01"]
    if animate:
        animate_all(scene)
    log("BUILD DONE in %.1fs — objects: %d" % (time.time() - t0, len(bpy.data.objects)))
    return scene


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    out = None
    use_hdri = True
    hdri_id = "mall_parking_lot"
    animate = False
    i = 0
    while i < len(argv):
        if argv[i] == "--out" and i + 1 < len(argv):
            out = argv[i + 1]
            i += 2
        elif argv[i] == "--no-hdri":
            use_hdri = False
            i += 1
        elif argv[i] == "--hdri-id" and i + 1 < len(argv):
            hdri_id = argv[i + 1]
            i += 2
        elif argv[i] == "--animate":
            animate = True
            i += 1
        else:
            i += 1
    build(use_hdri=use_hdri, hdri_id=hdri_id, animate=animate)
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=out)
        log("saved", out)
    log("PORT BUILD FINISHED")


if __name__ == "__main__":
    main()
