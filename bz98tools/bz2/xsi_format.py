# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Battlezone II XSI (Softimage dotXSI 1.0/3.0 text) reader and writer.

This module does not import bpy. It provides:

* a tolerant character-level tokenizer with two scanning modes (block headers
  and data words), both limited to ``TOKEN_BUDGET`` characters per scan;
* a parser that builds an in-memory :class:`Document` (frames, meshes,
  materials, animation keys, envelopes, point lights and cameras);
* a writer that renders a :class:`Document` in the fixed text layout used by
  the Battlezone II toolchain (tab indentation, ``%f`` floats).

Entry points: :func:`read_xsi`, :func:`parse_xsi_text`, :func:`write_xsi` and
:func:`format_xsi`. Template-name patterns (``P_*`` constants) can be put in a
skip set to make the parser ignore those blocks silently.
"""

import locale
import re

__all__ = [
    "XSIParseError", "Document", "Frame", "Mesh", "Material", "KeyBlock",
    "Envelope", "PointLight", "Camera", "read_xsi", "parse_xsi_text",
    "write_xsi", "format_xsi", "clean_name", "sanitize_name",
    "DEFAULT_SKIP", "TOKEN_BUDGET",
]

TOKEN_BUDGET = 128
MAX_RENAME_ATTEMPTS = 9999

KEY_QUATERNION = 0
KEY_SCALE = 1
KEY_TRANSLATION = 2
KEY_EULER = 3
KEY_SIZES = {KEY_QUATERNION: 4, KEY_SCALE: 3, KEY_TRANSLATION: 3, KEY_EULER: 3}

DEFAULT_DIFFUSE = (0.7, 0.7, 0.7, 1.0)
DEFAULT_SPECULAR = (0.35, 0.35, 0.35)
DEFAULT_EMISSIVE = (0.0, 0.0, 0.0)
DEFAULT_AMBIENT = (0.5, 0.5, 0.5)
DEFAULT_HARDNESS = 200.0
DEFAULT_SHADING = 2


# ---------------------------------------------------------------------------
# Template name patterns (case-insensitive prefix tests)
# ---------------------------------------------------------------------------

def _pat(expr):
    return re.compile(expr, re.IGNORECASE)


P_FRAME = _pat(r"(SI_)?Frame")
P_TRANSFORM = _pat(r"(SI_)?(Frame)?(Transform)?Matrix")
P_POSE = _pat(r"(SI_)?(Frame)?Base(Pose)?Matrix")
P_MESH = _pat(r"(SI_)?Mesh")
P_MATLIST = _pat(r"(SI_)?(Mesh)?MaterialList")
P_MATERIAL = _pat(r"(SI_)?(Mesh)?Material")
P_TEXTURE = _pat(r"(SI_)?Texture")
P_NORMALS = _pat(r"(SI_)?(Mesh)?Normals")
P_VCOLORS = _pat(r"(SI_)?(Mesh)?VertexColors")
P_UV = _pat(r"(SI_)?(Mesh)?TextureCoords")
P_ANIMSET = _pat(r"(SI_)?AnimationSet")
P_ANIM = _pat(r"(SI_)?Animation")
P_ANIMKEY = _pat(r"(SI_)?AnimationKey")
P_ENVLIST = _pat(r"(SI_)?EnvelopeList")
P_ENVELOPE = _pat(r"(SI_)?Envelope")
P_LIGHT = _pat(r"(SI_)?Light")
P_CAMERA = _pat(r"(SI_)?Camera")
P_JUNK = _pat(r"(SI_)?(Fog|Ambience|Angle|Coord.+|AnimationParam.+)")

DEFAULT_SKIP = (P_JUNK,)


def _matches(pattern, block_type):
    # A block opened with no type word has type None. The original crashes on
    # it (type error); here it simply matches nothing and is skipped as an
    # unknown block (deviation D-12).
    if block_type is None:
        return False
    return pattern.match(block_type) is not None


# ---------------------------------------------------------------------------
# Errors and data model
# ---------------------------------------------------------------------------

class XSIParseError(Exception):
    """A fatal XSI parse error (message carries the file position if known)."""


def _seq_type(values, default_type):
    return type(values) if isinstance(values, (list, tuple)) else default_type


class Material:
    """One XSI material. Equality compares every value (sequence types too)."""

    __slots__ = ("diffuse", "hardness", "specular", "emissive", "ambient",
                 "shading_type", "texture")

    def __init__(self, diffuse=DEFAULT_DIFFUSE, hardness=DEFAULT_HARDNESS,
                 specular=DEFAULT_SPECULAR, emissive=DEFAULT_EMISSIVE,
                 ambient=DEFAULT_AMBIENT, shading_type=DEFAULT_SHADING,
                 texture=None):
        if len(diffuse) == 3:
            if isinstance(diffuse, tuple):
                diffuse = diffuse + (1.0,)
            else:
                diffuse = list(diffuse) + [1.0]
        elif len(diffuse) != 4:
            raise TypeError("Material Diffuse color must be RGB or RGBA.")
        if len(specular) != 3:
            raise TypeError("Material Specular color must be RGB.")
        if len(emissive) != 3:
            raise TypeError("Material Emissive color must be RGB.")
        if len(ambient) != 3:
            raise TypeError("Material Ambient color must be RGB.")
        self.diffuse = diffuse
        self.hardness = hardness
        self.specular = specular
        self.emissive = emissive
        self.ambient = ambient
        self.shading_type = shading_type
        self.texture = texture

    def _key(self):
        return (self.texture, self.diffuse, self.hardness, self.specular,
                self.ambient, self.emissive, self.shading_type)

    def __eq__(self, other):
        if not isinstance(other, Material):
            return NotImplemented
        return self._key() == other._key()

    def __ne__(self, other):
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    __hash__ = None

    def __repr__(self):
        return ("Material(diffuse=%r, hardness=%r, specular=%r, emissive=%r, "
                "ambient=%r, shading_type=%r, texture=%r)" % (
                    self.diffuse, self.hardness, self.specular, self.emissive,
                    self.ambient, self.shading_type, self.texture))


class Mesh:
    def __init__(self, name=None):
        self.name = name
        self.vertices = []
        self.faces = []
        self.normals = []
        self.normal_faces = []
        self.uvs = []
        self.uv_faces = []
        self.colors = []
        self.color_faces = []
        self.face_materials = []

    def unique_materials(self):
        """Return (per-face index list, unique materials in first-seen order)."""
        unique = []
        indices = []
        for mat in self.face_materials:
            for i, known in enumerate(unique):
                if known is mat or known == mat:
                    indices.append(i)
                    break
            else:
                indices.append(len(unique))
                unique.append(mat)
        return indices, unique


class KeyBlock:
    def __init__(self, key_type, keys=None):
        self.key_type = key_type
        self.keys = keys if keys is not None else []  # [(frame, values)]

    def __repr__(self):
        return "KeyBlock(%r, %r)" % (self.key_type, self.keys)


class Envelope:
    def __init__(self, bone, weights=None):
        self.bone = bone
        self.weights = weights if weights is not None else []  # [(vi, pct)]


class Frame:
    def __init__(self, name, parent=None):
        self.name = name
        self.is_bone = False
        self.transform = None  # 4 rows of 4 floats
        self.pose = None
        self.mesh = None
        self.parent = parent
        self.children = []
        self.key_blocks = []
        self.envelopes = []

    def walk(self):
        """Depth-first pre-order: this frame, then its descendants."""
        yield self
        for child in self.children:
            yield from child.walk()

    def key_range(self):
        frames = [key[0] for block in self.key_blocks for key in block.keys]
        if not frames:
            return None
        return min(frames), max(frames)

    def chained_name(self, delimiter="/"):
        names = []
        frame = self
        while frame is not None:
            names.append(frame.name)
            frame = frame.parent
        return delimiter.join(reversed(names))

    def __repr__(self):
        return "Frame(%r)" % (self.name,)


def _translation_rows(position):
    x, y, z = position
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0],
            [x, y, z, 1.0]]


class PointLight:
    def __init__(self, name, color=(1.0, 1.0, 1.0), position=(0.0, 0.0, 0.0)):
        self.name = name
        self.color = color
        self.position = position
        self.transform = _translation_rows(position)


class Camera:
    def __init__(self, name, position=(0.0, 0.0, 0.0), target=(0.0, 0.0, 0.0),
                 roll=0.0, near=0.001, far=1000.0):
        self.name = name
        self.position = position
        self.target_position = target
        self.roll = roll
        self.near = near
        self.far = far
        self.transform = _translation_rows(position)
        self.target = _translation_rows(target)


class Document:
    def __init__(self):
        self.frames = []        # root frames
        self.frame_map = {}     # name -> Frame (all frames)
        self.lights = []
        self.cameras = []

    def walk(self):
        for root in self.frames:
            yield from root.walk()

    def animated_frames(self):
        return [frame for frame in self.walk() if frame.key_blocks]

    def skinned_frames(self):
        return [frame for frame in self.walk() if frame.envelopes]

    def envelope_count(self):
        return sum(len(frame.envelopes) for frame in self.walk())

    def add_frame(self, name, parent=None):
        frame = Frame(name, parent)
        self.frame_map[name] = frame
        if parent is None:
            self.frames.append(frame)
        else:
            parent.children.append(frame)
        return frame


# ---------------------------------------------------------------------------
# Name helpers
# ---------------------------------------------------------------------------

def clean_name(name):
    if name.startswith("{") and name.endswith("}") and len(name) >= 2:
        name = name[1:-1]
    lowered = name.lower()
    if lowered.startswith("frm-"):
        return name[4:]
    if lowered.startswith("anim-"):
        return name[5:]
    if not name:
        return "unnamed"
    return name


_SANITIZE_RE = re.compile(r"[^A-Za-z0-9_\-]")


def sanitize_name(name):
    if not name:
        name = "unnamed"
    return _SANITIZE_RE.sub("_", name)


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------

def _int_float(word):
    return int(float(word))


_int_float.__name__ = "int_float"

_HEADER_SEPARATORS = " \t\n"
_DATA_DELIMITERS = " \t\n,;"


class _Reader:
    def __init__(self, text, log_name):
        self.text = text
        self.length = len(text)
        self.index = 0
        self.line = 1
        self.column = 1
        self.log_name = log_name

    # -- position -----------------------------------------------------------
    def position(self, message):
        return "%s:%d:%d:%s" % (self.log_name, self.line, self.column, message)

    def error(self, message):
        return XSIParseError(self.position(message))

    def warn(self, message):
        print(self.position(message))

    # -- character access -----------------------------------------------------
    def _advance(self, ch):
        if ch == "\r":
            return
        if ch == "\n":
            self.line += 1
            self.column = 1
        else:
            self.column += 1

    def header_scan(self):
        """Return (block_type, params) for the next child, or None at '}'/EOF."""
        words = []
        word = []
        count = 0
        text = self.text
        while self.index < self.length:
            count += 1
            if count > TOKEN_BUDGET:
                raise self.error("Single Data Word Exceeded %d" % TOKEN_BUDGET)
            ch = text[self.index]
            self.index += 1
            self._advance(ch)
            if ch == "\r":
                continue
            if ch in _HEADER_SEPARATORS or ch == "{" or ch == "}":
                if word:
                    words.append("".join(word))
                    word = []
                if ch == "{":
                    if not words:
                        return (None, [])
                    return (words[0], words[1:])
                if ch == "}":
                    return None
                continue
            if not word and (ch == "," or ch == ";"):
                continue
            word.append(ch)
        return None

    def data_word(self):
        """Return the next data token, or None at end of file."""
        word = []
        count = 0
        text = self.text
        quote = None
        started = False
        while self.index < self.length:
            count += 1
            if count > TOKEN_BUDGET:
                raise self.error("Single Data Word Exceeded %d" % TOKEN_BUDGET)
            ch = text[self.index]
            self.index += 1
            if quote is not None:
                if ch == "\n" or ch == "\r":
                    continue
                self.column += 1
                if ch == quote:
                    return "".join(word)
                word.append(ch)
                continue
            self._advance(ch)
            if ch == "\r":
                continue
            if ch in _DATA_DELIMITERS:
                if started:
                    return "".join(word)
                continue
            if ch == "'" or ch == '"':
                quote = ch
                started = True
                continue
            started = True
            word.append(ch)
        return None

    def read(self, converter):
        word = self.data_word()
        if word is None:
            raise self.error("Unexpected EOF")
        if converter is str:
            return word
        try:
            return converter(word)
        except (ValueError, OverflowError):
            raise self.error("Expected %s, got %r" % (converter.__name__, word))

    def read_float(self):
        return self.read(float)

    def read_int(self):
        return self.read(int)

    def read_intish(self):
        return self.read(_int_float)

    def read_str(self):
        return self.read(str)

    def read_floats(self, count):
        return [self.read(float) for _ in range(count)]

    def skip_block(self):
        depth = 1
        while depth > 0:
            word = self.data_word()
            if word is None:
                return
            if word == "{":
                depth += 1
            elif word == "}":
                depth -= 1


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

_HEADER_WORDS = ["xsi", "0101txt", "0032"]


class _Parser:
    def __init__(self, reader, skip):
        self.r = reader
        self.skip = tuple(skip)
        self.doc = Document()

    def _skipped(self, block_type):
        return any(_matches(p, block_type) for p in self.skip)

    def _children(self):
        while True:
            header = self.r.header_scan()
            if header is None:
                return
            yield header

    def _unknown(self, message):
        self.r.warn(message)
        self.r.skip_block()

    # -- document --------------------------------------------------------------
    def parse(self):
        r = self.r
        words = [r.read_str() for _ in range(3)]
        joined = " ".join(words)
        if joined.lower().split() != _HEADER_WORDS:
            raise r.error("Invalid XSI Header %r" % joined)
        for block_type, params in self._children():
            self._top_child(block_type, params)
        return self.doc

    def _top_child(self, block_type, params):
        if self._skipped(block_type):
            self.r.skip_block()
        elif _matches(P_LIGHT, block_type):
            self._light(params)
        elif _matches(P_CAMERA, block_type):
            self._camera(params)
        elif _matches(P_FRAME, block_type):
            self._frame(params, None)
        elif _matches(P_ANIMSET, block_type):
            self._animation_set()
        elif _matches(P_ENVLIST, block_type):
            self._envelope_list()
        else:
            self._unknown("Unknown Block %r In XSI" % (block_type,))

    # -- frames -----------------------------------------------------------------
    def _unique_name(self, name):
        attempts = 0
        while name in self.doc.frame_map:
            if attempts >= MAX_RENAME_ATTEMPTS:
                raise XSIParseError("Failed To Generate Unique Frame Name")
            self.r.warn("Duplicate Frame %r Renamed" % (name,))
            name += "_"
            attempts += 1
        return name

    def _frame(self, params, parent):
        name = clean_name(params[0]) if params else "unnamed"
        name = self._unique_name(name)
        frame = self.doc.add_frame(name, parent)
        for block_type, child_params in self._children():
            if self._skipped(block_type):
                self.r.skip_block()
            elif _matches(P_TRANSFORM, block_type):
                frame.transform = self._matrix()
            elif _matches(P_POSE, block_type):
                frame.pose = self._matrix()
            elif _matches(P_MESH, block_type):
                frame.mesh = self._mesh()
            elif _matches(P_FRAME, block_type):
                self._frame(child_params, frame)
            elif _matches(P_ANIMSET, block_type):
                self._animation_set()
            elif _matches(P_ENVLIST, block_type):
                self._envelope_list()
            else:
                self._unknown("Unknown Block %r In Frame %r" % (block_type, frame.name))
        return frame

    def _matrix(self):
        values = self.r.read_floats(16)
        self.r.skip_block()
        return [values[0:4], values[4:8], values[8:12], values[12:16]]

    # -- meshes -----------------------------------------------------------------
    def _mesh(self):
        r = self.r
        mesh = Mesh()
        count = r.read_intish()
        mesh.vertices = [r.read_floats(3) for _ in range(count)]
        count = r.read_intish()
        faces = []
        for _ in range(count):
            n = r.read_int()
            faces.append([r.read_int() for _ in range(n)])
        mesh.faces = faces
        for block_type, params in self._children():
            if self._skipped(block_type):
                r.skip_block()
            elif _matches(P_MATLIST, block_type):
                self._material_list(mesh)
            elif _matches(P_NORMALS, block_type):
                mesh.normals, mesh.normal_faces = self._indexed_vectors(3)
            elif _matches(P_UV, block_type):
                mesh.uvs, mesh.uv_faces = self._indexed_vectors(2)
            elif _matches(P_VCOLORS, block_type):
                mesh.colors, mesh.color_faces = self._indexed_vectors(4)
            else:
                self._unknown("Unknown Block %r In Mesh" % (block_type,))
        return mesh

    def _indexed_vectors(self, size):
        r = self.r
        count = r.read_intish()
        vectors = [r.read_floats(size) for _ in range(count)]
        count = r.read_intish()
        faces = []
        for _ in range(count):
            r.read_int()  # face index, unused
            n = r.read_int()
            faces.append([r.read_int() for _ in range(n)])
        r.skip_block()
        return vectors, faces

    def _material_list(self, mesh):
        r = self.r
        material_count = r.read_intish()
        index_count = r.read_intish()
        indices = [r.read_int() for _ in range(index_count)]
        materials = []
        for block_type, params in self._children():
            if self._skipped(block_type):
                r.skip_block()
            elif _matches(P_MATERIAL, block_type):
                try:
                    materials.append(self._material())
                except XSIParseError:
                    print("Invalid material (index %d) in mesh %s, using default."
                          % (len(materials), mesh.name))
                    materials.append(Material())
            else:
                self._unknown("Unknown Block %r In Mesh Material List" % (block_type,))
        while len(materials) < material_count:
            r.warn("Missing Material %d in Mesh Material List" % len(materials))
            materials.append(Material())
        face_materials = []
        for index in indices:
            try:
                face_materials.append(materials[index])
            except IndexError:
                # The original aborts the import here (D-10); use a default.
                r.warn("Invalid Material Index %d In Mesh Material List" % index)
                face_materials.append(Material())
        mesh.face_materials = face_materials

    def _material(self):
        r = self.r
        diffuse = r.read_floats(4)
        hardness = r.read_float()
        specular = r.read_floats(3)
        emissive = r.read_floats(3)
        shading = r.read_intish()
        ambient = r.read_floats(3)
        texture = None
        for block_type, params in self._children():
            if self._skipped(block_type):
                r.skip_block()
            elif _matches(P_TEXTURE, block_type):
                texture = r.read_str()
                r.skip_block()
            else:
                print("Unknown Block In Material %r" % (block_type,))
                r.skip_block()
        return Material(diffuse, hardness, specular, emissive, ambient, shading, texture)

    # -- animation ----------------------------------------------------------------
    def _animation_set(self):
        for block_type, params in self._children():
            if self._skipped(block_type):
                self.r.skip_block()
            elif _matches(P_ANIM, block_type):
                self._animation(params)
            else:
                self._unknown("Unknown Block %r In Animation Set" % (block_type,))

    def _animation(self, params):
        r = self.r
        anim_name = clean_name(params[0]) if params else "unnamed"
        frame_name = clean_name(r.read_str())
        frame = self.doc.frame_map.get(frame_name)
        if frame is None:
            r.warn("Invalid Frame %r Referenced By Animation %r" % (frame_name, anim_name))
            r.skip_block()
            return
        for block_type, child_params in self._children():
            if self._skipped(block_type):
                r.skip_block()
            elif _matches(P_ANIMKEY, block_type):
                block = self._animation_key()
                if block is not None:
                    frame.key_blocks.append(block)
            else:
                self._unknown("Unknown Block %r In Animation %r" % (block_type, anim_name))

    def _animation_key(self):
        r = self.r
        key_type = r.read_intish()
        if key_type not in KEY_SIZES:
            r.warn("Invalid Animation Key Type %d" % key_type)
            r.skip_block()
            return None
        size = KEY_SIZES[key_type]
        count = r.read_intish()
        keys = []
        for _ in range(count):
            frame_number = r.read_intish()
            value_count = r.read_int()
            if value_count != size:
                r.warn("Incorrect Vector Size")
                r.skip_block()
                return None
            keys.append((frame_number, r.read_floats(value_count)))
        r.skip_block()
        return KeyBlock(key_type, keys)

    # -- envelopes -----------------------------------------------------------------
    def _envelope_list(self):
        r = self.r
        remaining = r.read_intish()
        for block_type, params in self._children():
            if self._skipped(block_type):
                r.skip_block()
            elif _matches(P_ENVELOPE, block_type):
                self._envelope()
                remaining -= 1
            else:
                self._unknown("Unknown Block %r In Envelope List" % (block_type,))
        if remaining != 0:
            print("Envelope Count Mismatch In Envelope List")

    def _envelope(self):
        r = self.r
        mesh_name = clean_name(r.read_str())
        bone_name = clean_name(r.read_str())
        mesh_frame = self.doc.frame_map.get(mesh_name)
        bone_frame = self.doc.frame_map.get(bone_name)
        if mesh_frame is None:
            r.warn("Invalid Frame %r Used By Envelope For Bone %r" % (mesh_name, bone_name))
        if bone_frame is None:
            r.warn("Invalid Bone %r Used By Envelope For Frame %r" % (bone_name, mesh_name))
        if mesh_frame is None or bone_frame is None:
            r.skip_block()
            return
        count = r.read_intish()
        weights = []
        for _ in range(count):
            vertex = r.read_int()
            weights.append((vertex, r.read_float()))
        r.skip_block()
        bone_frame.is_bone = True
        mesh_frame.envelopes.append(Envelope(bone_frame, weights))

    # -- lights / cameras -------------------------------------------------------------
    def _light(self, params):
        r = self.r
        name = clean_name(params[0]) if params else "unnamed"
        light_type = r.read_intish()
        if light_type == 0:
            color = r.read_floats(3)
            position = r.read_floats(3)
            self.doc.lights.append(PointLight(name, color, position))
        r.skip_block()

    def _camera(self, params):
        r = self.r
        name = clean_name(params[0]) if params else "unnamed"
        position = r.read_floats(3)
        target = r.read_floats(3)
        roll = r.read_float()
        near = r.read_float()
        far = r.read_float()
        r.skip_block()
        self.doc.cameras.append(Camera(name, position, target, roll, near, far))


def read_text_file(path):
    """Read a text file like the original (platform encoding, universal
    newlines), falling back to Latin-1 when the bytes do not decode (D-27)."""
    encoding = locale.getpreferredencoding(False)
    try:
        with open(path, "r", encoding=encoding, newline=None) as handle:
            return handle.read()
    except UnicodeDecodeError:
        with open(path, "r", encoding="latin-1", newline=None) as handle:
            return handle.read()


def parse_xsi_text(text, log_name="<string>", skip=DEFAULT_SKIP):
    """Parse XSI text. Newlines should already be normalised to '\\n'."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _Parser(_Reader(text, log_name), skip).parse()


def read_xsi(path, skip=DEFAULT_SKIP):
    return parse_xsi_text(read_text_file(path), path, skip)


# ---------------------------------------------------------------------------
# Writer
# ---------------------------------------------------------------------------

class _Writer:
    def __init__(self):
        self.lines = []

    def line(self, depth, text):
        self.lines.append("\t" * depth + text + "\n")

    def blank(self):
        self.lines.append("\n")

    # -- pieces -----------------------------------------------------------------
    def matrix(self, depth, name, rows):
        self.line(depth, name + " {")
        rows = list(rows)
        for i, row in enumerate(rows):
            text = ",".join("%f" % v for v in row)
            self.line(depth + 1, text + (";;" if i == len(rows) - 1 else ","))
        self.line(depth, "}")

    def vector_list(self, depth, vectors):
        self.line(depth, "%d;" % len(vectors))
        last = len(vectors) - 1
        for i, vec in enumerate(vectors):
            text = "".join("%f;" % v for v in vec)
            self.line(depth, text + ("," if i < last else ";"))

    def indexed_faces(self, depth, faces):
        self.line(depth, "%d;" % len(faces))
        last = len(faces) - 1
        for k, face in enumerate(faces):
            text = "%d;%d;%s;" % (k, len(face), ",".join("%d" % i for i in face))
            self.line(depth, text + ("," if k < last else ";"))

    def material(self, depth, mat):
        self.line(depth, "SI_Material {")
        d = depth + 1
        self.line(d, "".join("%f;" % v for v in mat.diffuse) + ";")
        self.line(d, "%f;" % mat.hardness)
        self.line(d, "".join("%f;" % v for v in mat.specular) + ";")
        self.line(d, "".join("%f;" % v for v in mat.emissive) + ";")
        self.line(d, "%d;" % mat.shading_type)
        self.line(d, "".join("%f;" % v for v in mat.ambient) + ";")
        if isinstance(mat.texture, str) and mat.texture:
            self.line(d, "SI_Texture2D {")
            self.line(d + 1, '"%s";' % mat.texture)
            self.line(d, "}")
        self.line(depth, "}")

    def mesh(self, depth, mesh, frame_name):
        name = mesh.name if mesh.name else frame_name
        self.line(depth, "Mesh %s {" % sanitize_name(name))
        d = depth + 1
        if mesh.vertices:
            self.vector_list(d, mesh.vertices)
            faces = mesh.faces
            if faces:
                self.line(d, "%d;" % len(faces))
                last = len(faces) - 1
                for k, face in enumerate(faces):
                    text = "%d;%s;" % (len(face), ",".join("%d" % i for i in face))
                    self.line(d, text + ("," if k < last else ";"))
            if mesh.face_materials and faces:
                indices, unique = mesh.unique_materials()
                self.line(d, "MeshMaterialList {")
                self.line(d + 1, "%d;" % len(unique))
                self.line(d + 1, "%d;" % len(faces))
                last = len(indices) - 1
                for k, index in enumerate(indices):
                    self.line(d + 1, "%d%s" % (index, "," if k < last else ";"))
                for mat in unique:
                    self.material(d + 1, mat)
                self.line(d, "}")
            if mesh.normals:
                self.line(d, "SI_MeshNormals {")
                self.vector_list(d + 1, mesh.normals)
                if mesh.normal_faces:
                    self.indexed_faces(d + 1, mesh.normal_faces)
                self.line(d, "}")
            if mesh.uvs:
                self.line(d, "SI_MeshTextureCoords {")
                self.vector_list(d + 1, mesh.uvs)
                if mesh.uv_faces:
                    self.indexed_faces(d + 1, mesh.uv_faces)
                self.line(d, "}")
            if mesh.colors and mesh.color_faces:
                self.line(d, "SI_MeshVertexColors {")
                self.vector_list(d + 1, mesh.colors)
                self.indexed_faces(d + 1, mesh.color_faces)
                self.line(d, "}")
        self.line(depth, "}")

    def frame(self, depth, frame):
        name = sanitize_name(frame.name)
        self.line(depth, "Frame frm-%s {" % name)
        if frame.transform is not None:
            self.matrix(depth + 1, "FrameTransformMatrix", frame.transform)
        if frame.pose is not None:
            self.matrix(depth + 1, "SI_FrameBasePoseMatrix", frame.pose)
        if frame.mesh is not None:
            self.mesh(depth + 1, frame.mesh, frame.name)
        for child in frame.children:
            self.frame(depth + 1, child)
        self.line(depth, "}")

    def animation(self, depth, frame):
        name = sanitize_name(frame.name)
        self.line(depth, "Animation anim-%s {" % name)
        d = depth + 1
        self.line(d, "{frm-%s}" % name)
        for block in frame.key_blocks:
            self.line(d, "SI_AnimationKey {")
            self.line(d + 1, "%d;" % block.key_type)
            self.line(d + 1, "%d;" % len(block.keys))
            last = len(block.keys) - 1
            for k, (frame_number, values) in enumerate(block.keys):
                text = "%d;%d;%s;" % (frame_number, len(values),
                                      "".join("%f;" % v for v in values))
                self.line(d + 1, text + ("," if k < last else ";"))
            self.line(d, "}")
        self.line(depth, "}")

    def envelope(self, depth, mesh_frame, envelope):
        self.line(depth, "SI_Envelope {")
        d = depth + 1
        self.line(d, '"frm-%s";' % sanitize_name(mesh_frame.name))
        self.line(d, '"frm-%s";' % sanitize_name(envelope.bone.name))
        self.line(d, "%d;" % len(envelope.weights))
        last = len(envelope.weights) - 1
        for k, (vertex, weight) in enumerate(envelope.weights):
            self.line(d, "%d;%f;%s" % (vertex, weight, "," if k < last else ";"))
        self.line(depth, "}")

    def document(self, doc):
        self.line(0, "xsi 0101txt 0032")
        self.blank()
        self.line(0, "SI_CoordinateSystem coord {")
        for value in (1, 0, 1, 0, 2, 5):
            self.line(1, "%d;" % value)
        self.line(0, "}")
        for root in doc.frames:
            self.blank()
            self.frame(0, root)
        animated = doc.animated_frames()
        if animated:
            self.blank()
            self.line(0, "AnimationSet {")
            for frame in animated:
                self.animation(1, frame)
            self.line(0, "}")
        skinned = doc.skinned_frames()
        if skinned:
            self.blank()
            self.line(0, "SI_EnvelopeList {")
            self.line(1, "%d;" % doc.envelope_count())
            for frame in skinned:
                for envelope in frame.envelopes:
                    self.envelope(1, frame, envelope)
            self.line(0, "}")
        return "".join(self.lines)


def format_xsi(doc):
    """Render a document as text with '\\n' line endings."""
    return _Writer().document(doc)


def write_xsi(doc, path):
    """Write a document in text mode (platform line endings and encoding)."""
    text = format_xsi(doc)
    with open(path, "w") as handle:
        handle.write(text)
