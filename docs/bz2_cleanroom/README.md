# Battlezone II XSI / MSH support: clean-room record

`bz98tools/bz2/` adds Battlezone II / Combat Commander support to the toolkit:
XSI import and export, MSH import, PAK browsing and extraction, and the BZ2 texture
formats (Softimage PIC, DXTBZ2, BC4/BC5 DDS, BZ2R/BZCC `.material`).

It replaces the separate `io_scene_bz2xsi` and `io_scene_bz2msh` add-ons. Both of those
are forks of frute94's upstream projects, which carry no licence grant (see
`io_scene_bz2msh/docs/LICENSING_PROVENANCE.md`). This code was therefore written clean
room, so it can be released under the toolkit's GPL-3.0 licence.

## How it was written

1. **Specification.** Spec writers read the two original add-ons and wrote behaviour and
   file-format specifications with no source code in them:
   [XSI_SPEC.md](XSI_SPEC.md), [MSH_SPEC.md](MSH_SPEC.md), [SHARED_SPEC.md](SHARED_SPEC.md).
2. **Implementation.** Separate implementers wrote `bz98tools/bz2/` from those specs, the
   [CONTRACT.md](CONTRACT.md) (module layout, shared API, rules) and
   [DECISIONS.md](DECISIONS.md). They never opened the original source.
3. **Parity.** `tests/bz2_parity/` runs the original add-ons as black boxes and the new code
   on the same files and options in headless Blender, dumps both scenes, and compares them.
   Fixes after a parity run were made from the observed data only.

Where the new code deliberately behaves differently (mostly crashes in the originals that now
import), the reason is listed in `DEVIATIONS_SHARED.md`, `DEVIATIONS_XSI.md` and
`DEVIATIONS_MSH.md`.

A text-overlap check between the new modules and the originals found 165 identical
non-comment lines out of about 2,800. They are the option declarations that keep the
original identifiers, labels and defaults (required for UI parity), the original's material
default constants, and common Blender API boilerplate (menu append/remove, class
registration, mode switches).

## Licence

All of `bz98tools/bz2/`, the `tests/*bz2*` and `tests/bz2_parity/` files and these documents
are part of the Battlezone Blender Toolkit and are covered by its licence, the GNU General
Public License v3.0 (see [LICENSE](../../LICENSE)). Every new source file carries the
toolkit's GPL header. The licence questions of the original add-ons do not carry over,
because none of their code is included.

## Credits

The original Blender plug-ins for these formats were written by frute94; ZerothDivision
contributed earlier mesh and material fixes. Their behaviour is the reference this code
was tested against; none of their code is included.
