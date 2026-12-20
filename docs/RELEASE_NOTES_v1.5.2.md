# Battlezone Blender Toolkit v1.5.2

## Summary

A porting fix for damaged legacy building files.

## Fixed

- Porting an SDF whose closing `EXIT` chunk size has junk in its upper bytes no longer fails with `invalid size`. Many Battlezone 1.x-era mod buildings are saved this way. Intact files read as before.

## Downloads

- `Battlezone_BlenderToolKit-v1.5.2.zip`: the Blender add-on.
- `Battlezone_MayaToolKit-v1.5.2.zip`: the Maya plug-in module (see `maya/README.md` for install).
